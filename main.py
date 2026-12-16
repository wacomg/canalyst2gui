"""Launch the dual channel CANalyst-II desktop monitor."""

import argparse
import signal
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from demo import DemoDevice
from transport import UsbDevice, Worker
from window import MainWindow


def make_app():
    app = QApplication([sys.argv[0]])
    app.setApplicationName("CANalyst-II — CAN Monitor")
    app.setStyle("Fusion")
    app.setStyleSheet(Path(__file__).with_name("style.qss").read_text(encoding="utf-8"))
    return app


def main():
    parser = argparse.ArgumentParser(description="CANalyst-II — монитор двух каналов")
    parser.add_argument("--demo", action="store_true", help="Тестовые данные без доступа к USB")
    args = parser.parse_args()
    app = make_app()
    worker = Worker(DemoDevice if args.demo else UsbDevice)
    window = MainWindow(worker, args.demo)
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
