"为图形 EXE 的命令行模式连接已有控制台或重定向管道"
import ctypes
from ctypes import wintypes
import io
import msvcrt
import os
import sys


def prepare_console():
    if sys.stdout is not None and sys.stderr is not None:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetStdHandle.argtypes = (wintypes.DWORD,)
    kernel.GetStdHandle.restype = wintypes.HANDLE
    kernel.GetFileType.argtypes = (wintypes.HANDLE,)
    kernel.GetFileType.restype = wintypes.DWORD
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.DuplicateHandle.argtypes = (wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE,
                                     ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD,
                                     wintypes.BOOL, wintypes.DWORD)
    kernel.DuplicateHandle.restype = wintypes.BOOL
    kernel.AttachConsole.argtypes = (wintypes.DWORD,)
    process = kernel.GetCurrentProcess()
    redirected = {}
    for name, number in (("stdout", -11), ("stderr", -12)):
        handle = kernel.GetStdHandle(number & 0xffffffff)
        if not handle or kernel.GetFileType(handle) not in (1, 3):
            continue
        duplicate = wintypes.HANDLE()
        if kernel.DuplicateHandle(process, handle, process, ctypes.byref(duplicate), 0, False, 2):
            descriptor = msvcrt.open_osfhandle(duplicate.value, os.O_WRONLY | os.O_BINARY)
            redirected[name] = io.TextIOWrapper(os.fdopen(descriptor, "wb"),
                                                encoding="utf-8", errors="replace", line_buffering=True)
    if len(redirected) < 2:
        kernel.AttachConsole(0xffffffff)  # ATTACH_PARENT_PROCESS
    for name in ("stdout", "stderr"):
        stream = redirected.get(name)
        if stream is None:
            try:
                stream = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
            except OSError:
                stream = open(os.devnull, "w", encoding="utf-8")
        setattr(sys, name, stream)
