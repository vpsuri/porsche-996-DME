"""Shared desktop design tokens and compact Qt components.

Reference: the user's interface standards and the previous application capture.
The data workspace owns the screen; connection and status remain subordinate.
"""
from PySide6.QtCore import Qt
from pathlib import Path
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QLabel, QFrame, QSizePolicy

# Six base colours. Semantic colours are reserved for faults and stale data.
COLORS = {
    "surface": "#FFFFFF", "canvas": "#F4F5F5", "ink": "#24282B",
    "muted": "#70767B", "line": "#DADDE0", "accent": "#A3293D",
}
SPACE = {"unit": 4, "small": 8, "medium": 12, "large": 16}
CONTROL_HEIGHT = 28
ROW_HEIGHT = 26
STATUS = {"error": "#A3293D", "warning": "#896315", "success": "#39705A"}

STYLE = """
QWidget { color: @ink; font-family: 'Segoe UI'; font-size: 9pt; }
QMainWindow, QWidget#workspace { background: @surface; }
QWidget#commandBar { background: @canvas; border-bottom: 1px solid @line; }
QLabel { background: transparent; border: none; }
QLabel#appName { font-size: 11pt; font-weight: 600; }
QLabel#muted, QLabel#subtitle, QLabel#caption { color: @muted; }
QLabel#caption { font-size: 8pt; }
QLabel#section { font-size: 9pt; font-weight: 600; }
QFrame#identity { background: @surface; border: none; border-bottom: 1px solid @line; }
QFrame#statusBar { background: @canvas; border: none; border-top: 1px solid @line; }
QFrame#divider { background: @line; border: none; }
QWidget#blockPane { background: #FAFAFA; border: none; }
QPushButton { background: @surface; border: 1px solid #C9CDD0; border-radius: 3px; padding: 3px 10px; min-height: 20px; }
QPushButton:hover { border-color: #949BA0; }
QPushButton:pressed, QPushButton:checked { background: #E9EBED; }
QPushButton:focus { border-color: @accent; }
QPushButton:disabled { color: #9AA0A5; background: #F2F3F4; border-color: #DFE2E4; }
QPushButton#primary { background: @accent; border-color: @accent; color: white; }
QPushButton#primary:hover { background: #8E2435; }
QPushButton#primary:disabled { color: #92979B; background: #EBEDEF; border-color: #DADDE0; }
QPushButton#textButton { background: transparent; border: 1px solid transparent; color: @muted; padding: 2px 4px; min-height: 18px; }
QPushButton#textButton:hover { color: @ink; background: #EAECED; }
QPushButton#textButton:checked { color: @ink; }
QPushButton#textButton:focus { border-color: #949BA0; }
QLineEdit, QComboBox { background: @surface; border: 1px solid #C9CDD0; border-radius: 3px; padding: 3px 7px; min-height: 20px; selection-background-color: #DDE3E7; selection-color: @ink; }
QLineEdit:focus, QComboBox:focus { border-color: #91999F; }
QLineEdit:disabled, QComboBox:disabled { color: #9AA0A5; background: #F2F3F4; border-color: #DFE2E4; }
QComboBox::drop-down { border: none; width: 20px; }
QComboBox QAbstractItemView { background: @surface; selection-background-color: #E9ECEE; selection-color: @ink; }
QTabWidget::pane { border: none; border-top: 1px solid @line; background: @surface; }
QTabBar::tab { background: @surface; padding: 8px 16px; border: none; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: @ink; border-bottom-color: @accent; }
QTabBar::tab:!selected { color: @muted; }
QTabBar::tab:hover { color: @ink; }
QTabWidget#secondaryTabs::pane { border-top: 1px solid @line; }
QTabWidget#secondaryTabs QTabBar::tab { padding: 6px 12px; }
QTableWidget { background: @surface; border: none; selection-background-color: #E9ECEE; selection-color: @ink; outline: none; }
QTableWidget::item { padding: 3px 8px; border: none; border-bottom: 1px solid #F0F1F2; }
QTableWidget::item:selected { background: #E9ECEE; color: @ink; }
QHeaderView::section { background: #F7F8F8; color: @muted; border: none; border-bottom: 1px solid @line; padding: 5px 8px; font-weight: 400; }
QTableCornerButton::section { background: #F7F8F8; border: none; }
QTextEdit { background: #F7F8F8; border: 1px solid @line; padding: 6px; selection-background-color: #DDE3E7; }
QCheckBox { background: transparent; spacing: 8px; }
QCheckBox::indicator { width: 13px; height: 13px; border: 1px solid #A9AFB3; border-radius: 2px; background: @surface; }
QCheckBox::indicator:checked { background: @ink; border-color: @ink; image: url("@check"); }
QCheckBox::indicator:focus { border-color: @accent; }
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { width: 10px; background: #F5F6F6; margin: 0; }
QScrollBar::handle:vertical { background: #CDD1D4; min-height: 28px; border: 2px solid #F5F6F6; border-radius: 4px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QSplitter::handle:vertical { background: @line; height: 1px; }
QToolTip { background: @surface; color: @ink; border: 1px solid #BDC3C7; padding: 6px; }
"""
for name, color in COLORS.items():
    STYLE = STYLE.replace("@" + name, color)
STYLE = STYLE.replace("@check", (Path(__file__).parent / "resources/check.svg").as_posix())


class ElidingLabel(QLabel):
    """Keep full status text accessible without forcing the workspace to grow."""
    def __init__(self, text=""):
        super().__init__(text)
        self.setToolTip(text)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width())
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)


def divider(vertical=False):
    result = QFrame()
    result.setObjectName("divider")
    if vertical:
        result.setFixedWidth(1)
        result.setFixedHeight(18)
    else:
        result.setFixedHeight(1)
    return result
