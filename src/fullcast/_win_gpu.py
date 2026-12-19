"""Windows calls of the GPU guard, through ``ctypes``: PDH counters, DXGI adapters, Toolhelp.

Imported only on Windows (``fullcast.gpu_activity`` imports it lazily). No administrator
rights are needed for any of them.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
from collections.abc import Iterable
from typing import Any

PDH_FMT_DOUBLE = 0x00000200
PDH_FMT_NOCAP100 = 0x00008000
PDH_MORE_DATA = 0x800007D2
PDH_CSTATUS_VALID_DATA = 0
PDH_CSTATUS_NEW_DATA = 1
NVIDIA_VENDOR_ID = 0x10DE
DXGI_ERROR_NOT_FOUND = 0x887A0002
TH32CS_SNAPPROCESS = 0x2
INVALID_HANDLE = ctypes.c_void_p(-1).value


class PdhError(OSError):
    def __init__(self, call: str, status: int) -> None:
        super().__init__(f"{call} returned 0x{status:08X}")
        self.status = status


class _FmtValue(ctypes.Structure):
    _fields_ = [("CStatus", wt.DWORD), ("pad", wt.DWORD), ("doubleValue", ctypes.c_double)]


class _Item(ctypes.Structure):
    _fields_ = [("szName", wt.LPWSTR), ("FmtValue", _FmtValue)]


_pdh: Any = None


def _pdh_dll() -> Any:
    global _pdh
    if _pdh is None:
        dll = ctypes.WinDLL("pdh")
        dll.PdhOpenQueryW.argtypes = [wt.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(wt.HANDLE)]
        dll.PdhAddEnglishCounterW.argtypes = [
            wt.HANDLE, wt.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(wt.HANDLE)
        ]  # fmt: skip
        dll.PdhCollectQueryData.argtypes = [wt.HANDLE]
        dll.PdhGetFormattedCounterArrayW.argtypes = [
            wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD), ctypes.c_void_p
        ]  # fmt: skip
        dll.PdhCloseQuery.argtypes = [wt.HANDLE]
        for name in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData",
                     "PdhGetFormattedCounterArrayW", "PdhCloseQuery"):  # fmt: skip
            getattr(dll, name).restype = ctypes.c_long
        _pdh = dll
    return _pdh


def _status(value: int) -> int:
    return value & 0xFFFFFFFF


def open_query(paths: Iterable[str]) -> tuple[Any, list[Any]]:
    """A PDH query with one wildcard counter per path (English names, any Windows language)."""
    pdh = _pdh_dll()
    query = wt.HANDLE()
    status = _status(pdh.PdhOpenQueryW(None, 0, ctypes.byref(query)))
    if status:
        raise PdhError("PdhOpenQuery", status)
    counters = []
    for path in paths:
        counter = wt.HANDLE()
        status = _status(pdh.PdhAddEnglishCounterW(query, path, 0, ctypes.byref(counter)))
        if status:
            pdh.PdhCloseQuery(query)
            raise PdhError("PdhAddEnglishCounter", status)
        counters.append(counter)
    return query, counters


def collect(query: Any) -> None:
    status = _status(_pdh_dll().PdhCollectQueryData(query))
    if status:
        raise PdhError("PdhCollectQueryData", status)


def read_array(counter: Any) -> dict[str, float]:
    """Instance name -> value. A value not ready yet (a percentage just after the first
    collection) reads 0, but its instance is kept: it shows the process is there."""
    pdh = _pdh_dll()
    fmt = PDH_FMT_DOUBLE | PDH_FMT_NOCAP100
    for _ in range(3):  # instances may change between the size query and the read
        size, count = wt.DWORD(0), wt.DWORD(0)
        status = _status(
            pdh.PdhGetFormattedCounterArrayW(
                counter, fmt, ctypes.byref(size), ctypes.byref(count), None
            )
        )
        if status == 0:
            return {}
        if status != PDH_MORE_DATA:
            raise PdhError("PdhGetFormattedCounterArray", status)
        buffer = (ctypes.c_byte * size.value)()
        status = _status(
            pdh.PdhGetFormattedCounterArrayW(
                counter, fmt, ctypes.byref(size), ctypes.byref(count), buffer
            )
        )
        if status == PDH_MORE_DATA:
            continue
        if status:
            raise PdhError("PdhGetFormattedCounterArray", status)
        items = ctypes.cast(buffer, ctypes.POINTER(_Item))
        values: dict[str, float] = {}
        for i in range(count.value):
            item = items[i]
            valid = item.FmtValue.CStatus in (PDH_CSTATUS_VALID_DATA, PDH_CSTATUS_NEW_DATA)
            value = item.FmtValue.doubleValue if valid else 0.0
            values[item.szName] = values.get(item.szName, 0.0) + value
        return values
    raise PdhError("PdhGetFormattedCounterArray", PDH_MORE_DATA)


def close_query(query: Any) -> None:
    _pdh_dll().PdhCloseQuery(query)


# -- DXGI: which adapters are NVIDIA's ------------------------------------------------------------


class _Guid(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD),
                ("Data4", ctypes.c_ubyte * 8)]  # fmt: skip


class _Luid(ctypes.Structure):
    _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]


class _AdapterDesc1(ctypes.Structure):
    _fields_ = [
        ("Description", ctypes.c_wchar * 128),
        ("VendorId", wt.UINT),
        ("DeviceId", wt.UINT),
        ("SubSysId", wt.UINT),
        ("Revision", wt.UINT),
        ("DedicatedVideoMemory", ctypes.c_size_t),
        ("DedicatedSystemMemory", ctypes.c_size_t),
        ("SharedSystemMemory", ctypes.c_size_t),
        ("AdapterLuid", _Luid),
        ("Flags", wt.UINT),
    ]


# IID_IDXGIFactory1 {770aae78-f26f-4dba-a829-253c83d1b387}
_IID_FACTORY1 = _Guid(
    0x770AAE78, 0xF26F, 0x4DBA, (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87)
)
# vtable slots: IUnknown 0-2, IDXGIObject 3-6, IDXGIFactory 7-11, IDXGIFactory1.EnumAdapters1 12;
# IDXGIAdapter 7-9, IDXGIAdapter1.GetDesc1 10
_RELEASE, _ENUM_ADAPTERS1, _GET_DESC1 = 2, 12, 10


def _method(obj: ctypes.c_void_p, slot: int, *argtypes: Any) -> Any:
    vtable = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    prototype = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)
    return prototype(vtable[slot])


def nvidia_luids() -> list[tuple[int, int]]:
    """The luids (high, low) of every NVIDIA adapter, from DXGI. Raises OSError on failure."""
    dxgi = ctypes.WinDLL("dxgi")
    dxgi.CreateDXGIFactory1.argtypes = [ctypes.POINTER(_Guid), ctypes.POINTER(ctypes.c_void_p)]
    dxgi.CreateDXGIFactory1.restype = ctypes.c_long
    factory = ctypes.c_void_p()
    status = _status(dxgi.CreateDXGIFactory1(ctypes.byref(_IID_FACTORY1), ctypes.byref(factory)))
    if status or not factory.value:
        raise OSError(f"CreateDXGIFactory1 returned 0x{status:08X}")
    found = []
    try:
        enum = _method(factory, _ENUM_ADAPTERS1, wt.UINT, ctypes.POINTER(ctypes.c_void_p))
        index = 0
        while True:
            adapter = ctypes.c_void_p()
            status = _status(enum(factory, index, ctypes.byref(adapter)))
            if status == DXGI_ERROR_NOT_FOUND:
                break
            if status:
                raise OSError(f"EnumAdapters1 returned 0x{status:08X}")
            try:
                desc = _AdapterDesc1()
                get = _method(adapter, _GET_DESC1, ctypes.POINTER(_AdapterDesc1))
                if _status(get(adapter, ctypes.byref(desc))) == 0 and (
                    desc.VendorId == NVIDIA_VENDOR_ID
                ):
                    luid = desc.AdapterLuid
                    found.append((luid.HighPart & 0xFFFFFFFF, luid.LowPart))
            finally:
                _method(adapter, _RELEASE)(adapter)
            index += 1
    finally:
        _method(factory, _RELEASE)(factory)
    return found


# -- Toolhelp: every process's name -------------------------------------------------------------


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wt.DWORD),
        ("cntUsage", wt.DWORD),
        ("th32ProcessID", wt.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wt.DWORD),
        ("cntThreads", wt.DWORD),
        ("th32ParentProcessID", wt.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wt.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def process_names() -> dict[int, str]:
    """pid -> program name of every process, protected ones included. Raises OSError."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wt.HANDLE
    kernel.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(_ProcessEntry)]
    kernel.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_ProcessEntry)]
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    snapshot = kernel.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == INVALID_HANDLE:
        raise ctypes.WinError(ctypes.get_last_error())
    names = {}
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(entry)
        ok = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            names[int(entry.th32ProcessID)] = entry.szExeFile
            ok = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return names
