import time
import unittest
from unittest.mock import MagicMock, patch

from canalystii import protocol

from can_core import parse_frame
from demo import DemoDevice
from transport import State, UsbDevice, Worker


class UsbTests(unittest.TestCase):
    def test_real_driver_with_emulated_usb_packets(self):
        # Exercise the actual canalystii library with just the PyUSB endpoint stubbed.
        device = MagicMock()
        config = device.get_active_configuration.return_value
        config.bConfigurationValue = 1
        interface = MagicMock()
        interface.endpoints.return_value = range(12)
        config.interfaces.return_value = [interface]
        device.product = "Chuangxin Tech USBCAN/CANalyst-II"
        writes = []
        device.write.side_effect = lambda ep, data: writes.append((ep, bytes(data)))
        with patch("usb.core.find", return_value=[device]):
            adapter = UsbDevice()
        adapter.init(0, bitrate=1_000_000)
        adapter.init(1, bitrate=250_000)
        self.assertEqual([ep for ep, _ in writes], [2, 2, 4, 4])
        self.assertEqual(protocol.InitCommand.from_buffer_copy(writes[0][1]).timing0, 0)
        self.assertEqual(protocol.InitCommand.from_buffer_copy(writes[2][1]).timing0, 1)
        adapter.write(0, parse_frame("00000123", "AA 00 FF"))
        adapter.write(1, parse_frame("123", ""))
        self.assertEqual([ep for ep, _ in writes[-2:]], [1, 3])
        msg = protocol.MessageBuffer.from_buffer_copy(writes[-2][1]).messages[0]
        self.assertEqual(
            (msg.extended, msg.can_id, msg.data_len, bytes(msg.data[:3])),
            (True, 0x123, 3, b"\xaa\x00\xff"),
        )
        empty = protocol.MessageBuffer.from_buffer_copy(writes[-1][1]).messages[0]
        self.assertFalse(empty.extended)
        self.assertEqual(empty.data_len, 0)
        rx = protocol.MessageBuffer(count=2)
        rx.messages[0] = protocol.Message(
            can_id=0x181, timestamp=321, time_flag=1, data_len=2, data=(2, 3, 4)
        )
        rx.messages[1] = protocol.Message(can_id=0x300, remote=True, data_len=8)
        device.read.side_effect = [
            bytearray(protocol.MessageStatusResponse(rx_pending=2)),
            bytearray(rx),
        ]
        frames = list(adapter.read(1))
        self.assertEqual([arg.args[0] for arg in device.read.call_args_list], [0x84, 0x83])
        self.assertEqual((frames[0].ticks, frames[0].data), (321, b"\x02\x03"))
        self.assertEqual((frames[1].remote_dlc, frames[1].data), (8, b""))
        adapter.stop(0)
        adapter.stop(1)
        self.assertEqual([ep for ep, _ in writes[-2:]], [2, 4])
        with patch("usb.util.dispose_resources") as dispose:
            adapter.close()
            dispose.assert_called_once_with(device)


def wait_until(check):
    end = time.monotonic() + 3
    while not check():
        if time.monotonic() > end:
            raise AssertionError("Worker did not reach requested state")
        time.sleep(0.003)


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.device = MagicMock(wraps=DemoDevice())
        self.worker = Worker(lambda: self.device)
        self.worker.start()
        self.frame = parse_frame("123", "01 02")

    def tearDown(self):
        self.worker.shutdown()
        self.worker.join(3)
        self.assertFalse(self.worker.is_alive())

    def connect(self, ch):
        self.worker.connect_port(ch, [1_000_000, 250_000][ch])
        wait_until(lambda: self.worker.take(ch).state == State.ON)

    def count(self, ch):
        return sum(arg.args[0] == ch for arg in self.device.write.call_args_list)

    def test_independent_connections_and_send(self):
        self.assertFalse(self.worker.transmit(0, self.frame))
        self.connect(0)
        self.connect(1)
        self.device.init.assert_any_call(0, bitrate=1_000_000)
        self.device.init.assert_any_call(1, bitrate=250_000)
        self.assertTrue(self.worker.transmit(0, self.frame))
        self.assertTrue(self.worker.transmit(1, self.frame, 12))
        self.assertFalse(self.worker.transmit(1, self.frame))
        wait_until(lambda: self.count(1) >= 3)
        self.assertEqual(self.count(0), 1)
        self.worker.disconnect_port(0)
        wait_until(lambda: self.worker.take(0).state == State.OFF)
        self.device.close.assert_not_called()
        self.assertTrue(self.worker.take(1).repeating)
        self.worker.stop_repeat(1)
        wait_until(lambda: not self.worker.take(1).repeating)
        time.sleep(0.02)
        stopped = self.count(1)
        time.sleep(0.04)
        self.assertEqual(self.count(1), stopped)
        self.worker.disconnect_port(1)
        wait_until(lambda: self.worker.take(1).state == State.OFF)
        self.device.close.assert_called_once()

    def test_no_replay_on_reconnect(self):
        self.connect(0)
        self.worker.transmit(0, self.frame, 10)
        wait_until(lambda: self.count(0) >= 2)
        self.worker.disconnect_port(0)
        wait_until(lambda: self.worker.take(0).state == State.OFF)
        before = self.count(0)
        self.connect(0)
        time.sleep(0.05)
        self.assertFalse(self.worker.take(0).repeating)
        self.assertEqual(before, self.count(0))

    def test_transport_error_cancels_repeat(self):
        self.connect(0)
        self.connect(1)
        self.device.write.side_effect = OSError("USB disconnected")
        with self.assertLogs("transport", level="ERROR"):
            self.worker.transmit(0, self.frame, 10)
            wait_until(lambda: self.worker.take(0).state == State.OFF)
        update = self.worker.take(0)
        self.assertIn("USB disconnected", update.error)
        self.assertFalse(update.repeating)
        self.assertEqual(self.worker.take(1).state, State.ON)

    def test_no_device(self):
        self.device.init.side_effect = ValueError("No Canalyst-II USB device found")
        with self.assertLogs("transport", level="ERROR"):
            self.worker.connect_port(0, 500_000)
            wait_until(lambda: self.worker.take(0).state == State.OFF)
        self.assertIn("04d8:0053", self.worker.take(0).error)
        self.assertFalse(self.worker.transmit(0, self.frame))
