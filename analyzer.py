"""Three independent choices of ID, byte subset, byte order and signedness."""

from PySide6.QtCore import QSignalBlocker, QStringListModel, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from can_core import decode, format_id, parse_id


class Number(QLabel):
    """Fit a full 64-bit result without moving the other columns."""

    def __init__(self, decimal=False):
        super().__init__("—")
        self.preferred = 26 if decimal else 17
        self.setObjectName("decimal" if decimal else "hex")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

    def show_value(self, text):
        if self.text() != text:
            self.setText(text)
            self.setToolTip(text)
            self.fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def fit(self):
        font = self.font()
        for size in range(self.preferred, 7, -1):
            font.setPixelSize(size)
            if QFontMetrics(font).horizontalAdvance(self.text()) <= self.width() - 4:
                break
        if font != self.font():
            self.setFont(font)


class AnalyzerRow:
    def __init__(self, grid, row, samples, ids):
        self.samples = samples
        self.identifier = QComboBox()
        self.identifier.setObjectName("identifier")
        self.identifier.setMinimumWidth(111)
        self.identifier.setModel(ids)
        self.identifier.setToolTip("Select a received ID. Choose the dash to disable this row.")
        grid.addWidget(self.identifier, row, 0)
        self.buttons = []
        for i in range(8):
            button = QPushButton("—")
            button.setCheckable(True)
            button.setObjectName("byte")
            button.setToolTip(f"D{i}")
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.clicked.connect(self.refresh)
            self.buttons.append(button)
            grid.addWidget(button, row, i + 1)
        self.order = QComboBox()
        self.order.addItems(["LE", "BE"])
        self.order.setToolTip(
            "LE reads the least significant byte first. BE reads the most significant byte first."
        )
        self.signed = QCheckBox()
        self.signed.setToolTip("Interpret the selected bytes as a signed integer")
        self.hex = Number()
        self.dec = Number(decimal=True)
        grid.addWidget(self.order, row, 9)
        grid.addWidget(self.signed, row, 10, Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(self.hex, row, 11)
        grid.addWidget(self.dec, row, 12)
        self.identifier.currentIndexChanged.connect(self.select)
        self.order.currentIndexChanged.connect(self.refresh)
        self.signed.toggled.connect(self.refresh)
        self.refresh()

    def select(self):
        for button in self.buttons:
            button.setChecked(False)
        self.refresh()

    def refresh(self):
        key = (
            parse_id(self.identifier.currentText()) if self.identifier.currentIndex() > 0 else None
        )
        sample = self.samples.get(key)
        data = sample.event.frame.data if sample else b""
        for i, button in enumerate(self.buttons):
            button.setEnabled(i < len(data))
            button.setText(f"{data[i]:02X}" if i < len(data) else "—")
        positions = tuple(i for i, button in enumerate(self.buttons) if button.isChecked())
        result = decode(data, positions, self.order.currentIndex() == 0, self.signed.isChecked())
        hexadecimal, decimal = result or ("—", "—")
        self.hex.show_value(hexadecimal)
        self.dec.show_value(decimal)


class Analyzer(QWidget):
    def __init__(self, model):
        super().__init__()
        self.model = model
        grid = QGridLayout(self)
        grid.setContentsMargins(9, 8, 9, 8)
        grid.setHorizontalSpacing(5)
        grid.setVerticalSpacing(6)
        headers = ["ID (HEX)", *(f"D{i}" for i in range(8)), "Order", "Signed", "HEX", "DEC"]
        for i, title in enumerate(headers):
            label = QLabel(title)
            label.setObjectName("column")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(label, 0, i)
        for i in range(1, 9):
            grid.setColumnStretch(i, 10)
        grid.setColumnStretch(11, 33)
        grid.setColumnStretch(12, 37)
        self.ids = QStringListModel(["—"], self)
        self.rows = [AnalyzerRow(grid, i, model.samples, self.ids) for i in (1, 2, 3)]
        for i in (1, 2, 3):
            grid.setRowStretch(i, 1)

    def refresh(self, new_keys=False):
        if new_keys:
            # Keep selections (including STD vs EXT) while new IDs are inserted.
            selected = [row.identifier.currentText() for row in self.rows]
            blockers = [QSignalBlocker(row.identifier) for row in self.rows]
            self.ids.setStringList(["—", *map(format_id, self.model.keys)])
            for row, text in zip(self.rows, selected):
                index = row.identifier.findText(text)
                row.identifier.setCurrentIndex(max(0, index))
                if index < 0:
                    row.select()
            for blocker in blockers:
                blocker.unblock()
        if self.isVisible():
            for row in self.rows:
                row.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
