import logging
import re
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QVBoxLayout,
                               QWidget)

from solar_dialog import SolarDetailsDialog
from solar_provider import SolarProvider

log = logging.getLogger(__name__)


class _FetchDone(QObject):
    """Ponte thread→GUI: il fetch avviene in background, l'aggiornamento no."""
    done = Signal(object)


class SolarDashboard(QWidget):
    """Pannello compatto con i principali indici di propagazione.

    I dati arrivano dal feed XML di HamQSL (N0NBH), lo stesso del widget
    solar101vhf, ma qui vengono mostrati come valori testuali: niente
    immagine, quindi il pannello si adatta da solo alla larghezza del dock.
    """

    # (etichetta, campo di SolarData) — i valori principali
    METRICS = (
        ("SFI", "sfi"),
        ("A", "a_index"),
        ("K", "k_index"),
        ("SSN", "sunspots"),
    )

    def __init__(self):
        super().__init__()
        self._provider = SolarProvider()
        self._bridge = _FetchDone()
        self._bridge.done.connect(self._apply_data)
        self._busy = False
        self._last = None
        self._value_labels = {}
        self._dialog = None

        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Condizioni e indici di propagazione N0NBH — hamqsl.com\n"
                        "Clicca per la scheda completa")

        self.setObjectName("solarWidget")
        self.setMinimumHeight(36)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(11, 3, 11, 3)
        outer.setSpacing(10)

        # Riga compatta per la barra superiore: ☀ SFI 152 · A 5 · K 2 · SSN 26
        title = QLabel("☀ Propagazione")
        title.setObjectName("solarTitle")
        outer.addWidget(title)

        self._value_labels = {}
        self._metric_labels = {}
        for key, attr in self.METRICS:
            box = QWidget()
            h = QHBoxLayout(box)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(4)
            key_label = QLabel(key)
            key_label.setAlignment(Qt.AlignVCenter)
            value_label = QLabel("–")
            value_label.setObjectName("solarVal")
            value_label.setAlignment(Qt.AlignVCenter)
            h.addWidget(key_label)
            h.addWidget(value_label)
            outer.addWidget(box)
            self._value_labels[attr] = value_label
            self._metric_labels[attr] = key_label

        self.updated_label = QLabel("")
        self.updated_label.hide()
        outer.addWidget(self.updated_label)
        self.detail_label = QLabel("In attesa dei dati…")
        self.detail_label.hide()
        outer.addWidget(self.detail_label)

    # ---------- Aggiornamento dati ----------
    def refresh(self):
        """Avvia il download in background (una richiesta alla volta)."""
        if self._busy:
            return
        self._busy = True
        threading.Thread(target=self._fetch, name="solar-fetch",
                         daemon=True).start()

    def _fetch(self):
        try:
            data = self._provider.fetch()
        except Exception:
            log.exception("Errore imprevisto nei dati solari")
            data = None
        self._bridge.done.emit(data)

    def _apply_data(self, data):
        self._busy = False
        if data is None or not data.ok:
            if self._last is None:
                self.detail_label.setText("Dati di propagazione non disponibili")
            return
        self._last = data
        for attr, label in self._value_labels.items():
            value = getattr(data, attr, None)
            label.setText("–" if value is None else str(value))
        self.updated_label.setText(_format_updated(data.updated))
        parts = []
        if data.xray:
            parts.append(f"Raggi X {data.xray}")
        if data.solarwind:
            parts.append(f"Vento {data.solarwind} km/s")
        if data.geomag_field:
            parts.append(f"Geo {data.geomag_field}")
        self.detail_label.setText("  ·  ".join(parts))
        tip = "Condizioni e indici di propagazione N0NBH — hamqsl.com\n"
        if parts:
            tip += "  ·  ".join(parts) + "\n"
        if self.updated_label.text():
            tip += self.updated_label.text() + "\n"
        tip += "Clicca per la scheda completa"
        self.setToolTip(tip)

        if self._dialog is not None:
            self._dialog.set_data(data)

    # ---------- Interazione ----------
    def _open_details(self):
        if self._dialog is None:
            self._dialog = SolarDetailsDialog(self._last, self.window())
        else:
            self._dialog.set_data(self._last)
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._open_details()
        super().mouseReleaseEvent(event)


def _format_updated(raw: str) -> str:
    """' 22 Nov 2026 2103 GMT' -> 'agg. 21:03 UTC' (indipendente dalla lingua)."""
    raw = (raw or "").strip()
    match = re.search(r"\b(\d{2})(\d{2})\s+GMT\b", raw)
    if match:
        return f"agg. {match.group(1)}:{match.group(2)} UTC"
    return raw
