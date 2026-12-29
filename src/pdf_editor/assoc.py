"""Registers the program with Windows as one that opens PDF files, for this user only.
The installer does the same for all users of the computer.

Windows lets nobody but the user choose the default program; registering makes this
program appear in that choice and under "Open with"."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import quote

from .common import APP_NAME

PROG_ID = "PdfEditor.Document"
OLD_NAMES = ("PDF 편집기", "폴디", "준피디")  # what the program was called before
BASE = "Software"


def command() -> str:
    exe = Path(sys.executable)
    quiet = exe.with_name("pythonw.exe")  # without a console window
    # -P: never load code from the folder of the document
    return f'"{quiet if quiet.exists() else exe}" -P -m pdf_editor "%1"'


def _keys(base: str) -> dict[str, dict[str, str]]:
    icon = f'"{Path(__file__).with_name("app.ico")}",0'
    prog, cap = rf"{base}\Classes\{PROG_ID}", rf"{base}\PdfEditor\Capabilities"
    return {
        prog: {"": "PDF 문서", "FriendlyTypeName": "PDF 문서"},
        rf"{prog}\DefaultIcon": {"": icon},
        rf"{prog}\Application": {"ApplicationName": APP_NAME, "ApplicationIcon": icon},
        rf"{prog}\shell\open": {"FriendlyAppName": APP_NAME},
        rf"{prog}\shell\open\command": {"": command()},
        cap: {"ApplicationName": APP_NAME, "ApplicationIcon": icon,
              "ApplicationDescription": "PDF 보기와 편집"},
        rf"{cap}\FileAssociations": {".pdf": PROG_ID},
    }


def register(base: str = BASE) -> None:
    import winreg as reg
    for path, values in _keys(base).items():
        with reg.CreateKey(reg.HKEY_CURRENT_USER, path) as k:
            for name, value in values.items():
                reg.SetValueEx(k, name, 0, reg.REG_SZ, value)
    with reg.CreateKey(reg.HKEY_CURRENT_USER, rf"{base}\RegisteredApplications") as k:
        reg.SetValueEx(k, APP_NAME, 0, reg.REG_SZ, rf"{base}\PdfEditor\Capabilities")
        for old in OLD_NAMES:
            try:
                reg.DeleteValue(k, old)
            except FileNotFoundError:
                pass
    with reg.CreateKey(reg.HKEY_CURRENT_USER, rf"{base}\Classes\.pdf\OpenWithProgids") as k:
        reg.SetValueEx(k, PROG_ID, 0, reg.REG_SZ, "")
    _tell_windows(base)


def unregister(base: str = BASE) -> None:
    """Take back what register() wrote and nothing else."""
    import winreg as reg
    for path, name in ((rf"{base}\RegisteredApplications", APP_NAME),
                       *((rf"{base}\RegisteredApplications", old) for old in OLD_NAMES),
                       (rf"{base}\Classes\.pdf\OpenWithProgids", PROG_ID)):
        try:
            with reg.OpenKey(reg.HKEY_CURRENT_USER, path, 0, reg.KEY_SET_VALUE) as k:
                reg.DeleteValue(k, name)
        except FileNotFoundError:
            pass
    prog = rf"{base}\Classes\{PROG_ID}"
    for path in sorted([*_keys(base), rf"{prog}\shell", rf"{base}\PdfEditor"], key=len, reverse=True):
        try:
            reg.DeleteKey(reg.HKEY_CURRENT_USER, path)
        except FileNotFoundError:
            pass
    _tell_windows(base)


def _registered_in(root: int, base: str) -> bool:
    import winreg as reg
    try:
        with reg.OpenKey(root, rf"{base}\RegisteredApplications") as k:
            reg.QueryValueEx(k, APP_NAME)
        return reg.QueryValue(root, rf"{base}\Classes\{PROG_ID}\shell\open\command") == command()
    except OSError:
        return False


def registered(base: str = BASE) -> bool:
    """True if registered under the current name, and for the program at this place."""
    import winreg as reg
    return _registered_in(reg.HKEY_CURRENT_USER, base) or by_installer(base)


def by_installer(base: str = BASE) -> bool:
    """Registered for all users: only the installer can take that back."""
    import winreg as reg
    return _registered_in(reg.HKEY_LOCAL_MACHINE, base)


def is_default() -> bool:
    import winreg as reg
    path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.pdf\UserChoice"
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, path) as k:
            return reg.QueryValueEx(k, "ProgId")[0] == PROG_ID
    except OSError:
        return False


def _tell_windows(base: str) -> None:
    if base == BASE:
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)  # SHCNE_ASSOCCHANGED


def open_settings() -> None:
    """The Windows page where the user picks the default program."""
    os.startfile(f"ms-settings:defaultapps?registeredAppUser={quote(APP_NAME)}")


if __name__ == "__main__":  # called by the installer when it is done
    open_settings()
