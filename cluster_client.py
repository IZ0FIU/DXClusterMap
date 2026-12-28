"""Client DX Cluster via telnet (solo ricezione + invio spot manuale).

Una sola connessione TCP verso il nodo (QTcpSocket, event loop di Qt):
login con nominativo, password facoltativa, ricezione delle righe
``DX de ...`` e invio del solo comando ``DX <freq> <call> [commento]``
dopo conferma esplicita dell'utente.

Nessun comando arbitrario, nessun invio automatico e nessun retry
automatico di uno spot: se l'esito resta incerto l'utente viene avvisato.
"""
import logging
import math
import re
import time
from datetime import datetime, timezone
from typing import Iterable, List, Optional, Tuple

from PySide6.QtCore import QObject, QSettings, QTimer, Signal
from PySide6.QtNetwork import QAbstractSocket, QTcpSocket

from adif_log import normalize_call
from dxcc_table import lookup_dxcc, continent_for_call
from map_view import valid_call
from models import BANDS, Spot, band_from_freq

log = logging.getLogger(__name__)

# --- Impostazioni (QSettings) ---
DEFAULT_HOST = "dxc.w3lpl.net"
DEFAULT_PORT = 23
SETTINGS_HOST = "cluster/host"
SETTINGS_PORT = "cluster/port"
SETTINGS_CALLSIGN = "cluster/callsign"
SETTINGS_PASSWORD = "cluster/password"
SETTINGS_SEND_ENABLED = "cluster/send_enabled"
SETTINGS_HIDE_SKIMMER = "cluster/hide_skimmer"

# --- Limiti ---
MAX_COMMENT_LEN = 120          # commenti spot ricevuti (come Spothole)
MAX_SPOT_COMMENT = 100         # commento inviato al cluster
MAX_LINE_LEN = 4096            # righe di rete anomale scartate
DEDUP_WINDOW_S = 300           # spot identici ripetuti dal nodo
SEND_MIN_INTERVAL_S = 10       # tra due invii
SEND_DUP_WINDOW_S = 600        # stesso nominativo+frequenza
SEND_MAX_PER_HOUR = 30         # tetto orario
MAX_BANDS_FREQ = max(high for _n, _l, high in BANDS)
HISTORY_COMMAND = "SH/DX 30"   # comando fisso di sola lettura dopo il login

# Modi riconoscibili nel commento di uno spot cluster
MODE_TOKENS = (
    "FT8", "FT4", "FT2", "JT65", "JT9", "JS8", "CW", "SSB", "USB", "LSB",
    "AM", "FM", "RTTY", "PSK31", "PSK63", "PSK", "OLIVIA", "MFSK", "SSTV",
    "DMR", "C4FM", "D-STAR", "DSTAR", "DV", "HELL", "DIGI", "DIGITAL",
    "DATA", "PACKET",
)

_DX_RE = re.compile(
    r"^DX\s+de\s+([A-Za-z0-9][A-Za-z0-9/#\-]{1,24}):\s+"
    r"([0-9]{1,7}(?:[.,][0-9]{1,3})?)\s+"
    r"([A-Za-z0-9/]{2,16})(?:\s+(.*))?$",
    re.IGNORECASE,
)
# Riga tabellare DX Spider (dump dei ultimi spot al login o risposta SH/DX):
#   14042.6 VE7NZ  27-Dec-2026 1605Z commento   <SPOTTER>
_DXSPIDER_TABLE_RE = re.compile(
    r"^\s*([0-9]{1,7}(?:[.,][0-9]{1,3})?)\s+"
    r"([A-Za-z0-9/]{2,16})\s+"
    r"([0-9]{1,2})-([A-Za-z]{3})-([0-9]{4})\s+"
    r"([0-9]{3,4})Z\s+"
    r"(.*?)\s*<([A-Za-z0-9][A-Za-z0-9/#\-]{1,24})>\s*$"
)
_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
# Nominativi accettati negli spot ricevuti: anche nominativi speciali di
# evento più lunghi del normale (es. II0YOTA, EO35UARL, RAEM), sempre con
# soli caratteri sicuri e massimo 16 caratteri.
_CLUSTER_CALL_RE = re.compile(
    r"^(?:[A-Z0-9]{1,4}/)?[A-Z0-9]{2,12}(?:/[A-Z0-9]{1,4})?$")
_LOGIN_PROMPT_RE = re.compile(
    r"(?:log\s*in|login|callsign|call\s*sign|call|user\s*name|username)"
    r"\s*[:>]\s*$", re.IGNORECASE)
_PASSWORD_PROMPT_RE = re.compile(r"password\s*[:>]\s*$", re.IGNORECASE)
_LOGIN_FAIL_MARKERS = (
    "invalid callsign", "invalid call", "bad callsign", "unknown callsign",
    "login failed", "login invalid", "access denied", "not registered",
    "callsign rejected", "too many connections", "banned", "blacklisted",
)
_SEND_ERROR_MARKERS = (
    "sorry", "error", "invalid", "unknown", "denied", "not allowed",
    "not permitted", "permission", "too many", "duplicate", "already",
    "rejected", "failed", "bad ", "usage", "no such", "cannot", "can't",
)


# ---------- Impostazioni ----------
def get_cluster_config(settings: Optional[QSettings] = None) -> dict:
    """Legge la configurazione Cluster da QSettings (con fallback)."""
    s = settings or QSettings()
    host = (s.value(SETTINGS_HOST, DEFAULT_HOST, type=str) or "").strip()
    try:
        port = int(s.value(SETTINGS_PORT, DEFAULT_PORT, type=int))
    except (TypeError, ValueError):
        port = DEFAULT_PORT
    callsign = (s.value(SETTINGS_CALLSIGN, "", type=str) or "").strip().upper()
    if not callsign:
        callsign = (s.value("user/callsign", "", type=str) or "").strip().upper()
    if not callsign:
        callsign = (s.value("user/pskr_receiver", "", type=str) or "").strip().upper()
    return {
        "host": host or DEFAULT_HOST,
        "port": port if 1 <= port <= 65535 else DEFAULT_PORT,
        "callsign": callsign,
        "password": s.value(SETTINGS_PASSWORD, "", type=str) or "",
        "send_enabled": bool(s.value(SETTINGS_SEND_ENABLED, False, type=bool)),
        "hide_skimmer": bool(s.value(SETTINGS_HIDE_SKIMMER, False, type=bool)),
    }


def normalize_host_port(host_text: str, port: int) -> Tuple[str, int]:
    """Normalizza host/porta: accetta ``host``, ``host:porta`` o URL telnet."""
    host = (host_text or "").strip()
    if host.lower().startswith("telnet://"):
        host = host[9:]
    host = host.split("/", 1)[0].strip()
    port = int(port)
    if host.count(":") == 1:
        name, _sep, port_text = host.partition(":")
        if port_text.isdigit():
            host = name.strip()
            port = int(port_text)
    if not host or any(ch.isspace() or ord(ch) < 33 or ord(ch) > 126
                       for ch in host):
        raise ValueError("Indirizzo del nodo cluster non valido.")
    if not 1 <= port <= 65535:
        raise ValueError("Porta del nodo cluster non valida (1–65535).")
    return host, port


# ---------- Parser ----------
def strip_telnet(data: bytes) -> bytes:
    """Rimuove le sequenze di negoziazione telnet (IAC) dal flusso."""
    if b"\xff" not in data:
        return data
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        b = data[i]
        if b != 0xFF:
            out.append(b)
            i += 1
            continue
        if i + 1 >= n:
            break
        cmd = data[i + 1]
        if cmd in (0xFB, 0xFC, 0xFD, 0xFE):      # WILL/WONT/DO/DONT + opt
            i += 3
        elif cmd == 0xFA:                         # SB ... IAC SE
            end = data.find(b"\xff\xf0", i + 2)
            i = n if end < 0 else end + 2
        elif cmd == 0xFF:                         # IAC IAC = 0xFF letterale
            out.append(0xFF)
            i += 2
        else:
            i += 2
    return bytes(out)


def mode_from_comment(comment: str) -> str:
    """Ricava il modo dal commento dello spot (FT8, CW, SSB, RTTY…)."""
    tokens = re.findall(r"[A-Z0-9][A-Z0-9\-]*", (comment or "").upper())
    for token in tokens:
        if token in MODE_TOKENS:
            return token
    return ""


def is_skimmer_source(spotter: str, comment: str = "") -> bool:
    """True se spotter/commento indicano un nodo automatico RBN/skimmer."""
    sp = (spotter or "").strip().upper()
    low = (comment or "").lower()
    if sp.endswith("-#"):
        return True
    if "skimmer" in low or "rbn" in re.findall(r"[a-z0-9]+", low):
        return True
    # Tipico commento dei nodi RBN CW: "CW 12 dB 20 WPM"
    if re.search(r"\b\d{1,2}\s*db\s+\d{1,3}\s*wpm\b", low):
        return True
    return False


def is_skimmer_spot(spot) -> bool:
    """True se lo spot proviene da un nodo automatico RBN/skimmer."""
    return (bool(getattr(spot, "is_skimmer", False))
            or is_skimmer_source(getattr(spot, "spotter", ""),
                                 getattr(spot, "comment", "")))


def valid_cluster_call(call) -> bool:
    """True se il nominativo è plausibile per uno spot ricevuto dal cluster.

    Accetta anche nominativi speciali di evento (es. II0YOTA, EO35UARL,
    RAEM), mantenendo solo caratteri sicuri e al massimo 16 caratteri.
    """
    text = str(call or "").strip().upper()
    if not (3 <= len(text) <= 16) or not _CLUSTER_CALL_RE.match(text):
        return False
    return any(ch.isalpha() for ch in text)


def _valid_spotter(spotter: str) -> bool:
    return (len(spotter) >= 3
            and re.match(r"^[A-Z0-9][A-Z0-9/#\-]*$", spotter) is not None)


def parse_dx_line(line: str) -> Optional[dict]:
    """Analizza una riga ``DX de SPOTTER: 14074.0 CALL commento``.

    Ritorna un dict con spotter, freq_khz, dx_call, comment, mode, oppure
    None se la riga non è uno spot o non è valida.
    """
    if not line:
        return None
    text = "".join(ch for ch in line.strip() if 32 <= ord(ch) <= 126)
    if not text.upper().startswith("DX DE "):
        return None
    m = _DX_RE.match(text[:400])
    if not m:
        return None
    spotter = m.group(1).strip().upper()
    try:
        freq_khz = float(m.group(2).replace(",", "."))
    except ValueError:
        return None
    dx_call = m.group(3).strip().upper()
    comment = re.sub(r"\s+", " ", (m.group(4) or "").strip())[:MAX_COMMENT_LEN]
    if not (100.0 <= freq_khz <= 1_300_000.0):
        return None
    # Il nominativo DX deve essere plausibile (niente testo arbitrario)
    if not valid_cluster_call(dx_call):
        return None
    if not _valid_spotter(spotter):
        return None
    return {
        "spotter": spotter[:24],
        "freq_khz": freq_khz,
        "dx_call": dx_call[:16],
        "comment": comment,
        "mode": mode_from_comment(comment),
    }


def parse_table_spot_line(line: str) -> Optional[dict]:
    """Analizza una riga tabellare DX Spider (dump login o risposta SH/DX).

    Formato: ``14042.6 VE7NZ  27-Dec-2026 1605Z commento <SPOTTER>``.
    Ritorna lo stesso dict di :func:`parse_dx_line`, più ``timestamp`` UTC.
    """
    if not line:
        return None
    text = "".join(ch for ch in line.strip() if 32 <= ord(ch) <= 126)
    if not text or text.upper().startswith("DX DE "):
        return None
    m = _DXSPIDER_TABLE_RE.match(text[:400])
    if not m:
        return None
    try:
        freq_khz = float(m.group(1).replace(",", "."))
    except ValueError:
        return None
    dx_call = m.group(2).strip().upper()
    spotter = m.group(8).strip().upper()
    if not (100.0 <= freq_khz <= 1_300_000.0):
        return None
    if not valid_cluster_call(dx_call) or not _valid_spotter(spotter):
        return None
    timestamp = None
    month = _MONTHS.get(m.group(4).lower())
    if month:
        try:
            hhmm = m.group(6)
            hh, mm = int(hhmm[:-2]), int(hhmm[-2:])
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                timestamp = datetime(
                    int(m.group(5)), month, int(m.group(3)), hh, mm,
                    tzinfo=timezone.utc)
        except ValueError:
            timestamp = None
    comment = re.sub(r"\s+", " ", (m.group(7) or "").strip())[:MAX_COMMENT_LEN]
    return {
        "spotter": spotter[:24],
        "freq_khz": freq_khz,
        "dx_call": dx_call[:16],
        "comment": comment,
        "mode": mode_from_comment(comment),
        "timestamp": timestamp,
    }


def dx_line_to_spot(line: str, timestamp: Optional[datetime] = None) -> Optional[Spot]:
    """Converte una riga ``DX de ...`` in Spot con geolocalizzazione DXCC."""
    parsed = parse_dx_line(line)
    if not parsed:
        return None
    dx_call = parsed["dx_call"]
    spotter = parsed["spotter"]
    lat = lng = None
    country = None
    hit = lookup_dxcc(dx_call)
    if hit:
        lat, lng, country = hit
    spotter_country = None
    spotter_continent = None
    spotter_hit = lookup_dxcc(spotter.rstrip("-#"))
    if spotter_hit:
        spotter_country = spotter_hit[2]
        spotter_continent = continent_for_call(spotter.rstrip("-#"))
    return Spot(
        spotter=spotter,
        dx_call=dx_call,
        freq_khz=parsed["freq_khz"],
        mode=parsed["mode"],
        comment=parsed["comment"],
        timestamp=timestamp or datetime.now(timezone.utc),
        lat=lat,
        lng=lng,
        country=country,
        source="dxcluster",
        spotter_country=spotter_country,
        spotter_continent=spotter_continent,
        is_skimmer=is_skimmer_source(spotter, parsed["comment"]),
    )


# ---------- Validazione e limiti invio ----------
def validate_spot_input(call, freq_khz, comment, my_calls: Iterable[str] = ()):
    """Valida i dati di uno spot manuale.

    Ritorna ``(ok, messaggio_errore, (call, freq, commento, comando))``.
    """
    call = str(call or "").strip().upper()
    if not call:
        return False, "Inserisci il nominativo della stazione DX.", None
    if len(call) > 16 or not valid_call(call):
        return False, ("Nominativo non valido: usa un nominativo radioamatoriale "
                       "come IK1XYZ o IK1XYZ/P."), None
    mine = [m for m in (my_calls or ()) if m]
    for me in mine:
        if normalize_call(me) == normalize_call(call):
            return False, ("Non puoi inviare uno spot sul tuo nominativo "
                           f"({call})."), None
    try:
        if isinstance(freq_khz, str):
            freq_khz = freq_khz.strip().replace(",", ".")
        freq = float(freq_khz)
    except (TypeError, ValueError):
        return False, "Frequenza non valida.", None
    if not math.isfinite(freq) or freq <= 0:
        return False, "Frequenza non valida.", None
    freq = round(freq, 1)
    if freq < 1800.0 or freq > MAX_BANDS_FREQ or band_from_freq(freq) == "?":
        return False, ("Frequenza fuori dalle bande radioamatoriali "
                       "riconosciute (160 m–23 cm)."), None

    raw_comment = str(comment or "")
    if "\r" in raw_comment or "\n" in raw_comment:
        return False, "Il commento non può contenere a capo.", None
    comment = re.sub(r"[ \t]+", " ", raw_comment).strip()
    bad = [ch for ch in comment if not (32 <= ord(ch) <= 126)]
    if bad:
        return False, ("Il commento può contenere solo caratteri ASCII "
                       "stampabili (niente accenti o simboli)."), None
    if len(comment) > MAX_SPOT_COMMENT:
        return False, (f"Commento troppo lungo: massimo {MAX_SPOT_COMMENT} "
                       f"caratteri (attuali {len(comment)})."), None

    command = f"DX {freq:.1f} {call}"
    if comment:
        command += f" {comment}"
    return True, "", (call, freq, comment, command)


class SpotRateLimiter:
    """Limiti di invio: intervallo minimo, duplicati, tetto orario."""

    def __init__(self, clock=time.monotonic, min_interval_s: float = SEND_MIN_INTERVAL_S,
                 dup_window_s: float = SEND_DUP_WINDOW_S,
                 max_per_hour: int = SEND_MAX_PER_HOUR):
        self._clock = clock
        self.min_interval_s = float(min_interval_s)
        self.dup_window_s = float(dup_window_s)
        self.max_per_hour = int(max_per_hour)
        self._history: List[Tuple[float, Tuple[str, float]]] = []

    @staticmethod
    def _key(call: str, freq_khz: float) -> Tuple[str, float]:
        return (normalize_call(call), round(float(freq_khz), 1))

    def _prune(self, now: float):
        self._history = [(t, k) for t, k in self._history
                         if now - t < max(3600.0, self.dup_window_s)]

    def check(self, call: str, freq_khz: float, now: Optional[float] = None):
        """Ritorna (ok, messaggio) senza registrare l'invio."""
        now = self._clock() if now is None else float(now)
        self._prune(now)
        if self._history:
            last = self._history[-1][0]
            if now - last < self.min_interval_s:
                wait = int(math.ceil(self.min_interval_s - (now - last)))
                return False, (f"Attendi ancora {wait} s prima di inviare "
                               "un altro spot.")
        key = self._key(call, freq_khz)
        for t, k in reversed(self._history):
            if k == key and now - t < self.dup_window_s:
                mins = max(1, int(math.ceil(
                    (self.dup_window_s - (now - t)) / 60.0)))
                return False, (f"Spot duplicato: {call} su {freq_khz:.1f} kHz "
                               f"già inviato da qui (riprova tra ~{mins} min).")
        recent = sum(1 for t, _k in self._history if now - t < 3600.0)
        if recent >= self.max_per_hour:
            return False, (f"Limite di {self.max_per_hour} spot all'ora "
                           "raggiunto: riprova più tardi.")
        return True, ""

    def record(self, call: str, freq_khz: float, now: Optional[float] = None):
        now = self._clock() if now is None else float(now)
        self._history.append((now, self._key(call, freq_khz)))
        self._prune(now)

    def reset(self):
        self._history = []


# ---------- Client telnet ----------
class ClusterClient(QObject):
    """Sessione telnet verso un nodo DX Cluster (QTcpSocket, event loop Qt)."""

    spot_received = Signal(object)          # Spot
    status_changed = Signal(str, str)       # stato, messaggio
    send_finished = Signal(dict)            # esito invio spot

    def __init__(self, parent=None):
        super().__init__(parent)
        self.host = DEFAULT_HOST
        self.port = DEFAULT_PORT
        self.callsign = ""
        self.password = ""
        self.auto_reconnect = False
        self.reconnect_base_s = 1.0
        self.reconnect_max_s = 60.0
        self.connect_timeout_ms = 8000
        self.login_timeout_ms = 10000
        self.prompt_delay_ms = 1500
        self.response_timeout_ms = 8000
        self.dedup_window_s = DEDUP_WINDOW_S
        self.rate_limiter = SpotRateLimiter()

        self.state = "disconnected"
        self.last_status = "disconnected"   # ultimo stato mostrato alla UI
        self.status_message = "Disconnesso dal cluster"
        self.last_error = ""
        self.spots_received = 0
        self._state = "disconnected"
        self._buf = ""
        self._sent_call = False
        self._sent_pass = False
        self._reconnect_attempt = 0
        self._closing = False
        self._seen = {}
        self._pending = None
        self._initial_spots = []
        self._history_sent = False

        self._sock = QTcpSocket(self)
        self._sock.connected.connect(self._on_connected)
        self._sock.disconnected.connect(self._on_disconnected)
        self._sock.readyRead.connect(self._on_ready_read)
        self._sock.errorOccurred.connect(self._on_socket_error)

        self._connect_timer = QTimer(self)
        self._connect_timer.setSingleShot(True)
        self._connect_timer.timeout.connect(self._on_connect_timeout)
        self._prompt_timer = QTimer(self)
        self._prompt_timer.setSingleShot(True)
        self._prompt_timer.timeout.connect(self._on_prompt_delay)
        self._login_timer = QTimer(self)
        self._login_timer.setSingleShot(True)
        self._login_timer.timeout.connect(self._on_login_timeout)
        self._response_timer = QTimer(self)
        self._response_timer.setSingleShot(True)
        self._response_timer.timeout.connect(self._on_response_timeout)
        self._reconnect_timer = QTimer(self)
        self._reconnect_timer.setSingleShot(True)
        self._reconnect_timer.timeout.connect(self._on_reconnect_timeout)

    # --- configurazione ---
    def configure(self, host: str, port: int, callsign: str,
                  password: str) -> bool:
        """Aggiorna i parametri; ritorna True se qualcosa è cambiato."""
        new = (str(host or "").strip(), int(port),
               str(callsign or "").strip().upper(), str(password or ""))
        old = (self.host, self.port, self.callsign, self.password)
        self.host, self.port, self.callsign, self.password = new
        if new != old and (self.state != "disconnected"
                           or self._reconnect_timer.isActive()):
            # La sessione (o l'attesa di riconnessione) usava parametri
            # diversi: va chiusa e riaperta con i nuovi.
            self.stop()
        return new != old

    def _config_error(self) -> str:
        if not self.host:
            return "Indirizzo del nodo cluster mancante (Impostazioni → Cluster)."
        if not 1 <= int(self.port) <= 65535:
            return "Porta del nodo cluster non valida (Impostazioni → Cluster)."
        if not self.callsign or not valid_call(self.callsign):
            return ("Nominativo per il cluster mancante o non valido "
                    "(Impostazioni → Cluster).")
        if "\r" in self.password or "\n" in self.password:
            return "La password del cluster non può contenere a capo."
        return ""

    def _emit_status(self, state: str, message: str):
        # ``state`` è lo stato "di visualizzazione" (può essere "error" anche
        # se la connessione è già chiusa); ``self.state`` resta lo stato reale.
        self.last_status = state
        self.status_message = message
        self.status_changed.emit(state, message)

    def _set_state(self, state: str):
        self._state = state
        self.state = state

    def has_pending_send(self) -> bool:
        return self._pending is not None

    # --- connessione ---
    def start(self, auto_reconnect: bool = True, force: bool = False):
        """Avvia (o riusa) la sessione verso il nodo."""
        self.auto_reconnect = bool(auto_reconnect)
        if self._state in ("connecting", "login", "password", "ready"):
            return True
        err = self._config_error()
        if err:
            self.last_error = err
            self.auto_reconnect = False
            self._fail_pending(err, uncertain=False)
            self._emit_status("error", err)
            return False
        if self._reconnect_timer.isActive():
            if not force:
                return True
            self._reconnect_timer.stop()
        self._reconnect_attempt = 0
        self._open()
        return True

    def stop(self):
        """Chiude la sessione e annulla eventuali riconnessioni."""
        self.auto_reconnect = False
        self._stop_timers()
        self._reconnect_timer.stop()
        if self._pending is not None:
            if self._pending.get("written"):
                self._finish_pending(
                    ok=False, uncertain=True,
                    message=("Sessione chiusa dopo l'invio: esito incerto, "
                             "lo spot NON viene reinviato automaticamente."))
            else:
                self._finish_pending(
                    ok=False, uncertain=False,
                    message="Invio spot annullato: spot non inviato.")
        was_active = (self._state != "disconnected"
                      or self._sock.state() != QAbstractSocket.SocketState.UnconnectedState)
        self._closing = True
        try:
            self._sock.abort()
        finally:
            self._closing = False
        self._buf = ""
        self._initial_spots = []
        self._history_sent = False
        self._set_state("disconnected")
        self._reconnect_attempt = 0
        if was_active:
            self.status_message = "Disconnesso dal cluster"
            self.last_status = "disconnected"
            self.status_changed.emit("disconnected", self.status_message)

    def _stop_timers(self):
        self._connect_timer.stop()
        self._prompt_timer.stop()
        self._login_timer.stop()
        self._response_timer.stop()

    def _open(self):
        self._buf = ""
        self._sent_call = False
        self._sent_pass = False
        self._initial_spots = []
        self._history_sent = False
        self._set_state("connecting")
        self._emit_status("connecting", f"Connessione a {self.host}:{self.port}…")
        self._connect_timer.start(self.connect_timeout_ms)
        self._sock.connectToHost(self.host, self.port)

    def _on_connect_timeout(self):
        if self._state != "connecting":
            return
        self._handle_connect_failure(
            f"Timeout di connessione a {self.host}:{self.port}.")

    def _on_connected(self):
        self._connect_timer.stop()
        self._set_state("login")
        self._buf = ""
        self._login_timer.start(self.login_timeout_ms)
        self._emit_status("login", f"Connesso a {self.host}:{self.port}: "
                                   f"login come {self.callsign}…")
        # Alcuni nodi non mostrano un prompt: dopo un breve attesa invia il
        # nominativo; se il prompt "login:" arriva prima, lo invia subito.
        self._prompt_timer.start(self.prompt_delay_ms)

    def _on_socket_error(self, _error):
        self.last_error = self._sock.errorString()
        if self._state == "connecting":
            self._handle_connect_failure(
                f"Connessione a {self.host}:{self.port} non riuscita: "
                f"{self.last_error}")
        # Negli altri stati la disconnessione arriva da disconnected().

    def _handle_connect_failure(self, message: str):
        self._stop_timers()
        self._closing = True
        try:
            self._sock.abort()
        finally:
            self._closing = False
        self._buf = ""
        self._set_state("disconnected")
        self.last_error = message
        self._fail_pending(
            f"{message} Spot non inviato.", uncertain=False)
        if self.auto_reconnect:
            self._emit_status("error", message)
            self._schedule_reconnect()
        else:
            self._emit_status("error", message)

    def _on_disconnected(self):
        if self._closing:
            return
        previous = self._state
        if previous == "disconnected":
            return
        self._stop_timers()
        self._buf = ""
        self._set_state("disconnected")
        if self._pending is not None:
            if self._pending.get("written"):
                self._finish_pending(
                    ok=False, uncertain=True,
                    message=("Connessione al cluster interrotta dopo l'invio: "
                             "esito incerto, lo spot NON viene reinviato "
                             "automaticamente."))
            else:
                self._finish_pending(
                    ok=False, uncertain=False,
                    message=("Connessione al cluster interrotta prima "
                             "dell'invio: spot non inviato."))
        if self.auto_reconnect:
            self._emit_status("disconnected",
                              "Connessione persa: riconnessione in corso…")
            self._schedule_reconnect()
        else:
            self._emit_status("disconnected", "Disconnesso dal cluster")

    def _schedule_reconnect(self):
        if not self.auto_reconnect:
            return
        self._reconnect_attempt += 1
        delay = self.reconnect_base_s * (2 ** (self._reconnect_attempt - 1))
        delay = min(self.reconnect_max_s, delay)
        self._reconnect_timer.start(max(50, int(delay * 1000)))
        self._emit_status(
            "disconnected",
            f"Connessione persa: nuovo tentativo tra {delay:.0f} s "
            f"(tentativo {self._reconnect_attempt})…")

    def _on_reconnect_timeout(self):
        if not self.auto_reconnect or self._state != "disconnected":
            return
        if self._config_error():
            return
        self._open()

    # --- login ---
    def _send_raw(self, text: str) -> bool:
        if self._sock.state() != QAbstractSocket.SocketState.ConnectedState:
            return False
        payload = (text + "\r\n").encode("ascii", "ignore")
        written = self._sock.write(payload)
        self._sock.flush()
        return written == len(payload)

    def _send_callsign(self):
        if self._state != "login" or self._sent_call:
            return
        self._prompt_timer.stop()
        self._sent_call = True
        if not self._send_raw(self.callsign):
            self._fail_login(f"Invio del nominativo {self.callsign} non riuscito.")
            return
        self._emit_status("login", f"Login come {self.callsign}…")

    def _ask_password(self):
        if self._sent_pass or self._state == "password":
            return
        self._prompt_timer.stop()
        if not self.password:
            self._fail_login(
                "Il nodo richiede una password: inseriscila in "
                "Impostazioni → Cluster (o lasciala vuota su un nodo che "
                "non la richiede).")
            return
        self._sent_pass = True
        self._set_state("password")
        if not self._send_raw(self.password):
            self._fail_login("Invio della password non riuscito.")
            return
        self._emit_status("login", "Autenticazione in corso…")

    def _on_prompt_delay(self):
        if self._state == "login" and not self._sent_call:
            self._send_callsign()

    def _on_login_timeout(self):
        if self._state == "login" and self._sent_call:
            # Nodo senza prompt riconoscibile: dopo il login si considera
            # comunque pronti (la connessione è ancora attiva).
            self._become_ready()
        elif self._state in ("login", "password"):
            self._fail_login(
                f"Timeout di login con {self.host}:{self.port}.")

    def _become_ready(self):
        self._prompt_timer.stop()
        self._login_timer.stop()
        self._reconnect_attempt = 0
        self._set_state("ready")
        self.status_message = (f"Connesso a {self.host}:{self.port} "
                               f"come {self.callsign}")
        self.status_changed.emit("ready", self.status_message)
        # Spot tabellari inviati da DX Spider subito dopo il login.
        initial = self._initial_spots
        self._initial_spots = []
        for parsed in initial:
            self._handle_dx(parsed)
        pending = self._pending
        if pending is not None and not pending.get("written"):
            self._write_pending()
        elif not self._history_sent:
            # Carica gli ultimi spot come il portale web (comando fisso di
            # sola lettura; se il nodo non lo supporta risponde con un errore
            # che viene semplicemente ignorato).
            self._history_sent = True
            self._send_raw(HISTORY_COMMAND)

    def _fail_login(self, message: str):
        """Login rifiutato o non possibile: niente retry automatico."""
        self.last_error = message
        self.auto_reconnect = False
        self._stop_timers()
        self._reconnect_timer.stop()
        self._closing = True
        try:
            self._sock.abort()
        finally:
            self._closing = False
        self._buf = ""
        self._initial_spots = []
        self._set_state("disconnected")
        self._fail_pending(f"{message} Spot non inviato.", uncertain=False)
        self._emit_status("error", message)

    # --- ricezione ---
    def _on_ready_read(self):
        raw = bytes(self._sock.readAll())
        if not raw:
            return
        text = strip_telnet(raw).decode("utf-8", "replace")
        self._feed(text)

    def _feed(self, text: str):
        if not text:
            return
        self._buf += text
        if len(self._buf) > 65536:
            self._buf = self._buf[-8192:]
        while True:
            idx = self._buf.find("\n")
            if idx < 0:
                break
            raw, self._buf = self._buf[:idx], self._buf[idx + 1:]
            if len(raw) > MAX_LINE_LEN:
                continue
            line = "".join(ch for ch in raw if ord(ch) >= 32 or ch == "\t")
            line = line.strip()
            if line:
                self._handle_line(line)
        tail = self._buf
        if tail.strip():
            if len(tail) > MAX_LINE_LEN:
                self._buf = ""
                return
            if self._handle_prompt_tail(tail):
                self._buf = ""
        elif tail:
            self._buf = ""

    @staticmethod
    def _looks_like_prompt(text: str) -> bool:
        s = (text or "").strip()
        if not s or len(s) > 120 or "\n" in s:
            return False
        if "dx de " in s.lower():
            return False
        return s.endswith(">")

    def _handle_prompt_tail(self, tail: str) -> bool:
        s = "".join(ch for ch in tail if 32 <= ord(ch) <= 126).strip()
        if not s:
            return False
        if self._state == "login":
            if _PASSWORD_PROMPT_RE.search(s):
                self._ask_password()
                return True
            if _LOGIN_PROMPT_RE.search(s) and not self._sent_call:
                self._send_callsign()
                return True
            if self._looks_like_prompt(s) and self._sent_call:
                self._become_ready()
                return True
            return False
        if self._state == "password":
            if self._looks_like_prompt(s):
                self._become_ready()
                return True
            return False
        if self._state == "ready":
            if self._pending is not None and self._looks_like_prompt(s):
                self._finish_pending_from_response()
                return True
        return False

    def _handle_line(self, line: str):
        if self._state in ("login", "password"):
            # DX Spider manda gli ultimi spot in formato tabellare prima del
            # prompt di login: li conserviamo per emetterli appena pronti.
            if self._sent_call:
                parsed_initial = parse_table_spot_line(line)
                if parsed_initial:
                    self._initial_spots.append(parsed_initial)
                    return
            self._handle_login_line(line)
            return
        if self._state != "ready":
            return
        parsed = parse_dx_line(line) or parse_table_spot_line(line)
        if parsed:
            if self._pending is not None and self._is_pending_echo(parsed):
                return  # eco del nostro comando: non è una risposta del nodo
            self._handle_dx(parsed)
            return
        if self._pending is None:
            return
        if self._looks_like_prompt(line):
            self._finish_pending_from_response()
            return
        norm = line.strip()
        if norm.upper() == (self._pending.get("command") or "").upper():
            return  # eco testuale del comando
        if len(self._pending["response"]) < 10:
            self._pending["response"].append(norm[:200])

    def _handle_login_line(self, line: str):
        low = line.lower()
        if _PASSWORD_PROMPT_RE.search(line):
            self._ask_password()
            return
        if _LOGIN_PROMPT_RE.search(line) and not self._sent_call:
            self._send_callsign()
            return
        if any(marker in low for marker in _LOGIN_FAIL_MARKERS):
            self._fail_login(f"Login rifiutato dal cluster: {line[:160]}")
            return
        if self._sent_call and self._looks_like_prompt(line):
            if self._state == "password" or not _PASSWORD_PROMPT_RE.search(line):
                self._become_ready()

    def _is_pending_echo(self, parsed: dict) -> bool:
        p = self._pending
        if not p:
            return False
        if normalize_call(parsed["spotter"]) != normalize_call(self.callsign):
            return False
        if parsed["dx_call"].upper() != p["call"].upper():
            return False
        try:
            return abs(float(parsed["freq_khz"]) - float(p["freq_khz"])) < 0.06
        except (TypeError, ValueError):
            return False

    def _handle_dx(self, parsed: dict):
        now = time.monotonic()
        # pulizia cache deduplica
        if len(self._seen) > 500:
            self._seen = {k: t for k, t in self._seen.items()
                          if now - t < self.dedup_window_s}
        key = (parsed["spotter"].upper(), parsed["dx_call"].upper(),
               round(parsed["freq_khz"], 1))
        last = self._seen.get(key)
        if last is not None and now - last < self.dedup_window_s:
            return
        self._seen[key] = now
        spot = dx_line_to_spot(
            f"DX de {parsed['spotter']}: {parsed['freq_khz']:.1f} "
            f"{parsed['dx_call']} {parsed['comment']}".strip(),
            timestamp=parsed.get("timestamp"))
        if spot is None:
            return
        self.spots_received += 1
        self.spot_received.emit(spot)

    # --- invio spot (solo manuale) ---
    def request_spot(self, call, freq_khz, comment, my_calls: Iterable[str] = ()):
        """Valida, applica i limiti e invia ``DX ...`` al nodo.

        L'esito arriva sempre (anche subito) via ``send_finished``.
        """
        if self._pending is not None:
            self._emit_local_result(
                "Invio già in corso: attendi l'esito prima di inviare un altro spot.")
            return False
        mine = list(my_calls or ())
        if self.callsign:
            mine.append(self.callsign)
        ok, msg, data = validate_spot_input(call, freq_khz, comment, mine)
        if not ok:
            self._emit_local_result(msg)
            return False
        call, freq, comment, command = data
        now = time.monotonic()
        rok, rmsg = self.rate_limiter.check(call, freq, now)
        if not rok:
            self._emit_local_result(rmsg, command=command)
            return False

        self._pending = {
            "call": call, "freq_khz": freq, "comment": comment,
            "command": command, "written": False, "response": [],
        }
        if self._state == "ready":
            self._write_pending()
            return True
        err = self._config_error()
        if err:
            self._finish_pending(ok=False, uncertain=False,
                                 message=f"{err} Spot non inviato.")
            return False
        # Apre la sessione al bisogno, riusando quella esistente se attiva.
        self.start(auto_reconnect=self.auto_reconnect, force=True)
        return True

    def _emit_local_result(self, message: str, uncertain: bool = False,
                           command: str = ""):
        self.send_finished.emit({
            "ok": False, "uncertain": uncertain, "message": message,
            "command": command, "response": [],
        })

    def _write_pending(self):
        p = self._pending
        if p is None:
            return
        if self._state != "ready":
            return
        if not self._send_raw(p["command"]):
            self._finish_pending(
                ok=False, uncertain=False,
                message=("Scrittura del comando sul socket non riuscita: "
                         "spot non inviato."))
            return
        p["written"] = True
        p["sent_at"] = time.monotonic()
        self.rate_limiter.record(p["call"], p["freq_khz"], p["sent_at"])
        self._response_timer.start(self.response_timeout_ms)

    def _finish_pending_from_response(self):
        p = self._pending
        if p is None:
            return
        lines = [ln for ln in p.get("response", []) if ln]
        errors = [ln for ln in lines
                  if any(m in ln.lower() for m in _SEND_ERROR_MARKERS)]
        if errors:
            self._finish_pending(
                ok=False, uncertain=False,
                message=f"Spot rifiutato dal cluster: {errors[0][:160]}",
                response=lines)
            return
        message = "Spot accettato dal cluster."
        if lines:
            message = f"Spot accettato dal cluster: {lines[0][:160]}"
        self._finish_pending(ok=True, uncertain=False, message=message,
                             response=lines)

    def _on_response_timeout(self):
        p = self._pending
        if p is None or not p.get("written"):
            return
        secs = self.response_timeout_ms / 1000.0
        wait_text = f"{secs:g} s" if secs < 10 else f"{secs:.0f} s"
        self._finish_pending(
            ok=False, uncertain=True,
            message=(f"Nessuna conferma dal nodo entro {wait_text}: esito "
                     "incerto, controlla l'elenco spot del cluster e NON "
                     "reinviare alla cieca (nessun retry automatico)."))

    def _fail_pending(self, message: str, uncertain: bool):
        if self._pending is not None:
            self._finish_pending(ok=False, uncertain=uncertain, message=message)

    def _finish_pending(self, ok: bool, uncertain: bool, message: str,
                        response: Optional[List[str]] = None):
        p = self._pending
        if p is None:
            return
        self._pending = None
        self._response_timer.stop()
        result = {
            "ok": bool(ok),
            "uncertain": bool(uncertain),
            "message": message,
            "command": p.get("command", ""),
            "response": list(response if response is not None
                             else p.get("response", [])),
            "call": p.get("call", ""),
            "freq_khz": p.get("freq_khz", 0.0),
        }
        if ok:
            log.info("Spot inviato al cluster: %s", result["command"])
        elif uncertain:
            log.warning("Esito incerto invio spot: %s", message)
        else:
            log.warning("Spot non inviato: %s", message)
        self.send_finished.emit(result)

    # --- utilità ---
    def current_status_text(self) -> str:
        return self.status_message
