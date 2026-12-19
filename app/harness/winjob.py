"""Windows Job Objects: every command the harness starts is put in a job, so the whole process tree can be killed at once
(timeout, Stop, Gaday closing) and has a memory and process-count limit.

``KILL_ON_JOB_CLOSE`` means that if Gaday itself exits or crashes, Windows kills everything the command started.
The ctypes layer is injectable so the logic is tested without Windows (``tests/test_harness_core.py``).
"""
from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes

log = logging.getLogger("gaday.harness")

JobObjectExtendedLimitInformation = 9
JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
PROCESS_SET_QUOTA = 0x0100
PROCESS_TERMINATE = 0x0001


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                  "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32), ("SchedulingClass", ctypes.c_uint32)]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


def limits(memory_mb: int, max_processes: int) -> JOBOBJECT_EXTENDED_LIMIT_INFORMATION:
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION
    if memory_mb > 0:
        flags |= JOB_OBJECT_LIMIT_JOB_MEMORY
        info.JobMemoryLimit = memory_mb * 1024 * 1024
    if max_processes > 0:
        flags |= JOB_OBJECT_LIMIT_ACTIVE_PROCESS
        info.BasicLimitInformation.ActiveProcessLimit = max_processes
    info.BasicLimitInformation.LimitFlags = flags
    return info


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)                         # type: ignore[attr-defined]
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k.SetInformationJobObject.restype = wintypes.BOOL
    k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.AssignProcessToJobObject.restype = wintypes.BOOL
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.TerminateJobObject.restype = wintypes.BOOL
    k.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k.CloseHandle.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    return k


class Job:
    """One job per command. ``available`` is False off Windows or if any call fails (the runner then falls back to
    killing the process tree itself, which it does anyway as a second line)."""

    def __init__(self, memory_mb: int = 4096, max_processes: int = 64, kernel32=None):
        self.k = kernel32
        self.handle = None
        self.available = False
        if kernel32 is None and sys.platform != "win32":
            return
        try:
            self.k = kernel32 or _kernel32()
            h = self.k.CreateJobObjectW(None, None)
            if not h:
                raise OSError("CreateJobObjectW failed")
            info = limits(memory_mb, max_processes)
            if not self.k.SetInformationJobObject(h, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info)):
                self.k.CloseHandle(h)
                raise OSError("SetInformationJobObject failed")
            self.handle = h
            self.available = True
        except Exception as e:                                                 # pragma: no cover - depends on Windows
            log.warning("Job object unavailable (%s); falling back to process-tree kill", e)

    def assign(self, pid: int) -> bool:
        if not self.available:
            return False
        ph = self.k.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
        if not ph:
            return False
        try:
            return bool(self.k.AssignProcessToJobObject(self.handle, ph))
        finally:
            self.k.CloseHandle(ph)

    def terminate(self, code: int = 1) -> None:
        if self.available and self.handle:
            self.k.TerminateJobObject(self.handle, code)

    def close(self) -> None:
        if self.handle:
            self.k.CloseHandle(self.handle)                                    # KILL_ON_JOB_CLOSE ends anything still running
            self.handle = None
            self.available = False
