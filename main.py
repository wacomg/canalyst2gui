"""Launch the dual channel CANalyst-II desktop monitor."""

import argparse
import signal
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from demo import DemoDevice
from transport import UsbDevice, Worker
from window import DEFAULT_REFRESH_HZ, MainWindow


def make_app():
    app = QApplication([sys.argv[0]])
    app.setApplicationName("CANalyst-II — CAN Monitor")
    app.setStyle("Fusion")
    app.setStyleSheet(Path(__file__).with_name("style.qss").read_text(encoding="utf-8"))
    return app


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="CANalyst-II — монитор двух каналов")
    parser.add_argument("--demo", action="store_true", help="Тестовые данные без доступа к USB")
    parser.add_argument(
        "--refresh-hz",
        type=int,
        default=DEFAULT_REFRESH_HZ,
        metavar="HZ",
        help="Частота обновления окна в Гц (1–1000, по умолчанию %(default)s)",
    )
    args = parser.parse_args(argv)
    if not 1 <= args.refresh_hz <= 1000:
        parser.error("--refresh-hz принимает целое число от 1 до 1000 Гц")
    return args


def main():
    args = parse_args()
    app = make_app()
    worker = Worker(DemoDevice if args.demo else UsbDevice)
    window = MainWindow(worker, args.demo, refresh_hz=args.refresh_hz)
    signal.signal(signal.SIGINT, lambda *_: window.close())
    worker.start()
    try:
        if args.demo:
            for panel in window.panels:
                panel.toggle_connection()
        window.show()
        return app.exec()
    finally:
        worker.shutdown()
        worker.join()


if __name__ == "__main__":
    sys.exit(main())
