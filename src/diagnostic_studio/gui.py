"""Focused, read-only ME7.2 desktop application."""
from __future__ import annotations

import argparse
from collections import defaultdict, deque
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sys
import threading

from PySide6.QtCore import QObject, Qt, QTimer, Signal, QUrl, QRectF
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontDatabase, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QCheckBox, QComboBox, QFileDialog,
    QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMainWindow, QPushButton, QSplitter, QTabWidget,
    QTableWidget, QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget,
)

from .desktop_session import DesktopSession
from .me72 import BY_REQUEST, VALUES, catalogue
from .ui_theme import COLORS, SPACE, CONTROL_HEIGHT, ROW_HEIGHT, STATUS, STYLE, ElidingLabel, divider

INK, MUTED, RED = COLORS["ink"], COLORS["muted"], COLORS["accent"]
AMBER = STATUS["warning"]


def label(text: str, name: str = "") -> QLabel:
    result = QLabel(text)
    result.setWordWrap(False)
    if name:
        result.setObjectName(name)
    return result


def table(headers: list[str]) -> QTableWidget:
    result = QTableWidget(0, len(headers))
    result.setHorizontalHeaderLabels(headers)
    result.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    result.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    result.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    result.setAlternatingRowColors(False)
    result.setShowGrid(False)
    result.verticalHeader().setVisible(False)
    result.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
    result.verticalHeader().setMinimumSectionSize(ROW_HEIGHT)
    result.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    result.horizontalHeader().setFixedHeight(28)
    result.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    result.horizontalHeader().setStretchLastSection(False)
    return result


def put_row(widget: QTableWidget, row: int, values) -> None:
    if row >= widget.rowCount():
        widget.setRowCount(row + 1)
    for col, value in enumerate(values):
        item = QTableWidgetItem(str(value))
        widget.setItem(row, col, item)


def fault_description(text: str) -> str:
    """Omit the code prefix already displayed in the adjacent code column."""
    return text.split(" - ", 1)[-1] if text.startswith("Porsche fault code ") else text


class Bridge(QObject):
    event = Signal(dict)


class TrendPlot(QWidget):
    def __init__(self):
        super().__init__()
        self.points = []
        self.name, self.unit = "Select a measurement", ""
        self.setMinimumHeight(140)
        self.setToolTip("The graph uses actual sample times and retains the last 240 readings.")

    def set_series(self, name, unit, points):
        self.name, self.unit, self.points = name, unit, list(points)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(COLORS["surface"]))
        p.setPen(QColor(INK))
        title_font = QFont("Segoe UI", 9)
        title_font.setWeight(QFont.Weight.DemiBold)
        p.setFont(title_font)
        p.drawText(12, 23, self.name)
        if len(self.points) < 2:
            p.setPen(QColor(MUTED))
            p.setFont(QFont("Segoe UI", 9))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Waiting for samples")
            return
        p.setFont(QFont("Consolas", 10))
        current = f"{self.points[-1][1]:g}" + (f" {self.unit}" if self.unit else "")
        p.drawText(self.rect().adjusted(12, 7, -12, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, current)
        left, top, width, height = 68, 40, self.width() - 84, self.height() - 64
        lo, hi = min(v for _, v in self.points), max(v for _, v in self.points)
        pad = max((hi - lo) * 0.15, 0.1)
        lo, hi = lo - pad, hi + pad
        start, finish = self.points[0][0], self.points[-1][0]
        span = max(finish - start, 0.001)
        p.setPen(QPen(QColor("#ECEEEF"), 1))
        p.setFont(QFont("Consolas", 8))
        for i in range(3):
            y = top + height * i / 2
            p.drawLine(left, int(y), left + width, int(y))
            p.setPen(QColor(MUTED))
            axis = hi - (hi - lo) * i / 2
            p.drawText(QRectF(4, y - 7, left - 14, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{axis:.0f}" if hi - lo > 50 else f"{axis:.2f}")
            p.setPen(QPen(QColor("#ECEEEF"), 1))
        p.setPen(QPen(QColor(RED), 1.5))
        previous = None
        for stamp, value in self.points:
            xy = (left + (stamp - start) / span * width, top + (hi - value) / (hi - lo) * height)
            if previous:
                p.drawLine(int(previous[0]), int(previous[1]), int(xy[0]), int(xy[1]))
            previous = xy
        p.setPen(QColor(MUTED))
        p.setFont(QFont("Segoe UI", 8))
        p.drawText(left, self.height() - 6, datetime.fromtimestamp(start).strftime("%H:%M:%S"))
        p.drawText(QRectF(left, self.height() - 21, width, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{len(self.points)} samples · {span:.0f} s")


class MainWindow(QMainWindow):
    def __init__(self, session_root: Path):
        super().__init__()
        self.session_root = session_root
        self.setWindowTitle("996 Diagnostic Studio — ME7.2")
        self.resize(1280, 820)
        self.setMinimumSize(1040, 680)
        self.engine = None
        self.worker = None
        self.is_ready = False
        self.is_closing = False
        self.polling = True
        self.demo_mode = False
        self.replay = False
        self.current_path = None
        self.history = defaultdict(lambda: deque(maxlen=240))
        self.last_updates = {}
        self.read_errors = {}
        self.info_entries = {}
        self.value_rows = {d.identifier: i for i, d in enumerate(VALUES)}
        self.bridge = Bridge()
        self.bridge.event.connect(self.handle_event)
        self._build()
        self.scan_ports()
        self.load_preferences()
        self.port.lineEdit().setCursorPosition(0)
        self.port.currentIndexChanged.connect(lambda _index: self.port.lineEdit().setCursorPosition(0))
        self.refresh_sessions()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_ages)
        self.timer.start(1000)

    def _button(self, text, action, primary=False, quiet=False):
        button = QPushButton(text)
        button.setFixedHeight(CONTROL_HEIGHT)
        button.clicked.connect(action)
        if primary:
            button.setObjectName("primary")
        elif quiet:
            button.setObjectName("textButton")
        return button

    def _build(self):
        host = QWidget()
        host.setObjectName("workspace")
        self.setCentralWidget(host)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        command_bar = QWidget()
        command_bar.setObjectName("commandBar")
        command_bar.setFixedHeight(48)
        command = QHBoxLayout(command_bar)
        command.setContentsMargins(SPACE["large"], SPACE["small"], SPACE["large"], SPACE["small"])
        command.setSpacing(SPACE["small"])
        command.addWidget(label("996 Diagnostic Studio", "appName"))
        command.addSpacing(8)
        command.addWidget(label("ME7.2", "muted"))
        command.addStretch()
        self.port = QComboBox()
        self.port.setEditable(True)
        self.port.setFixedWidth(180)
        self.port.setFixedHeight(CONTROL_HEIGHT)
        self.port.setToolTip("Adapter COM port")
        self.port.setAccessibleName("Adapter COM port")
        self.port.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.port.setMinimumContentsLength(14)
        command.addWidget(self.port)
        self.scan = self._button("Rescan", self.scan_ports, quiet=True)
        self.scan.setToolTip("Find connected serial adapters")
        command.addWidget(self.scan)
        self.baud = QComboBox()
        self.baud.addItems(["115200", "9600", "38400", "57600"])
        self.baud.setFixedWidth(86)
        self.baud.setFixedHeight(CONTROL_HEIGHT)
        self.baud.setToolTip("Adapter baud rate")
        self.baud.setAccessibleName("Adapter baud rate")
        command.addWidget(self.baud)
        command.addSpacing(4)
        command.addWidget(divider(True))
        command.addSpacing(4)
        self.connect_button = self._button("Connect", lambda: self.start_session(False), primary=True)
        self.connect_button.setToolTip("Connect and verify the DME type and data version")
        self.demo_button = self._button("Demo", lambda: self.start_session(True))
        self.demo_button.setToolTip("Open synthetic data without a vehicle connection")
        self.disconnect_button = self._button("Disconnect", self.disconnect)
        self.disconnect_button.setEnabled(False)
        for button in (self.connect_button, self.demo_button, self.disconnect_button):
            command.addWidget(button)
        layout.addWidget(command_bar)

        identity = QFrame()
        identity.setObjectName("identity")
        identity.setFixedHeight(32)
        id_layout = QHBoxLayout(identity)
        id_layout.setContentsMargins(16, 0, 16, 0)
        id_layout.setSpacing(12)
        self.identity_line = label("DME —    /    Data version —", "muted")
        self.identity_line.setFont(QFont("Consolas", 9))
        id_layout.addWidget(self.identity_line)
        id_layout.addStretch()
        self.identity_state = label("Not connected", "muted")
        id_layout.addWidget(self.identity_state)
        id_layout.addWidget(divider(True))
        self.session_mode = label("Offline", "muted")
        id_layout.addWidget(self.session_mode)
        layout.addWidget(identity)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.setUsesScrollButtons(False)
        self.tabs.addTab(self._live_tab(), "Live data")
        self.tabs.addTab(self._fault_tab(), "Faults")
        self.tabs.addTab(self._information_tab(), "DME information")
        self.tabs.addTab(self._sessions_tab(), "Sessions")
        layout.addWidget(self.tabs, 1)

        status_bar = QFrame()
        status_bar.setObjectName("statusBar")
        status_bar.setFixedHeight(28)
        status_layout = QHBoxLayout(status_bar)
        status_layout.setContentsMargins(12, 0, 12, 0)
        status_layout.setSpacing(12)
        self.status = ElidingLabel("Connect with the ignition ON. Keep the vehicle stationary.")
        self.status.setObjectName("muted")
        status_layout.addWidget(self.status, 1)
        status_layout.addWidget(divider(True))
        self.footer = label("Read-only  ·  °F", "muted")
        self.footer.setToolTip("Activation, fault clearing, security access, and write commands are blocked.")
        status_layout.addWidget(self.footer)
        layout.addWidget(status_bar)

    def _live_tab(self):
        widget = QWidget()
        root = QHBoxLayout(widget)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        side = QWidget()
        side.setObjectName("blockPane")
        side.setFixedWidth(228)
        sidebar = QVBoxLayout(side)
        sidebar.setContentsMargins(12, 12, 12, 12)
        sidebar.setSpacing(4)
        section = QHBoxLayout()
        section.addWidget(label("Read blocks", "section"))
        section.addStretch()
        section.addWidget(self._button("All", self.select_all, quiet=True))
        section.addWidget(self._button("None", self.select_none, quiet=True))
        sidebar.addLayout(section)
        sidebar.addSpacing(4)
        self.blocks = {}
        names = {"2106": "Engine", "2104": "Fuel / O2, bank 1", "2105": "Fuel / O2, bank 2",
                 "2107": "Tank / catalyst", "2108": "Misfire / roughness",
                 "210A": "Pedal / throttle", "210B": "Sensor voltages"}
        for request, name in names.items():
            row = QWidget()
            row.setFixedHeight(30)
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(4)
            box = QCheckBox(name)
            box.setChecked(request == "2106")
            box.setToolTip(f"{request[:2]} {request[2:]} — {len(BY_REQUEST[request])} values per response")
            box.toggled.connect(self.configure_session)
            line.addWidget(box, 1)
            code = label(f"21 {request[2:]}", "muted")
            code.setFont(QFont("Consolas", 9))
            code.setToolTip(f"Read request: {request[:2]} {request[2:]}")
            line.addWidget(code)
            self.blocks[request] = box
            sidebar.addWidget(row)
        sidebar.addSpacing(8)
        sidebar.addWidget(divider())
        sidebar.addSpacing(8)
        self.cadence = label("", "caption")
        self.cadence.setWordWrap(True)
        sidebar.addWidget(self.cadence)
        sidebar.addStretch()
        note = label("21 06 validated on vehicle.\nOther blocks await a vehicle test.", "caption")
        note.setWordWrap(True)
        note.setToolTip("The other six blocks use checked read definitions. Their responses still need comparison with your vehicle.")
        sidebar.addWidget(note)
        root.addWidget(side)
        rule = divider(True)
        rule.setMaximumHeight(16777215)
        rule.setMinimumHeight(0)
        root.addWidget(rule)

        main = QVBoxLayout()
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        toolbar = QWidget()
        toolbar.setFixedHeight(44)
        bar = QHBoxLayout(toolbar)
        bar.setContentsMargins(12, 8, 12, 8)
        bar.setSpacing(8)
        self.value_search = QLineEdit()
        self.value_search.setFixedHeight(CONTROL_HEIGHT)
        self.value_search.setMaximumWidth(360)
        self.value_search.setPlaceholderText("Filter measurements or request…")
        self.value_search.setAccessibleName("Filter measurements")
        self.value_search.setClearButtonEnabled(True)
        self.value_search.textChanged.connect(self.filter_values)
        bar.addWidget(self.value_search, 1)
        self.value_count = label("89 measurements", "muted")
        bar.addWidget(self.value_count)
        bar.addStretch()
        self.once_button = self._button("Read once", lambda: self.engine.read_once() if self.engine else None)
        self.once_button.setEnabled(False)
        self.pause_button = self._button("Pause live", self.toggle_polling)
        self.pause_button.setEnabled(False)
        bar.addWidget(self.once_button)
        bar.addWidget(self.pause_button)
        main.addWidget(toolbar)
        self.values = table(["Measurement", "Value", "Unit", "Request", "Updated"])
        header = self.values.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 100), (2, 72), (3, 76), (4, 150)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.values.setColumnWidth(column, width)
        for row, d in enumerate(VALUES):
            put_row(self.values, row, [d.name, "—", d.display_unit, d.request, "Not read"])
            self.values.item(row, 0).setToolTip(f"Master Mappings row {d.source_row}; byte {d.offset}, size {d.size}.")
            self.values.item(row, 1).setFont(QFont("Consolas", 10))
            self.values.item(row, 1).setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.values.item(row, 3).setFont(QFont("Consolas", 9))
            self.values.item(row, 3).setForeground(QColor(MUTED))
        self.values.horizontalHeaderItem(1).setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.values.itemSelectionChanged.connect(self.update_plot)
        self.plot = TrendPlot()
        self.live_splitter = QSplitter(Qt.Orientation.Vertical)
        self.live_splitter.setHandleWidth(1)
        self.live_splitter.addWidget(self.values)
        self.live_splitter.addWidget(self.plot)
        self.live_splitter.setStretchFactor(0, 1)
        self.live_splitter.setStretchFactor(1, 0)
        self.live_splitter.setSizes([500, 170])
        main.addWidget(self.live_splitter, 1)
        root.addLayout(main, 1)
        self.values.selectRow(0)
        self.configure_session()
        return widget

    def _fault_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)
        top = QHBoxLayout()
        self.fault_summary = ElidingLabel("Fault memory has not been read.")
        top.addWidget(self.fault_summary, 1)
        self.fault_button = self._button("Read faults", self.request_faults)
        self.fault_button.setEnabled(False)
        top.addWidget(self.fault_button)
        layout.addLayout(top)
        self.fault_tabs = QTabWidget()
        self.fault_tabs.setObjectName("secondaryTabs")
        self.fault_tabs.setDocumentMode(True)
        self.fault_tabs.tabBar().setDrawBase(False)
        current = QWidget()
        current_layout = QVBoxLayout(current)
        current_layout.setContentsMargins(0, 8, 0, 0)
        current_layout.setSpacing(8)
        self.faults = table(["P-code", "Porsche code", "Description", "Raw status"])
        self.faults.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.faults.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.faults.setColumnWidth(3, 100)
        current_layout.addWidget(self.faults, 1)
        details = QHBoxLayout()
        self.raw_toggle = self._button("Show raw response", lambda: None, quiet=True)
        self.raw_toggle.setCheckable(True)
        self.raw_toggle.toggled.connect(self.toggle_raw_response)
        details.addWidget(self.raw_toggle)
        details.addStretch()
        status_note = label("Status byte retained without interpretation", "caption")
        status_note.setToolTip("The Porsche-specific status bits have not been verified.")
        details.addWidget(status_note)
        current_layout.addLayout(details)
        self.fault_raw = QTextEdit()
        self.fault_raw.setReadOnly(True)
        self.fault_raw.setFixedHeight(80)
        self.fault_raw.setPlaceholderText("No response recorded.")
        self.fault_raw.setFont(QFont("Consolas", 9))
        self.fault_raw.setVisible(False)
        current_layout.addWidget(self.fault_raw)
        self.fault_tabs.addTab(current, "Fault memory")
        reference = QWidget()
        reference_layout = QVBoxLayout(reference)
        reference_layout.setContentsMargins(0, 8, 0, 0)
        reference_layout.setSpacing(8)
        self.fault_search = QLineEdit()
        self.fault_search.setFixedHeight(CONTROL_HEIGHT)
        self.fault_search.setMaximumWidth(400)
        self.fault_search.setClearButtonEnabled(True)
        self.fault_search.setPlaceholderText("Filter codes or descriptions…")
        self.fault_search.setAccessibleName("Filter fault definitions")
        self.fault_search.textChanged.connect(self.filter_faults)
        reference_layout.addWidget(self.fault_search)
        self.fault_catalogue = table(["P-code", "Porsche code", "Description"])
        self.fault_catalogue.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for i, fault in enumerate(catalogue()["faults"]):
            put_row(self.fault_catalogue, i, [fault["pcode"], fault["porsche_code"], fault_description(fault["description"])])
            self.fault_catalogue.item(i, 0).setToolTip(f"Source fault ID: {fault['source_id']}")
        reference_layout.addWidget(self.fault_catalogue, 1)
        reference_layout.addWidget(label("Reference definitions only. These are not faults found in the vehicle.", "caption"))
        self.fault_tabs.addTab(reference, "Code reference (150)")
        layout.addWidget(self.fault_tabs, 1)
        return widget

    def _information_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(12, 12, 12, 8)
        layout.setSpacing(8)
        layout.addWidget(label("Identification and operating history", "section"))
        self.info = table(["Field", "Value", "Read state"])
        header = self.info.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.info.setColumnWidth(0, 220)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.info.setColumnWidth(2, 140)
        layout.addWidget(self.info, 1)
        layout.addWidget(label("Over-rev records show ignition counts and engine hours.", "caption"))
        return widget

    def _sessions_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)
        bar = QHBoxLayout()
        self.open_session_button = self._button("Open session", self.open_session)
        self.export_button = self._button("Export CSV", self.export_csv)
        folder = self._button("Open folder", self.open_session_folder)
        for button in (self.open_session_button, self.export_button, folder):
            bar.addWidget(button)
        bar.addStretch()
        bar.addWidget(self._button("Refresh", self.refresh_sessions, quiet=True))
        layout.addLayout(bar)
        self.session_list = table(["Recorded", "DME type", "Source", "State"])
        self.session_list.itemSelectionChanged.connect(self.update_session_buttons)
        self.session_list.itemDoubleClicked.connect(self.open_session)
        self.session_list.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.session_list, 1)
        self.storage_label = ElidingLabel(str(self.session_root))
        self.storage_label.setObjectName("caption")
        layout.addWidget(self.storage_label)
        return widget

    def select_none(self):
        for box in self.blocks.values():
            box.blockSignals(True)
            box.setChecked(False)
            box.blockSignals(False)
        self.configure_session()

    def toggle_raw_response(self, visible):
        self.fault_raw.setVisible(visible)
        self.raw_toggle.setText("Hide raw response" if visible else "Show raw response")

    def scan_ports(self):
        from serial.tools import list_ports
        previous = self.selected_port() or "COM3"
        self.port.clear()
        ports = sorted(list_ports.comports(), key=lambda p: ("OBD" not in p.description.upper(), p.device))
        for item in ports:
            self.port.addItem(f"{item.device} · {item.description}", item.device)
        index = self.port.findData(previous)
        if index >= 0:
            self.port.setCurrentIndex(index)
        elif not ports:
            self.port.setEditText(str(previous))

    def selected_port(self):
        index = self.port.currentIndex()
        if index >= 0 and self.port.currentText() == self.port.itemText(index):
            return self.port.itemData(index)
        return self.port.currentText().split(" · ")[0].strip().upper()

    def selected_requests(self):
        return tuple(command for command, box in self.blocks.items() if box.isChecked())

    def configure_session(self):
        selected = self.selected_requests()
        self.cadence.setText(f"{len(selected)} blocks · {2 * len(selected)} s minimum cycle\n2 s between requests")
        if self.engine and selected:
            self.engine.configure(selected, 2.0, self.polling)
        elif self.engine and not selected:
            # Preserve a valid engine selection, but pause until a block is selected.
            self.engine.configure(("2106",), 2.0, False)
        if hasattr(self, "once_button"):
            self.once_button.setEnabled(self.is_ready and bool(selected))
            self.pause_button.setEnabled(self.is_ready and bool(selected))

    def select_all(self):
        for box in self.blocks.values():
            box.blockSignals(True)
            box.setChecked(True)
            box.blockSignals(False)
        self.configure_session()

    def _clear_readings(self):
        self.history.clear()
        self.last_updates.clear()
        self.read_errors.clear()
        self.info_entries.clear()
        self.info.setRowCount(0)
        self.faults.setRowCount(0)
        self.fault_raw.clear()
        self.fault_summary.setText("Fault memory has not been read.")
        for row in range(len(VALUES)):
            self.values.item(row, 1).setText("—")
            self.values.item(row, 4).setText("Not read")
            self.values.item(row, 4).setForeground(QColor(MUTED))
        self.identity_line.setText("DME —    /    Data version —")
        self.update_plot()

    def start_session(self, demo=False):
        if self.worker and self.worker.is_alive():
            return
        self._clear_readings()
        self.demo_mode, self.replay = demo, False
        self.status.setStyleSheet("")
        self.save_preferences()
        self.is_ready, self.polling = False, True
        self.pause_button.setText("Pause live")
        self.identity_state.setText("Checking identity")
        self.session_mode.setText("Demo · Synthetic data" if demo else "Connecting")
        self.engine = DesktopSession(self.session_root, self.bridge.event.emit,
                                     port=self.selected_port(),
                                     baud=int(self.baud.currentText()), demo=demo)
        self.configure_session()
        self._set_connected_controls(True)
        self.worker = threading.Thread(target=self.engine.run, name="me72-serial-session", daemon=False)
        self.worker.start()

    def _set_connected_controls(self, connected):
        for widget in (self.port, self.scan, self.baud, self.connect_button, self.demo_button):
            widget.setEnabled(not connected)
        self.disconnect_button.setEnabled(connected)
        self.fault_button.setEnabled(connected and self.is_ready)
        self.configure_session()
        self.update_session_buttons()

    def disconnect(self):
        if self.engine:
            self.engine.stop.set()
            self.is_ready = False
            self.disconnect_button.setEnabled(False)
            self.once_button.setEnabled(False)
            self.pause_button.setEnabled(False)
            self.fault_button.setEnabled(False)
            self.status.setText("Stopping the session. The current serial read can take up to 8 seconds.")

    def toggle_polling(self):
        self.polling = not self.polling
        self.pause_button.setText("Resume live" if not self.polling else "Pause live")
        self.configure_session()
        self.status.setText("Live reads paused. The diagnostic connection remains open." if not self.polling else "Live reads resumed.")

    def request_faults(self):
        if self.engine and self.is_ready:
            self.fault_summary.setText("Reading fault memory…")
            self.fault_button.setEnabled(False)
            self.engine.read_faults()

    def handle_event(self, event):
        kind = event["type"]
        if kind == "session":
            self.current_path = Path(event["path"])
        elif kind == "state":
            self.status.setText(event["message"])
            if event["state"] == "verified":
                self.identity_state.setText("Identity verified" if not self.demo_mode else "Demo profile")
            elif event["state"] == "ready":
                self.is_ready = True
                self._set_connected_controls(True)
                self.session_mode.setText("Demo · Synthetic data" if self.demo_mode else "Live · Recording")
            elif event["state"] == "failed":
                self.is_ready = False
                self.identity_state.setText("Session failed")
                self.status.setStyleSheet(f"color: {RED};")
        elif kind == "identity":
            self.info_entries[event["name"]] = event["entry"]
            self._update_information()
        elif kind == "block":
            stamp = datetime.fromisoformat(event["timestamp"]).timestamp()
            self.read_errors.pop(event["request"], None)
            for value in event["values"]:
                identifier = value["identifier"]
                if identifier not in self.value_rows:
                    continue
                row = self.value_rows[identifier]
                self.values.item(row, 1).setText(f"{value['value']:g}")
                self.values.item(row, 1).setToolTip(f"Raw field bytes: {value['raw']}")
                self.last_updates[identifier] = stamp
                self.history[identifier].append((stamp, value["value"]))
            self.update_ages()
            self.update_plot()
        elif kind == "read_error":
            self.read_errors[event["request"]] = event["message"]
            self.status.setText(f"{event['request']}: {event['message']} This block will not be retried in this session.")
            self.update_ages()
        elif kind == "faults":
            self.faults.setRowCount(0)
            self.fault_raw.setPlainText(event["raw"])
            self.fault_summary.setText(event["message"])
            for i, fault in enumerate(event["faults"]):
                put_row(self.faults, i, [fault["pcode"], fault["porsche_code"], fault_description(fault["description"]), fault["status_raw"]])
            self.fault_button.setEnabled(self.is_ready and not self.replay)
        elif kind == "closed":
            self.is_ready = False
            self.engine = None
            self._set_connected_controls(False)
            self.identity_state.setText("Disconnected" if event["status"] != "failed" else "Session failed")
            self.session_mode.setText("Offline")
            if event["status"] != "failed":
                self.status.setText(f"Session saved to {event['path']}")
            self.refresh_sessions()
            self.update_ages()
            if self.is_closing:
                QTimer.singleShot(100, self.close)

    def _update_information(self):
        self.info.setRowCount(0)
        for i, (name, entry) in enumerate(self.info_entries.items()):
            value = entry.get("value", entry.get("error", "Not decoded"))
            if name == "ignition_ranges" and isinstance(value, dict):
                value = " | ".join(f"Range {n[-1]}: {v['ignitions']:,} ignitions at {v['hours_at_event']:g} h" for n, v in value.items())
            elif name == "operating_hours" and isinstance(value, (int, float)):
                value = f"{value:g} h"
            field_names = {"dme_type_id": "DME type", "vin": "VIN", "ignition_ranges": "Over-rev records"}
            state = {"decoded": "Read", "positive_response": "Not decoded", "unavailable": "Unavailable"}.get(entry.get("status"), entry.get("status", ""))
            put_row(self.info, i, [field_names.get(name, name.replace("_", " ").capitalize()), value, state])
            self.info.item(i, 1).setFont(QFont("Consolas", 9))
            self.info.item(i, 2).setForeground(QColor(MUTED))
        dme = self.info_entries.get("dme_type_id", {}).get("value", "—")
        version = self.info_entries.get("data_version", {}).get("value", "—")
        self.identity_line.setText(f"DME {dme}    /    Data version {version}")

    def update_ages(self):
        now = datetime.now(timezone.utc).timestamp()
        stale_after = max(5, 4 * max(1, len(self.selected_requests())))
        for row, d in enumerate(VALUES):
            item = self.values.item(row, 4)
            if d.request in self.read_errors:
                item.setText("Read failed")
                item.setToolTip(self.read_errors[d.request])
                item.setForeground(QColor(RED))
            elif d.identifier in self.last_updates:
                age = max(0, now - self.last_updates[d.identifier])
                offline = self.engine is None or self.replay
                stale = age > stale_after or offline
                item.setText(datetime.fromtimestamp(self.last_updates[d.identifier]).strftime("%H:%M:%S") if offline else f"Old · {age:.0f} s" if stale else f"{age:.0f} s")
                item.setToolTip("Recorded reading" if offline else "Last successful response. Old values are retained for reference.")
                item.setForeground(QColor(AMBER if stale and not offline else MUTED))
            else:
                item.setText("Waiting" if self.engine and self.blocks[d.request].isChecked() else "Not read")
                item.setForeground(QColor(MUTED))

    def update_plot(self):
        row = self.values.currentRow()
        if row >= 0:
            d = VALUES[row]
            self.plot.set_series(d.name, d.display_unit, self.history[d.identifier])

    def filter_values(self, text):
        query = text.casefold().replace(" ", "")
        for i, d in enumerate(VALUES):
            self.values.setRowHidden(i, query not in (d.name + d.request).casefold().replace(" ", ""))
        count = sum(not self.values.isRowHidden(i) for i in range(len(VALUES)))
        self.value_count.setText(f"{count} measurements" if count == len(VALUES) else f"{count} of {len(VALUES)}")
        if self.values.currentRow() < 0 or self.values.isRowHidden(self.values.currentRow()):
            first = next((i for i in range(len(VALUES)) if not self.values.isRowHidden(i)), None)
            if first is not None:
                self.values.selectRow(first)

    def filter_faults(self, text):
        for i in range(self.fault_catalogue.rowCount()):
            content = " ".join(self.fault_catalogue.item(i, c).text() for c in range(3))
            self.fault_catalogue.setRowHidden(i, text.casefold() not in content.casefold())

    def refresh_sessions(self):
        self.session_list.setRowCount(0)
        if self.session_root.exists():
            for path in sorted(self.session_root.glob("*/session.json"), reverse=True):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                stamp = datetime.fromisoformat(data["started_at"]).astimezone().strftime("%Y-%m-%d  %H:%M:%S")
                dme = data.get("identity", {}).get("dme_type_id", {}).get("value", "—")
                state = {"closed": "Saved", "failed": "Failed"}.get(data["status"], data["status"].capitalize())
                row = self.session_list.rowCount()
                put_row(self.session_list, row, [stamp, dme, "Demo" if data["mode"] == "demo" else "Vehicle", state])
                self.session_list.item(row, 0).setData(Qt.ItemDataRole.UserRole, str(path.parent))
                self.session_list.item(row, 0).setToolTip(str(path.parent))
            if self.session_list.rowCount():
                self.session_list.selectRow(0)
        self.update_session_buttons()

    def selected_session(self):
        item = self.session_list.item(self.session_list.currentRow(), 0)
        return Path(item.data(Qt.ItemDataRole.UserRole)) if item else self.current_path

    def update_session_buttons(self):
        if not hasattr(self, "open_session_button"):
            return
        connected = self.engine is not None
        self.open_session_button.setEnabled(not connected and self.session_list.currentItem() is not None)
        self.export_button.setEnabled(self.selected_session() is not None)

    def open_session(self, *_):
        if self.engine:
            self.status.setText("Disconnect before you open a recorded session.")
            return
        path = self.selected_session()
        if not path:
            return
        try:
            metadata = json.loads((path / "session.json").read_text(encoding="utf-8"))
            self._clear_readings()
            self.replay = True
            self.current_path = path
            self.demo_mode = metadata["mode"] == "demo"
            # Build bounded graph history first; update the widgets once per block.
            # Long recordings must not repaint the whole UI for every saved event.
            histories = defaultdict(lambda: deque(maxlen=240))
            latest = {}
            with (path / "events.jsonl").open(encoding="utf-8") as handle:
                for line in handle:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue  # retain earlier complete events after interrupted writes
                    kind = event.get("type")
                    if kind == "block":
                        stamp = datetime.fromisoformat(event["timestamp"]).timestamp()
                        for value in event["values"]:
                            histories[value["identifier"]].append((stamp, value["value"]))
                        latest[(kind, event["request"])] = event
                    elif kind in {"identity", "read_error", "faults"}:
                        latest[(kind, event.get("name", event.get("request", "")))] = event
            for event in sorted(latest.values(), key=lambda e: e["timestamp"]):
                self.handle_event(event)
            self.history = histories
            self.update_plot()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.status.setText(f"Cannot open this session: {exc}")
            return
        self.session_mode.setText("Recorded demo · Synthetic data" if self.demo_mode else "Recorded vehicle session")
        self.identity_state.setText("Recorded identity")
        self.status.setText(f"Viewing {path.name}. No vehicle requests are sent.")
        self.tabs.setCurrentIndex(0)
        self.update_ages()

    def export_csv(self):
        path = self.selected_session()
        if not path:
            return
        target, _ = QFileDialog.getSaveFileName(self, "Export measurements", f"{path.name}.csv", "CSV files (*.csv)")
        if target:
            try:
                destination = Path(target)
                source = path / "measurements.csv"
                if destination.resolve() != source.resolve():
                    shutil.copyfile(source, destination)
                self.status.setText(f"Measurements exported to {destination}")
            except OSError as exc:
                self.status.setText(f"Cannot export measurements: {exc}")

    def open_session_folder(self):
        path = self.selected_session() or self.session_root
        if path.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def load_preferences(self):
        try:
            data = json.loads((self.session_root / "preferences.json").read_text(encoding="utf-8"))
            port = data.get("port", "COM3")
            index = self.port.findData(port)
            if index >= 0:
                self.port.setCurrentIndex(index)
            else:
                self.port.setEditText(port)
            baud_index = self.baud.findText(str(data.get("baud", 115200)))
            if baud_index >= 0:
                self.baud.setCurrentIndex(baud_index)
            selected = data.get("blocks", ["2106"])
            for command, box in self.blocks.items():
                box.setChecked(command in selected)
        except (OSError, ValueError, TypeError):
            pass

    def save_preferences(self):
        try:
            self.session_root.mkdir(parents=True, exist_ok=True)
            path = self.session_root / "preferences.json"
            path.write_text(json.dumps({"port": self.selected_port(),
                                        "baud": int(self.baud.currentText()),
                                        "blocks": self.selected_requests()}), encoding="utf-8")
        except OSError:
            pass  # Session creation reports storage failures separately.

    def closeEvent(self, event):
        if self.worker and self.worker.is_alive():
            self.is_closing = True
            self.disconnect()
            event.ignore()
            QTimer.singleShot(150, self.close)
        else:
            event.accept()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="996 Diagnostic Studio desktop")
    parser.add_argument("--demo", action="store_true", help="Open synthetic data without a serial port")
    parser.add_argument("--sessions-dir", type=Path)
    # Deterministic packaged-app verification; never opens a vehicle connection.
    parser.add_argument("--smoke-test", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    # Some headless Windows Qt platforms have an empty system font database.
    # Read the installed Windows fonts; no font files are bundled or copied.
    if not QFontDatabase.families():
        font_root = Path(os.environ.get("SystemRoot", "C:/Windows")) / "Fonts"
        for filename in ("segoeui.ttf", "segoeuib.ttf", "seguisb.ttf", "consola.ttf"):
            QFontDatabase.addApplicationFont(str(font_root / filename))
    app.setFont(QFont("Segoe UI", 9))
    app.setApplicationName("996 Diagnostic Studio")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    root = args.sessions_dir or Path.home() / "Documents/996 Diagnostic Studio/sessions"
    window = MainWindow(root)
    window.show()
    if args.smoke_test:
        from .gui_smoke import start_smoke_test
        start_smoke_test(window, args.smoke_test)
    elif args.demo:
        QTimer.singleShot(0, lambda: window.start_session(True))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
