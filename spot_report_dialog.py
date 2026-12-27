"""Dialogo "Invia spot…": anteprima e conferma dell'invio manuale al cluster.

Nessun invio automatico: il comando viene mostrato prima, l'utente conferma
esplicitamente e il risultato del nodo viene riportato così com'è.
"""
import html

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLabel, QLineEdit,
    QMessageBox, QVBoxLayout,
)

from cluster_client import (
    MAX_SPOT_COMMENT, get_cluster_config, validate_spot_input,
)
from map_view import valid_call

DEFAULT_FREQ_KHZ = 14074.0


class ReportSpotDialog(QDialog):
    """Compila, mostra l'anteprima e invia (dopo conferma) uno spot manuale."""

    def __init__(self, request_send, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Invia spot al cluster")
        self.setMinimumWidth(520)
        self._request_send = request_send
        # Sovrascrivibile nei test per evitare il popup modale.
        self.confirm_fn = self._ask_confirm
        self._result = None
        self._build_ui()
        self._refresh()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.call_edit = QLineEdit()
        self.call_edit.setMaxLength(16)
        self.call_edit.setPlaceholderText("es. IK1XYZ")
        self.call_edit.setToolTip(
            "Nominativo della stazione da segnalare (non può essere il tuo)")
        form.addRow("Nominativo DX:", self.call_edit)

        self.freq_spin = QDoubleSpinBox()
        self.freq_spin.setDecimals(1)
        self.freq_spin.setRange(1.0, 1300000.0)
        self.freq_spin.setSingleStep(0.5)
        self.freq_spin.setValue(DEFAULT_FREQ_KHZ)
        self.freq_spin.setSuffix(" kHz")
        self.freq_spin.setGroupSeparatorShown(False)
        self.freq_spin.setToolTip(
            "Frequenza in kHz (es. 14074.0). Per le decodifiche WSJT-X viene "
            "proposto il dial della radio, non dial + offset audio.")
        form.addRow("Frequenza:", self.freq_spin)

        self.comment_edit = QLineEdit()
        self.comment_edit.setMaxLength(MAX_SPOT_COMMENT)
        self.comment_edit.setPlaceholderText("es. FT8 -10 dB (facoltativo)")
        self.comment_edit.setToolTip(
            f"Commento facoltativo, solo ASCII, massimo {MAX_SPOT_COMMENT} "
            "caratteri")
        form.addRow("Commento:", self.comment_edit)
        layout.addLayout(form)

        self.info_label = QLabel("")
        self.info_label.setWordWrap(True)
        self.info_label.setStyleSheet("color: #8d9099; font-size: 11px;")
        layout.addWidget(self.info_label)

        caption = QLabel("Comando che verrà inviato:")
        caption.setStyleSheet("color: #8d9099; font-size: 11px;")
        layout.addWidget(caption)
        self.preview_label = QLabel("")
        self.preview_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.preview_label.setWordWrap(True)
        self.preview_label.setStyleSheet(
            "font-family: monospace; padding: 6px; border-radius: 4px; "
            "background: rgba(128, 128, 128, 0.18);")
        layout.addWidget(self.preview_label)

        self.validation_label = QLabel("")
        self.validation_label.setWordWrap(True)
        layout.addWidget(self.validation_label)

        self.result_label = QLabel("")
        self.result_label.setWordWrap(True)
        self.result_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.result_label)

        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.send_btn = self.button_box.addButton(
            "Invia spot…", QDialogButtonBox.ButtonRole.AcceptRole)
        self.send_btn.setDefault(True)
        self.send_btn.clicked.connect(self._confirm_and_send)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

        self.call_edit.textChanged.connect(self._on_field_changed)
        self.freq_spin.valueChanged.connect(self._on_field_changed)
        self.comment_edit.textChanged.connect(self._on_field_changed)

    # --- precompilazione ---
    def set_prefill(self, call: str = "", freq_khz=None, comment: str = ""):
        for widget in (self.call_edit, self.freq_spin, self.comment_edit):
            widget.blockSignals(True)
        self.call_edit.setText(str(call or "").strip().upper())
        try:
            freq = float(freq_khz)
        except (TypeError, ValueError):
            freq = DEFAULT_FREQ_KHZ
        if not (self.freq_spin.minimum() <= freq <= self.freq_spin.maximum()):
            freq = DEFAULT_FREQ_KHZ
        self.freq_spin.setValue(freq)
        self.comment_edit.setText(str(comment or "")[:MAX_SPOT_COMMENT])
        for widget in (self.call_edit, self.freq_spin, self.comment_edit):
            widget.blockSignals(False)
        self._result = None
        self.result_label.clear()
        self.result_label.setStyleSheet("")
        self.send_btn.setText("Invia spot…")
        self._refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh()  # rilegge le impostazioni (invio attivo, nodo, call)

    def _on_field_changed(self, *_args):
        self._refresh()

    # --- stato ---
    def _validate(self):
        cfg = get_cluster_config()
        ok, msg, data = validate_spot_input(
            self.call_edit.text(), self.freq_spin.value(),
            self.comment_edit.text(), (cfg["callsign"],))
        if ok and not valid_call(cfg["callsign"]):
            return False, ("Nominativo per il cluster mancante o non valido: "
                           "impostalo in Impostazioni → Cluster o Stazione."), data, cfg
        return ok, msg, data, cfg

    def _refresh(self, *_args):
        ok, msg, data, cfg = self._validate()
        if data:
            command = data[3]
        else:
            call = self.call_edit.text().strip().upper() or "<nominativo>"
            comment = self.comment_edit.text().strip()
            command = f"DX {self.freq_spin.value():.1f} {call}"
            if comment:
                command += f" {comment}"
        self.preview_label.setText(command)

        target = (f"Nodo: {cfg['host']}:{cfg['port']} — nominativo "
                  f"{cfg['callsign'] or 'non impostato'}")
        if not cfg["send_enabled"]:
            self.info_label.setText(
                "Invio spot disattivato. Attivalo in Impostazioni → Cluster "
                "(serve il nominativo e la casella \"Abilita invio spot\").")
            self.info_label.setStyleSheet("color: #d9a441; font-size: 11px;")
            self.validation_label.setText("")
            self.send_btn.setEnabled(False)
            return

        self.info_label.setStyleSheet("color: #8d9099; font-size: 11px;")
        self.info_label.setText(
            f"{target}. Nulla parte senza la tua conferma; il limite è di "
            "uno spot ogni 10 s e niente doppioni ravvicinati.")
        if ok:
            self.validation_label.setText("Pronto per l'invio.")
            self.validation_label.setStyleSheet(
                "color: #2e9e8b; font-size: 11px;")
        else:
            self.validation_label.setText(f"⚠ {msg}")
            self.validation_label.setStyleSheet(
                "color: #d9a441; font-size: 11px;")
        self.send_btn.setEnabled(bool(ok))

    # --- conferma e invio ---
    def _ask_confirm(self, command: str, cfg: dict) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Conferma invio spot")
        box.setText("Inviare questo spot al cluster?")
        box.setInformativeText(
            f"<b>Comando:</b><br><code>{html.escape(command)}</code><br><br>"
            f"Nodo: {html.escape(str(cfg['host']))}:{cfg['port']} come "
            f"{html.escape(str(cfg['callsign']))}<br>"
            "Lo spot sarà visibile pubblicamente sul cluster e inoltrato "
            "agli altri nodi.")
        send = box.addButton("Invia", QMessageBox.ButtonRole.YesRole)
        box.addButton("Annulla", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is send

    def _confirm_and_send(self):
        ok, _msg, data, cfg = self._validate()
        if not ok or not cfg["send_enabled"]:
            self._refresh()
            return
        call, freq, comment, command = data
        if not self.confirm_fn(command, cfg):
            self.result_label.setStyleSheet("color: #8d9099;")
            self.result_label.setText("Invio annullato: nessuno spot è stato spedito.")
            return
        self.send_btn.setEnabled(False)
        self.result_label.setStyleSheet("color: #8d9099;")
        self.result_label.setText(
            "Invio in corso: attendo la conferma del nodo…")
        self._request_send(call, freq, comment)

    def handle_result(self, result: dict):
        """Mostra l'esito ricevuto dal client cluster."""
        self._result = result
        ok = bool(result.get("ok"))
        uncertain = bool(result.get("uncertain"))
        message = result.get("message") or (
            "Spot inviato." if ok else "Invio non riuscito.")
        if ok:
            self.result_label.setStyleSheet(
                "color: #2e9e8b; font-weight: bold;")
            self.result_label.setText(f"✓ {message}")
            self.send_btn.setText("Invia un altro spot")
        elif uncertain:
            self.result_label.setStyleSheet(
                "color: #d9a441; font-weight: bold;")
            self.result_label.setText(f"⚠ {message}")
            self.send_btn.setText("Invia spot…")
        else:
            self.result_label.setStyleSheet(
                "color: #d9534f; font-weight: bold;")
            self.result_label.setText(f"✗ {message}")
            self.send_btn.setText("Invia spot…")
        # Riabilita il pulsante solo se i campi sono ancora validi.
        self._refresh()

    def last_result(self):
        return self._result
