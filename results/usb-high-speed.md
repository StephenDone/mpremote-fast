# Results: USB high speed (480 Mbit/s): the ESP32-P4's USB OTG HS port, TinyUSB CDC

| | |
|---|---|
| Link | USB high speed (480 Mbit/s): the ESP32-P4's USB OTG HS port, TinyUSB CDC |
| Board | Guition JC4880P443C: ESP32-P4 with 32 MB PSRAM, lvgl_micropython (MicroPython 1.27) |
| Firmware | 1.27.0 78ff170de9-dirty on 2026-12-20 |
| Host | Windows-11, Python 3.14.3 |
| mpremote | 1.27.0 |
| Date | 2026-12-20 |

- The firmware has no UART REPL, so the board's replies are not held to UART speed.

Import time in ms (best of 3), with the number of read requests in brackets.
Plain mpremote makes one request per 249 bytes. Speed-up: plain time over the best time.

| Module | Size | plain | --chunk 1024 | --chunk 4096 | --chunk 16384 | --chunk 32768 | --chunk 131072 | Speed-up |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `m_1k_py.py` | 1.1 KB | 108 | 81 (2) | 68 (1) | 72 (1) | 70 (1) | 71 (1) | 1.6x |
| `m_1k_mpy.mpy` | 0.6 KB | 95 | 75 (1) | 76 (1) | 65 (1) | 73 (1) | 70 (1) | 1.5x |
| `m_10k_py.py` | 10.5 KB | 552 | 317 (11) | 165 (3) | 155 (1) | 152 (1) | 144 (1) | 3.8x |
| `m_10k_mpy.mpy` | 4.6 KB | 257 | 129 (5) | 93 (2) | 86 (1) | 93 (1) | 84 (1) | 3.1x |
| `m_100k_py.py` | 105.8 KB | 5457 | 2922 (106) | 1665 (27) | 1323 (7) | 1238 (4) | 1379 (1) | 4.4x |
| `m_100k_mpy.mpy` | 52.4 KB | 2548 | 773 (53) | 388 (14) | 269 (4) | 221 (2) | 214 (1) | 11.9x |

Checks:

- every module imported correctly in every run: yes
- a module source opened `"rb"` and read directly matches the file: yes
- other files are opened as plain mpremote does: yes
