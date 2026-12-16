import io
import os
import time
import unittest
from datetime import datetime
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QRect, Qt
from PySide6.QtTest import QTest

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

    def click_row(self, table, row, modifier=Qt.KeyboardModifier.NoModifier):
        self.app.processEvents()
        point = table.visualRect(table.model().index(row, 2)).center()
        QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, modifier, point)

    def copy_rows(self, table):
        QTest.keyClick(table, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        return self.app.clipboard().text()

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

    def test_receive_copy_tracks_selected_ids_across_insertions(self):
        panel = self.left
        panel.model.feed([rx("007", ""), rx("020", "FF"), rx("040", "04")])
        self.click_row(panel.table, 1)
        self.click_row(panel.table, 0, Qt.KeyboardModifier.ShiftModifier)
        last = panel.model.samples[(0x20, False)].event
        update = Event(parse_frame("020", "00 0A"), last.wall, last.arrival + 0.125)
        panel.model.feed([rx("00000007", "07"), rx("001", "01"), update, rx("021", "01")])
        copied = self.copy_rows(panel.table)
        self.assertEqual(
            [line.split("\t") for line in copied.split("\n")],
            [
                ["007", "0", *([""] * 8), "1", "—"],
                ["020", "2", "00", "0A", *([""] * 6), "2", "125"],
            ],
        )
        panel.table.clearSelection()
        self.app.clipboard().setText("unchanged")
        self.assertEqual(self.copy_rows(panel.table), "unchanged")

    def test_copy_independent_tables_in_display_order(self):
        wall = datetime(2026, 1, 1, 12, 34, 56, 789000).timestamp()
        tx = Event(parse_frame("00000001", "00 0B"), wall, 0, tx=True)
        for panel, identifier in [(self.left, "001"), (self.right, "002")]:
            event = Event(parse_frame(identifier, "0F"), wall, 0)
            panel.model.feed([event])
            self.click_row(panel.table, 0)
            panel.log.model.append([event, rx("333", "AA"), tx])
            self.click_row(panel.log.table, 2)
            self.click_row(panel.log.table, 0, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(
                self.copy_rows(panel.log.table),
                f"12:34:56.789\tRX\t{identifier}\t[1]\t0F\n12:34:56.789\tTX\t00000001\t[2]\t00 0B",
            )
        for panel, identifier in [(self.left, "001"), (self.right, "002")]:
            panel.table.setFocus()
            self.assertEqual(self.copy_rows(panel.table).split("\t")[0], identifier)
            self.assertEqual(len(panel.log.table.selectionModel().selectedRows()), 2)

    def test_log_selection_survives_pause_and_expires_with_frames(self):
        log = self.right.log
        repeated = rx("001", "00")
        log.model.append([repeated, rx("002", "02"), repeated])
        self.click_row(log.table, 0)
        self.click_row(log.table, 2, Qt.KeyboardModifier.ControlModifier)
        log.pause_button.click()
        log.model.append([repeated] * (LOG_LIMIT - 2))
        log.table.setFocus()
        self.assertEqual(len(self.copy_rows(log.table).splitlines()), 2)
        log.pause_button.click()
        self.assertEqual([i.row() for i in log.table.selectionModel().selectedRows()], [1])
        log.model.append([repeated])
        self.assertEqual([i.row() for i in log.table.selectionModel().selectedRows()], [0])
        log.model.append([repeated])
        self.assertFalse(log.table.selectionModel().hasSelection())

    def test_copy_full_log_and_clear_while_paused(self):
        log = self.left.log
        log.model.append([rx("001", "00")] * (LOG_LIMIT - 1) + [rx("002", "0A")])
        log.table.setFocus()
        QTest.keyClick(log.table, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        lines = self.copy_rows(log.table).splitlines()
        self.assertEqual(len(lines), LOG_LIMIT)
        self.assertTrue(lines[0].endswith("\tRX\t001\t[1]\t00"))
        self.assertTrue(lines[-1].endswith("\tRX\t002\t[1]\t0A"))
        log.pause_button.click()
        log.model.append([rx("003", "FF")])
        log.model.clear()
        log.pause_button.click()
        self.assertFalse(log.table.selectionModel().hasSelection())
        self.assertEqual(log.model.rowCount(), 0)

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
