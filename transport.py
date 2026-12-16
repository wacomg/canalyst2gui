"""One USB owner for both channels. No Qt calls from the polling thread."""

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from enum import Enum, auto

import canalystii
import usb.core
import usb.util
from canalystii.device import TIMINGS

from can_core import LOG_LIMIT, Event, Frame

logger = logging.getLogger(__name__)
BITRATES = sorted(TIMINGS)
POLL_SECONDS = 0.005


class UsbDevice(canalystii.CanalystDevice):
    """Explicitly release the shared USB handle, including after hot unplug."""

    def __del__(self):
        # The 0.1 driver resets the whole USB device in __del__, even on failed
        # construction. Let PyUSB release its own resources instead.
        pass

    def close(self):
        usb.util.dispose_resources(self._dev)

    def read(self, channel):
        for msg in self.receive(channel):
            if not 0 <= msg.data_len <= 8:
                raise ValueError(f"The adapter returned an invalid DLC ({msg.data_len}).")
            yield Frame(
                (msg.can_id, msg.extended),
                b"" if msg.remote else bytes(msg.data[: msg.data_len]),
                msg.timestamp if msg.time_flag else None,
                msg.data_len if msg.remote else None,
            )

    def write(self, channel, frame):
        msg = canalystii.Message(
            can_id=frame.key[0],
            extended=frame.key[1],
            data_len=len(frame.data),
            data=tuple(frame.data),
        )
        self.send(channel, msg)


def error_text(exc):
    if isinstance(exc, usb.core.NoBackendError):
        return "Cannot open libusb. Check libusb-1.0-0 and USB permissions."
    if isinstance(exc, usb.core.USBError):
        if exc.errno in (1, 13):
            return "USB access denied. Check the udev rule in README.en.md."
        if exc.errno == 16:
            return "Another application or driver is using the adapter."
        if exc.errno == 19:
            return "The USB adapter was disconnected."
    if "No Canalyst-II" in str(exc):
        return "CANalyst-II (04d8:0053) not found."
    return f"{type(exc).__name__} — {exc}"


class State(Enum):
    OFF = auto()
    OPENING = auto()
    ON = auto()
    CLOSING = auto()


@dataclass
class Port:
    state: State = State.OFF
    bitrate: int = 0
    error: str = ""
    session: int = 0
    once: Frame | None = None
    repeat: Frame | None = None
    period: float = 0
    deadline: float = 0
    events: deque = field(default_factory=lambda: deque(maxlen=LOG_LIMIT))
    lost: int = 0

    def cancel(self):
        self.once = self.repeat = None


@dataclass(frozen=True)
class Update:
    state: State
    session: int
    error: str
    repeating: bool
    pending: bool
    events: deque
    lost: int


class Worker(threading.Thread):
    """GUI sets desired state, worker services both ports without a TX queue."""

    def __init__(self, factory=UsbDevice):
        super().__init__(name="CANalyst-USB")
        self._factory = factory
        self._ports = [Port(), Port()]
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._quit = threading.Event()
        self._device = None
        self._active = set()

    def connect_port(self, channel, bitrate):
        with self._lock:
            port = self._ports[channel]
            if port.state == State.OFF:
                port.state = State.OPENING
                port.error = ""
                port.bitrate = bitrate
                self._wake.set()

    def disconnect_port(self, channel):
        with self._lock:
            port = self._ports[channel]
            if port.state != State.OFF:
                port.cancel()
                port.state = State.CLOSING
                self._wake.set()

    def transmit(self, channel, frame, period_ms=None):
        with self._lock:
            port = self._ports[channel]
            if port.state != State.ON or port.once or port.repeat:
                return False
            if period_ms is None:
                port.once = frame
            else:
                if not 1 <= period_ms <= 60000:
                    raise ValueError("The transmit period must be between 1 and 60000 ms.")
                port.repeat = frame
                port.period = period_ms / 1000
                port.deadline = time.monotonic()
            self._wake.set()
            return True

    def stop_repeat(self, channel):
        with self._lock:
            self._ports[channel].repeat = None
            self._wake.set()

    def take(self, channel):
        with self._lock:
            port = self._ports[channel]
            result = Update(
                port.state,
                port.session,
                port.error,
                bool(port.repeat),
                bool(port.once),
                port.events,
                port.lost,
            )
            port.events = deque(maxlen=LOG_LIMIT)
            return result

    def shutdown(self):
        self._quit.set()
        with self._lock:
            for port in self._ports:
                port.cancel()
        self._wake.set()

    def _open(self, ch, port):
        if self._device is None:
            self._device = self._factory()
        self._device.init(ch, bitrate=port.bitrate)
        self._active.add(ch)
        self._device.clear_rx_buffer(ch)
        with self._lock:
            if port.state == State.OPENING:
                port.events.clear()
                port.lost = 0
                port.session += 1
                port.state = State.ON

    def _close(self, ch, error=""):
        if ch in self._active:
            self._active.remove(ch)
            try:
                self._device.stop(ch)
            except Exception as exc:
                logger.exception("USB cleanup")
                error = error or error_text(exc)
        if not self._active and self._device is not None:
            try:
                self._device.close()
            except Exception as exc:
                logger.exception("USB cleanup")
                error = error or error_text(exc)
            self._device = None
        with self._lock:
            port = self._ports[ch]
            port.cancel()
            port.state = State.OFF
            port.error = error

    def _service(self, ch, port, poll):
        with self._lock:
            state = port.state
            now = time.monotonic()
            frame = port.once
            if port.repeat and now >= port.deadline:
                frame = port.repeat
        if state == State.OPENING:
            self._open(ch, port)
            return
        if state == State.CLOSING:
            self._close(ch)
            return
        if state != State.ON:
            return

        if frame is not None and not self._quit.is_set():
            self._device.write(ch, frame)
            sent = Event(frame, time.time(), time.monotonic(), tx=True)
            with self._lock:
                if frame is port.once:
                    port.once = None
                if frame is port.repeat:
                    # Skip missed slots instead of sending a burst after USB delay.
                    port.deadline += port.period
                    if port.deadline <= sent.arrival:
                        port.deadline = sent.arrival + port.period
                if len(port.events) == LOG_LIMIT:
                    port.lost += 1
                port.events.append(sent)
        if poll and not self._quit.is_set():
            batch = list(self._device.read(ch))
            if batch:
                now, wall = time.monotonic(), time.time()
                events = []
                last = batch[-1].ticks
                for item in batch:
                    lag = 0.0
                    if last is not None and item.ticks is not None:
                        lag = ((last - item.ticks) & 0xFFFFFFFF) / 10000
                    events.append(Event(item, wall - lag, now))
                with self._lock:
                    port.lost += max(0, len(port.events) + len(events) - LOG_LIMIT)
                    port.events.extend(events)

    def run(self):
        next_poll = 0
        try:
            while not self._quit.is_set():
                self._wake.clear()
                now = time.monotonic()
                poll = now >= next_poll
                if poll:
                    next_poll = now + POLL_SECONDS
                for ch, port in enumerate(self._ports):
                    if self._quit.is_set():
                        break
                    try:
                        self._service(ch, port, poll)
                    except Exception as exc:
                        logger.exception("CAN%d", ch + 1)
                        self._close(ch, error_text(exc))
                with self._lock:
                    deadlines = [p.deadline for p in self._ports if p.repeat]
                if self._active:
                    deadlines.append(next_poll)
                timeout = max(0, min(deadlines) - time.monotonic()) if deadlines else None
                if self._quit.is_set():
                    break
                self._wake.wait(timeout)
        finally:
            for ch in range(2):
                self._close(ch)
