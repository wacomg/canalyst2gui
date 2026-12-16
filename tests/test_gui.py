import io
import os
import time
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QRect, Qt

from can_core import LOG_LIMIT, Event, parse_frame
from demo import DemoDevice
from main import make_app, parse_args
from tables import LogModel
from transport import State, Worker
from window import MainWindow


def rx(identifier, data):
    return Event(parse_frame(identifier, data), time.time(), time.monotonic())


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = make_app()

    def setUp(self):
        self.worker = Worker(DemoDevice)
        with patch.object(MainWindow, "screen") as screen:
            screen.return_value.availableGeometry.return_value = QRect(0, 0, 1920, 1080)
            self.window = MainWindow(self.worker, True)
        self.window.show()
        self.app.processEvents()
        self.left, self.right = self.window.panels

    def tearDown(self):
        self.window.close()
        self.wait(lambda: not self.worker.is_alive() and not self.window.isVisible())
        self.window.deleteLater()
        self.app.processEvents()

    def wait(self, predicate):
        limit = time.monotonic() + 3
        while not predicate():
            self.app.processEvents()
            time.sleep(0.005)
            if time.monotonic() > limit:
                self.fail("GUI timeout")

    def test_refresh_rate(self):
        self.assertEqual(parse_args([]).refresh_hz, 25)
        self.assertEqual(self.window.timer.interval(), 40)
        for hz, ms in [(1, 1000), (50, 20), (60, 17), (1000, 1)]:
            with self.subTest(hz=hz):
                args = parse_args(["--demo", "--refresh-hz", str(hz)])
                self.assertTrue(args.demo)
                window = MainWindow(Worker(DemoDevice), args.demo, refresh_hz=args.refresh_hz)
                self.assertEqual(window.timer.interval(), ms)
                window.close()
                window.deleteLater()

    def test_invalid_refresh_rate(self):
        for value in ("0", "-10", "1001", "1.5", "abc"):
            with self.subTest(value=value), patch("sys.stderr", new_callable=io.StringIO) as errors:
                with self.assertRaises(SystemExit) as exc:
                    parse_args(["--refresh-hz", value])
                self.assertEqual(exc.exception.code, 2)
                self.assertIn("--refresh-hz", errors.getvalue())

    def test_layout(self):
        self.assertEqual(self.window.size().toTuple(), (1800, 800))
        self.assertEqual(self.window.centralWidget().horizontalScrollBar().maximum(), 0)
        for p in self.window.panels:
            self.assertEqual(p.tabs.count(), 2)
            self.assertFalse(p.transmitter.send.isEnabled())
            self.assertEqual(p.table.horizontalScrollBar().maximum(), 0)
            self.assertEqual(p.tabs.currentWidget(), p.log)
        self.left.tabs.setCurrentIndex(1)
        self.assertTrue(self.left.analyzer.isVisible())
        self.assertTrue(self.right.log.isVisible())

    def test_english_controls_and_validation(self):
        self.assertIn("[DEMO • no USB]", self.window.windowTitle())
        for panel in self.window.panels:
            self.assertEqual(panel.connection.text(), "Connect")
            self.assertEqual([panel.tabs.tabText(i) for i in range(2)], ["Log", "Analyzer"])
            self.assertEqual(panel.log.auto.text(), "Auto-scroll")
            panel.log.pause_button.click()
            self.assertEqual(panel.log.pause_button.text(), "Resume")
            panel.log.pause_button.click()
            self.assertEqual(panel.log.pause_button.text(), "Pause")
            self.assertEqual(panel.transmitter.send.text(), "Send")
            panel.transmitter.identifier.setText("XYZ")
            self.assertIn("hexadecimal ID", panel.transmitter.warning.text())

    def test_three_rows_preserve_selection_after_sort(self):
        p = self.left
        p.tabs.setCurrentIndex(1)

        def feed(*events):
            p.analyzer.refresh(p.model.feed(events))

        feed(rx("181", "00 12 AF 00 01 00 00 00"))
        a, b, c = p.analyzer.rows
        for i, row in enumerate([a, b, c]):
            row.identifier.setCurrentIndex(1)
            row.buttons[2 * i + 1].click()
            row.buttons[2 * i].click()
        self.assertEqual([r.dec.text() for r in (a, b, c)], ["4608", "175", "1"])
        b.order.setCurrentIndex(1)
        b.signed.click()
        self.assertEqual(b.dec.text(), str(0xAF00 - 65536))
        feed(rx("00000181", "0A"), rx("001", "12"), rx("181", "20 00"))
        self.assertEqual([r.identifier.currentText() for r in (a, b, c)], ["181"] * 3)
        self.assertEqual([r.dec.text() for r in (a, b, c)], ["32", "—", "—"])
        self.assertFalse(b.buttons[3].isEnabled())
        feed(rx("181", "00 12 AF 00 03 00"))
        self.assertEqual(c.dec.text(), "3")
        c.identifier.setCurrentText("00000181")
        c.buttons[0].click()
        self.assertEqual(c.dec.text(), "10")
        self.assertEqual(p.model.rowCount(), 3)
        self.assertEqual(self.right.model.rowCount(), 0)

    def test_changed_byte_survives_batch_and_fades(self):
        model = self.left.model
        model.feed([rx("123", data) for data in ["01 02", "01 05", "01 02"]])
        role = Qt.ItemDataRole.BackgroundRole
        self.assertIsNone(model.data(model.index(0, 2), role))
        self.assertIsNotNone(model.data(model.index(0, 3), role))
        with patch("tables.time.monotonic", return_value=time.monotonic() + 1):
            self.assertIsNone(model.data(model.index(0, 3), role))

    def test_log_pause_and_history_limit(self):
        model = LogModel()
        first = rx("181", "01")
        last = rx("182", "02")
        model.append([first])
        model.pause(True)
        model.append([last] * LOG_LIMIT)
        self.assertEqual(model.rowCount(), 1)
        self.assertIs(model.visible[0], first)
        model.pause(False)
        self.assertEqual(model.rowCount(), LOG_LIMIT)
        self.assertIs(model.visible[0], last)
        model.clear()
        self.assertEqual(model.rowCount(), 0)

    def test_full_demo_interaction(self):
        self.worker.start()
        a, b = self.left, self.right
        a.connection.click()
        b.connection.click()
        self.wait(lambda: a.rx > 0 and b.rx > 0)
        self.assertEqual(a.connection.text(), "Disconnect")
        self.assertEqual(a.model.rowCount(), 8)
        self.assertEqual(b.model.rowCount(), 8)
        a.log.pause_button.click()
        frozen = a.log.model.rowCount()
        self.wait(lambda: a.rx > frozen)
        self.assertEqual(a.log.model.rowCount(), frozen)
        a.log.pause_button.click()
        self.assertEqual(a.log.model.rowCount(), a.rx)
        b.tabs.setCurrentIndex(1)
        tx = b.transmitter
        tx.identifier.setText("20000000")
        self.assertFalse(tx.start.isEnabled())
        tx.identifier.setText("00000601")
        self.assertEqual(tx.format.text(), "EXT")
        tx.data.setText("00" * 9)
        self.assertFalse(tx.send.isEnabled())
        tx.data.setText("00 FF")
        self.assertTrue(tx.send.isEnabled())
        tx.send.click()
        self.wait(lambda: b.tx == 1)
        self.assertEqual(a.tx, 0)
        self.assertTrue(any(e.tx for e in b.log.model.lines))
        tx.period.setValue(20)
        tx.start.click()
        self.wait(lambda: b.tx >= 3)
        self.assertEqual(tx.start.text(), "Stop")
        self.assertFalse(tx.identifier.isEnabled())
        a.connection.click()
        self.wait(lambda: a.state == State.OFF)
        self.assertEqual(b.state, State.ON)
        self.assertTrue(tx.repeating)
        b.connection.click()
        self.wait(lambda: b.state == State.OFF)
        self.assertFalse(tx.repeating)
        self.assertFalse(tx.start.isEnabled())
        self.assertEqual(tx.start.text(), "Start")
