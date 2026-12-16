"""Classic CAN frames, input validation and per-ID receive statistics."""

import re
from dataclasses import dataclass, field

Key = tuple[int, bool]  # An extended ID can have the same numeric value as a standard ID.
FADE_SECONDS = 0.5
LOG_LIMIT = 10_000


def format_id(key: Key) -> str:
    number, extended = key
    return f"{number:08X}" if extended else f"{number:03X}"


def parse_id(text: str) -> Key:
    digits = text.strip().lower().removeprefix("0x")
    if not re.fullmatch("[0-9a-f]{1,8}", digits) or int(digits, 16) > 0x1FFFFFFF:
        raise ValueError("Enter a hexadecimal ID from 0 to 1FFFFFFF.")
    number = int(digits, 16)
    return number, number > 0x7FF or len(digits) == 8


@dataclass(frozen=True, slots=True)
class Frame:
    key: Key
    data: bytes
    ticks: int | None = None  # 32-bit hardware timestamp, 100 µs per tick
    remote_dlc: int | None = None

    @property
    def dlc(self) -> int:
        return len(self.data) if self.remote_dlc is None else self.remote_dlc


def parse_frame(identifier: str, text: str) -> Frame:
    key = parse_id(identifier)
    try:
        data = bytes.fromhex(text)
    except ValueError:
        raise ValueError("Enter data in hexadecimal pairs, e.g. 01 A0 FF.") from None
    if len(data) > 8:
        raise ValueError("A Classic CAN frame holds up to 8 bytes.")
    return Frame(key, data)


def decode(data: bytes, positions: tuple[int, ...], little: bool, signed: bool):
    """Positions are always in D0..D7 order, regardless of selection order."""
    if not positions or any(i >= len(data) for i in positions):
        return None
    raw = bytes(data[i] for i in positions)
    if little:
        raw = raw[::-1]
    return "0x" + raw.hex().upper(), str(int.from_bytes(raw, "big", signed=signed))


@dataclass(frozen=True, slots=True)
class Event:
    frame: Frame
    wall: float
    arrival: float
    tx: bool = False


@dataclass(slots=True)
class Sample:
    event: Event
    count: int = 1
    period_ms: float | None = None
    changed: list[float] = field(default_factory=lambda: [-1.0] * 8)

    def update(self, event: Event) -> list[int]:
        old, new = self.event.frame, event.frame
        if old.ticks is not None and new.ticks is not None:
            self.period_ms = ((new.ticks - old.ticks) & 0xFFFFFFFF) / 10
        else:
            self.period_ms = (event.arrival - self.event.arrival) * 1000
        updated = []
        for i, value in enumerate(new.data):
            if i >= len(old.data) or old.data[i] != value:
                self.changed[i] = event.arrival
                updated.append(i)
        self.event = event
        self.count += 1
        return updated
