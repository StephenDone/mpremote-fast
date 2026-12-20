# Results: USB full speed (12 Mbit/s): the ESP32-P4's USB Serial/JTAG port

| | |
|---|---|
| Link | USB full speed (12 Mbit/s): the ESP32-P4's USB Serial/JTAG port |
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
| `m_1k_py.py` | 1.1 KB | 114 | 100 (2) | 93 (1) | 96 (1) | 103 (1) | 99 (1) | 1.2x |
| `m_1k_mpy.mpy` | 0.6 KB | 99 | 74 (1) | 87 (1) | 89 (1) | 85 (1) | 79 (1) | 1.3x |
| `m_10k_py.py` | 10.5 KB | 591 | 551 (11) | 465 (3) | 452 (1) | 462 (1) | 475 (1) | 1.3x |
| `m_10k_mpy.mpy` | 4.6 KB | 296 | 233 (5) | 228 (2) | 224 (1) | 219 (1) | 218 (1) | 1.4x |
| `m_100k_py.py` | 105.8 KB | 5881 | 5283 (106) | 4676 (27) | 4506 (7) | 4468 (4) | 4594 (1) | 1.3x |
| `m_100k_mpy.mpy` | 52.4 KB | 2672 | 2014 (53) | 1898 (14) | 1816 (4) | 1808 (2) | 1809 (1) | 1.5x |

Checks:

- every module imported correctly in every run: yes
- a module source opened `"rb"` and read directly matches the file: yes
- other files are opened as plain mpremote does: yes
