"""Linux subprocess launcher: terminate on parent death, including the exec'ed media tool."""

import ctypes
import os
import signal
import sys


def parent_death(expected_parent: int) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0 or os.getppid() != expected_parent:
        os._exit(71)


if __name__ == "__main__":
    parent_death(int(sys.argv[1]))
    executable = sys.argv[2]
    if executable not in {"/usr/bin/ffmpeg", "/usr/bin/ffprobe"}:
        os._exit(72)
    os.execv(executable, sys.argv[2:])
