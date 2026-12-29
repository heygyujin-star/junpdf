"""Collects everything the program needs into one folder that runs without Python installed.

The program is started by the signed ``pythonw.exe`` of python.org, only under another file
name. Smart App Control of Windows 11 blocks programs without a signature, so nothing here
may produce an executable of its own (PyInstaller, Nuitka and Inno Setup would)."""

from __future__ import annotations

import compileall
import importlib.metadata as metadata
import py_compile
import re
import shutil
import sys
from pathlib import Path

from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "pdf_editor"
SITE = ROOT / ".venv" / "Lib" / "site-packages"
EXE = "JunPDF.exe"

# packages the program uses; the rest of the environment only serves development
PACKAGES = ["pymupdf", "fontTools", "openpyxl", "et_xmlfile", "docx", "lxml", "comtypes", "winrt",
            "shiboken6", "numpy", "numpy.libs", "typing_extensions.py"]
LICENSED = ["pymupdf", "fonttools", "openpyxl", "et_xmlfile", "python-docx", "lxml", "comtypes", "winrt-runtime",
            "shiboken6", "PySide6_Essentials", "PySide6_Addons", "PySide6_WebEngine", "numpy", "typing_extensions"]
FOLLOWED = ["anthropic"]  # taken with everything they need, as their makers list it
QT = ["QtCore", "QtGui", "QtWidgets", "QtNetwork", "QtPrintSupport", "QtSvg", "QtWebEngineCore"]
QT_PLUGINS = ["iconengines", "imageformats", "platforms", "styles", "tls"]
NO_STDLIB = ["test", "idlelib", "tkinter", "turtledemo", "ensurepip", "venv", "site-packages", "__pycache__",
             "turtle.py", "pydoc_data"]
NO_DLLS = re.compile(r"_test|_ctypes_test|_tkinter|tcl86|tk86|zlib1|\.ico$|\.cat$")


# run by Python before anything else
START = '''"""Opens the program when its file is started by itself, as with a double click in its folder."""
import sys

given = sys.orig_argv[1:]
if not given or not given[0].startswith("-"):
    import os
    import subprocess
    subprocess.Popen([sys.executable, "-P", "-m", "pdf_editor", *given])
    os._exit(0)
'''


def _copy(source: Path, target: Path, *leave: str) -> None:
    if source.is_dir():
        shutil.copytree(source, target, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyi", "*.lib", "*.h", "*.pdb", *leave))
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def _qt(target: Path) -> None:
    """The Qt modules in use, with the libraries they name."""
    qt = SITE / "PySide6"
    known = {f.name.lower(): f for kind in ("*.dll", "*.pyd") for f in qt.glob(kind)}
    plugins = [f for kind in QT_PLUGINS for f in (qt / "plugins" / kind).glob("*.dll")]
    todo = [qt / f"{name}.pyd" for name in QT] + [qt / "QtWebEngineProcess.exe", *plugins]
    # loaded by name at run time: drawing without a graphics card
    todo += [known["opengl32sw.dll"]]
    done: set[Path] = set()
    while todo:
        file = todo.pop()
        if file in done:
            continue
        done.add(file)
        data = file.read_bytes()
        names = re.findall(rb"[\w.+-]+\.dll", data, re.IGNORECASE)
        if file.suffix == ".pyd":  # modules import each other by name
            names += [name + b".pyd" for name in re.findall(rb"PySide6\.(Qt\w+)", data)]
        for name in names:
            found = known.get(name.decode().lower())
            if found and found not in done:
                todo.append(found)
    for file in done:
        _copy(file, target / file.relative_to(qt))
    for name in ("__init__.py", "_config.py", "_git_pyside_version.py"):
        _copy(qt / name, target / name)
    _copy(qt / "support", target / "support")
    _copy(qt / "resources", target / "resources", "*.debug.*", "*devtools*")
    for name in ("ko.pak", "en-US.pak"):
        _copy(qt / "translations" / "qtwebengine_locales" / name, target / "translations" / "qtwebengine_locales" / name)


def needed(names: list[str] = FOLLOWED) -> list[str]:
    """The packages named and all that they need to run here, by the name they are published under."""
    found, todo = {}, list(names)
    while todo:
        name = re.sub(r"[-_.]+", "-", todo.pop()).lower()
        if name in found:
            continue
        found[name] = dist = metadata.distribution(name)
        for line in dist.requires or []:
            need = Requirement(line)
            if need.marker is None or need.marker.evaluate({"extra": ""}):
                todo.append(need.name)
    return sorted(found)


def _files_of(name: str) -> set[str]:
    """Folders and files of a package at the top of site-packages, its own description included."""
    tops = {file.parts[0] for file in metadata.distribution(name).files or []}
    return {t for t in tops if not t.endswith(".pth") and t not in ("..", "__pycache__")}  # with what tells its version


def _licenses(target: Path, base: Path) -> None:
    _copy(base / "LICENSE.txt", target / "Python.txt")
    _copy(ROOT / "LICENSE", target / "JunPDF.txt")  # of the program itself
    for name in LICENSED + needed():
        for file in metadata.distribution(name).files or []:
            if ".dist-info" in file.parts[0] and re.search(r"licen[cs]e|copying|notice", str(file), re.IGNORECASE):
                _copy(Path(file.locate()), target / name / Path(*file.parts[1:]))


def bundle(target: Path) -> None:
    base = Path(sys.base_prefix)
    target.mkdir(parents=True)
    _copy(base / "pythonw.exe", target / EXE)
    for file in base.glob("*.dll"):
        _copy(file, target / file.name)
    # the only places code is loaded from, whatever is set on the computer
    (target / f"python{sys.version_info.major}{sys.version_info.minor}._pth").write_text(
        "Lib\nDLLs\napp\nimport site\n")
    for file in (base / "DLLs").iterdir():
        if not NO_DLLS.search(file.name):
            _copy(file, target / "DLLs" / file.name)
    for file in (base / "Lib").iterdir():
        if file.name not in NO_STDLIB:
            _copy(file, target / "Lib" / file.name)
    app = target / "app"
    for name in PACKAGES:
        # the page analysis of pymupdf ("layout") is never asked for and needs onnxruntime
        _copy(SITE / name, app / name, "tests", "gen", *(["layout", "mupdf-devel"] if name == "pymupdf" else []))
    for name in needed():
        for top in _files_of(name):
            _copy(SITE / top, app / top, "tests")
    _qt(app / "PySide6")
    _copy(PACKAGE, app / "pdf_editor")
    (app / "sitecustomize.py").write_text(START, encoding="utf-8")
    _licenses(target / "licenses", base)
    # compiled once, never checked again: the program writes nothing into its own folder
    for folder in ("Lib", "app"):
        compileall.compile_dir(target / folder, quiet=2, workers=0, stripdir=str(target),
                               invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)


if __name__ == "__main__":
    bundle(Path(sys.argv[1]))
