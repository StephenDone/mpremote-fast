# mpremote-fast

Faster `mpremote mount` runs: modules are read in larger chunks, folder listings are cached on the board, modules can be compiled to `.mpy` on the computer, and mpremote's own mount program can be kept on the board.

`mpremote mount` lets a MicroPython board import code straight from a folder on your computer, which suits the edit-and-run loop of developing on a board. Every file operation, though, is a round trip over the serial link, and on a fast USB link those round trips, not the data, take most of the time. Several costs add up on every run:

- **Reading a module.** Import reads the file in requests of 249 bytes, plus one request each to open and close it. On an ESP32-P4 over USB high speed, a 52 KB `.mpy` module took 2.5 s to import with plain `mpremote` and 0.17 s with a 32 KB chunk.
- **Looking for a module.** For each folder on `sys.path`, import checks for `name`, `name.py` and `name.mpy`, one round trip each. A module found late in the path, or not in the mounted folder at all (such as `machine` or `os` when the path lists the mount first), costs three round trips for every mounted folder it misses. In one application on an ESP32-S3, that was about 135 ms per import.
- **Compiling a module.** A `.py` module is compiled by the board each time it is imported. A `.mpy` module is already compiled.
- **Sending the mount program.** Each time it mounts a folder, `mpremote` first sends the board a Python program of 5–8 KB that does the mounting. On the ESP32-S3 that took 0.45 s.
- **Waiting.** `mpremote` checks for the board's replies every 10 ms, so each round trip can wait up to 10 ms longer than it needs to.

`mpremote-fast` is plain `mpremote` with options that remove most of these costs. On one application on an ESP32-S3, the time from starting `mpremote` to the application's main loop went from 13.1 s with plain `mpremote` to 1.4 s (see [Results](#results)).

## Use

You need Python 3 with `mpremote` installed (`pip install mpremote`), and for `--mpy` the `mpy-cross` that matches the board's MicroPython version (`pip install mpy-cross==<version>.*`, for example `mpy-cross==1.27.0.*`). Copy `mpremote-fast.py` anywhere, then run it with mpremote's own arguments, adding the options first:

```
python mpremote-fast.py --cache-on-board --chunk 16384 --mpy connect <port> mount . run app.py
python mpremote-fast.py --chunk 16384 --mpy connect <port> mount . repl
```

The options must come before mpremote's arguments, in any order, and each can be used on its own:

| Option | What it does |
|---|---|
| `--chunk BYTES` | Each request to the computer fetches up to this many bytes of a module, in one round trip. |
| `--dircache` | Each mounted folder is listed once, with each entry's size and times, and `stat` is answered from that listing. |
| `--mpy` | Modules are compiled on the computer, in parallel, and cached there; the board loads them as `.mpy`. Turns on `--dircache`. See [Compiled modules](#compiled-modules---mpy). |
| `--cache-on-board` | The mount program is kept in the board's flash and loaded from there. See [Mount program kept on the board](#mount-program-kept-on-the-board---cache-on-board). |
| `--clear-board-cache` | Deletes what `--cache-on-board` keeps on the board, before anything else. With only `connect <port>` after it, that is all it does. |
| `--reset` | Hard-resets the board (`machine.reset()`) and waits until it answers again, before `mpremote` starts. See [Hard reset](#hard-reset---reset). |

- With any of these options, `mpremote` also checks for the board's replies every 1 ms instead of every 10 ms.
- Without any of them, `mpremote-fast` runs plain `mpremote`, unchanged.
- `--reset` and `--clear-board-cache` need the port, given as `connect <port>`.
- The rest of the command line is passed to `mpremote` as it is.

Choosing a chunk size:

- A module smaller than one chunk takes a single request, and a larger one takes size ÷ chunk requests, rounded up: a 100 KB module with `--chunk 10240` takes 10 or 11.
- The board holds one chunk in RAM per module being imported. On boards with little RAM, keep the chunk small, e.g. 2048–4096.
- On a fast link, gains level off from about 16 KB (see [Results](#results)).

## What it changes

`--chunk` changes only `.py` and `.mpy` files opened with mode `"rb"`, which is how `import` opens them. Every other file on the mount (data files, files opened as text or for writing) is read exactly as plain `mpremote` reads it, so streaming a large file from the mount does not load it into RAM.

`--dircache` changes only `stat`, which is what import uses to look for a module. Listing a folder, opening, reading and writing work as in plain `mpremote`. Two things behave differently:

- **Files added or changed on the computer during a run** are not seen, or keep their old size and times, until the next run or a soft reset (Ctrl-D), which starts with an empty cache. Changes made from the board through the mount (writing a file, `remove`, `rename`, `mkdir`, `rmdir`) clear the cache, so the board always sees its own changes.
- **Names must match in case.** On Windows or macOS, plain `mount` finds `Foo.py` for `import foo`, because the computer's filesystem ignores case. With `--dircache` the name must match exactly, as it would on the board's own filesystem.

`--mpy` changes what the board sees of `.py` files; see the next section.

`mpremote`'s own files are not touched: every change is made in memory, each time `mpremote-fast` runs. Nothing is stored on the board unless `--cache-on-board` is given.

## Compiled modules (`--mpy`)

The first time the board lists a mounted folder, the computer compiles every `.py` file in it with `mpy-cross`, in parallel, and lists `foo.mpy` to the board in place of `foo.py`. Import then finds and loads the compiled module. Your folder is not changed: compiled files are kept in a cache (`%LOCALAPPDATA%\mpremote-fast\mpy` on Windows, `~/.cache/mpremote-fast/mpy` elsewhere), named by a hash of the source's path, modification time and size, so an edited file is compiled again and an unchanged one is not. Compiling one application's 73 modules (240 KB of source) took 0.6 s on one core and 0.08 s on 16.

- **Version and architecture.** The board sends its `.mpy` version and architecture (`sys.implementation._mpy`) with each listing request. `-march` is set from it, so modules with `@micropython.native` or `@micropython.viper` code compile for the board. If `mpy-cross` emits a different `.mpy` version from the one the board loads, `--mpy` prints a message and turns itself off for the run, and modules are served as `.py`.
- **Errors.** A `.py` that `mpy-cross` cannot compile is listed as `.py`, so the board compiles it and reports the error with its line number, as without `--mpy`. Tracebacks from compiled modules name the source file (e.g. `/remote/lib/foo.py`) and its line numbers.
- **Left alone.** A `.py` with a `.mpy` of the same name beside it in the folder is listed as it is, and import uses the `.py` as before.
- **What the board sees.** `stat` sees `foo.mpy`, not `foo.py`. `os.listdir` still shows the real names, and `foo.py` can still be opened and read. Opening `foo.mpy` for reading gives the compiled module.
- **The script you `run`** is sent to the board as text and compiled there, as with plain `mpremote`. Only imported modules are compiled on the computer.

## Mount program kept on the board (`--cache-on-board`)

Each time it mounts a folder, `mpremote` sends the board the program that does the mounting: 5.5 KB for plain `mpremote`, about 8 KB with `mpremote-fast`'s additions. The board accepts it in windows of 128 bytes, each acknowledged before the next is sent, so on the ESP32-S3 sending it took 0.45 s, every run.

With `--cache-on-board`, the program is kept in the board's flash, in `/.mpremote-fast`, compiled to `.mpy` when `mpy-cross` matches the board (4.4 KB) and as source otherwise. Each mount first sends a short program that loads that copy; only if there is none, or it fails to load, is the mount program sent as before, and then saved for next time.

- The copy is named by a hash of the program, so a new `mpremote` or `mpremote-fast`, or different options, save a new copy. Only the newest is kept.
- It is written under a temporary name and then renamed, so a run interrupted while saving cannot leave a broken copy under the real name.
- The remount after a soft reset (Ctrl-D) in the REPL loads the copy too.
- The run that saves a copy takes about 0.3 s longer, once.
- `--clear-board-cache` deletes `/.mpremote-fast` from the board: `python mpremote-fast.py --clear-board-cache connect <port>`.

## Hard reset (`--reset`)

Some boards need a hard reset between runs: a display or bus driver that is still running may not survive the soft reset `mpremote` does. `--reset` does the hard reset as part of the run:

1. It interrupts whatever is running, without a soft reset, and runs `machine.reset()`.
2. It waits until the board answers again: it opens the port, sends Enter and waits for the `>` prompt, again and again. A port on the chip's own USB (TinyUSB) disappears or refuses to open while the board restarts, but an ESP USB Serial/JTAG port, or a USB-serial bridge, stays open throughout, so only an answer shows that the board is back. If the port opens but nothing answers for 3 s (a `main.py` running at boot, say), it sends Ctrl-C once.

Most of the time is the board restarting: on the ESP32-S3, the reset and wait took 1.34 s, about 1 s of it before the board's USB came back.

## How it works

MicroPython's import reads a module through a buffer of at most 255 bytes (`extmod/vfs_reader.c`), and `mpremote`'s mount asks for 249. On a board's own filesystem those small reads cost almost nothing. Over `mount`, each one is a request to the computer and a reply: about 12 ms on the ESP32-S3 tested here, much of it `mpremote` waiting in steps of 10 ms for the reply.

`mpremote` sends a short Python program to the board to set up the mount, and handles the board's file requests with a table of commands. `mpremote-fast` changes that program before `mpremote` sends it, and adds two commands to the table:

- **Command 15, read at offset** (`--chunk`): the computer opens a file, reads up to a given number of bytes from a given offset, and closes it, all in one reply. When a module is opened, the board fetches its first chunk straight away, which also reports a missing file, and answers the import's 249-byte reads from that buffer, fetching the next chunk only when it runs out. Nothing is left open on the computer.
- **Command 14, list a folder with stats** (`--dircache`): the computer sends every name in a folder with its type, size and times, in one reply. `mpremote`'s own listing takes a round trip per entry. On the board, `stat` splits the path into folder and name, fetches the folder's listing the first time it is needed, and keeps it for the rest of the run. A name not in the listing is "not found" straight away, and a name in it gets its listed stat. An entry the computer will not `stat` (such as a link to outside the mounted folder without `mount -l`) is listed with its error, and `stat` raises that error. With `--mpy`, this command is also where the board's `.mpy` version reaches the computer, and where compiled modules take the place of `.py` names.

`mpremote` waits for the board's replies in a loop that sleeps 10 ms whenever nothing has arrived. `mpremote-fast` makes that sleep 1 ms; on the ESP32-S3 application, 2 ms gained a little less and 0.5 ms no more. It leaves alone the 10 ms pause between 256-byte writes that `mpremote` uses for boards without raw-paste mode, which paces data that has no flow control.

After a soft reset (Ctrl-D) in the REPL, `mpremote` sends the mount program again to remount the folder, so all the options carry on working, with an empty cache. `tests/ctrl_d_remount.py` checks this for read-ahead.

## Compatibility

- Written against `mpremote` 1.27.0. If a later `mpremote` changes the code being patched, `mpremote-fast` stops with a message rather than patching the wrong place; use plain `mpremote` then.
- The added commands are numbers 14 and 15, the next free ones in `mpremote` 1.27.0. If a later `mpremote` uses either, `mpremote-fast` stops with a message.
- The board side uses only `io.IOBase`, `memoryview` and `struct`, which `mpremote`'s mount already needs.
- `--mpy`, and `--cache-on-board` for its `.mpy` copy, need `mpy-cross` for the board's MicroPython version: the `mpy_cross` Python package, or `mpy-cross` on the `PATH`.
- Tested with MicroPython 1.27 (lvgl_micropython builds) on Windows 11, on two boards and three kinds of USB port:
  - an ESP32-P4, on its USB OTG HS port (high speed, TinyUSB) and on its USB Serial/JTAG port (full speed);
  - an ESP32-S3, on its USB OTG port (full speed, TinyUSB).
- On a link that is slow per byte, such as a USB-to-UART bridge at 115200 baud, the data itself takes most of the time and the gain is smaller.

## Results

### Import benchmark (ESP32-P4)

`tests/benchmark.py` imports test modules of about 1 KB, 10 KB and 100 KB, as `.py` and `.mpy`, with plain `mpremote` and with `--chunk` at several sizes. It was run on a Guition JC4880P443C (ESP32-P4, 32 MB PSRAM) over both of its USB ports:

- [USB high speed](results/usb-high-speed.md) (480 Mbit/s, USB OTG HS, TinyUSB)
- [USB full speed](results/usb-full-speed.md) (12 Mbit/s, USB Serial/JTAG)

In short:

- **USB high speed:** imports were 4–5x faster for `.py` modules and 5–16x faster for `.mpy`. With the round trips gone, a large `.py` module's time is mostly the board compiling it (about 1.2 s for 100 KB), so `.mpy` gains the most: a 52 KB `.mpy` went from 2.5 s to 0.17 s.
- **USB full speed:** 1.2–1.7x for modules of 10 KB and more, and 2–4x for small ones. That link carried only about 30 KB/s, so sending the data took most of the time; small modules gain more because for them the round trips were most of the time.

### One application (ESP32-S3)

`tests/benchmark.py` measures `--chunk` only. For all the options, one application was timed from starting `mpremote` to the application's main loop, on a Waveshare ESP32-S3 1.8" knob display board over its USB OTG port (full speed, TinyUSB). The application imports about 25 modules, most of them from the mount, plus built-in modules, with three mounted folders on `sys.path` searched four times (the current folder is also the mount). The board was hard-reset before each run, outside the timing.

| Options, each row adding to the one above | Time to main loop |
|---|---|
| plain `mpremote` | 13.1 s |
| `--chunk 16384` (an earlier version, which also opened and closed each module with a request of its own) | 6.1 s |
| `--chunk 16384 --dircache` | 2.7 s |
| `--chunk 16384 --mpy` | 2.0 s |
| the application's import timing turned off | 1.93 s |
| replies checked every 1 ms | 1.78 s |
| `--cache-on-board` | 1.42 s |

With `--reset` doing the hard reset as part of the run, the time is 1.34 s longer, about 2.75 s.

With `--dircache`, each import of a built-in module (`machine`, `os`, `struct`, …) dropped from about 135 ms to about 5 ms, and a small module from the mount loads in one round trip. How much `--dircache` saves depends on how many mounted folders an import searches before it finds what it wants. Of the 1.42 s, about 0.37 s is `mpremote` starting and mounting, and the rest is the application: importing its modules (most of that the board running their code) and starting its display, touch and SD card.

### Measuring your own board

```
pip install mpremote mpy-cross==<your MicroPython version>.*
python tests/benchmark.py --port <port> --label "describe the link" --out results/my-board.md
```

`tests/benchmark.py` generates the test modules, then imports each one with plain `mpremote` and with several chunk sizes, checking that every import produced the right module. `mpy-cross` must match the board's MicroPython version; without it, only `.py` modules are tested. Run `python tests/benchmark.py --help` for the options.

To check that read-ahead survives a soft reset in the REPL:

```
python tests/ctrl_d_remount.py --port <port>
```

A script cannot type into `mpremote`'s REPL, so this test calls the function the REPL calls when you press Ctrl-D with a folder mounted (`write_ctrl_d()`), on a real connection. It presses Ctrl-D twice, with plain `mpremote` and with `--chunk`, and checks after each one that the board reset, that the folder was remounted, that read-ahead is on only with `--chunk`, and that a module imports correctly. It exits with status 1 if a check fails.

## Licence

MIT. See [LICENSE](LICENSE).
