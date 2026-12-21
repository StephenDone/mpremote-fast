# Results: USB full speed (12 Mbit/s): the ESP32-P4's USB Serial/JTAG port

| | |
|---|---|
| Link | USB full speed (12 Mbit/s): the ESP32-P4's USB Serial/JTAG port |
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
| `m_1k_py.py` | 1.1 KB | 99 | 53 (2) | 47 (1) | 51 (1) | 48 (1) | 49 (1) | 2.1x |
| `m_1k_mpy.mpy` | 0.6 KB | 96 | 30 (1) | 28 (1) | 27 (1) | 26 (1) | 28 (1) | 3.6x |
| `m_10k_py.py` | 10.5 KB | 552 | 447 (11) | 423 (3) | 419 (1) | 415 (1) | 419 (1) | 1.3x |
| `m_10k_mpy.mpy` | 4.6 KB | 271 | 174 (5) | 162 (2) | 160 (1) | 161 (1) | 161 (1) | 1.7x |
| `m_100k_py.py` | 105.8 KB | 5566 | 4712 (106) | 4556 (27) | 4457 (7) | 4502 (4) | 4555 (1) | 1.2x |
| `m_100k_mpy.mpy` | 52.4 KB | 2511 | 1923 (53) | 1802 (14) | 1775 (4) | 1758 (2) | 1755 (1) | 1.4x |

Checks:

- every module imported correctly in every run: yes
- a module source opened `"rb"` and read directly matches the file: yes
- other files are opened as plain mpremote does: yes
