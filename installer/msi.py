"""Writes a Windows Installer package (MSI) with what Windows itself brings: msi.dll and makecab."""

from __future__ import annotations

import ctypes
import subprocess
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from pathlib import Path

_msi = ctypes.WinDLL("msi")
Handle = wintypes.ULONG
_CREATE = ctypes.c_void_p(3)  # MSIDBOPEN_CREATE
for _name, _args in {
    "MsiOpenDatabaseW": [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(Handle)],
    "MsiDatabaseOpenViewW": [Handle, wintypes.LPCWSTR, ctypes.POINTER(Handle)],
    "MsiViewExecute": [Handle, Handle],
    "MsiViewClose": [Handle],
    "MsiRecordSetStringW": [Handle, wintypes.UINT, wintypes.LPCWSTR],
    "MsiRecordSetInteger": [Handle, wintypes.UINT, ctypes.c_int],
    "MsiRecordSetStreamW": [Handle, wintypes.UINT, wintypes.LPCWSTR],
    "MsiDatabaseImportW": [Handle, wintypes.LPCWSTR, wintypes.LPCWSTR],
    "MsiDatabaseCommit": [Handle],
    "MsiGetSummaryInformationW": [Handle, wintypes.LPCWSTR, wintypes.UINT, ctypes.POINTER(Handle)],
    "MsiSummaryInfoSetPropertyW": [Handle, wintypes.UINT, wintypes.UINT, ctypes.c_int, ctypes.c_void_p,
                                   wintypes.LPCWSTR],
    "MsiSummaryInfoPersist": [Handle],
    "MsiCloseHandle": [Handle],
}.items():
    getattr(_msi, _name).argtypes = _args
    getattr(_msi, _name).restype = wintypes.UINT
_msi.MsiCreateRecord.argtypes = [wintypes.UINT]
_msi.MsiCreateRecord.restype = Handle


def _check(code: int, what: str) -> None:
    if code:
        raise OSError(f"{what}: Windows Installer error {code}")


class Database:
    def __init__(self, path: Path, codepage: int, work: Path):
        self.handle = Handle()
        path.unlink(missing_ok=True)
        _check(_msi.MsiOpenDatabaseW(str(path), _CREATE, ctypes.byref(self.handle)), "create")
        (work / "codepage.idt").write_bytes(f"\r\n\r\n{codepage}\t_ForceCodepage\r\n".encode())
        _check(_msi.MsiDatabaseImportW(self.handle, str(work), "codepage.idt"), "code page")

    def run(self, sql: str, rows=((),)) -> None:
        """Execute the statement once for every row; a Path is stored as the content of the file."""
        view = Handle()
        _check(_msi.MsiDatabaseOpenViewW(self.handle, sql, ctypes.byref(view)), sql)
        for row in rows:
            record = _msi.MsiCreateRecord(max(len(row), 1))
            for i, value in enumerate(row, 1):
                if isinstance(value, Path):
                    _check(_msi.MsiRecordSetStreamW(record, i, str(value)), str(value))
                elif isinstance(value, int):
                    _msi.MsiRecordSetInteger(record, i, value)
                elif value is not None:
                    _msi.MsiRecordSetStringW(record, i, value)
            _check(_msi.MsiViewExecute(view, record), f"{sql} {row}")
            _msi.MsiViewClose(view)
            _msi.MsiCloseHandle(record)
        _msi.MsiCloseHandle(view)

    def table(self, name: str, columns: str, keys: int, rows) -> None:
        """``columns`` as in "Property CHAR(72) NOT NULL, Value LONGCHAR"; the first ``keys`` are the key."""
        parts = [c.strip().split(" ", 1) for c in columns.split(",")]
        names = [f"`{n}`" for n, _ in parts]
        self.run(f"CREATE TABLE `{name}` ({', '.join(f'{n} {kind}' for n, (_, kind) in zip(names, parts))} "
                 f"PRIMARY KEY {', '.join(names[:keys])})")
        self.run(f"INSERT INTO `{name}` ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})", rows)

    def summary(self, values: dict[int, str | int]) -> None:
        info = Handle()
        _check(_msi.MsiGetSummaryInformationW(self.handle, None, len(values), ctypes.byref(info)), "summary")
        for key, value in values.items():
            number = isinstance(value, int)
            kind = (2 if key == 1 else 3) if number else 30  # VT_I2, VT_I4, VT_LPSTR
            _check(_msi.MsiSummaryInfoSetPropertyW(info, key, kind, value if number else 0, None,
                                                   None if number else value), f"summary {key}")
        _check(_msi.MsiSummaryInfoPersist(info), "summary")
        _msi.MsiCloseHandle(info)

    def close(self) -> None:
        _check(_msi.MsiDatabaseCommit(self.handle), "commit")
        _msi.MsiCloseHandle(self.handle)


def cabinets(parts: list[list[tuple[str, Path]]], work: Path) -> list[Path]:
    """One compressed cabinet for every list of (name in the cabinet, file), made side by side."""
    def make(numbered) -> Path:
        n, files = numbered
        folder = work / f"cab{n}"
        folder.mkdir()
        lines = [".OPTION EXPLICIT", f".Set CabinetNameTemplate=files{n}.cab", f'.Set DiskDirectoryTemplate="{folder}"',
                 ".Set MaxDiskSize=0", ".Set Cabinet=on", ".Set Compress=on", ".Set CompressionType=LZX",
                 ".Set CompressionMemory=21", ".Set UniqueFiles=on",
                 f'.Set RptFileName="{folder / "report.txt"}"', f'.Set InfFileName="{folder / "list.inf"}"',
                 *(f'"{file}" {key}' for key, file in files)]
        plan = folder / "plan.ddf"
        plan.write_text("\r\n".join(lines), encoding="mbcs")
        done = subprocess.run(["makecab", "/F", str(plan)], cwd=folder, capture_output=True)
        if done.returncode:
            raise RuntimeError(done.stdout.decode("mbcs", "replace")[-2000:])
        return folder / f"files{n}.cab"

    with ThreadPoolExecutor(6) as pool:
        return list(pool.map(make, enumerate(parts, 1)))
