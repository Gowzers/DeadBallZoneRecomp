#!/usr/bin/env python3
"""Run a command (e.g. a configure or build) and report wall time, CPU time and peak memory.

Usage:
  python tools/measure_build.py [--label NAME] [--json OUT] -- COMMAND [ARGS...]

The command's own output passes through unchanged; the summary goes to stderr at the end
(and to --json OUT as one JSON object). The exit status is the command's.

Windows: this process puts itself in a new Job Object before starting the command, so the
command and every process it starts (cmake, ninja, each compiler) are counted:
  - peak_process_mb: the largest commit charge (private bytes) any one process reached;
  - peak_all_mb: the largest commit charge of all those processes together at one time,
    i.e. the memory a PC needs for the build (includes this small Python process);
  - cpu_s: user + kernel time of every process in the job;
  - processes: how many processes the job started.
Linux/macOS: peak_process_mb is the largest resident set of any waited-for descendant
(getrusage RUSAGE_CHILDREN); peak_all_mb is not measured (null). cpu_s as on Windows.

Standard library only.
"""

import argparse
import json
import os
import subprocess
import sys
import time

MB = 1024 * 1024


def _win_job():
    """Create a Job Object holding this process; return (query function) or raise OSError."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class BASIC_LIMIT(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class EXTENDED_LIMIT(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC_LIMIT),
                    ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    class BASIC_ACCOUNTING(ctypes.Structure):
        _fields_ = [("TotalUserTime", ctypes.c_int64),
                    ("TotalKernelTime", ctypes.c_int64),
                    ("ThisPeriodTotalUserTime", ctypes.c_int64),
                    ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                    ("TotalPageFaultCount", wintypes.DWORD),
                    ("TotalProcesses", wintypes.DWORD),
                    ("ActiveProcesses", wintypes.DWORD),
                    ("TotalTerminatedProcesses", wintypes.DWORD)]

    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                              wintypes.DWORD, ctypes.c_void_p]
    job = k32.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    if not k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()):
        raise ctypes.WinError(ctypes.get_last_error())

    def query():
        ext, acc = EXTENDED_LIMIT(), BASIC_ACCOUNTING()
        if not k32.QueryInformationJobObject(job, 9, ctypes.byref(ext), ctypes.sizeof(ext), None):
            raise ctypes.WinError(ctypes.get_last_error())
        if not k32.QueryInformationJobObject(job, 1, ctypes.byref(acc), ctypes.sizeof(acc), None):
            raise ctypes.WinError(ctypes.get_last_error())
        return {"peak_process_mb": round(ext.PeakProcessMemoryUsed / MB, 1),
                "peak_all_mb": round(ext.PeakJobMemoryUsed / MB, 1),
                "cpu_s": round((acc.TotalUserTime + acc.TotalKernelTime) / 1e7, 1),
                "processes": acc.TotalProcesses}
    return query


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--label", default="", help="name stored in the summary")
    ap.add_argument("--json", help="also write the summary to this file (UTF-8 JSON)")
    ap.add_argument("command", nargs=argparse.REMAINDER, help="-- COMMAND [ARGS...]")
    a = ap.parse_args()
    cmd = a.command[1:] if a.command[:1] == ["--"] else a.command
    if not cmd:
        ap.error("no command given (put it after --)")

    query = _win_job() if os.name == "nt" else None
    t0 = time.monotonic()
    rc = subprocess.call(cmd)
    wall = time.monotonic() - t0
    summary = {"label": a.label, "command": cmd, "exit": rc, "wall_s": round(wall, 1)}
    if query:
        summary.update(query())
    else:
        import resource
        ru = resource.getrusage(resource.RUSAGE_CHILDREN)
        scale = 1 if sys.platform == "darwin" else 1024  # ru_maxrss: bytes on macOS, KiB on Linux
        summary.update({"peak_process_mb": round(ru.ru_maxrss * scale / MB, 1),
                        "peak_all_mb": None,
                        "cpu_s": round(ru.ru_utime + ru.ru_stime, 1),
                        "processes": None})
    line = ("measure_build {label}: exit {exit}, wall {wall_s} s, cpu {cpu_s} s, "
            "peak process {peak_process_mb} MB, peak all {peak_all_mb} MB, "
            "processes {processes}").format(**summary)
    print(line, file=sys.stderr, flush=True)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=1)
            f.write("\n")
    return rc


if __name__ == "__main__":
    sys.exit(main())
