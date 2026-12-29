"""Constants and small helpers shared by the user interface."""

from __future__ import annotations

import pymupdf
from PySide6.QtGui import QColor, QImage

APP_NAME = "준PDF"
AUTO_FONT = "자동 (원래 글꼴 그대로)"
BASE_SCALE = 96 / 72  # 100% zoom = real size on a 96 dpi screen
ZOOM_STEPS = [25, 33, 50, 67, 75, 90, 100, 110, 125, 150, 175, 200, 250, 300, 400]
PDF_FILTER = "PDF 파일 (*.pdf)"
HANGUL_TYPES = (".hwp", ".hwpx")
OPEN_TYPES = (".pdf", *HANGUL_TYPES)
OPEN_FILTER = "PDF, 한글 파일 (*.pdf *.hwp *.hwpx);;PDF 파일 (*.pdf);;한글 파일 (*.hwp *.hwpx)"
IMAGE_FILTER = "이미지 (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp)"

TOOLS = [
    ("select", "선택", "글자를 끌어서 선택(Ctrl+C 복사)하거나, 메모·스탬프를 눌러 옮깁니다", None, None, None),
    ("hand", "손", "화면을 끌어서 움직입니다", None, None, None),
    ("text", "글자 추가", "넣을 곳을 클릭하고 그 자리에서 바로 글자를 입력합니다", (0, 0, 0), 12, "글자 크기"),
    ("edit", "글자·그림 수정", "글자 상자: 클릭하면 고치고, 끌면 옮깁니다 (표는 통째로, Alt+끌기: 글자만, Shift+끌기: 한 줄) · 표의 선: 끌면 칸 너비·줄 높이 조절 · 그림: 끌면 옮기고, 모서리 점으로 크기 조절, Delete로 지웁니다 · Ctrl+클릭: 여러 개 골라 맞추기", None, None, None),
    ("highlight", "형광펜", "글자 위로 끌어서 형광펜 표시", (1, 0.92, 0.23), None, None),
    ("underline", "밑줄", "글자 위로 끌어서 밑줄", (0.1, 0.45, 0.9), None, None),
    ("strikeout", "취소선", "글자 위로 끌어서 취소선", (0.86, 0.15, 0.15), None, None),
    ("rect", "사각형", "끌어서 사각형 그리기", (0.86, 0.15, 0.15), 2, "선 굵기"),
    ("ellipse", "원", "끌어서 원 그리기", (0.86, 0.15, 0.15), 2, "선 굵기"),
    ("arrow", "화살표", "끌어서 화살표 그리기", (0.86, 0.15, 0.15), 2, "선 굵기"),
    ("ink", "펜", "자유롭게 그리기", (0.1, 0.3, 0.85), 2, "선 굵기"),
    ("note", "메모", "클릭한 곳에 메모(댓글) 붙이기", None, None, None),
    ("image", "그림 넣기", "끌어서 영역을 정하거나 클릭해서 그림 넣기", None, None, None),
    ("whiteout", "흰색 덮기", "끌어서 영역을 흰색으로 덮기 (서명·도장 자리 정리 등)", None, None, None),
    ("erase", "영역 삭제", "끌어서 영역 안의 글자·그림을 완전히 삭제", None, None, None),
    ("delannot", "표시 지우기", "형광펜·도형·메모 등을 클릭해서 지우기", None, None, None),
    ("stamp", "스탬프", "클릭한 곳에 스탬프를 찍습니다", None, None, None),
    ("sign", "서명", "클릭한 곳에 내 서명을 넣습니다", None, None, None),
    ("check", "체크 표시", "클릭한 곳에 ✓ 표시를 넣습니다", None, None, None),
    ("cross", "X 표시", "클릭한 곳에 X 표시를 넣습니다", None, None, None),
    ("dot", "점 표시", "클릭한 곳에 ● 표시를 넣습니다", None, None, None),
    ("date", "날짜", "클릭한 곳에 오늘 날짜를 넣습니다", None, None, None),
    ("link", "링크", "끌어서 링크를 걸 영역을 정합니다", None, None, None),
    ("field_text", "글자 입력란", "끌어서 양식의 글자 입력란을 만듭니다", None, None, None),
    ("field_check", "체크 상자", "끌어서 양식의 체크 상자를 만듭니다", None, None, None),
    ("redact", "영역 교정", "끌어서 안의 내용을 완전히 지우고 검게 칠합니다", None, None, None),
    ("crop", "페이지 자르기", "끌어서 남길 영역을 정합니다", None, None, None),
]
TOOL_INFO = {t[0]: t for t in TOOLS}
DRAG_TOOLS = {"highlight", "underline", "strikeout", "rect", "ellipse", "arrow", "ink",
              "image", "whiteout", "erase", "link", "field_text", "field_check", "redact", "crop"}
CLICK_TOOLS = {"text", "edit", "note", "delannot", "stamp", "sign", "check", "cross", "dot", "date"}
MARK_TOOLS = {"highlight", "underline", "strikeout"}
# Colors of the program icon: green tile, gold writing.
ACCENT = "#14695a"
ACCENT_DARK = "#0e4f44"
ACCENT_SOFT = "#d9ebe5"  # behind what is chosen
GOLD = "#c8962e"
GOLD_PALE = "#ffe3a0"


def tint(alpha: int, color: str = ACCENT) -> QColor:
    """See-through color for marking places on a page."""
    c = QColor(color)
    c.setAlpha(alpha)
    return c


def rgb_to_qcolor(c) -> QColor:
    return QColor.fromRgbF(*c) if c else QColor(0, 0, 0)


def qcolor_to_rgb(c: QColor):
    return (c.redF(), c.greenF(), c.blueF())


def pixmap_to_qimage(pix: pymupdf.Pixmap) -> QImage:
    img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888)
    return img.copy()
