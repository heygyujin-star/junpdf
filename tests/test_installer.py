"""The installer brings every library the program imports, and registers what the program expects."""

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


@pytest.fixture
def installer(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "installer"))
    import build
    import bundle
    return build, bundle


def test_every_imported_library_is_in_the_installer(installer):
    _, bundle = installer
    brought = {Path(p).stem for p in bundle.PACKAGES} | {"PySide6", "pdf_editor"}
    brought |= {Path(top).stem for name in bundle.needed() for top in bundle._files_of(name)}
    assert any(top.endswith(".dist-info") for top in bundle._files_of("httpx2"))  # it asks for its own version
    for file in bundle.PACKAGE.glob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level:
                names = [node.module]
                if node.module == "PySide6":
                    names += [f"PySide6.{a.name}" for a in node.names]
            else:
                continue
            for name in names:
                top, *rest = name.split(".")
                assert top in sys.stdlib_module_names or top in brought, f"{file.name}: {name}"
                assert top not in bundle.NO_STDLIB, f"{file.name}: {name}"
                if top == "PySide6" and rest:
                    assert rest[0] in bundle.QT, f"{file.name}: {name}"


def test_the_installer_registers_what_the_program_looks_for(installer):
    build, bundle = installer
    from pdf_editor import assoc
    rows = {(path, name): value for path, name, value in build.registry()}
    command = rows[rf"Software\Classes\{assoc.PROG_ID}\shell\open\command", ""]
    assert command == f'"[INSTALLFOLDER]{bundle.EXE}" -P -m pdf_editor "%1"'
    assert command.split('" ', 1)[1] == assoc.command().split('" ', 1)[1]
    assert rows[r"Software\RegisteredApplications", assoc.APP_NAME] == r"Software\PdfEditor\Capabilities"
    assert rows[r"Software\PdfEditor\Capabilities\FileAssociations", ".pdf"] == assoc.PROG_ID
    assert not any(str(ROOT) in value or sys.prefix in value for value in rows.values())


def test_what_the_assistant_needs_comes_along(installer):
    _, bundle = installer
    names = bundle.needed()
    assert {"anthropic", "httpx2", "pydantic", "pydantic-core", "jiter", "anyio"} <= set(names)
    assert "pytest" not in names and "pydantic_core" in bundle._files_of("pydantic-core")
