"""The two channel views keep independent statistics and bounded logs."""

import time
from collections import deque
from datetime import datetime

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from can_core import FADE_SECONDS, LOG_LIMIT, Sample, format_id

ROOT = QModelIndex()
DISPLAY = Qt.ItemDataRole.DisplayRole
ALIGNMENT = Qt.ItemDataRole.TextAlignmentRole
BACKGROUND = Qt.ItemDataRole.BackgroundRole
FOREGROUND = Qt.ItemDataRole.ForegroundRole
FONT = Qt.ItemDataRole.FontRole
TOOLTIP = Qt.ItemDataRole.ToolTipRole
CENTER = Qt.AlignmentFlag.AlignCenter


class ReceiveModel(QAbstractTableModel):
    HEADERS = ("ID", "DLC", *(f"D{i}" for i in range(8)), "Кол-во", "Δt, мс")

    def __init__(self):
        super().__init__()
        self.id_font = QFont()
        self.id_font.setBold(True)
        self.samples = {}
        self.keys = []
        self.row_for = {}
        self.fading = set()

    def rowCount(self, parent=ROOT):
        return 0 if parent.isValid() else len(self.keys)

    def columnCount(self, parent=ROOT):
        return len(self.HEADERS)

    def headerData(self, section, orientation, role=DISPLAY):
        if role == DISPLAY and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]

    def data(self, index, role=DISPLAY):
        if not index.isValid():
            return None
        if role == ALIGNMENT:
            return CENTER
        if role not in (DISPLAY, BACKGROUND, FONT, TOOLTIP):
            return None
        col = index.column()
        sample = self.samples[self.keys[index.row()]]
        frame = sample.event.frame
        if role == DISPLAY:
            if col == 0:
                return format_id(frame.key)
            if col == 1:
                return f"R{frame.dlc}" if frame.remote_dlc is not None else frame.dlc
            if col < 10:
                i = col - 2
                return f"{frame.data[i]:02X}" if i < len(frame.data) else ""
            if col == 10:
                return sample.count
            if sample.period_ms is not None:
                return f"{sample.period_ms:.1f}".removesuffix(".0")
            return "—"
        if role == BACKGROUND and 2 <= col < 2 + len(frame.data):
            age = time.monotonic() - sample.changed[col - 2]
            if age < FADE_SECONDS:
                return QColor(255, 231, 44, min(255, int(255 * (1 - age / FADE_SECONDS))))
        if role == FONT and col == 0:
            return self.id_font
        if role == TOOLTIP:
            return "Расширенный ID (EXT)" if frame.key[1] else "Стандартный ID (STD)"

    def clear(self):
        self.beginResetModel()
        self.keys.clear()
        self.samples.clear()
        self.row_for = {}
        self.fading = set()
        self.endResetModel()

    def feed(self, events):
        """Compare every RX frame even if it changes back within one UI refresh."""
        touched = False
        resized = set()
        for event in events:
            if event.tx:
                continue
            frame = event.frame
            key = frame.key
            touched = True
            if key in self.samples:
                sample = self.samples[key]
                last = sample.event.frame
                if len(last.data) != len(frame.data) or last.remote_dlc != frame.remote_dlc:
                    resized.add(key)
                for i in sample.update(event):
                    self.fading.add((key, i))
            else:
                self.samples[key] = Sample(event)
        new_keys = len(self.keys) != len(self.samples)
        if new_keys:
            self.beginResetModel()
            self.keys = sorted(self.samples)
            self.row_for = {key: row for row, key in enumerate(self.keys)}
            self.endResetModel()
        elif touched:
            self.dataChanged.emit(self.index(0, 10), self.index(len(self.keys) - 1, 11))
            for key in resized:
                row = self.row_for[key]
                self.dataChanged.emit(self.index(row, 1), self.index(row, 9))

        # Avoid repainting the entire RX table on every timer tick.
        now = time.monotonic()
        for key, i in tuple(self.fading):
            cell = self.index(self.row_for[key], 2 + i)
            self.dataChanged.emit(cell, cell)
            if now - self.samples[key].changed[i] >= FADE_SECONDS:
                self.fading.discard((key, i))
        return new_keys


class LogModel(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.lines = deque()
        self.frozen = None

    @property
    def visible(self):
        return self.lines if self.frozen is None else self.frozen

    def rowCount(self, parent=ROOT):
        return 0 if parent.isValid() else len(self.visible)

    def columnCount(self, parent=ROOT):
        return 5

    def data(self, index, role=DISPLAY):
        if not index.isValid():
            return None
        if role not in (DISPLAY, ALIGNMENT, FOREGROUND):
            return None
        col = index.column()
        event = self.visible[index.row()]
        frame = event.frame
        if role == DISPLAY:
            if col == 0:
                return datetime.fromtimestamp(event.wall).strftime("%H:%M:%S.%f")[:-3]
            if col == 1:
                return "TX" if event.tx else "RX"
            if col == 2:
                return format_id(frame.key)
            if col == 3:
                return f"[{frame.dlc}]"
            return "RTR" if frame.remote_dlc is not None else frame.data.hex(" ").upper()
        if role == FOREGROUND:
            if col == 0:
                return QColor("#526377")
            if col == 1:
                return QColor("#0961c2" if event.tx else "#08753c")
        if role == ALIGNMENT and col in (1, 3):
            return CENTER

    def append(self, events):
        if not events:
            return
        if len(events) > LOG_LIMIT:
            events = list(events)[-LOG_LIMIT:]
        extra = len(self.lines) + len(events) - LOG_LIMIT
        if extra > 0:
            if self.frozen is None:
                self.beginRemoveRows(QModelIndex(), 0, extra - 1)
            for _ in range(extra):
                self.lines.popleft()
            if self.frozen is None:
                self.endRemoveRows()
        if self.frozen is None:
            self.beginInsertRows(QModelIndex(), len(self.lines), len(self.lines) + len(events) - 1)
        self.lines.extend(events)
        if self.frozen is None:
            self.endInsertRows()

    def pause(self, enabled):
        if enabled:
            self.frozen = list(self.lines)
        else:
            self.beginResetModel()
            self.frozen = None
            self.endResetModel()

    def clear(self):
        self.beginResetModel()
        self.lines.clear()
        if self.frozen is not None:
            self.frozen.clear()
        self.endResetModel()


def make_table(model, widths, row_height):
    view = QTableView()
    view.setModel(model)
    view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    view.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
    view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    view.verticalHeader().hide()
    view.verticalHeader().setMinimumSectionSize(18)
    view.verticalHeader().setDefaultSectionSize(row_height)
    header = view.horizontalHeader()
    header.setMinimumSectionSize(30)
    for i, width in enumerate(widths):
        if width:
            header.setSectionResizeMode(i, QHeaderView.ResizeMode.Fixed)
            view.setColumnWidth(i, width)
        else:
            header.setSectionResizeMode(i, QHeaderView.ResizeMode.Stretch)
    return view


class LogView(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(9, 6, 9, 8)
        layout.setSpacing(5)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.auto = QCheckBox("Автопрокрутка")
        self.auto.setToolTip("Следовать за последним кадром")
        self.auto.setChecked(True)
        self.pause_button = QPushButton("Пауза")
        self.pause_button.setCheckable(True)
        clear = QPushButton("Очистить")
        buttons.addStretch()
        for widget in (self.auto, self.pause_button, clear):
            buttons.addWidget(widget)
        self.model = LogModel()
        self.table = make_table(self.model, [140, 48, 100, 50, 0], 23)
        self.table.setObjectName("log")
        self.table.setShowGrid(False)
        self.table.horizontalHeader().hide()
        layout.addWidget(self.table)
        self.pause_button.toggled.connect(self.set_paused)
        clear.clicked.connect(self.model.clear)
        self.auto.toggled.connect(self.follow)

    def set_paused(self, paused):
        self.model.pause(paused)
        self.pause_button.setText("Продолжить" if paused else "Пауза")
        self.follow()

    def follow(self):
        if self.isVisible() and self.auto.isChecked() and self.model.frozen is None:
            self.table.scrollToBottom()

    def showEvent(self, event):
        super().showEvent(event)
        self.follow()
