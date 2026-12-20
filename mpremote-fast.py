"""mpremote-fast: mpremote with faster imports over `mount`.

Usage:  python mpremote-fast.py [--chunk BYTES] [--dircache] <mpremote arguments...>
e.g.    python mpremote-fast.py --chunk 16384 --dircache mount . run app.py

Without --chunk or --dircache this is plain mpremote: nothing is patched.

MicroPython's import reads a .py or .mpy file through a buffer of at most
255 bytes (extmod/vfs_reader.c), and mpremote's mount asks for 249. Over
`mount` every refill is a round trip to the host, so a 10 KB module costs
over 40 round trips.

With --chunk, a .py or .mpy file opened with mode "rb" (what import does) is
read ahead from the host in requests of BYTES bytes, and the 249-byte reads are
served from that buffer. A 100 KB module with --chunk 10240 takes 10 requests;
a module smaller than one chunk takes 1. The board holds at most one chunk per
open file. Every other file is read exactly as with plain mpremote.

With --dircache, the board lists each mounted folder once, in one round trip,
and answers "file not found" from that listing. An import that misses a
sys.path folder stats name, name.py and name.mpy there, so each miss over
`mount` otherwise costs three round trips per folder. A name that is in the
listing still gets a real stat. Writing, removing or renaming anything, or
making or removing a folder, through the mount clears the cache. Files created
on the computer during a run are not seen until the next run or Ctrl-D, and
names must match in case even on a case-insensitive computer.

Only the mount code that mpremote sends to the board is changed, in memory:
mpremote's installed files are not touched and nothing is stored on the board.

MIT licence. https://github.com/StephenDone/mpremote-fast
"""
import os
import sys

from mpremote import main, transport_serial

# Added to mpremote's mount code (which is sent to the board), with 1-space
# indents to match that code after mpremote compresses it.
READ_AHEAD = """\
class RemoteChunkFile(io.IOBase):
 refills = 0
 def __init__(self, f, n):
  self.f = f
  self.n = n
  self.b = b''
  self.p = 0
  self.eof = False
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
  self.b = self.f.read(self.n)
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
  if self.f:
   self.f.close()
   self.f = None
  self.b = b''
"""
# readinto fills buf completely unless the file ends: MicroPython's import
# reader takes a short read as the end of the file.

OPEN_RETURN = "  return RemoteFile(c, fd, mode.find('b') == -1)\n"
MOUNT_DEF = "def __mount():\n"

# --- Folder cache (--dircache) ----------------------------------------------
# A failed import lookup stats name, name.py and name.mpy in every sys.path
# folder, one round trip each. With --dircache, the board lists a folder once
# (one round trip, via the extra host command below) and answers "not found"
# from that listing. A name that is in the listing still gets a real stat, so
# sizes and times stay right. Any write through the mount clears the cache.
CMD_LISTDIR_ALL = 14

FS_INIT = " def __init__(self, cmd):\n  self.cmd = cmd\n"
FS_STAT = " def stat(self, path):\n"
FS_OPEN = " def open(self, path, mode):\n"
FS_MUTATORS = [" def remove(self, path):\n", " def rename(self, old, new):\n",
               " def mkdir(self, path):\n", " def rmdir(self, path):\n"]

DIRCACHE_STAT = """\
 def _ls(self, d):
  e = self.dc.get(d)
  if e is None:
   c = self.cmd
   c.begin(%d)
   c.wstr(d)
   res = c.rs8()
   if res < 0:
    e = -res
   else:
    e = set(str(n, 'utf8') for n in bytes(c.rbytes(None)).split(b'\\x00') if n)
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
  if n not in e:
   raise OSError(2)
  return self._stat(path)
 def _stat(self, path):
""" % CMD_LISTDIR_ALL


def do_listdir_all(self):
    """Host side of CMD_LISTDIR_ALL: send every name in a folder in one reply."""
    path = self.root + self.rd_str()
    try:
        self.path_check(path)
        names = os.listdir(path)
    except OSError as er:
        self.wr_s8(-abs(er.errno))
    else:
        self.wr_s8(0)
        self.wr_bytes(b"\0".join(n.encode("utf8") for n in names))


def patch_dircache(code):
    needed = [FS_INIT, FS_STAT, FS_OPEN] + FS_MUTATORS
    if any(code.count(s) != 1 for s in needed):
        sys.exit("mpremote-fast: this mpremote version's mount code is not the "
                 "one expected; use plain mpremote")
    if CMD_LISTDIR_ALL in transport_serial.PyboardCommand.cmd_table:
        sys.exit("mpremote-fast: mpremote already uses command %d; use plain mpremote"
                 % CMD_LISTDIR_ALL)
    code = code.replace(FS_INIT, FS_INIT + "  self.dc = {}\n")
    code = code.replace(FS_STAT, DIRCACHE_STAT)
    # Opening for anything but reading, and every other change, clears the cache.
    code = code.replace(FS_OPEN, FS_OPEN + "  if mode.strip('rbt'):\n   self.dc = {}\n")
    for m in FS_MUTATORS:
        code = code.replace(m, m + "  self.dc = {}\n")
    transport_serial.PyboardCommand.cmd_table[CMD_LISTDIR_ALL] = do_listdir_all
    return code


def patch(chunk, dircache):
    code = transport_serial.fs_hook_code
    if dircache:
        code = patch_dircache(code)
    if chunk is None:
        transport_serial.fs_hook_code = code
        return
    if code.count(OPEN_RETURN) != 1 or code.count(MOUNT_DEF) != 1:
        sys.exit("mpremote-fast: this mpremote version's mount code is not the "
                 "one expected; use plain mpremote")
    new_return = (
        "  f = RemoteFile(c, fd, mode.find('b') == -1)\n"
        "  if mode == 'rb' and (path.endswith('.py') or path.endswith('.mpy')):\n"
        "   return RemoteChunkFile(f, %d)\n"
        "  return f\n" % chunk
    )
    code = code.replace(OPEN_RETURN, new_return)
    code = code.replace(MOUNT_DEF, READ_AHEAD + MOUNT_DEF)
    transport_serial.fs_hook_code = code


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


def take_dircache_arg(argv):
    """Remove a leading --dircache option from argv and say whether it was there."""
    if len(argv) > 1 and argv[1] == "--dircache":
        del argv[1]
        return True
    return False


if __name__ == "__main__":
    # --chunk and --dircache may come in either order, before mpremote's arguments.
    dircache = take_dircache_arg(sys.argv)
    chunk = take_chunk_arg(sys.argv)
    dircache = take_dircache_arg(sys.argv) or dircache
    if chunk is not None or dircache:
        patch(chunk, dircache)
    sys.exit(main.main())
