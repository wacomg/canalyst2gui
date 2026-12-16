import unittest

from can_core import Event, Frame, Sample, decode, format_id, parse_frame, parse_id


class FrameTests(unittest.TestCase):
    def test_standard_and_extended(self):
        for value in ("0", "123", "0x7ff", "000123"):
            self.assertEqual(parse_id(value), (int(value, 16), False))
        for value in ("800", "18FF0123", "00000123", "0x00000000", "1fffffff"):
            self.assertEqual(parse_id(value), (int(value, 16), True))
        self.assertEqual(format_id((0x123, True)), "00000123")
        self.assertEqual(format_id((1, False)), "001")

    def test_invalid_id(self):
        for value in ("", "0x", "-1", "0x20000000", "000000001", "123Z"):
            with self.assertRaises(ValueError):
                parse_id(value)

    def test_payload(self):
        self.assertEqual(
            parse_frame("601", "4041 60 00 00 00 00 00").data,
            bytes.fromhex("40 41 60 00 00 00 00 00"),
        )
        self.assertEqual(parse_frame("000", "").dlc, 0)
        for text in ("001", "1 2", "GG", "00" * 9):
            with self.assertRaises(ValueError):
                parse_frame("123", text)

    def test_byte_selection(self):
        data = bytes.fromhex("34 00 02 FF")
        self.assertEqual(decode(data, (0, 2), True, False), ("0x0234", "564"))
        self.assertEqual(decode(data, (0, 2), False, False), ("0x3402", "13314"))
        self.assertEqual(decode(data, (2, 3), True, True), ("0xFF02", "-254"))
        self.assertEqual(decode(data, (3,), False, True), ("0xFF", "-1"))
        self.assertIsNone(decode(data, (), True, True))
        self.assertIsNone(decode(data, (1, 5), True, False))
        self.assertEqual(decode(b"\xff" * 8, tuple(range(8)), True, False)[1], str(2**64 - 1))

    def test_wrap_and_transient(self):
        key = (0x181, False)
        sample = Sample(Event(Frame(key, b"A", 0xFFFFFFF0), 1.0, 1.0))
        sample.update(Event(Frame(key, b"B", 0x54), 1.0, 1.0))
        self.assertEqual(sample.period_ms, 10)
        sample.update(Event(Frame(key, b"A", 0xB8), 1.0, 1.0))
        self.assertEqual(sample.count, 3)
        self.assertEqual(sample.changed[0], 1.0)
        self.assertEqual(sample.changed[1], -1.0)
