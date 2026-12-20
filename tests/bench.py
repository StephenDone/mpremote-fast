# Runs on the board, from benchmark.py, with the test folder mounted at /remote.
# Prints one line per result for benchmark.py to parse.
import gc
import os
import sys
import time

import __main__

RC = getattr(__main__, "RemoteChunkFile", None)  # present only with --chunk
uname = os.uname()
print("I board", uname.machine)
print("I firmware", uname.release, uname.version)


def import_once(name):
    sys.modules.pop(name, None)
    gc.collect()
    r0 = RC.refills if RC else 0
    t = time.ticks_us()
    m = __import__(name)
    dt = time.ticks_diff(time.ticks_us(), t)
    return m, dt, (RC.refills - r0) if RC else -1


files = sorted(f for f in os.listdir() if f.startswith("m_") and f.endswith((".py", ".mpy")))
for f in files:
    name = f.rsplit(".", 1)[0]
    best = None
    for _ in range(3):
        m, dt, requests = import_once(name)
        best = dt if best is None else min(best, dt)
    ok = m.check() == m.EXPECTED
    print("R", f, os.stat(f)[6], best, requests, int(ok))
    sys.modules.pop(name, None)
    del m
    gc.collect()

# A module source opened "rb" and read directly gives the file's bytes,
# whether read whole or in pieces.
big = max((f for f in files if f.endswith(".py")), key=lambda f: os.stat(f)[6])
with open(big, "rb") as fh:
    whole = fh.read()
with open(big, "rb") as fh:
    pieces = fh.read(1000) + fh.read(5000) + fh.read()
print("C direct_read", int(len(whole) == os.stat(big)[6] and whole == pieces))

# Other files are opened as plain mpremote does.
with open("data.bin", "rb") as fh:
    print("C other_files", int(type(fh).__name__ == "RemoteFile"))
