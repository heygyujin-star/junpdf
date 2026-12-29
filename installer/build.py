"""Builds dist/JunPDF-<version>.msi:  uv run --no-sync python installer/build.py

Installs for every user of the computer, in Program Files or a folder the user picks (Windows asks
for an administrator), puts the program in the start menu and registers it with Windows as one that
opens PDF files. The default program is left to
the user: Windows lets nobody else choose it."""

from __future__ import annotations

import shutil
import sys
import tempfile
import tomllib
import uuid
from datetime import datetime
from pathlib import Path

import dialogs
from bundle import EXE, PACKAGE, ROOT, bundle
from msi import Database, cabinets

sys.path.insert(0, str(ROOT / "src"))
from pdf_editor import assoc  # noqa: E402

NAME = "준PDF"
MAKER = "JunPDF"
FAMILY = uuid.UUID("6f0c3c1e-52b7-4a53-9d0b-3a8d5a0f7c21")  # never change: later versions replace earlier ones
MODEL_ID = "JunPDF.PdfEditor"  # as in app.main()
START = "-P -m pdf_editor"
CABINETS = 6


def guid(name: str) -> str:
    return "{" + str(uuid.uuid5(FAMILY, name)).upper() + "}"


def registry() -> list[tuple[str, str, str]]:
    """What assoc.register() writes, for the place the program is installed at."""
    rows = []
    icon = '"[INSTALLFOLDER]app\\pdf_editor\\app.ico",0'
    command = f'"[INSTALLFOLDER]{EXE}" {START} "%1"'
    for path, values in assoc._keys(assoc.BASE).items():
        for name, value in values.items():
            if value == assoc.command():
                value = command
            elif value.endswith('app.ico",0'):
                value = icon
            rows.append((path, name, value))
    rows += [
        (rf"{assoc.BASE}\RegisteredApplications", NAME, rf"{assoc.BASE}\PdfEditor\Capabilities"),
        (rf"{assoc.BASE}\Classes\.pdf\OpenWithProgids", assoc.PROG_ID, ""),
        # for whoever picks the program file itself in "choose an app on your PC"
        (rf"{assoc.BASE}\Classes\Applications\{EXE}", "FriendlyAppName", NAME),
        (rf"{assoc.BASE}\Classes\Applications\{EXE}\DefaultIcon", "", icon),
        (rf"{assoc.BASE}\Classes\Applications\{EXE}\SupportedTypes", ".pdf", ""),
        (rf"{assoc.BASE}\Classes\Applications\{EXE}\shell\open", "FriendlyAppName", NAME),
        (rf"{assoc.BASE}\Classes\Applications\{EXE}\shell\open\command", "", command),
    ]
    return rows


def build(source: Path, target: Path, version: str, work: Path) -> None:
    folders: dict[Path, str] = {source: "INSTALLFOLDER"}
    directories = [("TARGETDIR", None, "SourceDir"), ("ProgramFiles64Folder", "TARGETDIR", "."),
                   # the user picks PLACE; a folder of our own in it keeps the files together
                   ("PLACE", "ProgramFiles64Folder", "."), ("INSTALLFOLDER", "PLACE", "JunPDF"),
                   ("ProgramMenuFolder", "TARGETDIR", "."), ("DesktopFolder", "TARGETDIR", ".")]
    components, files, listed = [], [], []
    everything = sorted(source.rglob("*"))
    for folder in (f for f in everything if f.is_dir()):
        folders[folder] = f"d{len(folders):04d}"
        directories.append((folders[folder], folders[folder.parent],
                            f"D{len(folders):06d}|{folder.name}"))
    by_folder: dict[Path, list[Path]] = {}
    for file in (f for f in everything if f.is_file()):
        by_folder.setdefault(file.parent, []).append(file)
    # one component for every folder
    for folder, inside in by_folder.items():
        name = f"c_{folders[folder]}"
        inside.sort(key=lambda f: f.name != EXE)
        for i, file in enumerate(inside):
            key = f"f{len(listed):05d}" if file.name != EXE else "TheProgram"
            if i == 0:
                components.append((name, guid(folder.relative_to(source).as_posix()), folders[folder], 256, None, key))
            listed.append((key, name, file))
    # the compressed parts, of about the same size
    total, sofar = sum(f.stat().st_size for *_, f in listed), 0
    parts: list[list[tuple[str, Path]]] = [[] for _ in range(CABINETS)]
    for number, (key, component, file) in enumerate(listed, 1):
        size = file.stat().st_size
        parts[min(CABINETS - 1, sofar * CABINETS // total)].append((key, file))
        sofar += size
        short = f"F{number:07d}" + "".join(c for c in file.suffix[:4] if c == "." or c.isalnum()).upper()
        files.append((key, component, f"{short}|{file.name}", size, None, None, 512, number))
    parts = [p for p in parts if p]
    packed = cabinets(parts, work)
    media, last = [], 0
    for n, part in enumerate(parts, 1):
        last += len(part)
        media.append((n, last, None, f"#files{n}.cab", None, None))

    own = rf"Software\{MAKER}"
    components += [("c_registry", guid("registry"), "INSTALLFOLDER", 260, None, "r000"),
                   ("c_menu", guid("menu"), "INSTALLFOLDER", 260, None, "r_menu"),
                   ("c_desktop", guid("desktop"), "INSTALLFOLDER", 260, 'DESKTOPSHORTCUT="1"', "r_desktop")]
    registered = [(f"r{i:03d}", 2, path, name or None, value or None, "c_registry")
                  for i, (path, name, value) in enumerate(registry())]
    registered += [("r_menu", 2, own, "StartMenu", "#1", "c_menu"),
                   ("r_desktop", 2, own, "Desktop", "#1", "c_desktop"),
                   ("r_folder", 2, own, "Place", "[PLACE]", "c_registry")]
    shortcuts = [(f"s_{where}", folder, f"JUNPDF|{NAME}", f"c_{where}", f"[INSTALLFOLDER]{EXE}", START,
                  "PDF 보기와 편집", None, "app.ico", 0, 1, "INSTALLFOLDER")
                 for where, folder in (("menu", "ProgramMenuFolder"), ("desktop", "DesktopFolder"))]

    db = Database(target, 949, work)
    db.table("Directory", "Directory CHAR(72) NOT NULL, Directory_Parent CHAR(72), "
             "DefaultDir CHAR(255) NOT NULL LOCALIZABLE", 1, directories)
    db.table("Component", "Component CHAR(72) NOT NULL, ComponentId CHAR(38), Directory_ CHAR(72) NOT NULL, "
             "Attributes SHORT NOT NULL, Condition CHAR(255), KeyPath CHAR(72)", 1, components)
    db.table("File", "File CHAR(72) NOT NULL, Component_ CHAR(72) NOT NULL, FileName CHAR(255) NOT NULL LOCALIZABLE, "
             "FileSize LONG NOT NULL, Version CHAR(72), Language CHAR(20), Attributes SHORT, Sequence LONG NOT NULL",
             1, files)
    db.table("Media", "DiskId SHORT NOT NULL, LastSequence LONG NOT NULL, DiskPrompt CHAR(64) LOCALIZABLE, "
             "Cabinet CHAR(255), VolumeLabel CHAR(32), Source CHAR(72)", 1, media)
    db.table("Feature", "Feature CHAR(38) NOT NULL, Feature_Parent CHAR(38), Title CHAR(64) LOCALIZABLE, "
             "Description CHAR(255) LOCALIZABLE, Display SHORT, Level SHORT NOT NULL, Directory_ CHAR(72), "
             "Attributes SHORT NOT NULL", 1, [("Main", None, NAME, None, 1, 1, "INSTALLFOLDER", 8)])
    db.table("FeatureComponents", "Feature_ CHAR(38) NOT NULL, Component_ CHAR(72) NOT NULL", 2,
             [("Main", c[0]) for c in components])
    db.table("Registry", "Registry CHAR(72) NOT NULL, Root SHORT NOT NULL, Key CHAR(255) NOT NULL LOCALIZABLE, "
             "Name CHAR(255) LOCALIZABLE, Value LONGCHAR LOCALIZABLE, Component_ CHAR(72) NOT NULL", 1, registered)
    db.table("Icon", "Name CHAR(72) NOT NULL, Data OBJECT NOT NULL", 1, [("app.ico", PACKAGE / "app.ico")])
    db.table("Shortcut", "Shortcut CHAR(72) NOT NULL, Directory_ CHAR(72) NOT NULL, Name CHAR(128) NOT NULL LOCALIZABLE, "
             "Component_ CHAR(72) NOT NULL, Target CHAR(72) NOT NULL, Arguments CHAR(255), "
             "Description CHAR(255) LOCALIZABLE, Hotkey SHORT, Icon_ CHAR(72), IconIndex SHORT, ShowCmd SHORT, "
             "WkDir CHAR(72)", 1, shortcuts)
    db.table("MsiShortcutProperty", "MsiShortcutProperty CHAR(72) NOT NULL, Shortcut_ CHAR(72) NOT NULL, "
             "PropertyKey LONGCHAR NOT NULL, PropVariantValue LONGCHAR NOT NULL", 1,
             [(f"p_{s[0]}", s[0], "System.AppUserModel.ID", MODEL_ID) for s in shortcuts])
    # what the program itself may leave behind in its folder (generated COM helpers)
    db.table("RemoveFile", "FileKey CHAR(72) NOT NULL, Component_ CHAR(72) NOT NULL, FileName CHAR(255) LOCALIZABLE, "
             "DirProperty CHAR(72) NOT NULL, InstallMode SHORT NOT NULL", 1,
             [(f"gone{i}", "c_registry", pattern, where, 2) for i, (pattern, where) in enumerate(
                 [("*.*", "GENCACHE"), (None, "GENCACHE"), ("*.*", "GEN"), (None, "GEN")])])
    com = folders[source / "app" / "comtypes"]
    db.run("INSERT INTO `Directory` (`Directory`, `Directory_Parent`, `DefaultDir`) VALUES (?, ?, ?)",
           [("GEN", com, "gen"), ("GENCACHE", "GEN", "PYCACHE|__pycache__")])
    db.table("Upgrade", "UpgradeCode CHAR(38) NOT NULL, VersionMin CHAR(20), VersionMax CHAR(20), Language CHAR(255), "
             "Attributes LONG NOT NULL, Remove CHAR(255), ActionProperty CHAR(72) NOT NULL", 5,
             [(guid("family"), "0.0.0", version, None, 256 | 512, None, "OLDVERSION"),
              (guid("family"), version, None, None, 2, None, "NEWERVERSION")])
    # the folder picked last time, and version 0.1.0, which was installed for one user
    db.table("RegLocator", "Signature_ CHAR(72) NOT NULL, Root SHORT NOT NULL, Key CHAR(255) NOT NULL, "
             "Name CHAR(255), Type SHORT", 1, [("SearchFolder", 2, own, "Place", 2 | 16),
                                               ("SearchOneUser", 1, own, "StartMenu", 2 | 16)])
    db.table("Signature", "Signature CHAR(72) NOT NULL, FileName CHAR(255) NOT NULL, MinVersion CHAR(20), "
             "MaxVersion CHAR(20), MinSize LONG, MaxSize LONG, MinDate LONG, MaxDate LONG, Languages CHAR(255)", 1,
             [])  # looked at even when nothing searches for files
    db.table("AppSearch", "Property CHAR(72) NOT NULL, Signature_ CHAR(72) NOT NULL", 2,
             [("OLDFOLDER", "SearchFolder"), ("ONEUSER", "SearchOneUser")])
    db.table("LaunchCondition", "Condition CHAR(255) NOT NULL, Description CHAR(255) NOT NULL LOCALIZABLE", 1,
             [("Installed OR NOT ONEUSER", "예전 방식으로 설치된 준PDF가 있습니다.\r\n\r\nWindows 설정 → 앱 → 설치된 앱에서 "
               "준PDF를 먼저 제거한 뒤 다시 실행해 주세요. 문서와 최근 파일, 설정은 지워지지 않습니다.")])
    db.table("CustomAction", "Action CHAR(72) NOT NULL, Type SHORT NOT NULL, Source CHAR(72), Target CHAR(255)", 1, [
        ("OpenProgram", 18 + 192, "TheProgram", START),
        ("OpenSettings", 18 + 192, "TheProgram", "-P -m pdf_editor.assoc"),
        ("WaitUntilClosed", 34, "INSTALLFOLDER", f'"[INSTALLFOLDER]{EXE}" -P -m pdf_editor.single'),
        ("KeepFolder", 51, "PLACE", "[OLDFOLDER]"),
        ("TellFolder", 51, "ARPINSTALLLOCATION", "[INSTALLFOLDER]"),
        ("StopNewer", 19, None, "더 새로운 준PDF가 이미 설치되어 있습니다."),
    ])
    # Windows Installer has words of its own for everything else
    db.table("Error", "Error SHORT NOT NULL, Message LONGCHAR LOCALIZABLE", 1,
             [(1722, "준PDF가 열려 있어 설치를 멈췄습니다. 바뀐 것은 없습니다.")])
    db.table("Property", "Property CHAR(72) NOT NULL, Value LONGCHAR NOT NULL LOCALIZABLE", 1, [
        ("ProductCode", "{" + str(uuid.uuid4()).upper() + "}"), ("UpgradeCode", guid("family")),
        ("ProductName", NAME), ("ProductVersion", version), ("ProductLanguage", "1042"), ("Manufacturer", MAKER),
        ("ARPPRODUCTICON", "app.ico"), ("ARPNOMODIFY", "1"),
        # the files of an earlier version are taken away after the new ones were compared with them
        ("REINSTALLMODE", "amus"),
        # only a running JunPDF stands in the way. The Restart Manager also names every program that merely
        # reads one of our files (the icon of a PDF in a chat window), which no one can make sense of
        ("MSIRESTARTMANAGERCONTROL", "Disable"),
        # an open window keeps its old files until it is closed; that is no reason to restart the computer
        ("REBOOT", "ReallySuppress"),
        ("SecureCustomProperties", "OLDVERSION;NEWERVERSION;DESKTOPSHORTCUT;PLACE;OLDFOLDER;ONEUSER"),
        ("DESKTOPSHORTCUT", "1"), ("ALLUSERS", "1"), *dialogs.PROPERTIES,
    ])
    ui = [("FindRelatedProducts", None, 25), ("StopNewer", "NEWERVERSION", 26), ("AppSearch", None, 50), ("LaunchConditions", None, 100),
          ("KeepFolder", "OLDFOLDER AND NOT PLACE", 790), ("CostInitialize", None, 800), ("FileCost", None, 900), ("CostFinalize", None, 1000), ("TellFolder", None, 1010)]
    # removing from the Windows settings shows no pages of ours, so the question is asked here as well;
    # never where nobody can answer it
    execute = [*ui, ("WaitUntilClosed", "(Installed OR OLDVERSION) AND UILevel > 2", 1390), ("InstallValidate", None, 1400), ("InstallInitialize", None, 1500),
               ("RemoveExistingProducts", None, 1510), ("ProcessComponents", None, 1600),
               ("UnpublishFeatures", None, 1800), ("RemoveRegistryValues", None, 2600),
               ("RemoveShortcuts", None, 3200), ("RemoveFiles", None, 3500), ("InstallFiles", None, 4000),
               ("CreateShortcuts", None, 4500), ("WriteRegistryValues", None, 5000), ("RegisterUser", None, 6000),
               ("RegisterProduct", None, 6100), ("PublishFeatures", None, 6300), ("PublishProduct", None, 6400),
               ("InstallFinalize", None, 6600)]
    for name, rows in (("InstallExecuteSequence", execute),
                       ("InstallUISequence", [*ui, *dialogs.SEQUENCE, ("WaitUntilClosed", "Installed OR OLDVERSION", 1270),
                                              ("ExecuteAction", None, 1300)])):
        db.table(name, "Action CHAR(72) NOT NULL, Condition CHAR(255), Sequence SHORT", 1, rows)
    dialogs.write(db)
    db.run("INSERT INTO `_Streams` (`Name`, `Data`) VALUES (?, ?)", [(f.name, f) for f in packed])
    db.summary({1: 949, 2: "Installation Database", 3: f"{NAME} {version}", 4: MAKER, 5: "Installer",
                6: "이 PC에 준PDF를 설치합니다.", 7: "x64;1042",
                9: "{" + str(uuid.uuid4()).upper() + "}", 14: 500, 15: 2, 18: "JunPDF build script", 19: 2})
    db.close()


def main() -> None:
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if len(sys.argv) > 1:
        version = sys.argv[1]
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    target = dist / f"JunPDF-{version}.msi"
    with tempfile.TemporaryDirectory(prefix="junpdf-") as temp:
        work = Path(temp).resolve()
        started = datetime.now()
        bundle(work / "JunPDF")
        print("collected", datetime.now() - started, flush=True)
        build(work / "JunPDF", work / target.name, version, work)
        shutil.copyfile(work / target.name, target)
    print(target, f"{target.stat().st_size / 1e6:.0f} MB", datetime.now() - started)


if __name__ == "__main__":
    main()
