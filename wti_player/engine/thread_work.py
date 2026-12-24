"""How much work one thread of this program has done.

Python can say it for the thread that asks, and for the whole program. This
says it for any one thread, by the number ``threading.get_native_id`` gives.
"""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path


class _MacThread(ctypes.Structure):
    """``proc_threadinfo``. The two times are in thousand-millionths of a second."""

    _fields_ = [
        ("user", ctypes.c_uint64),
        ("system", ctypes.c_uint64),
        ("_rest", ctypes.c_byte * 96),
    ]


#: Asks ``proc_pidinfo`` about a thread, named by its own number.
_BY_THREAD_NUMBER = 15

#: The least Windows asks for before it will say how long a thread has worked.
_MAY_ASK = 0x0800


def seconds_worked(thread: int) -> float | None:
    """The processor time ``thread`` has used. ``None`` when nobody can say."""
    if sys.platform == "darwin":
        return _on_a_mac(thread)
    if sys.platform == "win32":
        return _on_windows(thread)
    if sys.platform.startswith("linux"):
        return _on_linux(thread)
    return None


def naps(thread: int, threads: Path = Path("/proc/self/task")) -> int:
    """How often ``thread`` has lain down of its own accord. Only Linux says."""
    if not sys.platform.startswith("linux"):
        return 0
    try:
        for line in (threads / str(thread) / "status").read_text(errors="replace").splitlines():
            if line.startswith("voluntary_ctxt_switches:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass  # the thread is gone
    return 0


def _on_a_mac(thread: int) -> float | None:
    ask = ctypes.CDLL(None).proc_pidinfo
    ask.argtypes = [
        ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int
    ]
    ask.restype = ctypes.c_int
    told = _MacThread()
    size = ctypes.sizeof(told)
    if ask(os.getpid(), _BY_THREAD_NUMBER, thread, ctypes.byref(told), size) != size:
        return None  # the thread is gone
    return (told.user + told.system) / 1e9


def _on_linux(thread: int, threads: Path = Path("/proc/self/task")) -> float | None:
    """The time it worked and the time it stood in line to work.

    Linux shares a busy computer out evenly, so a thread that never rests may
    get a tenth of a core. Standing in line tells it from one with nothing to do.
    """
    try:
        worked, in_line, _turns = (threads / str(thread) / "schedstat").read_bytes().split()
        if int(worked):
            return (int(worked) + int(in_line)) / 1e9
    except (OSError, ValueError):
        pass  # a Linux built without this, or the thread is gone
    try:
        told = (threads / str(thread) / "stat").read_bytes()
        # The second field is the thread's name in brackets, and a name can have
        # spaces and brackets in it. The two times are the 14th and the 15th.
        fields = told.rpartition(b")")[2].split()
        return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return None  # the thread is gone


def _on_windows(thread: int) -> float | None:
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenThread.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel.OpenThread.restype = ctypes.c_void_p
    kernel.GetThreadTimes.argtypes = [ctypes.c_void_p] * 5
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenThread(_MAY_ASK, 0, thread)
    if not handle:
        return None
    # Began, ended, in the system, in the program: in ten-millionths of a second.
    times = [ctypes.c_uint64() for _ in range(4)]
    try:
        if not kernel.GetThreadTimes(handle, *(ctypes.byref(each) for each in times)):
            return None
    finally:
        kernel.CloseHandle(handle)
    return (times[2].value + times[3].value) / 1e7


__all__ = ["naps", "seconds_worked"]
