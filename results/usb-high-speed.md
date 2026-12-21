# Results: USB high speed (480 Mbit/s): the ESP32-P4's USB OTG HS port, TinyUSB CDC

| | |
|---|---|
| Link | USB high speed (480 Mbit/s): the ESP32-P4's USB OTG HS port, TinyUSB CDC |
| Board | Guition JC4880P443C: ESP32-P4 with 32 MB PSRAM, lvgl_micropython (MicroPython 1.27) |
| Firmware | 1.27.0 78ff170de9-dirty on 2026-12-20 |
| Host | Windows-11, Python 3.14.3 |
| mpremote | 1.27.0 |
| Date | 2026-12-21 |

- The firmware has no UART REPL, so the board's replies are not held to UART speed.

Import time in ms (best of 3), with the number of read requests in brackets.
Plain mpremote makes one request per 249 bytes. Speed-up: plain time over the best time.

| Module | Size | plain | --chunk 1024 | --chunk 4096 | --chunk 16384 | --chunk 32768 | --chunk 131072 | Speed-up |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `m_1k_py.py` | 1.1 KB | 100 | 29 (2) | 24 (1) | 24 (1) | 23 (1) | 23 (1) | 4.3x |
| `m_1k_mpy.mpy` | 0.6 KB | 85 | 18 (1) | 17 (1) | 17 (1) | 17 (1) | 17 (1) | 5.0x |
| `m_10k_py.py` | 10.5 KB | 532 | 210 (11) | 129 (3) | 106 (1) | 105 (1) | 106 (1) | 5.1x |
| `m_10k_mpy.mpy` | 4.6 KB | 269 | 70 (5) | 41 (2) | 29 (1) | 28 (1) | 29 (1) | 9.6x |
| `m_100k_py.py` | 105.8 KB | 5358 | 2230 (106) | 1538 (27) | 1273 (7) | 1293 (4) | 1323 (1) | 4.2x |
| `m_100k_mpy.mpy` | 52.4 KB | 2455 | 679 (53) | 297 (14) | 192 (4) | 171 (2) | 156 (1) | 15.6x |

Checks:

- every module imported correctly in every run: yes
- a module source opened `"rb"` and read directly matches the file: yes
- other files are opened as plain mpremote does: yes
