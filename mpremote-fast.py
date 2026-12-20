"""mpremote-fast: mpremote with read-ahead for imports over `mount`.

Usage:  python mpremote-fast.py [--chunk BYTES] <mpremote arguments...>
e.g.    python mpremote-fast.py --chunk 16384 mount . run app.py

Without --chunk this is plain mpremote: nothing is patched.

MicroPython's import reads a .py or .mpy file through a buffer of at most
255 bytes (extmod/vfs_reader.c), and mpremote's mount asks for 249. Over
`mount` every refill is a round trip to the host, so a 10 KB module costs
over 40 round trips.

With --chunk, a .py or .mpy file opened with mode "rb" (what import does) is
read ahead from the host in requests of BYTES bytes, and the 249-byte reads are
served from that buffer. A 100 KB module with --chunk 10240 takes 10 requests;
a module smaller than one chunk takes 1. The board holds at most one chunk per
open file. Every other file is read exactly as with plain mpremote.

Only the mount code that mpremote sends to the board is changed, in memory:
mpremote's installed files are not touched and nothing is stored on the board.

MIT licence. https://github.com/StephenDone/mpremote-fast
"""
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


def patch(chunk):
    code = transport_serial.fs_hook_code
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


if __name__ == "__main__":
    chunk = take_chunk_arg(sys.argv)
    if chunk is not None:
        patch(chunk)
    sys.exit(main.main())
