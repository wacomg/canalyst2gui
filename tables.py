"""The two channel views keep independent statistics and bounded logs."""

import time
from bisect import bisect_left
from collections import deque
from datetime import datetime

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor, QFont, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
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
    HEADERS = ("ID", "DLC", *(f"D{i}" for i in range(8)), "Count", "Δt, ms")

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

    def display(self, row, col):
        sample = self.samples[self.keys[row]]
        frame = sample.event.frame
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

    def data(self, index, role=DISPLAY):
        if not index.isValid():
            return None
        if role == DISPLAY:
            return self.display(index.row(), index.column())
        if role == ALIGNMENT:
            return CENTER
        if role not in (BACKGROUND, FONT, TOOLTIP):
            return None
        col = index.column()
        sample = self.samples[self.keys[index.row()]]
        frame = sample.event.frame
        if role == BACKGROUND and 2 <= col < 2 + len(frame.data):
            age = time.monotonic() - sample.changed[col - 2]
            if age < FADE_SECONDS:
                return QColor(255, 231, 44, min(255, int(255 * (1 - age / FADE_SECONDS))))
        if role == FONT and col == 0:
            return self.id_font
        if role == TOOLTIP:
            return "Extended ID (EXT)" if frame.key[1] else "Standard ID (STD)"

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
        added = []
        resized = set()
        for event in events:
            if event.tx:
                continue
            frame = event.frame
            key = frame.key
            if key in self.samples:
                touched = True
                sample = self.samples[key]
                last = sample.event.frame
                if len(last.data) != len(frame.data) or last.remote_dlc != frame.remote_dlc:
                    resized.add(key)
                for i in sample.update(event):
                    self.fading.add((key, i))
            else:
                self.samples[key] = Sample(event)
                added.append(key)
        if added:
            self._insert_keys(added)
        if touched:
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
        return bool(added)

    def _insert_keys(self, added):
        # Insert each gap as a block, from the bottom up so the old positions stay valid.
        groups = {}
        for key in sorted(added):
            row = bisect_left(self.keys, key)
            groups.setdefault(row, []).append(key)
        for row, keys in reversed(groups.items()):
            self.beginInsertRows(ROOT, row, row + len(keys) - 1)
            self.keys[row:row] = keys
            self.endInsertRows()
        self.row_for = {key: row for row, key in enumerate(self.keys)}


class LogModel(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.lines = deque(maxlen=LOG_LIMIT)
        self.frozen = None
        self.pending = 0

    @property
    def visible(self):
        return self.lines if self.frozen is None else self.frozen

    def rowCount(self, parent=ROOT):
        return 0 if parent.isValid() else len(self.visible)

    def columnCount(self, parent=ROOT):
        return 5

    def display(self, row, col):
        event = self.visible[row]
        frame = event.frame
        if col == 0:
            return datetime.fromtimestamp(event.wall).strftime("%H:%M:%S.%f")[:-3]
        if col == 1:
            return "TX" if event.tx else "RX"
        if col == 2:
            return format_id(frame.key)
        if col == 3:
            return f"[{frame.dlc}]"
        return "RTR" if frame.remote_dlc is not None else frame.data.hex(" ").upper()

    def data(self, index, role=DISPLAY):
        if not index.isValid():
            return None
        col = index.column()
        if role == DISPLAY:
            return self.display(index.row(), col)
        if role == FOREGROUND:
            if col == 0:
                return QColor("#526377")
            if col == 1:
                return QColor("#0961c2" if self.visible[index.row()].tx else "#08753c")
        if role == ALIGNMENT and col in (1, 3):
            return CENTER

    def append(self, events):
        if not events:
            return
        if self.frozen is not None:
            self.lines.extend(events)
            self.pending += len(events)
            return
        limit = self.lines.maxlen
        if len(events) > limit:
            events = list(events)[-limit:]
        extra = len(self.lines) + len(events) - limit
        if extra > 0:
            self.beginRemoveRows(ROOT, 0, extra - 1)
            for _ in range(extra):
                self.lines.popleft()
            self.endRemoveRows()
        self.beginInsertRows(ROOT, len(self.lines), len(self.lines) + len(events) - 1)
        self.lines.extend(events)
        self.endInsertRows()

    def pause(self, enabled):
        if enabled == (self.frozen is not None):
            return
        if enabled:
            self.frozen = list(self.lines)
            return
        if not self.pending:
            self.frozen = None
            return

        # Only the tail of the snapshot may still be in the live log.
        kept = max(0, len(self.lines) - self.pending)
        removed = len(self.frozen) - kept
        if removed:
            self.beginRemoveRows(ROOT, 0, removed - 1)
            del self.frozen[:removed]
            self.endRemoveRows()
        self.beginInsertRows(ROOT, kept, len(self.lines) - 1)
        self.frozen = None
        self.pending = 0
        self.endInsertRows()

    def clear(self):
        self.beginResetModel()
        self.lines.clear()
        if self.frozen is not None:
            self.frozen.clear()
            self.pending = 0
        self.endResetModel()


class ReceiveDelegate(QStyledItemDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        # Let the changing byte's background fade over the row selection.
        if option.backgroundBrush.style() != Qt.BrushStyle.NoBrush:
            option.state &= ~QStyle.StateFlag.State_Selected


class FrameTable(QTableView):
    def keyPressEvent(self, event):
        if not event.matches(QKeySequence.StandardKey.Copy):
            return super().keyPressEvent(event)

        event.accept()
        # Read whole ranges without building a QModelIndex for every cell in a full log.
        rows = set()
        for block in self.selectionModel().selection():
            rows.update(range(block.top(), block.bottom() + 1))
        if not rows:
            return
        model = self.model()
        columns = [col for col in range(model.columnCount()) if not self.isColumnHidden(col)]
        lines = ("\t".join(str(model.display(row, col)) for col in columns) for row in sorted(rows))
        QApplication.clipboard().setText("\n".join(lines))


def make_table(model, widths, row_height):
    view = FrameTable()
    view.setModel(model)
    if isinstance(model, ReceiveModel):
        view.setItemDelegate(ReceiveDelegate(view))
    view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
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
        self.auto = QCheckBox("Auto-scroll")
        self.auto.setToolTip("Scroll to the latest frame")
        self.auto.setChecked(True)
        self.pause_button = QPushButton("Pause")
        self.pause_button.setCheckable(True)
        clear = QPushButton("Clear")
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
        self.pause_button.setText("Resume" if paused else "Pause")
        self.follow()

    def follow(self):
        if self.isVisible() and self.auto.isChecked() and self.model.frozen is None:
            self.table.scrollToBottom()

    def showEvent(self, event):
        super().showEvent(event)
        self.follow()
