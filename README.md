# mpremote-fast

Faster imports from `mpremote mount`: modules are read in larger chunks, folder listings are cached on the board, and modules can be compiled to `.mpy` on the computer.

`mpremote mount` lets a MicroPython board import code straight from a folder on your computer. Every file operation, though, is a round trip over the serial link, and on a fast USB link those round trips, not the data, take most of the time. Three costs add up:

- **Reading a module.** Import reads the file in requests of 249 bytes, plus one request each to open and close it. On a USB high-speed board, a 52 KB `.mpy` module took 2.5 s to import with plain `mpremote` and 0.2 s with a 32 KB chunk.
- **Looking for a module.** For each folder on `sys.path`, import checks for `name`, `name.py` and `name.mpy`, one round trip each. A module found late in the path, or not in the mounted folder at all (such as `machine` or `os` when the path lists the mount first), costs three round trips for every mounted folder it misses. On the board tested here that was about 135 ms per import.
- **Compiling a module.** A `.py` module is compiled by the board each time it is imported. A `.mpy` module is already compiled.

`mpremote-fast` is plain `mpremote` with three options:

- `--chunk BYTES` fetches a module in requests of that size, each one a single round trip.
- `--dircache` answers those lookups from a folder listing fetched once.
- `--mpy` compiles `.py` modules to `.mpy` on the computer, and the board loads those instead.

On one application, time to its main loop went from 13.1 s with plain `mpremote` to 2.0 s with `--chunk 16384 --mpy` (see [Results](#results)).

## Use

You need Python 3 with `mpremote` installed (`pip install mpremote`), and for `--mpy` the `mpy-cross` that matches the board's MicroPython version (`pip install mpy-cross==<version>.*`, for example `mpy-cross==1.27.0.*`). Copy `mpremote-fast.py` anywhere, then run it with mpremote's own arguments, adding the options first:

```
python mpremote-fast.py --chunk 16384 --mpy mount . run app.py
python mpremote-fast.py --chunk 16384 --mpy connect <port> mount . repl
```

- The options must come before mpremote's arguments, in any order. Each can be used on its own, except that `--mpy` turns on `--dircache`.
- `--chunk BYTES`: each request to the computer fetches up to this many bytes of a module.
- `--dircache`: each mounted folder is listed once, with each entry's size and times, and `stat` is answered from that listing.
- `--mpy`: modules are compiled on the computer, in parallel, and cached there. See [Compiled modules](#compiled-modules---mpy).
- Without any option, `mpremote-fast` runs plain `mpremote`, unchanged.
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

Nothing is installed on the board, and `mpremote`'s own files are not touched: the change is made in memory, each time `mpremote-fast` runs.

## Compiled modules (`--mpy`)

The first time the board lists a mounted folder, the computer compiles every `.py` file in it with `mpy-cross`, in parallel, and lists `foo.mpy` to the board in place of `foo.py`. Import then finds and loads the compiled module. Your folder is not changed: compiled files are kept in a cache (`%LOCALAPPDATA%\mpremote-fast\mpy` on Windows, `~/.cache/mpremote-fast/mpy` elsewhere), named by a hash of the source's path, modification time and size, so an edited file is compiled again and an unchanged one is not.

- **Version and architecture.** The board sends its `.mpy` version and architecture (`sys.implementation._mpy`) with each listing request. `-march` is set from it, so modules with `@micropython.native` or `@micropython.viper` code compile for the board. If `mpy-cross` emits a different `.mpy` version from the one the board loads, `--mpy` prints a message and turns itself off for the run, and modules are served as `.py`.
- **Errors.** A `.py` that `mpy-cross` cannot compile is listed as `.py`, so the board compiles it and reports the error with its line number, as without `--mpy`. Tracebacks from compiled modules name the source file (e.g. `/remote/lib/foo.py`) and its line numbers.
- **Left alone.** A `.py` with a `.mpy` of the same name beside it in the folder is listed as it is, and import uses the `.py` as before.
- **What the board sees.** `stat` sees `foo.mpy`, not `foo.py`. `os.listdir` still shows the real names, and `foo.py` can still be opened and read. Opening `foo.mpy` for reading gives the compiled module.
- **The script you `run`** is sent to the board as text and compiled there, as with plain `mpremote`. Only imported modules are compiled on the computer.

## How it works

MicroPython's import reads a module through a buffer of at most 255 bytes (`extmod/vfs_reader.c`), and `mpremote`'s mount asks for 249. On a board's own filesystem those small reads cost almost nothing. Over `mount`, each one is a request to the computer and a reply, which on the board tested here took about 12 ms.

`mpremote` sends a short Python program to the board to set up the mount, and handles the board's file requests with a table of commands. `mpremote-fast` changes that program before `mpremote` sends it, and adds two commands to the table:

- **Command 15, read at offset** (`--chunk`): the computer opens a file, reads up to a given number of bytes from a given offset, and closes it, all in one reply. When a module is opened, the board fetches its first chunk straight away, which also reports a missing file, and answers the import's 249-byte reads from that buffer, fetching the next chunk only when it runs out. Nothing is left open on the computer.
- **Command 14, list a folder with stats** (`--dircache`): the computer sends every name in a folder with its type, size and times, in one reply. `mpremote`'s own listing takes a round trip per entry. On the board, `stat` splits the path into folder and name, fetches the folder's listing the first time it is needed, and keeps it for the rest of the run. A name not in the listing is "not found" straight away, and a name in it gets its listed stat. An entry the computer will not `stat` (such as a link to outside the mounted folder without `mount -l`) is listed with its error, and `stat` raises that error. With `--mpy`, this command is also where the board's `.mpy` version reaches the computer, and where compiled modules take the place of `.py` names.

After a soft reset (Ctrl-D) in the REPL, `mpremote` sends the same program again to remount the folder, so all three options carry on working, with an empty cache. `tests/ctrl_d_remount.py` checks this for read-ahead.

## Compatibility

- Written against `mpremote` 1.27.0. If a later `mpremote` changes the code being patched, `mpremote-fast` stops with a message rather than patching the wrong place; use plain `mpremote` then.
- The added commands are numbers 14 and 15, the next free ones in `mpremote` 1.27.0. If a later `mpremote` uses either, `mpremote-fast` stops with a message.
- The board side uses only `io.IOBase`, `memoryview` and `struct`, which `mpremote`'s mount already needs.
- `--mpy` needs `mpy-cross` for the board's MicroPython version: the `mpy_cross` Python package, or `mpy-cross` on the `PATH`.
- Tested on one board (see [Results](#results)). On a link that is slow per byte, such as a USB-to-UART bridge at 115200 baud, the data itself takes most of the time and the gain is smaller.

## Results

Import times measured on one board, an ESP32-S3, over two kinds of USB link, with an earlier version of `--chunk` that also opened and closed each module with a request of its own:

- [USB high speed](results/usb-high-speed.md)
- [USB full speed](results/usb-full-speed.md)

In short:

- **USB high speed:** imports were 3–4x faster for `.py` modules of 10 KB and more, and 3–12x faster for `.mpy`. With the round trips gone, a large `.py` module's time is mostly the board compiling it (about 1.2 s for 100 KB), so `.mpy` gains the most.
- **USB full speed:** 1.2–1.5x. That link carried only about 30 KB/s, so sending the data took most of the time, with or without read-ahead.
- **Small modules** (about 1 KB) gain little either way: they fit in a few requests even with plain `mpremote`.

`tests/benchmark.py` measures `--chunk` only. For all three options, one application was timed from start to its main loop on the same board over USB high speed. It imports about 25 modules, most of them from the mount, plus built-in modules, with three mounted folders on `sys.path` searched four times (the current folder is also the mount):

| | Time to main loop |
|---|---|
| plain `mpremote` | 13.1 s |
| `--chunk 16384` (earlier version) | 6.1 s |
| `--chunk 16384 --dircache` | 2.7 s |
| `--chunk 16384 --mpy` | 2.0 s |

With `--dircache`, each import of a built-in module (`machine`, `os`, `struct`, …) dropped from about 135 ms to about 5 ms, and a small module from the mount loads in one round trip. How much `--dircache` saves depends on how many mounted folders an import searches before it finds what it wants. Compiling the application's 73 modules (240 KB of source) took 0.6 s on one core and 0.08 s on 16, and only when they change.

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
