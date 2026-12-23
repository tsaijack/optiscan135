"""A folder moved to the Recycle Bin of Windows: never removed for good, and never in silence.

What Windows itself does: a folder that is larger than the bin of its disk, or lies on a disk without one (a network
folder, most memory sticks), or on one whose bin is switched off, is not moved but removed for good; asked without its
windows it does so without a word. `trash` has it asked at the last moment (IFileOperation's sink, PreDeleteItem: the
flag TSF_DELETE_RECYCLE_IF_POSSIBLE is missing for what would be removed) and stops it there; `room` says it before,
from what Windows keeps of its bins. Local addition (Film-scanner, 2026-12-24), not upstream. Only Windows' own
functions, through ctypes; `available` is False on every other system.
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
import uuid
from ctypes import POINTER, byref, c_long, c_longlong, c_uint32, c_void_p, c_wchar_p
from pathlib import Path

ELSEWHERE = "Moving to the Recycle Bin is only made for Windows: on this system delete the folder in the file manager."
RECYCLE_IF_POSSIBLE = 0x80                         # TSF_DELETE_RECYCLE_IF_POSSIBLE
FLAGS = (0x4 | 0x10 | 0x200 | 0x400                # FOF_SILENT, NOCONFIRMATION, NOCONFIRMMKDIR, NOERRORUI: no window of its own
         | 0x40 | 0x2000                           # FOF_ALLOWUNDO, NO_CONNECTED_ELEMENTS
         | 0x00080000 | 0x00100000)                # FOFX_RECYCLEONDELETE, EARLYFAILURE
E_ABORT, E_NOINTERFACE, E_NOTIMPL = -2147467260, -2147467262, -2147467263
GONE = {0x80070002, 0x80070003}                    # no such file, no such path
IN_USE = {0x80070005, 0x80070020, 0x80070021, *range(0x80270021, 0x80270029)}  # access denied and sharing violations, the shell's own among them
BINS = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume"


class Refused(OSError):
    """Not moved, or not whole; the text says which and why."""


class NoBin(Refused):
    """Windows would have removed the folder for good."""


def available() -> bool:
    return sys.platform == "win32"


def _guid(text: str):
    return (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


def _call(obj, index: int, *args, types=()):
    """Method `index` of the COM object `obj`: its HRESULT."""
    table = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
    return ctypes.WINFUNCTYPE(c_long, c_void_p, *types)(table[index])(obj, *args)


class _Sink:
    """An IFileOperationProgressSink. It lets nothing be deleted that would not go to the bin."""
    IIDS = {uuid.UUID("00000000-0000-0000-C000-000000000046").bytes_le, uuid.UUID("04B0F1A7-9490-44BC-96E1-4296A31252E2").bytes_le}
    # the arguments of its methods after `this`, in the order of the table, from StartOperations on
    D, P, H = c_uint32, c_void_p, c_long
    METHODS = ((), (H,), (D, P, P), (D, P, P, H, P), (D, P, P, P), (D, P, P, P, H, P), (D, P, P, P), (D, P, P, P, H, P), (D, P), (D, P, H, P),
               (D, P, P), (D, P, P, P, D, H, P), (D, D), (), (), ())
    BEFORE, AFTER = 8, 9  # PreDeleteItem, PostDeleteItem

    def __init__(self):
        self.lost, self.results = False, []  # it would have been removed for good; what became of each item

        def query(this, iid, out):
            if ctypes.string_at(iid, 16) in self.IIDS:
                ctypes.cast(out, POINTER(c_void_p))[0] = this
                return 0
            ctypes.cast(out, POINTER(c_void_p))[0] = None
            return E_NOINTERFACE

        def before(this, flags, item):
            if flags & RECYCLE_IF_POSSIBLE:
                return 0
            self.lost = True
            return E_ABORT

        def after(this, flags, item, result, made):
            self.results.append((result & 0xFFFFFFFF, bool(made)))
            return 0

        calls = [ctypes.WINFUNCTYPE(c_long, c_void_p, c_void_p, c_void_p)(query), ctypes.WINFUNCTYPE(c_uint32, c_void_p)(lambda this: 2),
                 ctypes.WINFUNCTYPE(c_uint32, c_void_p)(lambda this: 1)]
        for n, types in enumerate(self.METHODS):
            does = before if n == self.BEFORE else after if n == self.AFTER else lambda *_: 0
            calls.append(ctypes.WINFUNCTYPE(c_long, c_void_p, *types)(does))
        self.calls = calls  # held: Windows calls into them
        self.table = (c_void_p * len(calls))(*[ctypes.cast(c, c_void_p) for c in calls])
        self.obj = (c_void_p * 1)(ctypes.cast(self.table, c_void_p))

    def pointer(self):
        return ctypes.cast(self.obj, c_void_p)


def _move(folder: Path) -> tuple:
    """One try, in a thread of its own (the shell wants an apartment): (the HRESULT, the sink)."""
    ole, shell = ctypes.WinDLL("ole32"), ctypes.WinDLL("shell32")
    sink, said = _Sink(), []

    def work():
        begun = ole.CoInitializeEx(None, 0x2 | 0x4)  # an apartment, no OLE 1
        op, item, cookie = c_void_p(), c_void_p(), c_uint32()
        try:
            hr = ole.CoCreateInstance(_guid("3AD05575-8857-4850-9277-11B85BDB8E09"), None, 0x17, _guid("947AAB5F-0A5C-4C13-B4D6-4BF7836FC9F8"), byref(op))
            hr = hr or shell.SHCreateItemFromParsingName(c_wchar_p(str(folder)), None, _guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"), byref(item))
            hr = hr or _call(op, 5, FLAGS, types=(c_uint32,))                                             # SetOperationFlags
            hr = hr or _call(op, 3, sink.pointer(), byref(cookie), types=(c_void_p, POINTER(c_uint32)))   # Advise
            hr = hr or _call(op, 18, item, None, types=(c_void_p, c_void_p))                              # DeleteItem
            hr = hr or _call(op, 21)                                                                      # PerformOperations
            said.append(hr & 0xFFFFFFFF)
        finally:
            if cookie.value:
                _call(op, 4, cookie, types=(c_uint32,))  # Unadvise
            for obj in (item, op):
                if obj:
                    _call(obj, 2)  # Release
            if begun >= 0:
                ole.CoUninitialize()
    thread = threading.Thread(target=work, name="optiscan-recycle")
    thread.start()
    thread.join()
    return (said[0] if said else 0x80004005), sink


def _files(folder: Path) -> int:
    return sum(1 for p in folder.rglob("*") if not p.is_dir())


def trash(folder: Path, seconds: float = 10.0) -> None:
    """`folder` into the Recycle Bin, whole. Windows moves no folder in which a file is open: tried again for `seconds` (a
    picture being read, a virus scanner), then Refused. NoBin when Windows would have removed it for good: nothing was
    done. Refused too when only a part of it went, which is looked up on the disk and not taken from the answer."""
    if not available():
        raise Refused(ELSEWHERE)
    folder, end = Path(folder), time.monotonic() + seconds
    if not folder.is_dir():
        raise Refused(f"{folder.name} is not there any more.")
    files = _files(folder)
    while True:
        code, sink = _move(folder)
        left = folder.exists()
        if not left and (code or not any(made for _, made in sink.results)):  # never seen: said, not taken for a success
            raise Refused(f"{folder.name} is gone from the scans folder, but Windows did not confirm that it is in the Recycle Bin (0x{code:08X}): look there.")
        if not left:
            return
        still = _files(folder)
        if still < files:
            raise Refused(f"Only a part of {folder.name} went to the Recycle Bin: {still} of {files} files are still there. "
                          "Put it back from the Recycle Bin, or delete the rest in the file manager.")
        if sink.lost:
            raise NoBin(f"Nothing was deleted: {folder.name} does not fit into the Recycle Bin of its disk, or that disk has none, and "
                        "Windows would have removed it for good.")
        if code in GONE or code not in IN_USE and code or time.monotonic() >= end:
            break
        time.sleep(0.25)
    if code in IN_USE:
        raise Refused(f"Nothing was deleted: a file of {folder.name} is still open, here or in another program. Try again in a moment.")
    raise Refused(f"Nothing was deleted: Windows refused to move {folder.name} to the Recycle Bin (0x{code:08X}).")


def _bin_of(folder: Path) -> dict:
    """The bin of the disk `folder` lies on: {"most": bytes it may hold, None when not known, "off": switched off, "holds":
    bytes in it now, None when not known}."""
    import winreg
    kernel, shell = ctypes.WinDLL("kernel32"), ctypes.WinDLL("shell32")
    root, volume = ctypes.create_unicode_buffer(300), ctypes.create_unicode_buffer(60)
    most, off, holds = None, False, None
    if kernel.GetVolumePathNameW(c_wchar_p(str(folder)), root, 300):
        if kernel.GetVolumeNameForVolumeMountPointW(root, volume, 60):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, BINS + "\\" + volume.value[10:].strip("\\")) as key:
                    most, off = winreg.QueryValueEx(key, "MaxCapacity")[0] << 20, bool(winreg.QueryValueEx(key, "NukeOnDelete")[0])
            except OSError:
                pass  # never opened in the file manager's settings, or a disk without a bin: `trash` finds out

        class Info(ctypes.Structure):
            _fields_ = [("size", c_uint32), ("bytes", c_longlong), ("items", c_longlong)]
        info = Info(size=ctypes.sizeof(Info))
        if shell.SHQueryRecycleBinW(root, byref(info)) == 0:
            holds = info.bytes
    return {"most": most, "off": off, "holds": holds}


def room(folder: Path, size: int) -> dict:
    """What can be said before `size` bytes of `folder` go to the bin of their disk: {"why": they cannot, in words, or None,
    "crowded": the bin would be over its size with them, and Windows then removes the oldest things in it for good}."""
    if not available():
        return {"why": ELSEWHERE, "crowded": False}
    try:
        now = _bin_of(folder)
    except OSError:
        return {"why": None, "crowded": False}
    if now["off"]:
        return {"why": "The Recycle Bin of this disk is switched off: Windows would remove it for good.", "crowded": False}
    if now["most"] is not None and size > now["most"]:
        return {"why": "This is larger than the Recycle Bin of its disk may hold: Windows would remove it for good.", "crowded": False}
    return {"why": None, "crowded": None not in (now["most"], now["holds"]) and now["holds"] + size > now["most"]}
