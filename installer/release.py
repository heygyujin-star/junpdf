"""Publishes the installer of the current version, so that JunPDF on every computer offers the update.

    uv run python installer/build.py
    uv run python installer/release.py "what changed, in a line or two"

Needs the GitHub command (`gh`), signed in to the account that owns the releases."""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from pdf_editor.updater import REPO  # noqa: E402


def main() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    msi = ROOT / "dist" / f"JunPDF-{version}.msi"
    if not msi.exists():
        sys.exit(f"{msi} is not there: run installer/build.py first")
    notes = " ".join(sys.argv[1:]) or f"준PDF {version}"
    subprocess.run(["gh", "release", "create", f"v{version}", str(msi), "--repo", REPO, "--title", f"준PDF {version}",
                    "--notes", notes, "--latest"], check=True)
    print(f"https://github.com/{REPO}/releases/tag/v{version}")


if __name__ == "__main__":
    main()
