# CANalyst-II — CAN Monitor

[Russian](README.md) · **English**

<img align="right" width="112" src="docs/canalyst-ii.webp" alt="Chuangxin CANalyst-II dual-channel USB adapter with CAN1 and CAN2 terminals">

Monitor two Classic CAN buses side by side with a Chuangxin Tech USBCAN/CANalyst-II USB adapter (`04d8:0053`). Each channel can run at a different bit rate.

- Compare frames by ID and see which bytes changed.
- Track up to three live values per channel in hexadecimal and decimal.
- Send a single frame or repeat it at a fixed interval.

The application uses PySide6 for the interface and talks directly to the adapter over USB through `canalystii` and PyUSB. It requires neither SocketCAN nor DKMS.

<br clear="right">

[![The 1800 × 800 demo window with the Analyzer tab open on both channels](docs/monitor.png)](docs/monitor.png)

## Install on Ubuntu 22.04

Use Python 3.10 or later. Open a terminal as your regular user. If you already have a local copy of the repository, open that directory and skip the `git clone` and `cd` commands.

```bash
sudo apt update
sudo apt install git usbutils python3-venv libusb-1.0-0 libgl1 libegl1 libxcb-cursor0 \
    libxkbcommon-x11-0 libxcb-icccm4 libxcb-keysyms1 libxcb-image0 libxcb-render-util0
git clone https://github.com/wacomg/canalyst2gui.git
cd canalyst2gui
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

### Try the demo without an adapter

```bash
.venv/bin/python main.py --demo
```

The title bar shows `[DEMO • no USB]`. Both channels receive simulated frames. Single and periodic transmissions appear only in the log and counters. The demo never accesses USB.

To see a value change, open **Analyzer** on CAN2, select ID `101` and click **D0** and **D1**. Leave **Order** set to **LE**. The **DEC** column shows the live value of the two bytes combined.

### Set up USB access and connect

The included udev rule grants the active local desktop user access to the adapter. If you need USB permissions, install the rule once.

```bash
sudo install -m 0644 70-canalystii.rules /etc/udev/rules.d/70-canalystii.rules
sudo udevadm control --reload-rules
```

Unplug the adapter and plug it back in. Run the following commands as your regular user without `sudo`.

```bash
lsusb -d 04d8:0053
.venv/bin/python main.py
```

Both channels start disconnected. CAN1 maps to channel 0 in the library and CAN2 to channel 1. Select the bit rate for each bus and click **Connect** on the corresponding panel. The defaults are 1000 kbit/s for CAN1 and 250 kbit/s for CAN2. Click **Disconnect** to close a channel independently. The adapter participates in bus traffic in normal CAN mode. Listen-only mode is unavailable.

The application opens the first matching USB adapter. If the device is busy, close any other application using it and check driver bindings with `lsusb -t`. If access is denied, verify that the product string in `lsusb -v -d 04d8:0053` matches the udev rule and that you are running the application from the local desktop session.

## Using the monitor

On a 1920 × 1080 desktop at 100% scaling, the window opens centered at 1800 × 800. Each panel has independent controls, counters, tabs and transmission settings. Reconnecting a channel resets its counters, receive table, analyzer ID selections and log.

- **Receive** lists one row per ID and frame format, sorted by numeric ID. Each row shows the DLC, data bytes, frame count (**Count**) and time between the last two frames (**Δt, ms**). For remote frames (RTR), the DLC has an R prefix. Changed bytes turn yellow for 500 ms. The monitor compares all received frames, including those that arrive between screen updates.
- **Log** keeps the latest 10,000 RX and TX events per channel. Click **Pause** to freeze the view and **Resume** to return to live updates. Reception and logging continue while paused or while the other tab is open. **Clear** affects only the log. Turn off **Auto-scroll** to browse earlier entries.
- **Analyzer** has three independent rows. In each row, select an ID and click any combination of bytes D0–D7. Click a byte again to deselect it. Choose the dash in the ID list to disable a row. You can use the same ID in several rows or choose different IDs. If a selected byte is missing from the latest frame, the result temporarily shows a dash.

### Copy rows

In either channel's **Receive** or **Log** table, click a row to select it. Hold `Shift` to select a range or `Ctrl` to add or remove individual rows. Press `Ctrl+C` to copy the selected rows from the active table in display order. The clipboard contains one line per row with tab-separated fields and no headers. Empty fields and leading zeros in hexadecimal values are preserved.

In **Receive**, the same IDs stay selected as new frames arrive. Copying uses the values displayed when you press `Ctrl+C`. In **Log**, click **Pause** to copy from a frozen view. After **Resume**, selected events that are still in the log remain selected.

### Decode selected bytes

The analyzer reads selected bytes in ascending index order, from D0 to D7, regardless of click order. You can select nonadjacent bytes. With **LE** (little-endian), the lowest selected index holds the least significant byte. With **BE** (big-endian), it holds the most significant byte. Check **Signed** to interpret **DEC** as a two’s complement integer of the selected width. **HEX** always shows the original bit pattern.

| Selected bytes | Order | Signed | HEX | DEC |
|---|---|---|---|---|
| `34 02` | LE | No | `0x0234` | 564 |
| `34 02` | BE | No | `0x3402` | 13314 |
| `FF FF` | LE | Yes | `0xFFFF` | −1 |

### Transmit frames

In **Transmit**, enter a hexadecimal ID with an optional `0x` prefix. The monitor selects the frame format automatically.

| Input | Format |
|---|---|
| `123`, `7FF` | STD, 11 bits |
| `800`, `18FF0123`, `1FFFFFFF` | EXT, 29 bits |
| `00000123` | EXT, exactly eight digits force the extended format |

The maximum ID is `1FFFFFFF`. **DATA (HEX)** accepts up to eight pairs of hex digits, with or without spaces. Leave the field empty for DLC 0.

Click **Send** to transmit one frame. For periodic transmission, set **Period (ms)** to a value from 1 to 60,000 ms (default 100 ms) and click **Start**. The first frame goes out immediately. The frame and period fields stay locked until you click **Stop**.

Stopping, disconnecting, a communication error or closing the application ends periodic transmission. A frame already handed to the adapter cannot be recalled. Reconnecting the channel leaves periodic transmission off.

## Window refresh rate

The default target is **25 Hz** (one update every 40 ms). Use `--refresh-hz` to set the refresh rate for both panels for the current run. USB polling and transmission intervals stay the same.

```bash
.venv/bin/python main.py                   # 25 Hz by default
.venv/bin/python main.py --refresh-hz 50   # 50 Hz, every 20 ms
.venv/bin/python main.py --demo --refresh-hz 10
```

Choose an integer from 1 to 1000 Hz. The Qt timer uses whole milliseconds, so the application rounds the interval to the nearest millisecond. For example, 60 Hz gives a 17 ms interval.

| Operation | Interval | What happens |
|---|---|---|
| USB polling | 5 ms target | The worker thread reads buffered frames from each connected channel. One poll can return many frames. |
| Window refresh | 40 ms by default | The application processes pending events and updates the receive table, counters, log and analyzer. |
| Periodic transmission | 1–60,000 ms | Each channel uses its own period independently of the window refresh rate. |

At 1000 frames per second for one ID, about 40 frames arrive in 40 ms. Each received frame increments the counter and adds a log entry. The table and analyzer show the latest value. If a byte goes from `00` to `01` and back to `00` between updates, the table still highlights the change. You can find the intermediate value in the log.

Higher refresh rates use more CPU. Under load, the actual refresh rate may fall below the target. Lower rates leave more events waiting for the next update. If more than 10,000 RX and TX events accumulate on one channel between updates, the application drops the oldest events and displays a drop count above the receive table.

## Timing and limitations

- Operating system and USB load can affect transmission timing, especially at short periods. The application skips missed transmissions.
- **Δt** uses hardware timestamps with 0.1 ms resolution when available and falls back to host timing. RX log times use the host clock and relative timestamps within the USB batch.
- **TX** counts frames handed to the USB adapter. The library does not report CAN acknowledgments (ACK) or hardware buffer overflows.
- The monitor supports Classic CAN only. It can transmit data frames. CAN FD is unsupported.

## Run the tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

The tests use Qt in offscreen mode, a simulated USB device and sample frames. Testing a physical CAN bus requires an adapter.
