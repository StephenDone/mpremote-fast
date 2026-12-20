# mpremote-fast

Faster imports from `mpremote mount`, by reading module files ahead in larger chunks and by caching folder listings.

`mpremote mount` lets a MicroPython board import code straight from a folder on your computer. Every file operation, though, is a round trip over the serial link, and on a fast USB link those round trips, not the data, take most of the time. Two kinds add up:

- **Reading a module.** Import reads the file in requests of 249 bytes. On a USB high-speed board, a 52 KB `.mpy` module took 2.5 s to import with plain `mpremote` and 0.2 s with a 32 KB chunk.
- **Looking for a module.** For each folder on `sys.path`, import checks for `name`, `name.py` and `name.mpy`, one round trip each. A module found late in the path, or not in the mounted folder at all (such as `machine` or `os` when the path lists the mount first), costs three round trips for every mounted folder it misses. On the board tested here that was about 135 ms per import.

`mpremote-fast` is plain `mpremote` with two options: `--chunk BYTES` fetches a module in requests of that size, and `--dircache` answers those failed checks from a cached folder listing.

## Use

You need Python 3 with `mpremote` installed (`pip install mpremote`). Copy `mpremote-fast.py` anywhere, then run it with mpremote's own arguments, adding the options first:

```
python mpremote-fast.py --chunk 16384 --dircache mount . run app.py
python mpremote-fast.py --chunk 16384 --dircache connect <port> mount . repl
```

- `--chunk BYTES` and `--dircache` must come before mpremote's arguments, in either order. Each can be used without the other.
- `--chunk BYTES`: each request to the computer fetches up to this many bytes of a module.
- `--dircache`: each mounted folder is listed once, and a file that is not in the listing is reported missing without asking the computer.
- Without either option, `mpremote-fast` runs plain `mpremote`, unchanged.
- The rest of the command line is passed to `mpremote` as it is.

Choosing a size:

- A module smaller than one chunk takes a single request, and a larger one takes size ÷ chunk requests: a 100 KB module with `--chunk 10240` takes 10.
- The board holds one chunk in RAM per module being imported. On boards with little RAM, keep the chunk small, e.g. 2048–4096.
- On a fast link, gains level off from about 16 KB (see [Results](#results)).

## What it changes

`--chunk` changes only `.py` and `.mpy` files opened with mode `"rb"`, which is how `import` opens them. Every other file on the mount (data files, files opened as text or for writing) is read exactly as plain `mpremote` reads it, so streaming a large file from the mount does not load it into RAM.

`--dircache` changes only `stat`, which is what import uses to look for a module. A file that is in the cached listing still gets a real `stat` from the computer, so sizes and times are right. Listing a folder, opening, reading and writing work as in plain `mpremote`. Two things behave differently:

- **Files added on the computer during a run** are not seen until the next run or a soft reset (Ctrl-D), which starts with an empty cache. Changes made from the board through the mount (writing a file, `remove`, `rename`, `mkdir`, `rmdir`) clear the cache, so the board always sees its own changes.
- **Names must match in case.** On Windows or macOS, plain `mount` finds `Foo.py` for `import foo`, because the computer's filesystem ignores case. With `--dircache` the name must match exactly, as it would on the board's own filesystem.

Nothing is installed on the board, and `mpremote`'s own files are not touched: the change is made in memory, each time `mpremote-fast` runs.

## How it works

MicroPython's import reads a module through a buffer of at most 255 bytes (`extmod/vfs_reader.c`), and `mpremote`'s mount asks for 249. On a board's own filesystem those small reads cost almost nothing. Over `mount`, each one is a request to the computer and a reply, which on the board tested here took about 12 ms.

`mpremote` sends a short Python program to the board to set up the mount. `mpremote-fast` adds a read-ahead file class to that program before `mpremote` sends it. When a module is opened, the board fetches `--chunk` bytes in one request and answers the import's 249-byte reads from that buffer, fetching the next chunk only when it runs out.

After a soft reset (Ctrl-D) in the REPL, `mpremote` sends the same program again to remount the folder, so read-ahead carries on working. `tests/ctrl_d_remount.py` checks this.

For `--dircache`, `mpremote-fast` adds one command to the protocol `mpremote` uses between board and computer, which sends a whole folder listing in a single reply. `mpremote`'s own listing takes a round trip per entry. On the board, `stat` splits the path into folder and name, fetches the folder's listing the first time it is needed, and keeps it for the rest of the run. If the name is not in the listing, `stat` reports "not found" straight away; otherwise it asks the computer as before.

## Compatibility

- Written against `mpremote` 1.27.0. If a later `mpremote` changes the code being patched, `mpremote-fast` stops with a message rather than patching the wrong place; use plain `mpremote` then.
- `--dircache` uses command number 14, the next free one in `mpremote` 1.27.0. If a later `mpremote` uses it, `mpremote-fast` stops with a message.
- The board side uses only `io.IOBase` and `memoryview`, which `mpremote`'s mount already needs, and, with `--dircache`, `set`.
- Tested on one board (see [Results](#results)). On a link that is slow per byte, such as a USB-to-UART bridge at 115200 baud, the data itself takes most of the time and the gain is smaller.

## Results

Import times measured on one board over two kinds of USB link:

- [USB high speed](results/usb-high-speed.md)
- [USB full speed](results/usb-full-speed.md)

In short:

- **USB high speed:** imports were 3–4x faster for `.py` modules of 10 KB and more, and 3–12x faster for `.mpy`. With the round trips gone, a large `.py` module's time is mostly the board compiling it (about 1.2 s for 100 KB), so `.mpy` gains the most.
- **USB full speed:** 1.2–1.5x. That link carried only about 30 KB/s, so sending the data took most of the time, with or without read-ahead.
- **Small modules** (about 1 KB) gain little either way: they fit in a few requests even with plain `mpremote`.

`tests/benchmark.py` measures `--chunk` only. For `--dircache`, one application was timed from start to its main loop on the same board over USB high speed. It imports about 25 modules, most of them from the mount, plus built-in modules, with three mounted folders on `sys.path` searched four times (the current folder is also the mount):

| | Time to main loop |
|---|---|
| plain `mpremote` | 13.1 s |
| `--chunk 16384` | 6.1 s |
| `--chunk 16384 --dircache` | 3.4 s |

Each import of a built-in module (`machine`, `os`, `struct`, …) dropped from about 135 ms to about 5 ms. How much `--dircache` saves depends on how many mounted folders an import searches before it finds what it wants.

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
