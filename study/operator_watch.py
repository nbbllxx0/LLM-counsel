"""Refresh the repository report while the two already-started runs finish."""

import ctypes
from ctypes import wintypes
import sys
import time

from operator_collection import tier_root
from operator_experiment import publish
from operator_report import main as refresh_report


def main(process_ids):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handles = [kernel.OpenProcess(0x00100000, False, pid) for pid in process_ids]
    handles = [handle for handle in handles if handle]
    try:
        while any(kernel.WaitForSingleObject(handle, 0) == 0x102 for handle in handles):
            refresh_report()
            time.sleep(60)
        refresh_report()
        if all((tier_root(tier) / 'runs/full/scored.json').exists() for tier in (1, 2)):
            publish()
    finally:
        for handle in handles:
            kernel.CloseHandle(handle)


if __name__ == '__main__':
    main([int(pid) for pid in sys.argv[1:]])
