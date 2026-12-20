# mpremote-fast

Faster imports from `mpremote mount`, by reading module files ahead in larger chunks.

`mpremote mount` lets a MicroPython board import code straight from a folder on your computer. Each import, though, reads the file in requests of 249 bytes, and every request is a round trip over the serial link. On a fast USB link those round trips, not the data, take most of the time. On a USB high-speed board, a 52 KB `.mpy` module took 2.5 s to import with plain `mpremote` and 0.2 s with a 32 KB chunk.

`mpremote-fast` is plain `mpremote` with one option, `--chunk BYTES`. With it, a module is fetched in requests of that size instead.

## Use

You need Python 3 with `mpremote` installed (`pip install mpremote`). Copy `mpremote-fast.py` anywhere, then run it with mpremote's own arguments, adding `--chunk` first:

```
python mpremote-fast.py --chunk 16384 mount . run app.py
python mpremote-fast.py --chunk 16384 connect <port> mount . repl
```

- `--chunk BYTES` must come before mpremote's arguments. Each request to the computer fetches up to this many bytes of a module.
- Without `--chunk`, `mpremote-fast` runs plain `mpremote`, unchanged.
- The rest of the command line is passed to `mpremote` as it is.

Choosing a size:

- A module smaller than one chunk takes a single request, and a larger one takes size ÷ chunk requests: a 100 KB module with `--chunk 10240` takes 10.
- The board holds one chunk in RAM per module being imported. On boards with little RAM, keep the chunk small, e.g. 2048–4096.
- On a fast link, gains level off from about 16 KB (see [Results](#results)).

## What it changes

Only `.py` and `.mpy` files opened with mode `"rb"`, which is how `import` opens them. Every other file on the mount (data files, files opened as text or for writing) is read exactly as plain `mpremote` reads it, so streaming a large file from the mount does not load it into RAM.

Nothing is installed on the board, and `mpremote`'s own files are not touched: the change is made in memory, each time `mpremote-fast` runs.

## How it works

MicroPython's import reads a module through a buffer of at most 255 bytes (`extmod/vfs_reader.c`), and `mpremote`'s mount asks for 249. On a board's own filesystem those small reads cost almost nothing. Over `mount`, each one is a request to the computer and a reply, which on the board tested here took about 12 ms.

`mpremote` sends a short Python program to the board to set up the mount. `mpremote-fast` adds a read-ahead file class to that program before `mpremote` sends it. When a module is opened, the board fetches `--chunk` bytes in one request and answers the import's 249-byte reads from that buffer, fetching the next chunk only when it runs out.

After a soft reset (Ctrl-D) in the REPL, `mpremote` sends the same program again to remount the folder, so read-ahead carries on working. `tests/ctrl_d_remount.py` checks this.

## Compatibility

- Written against `mpremote` 1.27.0. If a later `mpremote` changes the code being patched, `mpremote-fast` stops with a message rather than patching the wrong place; use plain `mpremote` then.
- The board side uses only `io.IOBase` and `memoryview`, which `mpremote`'s mount already needs.
- Tested on one board (see [Results](#results)). On a link that is slow per byte, such as a USB-to-UART bridge at 115200 baud, the data itself takes most of the time and the gain is smaller.

## Results

Import times measured on one board over two kinds of USB link:

- [USB high speed](results/usb-high-speed.md)
- [USB full speed](results/usb-full-speed.md)

In short:

- **USB high speed:** imports were 3–4x faster for `.py` modules of 10 KB and more, and 3–12x faster for `.mpy`. With the round trips gone, a large `.py` module's time is mostly the board compiling it (about 1.2 s for 100 KB), so `.mpy` gains the most.
- **USB full speed:** 1.2–1.5x. That link carried only about 30 KB/s, so sending the data took most of the time, with or without read-ahead.
- **Small modules** (about 1 KB) gain little either way: they fit in a few requests even with plain `mpremote`.

To measure your own board:

```
pip install mpremote mpy-cross==<your MicroPython version>.post2
python tests/benchmark.py --port <port> --label "describe the link" --out results/my-board.md
```

`tests/benchmark.py` generates test modules of about 1 KB, 10 KB and 100 KB as `.py` and `.mpy`, then imports each one with plain `mpremote` and with several chunk sizes, checking that every import produced the right module. `mpy-cross` must match the board's MicroPython version; without it, only `.py` modules are tested. Run `python tests/benchmark.py --help` for the options.

To check that read-ahead survives a soft reset in the REPL:

```
python tests/ctrl_d_remount.py --port <port>
```

A script cannot type into `mpremote`'s REPL, so this test calls the function the REPL calls when you press Ctrl-D with a folder mounted (`write_ctrl_d()`), on a real connection. It presses Ctrl-D twice, with plain `mpremote` and with `--chunk`, and checks after each one that the board reset, that the folder was remounted, that read-ahead is on only with `--chunk`, and that a module imports correctly. It exits with status 1 if a check fails.

## Licence

MIT. See [LICENSE](LICENSE).
