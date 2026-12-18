import errno
import os
import threading
from contextlib import contextmanager
from pathlib import Path


class JobAgentAlreadyRunningError(RuntimeError):
    pass


_process_lock = threading.Lock()


@contextmanager
def jobagent_execution_lock():
    if not _process_lock.acquire(blocking=False):
        raise JobAgentAlreadyRunningError("JobAgent is already running.")
    try:
        with _file_lock():
            yield
    finally:
        _process_lock.release()


@contextmanager
def _file_lock():
    path = Path(
        os.environ.get("JOB_AGENT_EXECUTION_LOCK_PATH")
        or Path(__file__).resolve().parents[1] / "data" / "jobagent-execution.lock"
    )
    path.parent.mkdir(parents=True, exist_ok=True)

    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_file = kernel32.CreateFileW
        create_file.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        create_file.restype = wintypes.HANDLE
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [wintypes.HANDLE]
        close_handle.restype = wintypes.BOOL
        generic_read_write = 0xC0000000
        open_always = 4
        file_attribute_normal = 0x80
        handle = create_file(
            str(path), generic_read_write, 0, None, open_always,
            file_attribute_normal, None,
        )
        if handle == wintypes.HANDLE(-1).value:
            error = ctypes.get_last_error()
            if error in (32, 33):
                raise JobAgentAlreadyRunningError("JobAgent is already running.")
            raise ctypes.WinError(error)
        try:
            yield
        finally:
            if not close_handle(handle):
                raise ctypes.WinError(ctypes.get_last_error())
    else:
        import fcntl

        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            try:
                fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                if error.errno in (errno.EACCES, errno.EAGAIN):
                    raise JobAgentAlreadyRunningError("JobAgent is already running.") from error
                raise
            yield
        finally:
            os.close(fd)
