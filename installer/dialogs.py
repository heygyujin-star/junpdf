"""The windows of the installer, in the tables of Windows Installer (units: 1/12 of the font height)."""

from __future__ import annotations

W, H = 370, 220
SHIELD = 0x800000  # Windows will ask for an administrator
VISIBLE, ENABLED, SUNKEN, TRANSPARENT, NO_PREFIX = 1, 2, 4, 0x10000, 0x20000
TEXT = VISIBLE | ENABLED | TRANSPARENT | NO_PREFIX
WORK = VISIBLE | ENABLED
MODAL = 1 | 2 | 4  # visible, modal, may be minimised
FONT = "{\\Body}"
TITLE = "{\\Title}"

PROPERTIES = [("DefaultUIFont", "Body"), ("ErrorDialog", "Problem"), ("OPENPROGRAM", "1"), ("OPENSETTINGS", "1"),
              ("ButtonOk", "확인")]
SEQUENCE = [("Failed", None, -3), ("Stopped", None, -2), ("Done", None, -1),
            ("Welcome", "NOT Installed", 1230), ("Maintain", "Installed AND NOT RESUME AND NOT PATCH", 1250),
            ("Progress", None, 1280)]


def write(db) -> None:
    dialogs, controls, events, conditions, mappings = [], [], [], [], []

    def dialog(name: str, first: str, default: str, cancel: str, attributes: int = MODAL, height: int = H,
               title: str = "[ProductName] 설치"):
        dialogs.append((name, 50, 50, W, height, attributes, title, first, default, cancel))

    def control(where, name, kind, x, y, w, h, attributes, text=None, prop=None, after=None):
        controls.append((where, name, kind, x, y, w, h, attributes, prop, text, after, None))

    def head(where: str, title: str, text: str, height: int = 40):
        control(where, "Title", "Text", 24, 22, W - 48, 22, TEXT, TITLE + title)
        control(where, "Text", "Text", 24, 54, W - 48, height, TEXT, FONT + text)
        control(where, "Line", "Line", 0, H - 44, W, 0, VISIBLE)

    def button(where, name, text, x, after, *todo, w=72, y=H - 32, extra=0):
        """``todo`` holds (event, argument, condition)."""
        control(where, name, "PushButton", x, y, w, 20, WORK | extra, FONT + text, None, after)
        for order, (event, argument, condition) in enumerate(todo, 1):
            events.append((where, name, event, argument, condition or "1", order))

    right, left = W - 24 - 72, W - 24 - 72 - 80

    dialog("Welcome", "Install", "Install", "Cancel")
    head("Welcome", "준PDF를 설치합니다", "PDF 보기와 편집 프로그램입니다. ‘설치’를 누르면 Windows가 관리자 확인을 한 번 묻습니다.", 30)
    control("Welcome", "Where", "Text", 24, 88, W - 48, 12, TEXT, FONT + "설치 위치 (이 안에 JunPDF 폴더를 만듭니다)")
    control("Welcome", "Path", "PathEdit", 24, 101, W - 48 - 80, 18, WORK | SUNKEN, None, "PLACE", "Change")
    button("Welcome", "Change", "폴더 바꾸기", right, "Desktop", ("SpawnDialog", "Browse", None), y=100)
    control("Welcome", "Desktop", "CheckBox", 24, 132, W - 48, 16, WORK, FONT + "바탕 화면에 바로가기 만들기",
            "DESKTOPSHORTCUT", "Install")
    button("Welcome", "Install", "설치", left, "Cancel", ("SetTargetPath", "PLACE", None),
           ("EndDialog", "Return", None), extra=SHIELD)
    button("Welcome", "Cancel", "취소", right, "Path", ("EndDialog", "Exit", None))

    dialog("Browse", "Folders", "Use", "Back", height=H + 40, title="설치할 폴더 고르기")
    control("Browse", "Look", "Text", 24, 16, 60, 12, TEXT, FONT + "찾는 위치")
    control("Browse", "Drives", "DirectoryCombo", 24, 29, W - 48 - 160, 90, WORK | 0x20000 | 0x40000 | 0x10000, None,
            "PLACE", "Up")
    button("Browse", "Up", "위로", left, "New", ("DirectoryListUp", "0", None), y=28)
    button("Browse", "New", "새 폴더", right, "Folders", ("DirectoryListNew", "0", None), y=28)
    control("Browse", "Folders", "DirectoryList", 24, 54, W - 48, 100, WORK | SUNKEN, None, "PLACE", "Path")
    control("Browse", "Hint", "Text", 24, 160, W - 48, 12, TEXT,
            FONT + "아래 폴더 안에 JunPDF 폴더를 만들어 설치합니다.")
    control("Browse", "Path", "PathEdit", 24, 175, W - 48, 18, WORK | SUNKEN, None, "PLACE", "Use")
    control("Browse", "Line", "Line", 0, H - 4, W, 0, VISIBLE)
    button("Browse", "Use", "이 폴더로", left, "Back", ("SetTargetPath", "PLACE", None),
           ("EndDialog", "Return", None), y=H + 8)
    button("Browse", "Back", "취소", right, "Drives", ("Reset", "0", None), ("EndDialog", "Return", None), y=H + 8)

    dialog("Maintain", "Repair", "Repair", "Cancel")
    head("Maintain", "이미 설치되어 있습니다", "고칠 때는 ‘다시 설치’, 지울 때는 ‘제거’를 누르세요. "
         "만드신 PDF 문서는 지워지지 않습니다.")
    button("Maintain", "Repair", "다시 설치", left - 80, "Remove", ("Reinstall", "ALL", None),
           ("ReinstallMode", "amus", None), ("EndDialog", "Return", None), extra=SHIELD)
    button("Maintain", "Remove", "제거", left, "Cancel", ("Remove", "ALL", None), ("EndDialog", "Return", None),
           extra=SHIELD)
    button("Maintain", "Cancel", "취소", right, "Repair", ("EndDialog", "Exit", None))

    dialog("Progress", "Cancel", "Cancel", "Cancel", 1 | 4)
    head("Progress", "잠시만 기다려 주세요", "파일을 옮기고 있습니다. 1분쯤 걸릴 수 있습니다.")
    control("Progress", "Bar", "ProgressBar", 24, 100, W - 48, 10, VISIBLE | 0x10000)
    button("Progress", "Cancel", "취소", right, None, ("EndDialog", "Exit", None))
    mappings.append(("Progress", "Bar", "SetProgress", "Progress"))

    dialog("Done", "Finish", "Finish", "Finish")
    head("Done", "끝났습니다", "준PDF를 시작 메뉴에서 열 수 있고, PDF 파일을 오른쪽 클릭 → ‘연결 프로그램’에서도 고를 수 있습니다.", 34)
    control("Done", "Open", "CheckBox", 24, 96, W - 48, 16, WORK, FONT + "지금 준PDF 열기", "OPENPROGRAM", "Settings")
    control("Done", "Settings", "CheckBox", 24, 116, W - 48, 16, WORK,
            FONT + "Windows 기본 앱 설정 열기 (.pdf를 준PDF로 고르는 화면)", "OPENSETTINGS", "Finish")
    installed = 'NOT (REMOVE="ALL")'
    button("Done", "Finish", "마침", right, "Open",
           ("DoAction", "OpenProgram", f'OPENPROGRAM="1" AND {installed}'),
           ("DoAction", "OpenSettings", f'OPENSETTINGS="1" AND {installed}'), ("EndDialog", "Return", None))
    control("Done", "Removed", "Text", 24, 54, W - 48, 34, ENABLED | TRANSPARENT | NO_PREFIX,
            FONT + "준PDF를 제거했습니다.")
    for name in ("Text", "Open", "Settings"):
        conditions.append(("Done", name, "Hide", 'REMOVE="ALL"'))
    conditions.append(("Done", "Removed", "Show", 'REMOVE="ALL"'))

    for name, title, text in (
            ("Stopped", "취소했습니다", "바뀐 것은 없습니다. 언제든 다시 실행하시면 됩니다."),
            ("Failed", "마치지 못했습니다", "바뀐 것은 모두 되돌렸습니다. 준PDF가 열려 있다면 닫고 다시 해 주세요.")):
        dialog(name, "Close", "Close", "Close")
        head(name, title, text)
        button(name, "Close", "닫기", right, None, ("EndDialog", "Exit", None))

    # shown by Windows Installer itself
    dialog("FilesInUse", "Retry", "Retry", "Exit")
    head("FilesInUse", "열려 있는 프로그램을 닫아 주세요", "아래 프로그램이 준PDF의 파일을 쓰고 있습니다. 저장하고 닫은 뒤 ‘다시 시도’를 누르세요.", 30)
    control("FilesInUse", "List", "ListBox", 24, 92, W - 48, 70, VISIBLE | SUNKEN, None, "FileInUseProcess")
    button("FilesInUse", "Retry", "다시 시도", left, "Exit", ("EndDialog", "Retry", None))
    button("FilesInUse", "Exit", "취소", right, "Retry", ("EndDialog", "Exit", None))

    dialog("Problem", "ErrorText", None, None, 1 | 2 | 65536, 110)
    control("Problem", "ErrorText", "Text", 24, 18, W - 48, 50, TEXT, None)
    for name, text, answer, x in (("Y", "예", "ErrorYes", left), ("N", "아니요", "ErrorNo", right),
                                  ("A", "중단", "ErrorAbort", left - 80), ("C", "취소", "ErrorCancel", right),
                                  ("I", "무시", "ErrorIgnore", right), ("O", "확인", "ErrorOk", right),
                                  ("R", "다시 시도", "ErrorRetry", left)):
        button("Problem", name, text, x, None, ("EndDialog", answer, None), y=80)

    db.table("Dialog", "Dialog CHAR(72) NOT NULL, HCentering SHORT NOT NULL, VCentering SHORT NOT NULL, "
             "Width SHORT NOT NULL, Height SHORT NOT NULL, Attributes LONG, Title CHAR(128) LOCALIZABLE, "
             "Control_First CHAR(50) NOT NULL, Control_Default CHAR(50), Control_Cancel CHAR(50)", 1, dialogs)
    db.table("Control", "Dialog_ CHAR(72) NOT NULL, Control CHAR(50) NOT NULL, Type CHAR(20) NOT NULL, "
             "X SHORT NOT NULL, Y SHORT NOT NULL, Width SHORT NOT NULL, Height SHORT NOT NULL, Attributes LONG, "
             "Property CHAR(72), Text LONGCHAR LOCALIZABLE, Control_Next CHAR(50), Help CHAR(50) LOCALIZABLE",
             2, controls)
    db.table("ControlEvent", "Dialog_ CHAR(72) NOT NULL, Control_ CHAR(50) NOT NULL, Event CHAR(50) NOT NULL, "
             "Argument CHAR(255) NOT NULL, Condition CHAR(255), Ordering SHORT", 5, events)
    db.table("ControlCondition", "Dialog_ CHAR(72) NOT NULL, Control_ CHAR(50) NOT NULL, Action CHAR(50) NOT NULL, "
             "Condition CHAR(255) NOT NULL", 4, conditions)
    db.table("EventMapping", "Dialog_ CHAR(72) NOT NULL, Control_ CHAR(50) NOT NULL, Event CHAR(50) NOT NULL, "
             "Attribute CHAR(50) NOT NULL", 3, mappings)
    db.table("CheckBox", "Property CHAR(72) NOT NULL, Value CHAR(64)", 1,
             [("DESKTOPSHORTCUT", "1"), ("OPENPROGRAM", "1"), ("OPENSETTINGS", "1")])
    db.table("UIText", "Key CHAR(72) NOT NULL, Text CHAR(255) LOCALIZABLE", 1, [("NewFolder", "NEWDIR|새 폴더")])
    db.table("TextStyle", "TextStyle CHAR(72) NOT NULL, FaceName CHAR(32) NOT NULL, Size SHORT NOT NULL, Color LONG, "
             "StyleBits SHORT", 1,
             [("Body", "맑은 고딕", 9, None, None), ("Title", "맑은 고딕", 15, 0x3F5A1F, 1)])
