#!/usr/bin/env bash
# Verifica che l'app sia pronta per il commit: compilazione + smoke test
# headless (crea la finestra, controlla dock/menubar/filtri, chiude).
set -eo pipefail

cd "$(dirname "$(readlink -f "$0")")"

PY="${PY:-.venv/bin/python}"
[ -x "$PY" ] || PY="python3"

echo "→ 1/2 Compilazione di tutti i moduli Python…"
"$PY" -m py_compile *.py providers/*.py
echo "   OK"

echo "→ 2/2 Smoke test interfaccia (offscreen)…"
QT_QPA_PLATFORM=offscreen QTWEBENGINE_DISABLE_SANDBOX=1 \
QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --no-sandbox --in-process-gpu" \
"$PY" - <<'EOF'
import sys
sys.path.insert(0, ".")
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QCoreApplication, Qt
QCoreApplication.setOrganizationName("DXClusterMap")
QCoreApplication.setApplicationName("DXClusterMap")
app = QApplication(sys.argv)

import main
from version import __version__

w = main.MainWindow()
w.show()

# Controlli essenziali: se qualcuno rompe la UI, qui si vede subito
assert w.dock_spot is not None, "dock Spot mancante"
assert w.dock_detail is not None, "dock Dettaglio mancante"
assert w.menuBar().actions(), "menubar vuota"
assert w.source_combo.count() >= 7, "sorgenti mancanti"
assert w.source_combo.findData("dxcluster") >= 0, "sorgente DX Cluster mancante"
assert w.source_combo.findData("wwff") >= 0, "sorgente WWFF mancante"
assert w.band_checkboxes, "menu bande vuoto"
assert w.spot_list is not None, "lista spot mancante"
assert w.map is not None, "mappa mancante"
assert w.locator_edit is not None, "dialogo impostazioni mancante"
assert w.adif is not None, "log ADIF mancante"
assert w.adif_path_edit is not None, "campo ADIF mancante"
assert w.sound_cb is not None and w.voice_cb is not None, "opzioni audio mancanti"
assert w.voice_engine_combo is not None, "selettore voce mancante"
assert w.voice_engine_combo.count() == 2, "motori vocali mancanti"
assert w.voice_engine_status is not None, "stato voce mancante"
assert w.voice_engine_status.text(), "stato voce vuoto"

# Impostazioni a schede laterali e menu riorganizzato
assert set(w.settings_pages) == {
    "stazione", "adif", "avvisi", "filtri", "radio", "cluster",
    "sorgenti", "aggiornamenti", "guida"}, "pagine impostazioni mancanti"
assert w.settings_stack.count() == len(w.settings_pages), \
    "schede impostazioni non allineate"
w._show_settings_page("radio")
assert w.settings_stack.currentIndex() == w.settings_pages["radio"], \
    "selezione pagina Radio errata"
assert w.settings_list.currentRow() == w.settings_pages["radio"], \
    "barra laterale non sincronizzata"
assert w.new_spots_action is not None and w.rig_action is not None, \
    "menu Filtri/Radio incompleto"
assert w.new_spots_cb.parent() is not None, "filtro spot nuovi fuori pagina"
# Il toggle del menu deve restare sincronizzato con la casella nelle impostazioni
_prev_new_spots = w.new_spots_cb.isChecked()
w.new_spots_action.setChecked(not _prev_new_spots)
assert w.new_spots_cb.isChecked() is (not _prev_new_spots), \
    "menu Filtri e impostazioni non sincronizzati"
w.new_spots_action.setChecked(_prev_new_spots)
w.alert_sounds.set_voice_engine("piper")
assert w.alert_sounds._engine_name == "piper", "motore Piper non selezionato"
w.alert_sounds.set_voice_engine("system")
assert w.alert_sounds._engine_name == "system", "motore di sistema non ripristinato"

# Parser ADIF e worked-before (file temporaneo)
import os, tempfile
from adif_log import AdifLog, NEW_BAND, NEW_COUNTRY, WORKED
fd, adi = tempfile.mkstemp(suffix=".adi")
os.close(fd)
with open(adi, "wb") as fh:
    fh.write(b"<ADIF_VER:5>3.1.4<EOH>\n"
             b"<CALL:6>IK1XYZ<BAND:3>20m<MODE:3>FT8<COUNTRY:5>Italy<EOR>\n"
             b"<CALL:5>W1ABC<BAND:3>40m<MODE:3>FT8<EOR>\n")
log = AdifLog()
assert log.load(adi), "ADIF non caricato"
assert log.status_for("IK1XYZ", "20m") == WORKED, "worked-before errato"
assert log.status_for("IK1XYZ", "15m") == NEW_BAND, "nuova banda errata"
assert log.status_for("JA1ABC", "20m") == NEW_COUNTRY, "nuovo DXCC errato"
os.unlink(adi)

# Riconoscimento "ti sta chiamando" nelle decodifiche WSJT-X
from wsjtx_listener import WSJTXListener
call, _grid, mine = WSJTXListener._extract_call_and_grid("W1ABC IZ0FIU -10", "IZ0FIU")
assert call == "W1ABC" and mine, "chiamata a noi non riconosciuta"
call, _grid, mine = WSJTXListener._extract_call_and_grid("CQ IK1XYZ JN45", "IZ0FIU")
assert call == "IK1XYZ" and not mine, "CQ scambiato per chiamata"
# Diretto a un'altra stazione: il DX da chiamare è il mittente (2ª parola),
# come nel doppio clic di WSJT-X ('IK1XYZ OD5ZZ -05' -> OD5ZZ, non IK1XYZ)
call, _grid, mine = WSJTXListener._extract_call_and_grid("IK1XYZ OD5ZZ -05", "IZ0FIU")
assert call == "OD5ZZ" and not mine, "DX errato su messaggio diretto ad altri"
call, _grid, mine = WSJTXListener._extract_call_and_grid("CQ DX OD5ZZ JO32", "IZ0FIU")
assert call == "OD5ZZ", "CQ DX non riconosciuto"

# Dialogo passaggi satelliti (con posizione di prova)
w.user_lat, w.user_lng = 41.9, 12.5
w._open_passes_dialog()
assert w.passes_dialog is not None and w.passes_dialog.table is not None, "dialogo passaggi mancante"
w.passes_dialog.close()

# Scheda completa dei dati solari e della propagazione
from solar_provider import SolarData
from solar_dialog import SolarDetailsDialog
sample = SolarData(
    ok=True, sfi=114, a_index=5, k_index=1, sunspots=70, xray="B6.2",
    solarwind="440.4", signal_noise="S0-S1", aurora=1,
    updated=" 03 Dec 2026 1959 GMT",
    band_conditions={"80m-40m Day": "Fair", "80m-40m Night": "Good"})
dlg = SolarDetailsDialog(sample, w)
assert dlg.updated_label.text() == "Ultimo aggiornamento alle 03 Dec 19:59 GMT", "data solare errata"
assert dlg._band_labels[("80m-40m", "Day")].text() == "Fair", "condizioni banda errate"
assert dlg._value_labels["aurora"].text() == "1", "aurora mancante"
dlg.close()

# La scheda si apre cliccando il pannello compatto
from PySide6.QtTest import QTest
w.solar_dashboard._last = sample
QTest.mouseClick(w.solar_dashboard, Qt.LeftButton)
assert w.solar_dashboard._dialog is not None, "scheda solare non creata"
assert w.solar_dashboard._dialog.isVisible(), "scheda solare non aperta"
w.solar_dashboard._dialog.close()

# Il menu satelliti si popola con i TLE in cache (se presente)
from satellite_provider import SatelliteProvider
tles = SatelliteProvider()._parse(
    open(SatelliteProvider.CACHE_FILE, encoding="utf-8").read()
) if __import__("os").path.exists(SatelliteProvider.CACHE_FILE) else []
if tles:
    w._populate_sat_menu(tles)
    assert w.sat_checkboxes, "menu satelliti non popolato"
    assert w.selected_sats, "nessun satellite selezionato di default"
    print(f"   satelliti: {len(w.sat_checkboxes)} in elenco, selezionati {len(w.selected_sats)}")

# Client Hamlib rigctld, provato contro un server finto locale
import socket as _socket
import threading as _threading
from rig_control import RigClient, RigError, hamlib_mode


class _FakeRigctld:
    """Minimo rigctld TCP per verificare il protocollo senza radio."""

    def __init__(self):
        self.sock = _socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.freq = 14_074_000
        self.ptt = 0
        self.modes = []
        self.alive = True
        self.supports_version = True
        self.reject_modes = set()
        _threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while self.alive:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            _threading.Thread(target=self._handle, args=(conn,),
                              daemon=True).start()

    def _handle(self, conn):
        with conn:
            buf = b""
            while True:
                chunk = conn.recv(1024)
                if not chunk:
                    return
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    cmd = line.decode("ascii", "replace").strip()
                    if cmd == "v":
                        reply = ("Hamlib finto 4.7.2\n"
                                 if self.supports_version else "RPRT -11\n")
                    elif cmd == "f":
                        reply = f"{self.freq}\n"
                    elif cmd == "t":
                        reply = f"{self.ptt}\n"
                    elif cmd.startswith("F "):
                        self.freq = int(cmd[2:])
                        reply = "RPRT 0\n"
                    elif cmd.startswith("M "):
                        mode = cmd[2:].split()[0]
                        if mode in self.reject_modes:
                            reply = "RPRT -11\n"
                        else:
                            self.modes.append(cmd[2:])
                            reply = "RPRT 0\n"
                    else:
                        reply = "RPRT -1\n"
                    conn.sendall(reply.encode())

    def close(self):
        self.alive = False
        try:
            self.sock.close()
        except OSError:
            pass


srv = _FakeRigctld()
cli = RigClient("127.0.0.1", srv.port, timeout=1.0)
assert cli.get_freq() == 14_074_000, "lettura frequenza rigctld errata"
cli.set_freq(7_074_000)
assert srv.freq == 7_074_000, "scrittura frequenza rigctld errata"
assert cli.get_ptt() is False, "lettura PTT errata"
cli.set_mode("USB")
assert srv.modes and srv.modes[-1].startswith("USB"), "invio modo errato"
assert "Hamlib finto" in cli.test(), "test connessione rigctld errato"
srv.supports_version = False
assert "MHz" in cli.test() and "Hamlib" not in cli.test(), \
    "test troppo severo con versione non disponibile"
srv.supports_version = True
srv.ptt = 1
assert cli.get_ptt() is True, "PTT in trasmissione non rilevato"
srv.close()
_probe = _socket.socket()
_probe.bind(("127.0.0.1", 0))
_free_port = _probe.getsockname()[1]
_probe.close()
try:
    RigClient("127.0.0.1", _free_port, timeout=0.3).get_freq()
    raise AssertionError("connessione a rigctld assente non segnalata")
except RigError:
    pass
assert hamlib_mode("FT8", 14.074) == "PKTUSB", "modo digitale errato"
assert hamlib_mode("CW", 7.0) == "CW", "modo CW errato"
assert hamlib_mode("SSB", 3.7) == "LSB", "modo SSB errato"
assert w.btn_tune is not None, "pulsante sintonizzazione mancante"
assert w.rig_cb is not None and w.rig_test_btn is not None, "impostazioni radio mancanti"

# Sintonizzazione completa dal doppio clic, con server finto
import time as _time
from PySide6.QtCore import QSettings as _QS
_srv = _FakeRigctld()
_qs = _QS()
_prev_rig = {k: _qs.value(k) for k in
             ("rig/enabled", "rig/host", "rig/port", "rig/set_mode")}
_qs.setValue("rig/enabled", True)
_qs.setValue("rig/host", "127.0.0.1")
_qs.setValue("rig/port", _srv.port)
_qs.setValue("rig/set_mode", True)
_srv.reject_modes = {"PKTUSB"}


class _Spot:
    dx_call = "LZ73TRC"
    freq_khz = 14074.0
    mode = "FT8"


def _wait_rig():
    deadline = _time.time() + 5
    while w._rig_busy and _time.time() < deadline:
        app.processEvents()
        _time.sleep(0.02)
    app.processEvents()
    return _time.time() < deadline


w.spot_list.spot_activated.emit(_Spot())
assert _wait_rig(), "sintonizzazione bloccata"
assert _srv.freq == 14_074_000, "frequenza non inviata alla radio"
assert "LZ73TRC" in w.status_rig.text(), "esito sintonizzazione non mostrato"
assert _srv.modes and _srv.modes[-1].startswith("USB"), \
    "fallback USB-D → USB non riuscito"

# In trasmissione non si deve cambiare frequenza
_srv.ptt = 1
_prev_freq = _srv.freq


class _Spot2(_Spot):
    freq_khz = 7074.0


w._tune_radio(_Spot2())
assert _wait_rig(), "blocco PTT bloccato"
assert _srv.freq == _prev_freq, "frequenza cambiata durante la trasmissione"
assert "trasmissione" in w.statusBar().currentMessage(), "blocco PTT non segnalato"
_srv.close()
for _k, _v in _prev_rig.items():
    if _v is None:
        _qs.remove(_k)
    else:
        _qs.setValue(_k, _v)

# Controllo aggiornamenti: confronto versioni e preferenza
from update_check import parse_version, is_newer
assert parse_version("v2.3.1") == (2, 3, 1), "versione release non interpretata"
assert is_newer("v2.3.1", "2.2.0"), "nuova release non rilevata"
assert not is_newer("v2.2.0", "2.2.0"), "stessa release segnalata come nuova"
assert not is_newer("v2.1.9", "2.2.0"), "release vecchia segnalata come nuova"
assert w.updates_cb is not None, "opzione aggiornamenti mancante"
_prev_skip = _qs.value("updates/skipped_version")
_qs.setValue("updates/skipped_version", "9.9.9")
w._on_update_available({"version": "9.9.9", "url": ""})  # nessun popup
if _prev_skip is None:
    _qs.remove("updates/skipped_version")
else:
    _qs.setValue("updates/skipped_version", _prev_skip)

# Cambio sorgente Cluster → WSJT-X: le decodifiche non devono essere
# nascoste dai filtri del cluster e la lista deve separare i due blocchi
# con una riga rossa.
from datetime import datetime as _dt, timedelta as _td, timezone as _tz
from models import Spot as _RealSpot
_now = _dt.now(_tz.utc)
_prev_all = list(w.all_spots)
_prev_src = w.data_source
_prev_switches = list(getattr(w, "_source_switches", []))
_prev_bands = {n: cb.isChecked() for n, cb in w.band_checkboxes.items()}
_prev_continent = w.current_continent
for _cb in w.band_checkboxes.values():
    _cb.blockSignals(True)
    _cb.setChecked(False)
w.band_checkboxes["30m"].setChecked(True)
w.current_continent = "EU"
_old = _RealSpot(spotter="SPOTTER", dx_call="OLD1X", freq_khz=10130.0,
                 mode="CW", comment="vecchio spot cluster",
                 timestamp=_now - _td(minutes=10), source="cluster")
_new = _RealSpot(spotter="WSJT-X", dx_call="NEW1X", freq_khz=14074.0,
                 mode="FT8", comment="CQ NEW1X JO32",
                 timestamp=_now - _td(seconds=5), source="wsjtx",
                 wsjtx_message="CQ NEW1X JO32")
w.all_spots = [_old]
w._source_switches = [(_now - _td(minutes=1),
                       "— cambio sorgente: Decodifiche WSJT-X —")]
w.data_source = "wsjtx"
w._on_wsjtx_decode(_new)
w._flush_filter_refresh()
assert _new in w._current_filtered_view(), \
    "decodifica WSJT-X nascosta dai filtri del cluster"
assert w.spot_list.rowCount() == 3, "riga separatore sorgente mancante"
assert w.spot_list._separator_rows, "nessuna riga separatore registrata"
_sep_row = w.spot_list._separator_rows[0]
assert "WSJT-X" in (w.spot_list.item(_sep_row, 0).text() or ""), \
    "testo separatore sorgente errato"
assert w.spot_list._spot_at_row(_sep_row) is None, \
    "la riga separatore non deve corrispondere a uno spot"
assert w.spot_list._spot_at_row(_sep_row + 1) is _old, \
    "mappatura righe dopo il separatore errata"
w.all_spots = _prev_all
w._source_switches = _prev_switches
w.data_source = _prev_src
for _n, _v in _prev_bands.items():
    w.band_checkboxes[_n].blockSignals(True)
    w.band_checkboxes[_n].setChecked(_v)
    w.band_checkboxes[_n].blockSignals(False)
w.current_continent = _prev_continent or None
w._apply_filter()

# Pulsante di pulizia elenco: riparte da zero
assert w.btn_clear_spots is not None, "pulsante pulizia elenco mancante"
_src_before_clear = w.data_source
w.data_source = "wsjtx"  # indipendente dalla sorgente salvata nel profilo
from models import Spot as _SpotCls
w.all_spots = [_SpotCls(spotter="S", dx_call="CLEARME", freq_khz=14074.0,
                        mode="FT8", comment="",
                        timestamp=_dt.now(_tz.utc), source="wsjtx")]
w._apply_filter()
assert w.spot_list.rowCount() >= 1, "spot di prova per pulizia mancante"
w.btn_clear_spots.click()
app.processEvents()
assert w.all_spots == [], "elenco non svuotato dal pulsante"
assert w.spot_list.rowCount() == 0, "tabella non svuotata dal pulsante"
assert w._source_switches == [], "separatori non rimossi alla pulizia"
w.data_source = _src_before_clear
w._apply_filter()

# Colonne della lista: trascinabili e ultima a riempimento
from PySide6.QtWidgets import QHeaderView as _HQ
_hdr = w.spot_list.horizontalHeader()
assert _hdr.sectionResizeMode(1) == _HQ.ResizeMode.Interactive, \
    "colonna DX non ridimensionabile"
assert _hdr.sectionResizeMode(7) == _HQ.ResizeMode.Stretch, \
    "ultima colonna non a riempimento"
assert not _hdr.stretchLastSection(), "stretch ultima sezione ancora attivo"

# Push Telegram/ntfy con HTTP finto (nessuna richiesta reale)
import push_notify as _pn


class _FakeResp:
    def __init__(self, payload=None, status=200):
        self._payload = payload or {"ok": True}
        self.status_code = status

    def json(self):
        return self._payload


_push_calls = []


def _fake_post(url, json=None, timeout=None):
    _push_calls.append((url, json))
    return _FakeResp()


def _fake_get(url, timeout=None):
    _push_calls.append((url, None))
    return _FakeResp({"result": [{"message": {"chat": {"id": 424242}}}] })


_orig_post, _orig_get = _pn.requests.post, _pn.requests.get
_pn.requests.post, _pn.requests.get = _fake_post, _fake_get
_prev_push_chat = _qs.value("push/telegram_chat_id")
try:
    _notifier = _pn.PushNotifier(cooldown_s=0)
    _pspot = _RealSpot(spotter="S", dx_call="PUSH1X", freq_khz=14074.0,
                       mode="FT8", comment="CQ <b>ciao</b>",
                       timestamp=_dt.now(_tz.utc), country="Italia",
                       source="wsjtx")
    _title, _body = _pn.alert_text(_pspot, 2)
    assert "+2 altri spot" in _body, "testo push alert errato"
    _err = _notifier._send_telegram("TOKEN", "123", _title, _body)
    assert _err == "", f"invio Telegram errato: {_err}"
    assert "botTOKEN/sendMessage" in _push_calls[-1][0], "URL Telegram errato"
    assert "&lt;b&gt;" in _push_calls[-1][1]["text"], "escaping HTML Telegram mancante"
    _cid, _cerr = _notifier._resolve_chat_id("TOKEN")
    assert _cid == "424242" and _cerr == "", "rilevazione chat_id errata"
    _err = _notifier._send_ntfy("https://ntfy.sh", "mio-topic",
                                _title, _body, 4)
    assert _err == "", f"invio ntfy errato: {_err}"
    assert _push_calls[-1][0] == "https://ntfy.sh/", "URL ntfy errato"
    assert _push_calls[-1][1]["topic"] == "mio-topic", "topic ntfy errato"
    assert _push_calls[-1][1]["priority"] == 4, "priorità ntfy errata"
    _ok, _msg = _notifier.test("telegram", {"telegram_token": "TOKEN",
                                            "telegram_chat_id": "123"})
    assert _ok, f"prova Telegram errata: {_msg}"
    _ok, _msg = _notifier.test("ntfy", {"ntfy_server": "https://ntfy.sh",
                                        "ntfy_topic": "mio-topic"})
    assert _ok, f"prova ntfy errata: {_msg}"
    _off = {"telegram_enabled": False, "ntfy_enabled": False,
            "telegram_token": "", "telegram_chat_id": "",
            "ntfy_topic": "", "ntfy_server": "https://ntfy.sh"}
    assert _notifier.notify(_title, _body, cfg=_off) == {}, \
        "push inviate con canali disabilitati"
    _on = dict(_off, telegram_enabled=True, telegram_token="TOKEN",
               telegram_chat_id="123")
    _slow = _pn.PushNotifier(cooldown_s=60)
    assert _slow.notify(_title, _body, cfg=_on).get("telegram") == "", \
        "prima push Telegram non inviata"
    assert "saltato" in _slow.notify(_title, _body, cfg=_on).get("all", ""), \
        "throttle push non applicato"
finally:
    _pn.requests.post, _pn.requests.get = _orig_post, _orig_get
    if _prev_push_chat is None:
        _qs.remove("push/telegram_chat_id")
    else:
        _qs.setValue("push/telegram_chat_id", _prev_push_chat)
assert w.telegram_cb is not None and w.ntfy_cb is not None, \
    "opzioni push telefono mancanti"
assert w.push_test_btn is not None, "pulsante prova push mancante"

# QSY rapidi: preset e azioni di menu
assert main.QSY_PRESETS["FT8"]["20m"] == 14074.0, "QSY FT8 20m errato"
assert main.QSY_PRESETS["CW"]["40m"] == 7020.0, "QSY CW 40m errato"
_qsy = main.make_qsy_spot("15m", "FT4")
assert _qsy.freq_khz == 21080.0 and _qsy.mode == "FT4", "spot QSY errato"
assert ("20m", "FT8") in w.qsy_actions, "azione QSY di menu mancante"

# Provider xOTA (SOTA/POTA via Spothole v3): parser su payload campioni
from providers.spothole import XotaProvider as _Xota
_xp = _Xota("POTA")
_xs = _xp._to_spot({
    "dx_call": "W2BY", "de_call": "W2AEW", "freq": 14045000.0,
    "mode": "CW", "comment": "539 in NJ",
    "time_iso": "2026-12-13T16:48:27+00:00", "time": 1797180507.0,
    "dx_latitude": 36.0441, "dx_longitude": -85.5947,
    "dx_country": "United States of America", "de_continent": "NA",
    "activity_refs": [{"id": "US-2934", "name": "Burgess Falls State Park"}],
})
assert _xs is not None and _xs.source == "pota", "fonte POTA errata"
_xs.timestamp = _dt.now(_tz.utc)  # campione fresco (niente filtro "solo nuovi")
assert _xs.freq_khz == 14045.0 and _xs.lat == 36.0441, "spot POTA errato"
assert "US-2934" in _xs.comment, "riferimento parco assente nel commento"
assert _xs.timestamp.year == 2026, "timestamp xOTA errato"

# Filtro continente: non deve nascondere gli spot SOTA/POTA
_prev_src2 = w.data_source
_prev_bands2 = {n: cb.isChecked() for n, cb in w.band_checkboxes.items()}
for _cb in w.band_checkboxes.values():
    _cb.blockSignals(True)
    _cb.setChecked(True)
    _cb.blockSignals(False)
w.data_source = "pota"
w.current_continent = "EU"
_prev_mode_x = w.current_mode
w.current_mode = None  # il profilo può avere un filtro modo salvato
w.all_spots = [_xs]
assert _xs in w._current_filtered_view(), \
    "spot POTA nascosto dal filtro continente"
w.all_spots = _prev_all
w.data_source = _prev_src
w.current_continent = _prev_continent or None
w.current_mode = _prev_mode_x
for _n, _v in _prev_bands2.items():
    w.band_checkboxes[_n].blockSignals(True)
    w.band_checkboxes[_n].setChecked(_v)
    w.band_checkboxes[_n].blockSignals(False)
w._apply_filter()

# Avviso AOS: una sola notifica entro i 10 minuti dal passaggio
from satellite_passes import SatellitePass as _SatPass
_prev_aos = _qs.value("satellites/aos_alerts")
_qs.setValue("satellites/aos_alerts", True)
_fake_pass = _SatPass(
    satellite="ISS (ZARYA)", aos=_dt.now(_tz.utc) + _td(minutes=5),
    los=_dt.now(_tz.utc) + _td(minutes=15),
    max_time=_dt.now(_tz.utc) + _td(minutes=10), max_elevation=42.0,
    aos_azimuth=270.0, los_azimuth=80.0, max_azimuth=10.0)
w._next_passes_soon = lambda: [_fake_pass]
_plays = []
_spoken = []
_prev_play = w.alert_sounds.play
w.alert_sounds.play = lambda kind="alert": _plays.append(kind)
_prev_speak = w.alert_sounds.speak
w.alert_sounds.speak = lambda text: _spoken.append(text)
_prev_push_async = w.push_notifier.notify_async
w.push_notifier.notify_async = lambda *a, **k: _plays.append("push")
try:
    w._check_satellite_aos()
    assert len(_plays) == 2, "avviso AOS (suono+push) non emesso"
    assert _spoken == ["Passaggio I. Esse. Esse. tra 5 minuti"], \
        f"voce AOS non scandita bene: {_spoken}"
    w._check_satellite_aos()
    assert len(_plays) == 2, "avviso AOS ripetuto"
    assert len(_spoken) == 1, "voce AOS ripetuta"
finally:
    w.alert_sounds.play = _prev_play
    w.alert_sounds.speak = _prev_speak
    w.push_notifier.notify_async = _prev_push_async
    del w._next_passes_soon
    if _prev_aos is None:
        _qs.remove("satellites/aos_alerts")
    else:
        _qs.setValue("satellites/aos_alerts", _prev_aos)
assert w.aos_action is not None, "azione AOS mancante nel menu Satelliti"

# Nomi dei satelliti pronunciabili (l'ISS non deve diventare "IS")
from satellite_provider import spoken_satellite_name as _spk
assert _spk("ISS (ZARYA)") == "I. Esse. Esse.", "ISS non scandita"
assert _spk("SAUDISAT 1C (SO-50)") == "S O 50", "designazione SO-50 errata"
assert _spk("FUNCUBE-1 (AO-73)") == "A O 73", "designazione AO-73 errata"
assert _spk("RS-44 & BREEZE-KM R/B") == "R S 44", "secondo oggetto non scartato"
assert _spk("METEOR M2") == "METEOR M 2", "M2 non separato"
assert _spk("NOAA 15") == "N O A A 15", "NOAA non scandito"
assert _spk("XW-3 (CAS-9)") == "C A S 9", "CAS-9 non scandito"
assert _spk("KKS-1 (KISEKI)") == "K K S 1", "alias tra parentesi non gestito"
assert _spk("") == "" and _spk(None) == "", "nome satellite vuoto errato"

# Voce Piper: richieste ravvicinate non si sovrappongono e non si troncano
import tempfile as _tf2, shutil as _sh2, time as _tm2, wave as _wave2
from pathlib import Path as _Path2
import alerts_audio as _aa
from alerts_audio import AlertSounds as _AS
_tmp_voice = _tf2.mkdtemp(prefix="dxcm_voice_")
_prev_cache = _aa.piper_voice.CACHE_DIR
_prev_avail = _aa.piper_voice.available
_prev_engine_getter = _aa.piper_voice.get_engine
_prev_play_ext = _AS._play_external
_aa.piper_voice.CACHE_DIR = _Path2(_tmp_voice)
_aa.piper_voice.available = lambda: True


class _FakePiper:
    def __init__(self):
        self.calls = []

    def synthesize(self, text, path, volume=1.0):
        self.calls.append((text, str(path)))
        _tm2.sleep(0.15)
        with _wave2.open(str(path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(22050)
            wf.writeframes(b"\x00\x00" * 2205)
        return True


_fp = _FakePiper()
_aa.piper_voice.get_engine = lambda: _fp
_events = []


class _FakeProc:
    def __init__(self, path):
        self.path = path

    def poll(self):
        return None

    def terminate(self):
        _events.append(("stop", self.path))


def _fake_play(path):
    _events.append(("play", path))
    return _FakeProc(path)


_AS._play_external = staticmethod(_fake_play)
_asnd = _AS()
_asnd._engine_name = "piper"
try:
    _asnd.speak("prima frase")
    _asnd.speak("seconda frase")
    _tm2.sleep(0.8)
    _plays_v = [p for k, p in _events if k == "play"]
    assert len(_plays_v) == 1, f"voci Piper sovrapposte: {_events}"
    assert _plays_v[0].endswith("voice-2.wav"), \
        f"riprodotta una richiesta superata: {_plays_v}"
    assert _fp.calls and _fp.calls[-1][0] == "seconda frase", \
        "sintesi della richiesta superata non scartata"
    assert not os.path.exists(os.path.join(_tmp_voice, "voice-1.wav")), \
        "WAV della richiesta superata non eliminato"
    _asnd.speak("terza frase")
    _tm2.sleep(0.6)
    _plays_v = [p for k, p in _events if k == "play"]
    assert len(_plays_v) == 2 and _plays_v[-1].endswith("voice-3.wav"), \
        f"seconda frase Piper non riprodotta: {_events}"
    assert ("stop", _plays_v[0]) in _events, \
        "voce precedente non fermata prima della nuova"
    assert _asnd._piper_proc is not None and \
        _asnd._piper_proc.path.endswith("voice-3.wav"), "processo corrente errato"
finally:
    _asnd._stop_piper()
    if hasattr(_asnd, "_piper_proc") and _asnd._piper_proc is not None:
        _asnd._piper_proc.terminate()
    _AS._play_external = _prev_play_ext
    _aa.piper_voice.get_engine = _prev_engine_getter
    _aa.piper_voice.available = _prev_avail
    _aa.piper_voice.CACHE_DIR = _prev_cache
    _sh2.rmtree(_tmp_voice, ignore_errors=True)

# Chiusura: AlertSounds.stop() termina i processi audio/voce esterni
_asnd_stop = _AS()
_proc_ext = _asnd_stop._spawn_external(
    [sys.executable, "-c", "import time; time.sleep(30)"])
assert _proc_ext is not None and _proc_ext.poll() is None, \
    "processo esterno audio non avviato"
_asnd_stop.stop()
assert _asnd_stop._closed and not _asnd_stop._external_procs, \
    "AlertSounds.stop() non segna lo stato chiuso"
assert _proc_ext.poll() is not None, \
    "AlertSounds.stop() non termina i processi audio/voce esterni"
assert _asnd_stop._spawn_external(
    [sys.executable, "-c", "pass"]) is None, \
    "processo avviato dopo lo stop"

# Reply WSJT-X: parsing decodifica con campi grezzi e datagramma Reply
import struct as _struct
from wsjtx_listener import (WSJTXListener as _WL,
                            _QtDataStreamReader as _Reader,
                            build_reply_datagram as _build_reply)


def _qs(text):
    raw = text.encode("utf-8")
    return _struct.pack(">I", len(raw)) + raw


_decode = bytearray()
_decode += _struct.pack(">III", 0xADBCCBDA, 3, 2)
_decode += _qs("WSJT-X")
_decode += _struct.pack(">B", 1)                      # new
_decode += _struct.pack(">I", 3723000)                # time ms
_decode += _struct.pack(">i", -12)                    # snr
_decode += _struct.pack(">d", 0.3)                    # dt
_decode += _struct.pack(">I", 625)                    # df
_decode += _qs("~")                                   # mode FT8 via tx_mode
_decode += _qs("CQ PD7BB JO32")
_decode += _struct.pack(">B", 1)                      # low confidence
_decode += _struct.pack(">B", 0)                      # off air

_listener = _WL(port=0, my_call="IZ0FIU")
_listener.dial_hz = 14_074_000
_listener.tx_mode = "FT8"
_listener.de_call = "IZ0FIU"
_got = []
_listener.decode_received.connect(_got.append)
_listener._parse(bytes(_decode))
assert len(_got) == 1, "decodifica di prova non analizzata"
_rspot = _got[0]
assert _rspot.can_reply, "campi grezzi Reply incompleti"
assert _rspot.wsjtx_message == "CQ PD7BB JO32", "messaggio grezzo errato"
assert _rspot.wsjtx_df == 625 and _rspot.wsjtx_snr == -12, "df/snr errati"
assert _rspot.wsjtx_low_confidence is True, "low-confidence non catturato"
assert _rspot.mode == "FT8", "modo risolto errato"

_reply_bytes = _build_reply(_rspot)
_rr = _Reader(_reply_bytes)
assert _rr.u32() == 0xADBCCBDA and _rr.u32() == 3 and _rr.u32() == 4, \
    "intestazione Reply errata"
assert _rr.string() == "WSJT-X", "id Reply errato"
assert _rr.u32() == 3723000, "time Reply errato"
assert _rr.i32() == -12, "snr Reply errato"
assert abs(_rr.f64() - 0.3) < 1e-9, "dt Reply errato"
assert _rr.u32() == 625, "df Reply errato"
assert _rr.string() == "~", "modo Reply errato (deve essere quello grezzo)"
assert _rr.string() == "CQ PD7BB JO32", "messaggio Reply errato"
assert _rr.bool_() is True, "low-confidence Reply errato"
assert _rr.remaining() == 1 and _rr._take(1)[0] == 0, "modifiers Reply errati"


class _FakeUdp:
    def __init__(self):
        self.sent = []

    def writeDatagram(self, data, addr, port):
        self.sent.append((bytes(data), port))
        return len(data)


_fake_udp = _FakeUdp()
_listener._reply_socket = _fake_udp
_listener._peer_port = 54321
assert _listener.send_reply(_rspot) is True, "invio Reply fallito"
assert _fake_udp.sent and _fake_udp.sent[0][1] == 54321, \
    "Reply non diretto alla porta effimera di WSJT-X"
# Paese/entità DXCC anche per le decodifiche WSJT-X (come per il cluster)
assert _rspot.country == "Netherlands", \
    f"paese WSJT-X non risolto: {_rspot.country!r}"
assert _rspot.lat is not None and abs(_rspot.lat - 52.2) < 1.0, \
    "coordinate da locator WSJT-X errate"
_cluster_spot = _RealSpot(spotter="S", dx_call="OLD1X", freq_khz=10130.0,
                          mode="CW", comment="",
                          timestamp=_dt.now(_tz.utc), source="cluster")
assert _listener.send_reply(_cluster_spot) is False, \
    "Reply accettato per spot non WSJT-X"

# Anche i QSO in corso (messaggi diretti) sono decodificati e mostrati:
# "DESTINATARIO TRASMETTITORE report" -> il nominativo ricevuto è quello
# di destra (il trasmettitore).
_qso_decode = bytearray()
_qso_decode += _struct.pack(">III", 0xADBCCBDA, 3, 2)
_qso_decode += _qs("WSJT-X")
_qso_decode += _struct.pack(">B", 1)
_qso_decode += _struct.pack(">I", 3724500)
_qso_decode += _struct.pack(">i", -10)
_qso_decode += _struct.pack(">d", 0.2)
_qso_decode += _struct.pack(">I", 1200)
_qso_decode += _qs("~")
_qso_decode += _qs("W1ABC K1XYZ -10")
_qso_decode += _struct.pack(">B", 0)
_qso_decode += _struct.pack(">B", 0)
_got.clear()
_listener._parse(bytes(_qso_decode))
assert len(_got) == 1, "QSO in corso WSJT-X non decodificato"
assert _got[0].dx_call == "K1XYZ", \
    f"QSO in corso: atteso il nominativo di destra K1XYZ, got {_got[0].dx_call}"
assert _got[0].wsjtx_message == "W1ABC K1XYZ -10", \
    "messaggio QSO in corso errato"
assert _got[0].country == "United States", \
    f"paese QSO in corso WSJT-X non risolto: {_got[0].country!r}"
_qso_spot = _got[0]
_listener.stop()

assert not hasattr(w, "btn_reply") \
    and not hasattr(w, "btn_wsjtx_tx") \
    and not hasattr(w, "btn_wsjtx_halt"), \
    "tasti Reply/TX espliciti non rimossi (resta solo il doppio clic)"
# La barra del selettore CQ/QSO compare solo nella sorgente WSJT-X
_ws_old_src = w.data_source
try:
    w.data_source = "wsjtx"
    w._refresh_wsjtx_controls()
    assert not w.wsjtx_bar.isHidden(), "barra selettore WSJT-X non mostrata"
    w.data_source = "cluster"
    w._refresh_wsjtx_controls()
    assert w.wsjtx_bar.isHidden(), "barra WSJT-X visibile fuori sorgente"
finally:
    w.data_source = _ws_old_src
    w._refresh_wsjtx_controls()
assert w.rig_reply_cb is not None, "opzione Reply nelle impostazioni mancante"
# Selettore WSJT-X: Tutti (CQ + QSO) / Solo CQ-QRZ
assert w.wsjtx_filter_combo is not None, "selettore CQ/Tutti mancante"
assert w.wsjtx_filter_combo.findData("all") >= 0 \
    and w.wsjtx_filter_combo.findData("cq") >= 0, \
    "voci selettore WSJT-X mancanti"
assert w._wsjtx_message_is_cq(_rspot), "CQ non riconosciuto"
assert not w._wsjtx_message_is_cq(_qso_spot), \
    "QSO in corso scambiato per CQ"
_sel_qs = _QS()
_sel_old_val = _sel_qs.value("filters/wsjtx_only_cq", None)
_sel_old_idx = w.wsjtx_filter_combo.currentIndex()
_sel_state = {
    "src": w.data_source, "spots": list(w.all_spots),
    "hidden": set(w.hidden_calls), "search": w.search_edit.text(),
    "work": w.work_combo.currentIndex(),
    "new": w.new_spots_cb.isChecked(),
}
try:
    # Verifica reale del filtro: Tutti mostra CQ + QSO in corso,
    # Solo CQ mostra soltanto i CQ/QRZ.
    w.data_source = "wsjtx"
    w.all_spots = [_rspot, _qso_spot]
    w.hidden_calls = set()
    w.search_edit.blockSignals(True); w.search_edit.setText("")
    w.search_edit.blockSignals(False)
    w.work_combo.blockSignals(True); w.work_combo.setCurrentIndex(0)
    w.work_combo.blockSignals(False)
    w.new_spots_cb.blockSignals(True); w.new_spots_cb.setChecked(False)
    w.new_spots_cb.blockSignals(False)
    w.wsjtx_filter_combo.blockSignals(True)
    w.wsjtx_filter_combo.setCurrentIndex(
        w.wsjtx_filter_combo.findData("all"))
    w.wsjtx_filter_combo.blockSignals(False)
    assert _rspot in w._current_filtered_view() \
        and _qso_spot in w._current_filtered_view(), \
        "Tutti non mostra CQ e QSO in corso"
    w.wsjtx_filter_combo.setCurrentIndex(
        w.wsjtx_filter_combo.findData("cq"))
    assert _sel_qs.value("filters/wsjtx_only_cq", False, type=bool) is True, \
        "filtro Solo CQ non salvato"
    _view_cq = w._current_filtered_view()
    assert _rspot in _view_cq and _qso_spot not in _view_cq, \
        "Solo CQ non nasconde i QSO in corso"
    w.wsjtx_filter_combo.setCurrentIndex(
        w.wsjtx_filter_combo.findData("all"))
    assert _sel_qs.value("filters/wsjtx_only_cq", True, type=bool) is False, \
        "filtro Tutti non salvato"
finally:
    w.wsjtx_filter_combo.blockSignals(True)
    w.wsjtx_filter_combo.setCurrentIndex(_sel_old_idx)
    w.wsjtx_filter_combo.blockSignals(False)
    w.data_source = _sel_state["src"]
    w.all_spots = _sel_state["spots"]
    w.hidden_calls = _sel_state["hidden"]
    w.search_edit.blockSignals(True)
    w.search_edit.setText(_sel_state["search"])
    w.search_edit.blockSignals(False)
    w.work_combo.blockSignals(True)
    w.work_combo.setCurrentIndex(_sel_state["work"])
    w.work_combo.blockSignals(False)
    w.new_spots_cb.blockSignals(True)
    w.new_spots_cb.setChecked(_sel_state["new"])
    w.new_spots_cb.blockSignals(False)
    if _sel_old_val is None:
        _sel_qs.remove("filters/wsjtx_only_cq")
    else:
        _sel_qs.setValue("filters/wsjtx_only_cq", _sel_old_val)
_prev_listener = w.wsjtx_listener
w.wsjtx_listener = _listener
try:
    assert w._reply_wsjtx(_cluster_spot) is False, \
        "Reply accettato per spot cluster"
    assert w._reply_wsjtx(_rspot) is True, "Reply WSJT-X fallito"
finally:
    w.wsjtx_listener = _prev_listener

# Ponte UDP sempre attivo: il listener inoltra i datagrammi (anche a fine
# QSO) ai destinatari configurati, e in modalità Cluster li ascolta senza
# mostrarli. Isolato su porte effimere, nessun traffico reale.
from PySide6.QtNetwork import QUdpSocket as _QUdp, QHostAddress as _QHAddr
_recv = _QUdp()
_recv.bind(_QHAddr("127.0.0.1"), 0)
_recv_port = _recv.localPort()
_relay_listener = _WL(port=0, relay_targets=[("127.0.0.1", _recv_port)])
_logged = (_struct.pack(">III", 0xADBCCBDA, 3, 12) + _qs("WSJT-X")
           + _qs("<call:7>IZ0FIU<eor>"))
_sender = _QUdp()
_sender.writeDatagram(_logged, _QHAddr("127.0.0.1"),
                      _relay_listener.socket.localPort())
_deadline = _time.time() + 4
while _time.time() < _deadline and not _recv.hasPendingDatagrams():
    app.processEvents()
    _time.sleep(0.02)
assert _recv.hasPendingDatagrams(), "datagramma non inoltrato dal ponte"
_got_bytes = bytes(_recv.receiveDatagram().data())
assert _got_bytes == _logged, "datagramma inoltrato diverso dall'originale"
_relay_listener.stop()
_recv.close()
_sender.close()

_prev_ds = w.data_source
_prev_label = w.source_status_label.text()
_starts = []
_orig_start = w._start_wsjtx_listener
_orig_refresh = w.refresh
w._start_wsjtx_listener = lambda: _starts.append(1)
w.refresh = lambda: None
try:
    w._activate_source("cluster")
    assert len(_starts) == 1, "listener non avviato in modalità Cluster"
    w._activate_source("pota")
    assert len(_starts) == 2, "listener non avviato in modalità POTA"
finally:
    w._start_wsjtx_listener = _orig_start
    w.refresh = _orig_refresh
w.data_source = "cluster"
_before_spots = list(w.all_spots)
w._on_wsjtx_decode(_rspot)
assert list(w.all_spots) == _before_spots, \
    "decodifica mostrata fuori dalla vista WSJT-X"
w.source_status_label.setText(_prev_label)
w._on_wsjtx_status({"dial_hz": 14_074_000, "dx_call": "TEST1X"})
assert w.source_status_label.text() == _prev_label, \
    "etichetta sorgente sovrascritta fuori dalla vista WSJT-X"
w.data_source = _prev_ds
w._apply_filter()

# Ponte autonomo udp_bridge.py come processo separato: inoltra i datagrammi
# WSJT-X a WavelogGate e alla vista, e i Reply alla porta effimera WSJT-X.
import socket as _sock
import subprocess as _subprocess


def _free_port():
    _s = _sock.socket(_sock.AF_INET, _sock.SOCK_DGRAM)
    _s.bind(("127.0.0.1", 0))
    _p = _s.getsockname()[1]
    _s.close()
    return _p


_p_listen, _p_wlg, _p_disp, _p_ctrl = (_free_port(), _free_port(),
                                      _free_port(), _free_port())
_rx_wlg = _sock.socket(_sock.AF_INET, _sock.SOCK_DGRAM)
_rx_wlg.bind(("127.0.0.1", _p_wlg))
_rx_wlg.settimeout(3)
_rx_disp = _sock.socket(_sock.AF_INET, _sock.SOCK_DGRAM)
_rx_disp.bind(("127.0.0.1", _p_disp))
_rx_disp.settimeout(3)
_tx = _sock.socket(_sock.AF_INET, _sock.SOCK_DGRAM)
_tx.bind(("127.0.0.1", 0))
_tx.settimeout(3)
_bridge = _subprocess.Popen(
    [sys.executable, "udp_bridge.py", "--listen", str(_p_listen),
     "--waveloggate", f"127.0.0.1:{_p_wlg}", "--display",
     f"127.0.0.1:{_p_disp}", "--control", str(_p_ctrl)],
    stdout=_subprocess.PIPE, stderr=_subprocess.STDOUT, text=True)
try:
    _time.sleep(0.7)
    assert _bridge.poll() is None, "udp_bridge non avviato"
    _tx.sendto(_logged, ("127.0.0.1", _p_listen))
    assert _rx_wlg.recvfrom(65536)[0] == _logged, \
        "ponte: WavelogGate non ha ricevuto il datagramma"
    assert _rx_disp.recvfrom(65536)[0] == _logged, \
        "ponte: copia vista non ricevuta"
    _tx.sendto(_reply_bytes, ("127.0.0.1", _p_ctrl))
    assert _tx.recvfrom(65536)[0] == _reply_bytes, \
        "ponte: Reply non rimandato al mittente WSJT-X"
finally:
    _bridge.terminate()
    try:
        _bridge.wait(timeout=5)
    except Exception:
        _bridge.kill()
    _rx_wlg.close(); _rx_disp.close(); _tx.close()

# Socket vista nel listener: copia dal ponte accettata senza aggiornare
# il peer WSJT-X; il Reply va allora alla porta di controllo del ponte.
_disp_port = _free_port()
_listener2 = _WL(port=0, my_call="IZ0FIU", display_port=_disp_port,
                 bridge_port=2241)
_listener2.dial_hz = 14_074_000
_listener2.tx_mode = "FT8"
_listener2.de_call = "IZ0FIU"
_got2 = []
_listener2.decode_received.connect(_got2.append)
_sender2 = _QUdp()
_sender2.writeDatagram(bytes(_decode), _QHAddr("127.0.0.1"), _disp_port)
_deadline = _time.time() + 4
while _time.time() < _deadline and not _got2:
    app.processEvents()
    _time.sleep(0.02)
assert _got2 and _got2[0].can_reply, "copia vista dal ponte non analizzata"
assert _listener2._via_bridge is True, "via_bridge non impostato"
assert _listener2._peer_port == 0, "peer aggiornato dalla copia vista"
_fake_udp2 = _FakeUdp()
_listener2._reply_socket = _fake_udp2
assert _listener2.send_reply(_got2[0]) is True, "Reply via ponte fallito"
assert _fake_udp2.sent and _fake_udp2.sent[0][1] == 2241, \
    "Reply non diretto alla porta di controllo del ponte"
_listener2.stop()
_sender2.close()

# Installazione guidata del ponte autonomo (Linux, HOME temporanea)
import os
import shutil
import tempfile as _tempfile
from pathlib import Path
import bridge_install as _bi

_tmp_home = _tempfile.mkdtemp(prefix="dxcm_home_")
_prev_home_env = os.environ.get("HOME")
_prev_xdg = os.environ.pop("XDG_DATA_HOME", None)
os.environ["HOME"] = _tmp_home
_systemctl_calls = []
_orig_sub_run = _bi.subprocess.run


class _FakeCompleted:
    returncode = 0
    stdout = ""
    stderr = ""


def _fake_run(cmd, **kw):
    _systemctl_calls.append(cmd)
    return _FakeCompleted()


_bi.subprocess.run = _fake_run
try:
    _ok_i, _msg_i = _bi.install_linux()
    assert _ok_i, f"installazione ponte (Linux) fallita: {_msg_i}"
    _copied = Path(_tmp_home) / ".local/share/DXClusterMap/udp_bridge.py"
    assert _copied.is_file(), "udp_bridge.py non copiato in posizione stabile"
    _unit = Path(_tmp_home) / ".config/systemd/user/dxcm-bridge.service"
    _auto = Path(_tmp_home) / ".config/autostart/dxcm-bridge.desktop"
    if shutil.which("systemctl"):
        assert _unit.is_file(), "unit systemd del ponte non creata"
        assert str(_copied) in _unit.read_text(encoding="utf-8"), \
            "ExecStart del ponte errato"
        assert _systemctl_calls and _systemctl_calls[0][1:] == \
            ["--user", "daemon-reload"], "daemon-reload non chiamato"
    else:
        assert _auto.is_file(), "autostart del ponte non creato"
finally:
    _bi.subprocess.run = _orig_sub_run
    if _prev_home_env is None:
        os.environ.pop("HOME", None)
    else:
        os.environ["HOME"] = _prev_home_env
    if _prev_xdg is not None:
        os.environ["XDG_DATA_HOME"] = _prev_xdg
assert w.bridge_install_btn is not None, "pulsante ponte autonomo mancante"

# ===== Gruppo 1: bande VHF/UHF, ricerca/nascosti, Da lavorare, clic mappa, mappa locale =====
_g1_qs = _QS()
from models import (BANDS as _G1_BANDS, BAND_COLORS as _G1_COLORS,
                    band_from_freq as _g1_band, spot_matches_search as _g1_search)
from adif_log import WORK_FILTERS as _G1_WORK, matches_work_filter as _g1_wmatch

# 1) Bande 4 m, 2 m, 70 cm, 23 cm coerenti con nomi ADIF, colori e QSY
assert ("4m", 70000, 70500) in _G1_BANDS, "banda 4m mancante"
assert ("2m", 144000, 148000) in _G1_BANDS, "banda 2m mancante"
assert ("70cm", 430000, 440000) in _G1_BANDS, "banda 70cm mancante"
assert ("23cm", 1240000, 1300000) in _G1_BANDS, "banda 23cm mancante"
assert _g1_band(70154.0) == "4m", "banda 4m non riconosciuta"
assert _g1_band(144174.0) == "2m", "banda 2m non riconosciuta"
assert _g1_band(432200.0) == "70cm", "banda 70cm non riconosciuta"
assert _g1_band(1296100.0) == "23cm", "banda 23cm non riconosciuta"
assert _g1_band(27185.0) == "?", "frequenza CB non deve essere banda radioamatoriale"
for _bn, _bl, _bh in _G1_BANDS:
    assert _bn in _G1_COLORS, f"colore mancante per {_bn}"
assert main.QSY_PRESETS["FT8"]["2m"] == 144174.0, "QSY FT8 2m errato"
assert main.QSY_PRESETS["CW"]["70cm"] == 432050.0, "QSY CW 70cm errato"
assert ("2m", "FT8") in w.qsy_actions and ("70cm", "CW") in w.qsy_actions, \
    "voci QSY VHF/UHF mancanti nel menu Radio"
assert w._band_spoken("70cm") == "70 centimetri", "voce banda 70cm errata"
assert w._band_spoken("2m") == "2 metri", "voce banda 2m errata"
assert w._band_spoken("20m") == "20 metri", "voce banda 20m errata"

# 2) QSY rifiutato fuori dalle bande radioamatoriali riconosciute
_prev_rig_oob = {k: _g1_qs.value(k) for k in
                 ("rig/enabled", "rig/host", "rig/port", "rig/set_mode")}
_g1_qs.setValue("rig/enabled", True)
_g1_qs.setValue("rig/host", "127.0.0.1")
_g1_qs.setValue("rig/port", 4532)
_g1_qs.setValue("rig/set_mode", True)


class _G1OutOfBandSpot:
    dx_call = "CB1X"
    freq_khz = 27185.0
    mode = "FM"


try:
    w._rig_busy = False
    w._tune_radio(_G1OutOfBandSpot())
    assert not w._rig_busy, "tentativo di sintonia fuori banda avviato"
    assert "fuori dalle bande" in w.statusBar().currentMessage(), \
        "QSY fuori banda non segnalato"
finally:
    for _k, _v in _prev_rig_oob.items():
        if _v is None:
            _g1_qs.remove(_k)
        else:
            _g1_qs.setValue(_k, _v)

# 3) Ricerca testuale, nominativi nascosti e filtro "Da lavorare"
_G1Spot = _RealSpot
_g1_now = _dt.now(_tz.utc)
_g1_it = _G1Spot(spotter="IZ0FIU", dx_call="IK1XYZ", freq_khz=14074.0,
                 mode="FT8", comment="CQ JN45", timestamp=_g1_now,
                 source="cluster", country="Italia", lat=41.9, lng=12.5)
_g1_de = _G1Spot(spotter="DL1ABC", dx_call="DL1ABC", freq_khz=144174.0,
                 mode="FT8", comment="CQ JO31", timestamp=_g1_now - _td(seconds=1),
                 source="cluster", country="Germania")
_g1_it2 = _G1Spot(spotter="IZ0FIU", dx_call="IK1XYZ", freq_khz=144174.0,
                  mode="FT8", comment="CQ 2m", timestamp=_g1_now - _td(seconds=2),
                  source="cluster", country="Italia")
assert _g1_search(_g1_it, "ik1xyz italia 20m ft8"), "ricerca multi-parola errata"
assert _g1_search(_g1_it, "14074"), "ricerca per frequenza errata"
assert not _g1_search(_g1_it, "germania"), "ricerca troppo permissiva"
assert _g1_search(_g1_de, "germania 2m"), "ricerca banda VHF errata"

# Stato UI e QSettings da ripristinare dopo la prova
_g1_prev = {
    "all_spots": list(w.all_spots), "src": w.data_source,
    "mode": w.current_mode, "cont": w.current_continent,
    "bands": {n: cb.isChecked() for n, cb in w.band_checkboxes.items()},
    "search": w.search_edit.text(), "work_idx": w.work_combo.currentIndex(),
    "hidden": set(w.hidden_calls), "adif": w.adif,
    "detail": w.current_spot_detail, "user_lat": w.user_lat,
    "user_lng": w.user_lng, "unit": w.distance_unit,
    "target": w.target_edit.text(), "target_info": w.target_info.text(),
    "point": w.status_point.text(), "offline": getattr(w, "_map_offline", False),
    "alert": w.alert_edit.text(), "notified": set(w._notified_ids),
    "new_spots": w.new_spots_cb.isChecked(),
    "hidden_qs": _g1_qs.value("filters/hidden_calls"),
    "work_qs": _g1_qs.value("filters/work_filter"),
    "target_qs": _g1_qs.value("user/target_locator"),
    "alerts_qs": _g1_qs.value("alerts/list"),
}
_g1_fd, _g1_adi = tempfile.mkstemp(suffix=".adi")
os.close(_g1_fd)
with open(_g1_adi, "wb") as _fh:
    _fh.write(b"<ADIF_VER:5>3.1.4<EOH>\n"
              b"<CALL:6>IK1XYZ<BAND:3>20m<MODE:3>FT8<COUNTRY:5>Italy<EOR>\n"
              b"<CALL:5>W1ABC<BAND:3>40m<MODE:3>FT8<EOR>\n")
try:
    for _cb in w.band_checkboxes.values():
        _cb.blockSignals(True)
        _cb.setChecked(True)
        _cb.blockSignals(False)
    w.data_source = "cluster"
    w.current_mode = None
    w.current_continent = None
    w.new_spots_cb.blockSignals(True)
    w.new_spots_cb.setChecked(False)
    w.new_spots_cb.blockSignals(False)
    w.all_spots = [_g1_it, _g1_de, _g1_it2]
    w.hidden_calls = set()
    w._search_timer.stop()
    w.search_edit.blockSignals(True)
    w.search_edit.setText("")
    w.search_edit.blockSignals(False)
    w.work_combo.blockSignals(True)
    w.work_combo.setCurrentIndex(0)
    w.work_combo.blockSignals(False)

    # Ricerca su elenco e mappa
    w.search_edit.setText("germania")
    w._apply_search_now()
    _visible = w._current_filtered_view()
    assert _visible == [_g1_de], f"ricerca elenco errata: {_visible}"
    assert w.spot_list.rowCount() == 1, "tabella non filtrata dalla ricerca"
    assert "ricerca" in w.statusBar().currentMessage(), "ricerca assente nello stato"
    w.search_edit.setText("")
    w._apply_search_now()

    # Nascondi nominativo (anche con suffisso portatile) e ripristino
    w.hide_call("IK1XYZ/P")
    assert "IK1XYZ" in w.hidden_calls, "nominativo non nascosto"
    assert _g1_it not in w._current_filtered_view() and \
        _g1_it2 not in w._current_filtered_view(), \
        "spot del nominativo nascosto ancora visibile"
    assert _g1_de in w._current_filtered_view(), "nascosto sbagliato"
    assert "IK1XYZ" in [w.hidden_calls_list.item(i).text()
                        for i in range(w.hidden_calls_list.count())], \
        "elenco nominativi nascosti non aggiornato"
    assert "IK1XYZ" in (_g1_qs.value("filters/hidden_calls", [], type=list) or []), \
        "nominativi nascosti non salvati"
    # Gli avvisi non devono scattare per un nominativo nascosto
    w.alert_edit.setText("IK1XYZ")
    w._notified_ids = set()
    _g1_alerts = []
    _orig_notify_alert = w._notify_alert
    _orig_tray_show = w.tray_icon.showMessage
    w._notify_alert = lambda *a, **k: _g1_alerts.append("alert")
    w.tray_icon.showMessage = lambda *a, **k: None
    try:
        w._check_alerts()
        assert not _g1_alerts, "avviso emesso per nominativo nascosto"
        w.unhide_call("IK1XYZ")
        w._check_alerts()
        assert not _g1_alerts, "avviso arretrato per spot già visto"
        w._notified_ids = set()
        w._check_alerts()
        assert len(_g1_alerts) == 1, "avviso mancante dopo il ripristino"
    finally:
        w._notify_alert = _orig_notify_alert
        w.tray_icon.showMessage = _orig_tray_show

    # Filtro "Da lavorare" con log ADIF temporaneo
    _g1_log = AdifLog()
    assert _g1_log.load(_g1_adi), "ADIF temporaneo Gruppo 1 non caricato"
    assert _g1_wmatch(None, NEW_COUNTRY), \
        "senza log il filtro non deve nascondere nulla"
    w.adif = _g1_log
    w.spot_list.set_adif_log(_g1_log)
    _work_values = [w.work_combo.itemData(i) for i in range(w.work_combo.count())]
    assert _work_values == [v for _lbl, v in _G1_WORK], "voci filtro Da lavorare errate"
    _expect = {
        NEW_COUNTRY: [_g1_de],
        NEW_BAND: [_g1_it2],
        "not_worked": [_g1_de, _g1_it2],
    }
    for _val, _exp in _expect.items():
        _idx = w.work_combo.findData(_val)
        assert _idx >= 0, f"voce filtro {_val} mancante"
        w.work_combo.setCurrentIndex(_idx)
        _got = list(w._current_filtered_view())
        assert _got == _exp, f"filtro Da lavorare {_val} errato: {_got}"
        assert _g1_qs.value("filters/work_filter", "", type=str) == _val, \
            "filtro Da lavorare non salvato"
    _idx = w.work_combo.findData("new_call")
    w.work_combo.setCurrentIndex(_idx)
    assert w._current_filtered_view() == [], "nuovi nominativi: atteso nessuno"
    assert "da lavorare" in w.statusBar().currentMessage(), \
        "filtro Da lavorare assente nello stato"
    w.work_combo.setCurrentIndex(0)

    # 4) Clic sulla mappa: coordinate, locator, distanza/azimut, rotta
    from geo import latlon_to_maidenhead as _g1_l2m, maidenhead_to_latlon as _g1_m2l
    assert _g1_l2m(41.9, 12.5, 6) == "JN61GV", "locator da coordinate errato"
    assert _g1_l2m(41.9, 12.5, 4) == "JN61", "locator corto errato"
    assert _g1_l2m(*_g1_m2l("JN45AA")) == "JN45AA", "conversione locator non inversa"
    w.user_lat, w.user_lng = 41.9, 12.5
    w.distance_unit = "km"
    w._on_map_point_clicked(41.9, 12.5)
    _p = w.status_point.text()
    assert "41.90000" in _p and "12.50000" in _p and "JN61GV" in _p, \
        f"punto mappa incompleto: {_p}"
    assert "0 km" in _p and "az 0" in _p, f"distanza/azimut punto errati: {_p}"
    w._on_map_point_clicked(40.0, 12.5)
    _p = w.status_point.text()
    assert "az 180" in _p, f"azimut sud errato: {_p}"

    # Pulsante "Rotta verso" (arriva dal ponte JS)
    w.target_edit.setText("")
    w._on_target_changed()
    w._on_map_target_requested("km04")
    assert w.target_edit.text() == "KM04", "target non impostato dal clic mappa"
    assert "KM04" in w.target_info.text(), "info rotta non aggiornata"
    assert _g1_qs.value("user/target_locator", "", type=str) == "KM04", \
        "target locator non salvato"
    w._on_map_target_requested("BOH")
    assert w.target_edit.text() == "KM04", "locator non valido accettato"

    # Chiusura del banner del clic sulla mappa: sparisce rotta e target
    _clr_sig = []
    w.map.target_cleared.connect(lambda: _clr_sig.append(True))
    w.map._bridge.clearTarget()
    assert _clr_sig == [True], "segnale target_cleared non emesso dal ponte"
    w._on_map_target_cleared()
    assert w.target_edit.text() == "", "target non svuotato chiudendo il banner"
    assert w.target_info.text() == "", "info rotta non svuotata chiudendo il banner"
    assert _g1_qs.value("user/target_locator", "", type=str) == "", \
        "locator target ancora salvato dopo la chiusura del banner"

    # Dettaglio: locator e azimut
    w._show_spot_details(_g1_it)
    assert w.lbl_locator.text() == "JN61GV", "locator assente nel dettaglio"
    assert "az" in w.lbl_distance.text(), "azimut assente nel dettaglio"
    w._on_map_offline_changed(True)
    assert w._map_offline is True and "mappa offline" in w.statusBar().currentMessage(), \
        "stato mappa offline non mostrato"
    w._on_map_offline_changed(False)

    # 5) Mappa autosufficiente: nessuna CDN, librerie e Natural Earth locali
    import map_view as _mv
    for _bad in ("unpkg.com", "cdn.jsdelivr"):
        assert _bad not in _mv.HTML, f"CDN ancora presente nella mappa: {_bad}"
    for _mark in ("QWebChannel", "setOfflineFallback", "WORLD_GEOJSON",
                  "latLngToLocator", "L.markerClusterGroup", "leaflet-heat",
                  "data:image/png;base64,", "popupclose", "clearTarget",
                  "routeFromPopup", "pendingRouteLocator"):
        assert _mark in _mv.HTML, f"mappa locale incompleta: {_mark}"
    assert "/*__" not in _mv.HTML, "placeholder non sostituito nell'HTML"
    assert '"2m": "#7cfc00"' in _mv.HTML, "legenda bande non aggiornata"
    _g1_vendor = ("leaflet/leaflet.js", "leaflet/leaflet.css",
                  "leaflet.markercluster/leaflet.markercluster.js",
                  "leaflet.markercluster/MarkerCluster.css",
                  "leaflet.markercluster/MarkerCluster.Default.css",
                  "leaflet.terminator/L.Terminator.min.js",
                  "satellite.js/satellite.min.js",
                  "leaflet.heat/leaflet-heat.js",
                  "naturalearth/ne_110m_countries.geojson")
    for _rel in _g1_vendor:
        assert os.path.isfile(_mv._asset_path(os.path.join("vendor", _rel))), \
            f"risorsa locale mancante: {_rel}"
    import json as _json
    _geo = _json.loads(open(_mv._asset_path(
        "vendor/naturalearth/ne_110m_countries.geojson"), encoding="utf-8").read())
    assert _geo.get("type") == "FeatureCollection" and \
        len(_geo.get("features", [])) > 100, "GeoJSON Natural Earth non valido"
    _spec = open("dxcluster_map.spec", encoding="utf-8").read()
    assert "('vendor', 'vendor')" in _spec, \
        "vendor non incluso nel pacchetto PyInstaller"
    # Il ponte JS -> Python è collegato anche lato Python
    assert hasattr(w.map, "point_clicked") and hasattr(w.map, "target_requested") \
        and hasattr(w.map, "target_cleared"), \
        "segnali del ponte mappa mancanti"
finally:
    w._search_timer.stop()
    w.all_spots = _g1_prev["all_spots"]
    w.data_source = _g1_prev["src"]
    w.current_mode = _g1_prev["mode"]
    w.current_continent = _g1_prev["cont"]
    for _n, _v in _g1_prev["bands"].items():
        w.band_checkboxes[_n].blockSignals(True)
        w.band_checkboxes[_n].setChecked(_v)
        w.band_checkboxes[_n].blockSignals(False)
    w.search_edit.blockSignals(True)
    w.search_edit.setText(_g1_prev["search"])
    w.search_edit.blockSignals(False)
    w.work_combo.blockSignals(True)
    w.work_combo.setCurrentIndex(_g1_prev["work_idx"])
    w.work_combo.blockSignals(False)
    w.hidden_calls = set(_g1_prev["hidden"])
    w._persist_hidden_calls()
    w.adif = _g1_prev["adif"]
    w.spot_list.set_adif_log(w.adif)
    w.current_spot_detail = _g1_prev["detail"]
    w.user_lat, w.user_lng = _g1_prev["user_lat"], _g1_prev["user_lng"]
    w.distance_unit = _g1_prev["unit"]
    w.map.set_user_location(w.user_lat, w.user_lng)
    w.map.set_distance_unit(w.distance_unit)
    w.status_point.setText(_g1_prev["point"])
    w._map_offline = _g1_prev["offline"]
    w.alert_edit.setText(_g1_prev["alert"])
    w._notified_ids = set(_g1_prev["notified"])
    w.new_spots_cb.blockSignals(True)
    w.new_spots_cb.setChecked(_g1_prev["new_spots"])
    w.new_spots_cb.blockSignals(False)
    w.target_edit.setText(_g1_prev["target"])
    w._on_target_changed()
    w.target_info.setText(_g1_prev["target_info"])
    if _g1_prev["detail"] is None:
        w._back_to_list()
    for _key, _val in (("filters/hidden_calls", _g1_prev["hidden_qs"]),
                       ("filters/work_filter", _g1_prev["work_qs"]),
                       ("user/target_locator", _g1_prev["target_qs"]),
                       ("alerts/list", _g1_prev["alerts_qs"])):
        if _val is None:
            _g1_qs.remove(_key)
        else:
            _g1_qs.setValue(_key, _val)
    os.unlink(_g1_adi)
    w._apply_filter()

# ===== Lotto A: DX Cluster telnet, invio spot manuale, WWFF =====
from cluster_client import (
    ClusterClient as _CC, SpotRateLimiter as _SRL,
    validate_spot_input as _vspot, parse_dx_line as _pdx,
    parse_table_spot_line as _ptable,
    dx_line_to_spot as _dxspot, normalize_host_port as _nhp,
    strip_telnet as _stt, is_skimmer_source as _iss,
    get_cluster_config as _gcc, valid_cluster_call as _vcc,
)

# Parser: righe DX de valide, bordi/spazi, mode, skimmer; righe anomale escluse
_p = _pdx("DX de W3LPL-#:     14025.0  K1ABC        CW  12 dB 20 WPM")
assert _p and _p["spotter"] == "W3LPL-#" and _p["dx_call"] == "K1ABC" \
    and _p["freq_khz"] == 14025.0 and _p["mode"] == "CW", "parser DX errato"
_p2 = _pdx("DX de IZ1ABC: 14074,0 IK1XYZ/P FT8 -10 dB")
assert _p2 and _p2["freq_khz"] == 14074.0 and _p2["dx_call"] == "IK1XYZ/P" \
    and _p2["mode"] == "FT8", "parser DX con virgola/suffisso errato"
assert _pdx("DX de SPOTTER: 14074.0 <script> x") is None, \
    "nominativo non valido accettato dal parser"
assert _pdx("WWV de W1AW: ...") is None, "riga non spot accettata"
assert _pdx("DX de W1XYZ: 2000000.0 K1ABC CW") is None, "frequenza assurda accettata"
# Nominativi speciali di evento accettati (anche >7 caratteri o senza cifre)
for _sp_call in ("II0YOTA", "EO35UARL", "EN35UARL", "OL26YOTA", "GB26YOTA",
                 "PD26HOHOHO", "UR2680YL", "YUHA7UBF", "AO26YOTA", "RAEM",
                 "STEP", "RAC"):
    _ps = _pdx(f"DX de W1XYZ: 14074.0 {_sp_call} FT8 -10 dB")
    assert _ps and _ps["dx_call"] == _sp_call, \
        f"nominativo speciale rifiutato dal parser: {_sp_call}"
assert not _vcc("A" * 17) and not _vcc("12345") and not _vcc("AB"), \
    "validazione nominativo cluster troppo permissiva"
assert _pdx("DX de W1XYZ: 14074.0 " + "A" * 17 + " CW") is None, \
    "nominativo oltre 16 caratteri accettato dal parser"

# Righe tabellari DX Spider (dump iniziale e risposta SH/DX)
_t1 = _ptable("   7005.3 W7WA        27-Dec-2026 1611Z CQ DX ...                     <ON7PQ>")
assert _t1 and _t1["freq_khz"] == 7005.3 and _t1["dx_call"] == "W7WA" \
    and _t1["spotter"] == "ON7PQ" and _t1["comment"] == "CQ DX ..." \
    and _t1["timestamp"] == _dt(2026, 12, 27, 16, 11, tzinfo=_tz.utc), \
    f"riga tabellare DX Spider errata: {_t1}"
_t2 = _ptable(" 144240.0 K7Y0        27-Dec-2026 1602Z DN13UP<>CN85 5-1 TNX          <K7SMA>")
assert _t2 and _t2["freq_khz"] == 144240.0 and _t2["dx_call"] == "K7Y0" \
    and _t2["comment"] == "DN13UP<>CN85 5-1 TNX", \
    f"riga tabellare con commento speciale errata: {_t2}"
_t3 = _ptable("    3573.0 SQ9AWN      27-Dec-2026 1611Z https://radiodyplom.pl/ses/32<SQ9AWN>")
assert _t3 and _t3["comment"] == "https://radiodyplom.pl/ses/32" \
    and _t3["spotter"] == "SQ9AWN", f"riga tabellare senza spazio errata: {_t3}"
_t4 = _ptable("  14220.0 EN35UARL    27-Dec-2026 1517Z USB JO01md -> KN59rb  <G3MLO>")
assert _t4 and _t4["dx_call"] == "EN35UARL" and _t4["mode"] == "USB" \
    and _t4["comment"] == "USB JO01md -> KN59rb", \
    f"riga tabellare con nominativo speciale errata: {_t4}"
assert _ptable("DX de W1XYZ: 14074.0 K1ABC CW") is None, \
    "riga DX de interpretata come tabellare"
assert _ptable("Callsigns connected to IZ3MEZ-8") is None, \
    "riga non spot interpretata come tabellare"
assert _stt(b"\xff\xfb\x01login: \xff\xfa\x01abc\xff\xf0\xff\xfd\x03") == b"login: ", \
    "rimozione sequenze telnet IAC errata"
assert _iss("W3LPL-#", "") and _iss("W1XYZ", "RBN spot") \
    and _iss("W1XYZ", "skimmer") and _iss("W1XYZ", "CW 12 dB 20 WPM") \
    and not _iss("W1XYZ", "CW 599"), "riconoscimento RBN/skimmer errato"

# Validazione spot manuale: nominativo, proprio nominativo anche /P,
# frequenza in banda, arrotondamento 0,1 kHz, commento ASCII senza CR/LF
_ok, _msg, _data = _vspot("ik1xyz/p", "14074.04", "  ft8   -10 dB ",
                          ("IZ0FIU",))
assert _ok and _data[0] == "IK1XYZ/P" and _data[1] == 14074.0 \
    and _data[2] == "ft8 -10 dB" \
    and _data[3] == "DX 14074.0 IK1XYZ/P ft8 -10 dB", \
    f"validazione spot valido errata: {_data}"
assert not _vspot("", 14074.0, "", ())[0], "nominativo vuoto accettato"
assert not _vspot("NO", 14074.0, "", ())[0], "nominativo corto accettato"
assert not _vspot("IZ0FIU", 14074.0, "", ("IZ0FIU",))[0] and \
    "tuo nominativo" in _vspot("IZ0FIU", 14074.0, "", ("IZ0FIU",))[1], \
    "spot sul proprio nominativo non bloccato"
assert not _vspot("IZ0FIU/P", 14074.0, "", ("IZ0FIU",))[0], \
    "spot sul proprio nominativo /P non bloccato"
assert not _vspot("IK1XYZ", 27185.0, "", ())[0], "frequenza fuori banda accettata"
assert not _vspot("IK1XYZ", 14074.0, "ciao\r\nQUIT", ())[0], \
    "commento con CR/LF accettato"
assert not _vspot("IK1XYZ", 14074.0, "perché", ())[0], \
    "commento non ASCII accettato"
assert not _vspot("IK1XYZ", 14074.0, "x" * 101, ())[0], \
    "commento oltre 100 caratteri accettato"
_okc, _msc, _datac = _vspot("IK1XYZ", 14074.0, "x" * 100, ())
assert _okc and len(_datac[3]) == len("DX 14074.0 IK1XYZ ") + 100, \
    "commento di 100 caratteri rifiutato"

# Limiti di invio: 10 s tra invii, niente doppioni entro 10 min, 30/ora
_clock = [1000.0]
_rl = _SRL(clock=lambda: _clock[0], min_interval_s=10, dup_window_s=600,
           max_per_hour=30)
assert _rl.check("IK1XYZ", 14074.0)[0], "primo invio rifiutato"
_rl.record("IK1XYZ", 14074.0)
assert not _rl.check("IK2XYZ", 14074.0)[0] and \
    "Attendi" in _rl.check("IK2XYZ", 14074.0)[1], "intervallo minimo non applicato"
_clock[0] += 11
assert not _rl.check("IK1XYZ", 14074.0)[0] and \
    "duplicato" in _rl.check("IK1XYZ", 14074.0)[1].lower(), \
    "doppione ravvicinato non bloccato"
assert _rl.check("IK1XYZ", 14074.0, now=_clock[0] + 601)[0], \
    "spot legittimo dopo la finestra doppioni rifiutato"
_rl2 = _SRL(clock=lambda: _clock[0], min_interval_s=0, dup_window_s=1,
            max_per_hour=3)
for _i in range(3):
    _t = 2000.0 + _i * 10
    assert _rl2.check(f"IK{_i}XYZ", 14074.0, now=_t)[0], "invio entro tetto rifiutato"
    _rl2.record(f"IK{_i}XYZ", 14074.0, now=_t)
assert not _rl2.check("IK9XYZ", 14074.0, now=2050.0)[0] and \
    "Limite" in _rl2.check("IK9XYZ", 14074.0, now=2050.0)[1], \
    "tetto orario non applicato"

# Normalizzazione host/porta del nodo
assert _nhp("dxc.w3lpl.net", 23) == ("dxc.w3lpl.net", 23), "host semplice errato"
assert _nhp("telnet://dxc.w3lpl.net:7373/", 23) == ("dxc.w3lpl.net", 7373), \
    "URL telnet host:porta errato"
for _bad_host, _bad_port in (("", 23), ("host con spazi", 23), ("host", 0),
                             ("host", 70000)):
    try:
        _nhp(_bad_host, _bad_port)
        raise AssertionError(f"host/porta non validi accettati: {_bad_host}:{_bad_port}")
    except ValueError:
        pass


class _FakeCluster:
    """Nodo DX Cluster finto su 127.0.0.1 (nessun nodo pubblico contattato)."""

    def __init__(self, password=None, mode="accept", initial=None, history=None):
        self.password = password
        self.mode = mode  # accept / reject / drop / silent / echo
        self.initial = list(initial or [])    # righe tabellari al login
        self.history = list(history or [])    # righe tabellari per SH/DX
        self.sock = _socket.socket()
        self.sock.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self.calls, self.pws, self.commands, self.conns = [], [], [], []
        self.all_lines = []
        self.lock = _threading.Lock()
        self.alive = True
        _threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while self.alive:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            _threading.Thread(target=self._handle, args=(conn,),
                              daemon=True).start()

    def _handle(self, conn):
        try:
            conn.settimeout(6)
            fh = conn.makefile("rwb")
            with self.lock:
                self.conns.append(conn)
            conn.sendall(b"login: ")
            line = fh.readline()
            if not line:
                return
            call = line.decode(errors="replace").strip()
            with self.lock:
                self.calls.append(call)
            if self.password is not None:
                conn.sendall(b"password: ")
                line = fh.readline()
                if not line:
                    return
                pw = line.decode(errors="replace").strip()
                with self.lock:
                    self.pws.append(pw)
                if pw != self.password:
                    conn.sendall(b"Login failed: bad password\r\n")
                    conn.close()
                    return
            conn.sendall(b"Welcome to fake cluster\r\n")
            for row in self.initial:
                conn.sendall((row + "\r\n").encode())
            prompt = f"{call} de DB0FAKE>\r\n".encode()
            conn.sendall(prompt)
            while self.alive:
                line = fh.readline()
                if not line:
                    return
                text = line.decode(errors="replace").strip()
                with self.lock:
                    self.all_lines.append(text)
                if text.upper().startswith("SH/DX"):
                    data = "".join(row + "\r\n" for row in self.history)
                    conn.sendall(data.encode() + prompt)
                    continue
                if text.startswith("DX "):
                    with self.lock:
                        self.commands.append(text)
                    if self.mode == "accept":
                        conn.sendall(b"Spot accepted\r\n" + prompt)
                    elif self.mode == "reject":
                        conn.sendall(b"Sorry, you have already spotted that station\r\n" + prompt)
                    elif self.mode == "echo":
                        parts = text.split()
                        rest = " ".join(parts[1:])
                        conn.sendall(f"DX de {self.calls[-1]}: {rest}\r\n".encode())
                        conn.sendall(prompt)
                    elif self.mode == "drop":
                        try:
                            conn.shutdown(_socket.SHUT_RDWR)
                        except OSError:
                            pass
                        conn.close()
                        return
                    elif self.mode == "silent":
                        pass
        except Exception:
            pass

    def push(self, line):
        data = (line + "\r\n").encode()
        with self.lock:
            for conn in list(self.conns):
                try:
                    conn.sendall(data)
                except OSError:
                    pass

    def drop_connections(self):
        with self.lock:
            for conn in list(self.conns):
                try:
                    conn.shutdown(_socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    conn.close()
                except OSError:
                    pass

    def close(self):
        self.alive = False
        try:
            self.sock.close()
        except OSError:
            pass
        self.drop_connections()


def _la_wait(cond, timeout=5.0):
    _end = _time.time() + timeout
    while _time.time() < _end:
        app.processEvents()
        if cond():
            return True
        _time.sleep(0.01)
    app.processEvents()
    return bool(cond())


_la_qs = _QS()
_la_keys = ("source/data_source", "user/callsign", "user/pskr_receiver",
            "cluster/host", "cluster/port", "cluster/callsign",
            "cluster/password", "cluster/send_enabled", "cluster/hide_skimmer",
            "filters/continents", "filters/continent")
_la_prev_qs = {k: _la_qs.value(k) for k in _la_keys}
_la_prev = {
    "all_spots": list(w.all_spots), "src": w.data_source,
    "mode": w.current_mode, "cont": w.current_continent,
    "bands": {n: cb.isChecked() for n, cb in w.band_checkboxes.items()},
    "search": w.search_edit.text(), "work_idx": w.work_combo.currentIndex(),
    "hidden": set(w.hidden_calls), "new_spots": w.new_spots_cb.isChecked(),
    "refresh": w.refresh, "switches": list(w._source_switches),
    "src_idx": w.source_combo.currentIndex(),
    "continents": set(w.selected_continents),
}
_la_servers = []
_la_clients = []
try:
    w._search_timer.stop()
    for _cb in w.band_checkboxes.values():
        _cb.blockSignals(True)
        _cb.setChecked(True)
        _cb.blockSignals(False)
    w.current_mode = None
    w.current_continent = None
    w._apply_continent_selection(list(main.CONTINENT_CODES), apply=False)
    w.hidden_calls = set()
    w.search_edit.blockSignals(True)
    w.search_edit.setText("")
    w.search_edit.blockSignals(False)
    w.work_combo.blockSignals(True)
    w.work_combo.setCurrentIndex(0)
    w.work_combo.blockSignals(False)
    w.new_spots_cb.blockSignals(True)
    w.new_spots_cb.setChecked(False)
    w.new_spots_cb.blockSignals(False)

    # UI: pagina Cluster, menu Cluster, pulsante/dialogo Invia spot, WWFF
    assert "cluster" in w.settings_pages, "pagina Cluster mancante"
    assert w.cluster_host_edit is not None and w.cluster_port_spin.minimum() == 1 \
        and w.cluster_port_spin.maximum() == 65535, "campi nodo cluster errati"
    assert not w.cluster_send_cb.isChecked(), "invio spot deve partire spento"
    assert w.cluster_password_edit.echoMode().name == "Password", \
        "password cluster non mascherata"
    assert w.report_action is not None and w.btn_report is not None, \
        "comando Invia spot mancante"
    assert any(a.text() == "&Cluster" for a in w.menuBar().actions()), \
        "menu Cluster mancante"
    assert w.wwff_provider.activity == "WWFF", "provider WWFF non configurato"
    assert isinstance(w.cluster, _CC), "client cluster non inizializzato"

    # Login con dump tabellare + SH/DX 30: spot iniziali e storico caricati
    _srv0 = _FakeCluster(
        initial=[
            "  14042.6 VE7NZ       27-Dec-2026 1605Z BC                            <VE4DL>",
            "   7187.0 OM1RI       27-Dec-2026 1602Z                              <SV3IBP>",
        ],
        history=[
            " 144240.0 K7Y0        27-Dec-2026 1602Z DN13UP<>CN85 5-1 TNX          <K7SMA>",
            "  14220.0 EN35UARL    27-Dec-2026 1517Z USB JO01md -> KN59rb      <G3MLO>",
            "  14074.0 RAEM        27-Dec-2026 1510Z CW                        <W1XYZ>",
        ])
    _la_servers.append(_srv0)
    _cl0 = _CC()
    _la_clients.append(_cl0)
    _cl0.configure("127.0.0.1", _srv0.port, "IK1FIU", "")
    _cl0.prompt_delay_ms = 300
    _sp0 = []
    _cl0.spot_received.connect(_sp0.append)
    assert _cl0.start(auto_reconnect=False), "avvio client cluster (storico) fallito"
    assert _la_wait(lambda: _cl0.state == "ready"), "login client storico fallito"
    assert _la_wait(lambda: len(_sp0) >= 5), \
        f"spot da dump iniziale/SH/DX non ricevuti: {len(_sp0)}"
    assert _la_wait(lambda: "SH/DX 30" in _srv0.all_lines), \
        "comando fisso SH/DX 30 non inviato al login"
    assert [s.dx_call for s in _sp0] == ["VE7NZ", "OM1RI", "K7Y0", "EN35UARL", "RAEM"], \
        f"spot iniziali/storico errati: {[s.dx_call for s in _sp0]}"
    assert _sp0[0].timestamp == _dt(2026, 12, 27, 16, 5, tzinfo=_tz.utc), \
        f"timestamp spot tabellare errato: {_sp0[0].timestamp}"
    assert _sp0[3].mode == "USB", "modo da riga tabellare errato"
    _cl0.stop()
    _srv0.close()

    # Prove dirette del client contro il nodo finto: login, ricezione, dedupe
    _srv1 = _FakeCluster()
    _la_servers.append(_srv1)
    _cl1 = _CC()
    _la_clients.append(_cl1)
    _cl1.configure("127.0.0.1", _srv1.port, "IK1FIU", "")
    _cl1.prompt_delay_ms = 300
    _st1, _sp1, _res1 = [], [], []
    _cl1.status_changed.connect(lambda s, m: _st1.append((s, m)))
    _cl1.spot_received.connect(_sp1.append)
    _cl1.send_finished.connect(_res1.append)
    assert _cl1.start(auto_reconnect=False), "avvio client cluster fallito"
    assert _la_wait(lambda: _cl1.state == "ready"), f"login cluster fallito: {_st1}"
    assert _srv1.calls == ["IK1FIU"], "nominativo di login errato"
    assert _srv1.pws == [], "password inviata a un nodo che non la chiede"
    assert _la_wait(lambda: "SH/DX 30" in _srv1.all_lines), \
        "SH/DX 30 non inviato al nodo dopo il login"
    _srv1.push("DX de W1XYZ: 14074.0 K1ABC FT8 -10 dB")
    _srv1.push("DX de W1XYZ: 14074.0 K1ABC FT8 -10 dB")  # doppione
    _srv1.push("DX de G3ABC: 7010.0 G4XYZ CW 599")
    assert _la_wait(lambda: len(_sp1) >= 2), "spot dal cluster non ricevuti"
    app.processEvents()
    _time.sleep(0.1)
    app.processEvents()
    assert len(_sp1) == 2, f"dedupe spot cluster errato: {len(_sp1)}"
    assert _sp1[0].source == "dxcluster" and _sp1[0].mode == "FT8" \
        and _sp1[0].country and _sp1[0].lat is not None, "spot cluster incompleto"
    assert not _sp1[0].is_skimmer and not _sp1[1].is_skimmer, \
        "spot normale marcato skimmer"
    _srv1.push("DX de W3LPL-#: 14025.0 K1CW CW 12 dB 20 WPM")
    assert _la_wait(lambda: len(_sp1) == 3), "spot skimmer non ricevuto"
    assert _sp1[-1].is_skimmer, "spot RBN non riconosciuto come skimmer"
    assert _cl1.request_spot("K1ABC", 14074.0, "FT8 -10 dB", ("IZ0FIU",)), \
        "richiesta invio spot rifiutata"
    assert _la_wait(lambda: _res1), "nessun esito invio spot"
    assert _res1[0]["ok"] and _res1[0]["command"] == "DX 14074.0 K1ABC FT8 -10 dB", \
        f"comando inviato errato: {_res1[0]}"
    assert _srv1.commands == ["DX 14074.0 K1ABC FT8 -10 dB"], "comando duplicato/errato"
    assert not _cl1.request_spot("K2ABC", 14074.0, "", ("IZ0FIU",)), \
        "secondo invio immediato accettato"
    assert "Attendi" in _res1[-1]["message"], "rate limit non segnalato al client"
    _cl1.stop()
    assert _cl1.state == "disconnected", "client cluster non chiuso"

    # Esiti del nodo: rifiuto, connessione caduta, timeout, eco del comando
    for _mode, _exp_ok, _exp_unc in (("reject", False, False),
                                     ("drop", False, True),
                                     ("silent", False, True),
                                     ("echo", True, False)):
        _srvm = _FakeCluster(mode=_mode)
        _la_servers.append(_srvm)
        _clm = _CC()
        _la_clients.append(_clm)
        _clm.configure("127.0.0.1", _srvm.port, "IK1FIU", "")
        _clm.response_timeout_ms = 250
        _clm.prompt_delay_ms = 300
        _rm = []
        _clm.send_finished.connect(_rm.append)
        assert _clm.request_spot("K1ABC", 14074.0, "FT8 -10 dB", ()), \
            f"invio on-demand ({_mode}) non partito"
        assert _la_wait(lambda: _rm, 5), f"nessun esito ({_mode})"
        _r = _rm[0]
        assert _r["ok"] is _exp_ok and _r["uncertain"] is _exp_unc, \
            f"esito {_mode} errato: {_r}"
        if _mode == "reject":
            assert "rifiutato" in _r["message"].lower(), f"rifiuto non chiaro: {_r}"
        if _exp_unc:
            _lowm = _r["message"].lower()
            assert "incerto" in _lowm and (
                "non viene reinviato" in _lowm or "non reinviare" in _lowm
                or "nessun retry" in _lowm), \
                f"esito incerto non spiegato: {_r}"
        _time.sleep(0.2)
        app.processEvents()
        assert len(_srvm.commands) == 1, \
            f"retry automatico dopo {_mode}: {_srvm.commands}"
        if _mode == "echo":
            assert _clm.spots_received == 0, \
                "l'eco del proprio comando è stato mostrato come spot"
        _clm.stop()
        _srvm.close()

    # Password del nodo: richiesta ma mancante, errata, corretta
    _srvp = _FakeCluster(password="segreta")
    _la_servers.append(_srvp)
    _clp = _CC()
    _la_clients.append(_clp)
    _clp.configure("127.0.0.1", _srvp.port, "IK1FIU", "")
    _stp = []
    _clp.status_changed.connect(lambda s, m: _stp.append((s, m)))
    assert _clp.start(auto_reconnect=False)
    assert _la_wait(lambda: any(s == "error" for s, _ in _stp)), \
        f"password mancante non segnalata: {_stp}"
    assert any("password" in m.lower() for s, m in _stp if s == "error"), \
        "avviso password mancante assente"
    assert not _clp.auto_reconnect, "retry automatico su password mancante"
    _clp.stop()
    _srvp.close()
    _srvw = _FakeCluster(password="segreta")
    _la_servers.append(_srvw)
    _clw = _CC()
    _la_clients.append(_clw)
    _clw.configure("127.0.0.1", _srvw.port, "IK1FIU", "sbagliata")
    _stw = []
    _clw.status_changed.connect(lambda s, m: _stw.append((s, m)))
    assert _clw.start(auto_reconnect=False)
    assert _la_wait(lambda: any(s == "error" for s, _ in _stw)), \
        f"password errata non segnalata: {_stw}"
    _clw.stop()
    _srvw.close()
    _srvpw = _FakeCluster(password="segreta")
    _la_servers.append(_srvpw)
    _clpw = _CC()
    _la_clients.append(_clpw)
    _clpw.configure("127.0.0.1", _srvpw.port, "IK1FIU", "segreta")
    _clpw.prompt_delay_ms = 300
    assert _clpw.start(auto_reconnect=False)
    assert _la_wait(lambda: _clpw.state == "ready"), "login con password fallito"
    assert _srvpw.calls == ["IK1FIU"] and _srvpw.pws == ["segreta"], \
        "login con password errato"
    _clpw.stop()
    _srvpw.close()

    # Riconnessione automatica con backoff dopo la caduta della connessione
    _srvr = _FakeCluster()
    _la_servers.append(_srvr)
    _clr = _CC()
    _la_clients.append(_clr)
    _clr.configure("127.0.0.1", _srvr.port, "IK1FIU", "")
    _clr.reconnect_base_s = 0.1
    _clr.reconnect_max_s = 0.2
    _clr.prompt_delay_ms = 300
    _str_ = []
    _clr.status_changed.connect(lambda s, m: _str_.append((s, m)))
    assert _clr.start(auto_reconnect=True)
    assert _la_wait(lambda: _clr.state == "ready"), f"login riconnessione: {_str_}"
    _srvr.drop_connections()
    assert _la_wait(lambda: _clr.state != "ready", 3), "caduta non rilevata"
    assert _la_wait(lambda: _clr.state == "ready" and len(_srvr.calls) >= 2, 5), \
        f"riconnessione automatica fallita: {_str_}"
    assert len(_srvr.calls) == 2, "tentativi di riconnessione errati"
    _clr.stop()
    _srvr.close()

    # Finestra principale: dialog precompilato da decodifica WSJT-X (dial, non
    # dial+df), invio spento di default, conferma, blocco proprio nominativo
    _la_qs.setValue("user/callsign", "IZ0FIU")
    _la_qs.setValue("user/pskr_receiver", "")
    _srv2 = _FakeCluster()
    _la_servers.append(_srv2)
    _la_qs.setValue("cluster/host", "127.0.0.1")
    _la_qs.setValue("cluster/port", _srv2.port)
    _la_qs.setValue("cluster/callsign", "IZ0FIU")
    _la_qs.setValue("cluster/password", "")
    _la_qs.setValue("cluster/send_enabled", False)
    _la_qs.setValue("cluster/hide_skimmer", False)
    w._configure_cluster_client()
    w.cluster.rate_limiter.reset()
    w.data_source = "wsjtx"  # sorgente diversa da dxcluster
    w.last_send_result = None
    _la_ws = _RealSpot(
        spotter="WSJT-X", dx_call="K1ABC", freq_khz=14075.25, mode="FT8",
        comment="CQ K1ABC FN42", timestamp=_dt.now(_tz.utc), source="wsjtx",
        wsjtx_id="WSJT-X", wsjtx_time_ms=1000, wsjtx_snr=-12, wsjtx_dt=0.2,
        wsjtx_df=1250, wsjtx_message="CQ K1ABC FN42")
    w._open_report_dialog(_la_ws)
    _dlg = w.report_dialog
    assert _dlg is not None, "dialogo Invia spot non creato"
    assert _dlg.call_edit.text() == "K1ABC", "nominativo non precompilato"
    assert abs(_dlg.freq_spin.value() - 14074.0) < 1e-6, \
        f"frequenza dial WSJT-X errata: {_dlg.freq_spin.value()}"
    assert _dlg.comment_edit.text() == "FT8 -12 dB", \
        f"commento WSJT-X errato: {_dlg.comment_edit.text()}"
    assert _dlg.preview_label.text() == "DX 14074.0 K1ABC FT8 -12 dB", \
        f"anteprima comando errata: {_dlg.preview_label.text()}"
    assert not _dlg.send_btn.isEnabled() and "disattivato" in _dlg.info_label.text(), \
        "invio spot deve richiedere l'attivazione esplicita"
    _dlg.hide()

    _la_qs.setValue("cluster/send_enabled", True)
    _dlg.set_prefill("K1ABC", 14074.0, "FT8 -12 dB")
    assert _dlg.send_btn.isEnabled(), \
        f"pulsante invio disabilitato: {_dlg.validation_label.text()}"
    _dlg.set_prefill("IZ0FIU/P", 14074.0, "test")
    assert not _dlg.send_btn.isEnabled() and \
        "tuo nominativo" in _dlg.validation_label.text(), \
        "proprio nominativo non bloccato nel dialogo"
    _dlg.set_prefill("K1ABC", 27185.0, "test")
    assert not _dlg.send_btn.isEnabled() and \
        "bande" in _dlg.validation_label.text(), \
        "frequenza fuori banda non bloccata nel dialogo"
    _dlg.set_prefill("K1ABC", 14074.0, "FT8 -12 dB")
    _dlg.confirm_fn = lambda cmd, cfg: False
    _dlg._confirm_and_send()
    assert "annullato" in _dlg.result_label.text() and _srv2.commands == [], \
        "annullamento conferma non rispettato"

    _dlg.confirm_fn = lambda cmd, cfg: True
    _dlg._confirm_and_send()
    assert _la_wait(lambda: w.last_send_result is not None), \
        "nessun esito dell'invio spot dalla finestra"
    assert w.last_send_result["ok"], w.last_send_result
    assert _srv2.commands == ["DX 14074.0 K1ABC FT8 -12 dB"], \
        f"comando dal dialogo errato: {_srv2.commands}"
    assert _srv2.calls == ["IZ0FIU"], "login per invio on-demand errato"
    assert "✓" in _dlg.result_label.text(), "esito positivo non mostrato"
    assert w.cluster.state == "disconnected", \
        "sessione aperta al bisogno non richiusa dopo l'invio"
    _time.sleep(0.2)
    app.processEvents()
    assert len(_srv2.commands) == 1, "spot reinviato dopo l'esito"

    # Secondo invio immediato: bloccato dal rate limiter, nessun comando al nodo
    w.last_send_result = None
    _dlg.set_prefill("K2ABC", 14074.0, "")
    _dlg._confirm_and_send()
    assert _la_wait(lambda: w.last_send_result is not None), \
        "nessun esito del secondo invio"
    assert not w.last_send_result["ok"] and \
        "Attendi" in w.last_send_result["message"], w.last_send_result
    assert len(_srv2.commands) == 1, "spot oltre il rate limit inviato al nodo"
    _dlg.hide()

    # Pulsante Prova connessione: password mancante/errata e corretta,
    # nessuno spot inviato durante la prova
    _srv3 = _FakeCluster(password="segreta")
    _la_servers.append(_srv3)
    w.cluster_host_edit.setText("127.0.0.1")
    w.cluster_port_spin.setValue(_srv3.port)
    w.cluster_call_edit.setText("IZ0FIU")
    w.cluster_password_edit.setText("")
    w._test_cluster()
    assert _la_wait(lambda: w.cluster_status_label.text().startswith("✗"), 5), \
        f"prova cluster senza password: {w.cluster_status_label.text()}"
    assert "password" in w.cluster_status_label.text().lower(), \
        "prova cluster: avviso password mancante assente"
    w.cluster_password_edit.setText("segreta")
    w._test_cluster()
    assert _la_wait(lambda: w.cluster_status_label.text().startswith("✓"), 5), \
        f"prova cluster con password: {w.cluster_status_label.text()}"
    assert _srv3.pws == ["segreta"] and _srv3.commands == [], \
        "la prova connessione non deve inviare spot"
    _srv3.close()

    # Sorgente DX Cluster (telnet): connessione, spot, dedupe, filtro skimmer,
    # filtro continente ignorato, chiusura sessione cambiando sorgente
    _srv4 = _FakeCluster()
    _la_servers.append(_srv4)
    w._stop_cluster_session()
    w.cluster.stop()
    _la_qs.setValue("cluster/host", "127.0.0.1")
    _la_qs.setValue("cluster/port", _srv4.port)
    _la_qs.setValue("cluster/callsign", "IZ0FIU")
    _la_qs.setValue("cluster/password", "")
    _la_qs.setValue("cluster/send_enabled", True)
    _la_qs.setValue("cluster/hide_skimmer", False)
    w.cluster.configure("127.0.0.1", _srv4.port, "IZ0FIU", "")
    w.cluster.prompt_delay_ms = 300
    w.cluster.rate_limiter.reset()
    w.all_spots = []
    w.data_source = "cluster"
    w._activate_source("dxcluster")
    assert _la_wait(lambda: w.cluster.state == "ready"), \
        f"sorgente DX Cluster non connessa: {w.cluster.state} {w.cluster.status_message}"
    assert "connesso" in w.source_status_label.text().lower(), \
        f"stato sorgente DX Cluster errato: {w.source_status_label.text()}"
    _srv4.push("DX de W1XYZ: 14074.0 K1ABC FT8 -10 dB")
    _srv4.push("DX de W1XYZ: 14074.0 K1ABC FT8 -10 dB")
    _srv4.push("DX de W3LPL-#: 14025.0 K1CW CW 12 dB 20 WPM")
    assert _la_wait(lambda: len(w.all_spots) >= 2), \
        f"spot DX Cluster non aggiunti: {len(w.all_spots)}"
    _time.sleep(0.15)
    app.processEvents()
    w._flush_filter_refresh()
    assert len(w.all_spots) == 2, f"dedupe in finestra errata: {len(w.all_spots)}"
    assert any(s.is_skimmer for s in w.all_spots), "skimmer non marcato in finestra"
    assert "spot ricevuti" in w.source_status_label.text(), \
        w.source_status_label.text()
    _la_qs.setValue("cluster/hide_skimmer", True)
    w._apply_filter()
    assert [s.dx_call for s in w._current_filtered_view()] == ["K1ABC"], \
        "filtro nascondi RBN/skimmer non applicato"
    _la_qs.setValue("cluster/hide_skimmer", False)
    w._apply_filter()
    assert len(w._current_filtered_view()) == 2, "filtro skimmer non disattivabile"
    # Filtro continenti anche per il DX Cluster (continente ricavato dallo
    # spotter): escludendo NA i due spot (spotter USA) spariscono.
    assert all(s.spotter_continent == "NA" for s in w.all_spots), \
        "continente spotter DX Cluster non calcolato"
    _la_saved_conts = set(w.selected_continents)
    try:
        w._apply_continent_selection(
            [c for c in main.CONTINENT_CODES if c != "NA"], apply=False)
        assert w._current_filtered_view() == [], \
            "esclusione continente NA non applicata al DX Cluster"
        w._apply_continent_selection(
            [c for c in main.CONTINENT_CODES if c != "EU"], apply=False)
        assert len(w._current_filtered_view()) == 2, \
            "esclusione continente EU non deve nascondere spot NA"
    finally:
        w._apply_continent_selection(sorted(_la_saved_conts), apply=False)
    w.refresh = lambda: None  # uscendo verso Cluster niente fetch di rete
    w._activate_source("cluster")
    assert w.cluster.state == "disconnected", \
        "lasciando la sorgente DX Cluster la sessione non si chiude"
    w.refresh = _la_prev["refresh"]
    w._update_status()
    assert "spotter" not in w.statusBar().currentMessage() or \
        w.data_source == "cluster", "stato filtro continente non coerente"
    _srv4.close()

    # Filtro continente non applicato nemmeno a WWFF (e stato "attivazioni WWFF")
    _xw = _Xota("WWFF")
    _xws = _xw._to_spot({
        "dx_call": "IK1WWF", "de_call": "IZ0AAA", "freq": 14244000.0,
        "mode": "SSB", "comment": "WWFF activation",
        "time_iso": "2026-12-13T16:48:27+00:00", "time": 1797180507.0,
        "dx_latitude": 42.5, "dx_longitude": 12.5,
        "dx_country": "Italy", "de_continent": "EU",
        "activity_refs": [{"id": "IFF-1234", "name": "Parco Test"}],
    })
    assert _xws is not None and _xws.source == "wwff" \
        and "IFF-1234" in _xws.comment, "parser WWFF errato"
    _xws.timestamp = _dt.now(_tz.utc)
    w.data_source = "wwff"
    w.current_mode = None
    w.current_continent = "EU"
    w.all_spots = [_xws]
    assert _xws in w._current_filtered_view(), \
        "spot WWFF nascosto dal filtro continente"
    w._update_status()
    assert "attivazioni WWFF" in w.statusBar().currentMessage(), \
        f"stato WWFF errato: {w.statusBar().currentMessage()}"
finally:
    for _srvx in _la_servers:
        try:
            _srvx.close()
        except Exception:
            pass
    for _clx in _la_clients:
        try:
            _clx.stop()
        except Exception:
            pass
    try:
        w._stop_cluster_test_client()
    except Exception:
        pass
    if getattr(w, "report_dialog", None) is not None:
        w.report_dialog.hide()
    try:
        w.cluster.stop()
    except Exception:
        pass
    w._search_timer.stop()
    w.search_edit.blockSignals(True)
    w.search_edit.setText(_la_prev["search"])
    w.search_edit.blockSignals(False)
    w.work_combo.blockSignals(True)
    w.work_combo.setCurrentIndex(_la_prev["work_idx"])
    w.work_combo.blockSignals(False)
    w.new_spots_cb.blockSignals(True)
    w.new_spots_cb.setChecked(_la_prev["new_spots"])
    w.new_spots_cb.blockSignals(False)
    w.hidden_calls = set(_la_prev["hidden"])
    w._persist_hidden_calls()
    w.all_spots = _la_prev["all_spots"]
    w.data_source = _la_prev["src"]
    w.current_mode = _la_prev["mode"]
    w.current_continent = _la_prev["cont"]
    w.refresh = _la_prev["refresh"]
    w._source_switches = list(_la_prev["switches"])
    w.source_combo.blockSignals(True)
    w.source_combo.setCurrentIndex(_la_prev["src_idx"])
    w.source_combo.blockSignals(False)
    for _n, _v in _la_prev["bands"].items():
        w.band_checkboxes[_n].blockSignals(True)
        w.band_checkboxes[_n].setChecked(_v)
        w.band_checkboxes[_n].blockSignals(False)
    w._apply_continent_selection(
        sorted(_la_prev["continents"]), apply=False)
    for _k, _v in _la_prev_qs.items():
        if _v is None:
            _la_qs.remove(_k)
        else:
            _la_qs.setValue(_k, _v)
    w._configure_cluster_client()
    w._apply_filter()

# ===== Nuova GUI dashboard (stile HamQSO) + globo 3D =====
import map_view as _mv_ui
from theme import DARK_QSS as _DARK_QSS
from PySide6.QtWidgets import QApplication as _QApp
assert w.topbar is not None and w.topbar.objectName() == "topBar", \
    "barra superiore mancante"
assert w.search_edit.parent() is not None, "ricerca non agganciata alla top bar"
assert w.solar_dashboard is not None, "pannello solare mancante"
assert w.feed_sub_label is not None and w.live_pill is not None, \
    "intestazione feed spot mancante"
assert w.band_pills and len(w.band_pills) == len(_G1_BANDS) + 1, \
    "pillole banda mancanti"
assert set(w.mode_chips) == {None, "CW", "PHONE", "DIGITAL"}, \
    "chip modo mancanti"
assert w.rail_globe is not None and w.rail_setup is not None, \
    "rail di navigazione mancante"
assert w.rail_wsjtx is not None and w.rail_dx is not None \
    and w.rail_spot is not None and w.rail_xota is not None, \
    "tasti sorgente della rail mancanti"
assert "guida" in w.settings_pages and w.guide_edit is not None, \
    "pagina Guida mancante nelle Impostazioni"
_gtext = w.guide_edit.toPlainText()
for _k in ("Ctrl+1", "Ctrl+2", "Ctrl+3", "Ctrl+4", "Ctrl+5",
           "Ctrl+6", "Ctrl+7", "Ctrl+8", "Ctrl+0", "WSJT-X"):
    assert _k in _gtext, f"scorciatoia {_k} assente dalla Guida"
# Evidenziazione rail coerente con la sorgente attiva
_old_src_ui = w.data_source
try:
    w.data_source = "cluster"; w._refresh_rail_active()
    assert w.rail_spot.property("active") is True \
        and w.rail_dx.property("active") is False, \
        "Spot non evidenziato per Cluster (Spothole)"
    w.data_source = "dxcluster"; w._refresh_rail_active()
    assert w.rail_dx.property("active") is True \
        and w.rail_spot.property("active") is False, \
        "DX Cluster non evidenziato per telnet"
    w.data_source = "wsjtx"; w._refresh_rail_active()
    assert w.rail_wsjtx.property("active") is True, \
        "WSJT-X non evidenziato"
    w.data_source = "wwff"; w._refresh_rail_active()
    assert w.rail_xota.property("active") is True, \
        "xOTA non evidenziato per WWFF"
finally:
    w.data_source = _old_src_ui
    w._refresh_rail_active()

# Filtro continenti multiplo: menu "Spot da" + Impostazioni → Filtri
assert len(w.continent_checkboxes) == len(main.CONTINENT_CODES) \
    and len(w.continent_settings_cbs) == len(main.CONTINENT_CODES), \
    "checkbox continenti mancanti"
assert set(w.continent_checkboxes) == set(main.CONTINENT_CODES), \
    "codici continenti errati"
_c_qs = _QS()
_c_old_sel = set(w.selected_continents)
_c_old_qs = _c_qs.value("filters/continents", None)
_c_old_legacy = _c_qs.value("filters/continent", None)
try:
    w._select_all_continents()
    w.continent_checkboxes["NA"].setChecked(False)
    w.continent_checkboxes["AS"].setChecked(False)
    assert w.selected_continents == set(main.CONTINENT_CODES) - {"NA", "AS"}, \
        "esclusione NA/AS non applicata"
    assert not w.continent_settings_cbs["NA"].isChecked() \
        and not w.continent_settings_cbs["AS"].isChecked(), \
        "checkbox Impostazioni non sincronizzate"
    assert "NA" in w.continent_btn.text() and "AS" in w.continent_btn.text(), \
        f"testo pulsante continenti errato: {w.continent_btn.text()}"
    _stored_c = _c_qs.value("filters/continents", [], type=list) or []
    assert "NA" not in _stored_c and "AS" not in _stored_c \
        and "EU" in _stored_c, "continenti esclusi non salvati"
    w.continent_settings_cbs["NA"].setChecked(True)
    assert w.continent_checkboxes["NA"].isChecked(), \
        "checkbox barra filtri non sincronizzata da Impostazioni"
    assert "NA" in w.selected_continents and "AS" not in w.selected_continents
    w._select_all_continents()
    assert w.selected_continents == set(main.CONTINENT_CODES), \
        "Seleziona tutti continenti non ripristina"
    w._select_no_continents()
    assert not w.selected_continents, "Deseleziona tutti continenti fallito"
finally:
    w._apply_continent_selection(sorted(_c_old_sel), apply=False)
    if _c_old_qs is None:
        _c_qs.remove("filters/continents")
    else:
        _c_qs.setValue("filters/continents", _c_old_qs)
    if _c_old_legacy is None:
        _c_qs.remove("filters/continent")
    else:
        _c_qs.setValue("filters/continent", _c_old_legacy)
    w._apply_filter()
assert w.dock_spot.titleBarWidget() is not None, \
    "barra titolo dock Spot non sostituita"
assert w.spot_list.horizontalHeader().isHidden(), \
    "intestazione tabella non nascosta nella lista a card"
if w.spot_list.rowCount() > 0:
    assert w.spot_list.rowHeight(0) >= 80, "card spot troppo bassa"
assert w.spot_list.isColumnHidden(1) and not w.spot_list.isColumnHidden(0), \
    "lista a card: colonne dati non nascoste"
assert "topBar" in _QApp.instance().styleSheet(), \
    "foglio di stile dashboard non applicato"
assert "globe3d" in _mv_ui.HTML and "setGlobeMode" in _mv_ui.HTML \
    and "__applyMapMode" in _mv_ui.HTML and "globeYaw" in _mv_ui.HTML, \
    "globo 3D non presente nella pagina mappa"
assert "requestGlobeDraw" in _mv_ui.HTML and "globeRAF" not in _mv_ui.HTML, \
    "globo 3D non ottimizzato (ridisegno solo su richiesta)"
assert "vectorBaseLayer" in _mv_ui.HTML and "updateArcs" in _mv_ui.HTML \
    and "flatLegend" in _mv_ui.HTML and "fitWorld2D" in _mv_ui.HTML \
    and "lastNewestSpotId" in _mv_ui.HTML and "user-station" in _mv_ui.HTML, \
    "mappa 2D vettoriale in stile anteprima incompleta"
assert w.menuBar().cornerWidget(Qt.TopRightCorner) is not None, \
    "orologio UTC non agganciato all'angolo destro dei menu"
_ui_clock_x = w.top_utc.mapTo(w, w.top_utc.rect().topLeft()).x()
assert _ui_clock_x > w.width() * 0.70, \
    "orologio UTC non all'estrema destra della finestra"
from PySide6.QtWidgets import QListView as _QLV, QHBoxLayout as _QHBox
from PySide6.QtWidgets import QToolBar as _QToolBar
assert w.settings_list.flow() == _QLV.Flow.LeftToRight \
    and w.settings_list.height() <= 60, \
    "menu Impostazioni non disposto su un'unica riga"
assert isinstance(w.filter_bar.layout(), _QHBox) \
    and isinstance(w.filter_toolbar, _QToolBar) \
    and w.filter_toolbar.height() <= 60, \
    "barra filtri non disposta su un'unica riga"
assert hasattr(w.map, "map_mode_changed") and hasattr(w.map, "spot_clicked"), \
    "segnali globo 3D mancanti nel ponte mappa"
_ui_qs = _QS()
_ui_old_mode = _ui_qs.value("ui/map_mode", None)
_ui_old_bands = {n: cb.isChecked() for n, cb in w.band_checkboxes.items()}
_ui_old_mode_idx = w.mode_combo.currentIndex()
_ui_old_current_mode = w.current_mode
try:
    # Toggle vista 2D/3D e persistenza
    w._on_map_mode_changed("3d")
    assert _ui_qs.value("ui/map_mode", "", type=str) == "3d", \
        "modalità mappa 3D non salvata"
    assert w.rail_globe.property("active") is True, \
        "icona Globo non attiva in 3D"
    w._set_map_mode("2d")
    assert _ui_qs.value("ui/map_mode", "", type=str) == "2d", \
        "modalità mappa 2D non salvata"
    w._on_rail_globe()
    assert w._map_mode == "3d", "rail Globo non attiva il 3D"
    w._on_rail_globe()
    assert w._map_mode == "2d", "rail Globo non torna al 2D"
    # Pillole banda sincronizzate con i filtri
    w.band_pills["20m"].click()
    assert w._get_selected_bands() == ["20m"], "pillola banda non filtra"
    assert w.band_pills["20m"].isChecked() and not w.band_pills["ALL"].isChecked(), \
        "stato pillole banda errato"
    w.band_pills["ALL"].click()
    assert len(w._get_selected_bands()) == len(_G1_BANDS), \
        "pillola Tutte non ripristina le bande"
    # Chip modo sincronizzati con mode_combo
    w.mode_chips["CW"].click()
    assert w.mode_combo.currentData() == "CW" and w.mode_chips["CW"].isChecked(), \
        "chip CW non sincronizzato"
    w.mode_chips[None].click()
    assert w.mode_combo.currentData() is None and w.mode_chips[None].isChecked(), \
        "chip Tutti non sincronizzato"
finally:
    for _n, _v in _ui_old_bands.items():
        w.band_checkboxes[_n].blockSignals(True)
        w.band_checkboxes[_n].setChecked(_v)
        w.band_checkboxes[_n].blockSignals(False)
    w._refresh_band_pills()
    w.mode_combo.blockSignals(True)
    w.mode_combo.setCurrentIndex(_ui_old_mode_idx)
    w.mode_combo.blockSignals(False)
    w.current_mode = _ui_old_current_mode
    w._refresh_mode_chips()
    if _ui_old_mode is None:
        _ui_qs.remove("ui/map_mode")
    else:
        _ui_qs.setValue("ui/map_mode", _ui_old_mode)
    w._apply_filter()

# Chiusura finestra: tutti i servizi, i timer e l'audio vengono arrestati
_cluster_stops = []
_orig_cluster_stop = w.cluster.stop
def _spy_cluster_stop():
    _cluster_stops.append(True)
    _orig_cluster_stop()
w.cluster.stop = _spy_cluster_stop
_ws_stops = []
_had_ws_listener = w.wsjtx_listener is not None
if _had_ws_listener:
    _orig_ws_stop = w.wsjtx_listener.stop
    def _spy_ws_stop():
        _ws_stops.append(True)
        _orig_ws_stop()
    w.wsjtx_listener.stop = _spy_ws_stop
w.close()
assert _cluster_stops, "la chiusura non ferma il DX Cluster"
assert not _had_ws_listener or _ws_stops, "la chiusura non ferma WSJT-X"
assert all(not t.isActive() for t in (
    w.timer, w.second_timer, w.alert_timer, w.adif_timer, w.solar_timer,
    w.sat_timer, w.aos_timer, w.pskr_timer, w._search_timer)), \
    "timer ancora attivi dopo la chiusura"
assert w.alert_sounds._closed, "audio non arrestato dopo la chiusura"
assert w._shutdown_done, "shutdown non eseguito"

print(f"   versione {__version__} — interfaccia OK")
EOF

echo
echo "✓ Tutti i controlli superati: puoi committare."
