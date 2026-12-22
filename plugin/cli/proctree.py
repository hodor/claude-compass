"""Launch a child as the root of its own process tree and kill the whole tree.

On POSIX the child starts in a new session, so `os.killpg` reaches every
descendant. On Windows the child starts in a new process group with no
console window of its own, and is placed
in a kill-on-close Job Object right after `Popen`; terminating the job, or
closing its handle, ends the child and every descendant, including one
spawned while the kill runs, which `taskkill /T` alone can miss. `taskkill /T`
remains the fallback when no job could be set up.

Typical use:

    proc = subprocess.Popen(argv, **proctree.popen_kwargs())
    job = proctree.assign(proc)
    try:
        ...                        # on timeout or interrupt: proctree.kill(proc, job)
    finally:
        proctree.release(job)

A descendant the child starts before `assign` returns is outside the job;
`taskkill /T` still reaches it through the parent chain. `taskkill` can fail
on a loaded machine ("Call cancelled", "Quota violation") without ending any
process; when it does, the tree is walked through a process snapshot taken in
this process and each descendant is terminated directly.
"""

import os
import subprocess
import sys
import threading

KILL_WAIT_SECONDS = 30

_JOB_OBJECT_BASIC_PROCESS_ID_LIST_CLASS = 3
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_TERMINATE = 0x0001
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TH32CS_SNAPPROCESS = 0x00000002
_TASKKILL_PROCESS_NOT_FOUND = 128
_SNAPSHOT_PASSES = 5
_JOB_PROCESS_IDS = 4096
_ERROR_ACCESS_DENIED = 5
_STILL_ACTIVE = 259


def popen_kwargs():
    """The `Popen` keyword arguments that make the child lead its own tree.
    On Windows the child also gets no console window, so a headless child of
    a hook or background job never opens a window on the desktop."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


class WindowsJob:
    """A Windows Job Object that owns a process and every descendant it
    starts. `create()` returns None when the job cannot be set up."""

    def __init__(self, handle, kernel32):
        self._handle = handle
        self._kernel32 = kernel32
        self._lock = threading.Lock()

    @classmethod
    def create(cls):
        if sys.platform != "win32":
            return None
        import ctypes
        from ctypes import wintypes

        class BasicLimits(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class IoCounters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BasicLimits),
                ("IoInfo", IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.TerminateJobObject.restype = wintypes.BOOL
        kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.QueryInformationJobObject.restype = wintypes.BOOL
        kernel32.QueryInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID]

        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            return None
        limits = ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(
            handle,
            _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
            ctypes.byref(limits),
            ctypes.sizeof(limits),
        ):
            kernel32.CloseHandle(handle)
            return None
        return cls(handle, kernel32)

    def assign(self, pid):
        """Put the process `pid` in the job. Returns False when it cannot."""
        process = self._kernel32.OpenProcess(
            _PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, pid)
        if not process:
            return False
        try:
            return bool(self._kernel32.AssignProcessToJobObject(self._handle, process))
        finally:
            self._kernel32.CloseHandle(process)

    def end_member(self, pid):
        """Terminate the process `pid` if it is in the job or in a job nested
        in it. Returns whether it was terminated. The open handle keeps the id
        from passing to another process between the check and the kill."""
        import ctypes
        from ctypes import wintypes

        kernel32 = self._kernel32
        kernel32.IsProcessInJob.restype = wintypes.BOOL
        kernel32.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
        kernel32.TerminateProcess.restype = wintypes.BOOL
        kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        with self._lock:
            if not self._handle:
                return False
            process = kernel32.OpenProcess(_PROCESS_TERMINATE | _PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not process:
                return False
            try:
                member = wintypes.BOOL()
                if not kernel32.IsProcessInJob(process, self._handle, ctypes.byref(member)) or not member.value:
                    return False
                return bool(kernel32.TerminateProcess(process, 1))
            finally:
                kernel32.CloseHandle(process)

    def pids(self):
        """The ids of the processes in the job and in the jobs nested in it,
        or None when the job cannot be queried."""
        import ctypes
        from ctypes import wintypes

        class ProcessIds(ctypes.Structure):
            _fields_ = [
                ("NumberOfAssignedProcesses", wintypes.DWORD),
                ("NumberOfProcessIdsInList", wintypes.DWORD),
                ("ProcessIdList", ctypes.c_size_t * _JOB_PROCESS_IDS),
            ]

        found = ProcessIds()
        with self._lock:
            if not self._handle or not self._kernel32.QueryInformationJobObject(
                self._handle,
                _JOB_OBJECT_BASIC_PROCESS_ID_LIST_CLASS,
                ctypes.byref(found),
                ctypes.sizeof(found),
                None,
            ):
                return None
        return list(found.ProcessIdList[:found.NumberOfProcessIdsInList])

    def terminate(self):
        """End every process in the job. Returns False when it could not."""
        with self._lock:
            if not self._handle:
                return False
            return bool(self._kernel32.TerminateJobObject(self._handle, 1))

    def close(self):
        """Close the handle; the job's remaining processes are killed."""
        with self._lock:
            if self._handle:
                self._kernel32.CloseHandle(self._handle)
                self._handle = None


def assign(proc):
    """Place `proc` in a new kill-on-close job. Returns the job, or None on
    POSIX or when the job could not be set up or the assignment failed."""
    try:
        job = WindowsJob.create()
    except Exception:
        return None
    if job is None:
        return None
    try:
        assigned = job.assign(proc.pid)
    except Exception:
        assigned = False
    if not assigned:
        job.close()
        return None
    return job


def release(job):
    """Close `job` if there is one. Any process still in it is killed."""
    if job is not None:
        job.close()


def process_table():
    """Map every running pid to `(parent pid, program name)` from a process
    snapshot, or None when the snapshot cannot be taken (Windows only)."""
    import ctypes
    from ctypes import wintypes

    class ProcessEntry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        return None
    try:
        entry = ProcessEntry()
        entry.dwSize = ctypes.sizeof(entry)
        table = {}
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            table[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        return table
    finally:
        kernel32.CloseHandle(snapshot)


def _process_parents():
    """Map every running pid to its parent pid, or None when the snapshot
    cannot be taken (Windows only)."""
    table = process_table()
    if table is None:
        return None
    return {pid: parent for pid, (parent, _name) in table.items()}


def _start_time(kernel32, process):
    """The creation time of the open process `process`, or None."""
    import ctypes
    from ctypes import wintypes

    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
    if not kernel32.GetProcessTimes(
        process, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user),
    ):
        return None
    return (created.dwHighDateTime << 32) | created.dwLowDateTime


def _process_api():
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    return kernel32


def read_start_time(pid):
    """When the process `pid` started, as a number that grows with time, or
    None when it cannot be read (Windows only)."""
    kernel32 = _process_api()
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        return _start_time(kernel32, handle)
    finally:
        kernel32.CloseHandle(handle)


def is_running(pid):
    """Whether a process with the id `pid` runs now."""
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            return True
        return True
    import ctypes
    from ctypes import wintypes

    kernel32 = _process_api()
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ctypes.get_last_error() == _ERROR_ACCESS_DENIED
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        return code.value == _STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def find_ancestor_pid(program):
    """The id of the nearest ancestor of this process whose program name is
    `program` or `program.exe`, or None."""
    names = (program, f"{program}.exe")
    table = process_table() if sys.platform == "win32" else None
    pid = os.getpid()
    for _ in range(12):
        if table is not None:
            parent = table.get(pid, (0, ""))[0]
            name = table.get(parent, (0, ""))[1].lower()
        else:
            try:
                with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as stat:
                    parent = int(stat.read().rsplit(")", 1)[1].split()[1])
                with open(f"/proc/{parent}/comm", encoding="utf-8", errors="replace") as comm:
                    name = comm.read().strip().lower()
            except (OSError, ValueError, IndexError):
                return None
        if parent <= 1:
            return None
        if name in names:
            return parent
        pid = parent
    return None


def terminate_pid(pid, started=None):
    """Terminate the process `pid` alone (Windows only), and with `started`
    given only if it is the process that started then. Returns whether it was
    terminated."""
    kernel32 = _process_api()
    handle = kernel32.OpenProcess(_PROCESS_TERMINATE | _PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        if started is not None and _start_time(kernel32, handle) != started:
            return False
        return bool(kernel32.TerminateProcess(handle, 1))
    finally:
        kernel32.CloseHandle(handle)


def _terminate_descendants(root_pid):
    """Terminate every descendant of `root_pid` found through the parent
    chain of a process snapshot. The snapshot is taken again after each pass,
    so a descendant started while the pass ran is found by the next one."""
    for _ in range(_SNAPSHOT_PASSES):
        parents = _process_parents()
        if parents is None:
            return
        found = {root_pid}
        grew = True
        while grew:
            grew = False
            for pid, parent in parents.items():
                if parent in found and pid not in found:
                    found.add(pid)
                    grew = True
        found.discard(root_pid)
        if not found:
            return
        for pid in found:
            terminate_pid(pid)


def _kill_windows_tree(pid):
    """End the tree rooted at `pid` with `taskkill /T /F`; when taskkill
    fails or times out, walk the tree and terminate it directly."""
    try:
        result = subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(pid)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=KILL_WAIT_SECONDS,
        )
        if result.returncode in (0, _TASKKILL_PROCESS_NOT_FOUND):
            return
    except (OSError, subprocess.SubprocessError):
        pass
    _terminate_descendants(pid)


def kill(proc, job=None):
    """Kill `proc` and everything it started. A Windows `job` holding the
    child is terminated; when that succeeds the whole tree is gone. Without a
    job, or when the termination fails, `taskkill /T` with a snapshot walk as
    its backstop (Windows) or a group kill (POSIX) reaches the tree. The child
    itself is killed last."""
    if job is not None and job.terminate():
        try:
            proc.kill()
        except OSError:
            pass
        return
    try:
        if sys.platform == "win32":
            _kill_windows_tree(proc.pid)
        else:
            import signal

            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass
