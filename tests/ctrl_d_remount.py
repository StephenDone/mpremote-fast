"""Check that read-ahead survives a soft reset (Ctrl-D) in a mounted REPL.

    python tests/ctrl_d_remount.py --port PORT [--chunk 16384] [--mpy-cross CMD]

When a folder is mounted and you press Ctrl-D in `mpremote repl`, mpremote's
repl.py calls transport.write_ctrl_d(): it sends Ctrl-D, waits for the soft
reset, and sends the mount code to the board again. This test drives that same
function on a real connection (a script cannot type into mpremote's console):

1. mount the test folder, with plain mpremote and then with mpremote-fast;
2. leave the board at the normal REPL, as `mpremote mount . repl` does;
3. press Ctrl-D twice through write_ctrl_d();
4. after each one, check that the board really reset, that mpremote remounted
   the folder, that read-ahead is on only with --chunk, and that a module
   imports correctly.

Exits with status 1 if any check fails.
"""
import argparse
import importlib.util
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import benchmark  # noqa: E402  (test module generator)

CHECK = r"""
import sys, time, __main__
RC = getattr(__main__, 'RemoteChunkFile', None)
sys.modules.pop(%r, None)
r0 = RC.refills if RC else 0
t = time.ticks_ms(); m = __import__(%r); dt = time.ticks_diff(time.ticks_ms(), t)
print('R', int(RC is not None), (RC.refills - r0) if RC else -1, dt,
      int(m.check() == m.EXPECTED), int('marker' in dir(__main__)))
"""


def load_tool():
    spec = importlib.util.spec_from_file_location(
        "mpremote_fast", os.path.join(os.path.dirname(HERE), "mpremote-fast.py"))
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)  # main() is behind the __name__ guard
    return tool


def check(t, module):
    out = t.exec(CHECK % (module, module)).decode()
    p = next(line for line in out.splitlines() if line.startswith("R ")).split()
    return {"read_ahead": p[1] == "1", "requests": int(p[2]), "ms": int(p[3]),
            "ok": p[4] == "1", "marker": p[5] == "1"}


def run(port, chunk, module):
    from mpremote import transport_serial
    from mpremote.transport_serial import SerialTransport

    original = transport_serial.fs_hook_code
    if chunk:
        load_tool().patch(chunk)
    want_ra = chunk is not None
    label = "--chunk %d" % chunk if chunk else "plain mpremote"
    passed = True
    t = SerialTransport(port, baudrate=115200)
    try:
        t.enter_raw_repl(soft_reset=True)
        t.mount_local(benchmark.WORK)
        t.exec("marker = 1")
        r = check(t, module)
        good = r["ok"] and r["marker"] and r["read_ahead"] == want_ra
        passed &= good
        print("%-15s before Ctrl-D:  read-ahead %-3s  requests %3s  %5d ms  %s"
              % (label, "on" if r["read_ahead"] else "off",
                 r["requests"] if want_ra else "-", r["ms"], "ok" if good else "FAIL"))
        t.exit_raw_repl()  # the normal REPL, as `mpremote mount . repl` leaves it
        for i in (1, 2):
            out = []
            t.write_ctrl_d(out.append)
            remounted = "Remount local directory" in b"".join(out).decode(errors="replace")
            t.enter_raw_repl(soft_reset=False)
            r = check(t, module)
            reset = not r["marker"]
            good = remounted and reset and r["ok"] and r["read_ahead"] == want_ra
            passed &= good
            print("%-15s after Ctrl-D %d: read-ahead %-3s  requests %3s  %5d ms  "
                  "reset %s, remounted %s  %s"
                  % (label, i, "on" if r["read_ahead"] else "off",
                     r["requests"] if want_ra else "-", r["ms"],
                     "yes" if reset else "NO", "yes" if remounted else "NO",
                     "ok" if good else "FAIL"))
            t.exit_raw_repl()
            time.sleep(0.2)
        t.enter_raw_repl(soft_reset=False)
        t.umount_local()
    finally:
        t.close()
        transport_serial.fs_hook_code = original
    return passed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", required=True, help="mpremote device")
    ap.add_argument("--chunk", type=int, default=16384)
    ap.add_argument("--mpy-cross", help="mpy-cross command (default: find one)")
    args = ap.parse_args()

    mpy_cross = benchmark.find_mpy_cross(args.mpy_cross)
    benchmark.make_modules(mpy_cross)
    module = "m_100k_mpy" if mpy_cross else "m_100k_py"

    passed = run(args.port, None, module) and run(args.port, args.chunk, module)
    print("PASS" if passed else "FAIL")
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
