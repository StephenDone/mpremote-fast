"""mpremote-fast: mpremote with faster imports over `mount`.

Usage:  python mpremote-fast.py [--reset] [--chunk BYTES] [--dircache] [--mpy]
            [--cache-on-board] [--clear-board-cache] <mpremote arguments...>
e.g.    python mpremote-fast.py --reset --cache-on-board --chunk 16384 --mpy
            connect COM5 mount . run app.py
        python mpremote-fast.py --clear-board-cache connect COM5

Without any of these options this is plain mpremote: nothing is patched. With
any of them, mpremote also checks for replies from the board every 1 ms
instead of every 10 ms.

With --reset, the board is hard-reset (machine.reset(), without a soft reset
first) and mpremote-fast waits until its port, taken from `connect <port>`,
can be opened again, before mpremote starts.

With --cache-on-board, the mount program that mpremote sends to the board
each time it mounts (about 8 KB, 0.45 s on the board tested) is kept in the
board's flash, in /.mpremote-fast, compiled to .mpy when mpy-cross matches the
board. Later mounts load that copy with a short stub instead. The copy is
named by a hash of the program, so new options or versions save a new copy,
and only the newest is kept. If the copy is missing or fails to load, the
program is sent as before and saved again. --clear-board-cache deletes
/.mpremote-fast from the board, before anything else is done; given with only
`connect <port>`, that is all it does.

MicroPython's import reads a .py or .mpy file through a buffer of at most
255 bytes (extmod/vfs_reader.c), and mpremote's mount asks for 249. Over
`mount` every refill is a round trip to the host, so a 10 KB module costs
over 40 round trips, plus one each to open and close it.

With --chunk, a .py or .mpy file opened with mode "rb" (what import does) is
read from the host in requests of BYTES bytes, and the 249-byte reads are
served from that buffer. Each request names the file and an offset, and the
host opens, reads and closes the file in that one round trip, so opening the
file fetches its first chunk and nothing is left open on the host. A module
smaller than one chunk takes 1 request; a 100 KB module with --chunk 10240
takes 10 or 11. The board holds at most one chunk per open file. Every other
file is read exactly as with plain mpremote.

With --dircache, the board lists each mounted folder once, in one round trip,
with each entry's stat (type, size and times), and answers stat from that
listing. An import that misses a sys.path folder stats name, name.py and
name.mpy there, so each miss over `mount` otherwise costs three round trips
per folder, and a hit one more. Writing, removing or renaming anything, or
making or removing a folder, through the mount clears the cache. Files created
or changed on the computer during a run are not seen until the next run or
Ctrl-D, and names must match in case even on a case-insensitive computer.

With --mpy (which turns on --dircache), the host compiles each .py module in
a mounted folder with mpy-cross, in parallel, the first time the board lists
that folder, and lists it to the board as .mpy, so the board loads compiled
code instead of compiling the source itself. The board sends its .mpy
version and architecture with each listing request: if mpy-cross emits a
different version, --mpy turns itself off with a message, and -march is set
from the board. Compiled files are cached on the host, named by a hash of the
source's path, time and size, so only new or edited files are compiled again.
A .py that does not compile, or that has a .mpy beside it in the folder, is
left as it is. The board's stat no longer sees the .py names (os.listdir
still does), and a file opened as foo.mpy reads the compiled module.
Tracebacks name the source, e.g. /remote/lib/foo.py, with its line numbers.

Only the mount code that mpremote sends to the board, and mpremote's command
table, are changed, in memory: mpremote's installed files are not touched, and
nothing is stored on the board unless --cache-on-board is given.

MIT licence. https://github.com/StephenDone/mpremote-fast
"""
import hashlib
import os
import re
import struct
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

from mpremote import main, transport_serial

# Two commands are added to the protocol between board and host.
CMD_LISTDIR_STAT = 14  # --dircache: a folder's names and stats in one reply
CMD_READ_AT = 15       # --chunk: up to n bytes of a file at an offset

# Code added to mpremote's mount code (which is sent to the board), with
# 1-space indents to match that code after mpremote compresses it.

# --- Read-ahead (--chunk) -----------------------------------------------------
READ_AHEAD = """\
class RemoteChunkFile(io.IOBase):
 refills = 0
 def __init__(self, c, path, n):
  self.c = c
  self.path = path
  self.n = n
  self.o = 0
  self.b = b''
  self.p = 0
  self.eof = False
  self._fill()
 def __enter__(self):
  return self
 def __exit__(self, a, b, c):
  self.close()
 def ioctl(self, request, arg):
  if request == 4:
   self.close()
   return 0
  if request == 11:
   return 249
  return -1
 def _fill(self):
  if self.eof:
   return False
  c = self.c
  c.begin(%d)
  c.wstr(self.path)
  c.ws32(self.o)
  c.ws32(self.n)
  res = c.rs8()
  if res < 0:
   c.end()
   raise OSError(-res)
  self.b = bytes(c.rbytes(None))
  c.end()
  self.o += len(self.b)
  self.p = 0
  RemoteChunkFile.refills += 1
  if len(self.b) < self.n:
   self.eof = True
  return len(self.b) > 0
 def readinto(self, buf):
  n = len(buf)
  got = 0
  while got < n:
   if self.p >= len(self.b) and not self._fill():
    break
   k = min(n - got, len(self.b) - self.p)
   buf[got:got + k] = memoryview(self.b)[self.p:self.p + k]
   self.p += k
   got += k
  return got
 def read(self, n=-1):
  out = []
  while n:
   if self.p >= len(self.b) and not self._fill():
    break
   k = len(self.b) - self.p if n < 0 else min(n, len(self.b) - self.p)
   out.append(self.b[self.p:self.p + k])
   self.p += k
   if n > 0:
    n -= k
  return b''.join(out)
 def close(self):
  self.b = b''
  self.eof = True
""" % CMD_READ_AT
# readinto fills buf completely unless the file ends: MicroPython's import
# reader takes a short read as the end of the file. __init__ fetches the first
# chunk, so opening a missing file raises OSError there, as RemoteFile does.

READ_AHEAD_OPEN = (
    "  if mode == 'rb' and (path.endswith('.py') or path.endswith('.mpy')):\n"
    "   return RemoteChunkFile(self.cmd, self._abspath(path), %d)\n"
)

# --- Folder cache (--dircache) ------------------------------------------------
# Each folder is listed once with every entry's stat, and stat is answered from
# that listing: a name not in it is "not found" at once, and a name in it gets
# the listed stat. An entry the host would not stat (a link outside the mount
# without `mount -l`, say) is listed with mode 0xFFFFFFFF and the error number
# in place of the size, and stat raises that error. Without an error number,
# stat asks the host as before.
DIRCACHE_STAT = """\
 def _ls(self, d):
  e = self.dc.get(d)
  if e is None:
   c = self.cmd
   c.begin(%d)
   c.wstr(d)
   c.ws32(self.mv)
   res = c.rs8()
   if res < 0:
    e = -res
   else:
    e = {}
    b = bytes(c.rbytes(None))
    i = 0
    while i < len(b):
     s = struct.unpack_from('<IIIIIH', b, i)
     i += 22
     e[str(b[i:i + s[5]], 'utf8')] = s
     i += s[5]
   c.end()
   self.dc[d] = e
  return e
 def stat(self, path):
  p = self._abspath(path)
  if '//' in p or '/.' in p or p.endswith('/'):
   return self._stat(path)
  d, n = p.rsplit('/', 1)
  e = self._ls(d or '/')
  if isinstance(e, int):
   raise OSError(e)
  s = e.get(n)
  if s is None:
   raise OSError(2)
  if s[0] == 0xFFFFFFFF:
   if s[1]:
    raise OSError(s[1])
   return self._stat(path)
  return s[0], 0, 0, 0, 0, 0, s[1], s[2], s[3], s[4]
 def _stat(self, path):
""" % CMD_LISTDIR_STAT

FS_INIT = " def __init__(self, cmd):\n  self.cmd = cmd\n"
FS_STAT = " def stat(self, path):\n"
FS_OPEN = " def open(self, path, mode):\n"
FS_MUTATORS = [" def remove(self, path):\n", " def rename(self, old, new):\n",
               " def mkdir(self, path):\n", " def rmdir(self, path):\n"]
MOUNT_DEF = "def __mount():\n"


# --- Host side of the added commands -----------------------------------------
def _u32(x):
    return int(x) & 0xFFFFFFFF


def _virtual(self):
    """Board path of each compiled module (e.g. /lib/foo.mpy) -> its cached .mpy."""
    v = getattr(self, "mpy_virtual", None)
    if v is None:
        v = self.mpy_virtual = {}
    return v


def _stat_fields(st):
    return (st.st_mode, min(st.st_size, 0xFFFFFFFF), st.st_atime, st.st_mtime, st.st_ctime)


def do_listdir_stat(self):
    """CMD_LISTDIR_STAT: every entry of a folder, with its stat, in one reply.

    With --mpy, foo.py is listed as foo.mpy, compiled on the way, unless the
    folder already has a foo.mpy or foo.py does not compile.
    """
    board_dir = self.rd_str()
    board_mpy = self.rd_s32()
    path = self.root + board_dir
    try:
        self.path_check(path)
        names = os.listdir(path)
    except OSError as er:
        self.wr_s8(-abs(er.errno))
        return
    stats, errors = {}, {}
    for name in names:
        try:
            full = path + "/" + name
            self.path_check(full)
            stats[name] = os.stat(full)
        except OSError as er:
            # Sent as the error stat gives, so the board raises it without asking.
            stats[name] = None
            errors[name] = abs(er.errno or 0)
    compiled = {}
    if MPY and MPY.use_board(board_mpy):
        base = board_dir.rstrip("/") + "/"
        sources = [n for n in names if n.endswith(".py") and n[:-3] + ".mpy" not in stats
                   and stats[n] is not None and not os.path.isdir(path + "/" + n)]
        outs = MPY.compile_all([(path + "/" + n, "/remote" + base + n) for n in sources])
        for n, out in zip(sources, outs):
            if out:
                compiled[n] = out
                _virtual(self)[base + n[:-3] + ".mpy"] = out
    out = []
    for name in names:
        if name in compiled:
            name, st = name[:-3] + ".mpy", os.stat(compiled[name])
        else:
            st = stats[name]
        fields = _stat_fields(st) if st else (0xFFFFFFFF, errors[name], 0, 0, 0)
        nb = name.encode("utf8")
        out.append(struct.pack("<IIIIIH", *map(_u32, fields), len(nb)) + nb)
    self.wr_s8(0)
    self.wr_bytes(b"".join(out))


def do_read_at(self):
    """CMD_READ_AT: up to n bytes of a file from an offset; open, read, close."""
    board_path = self.rd_str()
    offset = self.rd_s32()
    n = self.rd_s32()
    path = _virtual(self).get(board_path)
    try:
        if path is None:
            path = self.root + board_path
            self.path_check(path)
        with open(path, "rb") as f:
            f.seek(offset)
            data = f.read(n)
    except OSError as er:
        self.wr_s8(-abs(er.errno))
    else:
        self.wr_s8(0)
        self.wr_bytes(data)


# --- Compiled modules (--mpy) ---------------------------------------------------
# mpy-cross -march names, by the architecture number in sys.implementation._mpy.
MPY_ARCHS = [None, "x86", "x64", "armv6", "armv6m", "armv7m", "armv7em", "armv7emsp",
             "armv7emdp", "xtensa", "xtensawin", "rv32imc", "rv64imc"]


class MpyCompiler:
    """Compiles .py files with mpy-cross, for the board, into a cache on the host.

    A compiled file is named by a hash of the source's path, modification time
    and size and of the compiler and its options, so a cached file is never
    stale: an edited source gets a new name and is compiled again.
    """

    def __init__(self, exe):
        self.exe = exe
        r = subprocess.run([exe, "--version"], capture_output=True, text=True)
        self.version = r.stdout.strip()
        m = re.search(r"mpy v(\d+)\.(\d+)", self.version)
        self.emits = (int(m.group(1)), int(m.group(2))) if m else None
        self.board = None  # the board's sys.implementation._mpy
        self.on = False
        self.args = []
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.cache")
        self.cache = os.path.join(base, "mpremote-fast", "mpy")
        self.pool = ThreadPoolExecutor(os.cpu_count() or 4)

    def use_board(self, board_mpy):
        """Say whether to compile for this board; warn once if it cannot."""
        if board_mpy == self.board:
            return self.on
        self.board = board_mpy
        version, sub, arch = board_mpy & 0xFF, (board_mpy >> 8) & 3, (board_mpy >> 10) & 0xF
        self.on = board_mpy != 0 and (version, sub) == self.emits
        if not self.on:
            board = "v%d.%d" % (version, sub) if board_mpy else "an unknown version"
            sys.stdout.write(
                "mpremote-fast: --mpy is off: the board loads .mpy %s, and %s. Install "
                "the mpy-cross for the board's MicroPython version.\r\n" % (board, self.version))
        self.args = ["-march=" + MPY_ARCHS[arch]] if 0 < arch < len(MPY_ARCHS) else []
        return self.on

    def compile(self, src, name_on_board):
        """Return the path of src compiled, or None if it does not compile."""
        st = os.stat(src)
        key = "|".join([os.path.realpath(src), str(st.st_mtime_ns), str(st.st_size),
                        name_on_board, self.version] + self.args)
        out = os.path.join(self.cache, hashlib.sha1(key.encode()).hexdigest() + ".mpy")
        if os.path.exists(out):
            return out
        os.makedirs(self.cache, exist_ok=True)
        tmp = "%s.%d.%d.tmp" % (out, os.getpid(), threading.get_ident())
        r = subprocess.run([self.exe] + self.args + ["-s", name_on_board, "-o", tmp, src],
                           capture_output=True)
        if r.returncode != 0 or not os.path.exists(tmp):
            # Leave the .py for the board, which reports the error itself.
            if os.path.exists(tmp):
                os.remove(tmp)
            return None
        os.replace(tmp, out)
        return out

    def compile_all(self, items):
        """Compile (src, name_on_board) pairs in parallel; results in order."""
        return list(self.pool.map(lambda item: self.compile(*item), items))


MPY = None  # an MpyCompiler when --mpy is given


def _replay(self, handler, *strings):
    """Run one of mpremote's handlers on strings already read from the board."""
    pending = list(reversed(strings))
    real = type(self).rd_str
    self.rd_str = lambda: pending.pop() if pending else real(self)
    try:
        handler(self)
    finally:
        del self.rd_str


def make_do_stat(original):
    def do_stat(self):
        board_path = self.rd_str()
        path = _virtual(self).get(board_path)
        if path is None:
            return _replay(self, original, board_path)
        try:
            st = os.stat(path)
        except OSError as er:
            self.wr_s8(-abs(er.errno))
            return
        self.wr_s8(0)
        for x in _stat_fields(st):
            self.wr_u32(_u32(x))
    return do_stat


def make_do_open(original):
    def do_open(self):
        board_path = self.rd_str()
        mode = self.rd_str()
        path = _virtual(self).get(board_path)
        if path is None or mode != "rb":
            return _replay(self, original, board_path, mode)
        try:
            f = open(path, "rb")
        except OSError as er:
            self.wr_s8(-abs(er.errno))
            return
        try:
            fd = self.data_files.index(None)
            self.data_files[fd] = (f, False)
        except ValueError:
            fd = len(self.data_files)
            self.data_files.append((f, False))
        self.wr_s8(fd)
    return do_open


def find_mpy_cross():
    try:
        import mpy_cross
        exe = getattr(mpy_cross, "mpy_cross", None)
        if exe and os.path.exists(exe):
            return exe
    except ImportError:
        pass
    import shutil
    return shutil.which("mpy-cross")


# --- Faster polling -------------------------------------------------------------
# mpremote's read_until() sleeps 10 ms whenever no data is waiting, so every
# reply from the board can arrive up to 10 ms before the host looks at it. With
# 1 ms, one app's start went from 1.93 s to 1.78 s (2 ms: 1.81 s; 0.5 ms: no
# better than 1 ms). Only that sleep changes: the 10 ms pause between 256-byte
# writes on boards without raw-paste mode paces data that has no flow control.
POLL_SECONDS = 0.001


def patch_poll():
    real = transport_serial.time
    import types

    def sleep(seconds):
        if seconds == 0.01 and sys._getframe(1).f_code.co_name == "read_until":
            seconds = POLL_SECONDS
        real.sleep(seconds)

    shim = types.ModuleType("time")
    shim.__dict__.update({k: v for k, v in vars(real).items() if not k.startswith("__")})
    shim.sleep = sleep
    transport_serial.time = shim


# --- Mount program kept on the board (--cache-on-board) ------------------------
# Each run, mpremote sends its mount program (about 8 KB with mpremote-fast's
# additions) to the board, which took 0.45 s on the board tested. With
# --cache-on-board, a compiled copy is kept in the board's flash, in
# BOARD_DIR, named by a hash of the program, and a short stub loads it. If
# there is no copy (or it fails to load), the program is sent as before and
# then saved for next time. A new mpremote, mpremote-fast or set of options
# changes the program, so its hash, and only the newest copy is kept.
BOARD_DIR = "/.mpremote-fast"
HOOK_FORMAT = "mpf-hook-1"  # change to invalidate every stored copy

LOAD_STUB = """\
try:
 import sys
 sys.path.insert(0, '%(dir)s')
 try:
  import %(mod)s as _mpf
 finally:
  sys.path.pop(0)
 for _k in dir(_mpf):
  if not _k.startswith('__') or _k == '__mount':
   globals()[_k] = getattr(_mpf, _k)
 print('MPF-LOADED')
except Exception as e:
 print('MPF-MISSING', repr(e))
"""

STORE_BEGIN = """\
import os, binascii
try:
 os.mkdir('%(dir)s')
except OSError:
 pass
_mpf_f = open('%(dir)s/%(mod)s.tmp', 'wb')
"""
STORE_CHUNK = "_mpf_f.write(binascii.a2b_base64(%r))"
STORE_END = """\
_mpf_f.close()
del _mpf_f
for _n in os.listdir('%(dir)s'):
 if _n != '%(mod)s.tmp':
  os.remove('%(dir)s/' + _n)
os.rename('%(dir)s/%(mod)s.tmp', '%(dir)s/%(file)s')
print('MPF-STORED')
"""

CLEAR_BOARD = """\
import os
try:
 for _n in os.listdir('%(dir)s'):
  os.remove('%(dir)s/' + _n)
 os.rmdir('%(dir)s')
 print('MPF-CLEARED')
except OSError:
 print('MPF-NOTHING')
""" % {"dir": BOARD_DIR}


def _hook_name(code):
    return "hook_" + hashlib.sha1((HOOK_FORMAT + code).encode()).hexdigest()[:12]


def _compile_hook(transport, code):
    """The hook as .mpy bytes if mpy-cross matches the board, else as source."""
    exe = find_mpy_cross()
    if exe:
        board_mpy = transport.eval("getattr(__import__('sys').implementation, '_mpy', 0)")
        compiler = MPY or MpyCompiler(exe)
        if board_mpy and (board_mpy & 0xFF, (board_mpy >> 8) & 3) == compiler.emits:
            import tempfile
            with tempfile.TemporaryDirectory() as tmp:
                src, out = os.path.join(tmp, "hook.py"), os.path.join(tmp, "hook.mpy")
                with open(src, "w", newline="\n") as f:
                    f.write(code)
                r = subprocess.run([exe, "-s", "mpremote-fast-hook", "-o", out, src],
                                   capture_output=True)
                if r.returncode == 0:
                    with open(out, "rb") as f:
                        return f.read(), ".mpy"
    return code.encode("utf8"), ".py"


def _store_hook(transport, original_exec, code, mod):
    import binascii
    data, ext = _compile_hook(transport, code)
    names = {"dir": BOARD_DIR, "mod": mod, "file": mod + ext}
    try:
        original_exec(transport, STORE_BEGIN % names)
        for i in range(0, len(data), 3072):
            b64 = binascii.b2a_base64(data[i:i + 3072], newline=False).decode()
            original_exec(transport, STORE_CHUNK % b64)
        original_exec(transport, STORE_END % names)
    except transport_serial.TransportExecError as er:
        sys.stdout.write("mpremote-fast: could not keep the mount program on the board "
                         "(%s); it will be sent each time\r\n" % er.error_output.strip())


def patch_cache_on_board():
    original_exec = transport_serial.SerialTransport.exec

    def exec_(self, command, data_consumer=None):
        code = transport_serial.fs_hook_code
        if command is not code and command != code:
            return original_exec(self, command, data_consumer)
        mod = _hook_name(code)
        out = original_exec(self, LOAD_STUB % {"dir": BOARD_DIR, "mod": mod})
        if b"MPF-LOADED" in out:
            return b""
        ret = original_exec(self, code, data_consumer)
        _store_hook(self, original_exec, code, mod)
        return ret

    transport_serial.SerialTransport.exec = exec_


def clear_board_cache(port):
    """Delete the mount program kept on the board by --cache-on-board."""
    t = transport_serial.SerialTransport(port, baudrate=115200)
    try:
        t.enter_raw_repl(soft_reset=False)
        out = t.exec(CLEAR_BOARD)
    finally:
        t.close()
    if b"MPF-CLEARED" in out:
        sys.stdout.write("mpremote-fast: removed %s from the board\n" % BOARD_DIR)
    else:
        sys.stdout.write("mpremote-fast: nothing to remove: %s is not on the board\n" % BOARD_DIR)
    sys.stdout.flush()


# --- Patching -----------------------------------------------------------------
def _fail(msg="this mpremote version's mount code is not the one expected"):
    sys.exit("mpremote-fast: %s; use plain mpremote" % msg)


def _add_command(number, handler):
    table = transport_serial.PyboardCommand.cmd_table
    if number in table:
        _fail("mpremote already uses command %d" % number)
    table[number] = handler


def patch(chunk, dircache=False, mpy=False):
    global MPY
    if mpy:
        exe = find_mpy_cross()
        if not exe:
            sys.exit("mpremote-fast: --mpy needs mpy-cross: pip install mpy-cross==<the "
                     "board's MicroPython version>")
        MPY = MpyCompiler(exe)
        dircache = True  # the board finds the compiled modules in the cached listing
        table = transport_serial.PyboardCommand.cmd_table
        cmds = transport_serial.fs_hook_cmds
        table[cmds["CMD_STAT"]] = make_do_stat(table[cmds["CMD_STAT"]])
        table[cmds["CMD_OPEN"]] = make_do_open(table[cmds["CMD_OPEN"]])
    code = transport_serial.fs_hook_code
    needed = [FS_INIT, FS_STAT, FS_OPEN, MOUNT_DEF] + FS_MUTATORS
    if any(code.count(s) != 1 for s in needed):
        _fail()
    if dircache:
        # The board's .mpy format goes with each listing request, for --mpy.
        code = code.replace(FS_INIT, FS_INIT + "  self.dc = {}\n  import sys\n"
                            "  self.mv = getattr(sys.implementation, '_mpy', 0)\n")
        code = code.replace(FS_STAT, DIRCACHE_STAT)
        # Opening for anything but reading, and every other change, clears it.
        code = code.replace(FS_OPEN, FS_OPEN + "  if mode.strip('rbt'):\n   self.dc = {}\n")
        for m in FS_MUTATORS:
            code = code.replace(m, m + "  self.dc = {}\n")
        _add_command(CMD_LISTDIR_STAT, do_listdir_stat)
    if chunk is not None:
        code = code.replace(FS_OPEN, FS_OPEN + READ_AHEAD_OPEN % chunk)
        code = code.replace(MOUNT_DEF, READ_AHEAD + MOUNT_DEF)
        _add_command(CMD_READ_AT, do_read_at)
    transport_serial.fs_hook_code = code


# --- Command line ---------------------------------------------------------------
def take_chunk_arg(argv):
    """Remove a leading --chunk option from argv and return its value."""
    if len(argv) < 2 or not argv[1].startswith("--chunk"):
        return None
    if argv[1].startswith("--chunk="):
        value, rest = argv[1][len("--chunk="):], argv[2:]
    elif argv[1] == "--chunk" and len(argv) > 2:
        value, rest = argv[2], argv[3:]
    else:
        sys.exit("mpremote-fast: --chunk needs a size in bytes")
    if not value.isdigit() or int(value) < 1:
        sys.exit("mpremote-fast: --chunk must be a whole number of bytes, 1 or more")
    argv[1:] = rest
    return int(value)


def take_options(argv):
    """Remove leading --chunk, --dircache and --mpy options, in any order."""
    chunk, flags = None, set()
    while len(argv) > 1:
        if argv[1].startswith("--chunk"):
            chunk = take_chunk_arg(argv)
        elif argv[1] in ("--dircache", "--mpy", "--reset", "--cache-on-board",
                         "--clear-board-cache"):
            flags.add(argv.pop(1))
        else:
            break
    take_options.reset = "--reset" in flags
    take_options.cache_on_board = "--cache-on-board" in flags
    take_options.clear_board_cache = "--clear-board-cache" in flags
    return chunk, "--dircache" in flags, "--mpy" in flags


# --- Hard reset first (--reset) -------------------------------------------------
def port_from_args(argv):
    """The port given to mpremote's `connect`, or None."""
    for i, a in enumerate(argv[1:-1], 1):
        if a == "connect":
            return argv[i + 1]
    return None


def hard_reset_and_wait(port, timeout=15.0, interrupt_after=3.0):
    """Hard-reset the board (machine.reset()), then wait until it answers again.

    No soft reset is done on the way in: on some boards a driver that is still
    running does not survive one. Afterwards the port is opened, Enter sent,
    and the board's ">" prompt awaited, again and again: a port on the chip's
    own USB (TinyUSB) disappears or refuses to open while the board restarts,
    but an ESP USB Serial/JTAG port, or a USB-serial bridge, stays open
    throughout, so only an answer shows that the board is back. If the port
    opens but nothing answers (a main.py running at boot, say), one Ctrl-C is
    sent after `interrupt_after` seconds. Ports are opened and closed through
    mpremote's own transport, which avoids a DTR/RTS sequence that resets ESP
    chips on Windows.
    """
    import time

    t = transport_serial.SerialTransport(port, baudrate=115200)
    try:
        t.enter_raw_repl(soft_reset=False)
        t.exec_raw_no_follow("import time, machine; time.sleep_ms(100); machine.reset()")
    finally:
        t.close()
    time.sleep(0.3)  # past the 100 ms before machine.reset(): the old program cannot answer
    start = time.monotonic()
    interrupted = False
    while time.monotonic() - start < timeout:
        try:
            t = transport_serial.SerialTransport(port, baudrate=115200, timeout=0.05)
        except transport_serial.TransportError:
            time.sleep(0.02)
            continue
        try:
            if not interrupted and time.monotonic() - start > interrupt_after:
                t.serial.write(b"\x03")
                interrupted = True
            t.serial.write(b"\r")
            if b">" in t.serial.read_until(b">", 256):
                return
        except OSError:
            pass  # includes serial.SerialException: the board is still restarting
        finally:
            try:
                t.close()
            except OSError:
                pass
        time.sleep(0.02)
    sys.exit("mpremote-fast: %s did not answer after the reset" % port)


if __name__ == "__main__":
    chunk, dircache, mpy = take_options(sys.argv)
    o = take_options
    if chunk is not None or dircache or mpy or o.reset or o.cache_on_board or o.clear_board_cache:
        patch_poll()
    if o.reset or o.clear_board_cache:
        port = port_from_args(sys.argv)
        if not port:
            sys.exit("mpremote-fast: --reset and --clear-board-cache need the port, "
                     "given as `connect <port>`")
        if o.clear_board_cache:
            clear_board_cache(port)
            if sys.argv[1:] == ["connect", port]:
                sys.exit(0)  # nothing else asked for
        if o.reset:
            hard_reset_and_wait(port)
    if chunk is not None or dircache or mpy:
        patch(chunk, dircache, mpy)
    if o.cache_on_board:
        patch_cache_on_board()
    sys.exit(main.main())
