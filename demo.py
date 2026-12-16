"""Deterministic traffic generator for GUI checks without any USB access."""

import time

from can_core import Frame


class DemoDevice:
    TRAFFIC = (
        (
            (0x181, 10, "00 12 AF 00 01 00 00 00", 2),
            (0x183, 10, "37 16 20 00 34 00 00 00", 4),
            (0x281, 20, "FF 03 00 12", 1),
            (0x283, 20, "21 00 0F 00", 2),
            (0x381, 50, "01 00 42 00 00 00 00 00", 2),
            (0x383, 50, "34 00 A8 01 00 00 00 00", 0),
            (0x701, 1000, "05", None),
            (0x703, 1000, "05", None),
        ),
        (
            (0x101, 20, "34 02 00 1C 00 00 0A 00", 0),
            (0x102, 20, "00 11 22 33 44 55 66 77", 5),
            (0x201, 40, "AA BB CC DD", 3),
            (0x202, 40, "01 00 10 00", 2),
            (0x301, 100, "55 00 00 00 00 00 00 00", 0),
            (0x302, 100, "12 34 56 78 9A BC DE F0", 3),
            (0x401, 500, "0F", 0),
            (0x402, 500, "01", None),
        ),
    )

    def __init__(self):
        self.start = {}

    def init(self, channel, bitrate):
        self.clear_rx_buffer(channel)

    def clear_rx_buffer(self, channel):
        self.start[channel] = (time.monotonic(), -1)

    def stop(self, channel):
        self.start.pop(channel, None)

    def close(self):
        self.start.clear()

    def write(self, channel, frame):
        pass  # The worker logs the simulated TX. No echo or physical output.

    def read(self, channel):
        start, previous = self.start[channel]
        now = int((time.monotonic() - start) * 1000)
        self.start[channel] = (start, now)
        events = []
        for number, period, payload, index in self.TRAFFIC[channel]:
            first = (max(previous, now - 1000) // period + 1) * period
            for ms in range(first, now + 1, period):
                data = bytearray.fromhex(payload)
                if index is not None:
                    data[index] = (data[index] + ms // (220 + number % 7 * 70)) % 256
                events.append(Frame((number, False), bytes(data), ms * 10))
        return sorted(events, key=lambda item: item.ticks)
