"""Avvisi sonori e vocali per DX Cluster Map.

I suoni sono generati a runtime (nessun file da distribuire) e riprodotti con
QtMultimedia, se disponibile, altrimenti con il player di sistema (winsound su
Windows, paplay/aplay su Linux); la voce usa QtTextToSpeech e, se non
disponibile, i comandi di sintesi del sistema (espeak-ng/spd-say, say di macOS,
SAPI di Windows).
"""
from __future__ import annotations

import logging
import math
import os
import shutil
import struct
import subprocess
import sys
import threading
import wave

from PySide6.QtCore import QObject, QUrl

import piper_voice

# QtMultimedia pesa ~25 MB nel pacchetto Windows (FFmpeg incluso) solo per
# riprodurre tre WAV: la rendiamo opzionale e usiamo il player di sistema
# (winsound su Windows, paplay/aplay su Linux) quando non c'è.
try:
    from PySide6.QtMultimedia import QSoundEffect
except ImportError:  # build senza QtMultimedia
    QSoundEffect = None

log = logging.getLogger(__name__)

CACHE_DIR = os.path.expanduser("~/.cache/DXClusterMap/sounds")


def _write_tone(path: str, segments, sample_rate: int = 44100):
    """Scrive un WAV mono 16 bit.

    ``segments`` è una lista di (frequenza_Hz, durata_s, ampiezza 0..1).
    Frequenza 0 = silenzio. Ogni segmento ha fade-in/out di 10 ms per evitare
    click.
    """
    frames = bytearray()
    for freq, duration, amp in segments:
        n = max(1, int(sample_rate * duration))
        fade = max(1, int(sample_rate * 0.010))
        for i in range(n):
            if freq <= 0:
                value = 0.0
            else:
                env = 1.0
                if i < fade:
                    env = i / fade
                elif i > n - fade:
                    env = max(0.0, (n - i) / fade)
                value = amp * env * math.sin(2.0 * math.pi * freq * i / sample_rate)
            frames += struct.pack("<h", int(max(-1.0, min(1.0, value)) * 32767))
    with wave.open(path, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(bytes(frames))


def _ensure_sounds():
    """Crea (una volta) i tre suoni distinti nella cache dell'app."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    sounds = {
        # alert generico: due note ascendenti, deciso ma breve
        "alert": ([(880, 0.16, 0.55), (0, 0.03, 0), (1320, 0.22, 0.55)], "alert.wav"),
        # qualcuno ti sta chiamando: tre note rapide e riconoscibili
        "calling": ([(1046, 0.11, 0.6), (0, 0.02, 0), (1318, 0.11, 0.6),
                     (0, 0.02, 0), (1568, 0.18, 0.6)], "calling.wav"),
        # nuovo DXCC: fanfara breve
        "new_country": ([(784, 0.12, 0.5), (1046, 0.12, 0.5), (1318, 0.20, 0.55)],
                        "new_country.wav"),
    }
    paths = {}
    for key, (segments, name) in sounds.items():
        path = os.path.join(CACHE_DIR, name)
        if not os.path.exists(path) or os.path.getsize(path) < 1000:
            try:
                _write_tone(path, segments)
            except OSError as exc:
                log.warning("Impossibile creare il suono %s: %s", name, exc)
                continue
        paths[key] = path
    return paths


class AlertSounds(QObject):
    """Riproduce suoni e voce secondo le preferenze salvate."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._paths = _ensure_sounds()
        self._effects = {}
        if QSoundEffect is not None:
            for key, path in self._paths.items():
                effect = QSoundEffect(self)
                effect.setSource(QUrl.fromLocalFile(path))
                effect.setLoopCount(1)
                self._effects[key] = effect
        self._volume = 0.7
        self._voice = None
        self._voice_checked = False
        # "system" = QtTextToSpeech/espeak, "piper" = voce neurale Serena
        self._engine_name = "system"
        self._piper_proc = None
        self._piper_lock = threading.Lock()        # una sintesi alla volta
        self._piper_state_lock = threading.Lock()  # sequenza e processo
        self._voice_seq = 0
        # Processi audio/voce esterni (paplay/aplay, spd-say/espeak, ...)
        self._external_lock = threading.Lock()
        self._external_procs = []
        self._closed = False

    # ---------- voce ----------
    def set_voice_engine(self, name: str):
        """Sceglie il motore vocale: 'system' oppure 'piper'."""
        name = "piper" if str(name).lower() == "piper" else "system"
        if name == self._engine_name:
            return
        self._engine_name = name
        self._voice = None
        self._voice_checked = False
        with self._piper_state_lock:
            self._voice_seq += 1   # invalida eventuali sintesi in corso
        self._stop_piper()
        if name == "piper":
            self._cleanup_voice_files()

    @staticmethod
    def piper_available() -> bool:
        return piper_voice.available()

    def _init_voice(self):
        self._voice_checked = True
        try:
            from PySide6.QtTextToSpeech import QTextToSpeech
        except ImportError:
            return
        try:
            engines = QTextToSpeech.availableEngines()
            # "mock" è un motore finto (usato nei test headless): ignoriamolo
            real = [e for e in engines if e and e.lower() != "mock"]
            if not real:
                return
            self._voice = QTextToSpeech(real[0], self)
            try:
                self._voice.setRate(-0.05)
            except Exception:
                pass
        except Exception as exc:  # noqa: BLE001
            log.debug("Voce non disponibile: %s", exc)
            self._voice = None

    def speak(self, text: str):
        text = (text or "").strip()
        if not text or self._closed:
            return
        if self._engine_name == "piper" and piper_voice.available():
            self._speak_piper(text)
            return
        if not self._voice_checked:
            self._init_voice()
        if self._voice is not None:
            try:
                self._voice.stop()
                self._voice.say(text)
                return
            except Exception as exc:  # noqa: BLE001
                log.debug("Sintesi vocale Qt fallita: %s", exc)
                self._voice = None
        self._speak_external(text)

    # ---------- voce neurale (Piper) ----------
    def _speak_piper(self, text: str):
        """Sintetizza in un thread separato: la GUI non si blocca."""
        with self._piper_state_lock:
            self._voice_seq += 1
            seq = self._voice_seq
        self._stop_piper()
        threading.Thread(target=self._piper_worker, args=(text, seq),
                         daemon=True).start()

    @staticmethod
    def _terminate_proc(proc):
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
            wait = getattr(proc, "wait", None)
            if callable(wait):
                try:
                    wait(timeout=0.25)
                    return
                except Exception:  # noqa: BLE001
                    pass
                kill = getattr(proc, "kill", None)
                if callable(kill):
                    try:
                        kill()
                    except OSError:
                        pass
                    try:
                        wait(timeout=0.25)
                    except Exception:  # noqa: BLE001
                        pass

    def _spawn_external(self, cmd, **popen_kwargs):
        """Avvia un processo audio/voce esterno, tracciandolo per lo stop."""
        with self._external_lock:
            if self._closed:
                return None
            try:
                proc = subprocess.Popen(
                    cmd, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, **popen_kwargs)
            except OSError:
                return None
            self._external_procs = [
                p for p in self._external_procs if p.poll() is None]
            self._external_procs.append(proc)
            return proc

    def stop(self):
        """Ferma suoni, voce e processi esterni (chiusura dell'app)."""
        with self._external_lock:
            self._closed = True
        with self._piper_state_lock:
            self._voice_seq += 1
        self._stop_piper()
        with self._external_lock:
            procs = list(self._external_procs)
            self._external_procs.clear()
        for proc in procs:
            self._terminate_proc(proc)
        for effect in self._effects.values():
            try:
                effect.stop()
            except Exception:  # noqa: BLE001
                pass
        if self._voice is not None:
            try:
                self._voice.stop()
            except Exception:  # noqa: BLE001
                pass
        if sys.platform.startswith("win"):
            try:
                import winsound
                winsound.PlaySound(None, 0)
            except Exception:  # noqa: BLE001
                pass

    def _stop_piper(self):
        with self._piper_state_lock:
            proc = self._piper_proc
            self._piper_proc = None
        self._terminate_proc(proc)

    def _current_seq(self) -> int:
        with self._piper_state_lock:
            return self._voice_seq

    @staticmethod
    def _discard_voice_file(path: str):
        try:
            os.remove(path)
        except OSError:
            pass

    @staticmethod
    def _cleanup_voice_files(keep: str | None = None):
        """Elimina i WAV temporanei delle frasi già riprodotte."""
        try:
            names = os.listdir(piper_voice.CACHE_DIR)
        except OSError:
            return
        for name in names:
            if not (name.startswith("voice-") and name.endswith(".wav")):
                continue
            full = os.path.join(piper_voice.CACHE_DIR, name)
            if full != keep:
                try:
                    os.remove(full)
                except OSError:
                    pass

    def _piper_worker(self, text: str, seq: int):
        os.makedirs(piper_voice.CACHE_DIR, exist_ok=True)
        # Un file per richiesta: una sintesi successiva non può sovrascrivere
        # il WAV mentre il player lo sta ancora leggendo.
        path = os.path.join(piper_voice.CACHE_DIR, f"voice-{seq}.wav")
        with self._piper_lock:
            if seq != self._current_seq():
                return   # richiesta superata da una più recente
            ok = piper_voice.get_engine().synthesize(
                text, path, volume=self._volume)
        if not ok:
            if seq == self._current_seq():
                # Motore neurale non caricabile: torna alla voce di sistema
                self._speak_external(text)
            return
        # Prima di riprodurre verifichiamo di essere ancora la richiesta più
        # recente e fermiamo l'eventuale voce precedente: mai due voci insieme.
        with self._piper_state_lock:
            stale = seq != self._voice_seq
            old = None
            if not stale:
                old = self._piper_proc
                self._piper_proc = None
        if stale:
            self._discard_voice_file(path)
            return
        self._terminate_proc(old)
        with self._piper_state_lock:
            stale = seq != self._voice_seq
            if not stale:
                self._piper_proc = self._play_external(path)
        if stale:
            self._discard_voice_file(path)
            return
        self._cleanup_voice_files(keep=path)

    def _speak_external(self, text: str):
        """Fallback con i comandi di sintesi del sistema, senza bloccare la GUI."""
        if self._closed:
            return
        if sys.platform.startswith("win"):
            script = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                f"$s.Speak({text!r})"
            )
            self._spawn_external(
                ["powershell", "-NoProfile", "-Command", script],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return
        cmd = None
        if sys.platform == "darwin" and shutil.which("say"):
            cmd = ["say", text]
        elif shutil.which("spd-say"):
            cmd = ["spd-say", "-w", "-r", "-10", text]
        elif shutil.which("espeak-ng"):
            cmd = ["espeak-ng", "-s", "165", text]
        elif shutil.which("espeak"):
            cmd = ["espeak", "-s", "165", text]
        if cmd:
            self._spawn_external(cmd)

    # ---------- suoni ----------
    def set_volume(self, value: float):
        """Volume 0.0 .. 1.0."""
        self._volume = max(0.0, min(1.0, float(value)))
        for effect in self._effects.values():
            effect.setVolume(self._volume)

    def play(self, kind: str = "alert"):
        if self._closed:
            return
        effect = self._effects.get(kind) or self._effects.get("alert")
        if effect is None:
            self._play_external(self._paths.get(kind) or self._paths.get("alert"))
            return
        try:
            effect.setVolume(self._volume)
            if effect.status() == QSoundEffect.Error:
                self._play_external(self._paths.get(kind) or self._paths.get("alert"))
                return
            if effect.isPlaying():
                effect.stop()
            effect.play()
        except Exception as exc:  # noqa: BLE001
            log.debug("Riproduzione suono fallita: %s", exc)
            self._play_external(self._paths.get(kind) or self._paths.get("alert"))

    def _play_external(self, path):
        """Riproduce un file WAV; restituisce il processo, se disponibile."""
        if not path or self._closed:
            return None
        if sys.platform.startswith("win"):
            try:
                import winsound
                winsound.PlaySound(
                    path, winsound.SND_FILENAME | winsound.SND_ASYNC)
            except Exception as exc:  # noqa: BLE001
                log.debug("Riproduzione con winsound fallita: %s", exc)
            return None
        cmd = None
        if sys.platform == "darwin" and shutil.which("afplay"):
            cmd = ["afplay", path]
        elif shutil.which("paplay"):
            cmd = ["paplay", path]
        elif shutil.which("aplay"):
            cmd = ["aplay", "-q", path]
        if cmd:
            return self._spawn_external(cmd)
        return None

    def test(self, voice: bool = True):
        """Prova rapida dal dialogo impostazioni."""
        self.play("alert")
        if voice:
            self.speak("Avvisi sonori attivi")
