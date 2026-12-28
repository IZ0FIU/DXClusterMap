"""Tema grafico dell'applicazione (stile dashboard blu notte / ciano).

Il dizionario dei colori è usato anche dai widget con disegno personalizzato
(lista spot a card) per restare coerente con il foglio di stile Qt.
"""

COLORS = {
    "bg": "#07111f",
    "bg_dark": "#050e19",
    "panel": "#0a1727",
    "panel_2": "#0d1d30",
    "panel_3": "#10243a",
    "line": "rgba(115,190,255,0.13)",
    "line_2": "rgba(115,190,255,0.22)",
    "text": "#e8f3ff",
    "muted": "#7e96b0",
    "muted_2": "#536b84",
    "cyan": "#35c8ff",
    "blue": "#2f8cff",
    "green": "#39e6a4",
    "amber": "#ffb547",
    "red": "#ff647c",
    "violet": "#b18cff",
}

DARK_QSS = """
/* ===== BASE ===== */
QMainWindow, QDialog { background: #07111f; color: #e8f3ff; }
QWidget { color: #e8f3ff; }
QToolTip {
    background: #0c1c2e; color: #e8f3ff; border: 1px solid #2b5273;
    border-radius: 5px; padding: 4px 6px;
}

/* ===== MENU ===== */
QMenuBar {
    background: #06101d; color: #8fa7bf; padding: 3px 8px;
    border-bottom: 1px solid rgba(115,190,255,0.10);
}
#menuClock { background: transparent; border-left: 1px solid rgba(115,190,255,0.16); }
#menuClock QLabel { background: transparent; }
QMenuBar::item { padding: 5px 9px; border-radius: 6px; background: transparent; }
QMenuBar::item:selected { background: #10243a; color: #e8f3ff; }
QMenu {
    background: #0c1c2e; color: #e8f3ff; border: 1px solid #23425f; padding: 5px;
}
QMenu::item { padding: 6px 24px 6px 12px; border-radius: 6px; }
QMenu::item:selected { background: rgba(53,200,255,0.16); color: #ffffff; }
QMenu::item:disabled { color: #536b84; }
QMenu::separator { height: 1px; background: #1f3a55; margin: 4px 6px; }

/* ===== STATUS BAR ===== */
QStatusBar {
    background: #040b15; color: #7e96b0;
    border-top: 1px solid rgba(115,190,255,0.10);
    min-height: 28px;
}
QStatusBar::item { border: none; }
QStatusBar QLabel { color: #7e96b0; padding: 0 5px; }

/* ===== TOP BAR ===== */
QToolBar#topToolbar {
    background: #06101d; border: none; padding: 0; margin: 0; spacing: 0;
    border-bottom: 1px solid rgba(115,190,255,0.12);
}
#topBar { background: #06101d; border: none; }
#topBar QLabel { background: transparent; }
#brandLogo {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 #1f7bff, stop:0.7 #35d4ff, stop:1 #73f4e1);
    color: #041322; border-radius: 11px; font-size: 21px; font-weight: 800;
}
#brandTitle { font-size: 17px; font-weight: 800; color: #f2f9ff; }
#brandSub { color: #6f89a4; font-size: 9px; font-weight: 600; letter-spacing: 1px; }
#topSearch {
    background: #0b1a2b; border: 1px solid rgba(115,190,255,0.14);
    border-radius: 11px;
}
#topSearch QLineEdit {
    background: transparent; border: none; padding: 4px 4px;
    color: #e8f3ff; font-size: 12px; min-height: 20px;
}
#topSearchIcon { color: #7e96b0; font-size: 13px; }
#topSearchKbd {
    color: #7e96b0; border: 1px solid rgba(115,190,255,0.20);
    border-radius: 5px; padding: 2px 6px; font-size: 9px; background: rgba(255,255,255,0.03);
}
#topUtc { font-size: 18px; font-weight: 800; color: #f2f9ff; letter-spacing: 0.5px; }
#topUtcSub { color: #6f89a4; font-size: 9px; font-weight: 600; letter-spacing: 1px; }
#gearBtn {
    background: #0d1d30; border: 1px solid rgba(115,190,255,0.15);
    border-radius: 10px; color: #a9c1d8; font-size: 16px; padding: 4px;
}
#gearBtn:hover { border-color: #35c8ff; color: #ffffff; background: #10243a; }
#draftTag {
    color: #35c8ff; border: 1px solid rgba(53,200,255,0.35);
    background: rgba(53,200,255,0.08); border-radius: 6px;
    padding: 3px 6px; font-size: 9px; font-weight: 700;
}

/* ===== PANNELLO SOLARE COMPATTO ===== */
#solarWidget {
    background: rgba(13,29,48,0.78); border: 1px solid rgba(115,190,255,0.14);
    border-radius: 10px;
}
#solarWidget QLabel { color: #7e96b0; font-size: 10px; }
#solarWidget QLabel#solarVal { color: #e8f3ff; font-size: 12px; font-weight: 800; }
#solarWidget QLabel#solarTitle { color: #ffb547; font-weight: 700; font-size: 10px; }

/* ===== FILTRI ===== */
QToolBar#filterToolbar {
    background: #081423; border: none; padding: 0; margin: 0; spacing: 0;
    border-bottom: 1px solid rgba(115,190,255,0.10);
}
#filterBar { background: transparent; border: none; }
#fieldLabel {
    color: #6f89a4; font-size: 9px; font-weight: 600;
    letter-spacing: 0.5px; margin-left: 1px;
}
#filterBar QComboBox, #filterBar QLineEdit, #filterBar QToolButton {
    min-height: 24px; max-height: 24px; padding: 0 7px;
    font-size: 11px; border-radius: 7px;
}
#filterBar QToolButton::menu-indicator { image: none; width: 0; }

/* ===== INPUT ===== */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background: #0d1d30; color: #e8f3ff; border: 1px solid #1e3954;
    border-radius: 8px; padding: 4px 8px;
    selection-background-color: #35c8ff; selection-color: #041322;
    min-height: 20px;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
    border-color: #35c8ff;
}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled { color: #536b84; }
QComboBox::drop-down { border: none; width: 18px; }
QComboBox QAbstractItemView {
    background: #0c1c2e; color: #e8f3ff; border: 1px solid #23425f;
    selection-background-color: rgba(53,200,255,0.20);
    selection-color: #ffffff; outline: 0;
}
QCheckBox { color: #c6d8e8; spacing: 7px; }
QCheckBox::indicator {
    width: 14px; height: 14px; border-radius: 4px;
    border: 1px solid #2b4a68; background: #0b1a2b;
}
QCheckBox::indicator:checked { background: #35c8ff; border-color: #35c8ff; }
QCheckBox::indicator:hover { border-color: #35c8ff; }

/* ===== BOTTONI ===== */
QPushButton, QToolButton {
    background: #10243a; color: #dbeaf8; border: 1px solid #21405f;
    border-radius: 8px; padding: 5px 12px;
}
QPushButton:hover, QToolButton:hover { border-color: #35c8ff; background: #15304c; }
QPushButton:pressed, QToolButton:pressed { background: #0d2034; }
QPushButton:disabled, QToolButton:disabled {
    color: #4d6378; border-color: #162c42; background: #0b192a;
}
QPushButton[primary="true"] {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 #ffc65c, stop:1 #ff9f2e);
    color: #201000; border: none; font-weight: 800;
}
QPushButton[primary="true"]:hover { background: #ffce73; }
QPushButton[accent="true"] {
    background: rgba(53,200,255,0.14); color: #bfe9ff;
    border: 1px solid rgba(53,200,255,0.38); font-weight: 700;
}
QPushButton[accent="true"]:hover { background: rgba(53,200,255,0.22); }
#wsjtxBar {
    background: rgba(53,200,255,0.06);
    border: 1px solid rgba(53,200,255,0.18);
    border-radius: 9px;
}
#wsjtxBarLabel { color: #35c8ff; font-size: 9.5px; font-weight: 800; letter-spacing: 0.6px; }

/* ===== DOCK E PANNELLI ===== */
QDockWidget { color: #8fa7bf; font-size: 10px; }
QDockWidget::title {
    background: #06101d; padding: 6px 10px;
    border-bottom: 1px solid rgba(115,190,255,0.10);
}
#dockSpot, #dockDetail { background: #07111f; }
#spotPage, #feedPanel { background: #07111f; }
#feedPanel {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 #0a1828, stop:1 #07111f);
}
#spotRail { background: #050e19; border-right: 1px solid rgba(115,190,255,0.10); }
#railItem {
    background: transparent; border: 1px solid transparent; border-radius: 10px;
}
#railItem:hover { background: rgba(53,200,255,0.07); }
#railItem[active="true"] {
    background: rgba(53,200,255,0.12);
    border: 1px solid rgba(53,200,255,0.22);
}
#railItem QLabel { background: transparent; color: #7e96b0; }
#railIcon { font-size: 17px; }
#railText { font-size: 8.5px; font-weight: 600; }
#railItem[active="true"] QLabel { color: #35c8ff; }

#feedTitle { font-size: 21px; font-weight: 800; color: #f2f9ff; }
#feedSub { color: #7e96b0; font-size: 10px; }
#feedSub b { color: #39e6a4; }
#livePill {
    background: rgba(57,230,164,0.10); color: #39e6a4;
    border: 1px solid rgba(57,230,164,0.28); border-radius: 10px;
    padding: 3px 8px; font-size: 9px; font-weight: 700; letter-spacing: 0.5px;
}
#bandPills { background: transparent; }
QPushButton#bandPill {
    background: rgba(13,29,48,0.75); color: #7e96b0; border: 1px solid #1c3753;
    border-radius: 7px; padding: 4px 8px; font-size: 10px; font-weight: 600;
}
QPushButton#bandPill:hover { color: #e8f3ff; border-color: #2b5273; }
QPushButton#bandPill:checked {
    background: rgba(53,200,255,0.20); color: #bfe9ff;
    border-color: rgba(53,200,255,0.50);
}
QPushButton#modeChip {
    background: transparent; color: #7e96b0; border: 1px solid transparent;
    border-radius: 7px; padding: 4px 9px; font-size: 10px; font-weight: 600;
}
QPushButton#modeChip:hover { color: #e8f3ff; }
QPushButton#modeChip:checked {
    background: rgba(53,200,255,0.13); color: #35c8ff;
    border-color: rgba(53,200,255,0.30);
}
#feedHint { color: #536b84; font-size: 9px; }

/* ===== LISTA SPOT (disegnata dal delegate) ===== */
#spotList {
    background: transparent; border: none; outline: 0;
    gridline-color: transparent; alternate-background-color: transparent;
    selection-background-color: transparent;
}
QTableWidget#spotList::item { border: none; padding: 0; background: transparent; }
QTableWidget#spotList::item:selected { background: transparent; }

/* ===== DETTAGLIO STAZIONE ===== */
#detailPage { background: #081626; }
#detailHeader { color: #6f89a4; font-size: 9px; font-weight: 700; letter-spacing: 1px; }
#closeDetailBtn {
    background: transparent; border: 1px solid transparent; color: #7e96b0;
    font-size: 13px; padding: 2px 6px; border-radius: 7px;
}
#closeDetailBtn:hover { background: rgba(255,255,255,0.06); color: #ffffff; }
#detailCall {
    font-size: 22px; font-weight: 800; color: #f2f9ff;
    font-family: "DejaVu Sans Mono", "Monospace";
}
#detailCountry { color: #7e96b0; font-size: 11px; }
#metricLabel {
    color: #617d99; font-size: 8.5px; font-weight: 700; letter-spacing: 0.5px;
}
#metricValue { color: #e8f3ff; font-size: 11.5px; font-weight: 700; }
#detailComment {
    background: rgba(4,12,23,0.55); border: 1px solid rgba(115,190,255,0.09);
    border-radius: 9px; padding: 7px 9px; color: #a9c1d8; font-size: 11px;
}

/* ===== IMPOSTAZIONI ===== */
QListWidget { background: #061421; border: none; font-size: 12px; outline: 0; }
QListWidget#settingsTabs {
    background: #061421;
    border-bottom: 1px solid rgba(115,190,255,0.10);
    padding: 6px 8px; font-size: 11px;
}
QListWidget#settingsTabs::item {
    padding: 6px 8px; border-radius: 8px; color: #8fa7bf;
    margin: 0 1px;
}
QListWidget#settingsTabs::item:hover {
    background: rgba(53,200,255,0.06); color: #e8f3ff;
}
QListWidget#settingsTabs::item:selected {
    background: rgba(53,200,255,0.14); color: #35c8ff; font-weight: 700;
}
QStackedWidget { background: #07111f; }
QTextEdit#guideText {
    background: #081626; color: #e8f3ff;
    border: 1px solid rgba(115,190,255,0.12); border-radius: 10px;
    padding: 8px 10px; font-size: 12px;
}
QScrollArea { background: transparent; border: none; }
QDialogButtonBox QPushButton { min-width: 82px; }

/* ===== SCROLLBAR ===== */
QScrollBar:vertical {
    background: transparent; width: 9px; margin: 2px 1px;
}
QScrollBar::handle:vertical {
    background: #24425f; border-radius: 4px; min-height: 24px;
}
QScrollBar::handle:vertical:hover { background: #35c8ff; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal { background: transparent; height: 8px; margin: 1px 2px; }
QScrollBar::handle:horizontal { background: #24425f; border-radius: 4px; min-width: 24px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }

/* ===== SLIDER ===== */
QSlider::groove:horizontal { height: 4px; background: #1e3954; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #35c8ff; border-radius: 2px; }
QSlider::handle:horizontal {
    background: #35c8ff; width: 12px; height: 12px;
    margin: -4px 0; border-radius: 6px;
}
"""
