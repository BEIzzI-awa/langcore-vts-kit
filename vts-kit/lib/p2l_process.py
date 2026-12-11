"""Track the complete PSD2Live process tree from before its first instruction."""
import ctypes as ct
from ctypes import wintypes as wt
import subprocess
import time
import json
from pathlib import Path



kernel = ct.WinDLL("kernel32", use_last_error=True)


def api(name, result, *args):
    fn = getattr(kernel, name)
    fn.restype, fn.argtypes = result, list(args)
    return fn


create_job = api("CreateJobObjectW", wt.HANDLE, wt.LPVOID, wt.LPCWSTR)
assign = api("AssignProcessToJobObject", wt.BOOL, wt.HANDLE, wt.HANDLE)
query = api("QueryInformationJobObject", wt.BOOL, wt.HANDLE, ct.c_int, wt.LPVOID, wt.DWORD, wt.LPVOID)
terminate = api("TerminateJobObject", wt.BOOL, wt.HANDLE, wt.UINT)
close = api("CloseHandle", wt.BOOL, wt.HANDLE)


class ProcessTree:
    def __init__(self, command, *, cwd, env, audit_name="process-java.json"):
        self.job = create_job(None, None)
        if not self.job:
            raise ct.WinError(ct.get_last_error())
        try:
            self.proc = subprocess.Popen(command, cwd=cwd, env=env, creationflags=0x4 | subprocess.CREATE_NO_WINDOW,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if not assign(self.job, int(self.proc._handle)):
                raise ct.WinError(ct.get_last_error())
            status = ct.windll.ntdll.NtResumeProcess(wt.HANDLE(int(self.proc._handle)))
            if status:
                raise OSError(status, "NtResumeProcess")
        except BaseException:
            if hasattr(self, "proc"):
                self.proc.kill()
                self.proc.wait()
            close(self.job)
            raise

    def members(self):
        size = 256
        while True:
            buf = ct.create_string_buffer(size)
            if query(self.job, 3, buf, size, None):
                count = wt.DWORD.from_buffer(buf, 4).value
                return list((ct.c_size_t * count).from_buffer(buf, 8))
            if ct.get_last_error() != 234:
                raise ct.WinError(ct.get_last_error())
            size *= 2

    def stop(self):
        try:
            members = self.members()
            result = None
            if self.proc.poll() is None:
                result = subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"],
                                        capture_output=True, text=True, errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
                print(f"[cleanup] taskkill rc={result.returncode}, stderr={result.stderr.strip()!r}")
            if self.members() and not terminate(self.job, 1):
                raise ct.WinError(ct.get_last_error())
            self.proc.wait(timeout=10)
            until = time.monotonic() + 10
            while self.members() and time.monotonic() < until:
                time.sleep(0.05)
            remaining = self.members()
            if remaining:
                raise RuntimeError(f"job still active: {remaining}")
            status = "natural exit" if not members else ("taskkill" if result and result.returncode == 0 else "job cleanup")
            print(f"[cleanup] {status}, observed PIDs={members}, verified job membership=0")
        finally:
            close(self.job)
