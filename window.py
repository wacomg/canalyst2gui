"""Two independent channel panels sharing a single CANalyst-II device."""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from analyzer import Analyzer
from can_core import parse_frame, parse_id
from tables import LogView, ReceiveModel, make_table
from transport import BITRATES, State, Worker

DEFAULT_REFRESH_HZ = 25


def label(text, name):
    widget = QLabel(text)
    widget.setObjectName(name)
    return widget


def button(text, name):
    widget = QPushButton(text)
    widget.setObjectName(name)
    return widget


def panel():
    widget = QFrame()
    widget.setObjectName("panel")
    return widget


class Transmitter(QFrame):
    def __init__(self, channel, worker):
        super().__init__()
        self.channel = channel
        self.worker = worker
        self.setObjectName("panel")
        self.online = self.repeating = self.pending = False
        grid = QGridLayout(self)
        grid.setContentsMargins(12, 7, 12, 10)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        grid.addWidget(label("Transmit", "section"), 0, 0, 1, 2)
        self.warning = label("", "warning")
        self.warning.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        grid.addWidget(self.warning, 0, 2, 1, 5)
        self.identifier = QLineEdit()
        self.identifier.setPlaceholderText("ID")
        self.identifier.setFixedWidth(108)
        self.identifier.setToolTip(
            "IDs up to 7FF use STD. Larger IDs or exactly eight hex digits use EXT."
        )
        self.format = label("—", "format")
        self.format.setFixedWidth(36)
        self.data = QLineEdit()
        self.data.setPlaceholderText("00 11 22 33 44 55 66 77")
        self.data.setToolTip("Enter 0–8 bytes in hexadecimal, with or without spaces.")
        self.data.setMinimumWidth(240)
        self.send = button("Send", "send")
        self.send.setToolTip("Send one frame")
        self.period = QSpinBox()
        self.period.setRange(1, 60_000)
        self.period.setKeyboardTracking(False)
        self.period.setValue(100)
        self.period.setMinimumWidth(102)
        self.period.setToolTip("Time between transmissions in milliseconds")
        self.start = button("Start", "start")
        self.start.setMinimumWidth(92)
        self.start.setCheckable(True)
        self.start.setToolTip("Start or stop periodic transmission")
        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.VLine)
        grid.addWidget(divider, 1, 4, 2, 1)
        grid.addWidget(label("ID (HEX)", "field"), 1, 0, 1, 2)
        grid.addWidget(label("DATA (HEX)", "field"), 1, 2)
        grid.addWidget(label("Period (ms)", "field"), 1, 5)
        for col, widget in enumerate(
            (self.identifier, self.format, self.data, self.send, None, self.period, self.start)
        ):
            if widget is not None:
                grid.addWidget(widget, 2, col)
        grid.setColumnStretch(2, 1)
        self.identifier.textChanged.connect(self.validate)
        self.data.textChanged.connect(self.validate)
        self.send.clicked.connect(self.send_once)
        self.start.clicked.connect(self.toggle_repeat)
        self.validate()

    def validate(self):
        self.frame = None
        self.format.setText("—")
        error = ""
        if self.identifier.text().strip():
            try:
                key = parse_id(self.identifier.text())
                self.format.setText("EXT" if key[1] else "STD")
                self.frame = parse_frame(self.identifier.text(), self.data.text())
            except ValueError as exc:
                error = str(exc)
        self.warning.setText(error)
        self.warning.setToolTip(error)
        ready = self.online and self.frame is not None and not self.pending
        self.send.setEnabled(ready and not self.repeating)
        self.start.setEnabled(ready or self.repeating)

    def status(self, online, repeating, pending):
        if (online, repeating, pending) == (self.online, self.repeating, self.pending):
            return
        self.online, self.repeating, self.pending = online, repeating, pending
        self.start.setChecked(repeating)
        self.start.setText("Stop" if repeating else "Start")
        for editor in (self.identifier, self.data, self.period):
            editor.setEnabled(not repeating)
        self.validate()

    def send_once(self):
        if self.frame and self.worker.transmit(self.channel, self.frame):
            self.status(True, False, True)

    def toggle_repeat(self):
        if self.repeating:
            self.worker.stop_repeat(self.channel)
            self.status(self.online, False, False)
        elif self.frame and self.worker.transmit(self.channel, self.frame, self.period.value()):
            self.status(True, True, False)
        else:
            self.start.setChecked(False)


class ChannelPanel(QWidget):
    def __init__(self, channel, worker):
        super().__init__()
        self.channel = channel
        self.worker = worker
        self.session = self.rx = self.tx = 0
        self.state = None
        self.error = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        bar = panel()
        controls = QHBoxLayout(bar)
        controls.setContentsMargins(13, 7, 13, 7)
        controls.setSpacing(14)
        controls.addWidget(label(f"CAN{channel + 1}", "channel"))
        self.lamp = label("●", "lamp")
        controls.addWidget(self.lamp)
        self.bitrate = QComboBox()
        for speed in BITRATES:
            self.bitrate.addItem(f"{speed / 1000:g} kbit/s", speed)
        self.bitrate.setCurrentIndex(self.bitrate.findData([1_000_000, 250_000][channel]))
        self.bitrate.setMinimumWidth(148)
        controls.addWidget(self.bitrate)
        self.connection = button("Connect", "connection")
        self.connection.setMinimumWidth(148)
        self.connection.setCheckable(True)
        self.connection.clicked.connect(self.toggle_connection)
        controls.addWidget(self.connection)
        controls.addStretch()
        self.counter = label("RX  0     TX  0", "counter")
        self.counter.setToolTip(
            "TX counts frames sent to the adapter. CAN ACK status is unavailable."
        )
        controls.addWidget(self.counter)
        layout.addWidget(bar)
        receive = panel()
        rx_box = QVBoxLayout(receive)
        rx_box.setContentsMargins(9, 5, 9, 8)
        rx_box.setSpacing(4)
        heading = QHBoxLayout()
        heading.addWidget(label("Receive", "section"))
        self.message = label("", "warning")
        self.message.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        heading.addWidget(self.message, 1)
        rx_box.addLayout(heading)
        self.model = ReceiveModel()
        self.table = make_table(self.model, [106, 52, *([0] * 8), 99, 100], 26)
        self.table.setAlternatingRowColors(True)
        rx_box.addWidget(self.table)
        layout.addWidget(receive, 6)
        self.tabs = QTabWidget()
        self.log = LogView()
        self.analyzer = Analyzer(self.model)
        self.tabs.addTab(self.log, "Log")
        self.tabs.addTab(self.analyzer, "Analyzer")
        self.tabs.setMinimumHeight(235)
        layout.addWidget(self.tabs, 5)
        self.transmitter = Transmitter(channel, worker)
        layout.addWidget(self.transmitter)
        self.tick()

    def toggle_connection(self):
        if self.state == State.ON:
            self.worker.disconnect_port(self.channel)
        elif self.state == State.OFF:
            self.worker.connect_port(self.channel, self.bitrate.currentData())
        self.tick()

    def set_status(self, update):
        if self.state != update.state or self.error != update.error:
            self.state, self.error = update.state, update.error
            online = self.state == State.ON
            self.connection.setText(
                {
                    State.ON: "Disconnect",
                    State.OFF: "Connect",
                    State.OPENING: "Connecting…",
                    State.CLOSING: "Disconnecting…",
                }[self.state]
            )
            self.connection.setChecked(online)
            self.connection.setEnabled(self.state in (State.ON, State.OFF))
            self.bitrate.setEnabled(self.state == State.OFF)
            color = "#d93d47" if self.error else "#109740" if online else "#8994a2"
            self.lamp.setStyleSheet(f"color: {color}")
        warning = self.error
        if update.lost:
            warning += f"  Events dropped by the application: {update.lost}"
        if self.message.text() != warning:
            self.message.setText(warning)
            self.message.setToolTip(warning)
        self.transmitter.status(self.state == State.ON, update.repeating, update.pending)

    def tick(self):
        update = self.worker.take(self.channel)
        self.set_status(update)
        if update.session != self.session:
            self.session = update.session
            self.rx = self.tx = 0
            self.counter.setText("RX  0     TX  0")
            self.model.clear()
            self.analyzer.refresh(True)
            self.log.pause_button.setChecked(False)
            self.log.model.clear()
        events = update.events
        new_keys = self.model.feed(events)
        if events:
            sent = sum(e.tx for e in events)
            self.rx += len(events) - sent
            self.tx += sent
            self.counter.setText(f"RX  {self.rx}     TX  {self.tx}")
            self.log.model.append(events)
            self.log.follow()
            self.analyzer.refresh(new_keys)


class MainWindow(QMainWindow):
    def __init__(self, worker: Worker, demo=False, refresh_hz: int = DEFAULT_REFRESH_HZ):
        super().__init__()
        self.worker = worker
        self.setWindowTitle("CANalyst-II — CAN Monitor" + ("   [DEMO • no USB]" if demo else ""))
        content = QWidget()
        content.setObjectName("workspace")
        content.setMinimumSize(1690, 730)
        layout = QHBoxLayout(content)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(14)
        self.panels = [ChannelPanel(ch, worker) for ch in range(2)]
        for widget in self.panels:
            layout.addWidget(widget, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(content)
        self.setCentralWidget(scroll)
        available = self.screen().availableGeometry()
        self.resize(min(1800, available.width()), min(800, available.height()))
        self.move(available.center() - self.rect().center())
        self.timer = QTimer(self)
        self.timer.setInterval(round(1000 / refresh_hz))
        for widget in self.panels:
            self.timer.timeout.connect(widget.tick)
        self.timer.start()

    def closeEvent(self, event):
        self.timer.stop()
        self.worker.shutdown()
        if self.worker.is_alive():
            self.setEnabled(False)
            event.ignore()
            QTimer.singleShot(30, self.close)
        else:
            event.accept()
