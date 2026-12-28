from datetime import datetime, timezone

from PySide6.QtCore import QRectF, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QMenu, QStyle,
                               QStyledItemDelegate, QTableWidget,
                               QTableWidgetItem)

from adif_log import NEW_BAND, NEW_CALL, NEW_COUNTRY, WORKED
from models import spot_matches_alert

CARD_ROW_HEIGHT = 92
SEP_ROW_HEIGHT = 26


def _age_text(spot) -> str:
    """Età dello spot in forma breve (es. 'ora', '3 min fa')."""
    ts = getattr(spot, "timestamp", None)
    if ts is None:
        return "—"
    try:
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        delta = (datetime.now(timezone.utc) - ts).total_seconds()
    except Exception:  # noqa: BLE001
        return "—"
    if delta < 60:
        return "ora"
    mins = int(delta // 60)
    if mins < 60:
        return f"{mins} min fa"
    return f"{mins // 60} h fa"


class _SpotCardDelegate(QStyledItemDelegate):
    """Disegna ogni riga della tabella come una card in stile dashboard."""

    def __init__(self, table):
        super().__init__(table)
        self.table = table

    def sizeHint(self, option, index):
        spot = self.table._spot_at_row(index.row())
        return QSize(option.rect.width(), CARD_ROW_HEIGHT if spot else SEP_ROW_HEIGHT)

    def paint(self, painter, option, index):
        spot = self.table._spot_at_row(index.row())
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        if spot is None:
            self._paint_separator(painter, option, index)
            painter.restore()
            return
        self._paint_card(painter, option, index, spot)
        painter.restore()

    def _construct_rect(self, option):
        return QRectF(option.rect).adjusted(6, 4, -6, -4)

    def _paint_separator(self, painter, option, index):
        r = QRectF(option.rect).adjusted(8, 4, -8, -4)
        dark = option.palette.window().color().lightness() < 128
        bg = QColor("#5a1c24") if dark else QColor("#b22222")
        painter.setPen(Qt.NoPen)
        painter.setBrush(bg)
        painter.drawRoundedRect(r, 7, 7)
        text = index.siblingAtColumn(0).data() or "—"
        painter.setPen(QColor("#ffffff"))
        f = QFont(painter.font())
        f.setPixelSize(10)
        f.setBold(True)
        painter.setFont(f)
        painter.drawText(r, Qt.AlignCenter, str(text))

    def _paint_card(self, painter, option, index, spot):
        dark = option.palette.window().color().lightness() < 128
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        is_alert = spot_matches_alert(spot, self.table._alert_entries)
        is_calling = bool(getattr(spot, "calling_me", False))
        log_status = None
        if self.table._adif is not None:
            log_status = self.table._adif.status_for(
                spot.dx_call, spot.band, getattr(spot, "country", None))
        worked = log_status == WORKED
        band_color = QColor(spot.color)

        r = self._construct_rect(option)
        # sfondo card
        if dark:
            if selected:
                bg1, bg2 = QColor("#16324f"), QColor("#0e2239")
            else:
                bg1, bg2 = QColor("#0f2238"), QColor("#0b192a")
            border = QColor("#2a5277") if not selected else QColor("#35c8ff")
            if is_alert:
                border = QColor("#d99a2b")
                bg1, bg2 = QColor("#2b2416"), QColor("#181a22")
            elif is_calling:
                border = QColor("#39e6a4")
            text_main = QColor("#e8f3ff") if not worked else QColor("#7b8fa5")
            text_muted = QColor("#7e96b0")
            text_soft = QColor("#849db5")
            text_comment = QColor("#9bb3cc") if not worked else QColor("#61758c")
            badge_bg = QColor(13, 29, 48, 210)
        else:
            bg1, bg2 = QColor("#ffffff"), QColor("#f3f6fa")
            selected_bg = QColor("#e6f4ff")
            if selected:
                bg1, bg2 = selected_bg, selected_bg
            border = QColor("#35a9df") if selected else QColor("#d3dae3")
            if is_alert:
                border = QColor("#e0a020")
            elif is_calling:
                border = QColor("#22a76f")
            text_main = QColor("#14202e") if not worked else QColor("#8a96a5")
            text_muted = QColor("#607085")
            text_soft = QColor("#8a96a5")
            text_comment = QColor("#405166") if not worked else QColor("#8a96a5")
            badge_bg = QColor("#ffffff")

        path_rect = r.adjusted(0.5, 0.5, -0.5, -0.5)
        grad = QLinearGradient(r.topLeft(), r.bottomRight())
        grad.setColorAt(0, bg1)
        grad.setColorAt(1, bg2)
        painter.setPen(QPen(border, 1.2 if selected or is_alert else 1.0))
        painter.setBrush(grad)
        painter.drawRoundedRect(path_rect, 12, 12)

        # barra colore banda a sinistra
        painter.setPen(Qt.NoPen)
        painter.setBrush(band_color)
        bar = QRectF(r.x() + 1.5, r.y() + 9, 3.2, r.height() - 18)
        painter.drawRoundedRect(bar, 1.6, 1.6)

        x0 = r.x() + 14
        xr = r.right() - 12
        top_y = r.y() + 9

        # --- riga 1: frequenza + badge modo + età ---
        f_freq = QFont(painter.font())
        f_freq.setPixelSize(15)
        f_freq.setBold(True)
        painter.setFont(f_freq)
        painter.setPen(text_main)
        freq_txt = f"{spot.freq_khz:.1f}"
        fm_freq = QFontMetrics(f_freq)
        painter.drawText(QRectF(x0, top_y, fm_freq.horizontalAdvance(freq_txt) + 2, 18),
                         Qt.AlignLeft | Qt.AlignVCenter, freq_txt)
        x = x0 + fm_freq.horizontalAdvance(freq_txt) + 4

        f_small = QFont(painter.font())
        f_small.setPixelSize(9)
        f_small.setBold(False)
        painter.setFont(f_small)
        painter.setPen(text_muted)
        painter.drawText(QRectF(x, top_y + 2, 26, 16),
                         Qt.AlignLeft | Qt.AlignVCenter, "kHz")
        x += 28

        mode_cat = getattr(spot, "mode_category", "")
        if mode_cat == "CW":
            mcol = QColor("#39e6a4")
        elif mode_cat == "PHONE":
            mcol = QColor("#ffb547")
        elif mode_cat == "DIGITAL":
            mcol = QColor("#b18cff")
        else:
            mcol = QColor("#35c8ff")
        mode_txt = (spot.mode or "?").upper()
        f_mode = QFont(painter.font())
        f_mode.setPixelSize(8)
        f_mode.setBold(True)
        painter.setFont(f_mode)
        fm_mode = QFontMetrics(f_mode)
        mw = fm_mode.horizontalAdvance(mode_txt) + 12
        mb = QRectF(x, top_y + 1, mw, 16)
        fill = QColor(mcol)
        fill.setAlpha(34)
        painter.setPen(QPen(QColor(mcol.red(), mcol.green(), mcol.blue(), 95), 1))
        painter.setBrush(fill)
        painter.drawRoundedRect(mb, 5, 5)
        painter.setPen(mcol)
        painter.drawText(mb, Qt.AlignCenter, mode_txt)

        # età a destra
        f_age = QFont(painter.font())
        f_age.setPixelSize(9)
        f_age.setBold(False)
        painter.setFont(f_age)
        painter.setPen(text_soft)
        age_txt = _age_text(spot)
        painter.drawText(QRectF(r.x() + 60, top_y + 1, xr - (r.x() + 60), 16),
                         Qt.AlignRight | Qt.AlignVCenter, age_txt)

        # --- riga 2: nominativo + paese + badge log ---
        y2 = top_y + 24
        call_txt = spot.dx_call
        if is_alert:
            call_txt = "★ " + call_txt
        elif is_calling:
            call_txt = "📞 " + call_txt
        f_call = QFont(painter.font())
        f_call.setPixelSize(14)
        f_call.setBold(True)
        painter.setFont(f_call)
        fm_call = QFontMetrics(f_call)
        painter.setPen(QColor("#ffd28a") if is_alert else (QColor("#a7f3d0") if is_calling else text_main))
        call_w = fm_call.horizontalAdvance(call_txt)
        painter.drawText(QRectF(x0, y2, call_w + 2, 18),
                         Qt.AlignLeft | Qt.AlignVCenter, call_txt)
        x = x0 + call_w + 8

        # badge worked-before a destra
        log_label = index.siblingAtColumn(2).data() or ""
        if log_label:
            lcol = LOG_STYLE.get(log_status, ("", QColor("#39e6a4")))[1]
            f_badge = QFont(painter.font())
            f_badge.setPixelSize(8)
            f_badge.setBold(True)
            painter.setFont(f_badge)
            fm_b = QFontMetrics(f_badge)
            bw = fm_b.horizontalAdvance(str(log_label)) + 12
            bb = QRectF(xr - bw, y2 + 1, bw, 16)
            fill = QColor(lcol)
            fill.setAlpha(32)
            painter.setPen(QPen(QColor(lcol.red(), lcol.green(), lcol.blue(), 95), 1))
            painter.setBrush(fill)
            painter.drawRoundedRect(bb, 5, 5)
            painter.setPen(lcol)
            painter.drawText(bb, Qt.AlignCenter, str(log_label))
            xr_text_limit = bb.x() - 8
        else:
            xr_text_limit = xr

        # paese accanto al nominativo
        country_txt = spot.country or ""
        if country_txt:
            f_country = QFont(painter.font())
            f_country.setPixelSize(10)
            f_country.setBold(False)
            painter.setFont(f_country)
            painter.setPen(text_muted)
            avail = max(0, xr_text_limit - x)
            elided = QFontMetrics(f_country).elidedText(
                country_txt, Qt.ElideRight, int(avail))
            if elided:
                painter.drawText(QRectF(x, y2 + 1, avail, 17),
                                 Qt.AlignLeft | Qt.AlignVCenter, elided)

        # --- riga 3: banda, spotter, commento ---
        y3 = y2 + 23
        band_txt = spot.band
        f_band = QFont(painter.font())
        f_band.setPixelSize(8)
        f_band.setBold(True)
        painter.setFont(f_band)
        fm_band = QFontMetrics(f_band)
        bwid = fm_band.horizontalAdvance(band_txt) + 11
        b_rect = QRectF(x0, y3 + 1, bwid, 15)
        fill = QColor(band_color)
        if dark:
            painter.setPen(Qt.NoPen)
            painter.setBrush(fill)
            painter.setPen(QColor("#041322"))
        else:
            fill.setAlpha(45)
            painter.setPen(QPen(band_color, 1))
            painter.setBrush(fill)
            painter.setPen(band_color)
        painter.drawRoundedRect(b_rect, 4, 4)
        painter.setPen(QColor("#041322") if dark else band_color)
        painter.drawText(b_rect, Qt.AlignCenter, band_txt)
        x = x0 + bwid + 8

        meta_parts = []
        if spot.spotter:
            meta_parts.append(f"de {spot.spotter}")
        if not spot.has_coords:
            meta_parts.append("⚠ senza posizione")
        meta_txt = "  ·  ".join(meta_parts)
        f_meta = QFont(painter.font())
        f_meta.setPixelSize(9)
        f_meta.setBold(False)
        painter.setFont(f_meta)
        fm_meta = QFontMetrics(f_meta)
        if meta_txt:
            mw = min(fm_meta.horizontalAdvance(meta_txt), max(40, int(r.right() - 12 - x - 90)))
            elided_meta = fm_meta.elidedText(meta_txt, Qt.ElideRight, int(mw))
            painter.setPen(text_muted)
            painter.drawText(QRectF(x, y3 + 1, mw, 16),
                             Qt.AlignLeft | Qt.AlignVCenter, elided_meta)
            x += fm_meta.horizontalAdvance(elided_meta) + 8

        comment = (spot.comment or "").strip()
        if comment:
            f_com = QFont(painter.font())
            f_com.setPixelSize(9)
            painter.setFont(f_com)
            painter.setPen(text_comment)
            avail = max(0, xr - x)
            if avail > 20:
                elided_com = QFontMetrics(f_com).elidedText(
                    comment, Qt.ElideRight, int(avail))
                painter.drawText(QRectF(x, y3 + 1, avail, 16),
                                 Qt.AlignLeft | Qt.AlignVCenter, elided_com)

COLUMNS = ["Ora", "DX", "Log", "Banda", "Freq", "Modo", "Spotter", "Commento"]

# Etichette e colori della colonna "Log" (worked-before)
LOG_STYLE = {
    NEW_COUNTRY: ("NUOVO", QColor("#ffb02e")),
    NEW_BAND: ("BANDA", QColor("#5fd38d")),
    NEW_CALL: ("", QColor("#6aa9ff")),
    WORKED: ("B4", QColor("#777a82")),
}
LOG_TIP = {
    NEW_COUNTRY: "Nuova entità DXCC: non risulta mai lavorata",
    NEW_BAND: "Entità già lavorata, ma non su questa banda",
    NEW_CALL: "Nominativo mai lavorato (entità e banda già a log)",
    WORKED: "Già a log su questa banda (B4)",
}


class SpotList(QTableWidget):
    spot_selected = Signal(object)
    spot_activated = Signal(object)
    spot_hide_requested = Signal(object)
    spot_search_requested = Signal(str)
    spot_report_requested = Signal(object)

    def __init__(self):
        super().__init__(0, len(COLUMNS))
        self.setHorizontalHeaderLabels(COLUMNS)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.verticalHeader().setVisible(False)
        self.setAlternatingRowColors(False)
        self.setShowGrid(False)
        self.setSortingEnabled(False)
        self.setFrameShape(QTableWidget.Shape.NoFrame)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setItemDelegate(_SpotCardDelegate(self))

        header = self.horizontalHeader()
        # Colonne ridimensionabili trascinando il bordo: larghezze libere per
        # le colonne dati, l'ultima (Commento) assorbe lo spazio restante.
        # Niente stretch sull'ultima sezione in modalità Interactive: durante
        # il trascinamento creava salti e impediva di allargare le colonne.
        header.setMinimumSectionSize(36)
        for col in range(len(COLUMNS) - 1):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(len(COLUMNS) - 1,
                                    QHeaderView.ResizeMode.Stretch)
        header.setStretchLastSection(False)
        header.hide()  # la lista è disegnata a card dal delegate
        # Una sola colonna visibile (larga quanto il pannello): le altre
        # restano nel modello per i dati/test ma non occupano spazio.
        for col in range(1, len(COLUMNS)):
            self.setColumnHidden(col, True)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        default_widths = [60, 100, 64, 60, 80, 60, 80]
        saved_widths = []
        try:
            saved_widths = QSettings().value(
                "ui/spot_column_widths", [], type=list) or []
        except Exception:  # noqa: BLE001
            saved_widths = []
        for col, width in enumerate(default_widths):
            if col < len(saved_widths):
                try:
                    width = max(36, int(saved_widths[col]))
                except (TypeError, ValueError):
                    pass
            self.setColumnWidth(col, width)
        self._save_widths_timer = QTimer(self)
        self._save_widths_timer.setSingleShot(True)
        self._save_widths_timer.setInterval(400)
        self._save_widths_timer.timeout.connect(self._save_column_widths)
        header.sectionResized.connect(self._on_section_resized)

        self._spots = []
        self._row_spots = []
        self._separator_rows = []
        self._alert_entries = []
        self._adif = None
        self.cellClicked.connect(self._on_cell_clicked)
        self.cellDoubleClicked.connect(self._on_cell_double_clicked)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context_menu)

    def set_alerts(self, entries):
        """Imposta le voci di alert (prefissi, '@banda') per l'evidenziazione (20)."""
        self._alert_entries = list(entries)

    def set_adif_log(self, adif):
        """Imposta il log ADIF per le verifiche worked-before."""
        self._adif = adif

    def set_spots(self, spots, separators=None):
        """Riempie la tabella; ``separators`` è una lista di (momento, testo).

        Per ogni momento inserisce una riga rossa a tutta larghezza tra gli
        spot più recenti e quelli precedenti (es. al cambio di sorgente:
        sopra le decodifiche WSJT-X, sotto gli spot del cluster). La riga è
        mostrata solo se ci sono spot su entrambi i lati.
        """
        self._spots = list(spots)
        sep_by_index = {}
        spots_list = self._spots
        for when, text in (separators or []):
            if when is None:
                continue
            for idx, s in enumerate(spots_list):
                if s.timestamp is not None and s.timestamp < when:
                    if 0 < idx < len(spots_list) and idx not in sep_by_index:
                        sep_by_index[idx] = text or "— cambio sorgente —"
                    break

        self.clearSpans()
        self.setRowCount(0)
        self.setRowCount(len(spots_list) + len(sep_by_index))
        self._row_spots = []
        self._separator_rows = []

        alert_bg = QColor(255, 176, 46, 46)  # ambra trasparente (tema scuro)
        dim = QColor("#777a82")

        dx_font = QFont("Monospace")
        dx_font.setBold(True)

        row = 0
        for spot_index, s in enumerate(spots_list):
            if spot_index in sep_by_index:
                self._add_separator_row(row, sep_by_index[spot_index])
                row += 1
            ora = s.timestamp.strftime("%H:%M") if s.timestamp else "—"
            freq = f"{s.freq_khz:.1f}"
            comment = (s.comment or "")[:120]
            if not s.has_coords:
                comment = "⚠ nessuna posizione — " + comment

            is_alert = spot_matches_alert(s, self._alert_entries)
            is_calling = bool(getattr(s, "calling_me", False))
            prefix = "📞 " if is_calling else ("⭐ " if is_alert else "")
            dx_text = prefix + s.dx_call

            log_status = None
            if self._adif is not None:
                log_status = self._adif.status_for(
                    s.dx_call, s.band, getattr(s, "country", None))
            log_label, log_color = LOG_STYLE.get(log_status, ("", None))

            values = [ora, dx_text, log_label, s.band, freq, s.mode,
                      s.spotter, comment]

            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                if col == 1:
                    item.setForeground(QColor("#ffb02e"))
                    item.setFont(dx_font)
                if col == 2:
                    if log_color:
                        item.setForeground(log_color)
                        f = QFont()
                        f.setBold(True)
                        item.setFont(f)
                    tip = LOG_TIP.get(log_status)
                    if tip:
                        item.setToolTip(tip)
                if col == 3:
                    item.setForeground(QColor(s.color))
                    f = QFont()
                    f.setBold(True)
                    item.setFont(f)
                    item.setText("● " + s.band)
                if not s.has_coords:
                    item.setForeground(dim)

                if is_alert or is_calling:
                    item.setBackground(alert_bg)
                    f = QFont()
                    f.setBold(True)
                    item.setFont(f)
                elif log_status == WORKED:
                    # B4: riga attenuata, ma la banda resta riconoscibile
                    if col != 3:
                        item.setForeground(dim)

                self.setItem(row, col, item)

            # Paese dello spotter come tooltip (21)
            sc = getattr(s, "spotter_country", None)
            if sc:
                flag = getattr(s, "spotter_flag", None) or ""
                tip = f"{s.spotter} — {sc}".strip()
                if flag:
                    tip = f"{flag} {tip}"
                self.item(row, 6).setToolTip(tip)

            # Card a tutta larghezza: la colonna 0 occupa l'intero pannello,
            # mentre i dati restano nelle colonne originali (test/API).
            self.setRowHeight(row, CARD_ROW_HEIGHT)
            self._row_spots.append(s)
            row += 1

    def _add_separator_row(self, row, text):
        """Riga rossa a tutta larghezza che separa due blocchi di spot."""
        item = QTableWidgetItem(text)
        item.setTextAlignment(Qt.AlignCenter)
        item.setForeground(QColor("#ffffff"))
        item.setBackground(QColor("#b22222"))
        f = QFont()
        f.setBold(True)
        item.setFont(f)
        # Non selezionabile: un clic sulla riga non deve scegliere uno spot.
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        item.setToolTip("Separatore: gli spot sotto questa riga sono del blocco precedente")
        self.setItem(row, 0, item)
        self.setRowHeight(row, SEP_ROW_HEIGHT)
        self._row_spots.append(None)
        self._separator_rows.append(row)

    def _on_section_resized(self, _logical_index, _old_size, _new_size):
        # Salvataggio differito: durante il trascinamento l'evento arriva di
        # continuo e non deve rallentarlo scrivendo su disco a ogni pixel.
        self._save_widths_timer.start()

    def _save_column_widths(self):
        widths = [self.columnWidth(col) for col in range(len(COLUMNS) - 1)]
        try:
            QSettings().setValue("ui/spot_column_widths", widths)
        except Exception:  # noqa: BLE001
            pass

    def _spot_at_row(self, row):
        if 0 <= row < len(self._row_spots):
            return self._row_spots[row]
        return None

    def select_spot(self, spot):
        """Evidenzia la card dello spot (anche se scelto da mappa o altrove)."""
        if spot is None:
            return
        row = -1
        for idx, s in enumerate(self._row_spots):
            if s is spot or (s is not None and s.id == getattr(spot, "id", None)):
                row = idx
                break
        if row < 0:
            return
        self.blockSignals(True)
        try:
            self.clearSelection()
            self.selectRow(row)
            self.setCurrentCell(row, 0)
            item = self.item(row, 0)
            if item is not None:
                self.scrollToItem(item, QAbstractItemView.ScrollHint.EnsureVisible)
        finally:
            self.blockSignals(False)
        self.viewport().update()

    def _on_cell_clicked(self, row, _col):
        spot = self._spot_at_row(row)
        if spot is not None:
            self.spot_selected.emit(spot)

    def _on_cell_double_clicked(self, row, _col):
        spot = self._spot_at_row(row)
        if spot is not None:
            self.spot_activated.emit(spot)

    def _on_context_menu(self, pos):
        """Menu contestuale su uno spot: nascondi nominativo o cerca."""
        row = self.rowAt(pos.y())
        spot = self._spot_at_row(row)
        if spot is None:
            return
        menu = QMenu(self)
        act_report = menu.addAction(f"📡 Invia spot per {spot.dx_call}…")
        act_report.triggered.connect(
            lambda _checked=False, s=spot: self.spot_report_requested.emit(s))
        menu.addSeparator()
        act_hide = menu.addAction(
            f"🚫 Nascondi nominativo {spot.dx_call}")
        act_hide.triggered.connect(
            lambda _checked=False, s=spot: self.spot_hide_requested.emit(s))
        act_search = menu.addAction(f"🔎 Cerca {spot.dx_call}")
        act_search.triggered.connect(
            lambda _checked=False, c=spot.dx_call:
            self.spot_search_requested.emit(c))
        menu.exec(self.viewport().mapToGlobal(pos))
