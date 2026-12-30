import logging
import os

from version import __version__

log = logging.getLogger(__name__)
import signal
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone

from PySide6.QtCore import (QLockFile, QObject, QPoint, QSettings, QSize, Qt,
                            QTimer, QUrl, Signal)
from PySide6.QtGui import QAction, QIcon, QPalette, QColor, QDesktopServices, QFont, QShortcut, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QMenu, QSplitter, QStatusBar, QSystemTrayIcon, QVBoxLayout,
    QWidget, QStackedWidget, QPushButton, QFormLayout, QToolButton, QWidgetAction,
    QSlider, QDialog, QTextEdit, QSpinBox, QDialogButtonBox, QScrollArea, QFrame,
    QDockWidget, QMessageBox, QFileDialog, QListWidget, QListWidgetItem,
    QGridLayout, QSizePolicy, QToolBar, QListView
)

from adif_log import (AdifLog, NEW_BAND, NEW_CALL, NEW_COUNTRY, WORKED,
                      WORK_FILTERS, default_adif_path, matches_work_filter,
                      normalize_call)
from dxcc_table import continent_for_call
from alerts_audio import AlertSounds
from geo import (maidenhead_to_latlon, haversine_km, initial_bearing,
                 latlon_to_maidenhead, maidenhead_square_center, sunrise_sunset)
from map_view import MapView, valid_call
from models import (BANDS, Spot, band_from_freq, parse_alert_entries,
                    spot_matches_alert, spot_matches_search)
from providers.spothole import SpotholeProvider, XotaProvider
from satellite_passes import find_passes
from satellite_passes_dialog import SatellitePassesDialog
from solar_dashboard import SolarDashboard
from satellite_provider import (SatelliteProvider, SatelliteTLE,
                             spoken_satellite_name)
from spot_list import SpotList
from wsjtx_listener import WSJTXListener
from psk_provider import PSKReporterProvider
from push_notify import PushNotifier, alert_text, calling_text
from rig_control import RigClient, RigError, hamlib_mode
from update_check import UpdateChecker
from cluster_client import (
    ClusterClient, DEFAULT_HOST as CLUSTER_DEFAULT_HOST,
    DEFAULT_PORT as CLUSTER_DEFAULT_PORT,
    SETTINGS_CALLSIGN as CLUSTER_SET_CALLSIGN,
    SETTINGS_HIDE_SKIMMER as CLUSTER_SET_HIDE_SKIMMER,
    SETTINGS_HOST as CLUSTER_SET_HOST, SETTINGS_PASSWORD as CLUSTER_SET_PASSWORD,
    SETTINGS_PORT as CLUSTER_SET_PORT,
    SETTINGS_SEND_ENABLED as CLUSTER_SET_SEND_ENABLED,
    get_cluster_config, is_skimmer_spot, normalize_host_port,
)
from spot_report_dialog import ReportSpotDialog
from theme import DARK_QSS


class _RigResult(QObject):
    """Ponte thread→GUI per l'esito della sintonizzazione."""
    done = Signal(object)


class _PushResult(QObject):
    """Ponte thread→GUI per l'esito della prova push."""
    done = Signal(object)


class _BridgeResult(QObject):
    """Ponte thread→GUI per l'esito dell'installazione del ponte autonomo."""
    done = Signal(object)


class _RailButton(QFrame):
    """Voce della barra laterale con icona sopra ed etichetta sotto."""

    clicked = Signal()

    def __init__(self, icon_text, label, tooltip="", parent=None):
        super().__init__(parent)
        self.setObjectName("railItem")
        self.setFixedSize(60, 52)
        self.setCursor(Qt.PointingHandCursor)
        if tooltip:
            self.setToolTip(tooltip)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 5, 0, 3)
        lay.setSpacing(0)
        self._icon = QLabel(icon_text)
        self._icon.setObjectName("railIcon")
        self._icon.setAlignment(Qt.AlignCenter)
        self._label = QLabel(label)
        self._label.setObjectName("railText")
        self._label.setAlignment(Qt.AlignCenter)
        lay.addWidget(self._icon)
        lay.addWidget(self._label)
        self.set_active(False)

    def set_active(self, active):
        self.setProperty("active", bool(active))
        self.style().unpolish(self)
        self.style().polish(self)
        for w in (self._icon, self._label):
            w.style().unpolish(w)
            w.style().polish(w)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


def _asset_path(name: str) -> str:
    """Percorso di una risorsa, sia in sviluppo sia nel pacchetto PyInstaller."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def _acquire_instance_lock():
    """Blocca una seconda istanza dell'app (evita processi in background)."""
    lock = QLockFile(os.path.join(tempfile.gettempdir(), "dxcluster-map.lock"))
    if lock.tryLock(100):
        return lock
    return None


APP_ICON = _asset_path("icon.png")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

CONTINENTS = [
    ("Tutti", None), ("Europa", "EU"), ("Nord America", "NA"),
    ("Sud America", "SA"), ("Asia", "AS"), ("Africa", "AF"),
    ("Oceania", "OC"), ("Antartide", "AN"),
]
CONTINENT_CHOICES = [(code, label) for label, code in CONTINENTS if code]
CONTINENT_CODES = [code for code, _label in CONTINENT_CHOICES]

# QSY rapidi per banda (frequenze di dial più usate, kHz).
# I modi digitali vengono inviati alla radio come USB-D (PKTUSB).
QSY_PRESETS = {
    "FT8": {"160m": 1842.0, "80m": 3573.0, "60m": 5357.0, "40m": 7074.0,
            "30m": 10136.0, "20m": 14074.0, "17m": 18100.0, "15m": 21074.0,
            "12m": 24915.0, "10m": 28074.0, "6m": 50280.0,
            "4m": 70154.0, "2m": 144174.0, "70cm": 432174.0},
    "FT4": {"160m": 1847.5, "80m": 3575.0, "60m": 5357.5, "40m": 7047.5,
            "30m": 10140.0, "20m": 14080.0, "17m": 18104.0, "15m": 21080.0,
            "12m": 24919.0, "10m": 28080.0, "6m": 50318.0,
            "2m": 144170.0, "70cm": 432170.0},
    "CW": {"160m": 1830.0, "80m": 3530.0, "40m": 7020.0, "30m": 10118.0,
           "20m": 14020.0, "17m": 18086.0, "15m": 21025.0, "12m": 24895.0,
           "10m": 28040.0, "6m": 50100.0,
           "2m": 144050.0, "70cm": 432050.0},
}


def make_qsy_spot(band: str, mode: str):
    """Spot sintetico per un QSY rapido (riusa il percorso di sintonia)."""
    return Spot(
        spotter="", dx_call=f"{band} {mode}",
        freq_khz=QSY_PRESETS[mode][band], mode=mode,
        comment="QSY rapido", timestamp=datetime.now(timezone.utc),
        source="qsy")

_GUIDE_HTML = """
<h2>Guida rapida</h2>
<h3>Scorciatoie da tastiera</h3>
<table width="100%" border="1" cellspacing="0" cellpadding="4">
<tr><th>Combinazione</th><th>Azione</th></tr>
<tr><td><b>Ctrl+1</b></td><td>Spot — sorgente <b>Cluster (Spothole)</b></td></tr>
<tr><td><b>Ctrl+2</b></td><td><b>DX Cluster</b> — sorgente telnet diretta</td></tr>
<tr><td><b>Ctrl+3</b></td><td><b>xOTA</b> — passa a SOTA / POTA / WWFF</td></tr>
<tr><td><b>Ctrl+4</b></td><td><b>Log ADIF</b> — apre Impostazioni → Log ADIF</td></tr>
<tr><td><b>Ctrl+5</b></td><td><b>Avvisi</b> — apre Impostazioni → Avvisi</td></tr>
<tr><td><b>Ctrl+6</b></td><td><b>Propagazione</b> — scheda completa HamQSL</td></tr>
<tr><td><b>Ctrl+7</b></td><td>Alterna <b>Mappa 2D / Globo 3D</b></td></tr>
<tr><td><b>Ctrl+8</b></td><td><b>WSJT-X</b> — sorgente decodifiche UDP locali</td></tr>
<tr><td><b>Ctrl+0</b></td><td><b>Impostazioni</b></td></tr>
<tr><td><b>Ctrl+F</b></td><td>Modifica i nominativi in <b>Avvisi</b></td></tr>
<tr><td><b>Ctrl+Shift+F</b></td><td>Cerca nell'elenco spot</td></tr>
<tr><td><b>F5</b></td><td>Aggiorna subito gli spot</td></tr>
<tr><td><b>F9</b></td><td>Ricarica il log ADIF</td></tr>
<tr><td><b>F10</b></td><td>Passaggi satelliti e polar plot</td></tr>
<tr><td><b>F11</b></td><td>Solo mappa (mostra/nasconde i pannelli laterali)</td></tr>
<tr><td><b>Esc</b></td><td>Chiude il Dettaglio, torna all'elenco o esce da Solo mappa</td></tr>
</table>

<h3>Barra laterale sinistra</h3>
<ul>
<li><b>Spot</b> — attiva la sorgente <b>Cluster (Spothole)</b> (cluster web). Quando è la sorgente attiva il tasto è evidenziato con bordo e sfondo ciano.</li>
<li><b>DX Cluster</b> — attiva la sorgente <b>DX Cluster (telnet)</b>: connessione diretta al nodo configurato in <i>Impostazioni → Cluster</i>.</li>
<li><b>xOTA</b> — apre il menu delle attivazioni: <b>SOTA</b>, <b>POTA</b> e <b>WWFF</b>.</li>
<li><b>WSJT-X</b> — attiva la sorgente delle decodifiche <b>WSJT-X</b> ricevute via UDP locale (porta predefinita 2237). In questa vista compare il selettore <b>Tutti (CQ + QSO)</b> / <b>Solo CQ / QRZ</b>.</li>
<li><b>Log</b> — apre <i>Impostazioni → Log ADIF</i> (file ADIF, worked-before B4/NUOVO/BANDA).</li>
<li><b>Avvisi</b> — apre <i>Impostazioni → Avvisi</i> (suoni, voce, notifiche push).</li>
<li><b>Propag.</b> — apre la scheda completa della propagazione HF (HamQSL).</li>
<li><b>Globo</b> — alterna la mappa piana 2D e il globo 3D; si illumina quando il 3D è attivo.</li>
<li><b>Setup</b> — apre le Impostazioni.</li>
</ul>

<h3>Funzioni principali</h3>
<ul>
<li><b>Sorgenti multiple</b> — Cluster (Spothole), DX Cluster via telnet, WSJT-X, PSK Reporter, SOTA, POTA e WWFF.</li>
<li><b>Filtri</b> — pillole banda, chip modo (Tutti / CW / Fonia / Digitale), <b>continenti dello spotter</b> (menu <i>Spot da</i> o <i>Impostazioni → Filtri</i>: togli la spunta per escludere NA, EU, AS, SA, AF, OC, AN), ricerca testuale, <i>Da lavorare</i> (log ADIF), nominativi nascosti, età massima e solo spot nuovi.</li>
<li><b>Mappa 2D e Globo 3D</b> — clic sulla mappa per coordinate, locator, distanza/azimut e <i>Rotta verso</i>; nel globo 3D trascina per ruotare, usa la rotella per lo zoom e clicca un marker per aprire il dettaglio. La linea di collegamento è una sola: segue lo spot attivo e passa automaticamente al nuovo spot in arrivo.</li>
<li><b>Dettaglio stazione</b> — cliccando uno spot si apre a destra: nominativo, paese, frequenza, modo, stato log ADIF, spotter, distanza e locator. Da lì puoi sintonizzare la radio, cercare su QRZ, copiare le info, nascondere il nominativo o inviare uno spot manuale.</li>
<li><b>WSJT-X: rispondere a una decodifica</b> — con la sorgente <b>WSJT-X</b> attiva, fai <b>doppio clic</b> su una decodifica nell'elenco (con l'opzione attiva in <i>Impostazioni → Radio</i>). L'app invia a WSJT-X il comando <i>Reply</i> della decodifica, come il doppio clic nella <i>Band Activity</i>: per un <b>CQ/QRZ</b> WSJT-X imposta DX Call e avvia la chiamata; per altre decodifiche prepara il QSO ma richiede <b>Enable Tx</b> in WSJT-X. Serve <i>Accept UDP requests</i> attivo in WSJT-X (Settings → Reporting).</li>
<li><b>WSJT-X: CQ e QSO in corso</b> — l'app riceve tutti i messaggi <i>Decode</i> di WSJT-X, non solo i CQ. Nei messaggi diretti del tipo <i>DESTINATARIO TRASMETTITORE report</i> viene usato il nominativo di destra (il trasmettitore, cioè quello effettivamente ricevuto). Il selettore nella barra WSJT-X permette di scegliere <b>Tutti (CQ + QSO)</b> oppure <b>Solo CQ / QRZ</b>.</li>
<li><b>Invio spot manuale</b> — da menu <i>Cluster → Invia spot…</i>, dal clic destro su uno spot o dal pulsante nel Dettaglio. Richiede conferma esplicita, mostra l'anteprima del comando e non parte mai in automatico dalle decodifiche WSJT-X.</li>
<li><b>Radio Hamlib</b> — doppio clic su uno spot per sintonizzare la radio; <i>Radio → QSY rapidi</i> per frequenze FT8/FT4/CW preimpostate.</li>
<li><b>Satelliti</b> — posizione in tempo reale, etichetta, traiettoria e passaggi con polar plot (F10).</li>
<li><b>Ponte UDP</b> — inoltra i datagrammi WSJT-X ad altri programmi (es. WavelogGate) anche guardando il Cluster.</li>
<li><b>Impostazioni</b> — Stazione, Log ADIF, Avvisi, Filtri, Radio, Cluster, Sorgenti, Aggiornamenti e questa Guida.</li>
</ul>
"""


class MainWindow(QMainWindow):
    REFRESH_MS = 60_000
    ALERT_CHECK_MS = 10_000
    SOLAR_REFRESH_MS = 30 * 60 * 1000
    SATELLITE_REFRESH_MS = 6 * 60 * 60 * 1000
    SPOT_TTL_SECONDS = 30 * 60
    MAX_SPOTS_IN_MEMORY = 1000

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"DX Cluster Map v{__version__}")
        self.resize(1480, 880)
        self._shutdown_done = False

        # --- Stato ---
        self.provider = SpotholeProvider()
        self.sota_provider = XotaProvider("SOTA")
        self.pota_provider = XotaProvider("POTA")
        self.wwff_provider = XotaProvider("WWFF")
        self.sat_provider = SatelliteProvider()
        self.all_spots = []
        self.current_mode = None
        self.current_continent = None
        self.selected_continents = set(CONTINENT_CODES)
        self._map_ready = False   # True quando la pagina Leaflet è pronta
        self.last_refresh_ts = None
        self._notified_ids = set()
        self.current_spot_detail = None
        self.distance_unit = "km"
        self.hidden_calls = set()   # nominativi nascosti (normalizzati)
        self._map_offline = False   # True se la mappa usa il fallback locale

        # Log ADIF per worked-before e avvisi sonori/vocali
        self.adif = AdifLog()
        self.adif_path = (QSettings().value("log/adif_path", "", type=str)
                          or default_adif_path())
        self.alert_sounds = AlertSounds(self)
        self.passes_dialog = None

        # Controllo radio via rigctld (condiviso con WSJT-X/WavelogGate)
        self.rig_bridge = _RigResult(self)
        self.rig_bridge.done.connect(self._on_rig_result)
        self._rig_busy = False

        # Controllo nuove release (solo avviso, nessun download automatico)
        self.update_checker = UpdateChecker(__version__, self)
        self.update_checker.update_available.connect(
            self._on_update_available)

        # Notifiche push sul telefono (Telegram/ntfy) per gli alert
        self.push_notifier = PushNotifier()
        self.push_bridge = _PushResult(self)
        self.push_bridge.done.connect(self._on_push_test_result)
        self.bridge_bridge = _BridgeResult(self)
        self.bridge_bridge.done.connect(self._on_bridge_install_result)

        # Sorgente dati: "cluster" (Spothole), "wsjtx" (UDP locale) o "pskr"
        self.data_source = "cluster"
        # Momenti dei cambi sorgente: diventano righe rosse di separazione
        # nella lista spot (sopra il blocco nuovo, sotto quello precedente).
        self._source_switches = []
        # Aggiornamento lista differito durante i burst di decodifiche WSJT-X
        self._filter_refresh_pending = False
        self.wsjtx_listener = None
        self.wsjtx_last_status = {}
        self.pskr_provider = PSKReporterProvider(
            QSettings().value("user/pskr_receiver", "", type=str))
        self.pskr_timer = QTimer(self)
        self.pskr_timer.setInterval(10 * 60 * 1000)  # ~1 query ogni 10 min (limite PSKR)
        self.pskr_timer.timeout.connect(self._on_pskr_timer)
        self._pskr_backoff_min = 0  # minuti extra prima del prossimo polling

        # DX Cluster telnet diretto: una sola sessione, riusata dalla
        # sorgente "dxcluster" oppure aperta al bisogno per l'invio spot.
        self.cluster = ClusterClient(self)
        self.cluster.spot_received.connect(self._on_cluster_spot)
        self.cluster.status_changed.connect(self._on_cluster_status)
        self.cluster.send_finished.connect(self._on_cluster_send_finished)
        self._cluster_test_client = None
        self._cluster_state = "disconnected"
        self._cluster_status_message = "Disconnesso dal cluster"
        self.report_dialog = None
        self.last_send_result = None
        self._configure_cluster_client()

        # Stato satelliti
        self.all_tles = []
        self.sat_checkboxes = {}
        self.selected_sats = set()
        self._aos_notified = set()

        # Stato locator
        self.user_lat = None
        self.user_lng = None
        self._last_applied_locator = ""
        self.locator_status_label = QLabel("")
        self.locator_status_label.setStyleSheet("color: #888; font-size: 11px;")

        # --- Banner di errore ---
        self.error_banner = QLabel()
        self.error_banner.setStyleSheet(
            "background-color: #dc3545; color: white; padding: 8px; "
            "font-weight: bold; border-radius: 4px;"
        )
        self.error_banner.setAlignment(Qt.AlignCenter)
        self.error_banner.hide()

        # --- Tray Icon ---
        self.tray_icon = QSystemTrayIcon(QIcon(APP_ICON), self)
        self.tray_icon.setToolTip("DX Cluster Map")
        self.tray_menu = QMenu()
        exit_action = QAction("Esci", self)
        exit_action.triggered.connect(self._quit_app)
        self.tray_menu.addAction(exit_action)
        self.tray_icon.setContextMenu(self.tray_menu)
        self.tray_icon.show()

        # --- Mappa ---
        self.map = MapView()

        # La barra filtri crea anche band_checkboxes/mode_combo: costruiamola
        # prima della lista spot, così le pillole e i chip restano sincroni.
        self.filter_bar = self._build_filter_bar()
        self.topbar = self._build_topbar()

        # --- Dock: Spot (sinistro) e Dettaglio (destro) ---
        self.dock_spot = QDockWidget("Spot", self)
        self.dock_spot.setObjectName("dockSpot")
        self.dock_spot.setFeatures(
            QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetClosable)
        self.page_list = self._build_list_page()
        self.dock_spot.setWidget(self.page_list)
        self.dock_spot.setMinimumWidth(440)
        self._hide_dock_title(self.dock_spot)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.dock_spot)

        self.dock_detail = QDockWidget("Dettaglio stazione", self)
        self.dock_detail.setObjectName("dockDetail")
        self.dock_detail.setFeatures(
            QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetClosable)
        self.page_detail = self._build_detail_page()
        self.dock_detail.setWidget(self.page_detail)
        self.dock_detail.setMinimumWidth(330)
        self._hide_dock_title(self.dock_detail)
        self.addDockWidget(Qt.RightDockWidgetArea, self.dock_detail)
        self.dock_detail.hide()

        # --- Layout principale: banner errori + mappa ---
        main_widget = QWidget()
        main_layout = QVBoxLayout(main_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        main_layout.addWidget(self.error_banner)
        main_layout.addWidget(self.map, 1)

        self.setCentralWidget(main_widget)

        # Barra superiore e barra filtri vivono in due QToolBar a piena
        # larghezza (sopra rail, elenco, mappa e dettaglio): una sola riga
        # ciascuna, layout lineare.
        self.topbar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.top_toolbar = QToolBar(self)
        self.top_toolbar.setObjectName("topToolbar")
        self.top_toolbar.setMovable(False)
        self.top_toolbar.setFloatable(False)
        self.top_toolbar.setFixedHeight(61)
        self.top_toolbar.addWidget(self.topbar)
        self.addToolBar(Qt.TopToolBarArea, self.top_toolbar)

        self.filter_bar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.filter_toolbar = QToolBar(self)
        self.filter_toolbar.setObjectName("filterToolbar")
        self.filter_toolbar.setMovable(False)
        self.filter_toolbar.setFloatable(False)
        self.filter_toolbar.setFixedHeight(53)
        self.filter_toolbar.addWidget(self.filter_bar)
        self.addToolBarBreak(Qt.TopToolBarArea)
        self.addToolBar(Qt.TopToolBarArea, self.filter_toolbar)

        self._build_menus()
        self.setStatusBar(QStatusBar())
        self._build_statusbar()

        # --- Ripristino impostazioni e Connessioni ---
        self._restore_settings()
        self._connect_signals()

        # --- Timer ---
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(self.REFRESH_MS)

        self.second_timer = QTimer(self)
        self.second_timer.timeout.connect(self._update_status)
        self.second_timer.start(1000)

        self.alert_timer = QTimer(self)
        self.alert_timer.timeout.connect(self._check_alerts)
        self.alert_timer.start(self.ALERT_CHECK_MS)

        # Ricarica automatica del log ADIF quando il file cambia (WSJT-X lo
        # aggiorna a ogni QSO registrato).
        self.adif_timer = QTimer(self)
        self.adif_timer.timeout.connect(self._check_adif_changed)
        self.adif_timer.start(60_000)

        self.solar_timer = QTimer(self)
        self.solar_timer.timeout.connect(self._update_solar)
        self.solar_timer.start(self.SOLAR_REFRESH_MS)
        QTimer.singleShot(1000, self._update_solar)

        self.sat_timer = QTimer(self)
        self.sat_timer.timeout.connect(self._update_satellites)
        self.sat_timer.start(self.SATELLITE_REFRESH_MS)
        QTimer.singleShot(2000, self._update_satellites)

        # Avvisi di passaggio satellite (AOS) ogni minuto
        self.aos_timer = QTimer(self)
        self.aos_timer.timeout.connect(self._check_satellite_aos)
        self.aos_timer.start(60_000)
        QTimer.singleShot(20_000, self._check_satellite_aos)

        self.map.loadFinished.connect(self._on_map_loaded)

    # ---------- Costruzione UI ----------
    def _hide_dock_title(self, dock):
        """Nasconde la barra del titolo del dock (l'intestazione è interna)."""
        bar = QWidget()
        bar.setFixedHeight(0)
        dock.setTitleBarWidget(bar)

    def _build_topbar(self):
        """Barra superiore: logo, ricerca, propagazione, orologio UTC."""
        bar = QFrame()
        bar.setObjectName("topBar")
        bar.setFixedHeight(60)
        h = QHBoxLayout(bar)
        h.setContentsMargins(14, 0, 16, 0)
        h.setSpacing(12)

        logo = QLabel("◎")
        logo.setObjectName("brandLogo")
        logo.setFixedSize(38, 38)
        logo.setAlignment(Qt.AlignCenter)
        h.addWidget(logo)

        brand = QVBoxLayout()
        brand.setContentsMargins(0, 0, 0, 0)
        brand.setSpacing(1)
        title = QLabel("DX Cluster Map")
        title.setObjectName("brandTitle")
        sub = QLabel("CLUSTER · MAPPA · LOGBOOK")
        sub.setObjectName("brandSub")
        brand.addStretch(1)
        brand.addWidget(title)
        brand.addWidget(sub)
        brand.addStretch(1)
        h.addLayout(brand)

        # Ricerca testuale (stessa API di prima: self.search_edit)
        search_box = QFrame()
        search_box.setObjectName("topSearch")
        search_box.setMinimumWidth(180)
        search_box.setMaximumWidth(470)
        search_box.setFixedHeight(36)
        search_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        sh = QHBoxLayout(search_box)
        sh.setContentsMargins(10, 0, 8, 0)
        sh.setSpacing(6)
        s_icon = QLabel("🔎")
        s_icon.setObjectName("topSearchIcon")
        sh.addWidget(s_icon)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            "Cerca nominativo, frequenza, commento…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setToolTip(
            "Filtra elenco e mappa: con più parole devono comparire tutte.\n"
            "Premi Invio per applicare subito.")
        sh.addWidget(self.search_edit, 1)
        kbd = QLabel("Ctrl+Shift+F")
        kbd.setObjectName("topSearchKbd")
        sh.addWidget(kbd)
        h.addWidget(search_box, 1)
        h.addStretch(1)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(200)
        self._search_timer.timeout.connect(self._apply_filter)

        self.solar_dashboard = SolarDashboard()
        h.addWidget(self.solar_dashboard)

        gear = QToolButton()
        gear.setObjectName("gearBtn")
        gear.setText("⚙")
        gear.setFixedSize(36, 36)
        gear.setToolTip("Impostazioni (Stazione, Log, Filtri, Radio, Cluster…)")
        gear.clicked.connect(self._open_settings)
        h.addWidget(gear)
        return bar

    def _build_list_page(self):
        """Pannello sinistro: rail di navigazione + feed spot a card."""
        page = QWidget()
        page.setObjectName("spotPage")
        outer = QHBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # --- rail verticale ---
        rail = QFrame()
        rail.setObjectName("spotRail")
        rail.setFixedWidth(68)
        rv = QVBoxLayout(rail)
        rv.setContentsMargins(4, 10, 4, 8)
        rv.setSpacing(4)
        rv.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.rail_spot = _RailButton("◎", "Spot",
                                     "Sorgente Cluster (Spothole) — Ctrl+1")
        self.rail_spot.clicked.connect(self._on_rail_spot)
        rv.addWidget(self.rail_spot)
        self.rail_dx = _RailButton("▥", "DX Cluster",
                                   "Sorgente DX Cluster (telnet) — Ctrl+2")
        self.rail_dx.clicked.connect(self._on_rail_dx)
        rv.addWidget(self.rail_dx)
        self.rail_xota = _RailButton("△", "xOTA",
                                     "Sorgenti SOTA / POTA / WWFF — Ctrl+3")
        self.rail_xota.clicked.connect(self._on_rail_xota)
        rv.addWidget(self.rail_xota)
        self.rail_wsjtx = _RailButton("≋", "WSJT-X",
                                      "Sorgente decodifiche WSJT-X (UDP) — Ctrl+8")
        self.rail_wsjtx.clicked.connect(self._on_rail_wsjtx)
        rv.addWidget(self.rail_wsjtx)
        self.rail_log = _RailButton("▤", "Log",
                                    "Log ADIF e worked-before — Ctrl+4")
        self.rail_log.clicked.connect(lambda: self._open_settings_page("adif"))
        rv.addWidget(self.rail_log)
        self.rail_alerts = _RailButton("♢", "Avvisi",
                                       "Avvisi sonori, voce e push — Ctrl+5")
        self.rail_alerts.clicked.connect(lambda: self._open_settings_page("avvisi"))
        rv.addWidget(self.rail_alerts)
        self.rail_prop = _RailButton("☀", "Propag.",
                                     "Propagazione HF (HamQSL) — Ctrl+6")
        self.rail_prop.clicked.connect(self._on_rail_prop)
        rv.addWidget(self.rail_prop)
        self.rail_globe = _RailButton("◍", "Globo",
                                      "Mappa 2D / Globo 3D — Ctrl+7")
        self.rail_globe.clicked.connect(self._on_rail_globe)
        rv.addWidget(self.rail_globe)
        rv.addStretch(1)
        self.rail_setup = _RailButton("⚙", "Setup",
                                      "Impostazioni — Ctrl+0")
        self.rail_setup.clicked.connect(self._open_settings)
        rv.addWidget(self.rail_setup)
        outer.addWidget(rail)

        # --- feed spot ---
        feed = QWidget()
        feed.setObjectName("feedPanel")
        v = QVBoxLayout(feed)
        v.setContentsMargins(14, 12, 12, 8)
        v.setSpacing(7)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        title_box = QVBoxLayout()
        title_box.setContentsMargins(0, 0, 0, 0)
        title_box.setSpacing(1)
        title = QLabel("Spot")
        title.setObjectName("feedTitle")
        self.feed_sub_label = QLabel("Live · 0 spot in elenco")
        self.feed_sub_label.setObjectName("feedSub")
        self.feed_sub_label.setTextFormat(Qt.RichText)
        title_box.addWidget(title)
        title_box.addWidget(self.feed_sub_label)
        head.addLayout(title_box)
        head.addStretch(1)
        self.live_pill = QLabel("● LIVE")
        self.live_pill.setObjectName("livePill")
        head.addWidget(self.live_pill, 0, Qt.AlignTop)
        v.addLayout(head)

        # pillole banda (sincronizzate con band_checkboxes)
        band_box = QWidget()
        band_grid = QGridLayout(band_box)
        band_grid.setContentsMargins(0, 0, 0, 0)
        band_grid.setHorizontalSpacing(4)
        band_grid.setVerticalSpacing(4)
        self.band_pills = {}
        pill_items = [("ALL", "Tutte")] + [
            (name, name) for name, _lo, _hi in BANDS]
        for idx, (val, label) in enumerate(pill_items):
            btn = QPushButton(label)
            btn.setObjectName("bandPill")
            btn.setCheckable(True)
            btn.setFixedHeight(24)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip(
                "Mostra tutte le bande" if val == "ALL"
                else f"Mostra solo la banda {label}")
            btn.clicked.connect(
                lambda _checked=False, band_val=val:
                self._on_band_pill_clicked(band_val))
            band_grid.addWidget(btn, idx // 8, idx % 8)
            self.band_pills[val] = btn
        for col in range(8):
            band_grid.setColumnStretch(col, 1)
        v.addWidget(band_box)

        # chip modo (sincronizzati con mode_combo)
        chips_row = QHBoxLayout()
        chips_row.setContentsMargins(0, 0, 0, 0)
        chips_row.setSpacing(4)
        self.mode_chips = {}
        for label, value in (("Tutti", None), ("CW", "CW"),
                             ("Fonia", "PHONE"), ("Digitale", "DIGITAL")):
            chip = QPushButton(label)
            chip.setObjectName("modeChip")
            chip.setCheckable(True)
            chip.setCursor(Qt.PointingHandCursor)
            chip.clicked.connect(
                lambda _checked=False, mode_val=value:
                self._on_mode_chip_clicked(mode_val))
            chips_row.addWidget(chip)
            self.mode_chips[value] = chip
        chips_row.addStretch(1)
        hint = QLabel("Tocca una card per aggiornare il globo")
        hint.setObjectName("feedHint")
        chips_row.addWidget(hint)
        v.addLayout(chips_row)

        # Barra di trasmissione WSJT-X: visibile solo con sorgente WSJT-X.
        self.wsjtx_bar = QFrame()
        self.wsjtx_bar.setObjectName("wsjtxBar")
        wb = QHBoxLayout(self.wsjtx_bar)
        wb.setContentsMargins(8, 5, 8, 5)
        wb.setSpacing(6)
        wlbl = QLabel("WSJT-X")
        wlbl.setObjectName("wsjtxBarLabel")
        wb.addWidget(wlbl)
        self.wsjtx_filter_combo = QComboBox()
        self.wsjtx_filter_combo.addItem("Tutti (CQ + QSO)", userData="all")
        self.wsjtx_filter_combo.addItem("Solo CQ / QRZ", userData="cq")
        self.wsjtx_filter_combo.setToolTip(
            "Tutti: mostra i CQ e anche i QSO in corso (per i messaggi "
            "diretti viene usato il nominativo di destra, cioè il "
            "trasmettitore effettivamente ricevuto).\n"
            "Solo CQ / QRZ: mostra soltanto le chiamate CQ/QRZ.")
        self.wsjtx_filter_combo.setMinimumWidth(145)
        self.wsjtx_filter_combo.currentIndexChanged.connect(
            self._on_wsjtx_filter_changed)
        wb.addWidget(self.wsjtx_filter_combo)
        wb.addStretch(1)
        hint = QLabel("Doppio clic su una decodifica per rispondere in WSJT-X")
        hint.setObjectName("feedHint")
        wb.addWidget(hint)
        self.wsjtx_bar.setVisible(False)
        v.addWidget(self.wsjtx_bar)

        # filtro "Da lavorare" + pulizia elenco
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(6)
        work_lbl = QLabel("Da lavorare")
        work_lbl.setObjectName("fieldLabel")
        actions.addWidget(work_lbl)
        self.work_combo = QComboBox()
        for label, value in WORK_FILTERS:
            self.work_combo.addItem(label, userData=value)
        self.work_combo.setMinimumWidth(120)
        self.work_combo.setToolTip(
            "Filtra gli spot in base al log ADIF:\n"
            "nuovi DXCC, nuova banda, nuovi nominativi oppure escludi i B4.\n"
            "Se il log ADIF non è caricato, il filtro non nasconde nulla.")
        actions.addWidget(self.work_combo)
        actions.addStretch(1)
        self.btn_clear_spots = QPushButton("🧹 Pulisci")
        self.btn_clear_spots.setToolTip(
            "Svuota l'elenco degli spot ricevuti e la mappa.\n"
            "In modalità WSJT-X l'elenco riparte dalle nuove decodifiche;\n"
            "nel Cluster dal prossimo aggiornamento (60 s).")
        self.btn_clear_spots.clicked.connect(self._clear_spot_list)
        actions.addWidget(self.btn_clear_spots)
        v.addLayout(actions)

        self.spot_list = SpotList()
        v.addWidget(self.spot_list, 1)
        outer.addWidget(feed, 1)

        self._refresh_band_pills()
        self._refresh_mode_chips()
        return page

    # ---------- Azioni rail / pillole / chip ----------
    def _select_source(self, source):
        """Attiva una sorgente dal menu/rail e aggiorna l'evidenziazione."""
        idx = self.source_combo.findData(source)
        if idx < 0:
            return
        if self.source_combo.currentIndex() == idx:
            self._refresh_rail_active()
            names = {
                "cluster": "Cluster (Spothole)",
                "dxcluster": "DX Cluster (telnet)",
                "wsjtx": "WSJT-X",
                "sota": "SOTA", "pota": "POTA", "wwff": "WWFF",
                "pskr": "PSK Reporter",
            }
            self.statusBar().showMessage(
                f"Sorgente già attiva: {names.get(source, source)}", 2500)
        else:
            self.source_combo.setCurrentIndex(idx)

    def _refresh_rail_active(self):
        if not hasattr(self, "rail_spot"):
            return
        source = getattr(self, "data_source", "cluster")
        mapping = {
            "cluster": self.rail_spot,
            "dxcluster": self.rail_dx,
            "wsjtx": self.rail_wsjtx,
        }
        xota = source in ("sota", "pota", "wwff")
        for btn in (self.rail_spot, self.rail_dx, self.rail_xota,
                    self.rail_wsjtx):
            btn.set_active(btn is mapping.get(source)
                           or (btn is self.rail_xota and xota))

    def _on_rail_spot(self):
        self._select_source("cluster")

    def _on_rail_dx(self):
        self._select_source("dxcluster")

    def _on_rail_wsjtx(self):
        self._select_source("wsjtx")

    def _on_rail_xota(self):
        menu = QMenu(self)
        cur = self.source_combo.currentData()
        for code, label in (("sota", "SOTA"), ("pota", "POTA"),
                            ("wwff", "WWFF")):
            act = menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(cur == code)
            act.triggered.connect(
                lambda _checked=False, c=code: self._select_source(c))
        menu.exec(self.rail_xota.mapToGlobal(
            QPoint(0, self.rail_xota.height())))

    def _on_rail_xota_cycle(self):
        order = ["sota", "pota", "wwff"]
        cur = self.source_combo.currentData()
        nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else order[0]
        self._select_source(nxt)

    def _on_rail_prop(self):
        self.solar_dashboard._open_details()

    def _on_rail_globe(self):
        mode = "2d" if getattr(self, "_map_mode", "2d") == "3d" else "3d"
        self._set_map_mode(mode)

    @staticmethod
    def _wsjtx_message_is_cq(spot):
        """True se la decodifica WSJT-X è un CQ o QRZ."""
        msg = (getattr(spot, "wsjtx_message", "") or "").strip().upper()
        tokens = msg.split()
        return bool(tokens and tokens[0].rstrip("*").startswith(("CQ", "QRZ")))

    def _on_wsjtx_filter_changed(self, _index):
        if not hasattr(self, "wsjtx_filter_combo"):
            return
        only_cq = self.wsjtx_filter_combo.currentData() == "cq"
        QSettings().setValue("filters/wsjtx_only_cq", only_cq)
        self._apply_filter()

    def _on_band_pill_clicked(self, value):
        if value == "ALL":
            self._select_all_bands()
            return
        for name, cb in self.band_checkboxes.items():
            cb.blockSignals(True)
            cb.setChecked(name == value)
            cb.blockSignals(False)
        self._on_band_selection_changed()

    def _refresh_band_pills(self):
        if not hasattr(self, "band_pills"):
            return
        selected = self._get_selected_bands()
        all_on = len(selected) == len(BANDS)
        for val, btn in self.band_pills.items():
            btn.blockSignals(True)
            if val == "ALL":
                btn.setChecked(all_on)
            else:
                btn.setChecked((not all_on) and val in selected)
            btn.blockSignals(False)

    def _on_mode_chip_clicked(self, value):
        idx = self.mode_combo.findData(value)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)

    def _refresh_mode_chips(self):
        if not hasattr(self, "mode_chips"):
            return
        cur = self.mode_combo.currentData()
        for val, btn in self.mode_chips.items():
            btn.blockSignals(True)
            btn.setChecked(val == cur)
            btn.blockSignals(False)

    def _clear_spot_list(self):
        """Pulisce elenco e mappa: si riparte da zero con le nuove ricezioni."""
        self.all_spots = []
        self._source_switches = []
        self._notified_ids.clear()
        self.current_spot_detail = None
        self._refresh_wsjtx_controls()
        self._apply_filter()
        self.statusBar().showMessage(
            "Elenco ripulito: in attesa di nuove ricezioni", 4000)
        log.info("Elenco spot ripulito manualmente")

    def _labeled_field(self, text, widget):
        """Campo con etichetta sopra il controllo: la barra si spiega da sola."""
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(1)
        label = QLabel(text)
        label.setObjectName("fieldLabel")
        v.addWidget(label)
        v.addWidget(widget)
        return box

    def _build_filter_bar(self):
        """Barra di filtri rapida sopra la mappa, con etichette esplicite."""
        bar = QWidget()
        bar.setObjectName("filterBar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(12, 3, 12, 4)
        h.setSpacing(9)

        # Sorgente dati (41): Cluster, WSJT-X o PSK Reporter
        self.source_combo = QComboBox()
        self.source_combo.addItem("Cluster (Spothole)", userData="cluster")
        self.source_combo.addItem("DX Cluster (telnet)", userData="dxcluster")
        self.source_combo.addItem("WSJT-X (UDP locale)", userData="wsjtx")
        self.source_combo.addItem("PSK Reporter (ricezioni)", userData="pskr")
        self.source_combo.addItem("SOTA (attivazioni)", userData="sota")
        self.source_combo.addItem("POTA (attivazioni)", userData="pota")
        self.source_combo.addItem("WWFF (attivazioni)", userData="wwff")
        self.source_combo.setMinimumWidth(165)
        self.source_combo.setToolTip(
            "Cluster: dati Spothole — DX Cluster: telnet diretto al nodo "
            "(configurabile in Impostazioni → Cluster) — WSJT-X: decodifiche "
            "via UDP locale — PSK Reporter: le tue ricezioni caricate da "
            "WSJT-X (richiede la spunta \"Abilita rilevamento PSK Reporter\" "
            "in WSJT-X) — SOTA/POTA/WWFF: attivazioni via Spothole "
            "(doppio clic per sintonizzare)"
        )
        h.addWidget(self._labeled_field("Modalità operativa", self.source_combo))

        # Filtro Bande
        self.band_btn = QToolButton()
        self.band_btn.setText("Tutte")
        self.band_btn.setPopupMode(QToolButton.InstantPopup)
        self.band_btn.setToolTip("Bande da mostrare sulla mappa")
        self.band_menu = QMenu(self.band_btn)

        action_all = self.band_menu.addAction("Seleziona tutte")
        action_all.triggered.connect(self._select_all_bands)
        action_none = self.band_menu.addAction("Deseleziona tutte")
        action_none.triggered.connect(self._select_no_bands)
        self.band_menu.addSeparator()

        widget_cb = QWidget()
        layout_cb = QVBoxLayout(widget_cb)
        layout_cb.setContentsMargins(5, 5, 5, 5)
        layout_cb.setSpacing(2)

        self.band_checkboxes = {}
        for name, _low, _high in BANDS:
            cb = QCheckBox(name)
            cb.setChecked(True)
            cb.stateChanged.connect(self._on_band_selection_changed)
            layout_cb.addWidget(cb)
            self.band_checkboxes[name] = cb

        widget_action = QWidgetAction(self.band_menu)
        widget_action.setDefaultWidget(widget_cb)
        self.band_menu.addAction(widget_action)
        self.band_btn.setMenu(self.band_menu)
        h.addWidget(self._labeled_field("Bande", self.band_btn))

        # Menu Satelliti (inizialmente vuoto, si popola dopo il fetch)
        self.sat_btn = QToolButton()
        self.sat_btn.setText("Nessuno")
        self.sat_btn.setMinimumWidth(100)
        self.sat_btn.setPopupMode(QToolButton.InstantPopup)
        self.sat_btn.setToolTip("Satelliti da mostrare sulla mappa")
        self.sat_menu = QMenu(self.sat_btn)
        self.sat_btn.setMenu(self.sat_menu)
        h.addWidget(self._labeled_field("Satelliti", self.sat_btn))

        # Filtro Modo
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Tutti", userData=None)
        self.mode_combo.addItem("CW", userData="CW")
        self.mode_combo.addItem("Fonia", userData="PHONE")
        self.mode_combo.addItem("Digitale", userData="DIGITAL")
        self.mode_combo.setMinimumWidth(86)
        h.addWidget(self._labeled_field("Modi", self.mode_combo))

        # Filtro Continenti (selezione multipla: togli la spunta per escludere)
        self.continent_btn = QToolButton()
        self.continent_btn.setText("Tutti")
        self.continent_btn.setMinimumWidth(110)
        self.continent_btn.setPopupMode(QToolButton.InstantPopup)
        self.continent_btn.setToolTip(
            "Continenti dello spotter da mostrare: togli la spunta per "
            "escludere un continente (es. NA, EU, AS…).")
        self.continent_menu = QMenu(self.continent_btn)
        act_all_c = self.continent_menu.addAction("Seleziona tutti")
        act_all_c.triggered.connect(self._select_all_continents)
        act_none_c = self.continent_menu.addAction("Deseleziona tutti")
        act_none_c.triggered.connect(self._select_no_continents)
        self.continent_menu.addSeparator()
        cont_widget = QWidget()
        cont_layout = QVBoxLayout(cont_widget)
        cont_layout.setContentsMargins(5, 5, 5, 5)
        cont_layout.setSpacing(2)
        self.continent_checkboxes = {}
        for code, label in CONTINENT_CHOICES:
            cb = QCheckBox(f"{code} — {label}")
            cb.setChecked(True)
            cb.toggled.connect(
                lambda checked, c=code:
                self._on_continent_checkbox_toggled(c, checked))
            cont_layout.addWidget(cb)
            self.continent_checkboxes[code] = cb
        cont_action = QWidgetAction(self.continent_menu)
        cont_action.setDefaultWidget(cont_widget)
        self.continent_menu.addAction(cont_action)
        self.continent_btn.setMenu(self.continent_menu)
        h.addWidget(self._labeled_field("Spot da", self.continent_btn))

        # Target locator (16): analisi della rotta
        self.target_edit = QLineEdit()
        self.target_edit.setPlaceholderText("es. KM04")
        self.target_edit.setMaxLength(6)
        self.target_edit.setFixedWidth(92)
        self.target_edit.setToolTip("Locator di destinazione per l'analisi della rotta")
        self.target_info = QLabel("")
        self.target_info.setStyleSheet("color: #888; font-size: 11px;")
        self.target_info.setWordWrap(False)
        tgt_box = QWidget()
        tgt_h = QHBoxLayout(tgt_box)
        tgt_h.setContentsMargins(0, 0, 0, 0)
        tgt_h.setSpacing(6)
        self.target_info.setMaximumWidth(180)
        tgt_h.addWidget(self.target_edit)
        tgt_h.addWidget(self.target_info, 1)
        h.addWidget(self._labeled_field("Rotta verso", tgt_box))

        # Alert
        self.alert_edit = QLineEdit()
        self.alert_edit.setPlaceholderText("nominativi separati da virgola")
        self.alert_edit.setFixedWidth(175)
        self.alert_edit.setToolTip("Evidenzia ed avvisa per questi nominativi (Ctrl+F)")
        h.addWidget(self._labeled_field("Avvisi", self.alert_edit))
        h.addStretch(1)
        self.source_status_label = QLabel("")
        self.source_status_label.setStyleSheet("color: #7e96b0; font-size: 11px;")
        self.source_status_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.source_status_label.setMaximumWidth(260)
        self.source_status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        h.addWidget(self.source_status_label)
        self._build_settings_dialog()
        return bar

    def _build_settings_dialog(self):
        """Dialogo ⚙ Impostazioni: sezioni a schede laterali."""
        self.settings_dialog = QDialog(self)
        self.settings_dialog.setWindowTitle("Impostazioni")
        self.settings_dialog.resize(1020, 730)
        self.settings_dialog.setMinimumWidth(920)

        outer = QVBoxLayout(self.settings_dialog)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Schede in un'unica riga orizzontale in alto (più lineare).
        self.settings_list = QListWidget()
        self.settings_list.setObjectName("settingsTabs")
        self.settings_list.setFlow(QListView.Flow.LeftToRight)
        self.settings_list.setWrapping(False)
        self.settings_list.setUniformItemSizes(False)
        self.settings_list.setFixedHeight(48)
        self.settings_list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.settings_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.settings_list.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(self.settings_list)

        self.settings_stack = QStackedWidget()
        outer.addWidget(self.settings_stack, 1)

        self.settings_pages = {}
        self._settings_page_keys = []
        self.settings_list.currentRowChanged.connect(
            self._on_settings_page_changed)

        # --- Stazione ---
        form = self._settings_page("stazione", "Stazione")
        self.locator_edit = QLineEdit()
        self.locator_edit.setPlaceholderText("es. JN45")
        self.locator_edit.setMaxLength(6)
        form.addRow("Locator:", self.locator_edit)
        form.addRow(self.locator_status_label)

        self.callsign_edit = QLineEdit()
        self.callsign_edit.setMaxLength(16)
        self.callsign_edit.setPlaceholderText("es. IK1XYZ")
        self.callsign_edit.setToolTip(
            "Il tuo nominativo: serve a riconoscere le stazioni che ti chiamano "
            "e a personalizzare gli avvisi vocali")
        form.addRow("Nominativo:", self.callsign_edit)

        self.unit_combo = QComboBox()
        self.unit_combo.addItem("km", userData="km")
        self.unit_combo.addItem("miglia", userData="mi")
        form.addRow("Unità distanza:", self.unit_combo)
        form.addRow(self._settings_hint(
            "Il nominativo e il locator servono per distanze, rotta e avvisi."))

        # --- Log ADIF ---
        form = self._settings_page("adif", "Log ADIF")
        adif_row = QWidget()
        adif_layout = QHBoxLayout(adif_row)
        adif_layout.setContentsMargins(0, 0, 0, 0)
        self.adif_path_edit = QLineEdit()
        self.adif_path_edit.setPlaceholderText(
            "es. ~/.local/share/WSJT-X/wsjtx_log.adi")
        self.adif_path_edit.setToolTip(
            "Log ADIF di WSJT-X: gli spot già a log vengono marcati B4 e i "
            "nuovi DXCC/bande sono evidenziati")
        adif_layout.addWidget(self.adif_path_edit, 1)
        self.adif_browse_btn = QPushButton("Sfoglia…")
        self.adif_browse_btn.clicked.connect(self._browse_adif)
        adif_layout.addWidget(self.adif_browse_btn)
        form.addRow("File ADIF:", adif_row)

        self.adif_status_label = QLabel("")
        self.adif_status_label.setStyleSheet("color: #8d9099; font-size: 11px;")
        self.adif_status_label.setWordWrap(True)
        form.addRow(self.adif_status_label)
        form.addRow(self._settings_hint(
            "Gli spot già a log vengono marcati B4; i nuovi DXCC o bande "
            "sono evidenziati."))

        # --- Avvisi ---
        form = self._settings_page("avvisi", "Avvisi")
        self.sound_cb = QCheckBox("Segnale sonoro")
        self.voice_cb = QCheckBox("Voce (sintesi vocale)")
        form.addRow(self.sound_cb)
        form.addRow(self.voice_cb)

        self.voice_engine_combo = QComboBox()
        self.voice_engine_combo.addItem("Sistema (voce del sistema)",
                                        userData="system")
        piper_label = "Piper — Serena (naturale)"
        if not AlertSounds.piper_available():
            piper_label += " — non disponibile"
        self.voice_engine_combo.addItem(piper_label, userData="piper")
        self.voice_engine_combo.setToolTip(
            "Voce neurale Serena: più naturale e comprensibile.\n"
            "Funziona offline; se non è inclusa nel pacchetto viene usata\n"
            "la voce di sistema.")
        self.voice_engine_combo.currentIndexChanged.connect(
            self._on_voice_engine_changed)
        form.addRow("Tipo di voce:", self.voice_engine_combo)

        self.voice_engine_status = QLabel("")
        self.voice_engine_status.setStyleSheet(
            "color: #8d9099; font-size: 11px;")
        self.voice_engine_status.setWordWrap(True)
        form.addRow(self.voice_engine_status)
        self._update_voice_engine_status()

        audio_row = QWidget()
        audio_layout = QHBoxLayout(audio_row)
        audio_layout.setContentsMargins(0, 0, 0, 0)
        audio_layout.addWidget(QLabel("Volume:"))
        self.volume_slider = QSlider(Qt.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(70)
        self.volume_slider.setToolTip("Volume degli avvisi sonori")
        audio_layout.addWidget(self.volume_slider, 1)
        self.audio_test_btn = QPushButton("Prova")
        self.audio_test_btn.clicked.connect(self._test_audio)
        audio_layout.addWidget(self.audio_test_btn)
        form.addRow(audio_row)
        form.addRow(self._settings_hint(
            "Gli alert per nominativo si impostano nella barra sopra la mappa "
            "o da Filtri → Modifica alert."))

        form.addRow(QLabel("Avvisi sul telefono (push)"))
        self.telegram_cb = QCheckBox("Telegram")
        self.telegram_cb.setToolTip(
            "Invia gli alert come messaggi di un bot Telegram.\n"
            "Apri @BotFather, crea un bot con /newbot e incolla qui il token;\n"
            "poi avvia la chat col bot (tasto Avvia). Il chat ID viene\n"
            "rilevato automaticamente alla prima Prova.")
        form.addRow(self.telegram_cb)

        tg_row = QWidget()
        tg_layout = QHBoxLayout(tg_row)
        tg_layout.setContentsMargins(0, 0, 0, 0)
        self.telegram_token_edit = QLineEdit()
        self.telegram_token_edit.setPlaceholderText("token del bot")
        self.telegram_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        tg_layout.addWidget(QLabel("Token:"))
        tg_layout.addWidget(self.telegram_token_edit, 1)
        tg_layout.addWidget(QLabel("Chat ID:"))
        self.telegram_chat_edit = QLineEdit()
        self.telegram_chat_edit.setPlaceholderText("(auto)")
        self.telegram_chat_edit.setMaximumWidth(110)
        tg_layout.addWidget(self.telegram_chat_edit)
        form.addRow(tg_row)

        self.ntfy_cb = QCheckBox("ntfy")
        self.ntfy_cb.setToolTip(
            "Invia gli alert come notifiche dell'app ntfy.\n"
            "Installa ntfy sul telefono e abbonati a un topic lungo e\n"
            "casuale (es. dxcm-9f3ka82xz): quel nome è la tua chiave.")
        form.addRow(self.ntfy_cb)

        ntfy_row = QWidget()
        ntfy_layout = QHBoxLayout(ntfy_row)
        ntfy_layout.setContentsMargins(0, 0, 0, 0)
        ntfy_layout.addWidget(QLabel("Topic:"))
        self.ntfy_topic_edit = QLineEdit()
        self.ntfy_topic_edit.setPlaceholderText("es. dxcm-9f3ka82xz")
        ntfy_layout.addWidget(self.ntfy_topic_edit, 1)
        ntfy_layout.addWidget(QLabel("Server:"))
        self.ntfy_server_edit = QLineEdit("https://ntfy.sh")
        self.ntfy_server_edit.setMaximumWidth(150)
        ntfy_layout.addWidget(self.ntfy_server_edit)
        form.addRow(ntfy_row)

        push_row = QWidget()
        push_layout = QHBoxLayout(push_row)
        push_layout.setContentsMargins(0, 0, 0, 0)
        push_layout.addStretch(1)
        self.push_test_btn = QPushButton("Prova push")
        self.push_test_btn.clicked.connect(self._test_push)
        push_layout.addWidget(self.push_test_btn)
        form.addRow(push_row)

        self.push_status_label = QLabel(
            "Le push partono solo con un canale abilitato e salvato (OK).")
        self.push_status_label.setStyleSheet(
            "color: #8d9099; font-size: 11px;")
        self.push_status_label.setWordWrap(True)
        form.addRow(self.push_status_label)
        form.addRow(self._settings_hint(
            "Il PC deve restare acceso con l'app aperta: la notifica arriva "
            "sul telefono in pochi secondi, ovunque ti trovi."))

        # --- Filtri ---
        form = self._settings_page("filtri", "Filtri")
        cont_box = QWidget()
        cont_grid = QGridLayout(cont_box)
        cont_grid.setContentsMargins(0, 0, 0, 0)
        cont_grid.setHorizontalSpacing(16)
        cont_grid.setVerticalSpacing(4)
        self.continent_settings_cbs = {}
        for idx, (code, label) in enumerate(CONTINENT_CHOICES):
            cb = QCheckBox(f"{code} — {label}")
            cb.setChecked(True)
            cb.setToolTip(
                "Togli la spunta per escludere gli spot originati da "
                "questo continente (spotter)")
            cb.toggled.connect(
                lambda checked, c=code:
                self._on_continent_setting_toggled(c, checked))
            cont_grid.addWidget(cb, idx // 2, idx % 2)
            self.continent_settings_cbs[code] = cb
        form.addRow("Continenti spotter:", cont_box)

        self.new_spots_cb = QCheckBox("Mostra solo gli spot nuovi")
        self.new_spots_cb.setToolTip(
            "Nasconde gli spot più vecchi del limite indicato qui sotto.")
        form.addRow(self.new_spots_cb)

        age_widget = QWidget()
        ah = QHBoxLayout(age_widget)
        ah.setContentsMargins(0, 0, 0, 0)
        ah.addWidget(QLabel("Età massima:"))
        self.age_slider = QSlider(Qt.Horizontal)
        self.age_slider.setRange(1, 30)
        self.age_slider.setValue(5)
        self.age_slider.setToolTip("Età massima degli spot \"nuovi\" (minuti)")
        ah.addWidget(self.age_slider, 1)
        self.age_label = QLabel("5m")
        ah.addWidget(self.age_label)
        form.addRow(age_widget)

        alert_row = QWidget()
        alert_layout = QHBoxLayout(alert_row)
        alert_layout.setContentsMargins(0, 0, 0, 0)
        self.alert_settings_btn = QPushButton("🔔 Modifica alert…")
        self.alert_settings_btn.clicked.connect(self._focus_alert_edit)
        alert_layout.addWidget(self.alert_settings_btn)
        alert_layout.addStretch(1)
        form.addRow("Alert:", alert_row)

        form.addRow(QLabel("Nominativi nascosti"))
        self.hidden_calls_list = QListWidget()
        self.hidden_calls_list.setMaximumHeight(110)
        self.hidden_calls_list.setSelectionMode(
            QListWidget.SelectionMode.ExtendedSelection)
        self.hidden_calls_list.setToolTip(
            "Gli spot di questi nominativi non compaiono in elenco, mappa "
            "e avvisi")
        form.addRow(self.hidden_calls_list)
        hidden_row = QWidget()
        hidden_layout = QHBoxLayout(hidden_row)
        hidden_layout.setContentsMargins(0, 0, 0, 0)
        self.hidden_remove_btn = QPushButton("Rimuovi selezionati")
        self.hidden_remove_btn.clicked.connect(
            self._remove_selected_hidden_calls)
        hidden_layout.addWidget(self.hidden_remove_btn)
        self.hidden_clear_btn = QPushButton("Svuota elenco")
        self.hidden_clear_btn.clicked.connect(self._clear_hidden_calls)
        hidden_layout.addWidget(self.hidden_clear_btn)
        hidden_layout.addStretch(1)
        form.addRow(hidden_row)

        form.addRow(self._settings_hint(
            "Bande, modi e continenti si scelgono anche nella barra dei "
            "filtri in alto a destra (menu \"Spot da\" per includere o "
            "escludere più continenti). Ricerca e filtro \"Da lavorare\" "
            "sono sopra l'elenco spot. Per nascondere un nominativo: clic "
            "destro su uno spot oppure pulsante nel pannello Dettaglio. "
            "Queste modifiche si applicano subito, anche senza premere OK."))

        # --- Radio ---
        form = self._settings_page("radio", "Radio (Hamlib)")
        self.rig_cb = QCheckBox(
            "Sintonizza la radio con doppio clic sugli spot")
        self.rig_cb.setToolTip(
            "Usa un rigctld già in ascolto (lo stesso di WSJT-X e WavelogGate).\n"
            "Il doppio clic invia solo la frequenza; la radio non viene "
            "sintonizzata se è in trasmissione.")
        form.addRow(self.rig_cb)

        rig_row = QWidget()
        rig_layout = QHBoxLayout(rig_row)
        rig_layout.setContentsMargins(0, 0, 0, 0)
        rig_layout.addWidget(QLabel("Server:"))
        self.rig_host_edit = QLineEdit("127.0.0.1")
        self.rig_host_edit.setMaximumWidth(150)
        rig_layout.addWidget(self.rig_host_edit)
        rig_layout.addWidget(QLabel("Porta:"))
        self.rig_port_spin = QSpinBox()
        self.rig_port_spin.setRange(1024, 65535)
        self.rig_port_spin.setValue(4532)
        self.rig_port_spin.setMaximumWidth(90)
        rig_layout.addWidget(self.rig_port_spin)
        self.rig_test_btn = QPushButton("Prova")
        self.rig_test_btn.clicked.connect(self._test_rig)
        rig_layout.addWidget(self.rig_test_btn)
        rig_layout.addStretch(1)
        form.addRow("rigctld:", rig_row)

        self.rig_mode_cb = QCheckBox(
            "Imposta anche il modo (USB-D/CW/FM…), non solo la frequenza")
        self.rig_mode_cb.setToolTip(
            "Con WSJT-X è preferibile lasciarlo disattivato: il modo Data/Pkt "
            "viene gestito dal programma digitale. I modi digitali usano USB-D.")
        form.addRow(self.rig_mode_cb)

        self.rig_reply_cb = QCheckBox(
            "Al doppio clic su una decodifica WSJT-X, invia anche il Reply")
        self.rig_reply_cb.setToolTip(
            "In modalità WSJT-X il doppio clic sintonizza la radio e invia "
            "a WSJT-X il Reply per quella stazione (come doppio clic nella "
            "sua finestra Band Activity).")
        form.addRow(self.rig_reply_cb)

        self.rig_status_label = QLabel("")
        self.rig_status_label.setStyleSheet("color: #8d9099; font-size: 11px;")
        self.rig_status_label.setWordWrap(True)
        form.addRow(self.rig_status_label)
        form.addRow(self._settings_hint(
            "Il doppio clic invia la frequenza; la radio non viene "
            "sintonizzata mentre trasmette."))

        # --- Cluster (telnet diretto + invio spot manuale) ---
        form = self._settings_page("cluster", "Cluster (telnet)")
        _cs = QSettings()
        cl_row = QWidget()
        cl_layout = QHBoxLayout(cl_row)
        cl_layout.setContentsMargins(0, 0, 0, 0)
        cl_layout.addWidget(QLabel("Nodo:"))
        self.cluster_host_edit = QLineEdit(
            _cs.value(CLUSTER_SET_HOST, CLUSTER_DEFAULT_HOST, type=str)
            or CLUSTER_DEFAULT_HOST)
        self.cluster_host_edit.setPlaceholderText("es. dxc.w3lpl.net")
        self.cluster_host_edit.setToolTip(
            "Indirizzo del nodo DX Cluster (telnet). Accetta anche host:porta;\n"
            "nessun comando viene inviato se non il login e, su tua conferma,\n"
            "il comando DX per lo spot manuale.")
        cl_layout.addWidget(self.cluster_host_edit, 1)
        cl_layout.addWidget(QLabel("Porta:"))
        self.cluster_port_spin = QSpinBox()
        self.cluster_port_spin.setRange(1, 65535)
        self.cluster_port_spin.setValue(
            _cs.value(CLUSTER_SET_PORT, CLUSTER_DEFAULT_PORT, type=int))
        self.cluster_port_spin.setMaximumWidth(90)
        cl_layout.addWidget(self.cluster_port_spin)
        self.cluster_test_btn = QPushButton("Prova")
        self.cluster_test_btn.setToolTip(
            "Prova solo connessione e login (nessuno spot viene inviato)")
        self.cluster_test_btn.clicked.connect(self._test_cluster)
        cl_layout.addWidget(self.cluster_test_btn)
        form.addRow("Connessione:", cl_row)

        self.cluster_call_edit = QLineEdit(
            _cs.value(CLUSTER_SET_CALLSIGN, "", type=str))
        self.cluster_call_edit.setMaxLength(16)
        self.cluster_call_edit.setPlaceholderText(
            self._my_callsign() or "es. IK1XYZ")
        self.cluster_call_edit.setToolTip(
            "Nominativo usato per il login al nodo e come spotter.\n"
            "Se vuoto viene usato il nominativo della Stazione.")
        form.addRow("Nominativo cluster:", self.cluster_call_edit)

        self.cluster_password_edit = QLineEdit(
            _cs.value(CLUSTER_SET_PASSWORD, "", type=str))
        self.cluster_password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.cluster_password_edit.setPlaceholderText(
            "lascia vuota se il nodo non la richiede")
        self.cluster_password_edit.setToolTip(
            "Password facoltativa richiesta da alcuni nodi (es. per il login\n"
            "registrato o per inviare spot). Lasciala vuota se il nodo non\n"
            "la chiede. È salvata in chiaro nelle impostazioni locali.")
        form.addRow("Password (facoltativa):", self.cluster_password_edit)

        self.cluster_send_cb = QCheckBox(
            "Abilita invio spot manuale al cluster")
        self.cluster_send_cb.setToolTip(
            "Spento di default. Anche se attivo, lo spot parte solo dal\n"
            "dialogo Invia spot… dopo la tua conferma esplicita: nessun\n"
            "auto-spot dalle decodifiche WSJT-X.")
        form.addRow(self.cluster_send_cb)

        self.cluster_hide_skimmer_cb = QCheckBox(
            "Nascondi gli spot automatici RBN/skimmer")
        self.cluster_hide_skimmer_cb.setToolTip(
            "Gli spot dei nodi automatici (spotter con -#, es. W3LPL-#)\n"
            "restano nascosti da elenco e mappa solo nella sorgente DX Cluster.")
        form.addRow(self.cluster_hide_skimmer_cb)

        self.cluster_status_label = QLabel(
            "La password è salvata in chiaro nelle impostazioni locali; "
            "lasciala vuota se il nodo non la richiede.")
        self.cluster_status_label.setStyleSheet(
            "color: #8d9099; font-size: 11px;")
        self.cluster_status_label.setWordWrap(True)
        form.addRow(self.cluster_status_label)
        form.addRow(self._settings_hint(
            "Sorgente \"DX Cluster (telnet)\": ricezione in diretta dal nodo "
            "(una sola connessione, riconnessione automatica). Invio spot: "
            "solo manuale dal menu Cluster → Invia spot… o dal clic destro su "
            "uno spot, con anteprima del comando e conferma; bloccato sul "
            "proprio nominativo, con limiti di frequenza (uno ogni 10 s, "
            "niente doppioni ravvicinati, massimo 30 l'ora) e nessun "
            "reinvio automatico se l'esito è incerto. Il nodo predefinito è "
            "pubblico e non gestito da noi: verifica le sue regole."))

        # --- Sorgenti ---
        form = self._settings_page("sorgenti", "Sorgenti")
        self.pskr_edit = QLineEdit()
        self.pskr_edit.setMaxLength(16)
        self.pskr_edit.setPlaceholderText("es. IK1XYZ")
        self.pskr_edit.setText(QSettings().value(
            "user/pskr_receiver", "", type=str))
        self.pskr_edit.setToolTip(
            "Nominativo ricevitore per la sorgente \"PSK Reporter\":\n"
            "le ricezioni caricate da WSJT-X con questa spunta attiva")
        form.addRow("Nominativo PSK Reporter:", self.pskr_edit)

        self.port_spin = QSpinBox()
        self.port_spin.setRange(1024, 65535)
        self.port_spin.setValue(QSettings().value(
            "source/wsjtx_port", 2237, type=int))
        self.port_spin.setToolTip(
            "Porta UDP su cui l'app riceve le decodifiche di WSJT-X\n"
            "(Settings > Reporting > UDP Server di WSJT-X)"
        )
        form.addRow("Porta UDP WSJT-X:", self.port_spin)

        self.relay_edit = QLineEdit()
        self.relay_edit.setPlaceholderText("127.0.0.1:2238")
        self.relay_edit.setToolTip(
            "Inoltra a questi destinatari ogni datagramma ricevuto da WSJT-X,\n"
            "inalterato (host:porta, separati da virgola).\n"
            "Serve quando WSJT-X invia all'app ma un altro programma\n"
            "(es. WavelogGate) deve continuare a ricevere gli stessi dati:\n"
            "quel programma va però spostato su una porta diversa."
        )
        self.relay_edit.setText(QSettings().value(
            "source/relay_targets", "", type=str))
        form.addRow("Inoltra a:", self.relay_edit)

        bridge_row = QWidget()
        bridge_layout = QHBoxLayout(bridge_row)
        bridge_layout.setContentsMargins(0, 0, 0, 0)
        bridge_layout.addWidget(QLabel("Ponte autonomo:"))
        self.bridge_install_btn = QPushButton("Installa ponte autonomo…")
        self.bridge_install_btn.setToolTip(
            "Installa un piccolo ponte UDP indipendente da questa app "
            "(servizio di sistema su Linux, avvio automatico su Windows):\n"
            "il fine QSO di WSJT-X arriva a WavelogGate anche con "
            "DX Cluster Map chiusa.")
        self.bridge_install_btn.clicked.connect(self._install_bridge)
        bridge_layout.addWidget(self.bridge_install_btn)
        bridge_layout.addStretch(1)
        form.addRow(bridge_row)

        self.bridge_status_label = QLabel(
            "Il ponte autonomo inoltra anche a DX Cluster Map chiusa.")
        self.bridge_status_label.setStyleSheet(
            "color: #8d9099; font-size: 11px;")
        self.bridge_status_label.setWordWrap(True)
        form.addRow(self.bridge_status_label)

        # --- Aggiornamenti ---
        form = self._settings_page("aggiornamenti", "Aggiornamenti")
        self.updates_cb = QCheckBox(
            "Controlla le nuove versioni all'avvio")
        self.updates_cb.setToolTip(
            "Una richiesta a GitHub all'avvio; se c'è una nuova release "
            "compare un avviso con il link per scaricarla.")
        form.addRow(self.updates_cb)

        version_label = QLabel(f"Versione installata: v{__version__}")
        version_label.setStyleSheet("color: #8d9099; font-size: 11px;")
        form.addRow(version_label)
        form.addRow(self._settings_hint(
            "Il controllo non scarica nulla: apre solo la pagina della "
            "release nel browser. Puoi silenziarlo per una singola versione."))

        # --- Guida ---
        form = self._settings_page("guida", "Guida")
        self.guide_edit = QTextEdit()
        self.guide_edit.setObjectName("guideText")
        self.guide_edit.setReadOnly(True)
        self.guide_edit.setMinimumHeight(430)
        self.guide_edit.setHtml(_GUIDE_HTML)
        form.addRow(self.guide_edit)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel)
        ok_btn = btns.button(QDialogButtonBox.StandardButton.Ok)
        cancel_btn = btns.button(QDialogButtonBox.StandardButton.Cancel)
        if ok_btn is not None:
            ok_btn.setText("Salva")
        if cancel_btn is not None:
            cancel_btn.setText("Annulla")
        btns.accepted.connect(self._apply_settings)
        btns.rejected.connect(self._cancel_settings)
        outer.addWidget(btns)

        self._show_settings_page(
            QSettings().value("ui/settings_page", "stazione", type=str))

    # ---------- Pagine delle Impostazioni ----------
    def _settings_page(self, key, title):
        """Crea una pagina del dialogo e la registra nella barra laterale."""
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(16, 14, 16, 14)
        form.setSpacing(9)
        heading = QLabel(title)
        heading.setStyleSheet("font-size: 15px; font-weight: bold;")
        form.addRow(heading)
        item = QListWidgetItem(title)
        fm = self.settings_list.fontMetrics()
        item.setSizeHint(QSize(fm.horizontalAdvance(title) + 46, 34))
        item.setTextAlignment(Qt.AlignCenter)
        self.settings_list.addItem(item)
        self.settings_stack.addWidget(page)
        self.settings_pages[key] = self.settings_stack.count() - 1
        self._settings_page_keys.append(key)
        return form

    @staticmethod
    def _settings_hint(text):
        label = QLabel(text)
        label.setWordWrap(True)
        label.setStyleSheet("color: #8d9099; font-size: 11px;")
        return label

    def _on_settings_page_changed(self, index):
        if not (0 <= index < self.settings_stack.count()):
            return
        self.settings_stack.setCurrentIndex(index)
        if index < len(self._settings_page_keys):
            QSettings().setValue(
                "ui/settings_page", self._settings_page_keys[index])

    def _show_settings_page(self, key):
        index = self.settings_pages.get(key, 0)
        self.settings_list.blockSignals(True)
        self.settings_list.setCurrentRow(index)
        self.settings_list.blockSignals(False)
        self.settings_stack.setCurrentIndex(index)
        QSettings().setValue("ui/settings_page", key)

    def _build_menus(self):
        mb = self.menuBar()

        # File
        m_file = mb.addMenu("&File")
        act_stats = QAction("📊 Statistiche", self)
        act_stats.triggered.connect(self._show_statistics)
        m_file.addAction(act_stats)
        act_reload_adif = QAction("🔄 Ricarica log ADIF", self)
        act_reload_adif.setShortcut(QKeySequence("F9"))
        act_reload_adif.triggered.connect(lambda: self._load_adif(notify=True))
        m_file.addAction(act_reload_adif)
        m_file.addSeparator()
        act_quit = QAction("Esci", self)
        act_quit.setShortcut(QKeySequence("Ctrl+Q"))
        act_quit.triggered.connect(self._quit_app)
        m_file.addAction(act_quit)

        # Vista
        m_view = mb.addMenu("&Vista")
        self.theme_cb = QCheckBox("Tema scuro")
        self.legend_cb = QCheckBox("Legenda sulla mappa")
        self.heat_cb = QCheckBox("Heatmap")
        self.heat_cb.setToolTip("Densità di spot per quadrato griglia (26)")
        self.grayline_cb = QCheckBox("Grayline")
        self.grayline_cb.setChecked(False)
        for cb in (self.theme_cb, self.legend_cb, self.heat_cb, self.grayline_cb):
            self._add_menu_widget(m_view, cb)
        m_view.addSeparator()
        act_fullmap = QAction("Solo mappa (F11)", self)
        act_fullmap.triggered.connect(self._toggle_full_map)
        m_view.addAction(act_fullmap)

        # Filtri (solo filtri: le preferenze stanno in Impostazioni)
        m_filters = mb.addMenu("&Filtri")
        self.new_spots_action = QAction("Solo spot nuovi", self)
        self.new_spots_action.setCheckable(True)
        self.new_spots_action.toggled.connect(
            self._on_new_spots_action_toggled)
        m_filters.addAction(self.new_spots_action)
        self.age_action = QAction("Età massima: 5 min…", self)
        self.age_action.triggered.connect(
            lambda: self._open_settings_page("filtri"))
        m_filters.addAction(self.age_action)
        m_filters.addSeparator()
        act_search = QAction("🔎 Cerca nell'elenco (Ctrl+Shift+F)", self)
        act_search.triggered.connect(self._focus_search_edit)
        m_filters.addAction(act_search)
        act_alerts = QAction("🔔 Modifica alert… (Ctrl+F)", self)
        act_alerts.triggered.connect(self._focus_alert_edit)
        m_filters.addAction(act_alerts)
        act_hidden = QAction("🚫 Nominativi nascosti…", self)
        act_hidden.triggered.connect(lambda: self._open_settings_page("filtri"))
        m_filters.addAction(act_hidden)
        m_filters.addSeparator()
        act_all_filters = QAction("Tutti i filtri…", self)
        act_all_filters.triggered.connect(
            lambda: self._open_settings_page("filtri"))
        m_filters.addAction(act_all_filters)

        # Radio
        m_radio = mb.addMenu("&Radio")
        self.rig_action = QAction("Sintonizza con doppio clic", self)
        self.rig_action.setCheckable(True)
        self.rig_action.toggled.connect(self._on_rig_action_toggled)
        m_radio.addAction(self.rig_action)
        act_tune = QAction("📻 Sintonizza spot selezionato", self)
        act_tune.triggered.connect(self._tune_current_spot)
        m_radio.addAction(act_tune)
        m_qsy = m_radio.addMenu("QSY rapidi")
        self.qsy_actions = {}
        for qmode in ("FT8", "FT4", "CW"):
            sub = m_qsy.addMenu(qmode)
            for band_name, _low, _high in BANDS:
                if band_name not in QSY_PRESETS[qmode]:
                    continue
                freq = QSY_PRESETS[qmode][band_name]
                act = sub.addAction(f"{band_name} — {freq:.1f} kHz")
                act.triggered.connect(
                    lambda _c=False, b=band_name, m=qmode:
                    self._quick_qsy(b, m))
                self.qsy_actions[(band_name, qmode)] = act
        m_radio.addSeparator()
        act_rig_test = QAction("Prova connessione…", self)
        act_rig_test.triggered.connect(self._open_rig_test)
        m_radio.addAction(act_rig_test)
        act_rig_settings = QAction("Impostazioni radio…", self)
        act_rig_settings.triggered.connect(
            lambda: self._open_settings_page("radio"))
        m_radio.addAction(act_rig_settings)

        # Cluster (telnet diretto + invio spot manuale)
        m_cluster = mb.addMenu("&Cluster")
        self.report_action = QAction("📡 Invia spot…", self)
        self.report_action.setToolTip(
            "Invia uno spot manuale al nodo DX Cluster configurato.\n"
            "Mostra prima l'anteprima e chiede conferma; nessun auto-spot.")
        self.report_action.triggered.connect(
            lambda: self._open_report_dialog(self.current_spot_detail))
        m_cluster.addAction(self.report_action)
        act_cluster_settings = QAction("Impostazioni cluster…", self)
        act_cluster_settings.triggered.connect(
            lambda: self._open_settings_page("cluster"))
        m_cluster.addAction(act_cluster_settings)

        # Satelliti
        m_sat = mb.addMenu("🛰 &Satelliti")
        act_sat_all = QAction("Seleziona tutti", self)
        act_sat_all.triggered.connect(self._select_all_sats)
        act_sat_none = QAction("Deseleziona tutti", self)
        act_sat_none.triggered.connect(self._select_no_sats)
        m_sat.addAction(act_sat_all)
        m_sat.addAction(act_sat_none)
        m_sat.addSeparator()
        act_sat_pick = QAction("Cerca e seleziona…", self)
        act_sat_pick.triggered.connect(self._open_sat_menu)
        m_sat.addAction(act_sat_pick)
        m_sat.addSeparator()
        act_sat_passes = QAction("📈 Passaggi e polar plot…", self)
        act_sat_passes.setShortcut(QKeySequence("F10"))
        act_sat_passes.triggered.connect(self._open_passes_dialog)
        m_sat.addAction(act_sat_passes)
        m_sat.addSeparator()
        self.aos_action = QAction("🔔 Avvisi di passaggio (AOS)", self)
        self.aos_action.setCheckable(True)
        self.aos_action.setChecked(True)
        self.aos_action.setToolTip(
            "Avvisa 10 minuti prima dell'AOS dei satelliti selezionati\n"
            "(suono/voce, notifica di sistema e push se attive)")
        self.aos_action.toggled.connect(self._on_aos_action_toggled)
        m_sat.addAction(self.aos_action)

        # Impostazioni
        m_settings = mb.addMenu("&Impostazioni")
        settings_pages = [
            ("Stazione…", "stazione"),
            ("Log ADIF…", "adif"),
            ("Avvisi…", "avvisi"),
            ("Filtri…", "filtri"),
            ("Radio…", "radio"),
            ("Cluster…", "cluster"),
            ("Sorgenti…", "sorgenti"),
            ("Aggiornamenti…", "aggiornamenti"),
            ("Guida…", "guida"),
        ]
        for label, key in settings_pages:
            act = QAction(label, self)
            act.triggered.connect(
                lambda _checked=False, k=key: self._open_settings_page(k))
            m_settings.addAction(act)
        m_settings.addSeparator()
        act_settings = QAction("⚙ Apri impostazioni…", self)
        act_settings.triggered.connect(self._open_settings)
        m_settings.addAction(act_settings)

        # Aiuto
        m_help = mb.addMenu("&Aiuto")
        act_guide = QAction("📖 Guida rapida", self)
        act_guide.triggered.connect(lambda: self._open_settings_page("guida"))
        m_help.addAction(act_guide)
        act_about = QAction("Informazioni", self)
        act_about.triggered.connect(self._show_about)
        m_help.addAction(act_about)

        # Orologio UTC all'estrema destra della riga dei menu (angolo alto
        # destro della finestra), separato da tutti gli altri comandi.
        clock_w = QWidget()
        clock_w.setObjectName("menuClock")
        clock_w.setFixedHeight(26)
        ch = QHBoxLayout(clock_w)
        ch.setContentsMargins(14, 0, 14, 0)
        ch.setSpacing(6)
        self.top_utc = QLabel("--:--:--")
        self.top_utc.setObjectName("topUtc")
        self.top_utc.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        top_utc_sub = QLabel("UTC")
        top_utc_sub.setObjectName("topUtcSub")
        top_utc_sub.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        ch.addWidget(self.top_utc)
        ch.addWidget(top_utc_sub)
        self.menu_clock_widget = clock_w   # mantiene vivo il widget PySide6
        mb.setCornerWidget(clock_w, Qt.TopRightCorner)

    def _add_menu_widget(self, menu, widget):
        """Inserisce un widget (checkbox, slider…) dentro un menu."""
        action = QWidgetAction(menu)
        action.setDefaultWidget(widget)
        menu.addAction(action)

    def _open_sat_menu(self):
        self.sat_btn.showMenu()

    def _build_statusbar(self):
        self.status_point = QLabel("")
        self.status_point.setStyleSheet("color: #4fc3f7;")
        self.status_point.setToolTip(
            "Ultimo punto cliccato sulla mappa: coordinate, locator, "
            "distanza e azimut dalla tua stazione")
        self.statusBar().addPermanentWidget(self.status_point)
        self.status_adif = QLabel("Log ADIF: —")
        self.status_adif.setStyleSheet("color: #8d9099;")
        self.status_adif.setToolTip("QSO caricati dal log ADIF per il worked-before")
        self.statusBar().addPermanentWidget(self.status_adif)
        self.status_rig = QLabel("")
        self.status_rig.setStyleSheet("color: #8d9099;")
        self.status_rig.setToolTip(
            "Stato della radio Hamlib (impostabile in Impostazioni → Radio)")
        self.statusBar().addPermanentWidget(self.status_rig)
        self.status_relay = QLabel("")
        self.status_relay.setStyleSheet("color: #888;")
        self.statusBar().addPermanentWidget(self.status_relay)
        self.status_utc = QLabel("")
        self.status_utc.setStyleSheet("color: #4fc3f7; font-weight: bold;")
        self.statusBar().addPermanentWidget(self.status_utc)
        relay = QSettings().value("source/relay_targets", "", type=str)
        if relay:
            self.status_relay.setText(f"Ponte → {relay}")

    def _show_about(self):
        QMessageBox.about(
            self, "Informazioni",
            f"<b>DX Cluster Map</b> v{__version__}<br>"
            "Spot radioamatoriali su mappa.<br>"
            "Sorgenti: Spothole, DX Cluster (telnet), WSJT-X (UDP), "
            "PSK Reporter, SOTA/POTA/WWFF.<br>"
            "Satelliti: elementi orbitali CelesTrak (aggiornati ogni 6 h).")

    def _on_update_available(self, info):
        """Avvisa di una nuova release con il link alla pagina di download."""
        version = info.get("version", "")
        if not version:
            return
        if QSettings().value("updates/skipped_version", "", type=str) == version:
            return
        box = QMessageBox(self)
        box.setWindowTitle("Nuova versione disponibile")
        box.setIcon(QMessageBox.Information)
        box.setTextFormat(Qt.RichText)
        box.setText(f"<b>DX Cluster Map v{version}</b> è disponibile.")
        box.setInformativeText(
            f"Stai usando la v{__version__}. Vuoi aprire la pagina di download?")
        open_btn = box.addButton("Apri la pagina di download",
                                 QMessageBox.AcceptRole)
        box.addButton("Più tardi", QMessageBox.RejectRole)
        skip_btn = box.addButton("Non avvisare per questa versione",
                                 QMessageBox.DestructiveRole)
        box.setDefaultButton(open_btn)
        box.exec()
        if box.clickedButton() is open_btn:
            QDesktopServices.openUrl(QUrl(
                info.get("url")
                or "https://github.com/IZ0FIU/DXClusterMap/releases/latest"))
        elif box.clickedButton() is skip_btn:
            QSettings().setValue("updates/skipped_version", version)

    def _build_detail_page(self):
        page = QWidget()
        page.setObjectName("detailPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(15, 12, 15, 12)
        layout.setSpacing(8)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        header = QLabel("DETTAGLIO STAZIONE")
        header.setObjectName("detailHeader")
        head.addWidget(header)
        head.addStretch(1)
        close_btn = QToolButton()
        close_btn.setObjectName("closeDetailBtn")
        close_btn.setText("✕")
        close_btn.setToolTip("Chiudi dettaglio")
        close_btn.clicked.connect(self._back_to_list)
        head.addWidget(close_btn)
        layout.addLayout(head)

        self.lbl_dx_call = QLabel("—")
        self.lbl_dx_call.setObjectName("detailCall")
        layout.addWidget(self.lbl_dx_call)

        self.lbl_country = QLabel("—")
        self.lbl_country.setObjectName("detailCountry")
        layout.addWidget(self.lbl_country)

        grid = QGridLayout()
        grid.setContentsMargins(0, 4, 0, 0)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(9)

        def metric(caption, widget):
            box = QWidget()
            v = QVBoxLayout(box)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(1)
            cap = QLabel(caption)
            cap.setObjectName("metricLabel")
            widget.setObjectName("metricValue")
            widget.setWordWrap(True)
            v.addWidget(cap)
            v.addWidget(widget)
            return box

        self.lbl_freq = QLabel("—")
        self.lbl_mode = QLabel("—")
        self.lbl_log = QLabel("—")
        self.lbl_spotter = QLabel("—")
        self.lbl_time = QLabel("—")
        self.lbl_distance = QLabel("—")
        self.lbl_locator = QLabel("—")
        grid.addWidget(metric("FREQUENZA", self.lbl_freq), 0, 0)
        grid.addWidget(metric("MODO", self.lbl_mode), 0, 1)
        grid.addWidget(metric("LOG ADIF", self.lbl_log), 1, 0)
        grid.addWidget(metric("SPOTTER", self.lbl_spotter), 1, 1)
        grid.addWidget(metric("ORA (UTC)", self.lbl_time), 2, 0)
        grid.addWidget(metric("DISTANZA", self.lbl_distance), 2, 1)
        grid.addWidget(metric("LOCATOR", self.lbl_locator), 3, 0)
        layout.addLayout(grid)

        cap = QLabel("COMMENTO")
        cap.setObjectName("metricLabel")
        layout.addSpacing(2)
        layout.addWidget(cap)
        self.lbl_comment = QLabel("—")
        self.lbl_comment.setObjectName("detailComment")
        self.lbl_comment.setWordWrap(True)
        layout.addWidget(self.lbl_comment)
        layout.addSpacing(4)

        self.btn_tune = QPushButton("📻 Sintonizza radio")
        self.btn_tune.setProperty("primary", True)
        self.btn_tune.setToolTip(
            "Sintonizza la radio sulla frequenza di questo spot (Hamlib)\n"
            "Il doppio clic sulla lista fa la stessa cosa.")
        self.btn_tune.clicked.connect(self._tune_current_spot)

        self.btn_report = QPushButton("📡 Invia spot al cluster…")
        self.btn_report.setProperty("accent", True)
        self.btn_report.setToolTip(
            "Apre il dialogo per inviare uno spot manuale al nodo DX Cluster\n"
            "(precompilato con questo spot; richiede conferma esplicita).")
        self.btn_report.clicked.connect(self._report_current_spot)

        self.btn_qrz = QPushButton("🔗 Cerca su QRZ.com")
        self.btn_qrz.clicked.connect(self._open_qrz)

        # Condivisione spot (23)
        self.btn_copy = QPushButton("📋 Copia info spot")
        self.btn_copy.setToolTip("Copia le informazioni dello spot negli appunti (23)")
        self.btn_copy.clicked.connect(self._copy_spot_info)

        self.btn_hide_call = QPushButton("🚫 Nascondi nominativo")
        self.btn_hide_call.setToolTip(
            "Nasconde questo nominativo da elenco, mappa e avvisi.\n"
            "Si ripristina da Impostazioni → Filtri → Nominativi nascosti.")
        self.btn_hide_call.clicked.connect(self._hide_current_call)

        btns = QGridLayout()
        btns.setContentsMargins(0, 2, 0, 0)
        btns.setHorizontalSpacing(7)
        btns.setVerticalSpacing(7)
        for b in (self.btn_tune, self.btn_report, self.btn_qrz,
                  self.btn_copy, self.btn_hide_call):
            b.setMinimumHeight(32)
        btns.addWidget(self.btn_tune, 0, 0)
        btns.addWidget(self.btn_report, 0, 1)
        btns.addWidget(self.btn_qrz, 1, 0)
        btns.addWidget(self.btn_copy, 1, 1)
        btns.addWidget(self.btn_hide_call, 2, 0, 1, 2)
        layout.addLayout(btns)
        layout.addStretch(1)
        return page



    # ---------- Logica Filtro Bande ----------
    def _get_selected_bands(self):
        return [name for name, cb in self.band_checkboxes.items() if cb.isChecked()]

    def _select_all_bands(self):
        for cb in self.band_checkboxes.values():
            cb.setChecked(True)

    def _select_no_bands(self):
        for cb in self.band_checkboxes.values():
            cb.setChecked(False)

    def _on_band_selection_changed(self):
        selected = self._get_selected_bands()
        
        if len(selected) == len(BANDS):
            self.band_btn.setText("Tutte")
        elif len(selected) == 0:
            self.band_btn.setText("Nessuna")
        elif len(selected) <= 2:
            self.band_btn.setText(", ".join(selected))
        else:
            self.band_btn.setText(f"{len(selected)} bande")
        
        QSettings().setValue("filters/bands", selected)
        QSettings().remove("filters/band")
        if hasattr(self, "band_pills"):
            self._refresh_band_pills()
        self._apply_filter()

    # ---------- Logica Satelliti ----------
    def _populate_sat_menu(self, tles):
        self.sat_menu.clear()
        self.sat_checkboxes.clear()

        saved_sats = QSettings().value("filters/satellites", ["ISS (ZARYA)", "SO-50"], type=list)
        # QSettings può restituire una stringa singola ("ISS (ZARYA)") invece
        # di una lista: normalizziamo, altrimenti nessuna spunta viene salvata.
        if isinstance(saved_sats, str):
            saved_sats = [saved_sats]
        saved_sats = {str(x) for x in (saved_sats or [])}
        if not saved_sats:
            # Chiave @Invalid() (lista vuota salvata in passato): QSettings
            # restituisce [] ignorando il default → usa ISS come default.
            saved_sats = {"ISS (ZARYA)"}
            QSettings().setValue("filters/satellites", sorted(saved_sats))

        # Ordine alfabetico per facilitare la ricerca
        tles = sorted(tles, key=lambda t: t.name.lower())

        action_all = self.sat_menu.addAction("Seleziona tutti")
        action_all.triggered.connect(self._select_all_sats)
        action_none = self.sat_menu.addAction("Deseleziona tutte")
        action_none.triggered.connect(self._select_no_sats)
        self.sat_menu.addSeparator()

        # Campo di ricerca per nome
        self.sat_filter_edit = QLineEdit()
        self.sat_filter_edit.setPlaceholderText("cerca satellite…")
        self.sat_filter_edit.setClearButtonEnabled(True)
        filter_action = QWidgetAction(self.sat_menu)
        filter_action.setDefaultWidget(self.sat_filter_edit)
        self.sat_menu.addAction(filter_action)

        # Elenco scorrevole dei satelliti
        container = QWidget()
        v = QVBoxLayout(container)
        v.setContentsMargins(5, 5, 5, 5)
        v.setSpacing(2)
        self.sat_checkboxes = {}
        for tle in tles:
            cb = QCheckBox(tle.name)
            cb.blockSignals(True)   # evita 96 chiamate a update durante il popolamento
            cb.setChecked(tle.name in saved_sats)
            cb.blockSignals(False)
            cb.stateChanged.connect(self._on_sat_selection_changed)
            v.addWidget(cb)
            self.sat_checkboxes[tle.name] = cb
        v.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(container)
        scroll.setWidgetResizable(True)
        scroll.setMaximumHeight(420)
        scroll.setFrameShape(QFrame.NoFrame)

        self.sat_filter_edit.textChanged.connect(self._filter_sat_menu)

        widget_action = QWidgetAction(self.sat_menu)
        widget_action.setDefaultWidget(scroll)
        self.sat_menu.addAction(widget_action)

        self._on_sat_selection_changed()

    def _filter_sat_menu(self, text):
        """Nasconde i satelliti che non corrispondono al testo cercato."""
        text = text.strip().lower()
        for name, cb in self.sat_checkboxes.items():
            cb.setVisible(text in name.lower())

    def _get_selected_sats(self):
        return {name for name, cb in self.sat_checkboxes.items() if cb.isChecked()}

    def _select_all_sats(self):
        for cb in self.sat_checkboxes.values():
            cb.setChecked(True)

    def _select_no_sats(self):
        for cb in self.sat_checkboxes.values():
            cb.setChecked(False)

    def _on_sat_selection_changed(self):
        selected = self._get_selected_sats()
        self.selected_sats = selected
        
        if len(selected) == 0:
            self.sat_btn.setText("Nessuno")
        elif len(selected) == len(self.sat_checkboxes) and len(selected) > 0:
            self.sat_btn.setText("Tutti")
        elif len(selected) <= 2:
            self.sat_btn.setText(", ".join(selected))
        else:
            self.sat_btn.setText(f"{len(selected)} satelliti")
            
        # Non salvare liste vuote: QSettings le scrive come @Invalid() e alla
        # lettura successiva restituisce None/[] ignorando il default.
        if selected:
            QSettings().setValue("filters/satellites", sorted(selected))
        self.map.update_satellites(self.all_tles, self.selected_sats)

    def _update_satellites(self):
        tles = self.sat_provider.fetch_tles()
        if tles:
            self.all_tles = tles
            if not self.sat_checkboxes:
                self._populate_sat_menu(tles)
            elif getattr(self, "_map_ready", False):
                # Aggiorna la mappa solo se la pagina è pronta, altrimenti
                # la chiamata JS andrebbe persa (la ripeterà _on_map_loaded)
                self.map.update_satellites(self.all_tles, self.selected_sats)

    # ---------- Avvisi di passaggio satellite (AOS) ----------
    AOS_LEAD_MIN = 10

    def _on_aos_action_toggled(self, checked):
        QSettings().setValue("satellites/aos_alerts", checked)

    def _next_passes_soon(self):
        """Prossimo passaggio di ciascun satellite selezionato (entro ~1 h)."""
        if self.user_lat is None or self.user_lng is None:
            return []
        selected = self._get_selected_sats()
        if not selected:
            return []
        now = datetime.now(timezone.utc)
        passes = []
        for tle in self.all_tles:
            if tle.name not in selected:
                continue
            try:
                found = find_passes(tle, self.user_lat, self.user_lng,
                                    start=now, hours=1.2, max_passes=1)
            except Exception:  # noqa: BLE001
                continue
            passes.extend(found)
        return passes

    def _check_satellite_aos(self):
        """Avvisa una sola volta, AOS_LEAD_MIN minuti prima di un passaggio."""
        if not QSettings().value("satellites/aos_alerts", True, type=bool):
            return
        now = datetime.now(timezone.utc)
        due = []
        for sat_pass in self._next_passes_soon():
            key = (sat_pass.satellite, sat_pass.aos.isoformat())
            if key in self._aos_notified:
                continue
            mins = (sat_pass.aos - now).total_seconds() / 60.0
            if not (0 <= mins <= self.AOS_LEAD_MIN):
                continue
            self._aos_notified.add(key)
            if len(self._aos_notified) > 1000:
                self._aos_notified.clear()
                self._aos_notified.add(key)
            due.append((sat_pass, max(1, round(mins))))
        if not due:
            return
        if self._sound_enabled():
            self.alert_sounds.play("alert")
        if self._voice_enabled():
            # Un'unica frase anche con più passaggi vicini: niente voci
            # che si sovrappongono o si troncano a vicenda.
            phrases = [
                f"Passaggio {spoken_satellite_name(sat_pass.satellite)} "
                f"tra {mins_int} minuti"
                for sat_pass, mins_int in due
            ]
            self.alert_sounds.speak(". ".join(phrases))
        for sat_pass, mins_int in due:
            body = (f"AOS {sat_pass.aos:%H:%M} UTC · elev. max "
                    f"{sat_pass.max_elevation:.0f}° · az. {sat_pass.aos_azimuth:.0f}°")
            title = f"🛰 {sat_pass.satellite} tra {mins_int} min"
            self.tray_icon.showMessage(
                "🛰 Passaggio satellite",
                f"{sat_pass.satellite} tra {mins_int} minuti — {body}",
                QSystemTrayIcon.MessageIcon.Information, 8000)
            self.push_notifier.notify_async(title, body, priority=4)
            log.info("Avviso AOS: %s", title)

    # ---------- Logica Master-Detail ----------
    def _show_spot_details(self, spot):
        self.current_spot_detail = spot
        if hasattr(self, "spot_list"):
            self.spot_list.select_spot(spot)
        self._refresh_wsjtx_controls()
        self.lbl_dx_call.setText(spot.dx_call)
        self.lbl_country.setText(spot.country or "Sconosciuta")
        self.lbl_freq.setText(f"{spot.freq_khz:.1f} kHz ({spot.band})")
        self.lbl_mode.setText(spot.mode)

        status = self.adif.status_for(
            spot.dx_call, spot.band, getattr(spot, "country", None))
        log_labels = {
            NEW_COUNTRY: ("NUOVO — entità mai lavorata", "#ffb02e"),
            NEW_BAND: ("NUOVA BANDA", "#5fd38d"),
            NEW_CALL: ("nuovo nominativo", "#6aa9ff"),
            WORKED: ("già a log (B4)", "#777a82"),
        }
        log_text, log_color = log_labels.get(status, ("—", "#8d9099"))
        self.lbl_log.setText(log_text)
        self.lbl_log.setStyleSheet(f"color: {log_color}; font-weight: bold;")
        spotter_text = spot.spotter or "—"
        spotter_country = getattr(spot, "spotter_country", None)
        if spotter_country:
            flag = getattr(spot, "spotter_flag", None) or ""
            spotter_text = f"{flag} {spotter_text}\n{spotter_country}".strip()
        self.lbl_spotter.setText(spotter_text)
        self.lbl_time.setText(spot.timestamp.strftime("%H:%M UTC"))
        
        if self.user_lat is not None and spot.has_coords:
            dist = haversine_km(self.user_lat, self.user_lng, spot.lat, spot.lng)
            az = initial_bearing(self.user_lat, self.user_lng, spot.lat, spot.lng)
            
            if self.distance_unit == "mi":
                dist = dist * 0.621371
                unit_str = "mi"
            else:
                unit_str = "km"
                
            self.lbl_distance.setText(f"{dist:.0f} {unit_str} — az {az:.0f}°")
        else:
            self.lbl_distance.setText("Locator non impostato")

        if spot.has_coords:
            self.lbl_locator.setText(latlon_to_maidenhead(spot.lat, spot.lng))
        else:
            self.lbl_locator.setText("—")

        self.lbl_comment.setTextFormat(Qt.PlainText)
        self.lbl_comment.setText((spot.comment or "Nessun commento")[:200])
        self.dock_detail.show()
        self.dock_detail.raise_()

    def _back_to_list(self):
        self.dock_detail.hide()
        self.dock_spot.show()
        self.dock_spot.raise_()

    def _open_qrz(self):
        if not self.current_spot_detail:
            return
        call = (self.current_spot_detail.dx_call or "").strip().upper()
        # Sicurezza (3): i nominativi arrivano da una API esterna; apriamo QRZ
        # solo se il nominativo è plausibile, per non costruire URL arbitrari.
        if valid_call(call):
            QDesktopServices.openUrl(QUrl(f"https://www.qrz.com/db/{call}"))
        else:
            self.statusBar().showMessage(f"Nominativo non valido, link QRZ bloccato: {call!r}", 5000)

    # ---------- Ripristino e Connessioni ----------
    def _restore_settings(self):
        settings = QSettings()
        
        old_band = settings.value("filters/band", "", type=str)
        saved_bands = settings.value("filters/bands", None)
        
        if saved_bands is not None:
            if isinstance(saved_bands, str):
                saved_bands = [saved_bands]
        elif old_band:
            saved_bands = [old_band]
        else:
            saved_bands = [name for name, _, _ in BANDS]
            
        for name, cb in self.band_checkboxes.items():
            cb.blockSignals(True)
            cb.setChecked(name in saved_bands)
            cb.blockSignals(False)
        self._on_band_selection_changed()
            
        saved_mode = settings.value("filters/mode", "", type=str)
        if saved_mode:
            idx = self.mode_combo.findData(saved_mode)
            if idx >= 0: self.mode_combo.setCurrentIndex(idx)
            self.current_mode = saved_mode
            
        saved_conts = settings.value("filters/continents", None)
        if saved_conts is None:
            old_continent = settings.value("filters/continent", "", type=str)
            if old_continent in CONTINENT_CODES:
                saved_conts = [old_continent]
            else:
                saved_conts = list(CONTINENT_CODES)
        elif isinstance(saved_conts, str):
            saved_conts = [saved_conts] if saved_conts else []
        self._apply_continent_selection(saved_conts, apply=False)
            
        saved_locator = settings.value("user/locator", "", type=str)
        if saved_locator:
            self.locator_edit.setText(saved_locator)
            self._last_applied_locator = saved_locator.upper()
            try:
                self.user_lat, self.user_lng = maidenhead_to_latlon(saved_locator)
                self.locator_status_label.setText(f"Locator: {saved_locator.upper()}")
            except ValueError: pass
            
        saved_alerts = settings.value("alerts/list", "", type=str)
        if saved_alerts:
            self.alert_edit.setText(saved_alerts)

        saved_hidden = settings.value("filters/hidden_calls", [], type=list) or []
        if isinstance(saved_hidden, str):
            saved_hidden = [saved_hidden]
        self.hidden_calls = {normalize_call(c) for c in saved_hidden
                             if normalize_call(c)}
        self._refresh_hidden_calls_list()

        saved_work = settings.value("filters/work_filter", "", type=str)
        idx = self.work_combo.findData(saved_work or None)
        if idx < 0:
            idx = 0
        self.work_combo.blockSignals(True)
        self.work_combo.setCurrentIndex(idx)
        self.work_combo.blockSignals(False)

        saved_call = settings.value("user/callsign", "", type=str)
        self.callsign_edit.setText(saved_call)

        saved_adif = settings.value("log/adif_path", "", type=str)
        if saved_adif:
            self.adif_path = saved_adif
        self.adif_path_edit.setText(self.adif_path)

        sound_on = settings.value("alerts/sound_enabled", True, type=bool)
        voice_on = settings.value("alerts/voice_enabled", True, type=bool)
        volume = settings.value("alerts/volume", 70, type=int)
        self.sound_cb.setChecked(sound_on)
        self.voice_cb.setChecked(voice_on)
        self.volume_slider.setValue(max(0, min(100, volume)))
        self.alert_sounds.set_volume(max(0, min(100, volume)) / 100.0)
        default_engine = ("piper" if AlertSounds.piper_available()
                          else "system")
        saved_engine = settings.value(
            "alerts/voice_engine", default_engine, type=str)
        idx = self.voice_engine_combo.findData(saved_engine)
        if idx < 0:
            idx = self.voice_engine_combo.findData("system")
        self.voice_engine_combo.blockSignals(True)
        self.voice_engine_combo.setCurrentIndex(idx)
        self.voice_engine_combo.blockSignals(False)
        self.alert_sounds.set_voice_engine(
            self.voice_engine_combo.currentData() or "system")
        self._update_voice_engine_status()

        rig_enabled = settings.value("rig/enabled", False, type=bool)
        self.rig_cb.setChecked(rig_enabled)
        if hasattr(self, "rig_action"):
            self.rig_action.blockSignals(True)
            self.rig_action.setChecked(rig_enabled)
            self.rig_action.blockSignals(False)
        self.rig_host_edit.setText(
            settings.value("rig/host", "127.0.0.1", type=str))
        self.rig_port_spin.setValue(
            settings.value("rig/port", 4532, type=int))
        self.rig_mode_cb.setChecked(
            settings.value("rig/set_mode", False, type=bool))
        self.rig_reply_cb.setChecked(
            settings.value("rig/reply_wsjtx", True, type=bool))
        self.updates_cb.setChecked(
            settings.value("updates/check", True, type=bool))
        self.telegram_cb.setChecked(
            settings.value("push/telegram_enabled", False, type=bool))
        self.telegram_token_edit.setText(
            settings.value("push/telegram_token", "", type=str))
        self.telegram_chat_edit.setText(
            settings.value("push/telegram_chat_id", "", type=str))
        self.ntfy_cb.setChecked(
            settings.value("push/ntfy_enabled", False, type=bool))
        self.ntfy_topic_edit.setText(
            settings.value("push/ntfy_topic", "", type=str))
        self.ntfy_server_edit.setText(
            settings.value("push/ntfy_server", "https://ntfy.sh", type=str))

        saved_theme = settings.value("ui/dark_theme", True, type=bool)
        self.theme_cb.setChecked(saved_theme)
        self._apply_theme(saved_theme)

        saved_new_spots = settings.value("filters/new_spots", False, type=bool)
        self.new_spots_cb.setChecked(saved_new_spots)
        if hasattr(self, "new_spots_action"):
            self.new_spots_action.blockSignals(True)
            self.new_spots_action.setChecked(saved_new_spots)
            self.new_spots_action.blockSignals(False)

        only_cq = settings.value("filters/wsjtx_only_cq", False, type=bool)
        if hasattr(self, "wsjtx_filter_combo"):
            self.wsjtx_filter_combo.blockSignals(True)
            idx = self.wsjtx_filter_combo.findData("cq" if only_cq else "all")
            self.wsjtx_filter_combo.setCurrentIndex(max(0, idx))
            self.wsjtx_filter_combo.blockSignals(False)

        saved_minutes = settings.value("filters/new_minutes", 5, type=int)
        self.age_slider.blockSignals(True)
        self.age_slider.setValue(max(1, min(30, saved_minutes)))
        self.age_slider.blockSignals(False)
        self.age_label.setText(f"{self.age_slider.value()}m")
        if hasattr(self, "age_action"):
            self.age_action.setText(
                f"Età massima: {self.age_slider.value()} min…")

        saved_legend = settings.value("ui/map_legend", False, type=bool)
        self.legend_cb.setChecked(saved_legend)

        saved_heat = settings.value("ui/heatmap", False, type=bool)
        self.heat_cb.setChecked(saved_heat)

        if hasattr(self, "aos_action"):
            self.aos_action.blockSignals(True)
            self.aos_action.setChecked(
                settings.value("satellites/aos_alerts", True, type=bool))
            self.aos_action.blockSignals(False)

        # Geometria finestra e dock (14)
        geo = settings.value("ui/geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        state = settings.value("ui/dock_state")
        if state is not None:
            self.restoreState(state)
        
        saved_unit = settings.value("ui/distance_unit", "km", type=str)
        idx = self.unit_combo.findData(saved_unit)
        if idx >= 0: self.unit_combo.setCurrentIndex(idx)
        self.distance_unit = saved_unit
        self.map.set_distance_unit(self.distance_unit)

        # Sorgente dati salvata (41): cluster o wsjtx
        saved_source = settings.value("source/data_source", "cluster", type=str)
        idx = self.source_combo.findData(saved_source)
        if idx >= 0: self.source_combo.setCurrentIndex(idx)
        self.data_source = self.source_combo.currentData() or "cluster"
        self._activate_source(self.data_source)
        self._refresh_band_pills()
        self._refresh_mode_chips()

        # Log ADIF per worked-before (se configurato o trovato automaticamente)
        self._load_adif()

    def _connect_signals(self):
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self.locator_edit.editingFinished.connect(self._on_locator_changed)
        self.alert_edit.editingFinished.connect(self._on_alerts_changed)
        self.grayline_cb.toggled.connect(self.map.toggle_grayline)
        self.theme_cb.toggled.connect(self._on_theme_toggled)
        self.new_spots_cb.toggled.connect(self._on_new_spots_toggled)
        self.age_slider.valueChanged.connect(self._on_age_changed)
        self.legend_cb.toggled.connect(self._on_legend_toggled)
        self.heat_cb.toggled.connect(self._on_heat_toggled)
        self.target_edit.editingFinished.connect(self._on_target_changed)
        self.unit_combo.currentIndexChanged.connect(self._on_unit_changed)
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        self.port_spin.valueChanged.connect(self._on_wsjtx_port_changed)
        self.spot_list.spot_selected.connect(self._on_spot_selected)
        self.spot_list.spot_activated.connect(self._on_spot_activated)
        self.spot_list.spot_hide_requested.connect(self._on_spot_hide_requested)
        self.spot_list.spot_search_requested.connect(self._on_spot_search_requested)
        self.spot_list.spot_report_requested.connect(self._on_spot_report_requested)
        self.search_edit.textChanged.connect(self._on_search_changed)
        self.search_edit.returnPressed.connect(self._apply_search_now)
        self.work_combo.currentIndexChanged.connect(self._on_work_filter_changed)
        self.map.point_clicked.connect(self._on_map_point_clicked)
        self.map.target_requested.connect(self._on_map_target_requested)
        self.map.target_cleared.connect(self._on_map_target_cleared)
        self.map.map_mode_changed.connect(self._on_map_mode_changed)
        self.map.spot_clicked.connect(self._on_map_spot_clicked)
        self.map.offline_changed.connect(self._on_map_offline_changed)
        self.sound_cb.toggled.connect(self._on_sound_toggled)
        self.voice_cb.toggled.connect(self._on_voice_toggled)
        self.volume_slider.valueChanged.connect(self._on_volume_changed)
        self.adif_path_edit.editingFinished.connect(self._on_adif_path_changed)

        # --- Scorciatoie (15) ---
        QShortcut(QKeySequence("F5"), self, activated=self.refresh)
        QShortcut(QKeySequence("Escape"), self, activated=self._on_escape)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_alert_edit)
        QShortcut(QKeySequence("Ctrl+Shift+F"), self,
                  activated=self._focus_search_edit)
        QShortcut(QKeySequence("F11"), self, activated=self._toggle_full_map)

        # Scorciatoie rail / sorgenti / impostazioni
        for _key, _slot in (
            ("Ctrl+1", self._on_rail_spot),
            ("Ctrl+2", self._on_rail_dx),
            ("Ctrl+3", self._on_rail_xota_cycle),
            ("Ctrl+4", lambda: self._open_settings_page("adif")),
            ("Ctrl+5", lambda: self._open_settings_page("avvisi")),
            ("Ctrl+6", self._on_rail_prop),
            ("Ctrl+7", self._on_rail_globe),
            ("Ctrl+8", self._on_rail_wsjtx),
            ("Ctrl+0", self._open_settings),
        ):
            QShortcut(QKeySequence(_key), self, activated=_slot)

    # ---------- Eventi ----------
    def _update_solar(self):
        self.solar_dashboard.refresh()

    def _show_error(self, message):
        self.error_banner.setText(f"⚠️ {message}")
        self.error_banner.show()

    def _hide_error(self):
        self.error_banner.hide()

    def _on_theme_toggled(self, checked):
        QSettings().setValue("ui/dark_theme", checked)
        self._apply_theme(checked)
        
    def _on_unit_changed(self, _index):
        self.distance_unit = self.unit_combo.currentData()
        QSettings().setValue("ui/distance_unit", self.distance_unit)
        self.map.set_distance_unit(self.distance_unit)
        if self.current_spot_detail:
            self._show_spot_details(self.current_spot_detail)

    def _on_new_spots_toggled(self, checked):
        QSettings().setValue("filters/new_spots", checked)
        if hasattr(self, "new_spots_action"):
            self.new_spots_action.blockSignals(True)
            self.new_spots_action.setChecked(checked)
            self.new_spots_action.blockSignals(False)
        self._apply_filter()

    def _on_new_spots_action_toggled(self, checked):
        self.new_spots_cb.blockSignals(True)
        self.new_spots_cb.setChecked(checked)
        self.new_spots_cb.blockSignals(False)
        self._on_new_spots_toggled(checked)

    def _on_age_changed(self, value):
        self.age_label.setText(f"{value}m")
        if hasattr(self, "age_action"):
            self.age_action.setText(f"Età massima: {value} min…")
        QSettings().setValue("filters/new_minutes", value)
        self._apply_filter()

    # --- Mappa a schermo intero (8): nasconde i dock ---
    def _toggle_full_map(self):
        docks_visible = self.dock_spot.isVisible() or self.dock_detail.isVisible()
        if docks_visible:
            self.dock_spot.hide()
            self.dock_detail.hide()
        else:
            self.dock_spot.show()
        self.map.setFocus()

    def _on_escape(self):
        if self.dock_detail.isVisible():
            self._back_to_list()
        elif not (self.dock_spot.isVisible() or self.dock_detail.isVisible()):
            self._toggle_full_map()

    def _focus_alert_edit(self):
        self.dock_spot.show()
        self.alert_edit.setFocus()
        self.alert_edit.selectAll()

    def _focus_search_edit(self):
        self.dock_spot.show()
        self.search_edit.setFocus()
        self.search_edit.selectAll()

    # ---------- Ricerca, nominativi nascosti, filtro "Da lavorare" ----------
    def _on_search_changed(self, _text):
        self._search_timer.start()

    def _apply_search_now(self):
        self._search_timer.stop()
        self._apply_filter()

    def _on_work_filter_changed(self, _index):
        value = self.work_combo.currentData()
        QSettings().setValue("filters/work_filter", value or "")
        self._apply_filter()

    def _is_hidden_call(self, call) -> bool:
        base = normalize_call(call)
        return bool(base) and base in self.hidden_calls

    def _refresh_hidden_calls_list(self):
        if not hasattr(self, "hidden_calls_list"):
            return
        self.hidden_calls_list.clear()
        self.hidden_calls_list.addItems(sorted(self.hidden_calls))

    def _persist_hidden_calls(self):
        QSettings().setValue("filters/hidden_calls", sorted(self.hidden_calls))
        self._refresh_hidden_calls_list()

    def hide_call(self, call):
        """Nasconde un nominativo da elenco, mappa e avvisi."""
        base = normalize_call(call)
        if not base:
            return
        if base not in self.hidden_calls:
            self.hidden_calls.add(base)
            self._persist_hidden_calls()
            self._apply_filter()
            if self.current_spot_detail and self._is_hidden_call(
                    self.current_spot_detail.dx_call):
                self.current_spot_detail = None
                self._back_to_list()
            self.statusBar().showMessage(
                f"Nominativo {base} nascosto (si ripristina da Impostazioni "
                "→ Filtri)", 4000)

    def unhide_call(self, call):
        base = normalize_call(call)
        if base in self.hidden_calls:
            self.hidden_calls.discard(base)
            self._persist_hidden_calls()
            self._apply_filter()

    def _on_spot_hide_requested(self, spot):
        if spot is not None:
            self.hide_call(spot.dx_call)

    def _on_spot_search_requested(self, call):
        self.dock_spot.show()
        self.search_edit.setText(call or "")
        self._apply_search_now()

    def _hide_current_call(self):
        if self.current_spot_detail is not None:
            self.hide_call(self.current_spot_detail.dx_call)

    # ---------- Invio spot manuale al cluster ----------
    def _on_spot_report_requested(self, spot):
        self._open_report_dialog(spot)

    def _report_current_spot(self):
        if self.current_spot_detail is None:
            self.statusBar().showMessage("Seleziona prima uno spot", 3000)
            return
        self._open_report_dialog(self.current_spot_detail)

    def _open_report_dialog(self, spot=None):
        """Apre il dialogo Invia spot… precompilato dallo spot scelto."""
        if self.report_dialog is None:
            self.report_dialog = ReportSpotDialog(
                self._request_cluster_spot, self)
        call, freq, comment = "", None, ""
        if spot is not None:
            call = getattr(spot, "dx_call", "") or ""
            freq = getattr(spot, "freq_khz", None)
            if getattr(spot, "can_reply", False):
                # Decodifica WSJT-X: si propone il dial della radio, NON
                # dial + offset audio (df).
                try:
                    df = float(getattr(spot, "wsjtx_df", 0) or 0)
                except (TypeError, ValueError):
                    df = 0.0
                if freq is not None:
                    freq = float(freq) - df / 1000.0
                mode = (getattr(spot, "mode", "") or "").strip()
                snr = getattr(spot, "wsjtx_snr", None)
                if mode and snr is not None:
                    try:
                        comment = f"{mode} {int(snr):+d} dB"
                    except (TypeError, ValueError):
                        comment = mode
                elif mode:
                    comment = mode
            elif getattr(spot, "source", "") == "qsy":
                call, freq, comment = "", None, ""
        self.report_dialog.set_prefill(call, freq, comment)
        self.report_dialog.show()
        self.report_dialog.raise_()
        self.report_dialog.activateWindow()

    def _remove_selected_hidden_calls(self):
        changed = False
        for item in self.hidden_calls_list.selectedItems():
            base = normalize_call(item.text())
            if base in self.hidden_calls:
                self.hidden_calls.discard(base)
                changed = True
        if changed:
            self._persist_hidden_calls()
            self._apply_filter()

    def _clear_hidden_calls(self):
        if not self.hidden_calls:
            return
        self.hidden_calls.clear()
        self._persist_hidden_calls()
        self._apply_filter()

    # ---------- Clic sulla mappa: coordinate, locator, distanza ----------
    def _on_map_point_clicked(self, lat, lng):
        loc = latlon_to_maidenhead(lat, lng)
        text = f"📍 {lat:.5f}°, {lng:.5f}° · {loc}"
        if self.user_lat is not None:
            dist = haversine_km(self.user_lat, self.user_lng, lat, lng)
            az = initial_bearing(self.user_lat, self.user_lng, lat, lng)
            if self.distance_unit == "mi":
                dist *= 0.621371
                unit = "mi"
            else:
                unit = "km"
            text += f" · {dist:.0f} {unit} · az {az:.0f}°"
        self.status_point.setText(text)

    def _on_map_target_requested(self, locator):
        loc = (locator or "").strip().upper()
        try:
            maidenhead_to_latlon(loc)
        except ValueError:
            return
        self.target_edit.setText(loc)
        self._on_target_changed()
        self.statusBar().showMessage(f"Rotta verso {loc}", 4000)

    def _on_map_target_cleared(self):
        """Chiuso il banner del clic sulla mappa: rimuove rotta e target."""
        self.target_edit.blockSignals(True)
        self.target_edit.setText("")
        self.target_edit.blockSignals(False)
        self._on_target_changed()

    def _on_map_spot_clicked(self, spot_id):
        """Clic su un marker del globo 3D: seleziona lo spot nella lista."""
        for s in self.all_spots:
            if s.id == spot_id:
                self._on_spot_selected(s)
                return

    def _on_map_offline_changed(self, offline):
        self._map_offline = bool(offline)
        self._update_status()

    def _set_map_mode(self, mode):
        """Imposta la vista mappa (``2d`` Leaflet oppure ``3d`` globo)."""
        mode = "3d" if mode == "3d" else "2d"
        self._map_mode = mode
        if getattr(self, "_map_ready", False):
            self.map.set_map_mode(mode)
        QSettings().setValue("ui/map_mode", mode)
        if hasattr(self, "rail_globe"):
            self.rail_globe.set_active(mode == "3d")

    def _on_map_mode_changed(self, mode):
        """La vista è stata cambiata dal pulsante dentro la mappa."""
        mode = "3d" if mode == "3d" else "2d"
        self._map_mode = mode
        QSettings().setValue("ui/map_mode", mode)
        if hasattr(self, "rail_globe"):
            self.rail_globe.set_active(mode == "3d")
        self.statusBar().showMessage(
            "Globo 3D: trascina per ruotare, rotella per zoom"
            if mode == "3d" else "Mappa 2D", 3000)

    # ---------- Copia info spot (23) ----------
    def _copy_spot_info(self):
        s = self.current_spot_detail
        if not s:
            return
        lines = [
            f"DX: {s.dx_call} — {s.freq_khz:.1f} kHz ({s.band}, {s.mode})",
            f"Spotter: {s.spotter}",
            f"Ora: {s.timestamp:%d/%m/%Y %H:%M} UTC",
        ]
        if s.country:
            lines.append(f"Nazione: {s.country}")
        if s.has_coords:
            lines.append(f"Locator: {latlon_to_maidenhead(s.lat, s.lng)}")
        if self.user_lat is not None and s.has_coords:
            dist = haversine_km(self.user_lat, self.user_lng, s.lat, s.lng)
            az = initial_bearing(self.user_lat, self.user_lng, s.lat, s.lng)
            if self.distance_unit == "mi":
                dist *= 0.621371
                unit = "mi"
            else:
                unit = "km"
            lines.append(f"Distanza: {dist:.0f} {unit} — az {az:.0f}°")
        if s.comment:
            lines.append(f"Commento: {s.comment[:120]}")
        if valid_call((s.dx_call or "").strip().upper()):
            lines.append(f"QRZ: https://www.qrz.com/db/{s.dx_call.strip().upper()}")
        QApplication.clipboard().setText("\n".join(lines))
        self.statusBar().showMessage("Informazioni spot copiate negli appunti", 3000)

    # ---------- Statistiche (19) ----------
    def _show_statistics(self):
        from collections import Counter

        cutoff = datetime.now(timezone.utc) - timedelta(minutes=self.SPOT_TTL_SECONDS)
        spots = [s for s in self.all_spots if s.timestamp >= cutoff]

        by_band = Counter(s.band for s in spots)
        by_spotter = Counter(s.spotter.upper() for s in spots if s.spotter)
        by_country = Counter(s.country for s in spots if s.country)
        by_mode = Counter(s.mode_category for s in spots)

        lines = [f"Spot in memoria (ultimi {self.SPOT_TTL_SECONDS // 60} minuti): {len(spots)}", ""]

        lines.append("— Per banda —")
        for band, n in sorted(by_band.items(), key=lambda kv: -kv[1]):
            lines.append(f"  {band}: {n}")
        lines.append("")
        lines.append("— Per modo —")
        for mode, n in sorted(by_mode.items(), key=lambda kv: -kv[1]):
            lines.append(f"  {mode}: {n}")
        lines.append("")
        lines.append("— Top 5 spotter —")
        for name, n in by_spotter.most_common(5):
            lines.append(f"  {name}: {n} spot")
        lines.append("")
        lines.append("— Top 5 nazioni DX —")
        for name, n in by_country.most_common(5):
            lines.append(f"  {name}: {n} spot")

        if self.adif.loaded:
            lines.append("")
            lines.append("— Log ADIF (worked-before) —")
            lines.append(f"  {self.adif.total_qsos} QSO nel log")
            lines.append(f"  {len(self.adif.worked_countries)} entità DXCC lavorate")
            lines.append(f"  {len(self.adif.worked_calls)} nominativi diversi")
            if self.adif.path:
                lines.append(f"  File: {self.adif.path}")

        dlg = QDialog(self)
        dlg.setWindowTitle("Statistiche sessione")
        lay = QVBoxLayout(dlg)
        text = QTextEdit()
        text.setPlainText("\n".join(lines))
        text.setReadOnly(True)
        lay.addWidget(text)
        dlg.resize(360, 480)
        dlg.show()

    def _on_legend_toggled(self, checked):
        QSettings().setValue("ui/map_legend", checked)
        self.map.toggle_legend(checked)

    def _on_heat_toggled(self, checked):
        QSettings().setValue("ui/heatmap", checked)
        self.map.toggle_heat(checked)
        self._apply_filter()

    def _update_heat(self, filtered):
        """Heatmap per quadrato griglia (26): un punto per centro del quadrato
        4 caratteri di ogni spot. Peso minimo 0.5: sotto 0.2 il layer non
        visualizza quasi nulla, quindi partiamo da una base visibile."""
        counts = {}
        for s in filtered:
            if not s.has_coords:
                continue
            key = maidenhead_square_center(s.lat, s.lng)
            counts[key] = counts.get(key, 0) + 1
        points = [[c[0], c[1], min(0.5 + 0.1 * v, 1.0)] for c, v in counts.items()]
        self.map.update_heat(points)

    def _apply_theme(self, is_dark):
        app = QApplication.instance()
        if is_dark:
            palette = QPalette()
            palette.setColor(QPalette.Window, QColor("#07111f"))
            palette.setColor(QPalette.WindowText, QColor("#e8f3ff"))
            palette.setColor(QPalette.Base, QColor("#0b1a2b"))
            palette.setColor(QPalette.AlternateBase, QColor("#0d1d30"))
            palette.setColor(QPalette.ToolTipBase, QColor("#0c1c2e"))
            palette.setColor(QPalette.ToolTipText, QColor("#e8f3ff"))
            palette.setColor(QPalette.Text, QColor("#e8f3ff"))
            palette.setColor(QPalette.Button, QColor("#10243a"))
            palette.setColor(QPalette.ButtonText, QColor("#dbeaf8"))
            palette.setColor(QPalette.BrightText, QColor("#ff647c"))
            palette.setColor(QPalette.Link, QColor("#35c8ff"))
            palette.setColor(QPalette.Highlight, QColor("#35c8ff"))
            palette.setColor(QPalette.HighlightedText, QColor("#041322"))
            palette.setColor(QPalette.PlaceholderText, QColor("#536b84"))
            app.setPalette(palette)
            app.setStyleSheet(DARK_QSS)
        else:
            app.setPalette(app.style().standardPalette())
            app.setStyleSheet("")
        if hasattr(self, 'map'):
            self.map.set_theme(is_dark)
        if hasattr(self, 'spot_list'):
            self.spot_list.viewport().update()

    def showEvent(self, event):
        super().showEvent(event)
        if self.windowHandle():
            self.windowHandle().screenChanged.connect(self._on_screen_changed)
        if self.screen():
            self.screen().geometryChanged.connect(self._update_layout_orientation)
            QTimer.singleShot(100, self._update_layout_orientation)

    def _shutdown(self):
        """Arresta timer, socket, audio e processi figli (una sola volta)."""
        if getattr(self, "_shutdown_done", False):
            return
        self._shutdown_done = True
        # Salvataggio geometria + stato dock (14)
        settings = QSettings()
        settings.setValue("ui/geometry", self.saveGeometry())
        settings.setValue("ui/dock_state", self.saveState())
        for name in ("timer", "second_timer", "alert_timer", "adif_timer",
                     "solar_timer", "sat_timer", "aos_timer", "pskr_timer",
                     "_search_timer"):
            timer = getattr(self, name, None)
            if timer is not None:
                try:
                    timer.stop()
                except RuntimeError:
                    pass
        if self.wsjtx_listener is not None:
            self.wsjtx_listener.stop()
        if getattr(self, "cluster", None) is not None:
            self.cluster.stop()
        self._stop_cluster_test_client()
        if getattr(self, "alert_sounds", None) is not None:
            self.alert_sounds.stop()
        if getattr(self, "tray_icon", None) is not None:
            self.tray_icon.hide()
        log.info("Chiusura completata: timer, socket e audio arrestati")

    def _quit_app(self):
        """Uscita esplicita (menu File, tray o Ctrl+Q)."""
        self._shutdown()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event):
        # La chiusura della finestra termina davvero l'app: nessun residuo
        # in background, nessun timer o processo audio lasciato attivo.
        self._shutdown()
        super().closeEvent(event)
        app = QApplication.instance()
        if app is not None:
            QTimer.singleShot(0, app.quit)

    def _on_screen_changed(self, screen):
        self._update_layout_orientation()
        try:
            self.screen().geometryChanged.disconnect(self._update_layout_orientation)
        except (TypeError, RuntimeError): pass
        self.screen().geometryChanged.connect(self._update_layout_orientation)

    def _update_layout_orientation(self):
        """In verticale (schermo ruotato) sposta il dock spot sotto la mappa."""
        screen = self.screen()
        if not screen: return
        geo = screen.geometry()
        is_portrait = geo.height() > geo.width()
        if is_portrait:
            self.addDockWidget(Qt.BottomDockWidgetArea, self.dock_spot)
        else:
            self.addDockWidget(Qt.LeftDockWidgetArea, self.dock_spot)

    def _on_map_loaded(self, ok):
        if not ok: return
        self._map_ready = True
        self.map.toggle_grayline(self.grayline_cb.isChecked())
        self.map.set_user_location(self.user_lat, self.user_lng)
        self.map.set_theme(self.theme_cb.isChecked())
        self.map.set_distance_unit(self.distance_unit)
        self.map.toggle_legend(self.legend_cb.isChecked())
        self.map.toggle_heat(self.heat_cb.isChecked())
        saved_mode = QSettings().value("ui/map_mode", "2d", type=str)
        self._set_map_mode("3d" if saved_mode == "3d" else "2d")
        # I satelliti scaricati PRIMA del caricamento della pagina andavano
        # persi (la chiamata JS finiva su una pagina non pronta): ripetiamola.
        if self.all_tles:
            self.map.update_satellites(self.all_tles, self.selected_sats)
        self.refresh()

    def _on_mode_changed(self, _index):
        self.current_mode = self.mode_combo.currentData()
        QSettings().setValue("filters/mode", self.current_mode or "")
        if hasattr(self, "mode_chips"):
            self._refresh_mode_chips()
        self._apply_filter()

    def _get_selected_continents(self):
        cbs = getattr(self, "continent_checkboxes", {})
        if not cbs:
            return list(CONTINENT_CODES)
        return [c for c in CONTINENT_CODES if cbs.get(c) is not None
                and cbs[c].isChecked()]

    def _refresh_continent_button(self):
        if not hasattr(self, "continent_btn"):
            return
        sel = set(getattr(self, "selected_continents",
                          set(CONTINENT_CODES)))
        total = len(CONTINENT_CODES)
        if len(sel) == total:
            text = "Tutti"
        elif not sel:
            text = "Nessuno"
        elif len(sel) > total // 2:
            excluded = [c for c in CONTINENT_CODES if c not in sel]
            text = "Esclusi: " + ", ".join(excluded)
        else:
            text = "Solo: " + ", ".join(
                c for c in CONTINENT_CODES if c in sel)
        self.continent_btn.setText(text)

    def _apply_continent_selection(self, codes, apply=True):
        valid = [c for c in CONTINENT_CODES if c in set(codes or ())]
        self.selected_continents = set(valid)
        for c, cb in getattr(self, "continent_checkboxes", {}).items():
            cb.blockSignals(True)
            cb.setChecked(c in self.selected_continents)
            cb.blockSignals(False)
        for c, cb in getattr(self, "continent_settings_cbs", {}).items():
            cb.blockSignals(True)
            cb.setChecked(c in self.selected_continents)
            cb.blockSignals(False)
        self.current_continent = valid[0] if len(valid) == 1 else None
        self._refresh_continent_button()
        QSettings().setValue("filters/continents", valid)
        QSettings().remove("filters/continent")
        if apply:
            self._apply_filter()

    def _select_all_continents(self):
        self._apply_continent_selection(CONTINENT_CODES, apply=True)

    def _select_no_continents(self):
        self._apply_continent_selection([], apply=True)

    def _on_continent_checkbox_toggled(self, _code, _checked):
        self._apply_continent_selection(
            self._get_selected_continents(), apply=True)

    def _on_continent_setting_toggled(self, code, checked):
        cb = getattr(self, "continent_checkboxes", {}).get(code)
        if cb is not None:
            cb.blockSignals(True)
            cb.setChecked(checked)
            cb.blockSignals(False)
        self._apply_continent_selection(
            self._get_selected_continents(), apply=True)

    def _spot_continent(self, spot):
        """Continente dello spotter (con fallback dal nominativo)."""
        cont = getattr(spot, "spotter_continent", None)
        if cont:
            return str(cont).upper()
        spotter = (getattr(spot, "spotter", "") or "").strip()
        if spotter and spotter.upper() != "WSJT-X":
            return continent_for_call(spotter.rstrip("-#"))
        return None

    def _on_locator_changed(self):
        text = self.locator_edit.text().strip().upper()
        if text == self._last_applied_locator: return
        self._last_applied_locator = text
        settings = QSettings()
        if not text:
            self.user_lat = self.user_lng = None
            self.locator_status_label.setText("")
            settings.remove("user/locator")
        else:
            try:
                self.user_lat, self.user_lng = maidenhead_to_latlon(text)
                self.locator_status_label.setText(f"Locator: {text}")
                settings.setValue("user/locator", text)
            except ValueError as e:
                self.user_lat = self.user_lng = None
                self.locator_status_label.setText(f"⚠ {e}")
                settings.remove("user/locator")
        self.map.set_user_location(self.user_lat, self.user_lng)
        self._apply_filter()
        if self.target_edit.text().strip():
            self._on_target_changed()
        if self.current_spot_detail:
            self._show_spot_details(self.current_spot_detail)

    def _on_alerts_changed(self):
        text = self.alert_edit.text().strip()
        QSettings().setValue("alerts/list", text)
        self._apply_filter()

    # ---------- Log ADIF / worked-before ----------
    def _load_adif(self, notify: bool = False):
        """(Ri)carica il log ADIF e aggiorna lista, dettaglio e stato."""
        path = (self.adif_path_edit.text().strip() or self.adif_path
                or default_adif_path())
        self.adif_path = path
        if path:
            QSettings().setValue("log/adif_path", path)
            self.adif_path_edit.setText(path)

        ok = self.adif.load(path)
        if ok:
            self.adif_status_label.setText(self.adif.summary())
            self.status_adif.setText(f"Log ADIF: {self.adif.total_qsos} QSO")
            self.status_adif.setToolTip(self.adif.summary())
        else:
            if not path:
                msg = ("Nessun log ADIF configurato: indica il file wsjtx_log.adi "
                       "per attivare B4 e i badge NUOVO/BANDA.")
            else:
                msg = f"⚠ {self.adif.error}"
            self.adif_status_label.setText(msg)
            self.status_adif.setText("Log ADIF: —")
            self.status_adif.setToolTip(msg)

        self.spot_list.set_adif_log(self.adif)
        self._apply_filter()
        if self.current_spot_detail:
            self._show_spot_details(self.current_spot_detail)

        if notify:
            if ok:
                self.statusBar().showMessage(
                    f"Log ADIF ricaricato: {self.adif.total_qsos} QSO", 4000)
            else:
                self.statusBar().showMessage(
                    f"Log ADIF non caricato: {self.adif.error}", 6000)

    def _check_adif_changed(self):
        """Ricarica il log se WSJT-X lo ha aggiornato (mtime cambiato)."""
        path = self.adif_path_edit.text().strip()
        if not path or not os.path.isfile(path):
            return
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return
        if self.adif.mtime is None or mtime > self.adif.mtime + 1e-6:
            self._load_adif()
            if self.adif.loaded:
                self.statusBar().showMessage(
                    f"Log ADIF aggiornato: {self.adif.total_qsos} QSO", 3000)

    def _on_adif_path_changed(self):
        text = self.adif_path_edit.text().strip()
        if text == self.adif_path and self.adif.loaded:
            return
        self.adif_path = text
        QSettings().setValue("log/adif_path", text)
        self._load_adif(notify=True)

    def _browse_adif(self):
        start = (self.adif_path_edit.text().strip()
                 or os.path.expanduser("~"))
        path, _ = QFileDialog.getOpenFileName(
            self, "Scegli il log ADIF di WSJT-X", start,
            "Log ADIF (*.adi *.adif);;Tutti i file (*)")
        if path:
            self.adif_path_edit.setText(path)
            self._on_adif_path_changed()

    # ---------- Avvisi sonori e vocali ----------
    def _my_callsign(self) -> str:
        """Nominativo dell'operatore (impostazione dedicata o ricevitore PSKR)."""
        return (QSettings().value("user/callsign", "", type=str).strip().upper()
                or QSettings().value("user/pskr_receiver", "", type=str).strip().upper())

    def _sound_enabled(self) -> bool:
        return QSettings().value("alerts/sound_enabled", True, type=bool)

    def _voice_enabled(self) -> bool:
        return QSettings().value("alerts/voice_enabled", True, type=bool)

    @staticmethod
    def _band_spoken(band: str) -> str:
        band = (band or "").strip()
        if band.endswith("cm") and band[:-2].isdigit():
            return f"{band[:-2]} centimetri"
        if band.endswith("m") and band[:-1].isdigit():
            return f"{band[:-1]} metri"
        return band

    def _on_sound_toggled(self, checked):
        QSettings().setValue("alerts/sound_enabled", checked)
        if hasattr(self, "sound_action"):
            self.sound_action.blockSignals(True)
            self.sound_action.setChecked(checked)
            self.sound_action.blockSignals(False)

    def _on_voice_toggled(self, checked):
        QSettings().setValue("alerts/voice_enabled", checked)
        if hasattr(self, "voice_action"):
            self.voice_action.blockSignals(True)
            self.voice_action.setChecked(checked)
            self.voice_action.blockSignals(False)

    def _on_voice_engine_changed(self, _index=None):
        engine = self.voice_engine_combo.currentData() or "system"
        QSettings().setValue("alerts/voice_engine", engine)
        self.alert_sounds.set_voice_engine(engine)
        self._update_voice_engine_status()

    def _update_voice_engine_status(self):
        """Spiega se la voce scelta è davvero disponibile in questa esecuzione."""
        if not hasattr(self, "voice_engine_status"):
            return
        engine = self.voice_engine_combo.currentData() or "system"
        if engine == "piper":
            if AlertSounds.piper_available():
                self.voice_engine_status.setText(
                    "✓ Voce neurale Serena pronta, sintetizzata offline.")
                self.voice_engine_status.setStyleSheet(
                    "color: #2e9e8b; font-size: 11px;")
            else:
                self.voice_engine_status.setText(
                    "Piper non disponibile in questa esecuzione: verrà usata "
                    "la voce di sistema. È inclusa nei pacchetti AppImage e "
                    "Windows.")
                self.voice_engine_status.setStyleSheet(
                    "color: #d9a441; font-size: 11px;")
        else:
            self.voice_engine_status.setText(
                "Usa la voce del sistema operativo (nessun download).")
            self.voice_engine_status.setStyleSheet(
                "color: #8d9099; font-size: 11px;")

    def _on_sound_action_toggled(self, checked):
        QSettings().setValue("alerts/sound_enabled", checked)
        if hasattr(self, "sound_cb"):
            self.sound_cb.blockSignals(True)
            self.sound_cb.setChecked(checked)
            self.sound_cb.blockSignals(False)

    def _on_voice_action_toggled(self, checked):
        QSettings().setValue("alerts/voice_enabled", checked)
        if hasattr(self, "voice_cb"):
            self.voice_cb.blockSignals(True)
            self.voice_cb.setChecked(checked)
            self.voice_cb.blockSignals(False)

    def _on_volume_changed(self, value):
        QSettings().setValue("alerts/volume", value)
        self.alert_sounds.set_volume(value / 100.0)

    def _test_audio(self):
        engine = self.voice_engine_combo.currentData() or "system"
        if not self.voice_cb.isChecked():
            message = "Prova: solo segnale sonoro (voce disattivata)"
        elif engine == "piper" and AlertSounds.piper_available():
            message = "Prova voce: Piper Serena"
        elif engine == "piper":
            message = "Piper non disponibile: prova con la voce di sistema"
        else:
            message = "Prova voce: sintesi del sistema"
        self.statusBar().showMessage(message, 5000)
        self.alert_sounds.test(self.voice_cb.isChecked())

    # ---------- Push sul telefono (Telegram/ntfy) ----------
    def _test_push(self):
        channels = []
        if self.telegram_cb.isChecked():
            channels.append("telegram")
        if self.ntfy_cb.isChecked():
            channels.append("ntfy")
        if not channels:
            self.push_status_label.setText(
                "✗ Abilita almeno un canale (Telegram o ntfy) e riprova.")
            self.push_status_label.setStyleSheet(
                "color: #d9a441; font-size: 11px;")
            return
        cfg = {
            "telegram_token": self.telegram_token_edit.text().strip(),
            "telegram_chat_id": self.telegram_chat_edit.text().strip(),
            "ntfy_topic": self.ntfy_topic_edit.text().strip(),
            "ntfy_server": self.ntfy_server_edit.text().strip()
                           or "https://ntfy.sh",
        }
        self.push_test_btn.setEnabled(False)
        self.push_status_label.setText("Invio di prova in corso…")
        self.push_status_label.setStyleSheet(
            "color: #8d9099; font-size: 11px;")
        threading.Thread(target=self._push_test_worker,
                         args=(channels, cfg), daemon=True).start()

    def _push_test_worker(self, channels, cfg):
        messages = []
        for channel in channels:
            ok, msg = self.push_notifier.test(channel, cfg)
            messages.append(msg)
            if channel == "telegram" and ok and not cfg["telegram_chat_id"]:
                # chat_id appena rilevato: riflettilo nel campo
                from PySide6.QtCore import QSettings as _QSettings
                found = _QSettings().value("push/telegram_chat_id", "",
                                           type=str)
                if found:
                    self.push_bridge.done.emit(
                        {"channel": "chatid", "ok": True, "message": found})
        self.push_bridge.done.emit(
            {"channel": "result", "ok": True, "message": " | ".join(messages)})

    # ---------- Installazione ponte autonomo (Impostazioni → Sorgenti) ----------
    def _install_bridge(self):
        self.bridge_install_btn.setEnabled(False)
        self.bridge_status_label.setText("Installazione del ponte in corso…")
        self.bridge_status_label.setStyleSheet(
            "color: #8d9099; font-size: 11px;")
        threading.Thread(target=self._bridge_install_worker,
                         daemon=True).start()

    def _bridge_install_worker(self):
        try:
            from bridge_install import install_bridge
            ok, msg = install_bridge()
        except Exception as exc:  # noqa: BLE001
            ok, msg = False, f"errore di installazione: {exc}"
        self.bridge_bridge.done.emit({"ok": ok, "message": msg})

    def _on_bridge_install_result(self, result):
        self.bridge_install_btn.setEnabled(True)
        msg = result.get("message", "")
        ok = bool(result.get("ok"))
        self.bridge_status_label.setText(msg)
        self.bridge_status_label.setStyleSheet(
            "color: #2e9e8b; font-size: 11px;" if ok
            else "color: #d9534f; font-size: 11px;")
        self.statusBar().showMessage(msg, 8000)
        if ok:
            log.info("Ponte autonomo installato: %s", msg)

    def _on_push_test_result(self, result):
        if result.get("channel") == "chatid":
            self.telegram_chat_edit.setText(result.get("message", ""))
            return
        self.push_test_btn.setEnabled(True)
        msg = result.get("message", "")
        ok = msg.startswith("✓") or ("✗" not in msg)
        self.push_status_label.setText(msg if msg else "Invio non riuscito")
        self.push_status_label.setStyleSheet(
            "color: #2e9e8b; font-size: 11px;" if ok and "✗" not in msg
            else "color: #d9534f; font-size: 11px;")
        self.statusBar().showMessage(msg, 6000)

    def _notify_alert(self, spot, others: int = 0):
        """Suono e voce per uno spot che corrisponde agli avvisi."""
        if self._sound_enabled():
            status = self.adif.status_for(
                spot.dx_call, spot.band, getattr(spot, "country", None))
            self.alert_sounds.play("new_country" if status == NEW_COUNTRY else "alert")
        if self._voice_enabled():
            text = (f"Nominativo {spot.dx_call}, banda "
                    f"{self._band_spoken(spot.band)}, {spot.mode}")
            if others:
                text += f", e altri {others} spot"
            self.alert_sounds.speak(text)
        _title, _body = alert_text(spot, others)
        self.push_notifier.notify_async(_title, _body, priority=4)

    def _notify_calling(self, spot):
        """Qualcuno ci sta chiamando (decodifica WSJT-X col nostro nominativo)."""
        if self._sound_enabled():
            self.alert_sounds.play("calling")
        if self._voice_enabled():
            self.alert_sounds.speak(f"{spot.dx_call} ti sta chiamando")
        self.tray_icon.showMessage(
            "📞 Ti sta chiamando",
            f"{spot.dx_call} — {spot.freq_khz:.1f} kHz ({spot.band}, {spot.mode})",
            QSystemTrayIcon.MessageIcon.Information, 6000)
        _title, _body = calling_text(spot)
        self.push_notifier.notify_async(_title, _body, priority=5)

    def _open_passes_dialog(self):
        if self.passes_dialog is None:
            self.passes_dialog = SatellitePassesDialog(self)
        self.passes_dialog.show()
        self.passes_dialog.raise_()
        self.passes_dialog.activateWindow()

    # ---------- Target locator (16) ----------
    def _on_target_changed(self):
        text = self.target_edit.text().strip().upper()
        settings = QSettings()
        if not text:
            self.target_info.setText("")
            settings.remove("user/target_locator")
            self.map.clear_route()
            return
        try:
            t_lat, t_lng = maidenhead_to_latlon(text)
        except ValueError as e:
            self.target_info.setText(f"⚠ {e}")
            return
        settings.setValue("user/target_locator", text)

        parts = [f"Target {text}"]
        if self.user_lat is not None:
            dist = haversine_km(self.user_lat, self.user_lng, t_lat, t_lng)
            az = initial_bearing(self.user_lat, self.user_lng, t_lat, t_lng)
            if self.distance_unit == "mi":
                dist *= 0.621371; unit = "mi"
            else:
                unit = "km"
            parts.append(f"distanza {dist:.0f} {unit}, az {az:.0f}°")

        rise, set_ = sunrise_sunset(t_lat, t_lng)
        if rise is None and set_ is None:
            parts.append("sole sempre su/giù (zona polare)")
        else:
            if rise is not None and set_ is not None:
                now = datetime.now(timezone.utc)
                is_day = rise <= now <= set_ if rise < set_ else (now >= rise or now <= set_)
                tag = "☀ giorno" if is_day else "🌙 notte"
                parts.append(f"alba {rise:%H:%M}, tramonto {set_:%H:%M} UTC ({tag})")

        self.target_info.setText(" — ".join(parts))
        self.map.show_route(t_lat, t_lng)

    def _on_spot_selected(self, spot):
        self.map.focus_on(spot.id)
        self._show_spot_details(spot)

    # ---------- Radio (Hamlib rigctld) ----------
    def _on_rig_action_toggled(self, checked):
        QSettings().setValue("rig/enabled", checked)
        if hasattr(self, "rig_cb"):
            self.rig_cb.blockSignals(True)
            self.rig_cb.setChecked(checked)
            self.rig_cb.blockSignals(False)

    def _on_spot_activated(self, spot):
        """Doppio clic sullo spot: sintonizza la radio (+ Reply WSJT-X)."""
        self._tune_radio(spot)
        if QSettings().value("rig/reply_wsjtx", True, type=bool):
            self._reply_wsjtx(spot, quiet=True)

    def _refresh_wsjtx_controls(self):
        """Mostra la barra con il filtro CQ/QSO solo nella sorgente WSJT-X."""
        if not hasattr(self, "wsjtx_bar"):
            return
        self.wsjtx_bar.setVisible(
            getattr(self, "data_source", "") == "wsjtx")

    def _reply_wsjtx(self, spot, quiet=False):
        """Invia a WSJT-X il Reply per una sua decodifica (doppio clic lì)."""
        if spot is None or not getattr(spot, "can_reply", False):
            if not quiet:
                self.statusBar().showMessage(
                    "Reply disponibile solo per decodifiche WSJT-X recenti",
                    5000)
            return False
        listener = getattr(self, "wsjtx_listener", None)
        if listener is None:
            if not quiet:
                self.statusBar().showMessage(
                    "WSJT-X non in ascolto: passa alla sorgente WSJT-X", 5000)
            return False
        ok = listener.send_reply(spot)
        if ok:
            msg = (spot.wsjtx_message or "").strip().upper()
            is_cq = msg.startswith("CQ ") or msg.startswith("QRZ ")
            if is_cq:
                text = (f"📡 Chiamata WSJT-X avviata → {spot.dx_call} "
                        f"({spot.freq_khz:.1f} kHz, {spot.mode})")
            else:
                text = (f"📨 {spot.dx_call} caricato in WSJT-X — premi "
                        "Enable Tx in WSJT-X per trasmettere")
            self.statusBar().showMessage(text, 7000)
            log.info("Reply WSJT-X inviato a %s", spot.dx_call)
        elif not quiet:
            self.statusBar().showMessage("Invio Reply a WSJT-X fallito", 5000)
        return ok

    def _tune_current_spot(self):
        if self.current_spot_detail is None:
            self.statusBar().showMessage("Seleziona prima uno spot", 3000)
            return
        self._tune_radio(self.current_spot_detail)

    def _quick_qsy(self, band, mode):
        """Sintonia rapida su banda/modo preimpostati (menu Radio → QSY)."""
        self._tune_radio(make_qsy_spot(band, mode))

    @staticmethod
    def _rig_settings():
        s = QSettings()
        return (
            s.value("rig/enabled", False, type=bool),
            s.value("rig/host", "127.0.0.1", type=str) or "127.0.0.1",
            s.value("rig/port", 4532, type=int),
            s.value("rig/set_mode", False, type=bool),
        )

    def _tune_radio(self, spot):
        enabled, host, port, set_mode = self._rig_settings()
        if not enabled:
            self.statusBar().showMessage(
                "Sintonizzazione radio disattivata (Impostazioni → Radio)",
                5000)
            return
        if self._rig_busy:
            self.statusBar().showMessage("Radio già in sintonizzazione…", 3000)
            return
        if band_from_freq(spot.freq_khz) == "?":
            self.statusBar().showMessage(
                f"{spot.dx_call}: {spot.freq_khz:.1f} kHz fuori dalle bande "
                "radioamatoriali riconosciute, sintonizzazione annullata", 5000)
            return
        self._rig_busy = True
        self.status_rig.setText("📻 sintonizzo…")
        threading.Thread(
            target=self._rig_tune_worker,
            args=(spot, host, port, set_mode), daemon=True).start()

    def _rig_tune_worker(self, spot, host, port, set_mode):
        freq_hz = int(round(float(spot.freq_khz) * 1000))
        try:
            client = RigClient(host, port)
            if client.get_ptt():
                self.rig_bridge.done.emit({
                    "ok": False, "spot": spot,
                    "message": (f"{spot.dx_call}: radio in trasmissione, "
                                "sintonizzazione annullata")})
                return
            client.set_freq(freq_hz)
            mode = None
            if set_mode:
                mode = hamlib_mode(spot.mode, freq_hz / 1_000_000)
                if mode:
                    try:
                        client.set_mode(mode)
                    except RigError:
                        # Alcuni rig non hanno PKTUSB (USB-D): ripiega su USB
                        if mode == "PKTUSB":
                            client.set_mode("USB")
                            mode = "USB"
                        else:
                            raise
            current = client.get_freq()
            self.rig_bridge.done.emit({
                "ok": True, "spot": spot, "freq": current, "mode": mode})
        except RigError as exc:
            self.rig_bridge.done.emit({
                "ok": False, "spot": spot, "message": str(exc)})
        except Exception as exc:  # noqa: BLE001
            self.rig_bridge.done.emit({
                "ok": False, "spot": spot,
                "message": f"errore radio: {exc}"})

    def _on_rig_result(self, result):
        if result.get("test"):
            self.rig_test_btn.setEnabled(True)
            if result.get("ok"):
                self.rig_status_label.setText("✓ " + result["message"])
                self.rig_status_label.setStyleSheet(
                    "color: #2e9e8b; font-size: 11px;")
            else:
                self.rig_status_label.setText("✗ " + result["message"])
                self.rig_status_label.setStyleSheet(
                    "color: #d9534f; font-size: 11px;")
            return

        self._rig_busy = False
        spot = result.get("spot")
        call = getattr(spot, "dx_call", "spot")
        if result.get("ok"):
            freq_mhz = result.get("freq", 0) / 1_000_000
            mode = result.get("mode")
            text = f"📻 {call} → {freq_mhz:.5f} MHz"
            if mode:
                text += f" {mode}"
            self.status_rig.setText(text)
            self.statusBar().showMessage(text + " — radio sintonizzata", 6000)
            log.info("Radio sintonizzata: %s", text)
        else:
            msg = result.get("message", "errore radio")
            self.status_rig.setText("📻 errore")
            self.statusBar().showMessage(msg, 8000)
            log.warning("Radio: %s", msg)

    def _test_rig(self):
        host = self.rig_host_edit.text().strip() or "127.0.0.1"
        port = self.rig_port_spin.value()
        self.rig_test_btn.setEnabled(False)
        self.rig_status_label.setText("Connessione a rigctld…")
        self.rig_status_label.setStyleSheet("color: #8d9099; font-size: 11px;")
        threading.Thread(target=self._rig_test_worker,
                         args=(host, port), daemon=True).start()

    def _rig_test_worker(self, host, port):
        try:
            info = RigClient(host, port).test()
            self.rig_bridge.done.emit(
                {"test": True, "ok": True, "message": info})
        except Exception as exc:  # noqa: BLE001
            self.rig_bridge.done.emit(
                {"test": True, "ok": False, "message": str(exc)})

    # ---------- DX Cluster telnet diretto + invio spot manuale ----------
    def _configure_cluster_client(self):
        """Allinea il client Cluster alle impostazioni salvate."""
        cfg = get_cluster_config()
        changed = self.cluster.configure(
            cfg["host"], cfg["port"], cfg["callsign"], cfg["password"])
        return cfg, changed

    def _stop_cluster_session(self):
        """Chiude la sessione telnet (senza toccare un invio in corso)."""
        if self.cluster is None:
            return
        if self.cluster.has_pending_send():
            return
        self.cluster.stop()

    def _restart_cluster_source(self):
        """Riapplica le impostazioni Cluster alla sessione attiva."""
        self._configure_cluster_client()
        if self.data_source == "dxcluster":
            self.cluster.start(auto_reconnect=True)
            self._on_cluster_status(self.cluster.last_status,
                                    self.cluster.status_message)

    def _on_cluster_spot(self, spot):
        """Nuovo spot ricevuto dal nodo telnet (solo nella sorgente diretta)."""
        if getattr(self, "data_source", "") != "dxcluster":
            return
        if spot is None:
            return
        self._prune_spots()
        if len(self.all_spots) >= self.MAX_SPOTS_IN_MEMORY:
            self.all_spots.sort(key=lambda s: s.timestamp, reverse=True)
            self.all_spots = self.all_spots[: self.MAX_SPOTS_IN_MEMORY - 1]
        self.all_spots.append(spot)
        self.last_refresh_ts = time.monotonic()
        if self.cluster.state == "ready":
            self._on_cluster_status("ready", self.cluster.status_message)
        self._schedule_filter_refresh()

    def _on_cluster_status(self, state, message):
        self._cluster_state = state
        self._cluster_status_message = message
        if getattr(self, "data_source", "") != "dxcluster":
            if state == "error" and message:
                self.statusBar().showMessage(f"DX Cluster: {message}", 8000)
            return
        if state == "ready":
            self.source_status_label.setStyleSheet(
                "color: #2e9e8b; font-size: 11px;")
            text = (f"DX Cluster: {message} — "
                    f"{self.cluster.spots_received} spot ricevuti")
        elif state == "error":
            self.source_status_label.setStyleSheet(
                "color: #dc3545; font-size: 11px; font-weight: bold;")
            text = f"⚠ DX Cluster: {message}"
        elif state == "disconnected":
            self.source_status_label.setStyleSheet(
                "color: #e3a008; font-size: 11px;")
            text = f"DX Cluster: {message}"
        else:
            self.source_status_label.setStyleSheet(
                "color: #888; font-size: 11px;")
            text = f"DX Cluster: {message}"
        self.source_status_label.setText(text)

    def _on_cluster_send_finished(self, result):
        """Esito (anche locale) di una richiesta di invio spot."""
        self.last_send_result = result
        if self.report_dialog is not None:
            self.report_dialog.handle_result(result)
        message = result.get("message", "")
        if result.get("ok"):
            self.statusBar().showMessage(
                f"📡 Spot inviato al cluster: {result.get('command', '')}",
                8000)
        elif result.get("uncertain"):
            self.statusBar().showMessage(
                f"⚠ Esito incerto, spot non reinviato: {message}", 10000)
        else:
            self.statusBar().showMessage(
                f"✗ Spot non inviato: {message}", 10000)
        # Se la sorgente diretta non è attiva, la sessione aperta al bisogno
        # per l'invio viene richiusa subito dopo l'esito.
        if (self.data_source != "dxcluster"
                and not self.cluster.has_pending_send()):
            self._stop_cluster_session()

    def _request_cluster_spot(self, call, freq_khz, comment):
        """Chiamato dal dialogo dopo la conferma esplicita dell'utente."""
        cfg, _changed = self._configure_cluster_client()
        if not cfg["send_enabled"]:
            self._on_cluster_send_finished({
                "ok": False, "uncertain": False, "command": "", "response": [],
                "message": ("Invio spot disattivato: attivalo in "
                            "Impostazioni → Cluster."),
            })
            return
        self.cluster.request_spot(
            call, freq_khz, comment,
            my_calls=(cfg["callsign"], self._my_callsign()))

    def _test_cluster(self):
        """Prova connessione e login al nodo (nessuno spot inviato)."""
        host_text = self.cluster_host_edit.text().strip()
        port = self.cluster_port_spin.value()
        call = (self.cluster_call_edit.text().strip().upper()
                or self._my_callsign())
        password = self.cluster_password_edit.text()
        try:
            host, port = normalize_host_port(host_text, port)
        except ValueError as exc:
            self._show_cluster_test_result(False, str(exc))
            return
        if not valid_call(call):
            self._show_cluster_test_result(
                False, "Nominativo per il cluster mancante o non valido.")
            return
        if "\r" in password or "\n" in password:
            self._show_cluster_test_result(
                False, "La password non può contenere a capo.")
            return
        self._stop_cluster_test_client()
        self.cluster_test_btn.setEnabled(False)
        self.cluster_status_label.setText("Connessione di prova al nodo cluster…")
        self.cluster_status_label.setStyleSheet(
            "color: #8d9099; font-size: 11px;")
        client = ClusterClient(self)
        client.configure(host, port, call, password)
        client.auto_reconnect = False
        client.prompt_delay_ms = 400
        self._cluster_test_client = client

        def on_status(state, message, _client=client):
            if self._cluster_test_client is not _client:
                return
            if state == "ready":
                self._show_cluster_test_result(
                    True, f"{message} (nessuno spot inviato).")
                self._stop_cluster_test_client()
            elif state in ("error", "disconnected"):
                self._show_cluster_test_result(False, message)
                self._stop_cluster_test_client()

        client.status_changed.connect(on_status)
        client.start(auto_reconnect=False)

    def _show_cluster_test_result(self, ok, message):
        if not hasattr(self, "cluster_status_label"):
            return
        self.cluster_test_btn.setEnabled(True)
        self.cluster_status_label.setText(("✓ " if ok else "✗ ") + message)
        self.cluster_status_label.setStyleSheet(
            "color: #2e9e8b; font-size: 11px;" if ok
            else "color: #d9534f; font-size: 11px;")

    def _stop_cluster_test_client(self):
        client = getattr(self, "_cluster_test_client", None)
        self._cluster_test_client = None
        if client is not None:
            try:
                client.status_changed.disconnect()
            except (TypeError, RuntimeError):
                pass
            client.stop()
            client.deleteLater()
        if hasattr(self, "cluster_test_btn"):
            self.cluster_test_btn.setEnabled(True)

    # ---------- Dati e Alert ----------
    def _get_alert_entries(self) -> list:
        """Voci alert estese: prefissi, '*' e filtro @banda (20)."""
        return parse_alert_entries(self.alert_edit.text())

    def _check_alerts(self):
        alert_entries = self._get_alert_entries()
        if not alert_entries: return
        new_alerts = []
        for s in self.all_spots:
            if s.id in self._notified_ids:
                continue
            if self._is_hidden_call(s.dx_call):
                # Un nominativo nascosto non avvisa; segna lo spot come già
                # visto così, se riabilitato, non parte un avviso arretrato.
                self._notified_ids.add(s.id)
                continue
            if spot_matches_alert(s, alert_entries):
                new_alerts.append(s)
                self._notified_ids.add(s.id)
        if new_alerts:
            first = new_alerts[0]
            msg = f"{first.dx_call} su {first.freq_khz:.1f} kHz ({first.band}, {first.mode})"
            if len(new_alerts) > 1: msg += f" e altri {len(new_alerts)-1} spot"
            self.tray_icon.showMessage("🚨 DX Alert!", msg, QSystemTrayIcon.MessageIcon.Information, 5000)
            self._notify_alert(first, len(new_alerts) - 1)

    # ---------- Sorgente dati: Cluster o WSJT-X (41) ----------
    def _on_source_changed(self, _index):
        source = self.source_combo.currentData() or "cluster"
        QSettings().setValue("source/data_source", source)
        self._activate_source(source)

    def _activate_source(self, source):
        previous = getattr(self, "data_source", source)
        if previous != source:
            labels = {
                "cluster": "Cluster",
                "dxcluster": "DX Cluster (telnet)",
                "wsjtx": "Decodifiche WSJT-X",
                "pskr": "PSK Reporter",
                "sota": "SOTA",
                "pota": "POTA",
                "wwff": "WWFF",
            }
            self._source_switches.append((
                datetime.now(timezone.utc),
                f"— cambio sorgente: {labels.get(source, source)} —"))
            self._source_switches = self._source_switches[-5:]
        self.data_source = source
        self._refresh_rail_active()
        self._refresh_wsjtx_controls()
        self.source_status_label.setStyleSheet("color: #888; font-size: 11px;")
        # Ferma il timer della sorgente precedente
        if hasattr(self, "timer"):
            self.timer.stop()
        # La sessione DX Cluster resta aperta solo mentre la sorgente diretta
        # è attiva (o finché c'è un invio in corso); l'invio la apre al bisogno.
        if previous == "dxcluster" and source != "dxcluster":
            if not self.cluster.has_pending_send():
                self._stop_cluster_session()
        self._stop_wsjtx_listener()
        # Il listener UDP resta comunque attivo in ogni modalità: serve al
        # ponte verso WavelogGate (fine QSO incluso). Le decodifiche sono
        # solo mostrate quando la sorgente visualizzata è WSJT-X.
        self._start_wsjtx_listener()
        if self.data_source == "wsjtx":
            self.source_status_label.setText(
                f"WSJT-X in ascolto su UDP :{self.port_spin.value()} — in attesa di decodifiche…"
            )
            self._prune_spots()
            self._apply_filter()
        elif self.data_source == "pskr":
            self.pskr_provider.receiver_callsign = (
                QSettings().value("user/pskr_receiver", "", type=str)
                or self._my_callsign())
            self.source_status_label.setText(
                f"PSK Reporter: ricezioni di {self.pskr_provider.receiver_callsign} "
                "(aggiornamento ogni 10 minuti)…"
            )
            self._on_pskr_timer()
            self.pskr_timer.start()
        elif self.data_source in ("sota", "pota", "wwff"):
            label = self._source_label(self.data_source)
            self.source_status_label.setText(
                f"{label}: attivazioni in ascolto (aggiornamento ogni minuto)…"
            )
            if hasattr(self, "timer"):
                self.timer.start(self.REFRESH_MS)
                self.refresh()
        elif self.data_source == "dxcluster":
            self._configure_cluster_client()
            self.cluster.start(auto_reconnect=True)
            self._on_cluster_status(self.cluster.last_status,
                                    self.cluster.status_message)
            self._prune_spots()
            self._apply_filter()
        else:  # cluster
            self.source_status_label.setText("")
            if hasattr(self, "timer"):
                self.timer.start(self.REFRESH_MS)
                self.refresh()

    @staticmethod
    def _source_label(source):
        return {"sota": "SOTA", "pota": "POTA", "wwff": "WWFF"}.get(
            source, source)

    def _on_pskr_timer(self):
        spots, error = self.pskr_provider.fetch(minutes=30)
        if error:
            if "rate limit" in error.lower():
                # Backoff progressivo: +10 min per ogni 429 (max 40 min).
                # Il timer regolare resta fermo: scheduliamo la ripresa
                # manualmente per allungare l'intervallo.
                self._pskr_backoff_min = min(40, max(10, self._pskr_backoff_min + 10))
                self.pskr_timer.stop()
                QTimer.singleShot(self._pskr_backoff_min * 60 * 1000, self._pskr_resume)
                self.source_status_label.setStyleSheet("color: #e3a008; font-size: 11px;")
                self.source_status_label.setText(
                    f"⚠ PSK Reporter: rate limit (429) — riprovo tra {self._pskr_backoff_min} minuti")
                return
            self.source_status_label.setStyleSheet("color: #dc3545; font-size: 11px;")
            self.source_status_label.setText(f"⚠ PSK Reporter: {error}")
            return
        # Successo: azzera il backoff
        self._pskr_backoff_min = 0
        self.source_status_label.setStyleSheet("color: #888; font-size: 11px;")
        if spots:
            self._prune_spots()
            known = {s.id for s in self.all_spots}
            fresh = [s for s in spots if s.id not in known]
            self.all_spots.extend(fresh)
            if len(self.all_spots) > self.MAX_SPOTS_IN_MEMORY:
                self.all_spots.sort(key=lambda s: s.timestamp, reverse=True)
                self.all_spots = self.all_spots[: self.MAX_SPOTS_IN_MEMORY]
            self.last_refresh_ts = time.monotonic()
            self.source_status_label.setText(
                f"PSK Reporter: {len(self.all_spots)} ricezioni di "
                f"{self.pskr_provider.receiver_callsign} (aggiorno ogni 10 minuti)"
            )
            self._apply_filter()
        else:
            self.source_status_label.setText(
                f"PSK Reporter: nessuna ricezione negli ultimi 30 minuti "
                f"(controlla la spunta \"Abilita rilevamento PSK Reporter\" in WSJT-X "
                f"e l'attività della banda)"
            )

    def _pskr_resume(self):
        """Riprende il polling regolare dopo un backoff (429)."""
        if self.data_source == "pskr":
            self.pskr_timer.start()
            self._on_pskr_timer()

    @staticmethod
    def _parse_relay_targets(text: str):
        """"127.0.0.1:2238, 10.0.0.5:2237" -> [(host, porta), ...]"""
        targets = []
        for part in (text or "").replace(";", ",").split(","):
            part = part.strip()
            if not part:
                continue
            host, _sep, port = part.rpartition(":")
            if not host or not port.isdigit():
                continue
            targets.append((host.strip(), int(port)))
        return targets

    def _on_relay_changed(self):
        QSettings().setValue("source/relay_targets", self.relay_edit.text().strip())
        # Riavvia il listener per applicare i nuovi destinatari (il ponte è
        # attivo in ogni modalità di visualizzazione)
        self._stop_wsjtx_listener()
        self._start_wsjtx_listener()
        if self.data_source == "wsjtx":
            self.source_status_label.setText(
                f"WSJT-X in ascolto su UDP :{self.port_spin.value()} — in attesa di decodifiche…"
            )

    # ---------- Dialogo Impostazioni ----------
    def _open_settings(self):
        self._show_settings_page(QSettings().value(
            "ui/settings_page", "stazione", type=str))
        self.settings_dialog.show()
        self.settings_dialog.raise_()
        self.settings_dialog.activateWindow()

    def _open_settings_page(self, page):
        """Apre il dialogo direttamente sulla sezione richiesta."""
        self._show_settings_page(page)
        self.settings_dialog.show()
        self.settings_dialog.raise_()
        self.settings_dialog.activateWindow()

    def _open_rig_test(self):
        self._open_settings_page("radio")
        QTimer.singleShot(50, self._test_rig)

    def _apply_settings(self):
        """OK: applica e salva stazione, log ADIF, avvisi e sorgenti."""
        # Cluster: valida host/porta, nominativo e password prima di salvare
        try:
            cl_host, cl_port = normalize_host_port(
                self.cluster_host_edit.text(), self.cluster_port_spin.value())
        except ValueError as exc:
            QMessageBox.warning(self.settings_dialog, "Cluster", str(exc))
            return
        cl_call = self.cluster_call_edit.text().strip().upper()
        cl_password = self.cluster_password_edit.text()
        if "\r" in cl_password or "\n" in cl_password:
            QMessageBox.warning(
                self.settings_dialog, "Cluster",
                "La password del cluster non può contenere a capo.")
            return
        if cl_call and not valid_call(cl_call):
            QMessageBox.warning(
                self.settings_dialog, "Cluster",
                "Nominativo per il cluster non valido (es. IK1XYZ).")
            return
        # Per la validazione usa anche il nominativo appena digitato nella
        # pagina Stazione (non ancora salvato in QSettings).
        cl_effective_call = (cl_call
                             or self.callsign_edit.text().strip().upper()
                             or self.pskr_edit.text().strip().upper())
        if self.cluster_send_cb.isChecked() and not valid_call(
                cl_effective_call):
            QMessageBox.warning(
                self.settings_dialog, "Cluster",
                "Per abilitare l'invio spot serve un nominativo valido: "
                "compila il campo Nominativo cluster o quello della Stazione.")
            return

        self._on_locator_changed()
        self._on_relay_changed()
        self._on_wsjtx_port_changed(self.port_spin.value())
        self._on_unit_changed(self.unit_combo.currentIndex())

        call = self.callsign_edit.text().strip().upper()
        QSettings().setValue("user/callsign", call)
        QSettings().setValue("alerts/sound_enabled", self.sound_cb.isChecked())
        QSettings().setValue("alerts/voice_enabled", self.voice_cb.isChecked())
        QSettings().setValue("alerts/volume", self.volume_slider.value())
        QSettings().setValue("alerts/voice_engine",
                             self.voice_engine_combo.currentData() or "system")
        self.alert_sounds.set_voice_engine(
            self.voice_engine_combo.currentData() or "system")
        self.alert_sounds.set_volume(self.volume_slider.value() / 100.0)

        QSettings().setValue("rig/enabled", self.rig_cb.isChecked())
        QSettings().setValue("rig/host", self.rig_host_edit.text().strip()
                             or "127.0.0.1")
        QSettings().setValue("rig/port", self.rig_port_spin.value())
        QSettings().setValue("rig/set_mode", self.rig_mode_cb.isChecked())
        QSettings().setValue("rig/reply_wsjtx", self.rig_reply_cb.isChecked())
        if hasattr(self, "rig_action"):
            self.rig_action.blockSignals(True)
            self.rig_action.setChecked(self.rig_cb.isChecked())
            self.rig_action.blockSignals(False)
        QSettings().setValue("updates/check", self.updates_cb.isChecked())
        QSettings().setValue("push/telegram_enabled",
                             self.telegram_cb.isChecked())
        QSettings().setValue("push/telegram_token",
                             self.telegram_token_edit.text().strip())
        QSettings().setValue("push/telegram_chat_id",
                             self.telegram_chat_edit.text().strip())
        QSettings().setValue("push/ntfy_enabled", self.ntfy_cb.isChecked())
        QSettings().setValue("push/ntfy_topic",
                             self.ntfy_topic_edit.text().strip())
        QSettings().setValue("push/ntfy_server",
                             self.ntfy_server_edit.text().strip()
                             or "https://ntfy.sh")

        new_adif = self.adif_path_edit.text().strip()
        if new_adif != self.adif_path:
            self.adif_path = new_adif
            QSettings().setValue("log/adif_path", new_adif)
            self._load_adif(notify=True)

        # Cluster (telnet): salva e riavvia la sessione se i parametri cambiano
        QSettings().setValue(CLUSTER_SET_HOST, cl_host)
        QSettings().setValue(CLUSTER_SET_PORT, cl_port)
        QSettings().setValue(CLUSTER_SET_CALLSIGN, cl_call)
        QSettings().setValue(CLUSTER_SET_PASSWORD, cl_password)
        QSettings().setValue(CLUSTER_SET_SEND_ENABLED,
                             self.cluster_send_cb.isChecked())
        QSettings().setValue(CLUSTER_SET_HIDE_SKIMMER,
                             self.cluster_hide_skimmer_cb.isChecked())
        cl_effective_call = cl_call or self._my_callsign()
        cl_changed = self.cluster.configure(
            cl_host, cl_port, cl_effective_call, cl_password)
        if cl_changed and self.cluster.state != "disconnected":
            self.cluster.stop()
        if self.data_source == "dxcluster":
            self._configure_cluster_client()
            self.cluster.start(auto_reconnect=True)
            self._on_cluster_status(self.cluster.last_status,
                                    self.cluster.status_message)

        pskr = self.pskr_edit.text().strip().upper()
        QSettings().setValue("user/pskr_receiver", pskr)
        self.pskr_provider.receiver_callsign = pskr
        if self.wsjtx_listener is not None:
            self.wsjtx_listener.my_call = self._my_callsign()
        if self.data_source == "pskr":
            self._on_pskr_timer()   # aggiorna subito con il nuovo nominativo
        self._apply_filter()        # es. filtro RBN/skimmer appena cambiato
        self.settings_dialog.accept()

    def _cancel_settings(self):
        """Annulla: ripristina i valori salvati nei campi."""
        s = QSettings()
        if hasattr(self, "cluster_status_label"):
            self._stop_cluster_test_client()
            self.cluster_host_edit.setText(
                s.value(CLUSTER_SET_HOST, CLUSTER_DEFAULT_HOST, type=str))
            self.cluster_port_spin.setValue(
                s.value(CLUSTER_SET_PORT, CLUSTER_DEFAULT_PORT, type=int))
            self.cluster_call_edit.setText(
                s.value(CLUSTER_SET_CALLSIGN, "", type=str))
            self.cluster_password_edit.setText(
                s.value(CLUSTER_SET_PASSWORD, "", type=str))
            self.cluster_send_cb.setChecked(
                s.value(CLUSTER_SET_SEND_ENABLED, False, type=bool))
            self.cluster_hide_skimmer_cb.setChecked(
                s.value(CLUSTER_SET_HIDE_SKIMMER, False, type=bool))
            self.cluster_status_label.setText(
                "La password è salvata in chiaro nelle impostazioni locali; "
                "lasciala vuota se il nodo non la richiede.")
            self.cluster_status_label.setStyleSheet(
                "color: #8d9099; font-size: 11px;")
        self.locator_edit.setText(s.value("user/locator", "", type=str))
        self.callsign_edit.setText(s.value("user/callsign", "", type=str))
        self.pskr_edit.setText(s.value("user/pskr_receiver", "", type=str))
        self.relay_edit.setText(s.value("source/relay_targets", "", type=str))
        self.port_spin.setValue(s.value("source/wsjtx_port", 2237, type=int))
        self.adif_path_edit.setText(s.value("log/adif_path", "", type=str))
        for widget in (self.sound_cb, self.voice_cb, self.volume_slider):
            widget.blockSignals(True)
        self.sound_cb.setChecked(s.value("alerts/sound_enabled", True, type=bool))
        self.voice_cb.setChecked(s.value("alerts/voice_enabled", True, type=bool))
        self.volume_slider.setValue(s.value("alerts/volume", 70, type=int))
        engine_idx = self.voice_engine_combo.findData(
            s.value("alerts/voice_engine", "system", type=str))
        if engine_idx < 0:
            engine_idx = self.voice_engine_combo.findData("system")
        self.voice_engine_combo.blockSignals(True)
        self.voice_engine_combo.setCurrentIndex(engine_idx)
        self.voice_engine_combo.blockSignals(False)
        self._update_voice_engine_status()
        for widget in (self.sound_cb, self.voice_cb, self.volume_slider):
            widget.blockSignals(False)
        self.rig_cb.setChecked(s.value("rig/enabled", False, type=bool))
        if hasattr(self, "rig_action"):
            self.rig_action.blockSignals(True)
            self.rig_action.setChecked(self.rig_cb.isChecked())
            self.rig_action.blockSignals(False)
        self.rig_host_edit.setText(s.value("rig/host", "127.0.0.1", type=str))
        self.rig_port_spin.setValue(s.value("rig/port", 4532, type=int))
        self.rig_mode_cb.setChecked(s.value("rig/set_mode", False, type=bool))
        self.rig_reply_cb.setChecked(
            s.value("rig/reply_wsjtx", True, type=bool))
        self.rig_status_label.setText("")
        self.updates_cb.setChecked(s.value("updates/check", True, type=bool))
        self.telegram_cb.setChecked(
            s.value("push/telegram_enabled", False, type=bool))
        self.telegram_token_edit.setText(
            s.value("push/telegram_token", "", type=str))
        self.telegram_chat_edit.setText(
            s.value("push/telegram_chat_id", "", type=str))
        self.ntfy_cb.setChecked(
            s.value("push/ntfy_enabled", False, type=bool))
        self.ntfy_topic_edit.setText(
            s.value("push/ntfy_topic", "", type=str))
        self.ntfy_server_edit.setText(
            s.value("push/ntfy_server", "https://ntfy.sh", type=str))
        self.push_status_label.setText(
            "Le push partono solo con un canale abilitato e salvato (OK).")
        idx = self.unit_combo.findData(s.value("ui/distance_unit", "km", type=str))
        if idx >= 0:
            self.unit_combo.setCurrentIndex(idx)
        self.settings_dialog.reject()

    def _start_wsjtx_listener(self):
        port = self.port_spin.value()
        targets = self._parse_relay_targets(self.relay_edit.text())
        settings = QSettings()
        self.wsjtx_listener = WSJTXListener(
            port, relay_targets=targets, my_call=self._my_callsign(),
            display_port=settings.value("source/wsjtx_display_port", 2240,
                                        type=int),
            bridge_port=settings.value("source/wsjtx_bridge_port", 2241,
                                       type=int))
        if targets:
            log.info("Ponte UDP: inoltro verso %s", ", ".join(f"{h}:{p}" for h, p in targets))
        self.wsjtx_listener.decode_received.connect(self._on_wsjtx_decode)
        self.wsjtx_listener.status_received.connect(self._on_wsjtx_status)
        self.wsjtx_listener.listening_changed.connect(
            self._on_wsjtx_listening, Qt.QueuedConnection)

    def _stop_wsjtx_listener(self):
        if self.wsjtx_listener is not None:
            try:
                self.wsjtx_listener.decode_received.disconnect()
                self.wsjtx_listener.status_received.disconnect()
                self.wsjtx_listener.listening_changed.disconnect()
            except (TypeError, RuntimeError):
                pass
            self.wsjtx_listener.stop()
            self.wsjtx_listener.deleteLater()
            self.wsjtx_listener = None

    def _on_wsjtx_port_changed(self, value):
        QSettings().setValue("source/wsjtx_port", value)
        # Riavvia il listener (sempre attivo, anche fuori dalla vista WSJT-X)
        self._stop_wsjtx_listener()
        self._start_wsjtx_listener()
        if self.data_source == "wsjtx":
            self.source_status_label.setText(
                f"WSJT-X in ascolto su UDP :{value} — in attesa di decodifiche…"
            )

    def _on_wsjtx_listening(self, ok, err=""):
        if ok:
            if self.data_source == "wsjtx":
                self.source_status_label.setStyleSheet("color: #888; font-size: 11px;")
                self.source_status_label.setText(
                    f"WSJT-X in ascolto su UDP :{self.port_spin.value()} — in attesa di decodifiche…"
                )
            return
        log.warning("Listener UDP non avviato: %s", err)
        if self.data_source == "wsjtx":
            self.source_status_label.setStyleSheet("color: #dc3545; font-size: 11px; font-weight: bold;")
            self.source_status_label.setText(
                f"❌ Porta UDP {self.port_spin.value()} occupata da un altro programma "
                f"({err}). Chiudi l'altro programma oppure cambia porta qui e in WSJT-X "
                f"(Settings > Reporting > UDP Server)."
            )
        else:
            # Fuori dalla vista WSJT-X l'errore riguarda il ponte (log QSO)
            self.statusBar().showMessage(
                f"❌ Ponte UDP non attivo: porta {self.port_spin.value()} occupata ({err})",
                8000)

    # ---------- Aggiornamento differito della lista (burst WSJT-X) ----------
    def _schedule_filter_refresh(self):
        """Accoda un solo aggiornamento lista entro 600 ms (vedi sopra)."""
        if getattr(self, "_filter_refresh_pending", False):
            return
        self._filter_refresh_pending = True
        QTimer.singleShot(600, self._flush_filter_refresh)

    def _flush_filter_refresh(self):
        self._filter_refresh_pending = False
        self._prune_spots()
        self._apply_filter()

    def _on_wsjtx_decode(self, spot):
        """Nuova decodifica FT8/FT4/JT... via UDP (41).

        Fuori dalla vista WSJT-X la decodifica è ignorata ai fini della
        lista: il listener resta attivo solo per inoltrare i datagrammi
        (ponte verso WavelogGate), fine QSO incluso."""
        if getattr(self, "data_source", "cluster") != "wsjtx":
            return
        self._prune_spots()
        if len(self.all_spots) >= self.MAX_SPOTS_IN_MEMORY:
            self.all_spots.sort(key=lambda s: s.timestamp, reverse=True)
            self.all_spots = self.all_spots[: self.MAX_SPOTS_IN_MEMORY - 1]
        self.all_spots.append(spot)
        self.last_refresh_ts = time.monotonic()
        # A fine periodo FT8 arrivano decine di decodifiche insieme:
        # ricostruire tabella e mappa per ciascuna rende l'interfaccia
        # a scatti (anche trascinando le colonne). Aggiorna a raffica chiusa.
        self._schedule_filter_refresh()

        # "Ti sta chiamando": avviso immediato, distinto dall'alert normale
        if getattr(spot, "calling_me", False):
            self._notified_ids.add(spot.id)  # evita il doppio avviso da _check_alerts
            if not self._is_hidden_call(spot.dx_call):
                self._notify_calling(spot)

    def _on_wsjtx_status(self, info):
        self.wsjtx_last_status = info
        if getattr(self, "data_source", "cluster") != "wsjtx":
            return  # etichetta riservata alla vista WSJT-X
        dial = info.get("dial_hz")
        parts = [f"WSJT-X in ascolto su UDP :{self.port_spin.value()}"]
        if dial:
            parts.append(f"dial {dial / 1000:.1f} kHz")
        if info.get("de_call"):
            parts.append(f"DE {info['de_call']}")
        if info.get("dx_call"):
            parts.append(f"DX {info['dx_call']}")
        if info.get("de_grid"):
            parts.append(f"griglia {info['de_grid']}")
        parts.append(f"{info.get('decodes', 0)} decodifiche")
        parts.append(f"{info.get('datagrams', 0)} datagrammi")
        if self.wsjtx_listener and self.wsjtx_listener.relay_targets:
            parts.append(f"{self.wsjtx_listener.forwarded_count} inoltrati → "
                         + ", ".join(f"{h}:{p}" for h, p in self.wsjtx_listener.relay_targets))
        self.source_status_label.setText(" — ".join(parts))

    def _prune_spots(self):
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=self.SPOT_TTL_SECONDS)
        kept = [s for s in self.all_spots if s.timestamp >= cutoff]
        if len(kept) > self.MAX_SPOTS_IN_MEMORY:
            kept.sort(key=lambda s: s.timestamp, reverse=True)
            kept = kept[: self.MAX_SPOTS_IN_MEMORY]
        self.all_spots = kept

    def refresh(self):
        # In modalità WSJT-X/PSKR la rete cluster non viene interrogata (41).
        if self.data_source == "wsjtx":
            self._prune_spots()
            self._apply_filter()
            return
        if self.data_source == "pskr":
            self._on_pskr_timer()
            return
        if self.data_source == "dxcluster":
            # Gli spot arrivano in diretta dal socket telnet: nessun fetch.
            self._prune_spots()
            self._apply_filter()
            return
        if self.data_source in ("sota", "pota", "wwff"):
            provider = {
                "sota": self.sota_provider,
                "pota": self.pota_provider,
                "wwff": self.wwff_provider,
            }[self.data_source]
            try:
                new_spots = provider.fetch_spots(limit=500)
                self._hide_error()
            except Exception as e:
                logging.error("Errore fetch %s: %s", self.data_source, e)
                self._show_error(
                    "Errore di rete: impossibile aggiornare gli spot. "
                    "Riprovo tra 60 secondi.")
                return
            by_id = {s.id: s for s in self.all_spots}
            for s in new_spots:
                by_id[s.id] = s
            cutoff = (datetime.now(timezone.utc)
                      - timedelta(seconds=self.SPOT_TTL_SECONDS))
            kept = [s for s in by_id.values() if s.timestamp >= cutoff]
            if len(kept) > self.MAX_SPOTS_IN_MEMORY:
                kept.sort(key=lambda s: s.timestamp, reverse=True)
                kept = kept[:self.MAX_SPOTS_IN_MEMORY]
            self.all_spots = kept
            self.last_refresh_ts = time.monotonic()
            self._apply_filter()
            return
        selected_bands = self._get_selected_bands()
        extra = {}
        
        if len(selected_bands) == 0:
            self.all_spots = []
            self._apply_filter()
            return
        elif len(selected_bands) == 1:
            extra["band"] = selected_bands[0]
            limit = 300
        else:
            limit = 500
            
        self.provider.extra_params = extra
        
        try:
            new_spots = self.provider.fetch_spots(limit=limit)
            self._hide_error()
        except Exception as e:
            logging.error(f"Errore fetch spot: {e}")
            self._show_error("Errore di rete: impossibile aggiornare gli spot. Riprovo tra 60 secondi.")
            return

        by_id = {s.id: s for s in self.all_spots}
        for s in new_spots: by_id[s.id] = s
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=self.SPOT_TTL_SECONDS)
        kept = [s for s in by_id.values() if s.timestamp >= cutoff]
        if len(kept) > self.MAX_SPOTS_IN_MEMORY:
            kept.sort(key=lambda s: s.timestamp, reverse=True)
            kept = kept[:self.MAX_SPOTS_IN_MEMORY]
        self.all_spots = kept
        self.last_refresh_ts = time.monotonic()
        self._apply_filter()

    def _apply_filter(self):
        filtered = self._current_filtered_view()
        filtered = sorted(filtered, key=lambda s: s.timestamp, reverse=True)
        alert_entries = self._get_alert_entries()
        self.spot_list.set_alerts(alert_entries)
        self.map.update_spots(filtered)
        self.spot_list.set_spots(
            filtered,
            separators=list(getattr(self, "_source_switches", [])))
        self._update_heat(filtered)
        self._update_status()

    def _current_filtered_view(self):
        filtered = self.all_spots

        if self.data_source == "wsjtx":
            # Le decodifiche locali non vanno filtrate con bande/modo/
            # continente pensati per il cluster: arrivano su una sola banda
            # (quella della radio) e non hanno il continente dello spotter.
            # Con i filtri del cluster restavano tutte nascoste.
            filtered = list(filtered)
            if (hasattr(self, "wsjtx_filter_combo")
                    and self.wsjtx_filter_combo.currentData() == "cq"):
                filtered = [s for s in filtered
                            if self._wsjtx_message_is_cq(s)]
        else:
            selected_bands = self._get_selected_bands()

            if len(selected_bands) < len(BANDS):
                filtered = [s for s in filtered if s.band in selected_bands]

            if self.current_mode:
                filtered = [s for s in filtered if s.mode_category == self.current_mode]
            # Continenti dello spotter: selezione multipla (menu "Spot da" o
            # Impostazioni → Filtri). Per SOTA/POTA/WWFF non si applica
            # (conta l'attivatore); per il DX Cluster telnet il continente
            # viene ricavato dal nominativo dello spotter.
            sel_conts = set(getattr(self, "selected_continents",
                                    set(CONTINENT_CODES)))
            if (self.data_source not in ("sota", "pota", "wwff")
                    and len(sel_conts) < len(CONTINENT_CODES)):
                filtered = [s for s in filtered
                            if self._spot_continent(s) in sel_conts]

        if (self.data_source == "dxcluster"
                and QSettings().value(CLUSTER_SET_HIDE_SKIMMER, False,
                                      type=bool)):
            filtered = [s for s in filtered if not is_skimmer_spot(s)]

        if self.hidden_calls:
            filtered = [s for s in filtered
                        if not self._is_hidden_call(s.dx_call)]

        query = self.search_edit.text().strip() if hasattr(self, "search_edit") else ""
        if query:
            filtered = [s for s in filtered if spot_matches_search(s, query)]

        work_filter = (self.work_combo.currentData()
                       if hasattr(self, "work_combo") else None)
        if work_filter and self.adif is not None:
            filtered = [s for s in filtered if matches_work_filter(
                self.adif.status_for(s.dx_call, s.band,
                                     getattr(s, "country", None)),
                work_filter)]

        if self.new_spots_cb.isChecked():
            cutoff = datetime.now(timezone.utc) - timedelta(minutes=self.age_slider.value())
            filtered = [s for s in filtered if s.timestamp >= cutoff]

        return filtered

    def _update_status(self):
        filtered = self._current_filtered_view()
        with_coords = sum(1 for s in filtered if s.has_coords)
        
        selected_bands = self._get_selected_bands()
        if len(selected_bands) == len(BANDS):
            band_str = "tutte le bande"
        elif len(selected_bands) == 0:
            band_str = "nessuna banda"
        else:
            band_str = ", ".join(selected_bands)

        parts = [band_str]
        if self.data_source == "wsjtx":
            parts = ["decodifiche WSJT-X"]
            if (hasattr(self, "wsjtx_filter_combo")
                    and self.wsjtx_filter_combo.currentData() == "cq"):
                parts.append("solo CQ/QRZ")
        elif self.data_source in ("sota", "pota", "wwff"):
            parts = [f"attivazioni {self._source_label(self.data_source)}"]
            if self.current_mode: parts.append(self.current_mode)
        elif self.current_mode:
            parts.append(self.current_mode)
        if self.data_source not in ("wsjtx", "sota", "pota", "wwff"):
            sel_c = set(getattr(self, "selected_continents",
                                set(CONTINENT_CODES)))
            if len(sel_c) < len(CONTINENT_CODES):
                if not sel_c:
                    parts.append("nessun continente")
                elif len(sel_c) <= len(CONTINENT_CODES) // 2:
                    parts.append("spotter " + ", ".join(
                        c for c in CONTINENT_CODES if c in sel_c))
                else:
                    parts.append("esclusi " + ", ".join(
                        c for c in CONTINENT_CODES if c not in sel_c))
        if self.new_spots_cb.isChecked(): parts.append(f"solo nuovi ({self.age_slider.value()}m)")
        if hasattr(self, "search_edit") and self.search_edit.text().strip():
            parts.append(f"ricerca \"{self.search_edit.text().strip()}\"")
        if hasattr(self, "work_combo") and self.work_combo.currentData():
            if self.adif is not None and self.adif.loaded:
                parts.append(f"da lavorare: {self.work_combo.currentText()}")
            else:
                parts.append("da lavorare: log ADIF non caricato")
        if getattr(self, "hidden_calls", None):
            parts.append(f"{len(self.hidden_calls)} nascosti")
        if getattr(self, "_map_offline", False):
            parts.append("mappa offline")
        label = " / ".join(parts)
        
        age = f"{int(time.monotonic() - self.last_refresh_ts)}s fa" if self.last_refresh_ts else "—"
        self.statusBar().showMessage(
            f"{len(filtered)} spot ({with_coords} sulla mappa) — {label} — aggiornato {age}"
        )
        # Orologio UTC: barra di stato e barra superiore
        now = datetime.now(timezone.utc)
        self.status_utc.setText(f"{now:%H:%M} UTC")
        if hasattr(self, "top_utc"):
            self.top_utc.setText(f"{now:%H:%M:%S}")
        if hasattr(self, "feed_sub_label"):
            self.feed_sub_label.setText(
                f"<b>Live</b> · {len(filtered)} spot in elenco")

def main():
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    if "--smoke-test" in sys.argv:
        # Test automatico del pacchetto (usato da check.sh e da GitHub Actions):
        # costruisce la finestra e chiude dopo qualche secondo senza UI.
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            # Senza display il plugin offscreen non deve tentare GLX (su alcune
            # build fallisce con "Could not initialize GLX").
            os.environ.pop("DISPLAY", None)
            os.environ.pop("WAYLAND_DISPLAY", None)
        os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
        os.environ.setdefault(
            "QTWEBENGINE_CHROMIUM_FLAGS",
            "--disable-gpu --no-sandbox --in-process-gpu")
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setWindowIcon(QIcon(APP_ICON))
    app.setOrganizationName("DXClusterMap")
    app.setApplicationName("DXClusterMap")
    if sys.platform.startswith("linux"):
        # associa la finestra al file .desktop (icona corretta in Wayland/GNOME)
        app.setDesktopFileName("io.github.iz0fiu.DXClusterMap")
    app.setQuitOnLastWindowClosed(True)

    instance_lock = None
    if "--smoke-test" not in sys.argv:
        instance_lock = _acquire_instance_lock()
        if instance_lock is None:
            QMessageBox.information(
                None, "DX Cluster Map",
                "DX Cluster Map è già in esecuzione.\n"
                "Usa la finestra già aperta o l'icona nel tray.")
            return

    win = MainWindow()
    app.aboutToQuit.connect(win._shutdown)
    win.show()

    # Controllo nuove release dopo l'avvio (saltato nei test automatici)
    if ("--smoke-test" not in sys.argv
            and QSettings().value("updates/check", True, type=bool)):
        QTimer.singleShot(2500, win.update_checker.start)

    if "--smoke-test" in sys.argv:
        def _smoke_ok():
            # Se la voce neurale è inclusa nel pacchetto, verifica anche che
            # il modello si carichi e produca un WAV (senza riprodurlo).
            try:
                import piper_voice
                if piper_voice.available():
                    import tempfile
                    voice_wav = os.path.join(
                        tempfile.gettempdir(), "dxcm_voice_smoke.wav")
                    if not piper_voice.get_engine().synthesize(
                            "Prova della voce", voice_wav):
                        print("SMOKE VOCE FALLITA", flush=True)
                        app.exit(1)
                        return
                    os.unlink(voice_wav)
                    print("SMOKE VOCE OK", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"SMOKE VOCE FALLITA: {exc}", flush=True)
                app.exit(1)
                return
            print("SMOKE OK", flush=True)
            app.quit()
        QTimer.singleShot(8000, _smoke_ok)
        sys.exit(app.exec())

    timer = QTimer()
    timer.start(200)
    timer.timeout.connect(lambda: None)

    sys.exit(app.exec())

if __name__ == "__main__":
    main()
