"""JunPDF (준PDF) - main window."""

from __future__ import annotations

import sys
import time
from datetime import datetime
from pathlib import Path

import pymupdf
from PySide6.QtCore import QEvent, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import (QAction, QActionGroup, QColor, QCursor, QIcon, QImage, QKeySequence,
                           QPixmap)
from PySide6.QtWidgets import (QApplication, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QProgressDialog,
                               QSizePolicy, QSpinBox, QStackedWidget, QTabBar, QToolButton, QVBoxLayout, QWidget)

from . import fonts, marks, pagetools, printing, recovery, single, theme
from .common import (ACCENT, ACCENT_DARK, APP_NAME, HANGUL_TYPES, IMAGE_FILTER, OPEN_FILTER, OPEN_TYPES, PDF_FILTER, TOOL_INFO, TOOLS, ZOOM_STEPS, pixmap_to_qimage,
                     qcolor_to_rgb, rgb_to_qcolor)
from .dialogs import ColorButton, ReplaceDialog, TextDialog
from .document import PdfDocument
from .features import Features
from .folio import FoldShadow, Spine
from .icons import icon
from .ai_panel import WIDTH as AI_WIDTH
from .ai_panel import AiPanel
from .page_text import NewText, PageText
from .panels import (ArrangeBar, BookmarkTree, CommentList, HomePage, QuickBar, SidePanel, Thumbs, ToolsPanel, line,
                     small_button)
from .print_dialog import PrintDialog
from .update_ui import UpdateBar
from .viewer import Viewer, next_zoom

IMAGE_ENDS = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp")


SIGNED = "전자서명이 들어 있는 문서입니다. 저장하면 서명이 더는 유효하지 않습니다."


class DocTab:
    """An open document with its view."""

    def __init__(self, name: str = ""):
        self.pdf = PdfDocument()
        self.viewer = Viewer(self.pdf)
        self.name = name  # for documents not saved yet
        self.fitted = False

    @property
    def title(self) -> str:
        return self.pdf.path.name if self.pdf.path else (self.name or "새 문서")


class MainWindow(Features, QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("pdf-editor", "pdf-editor")
        self.tabs: list[DocTab] = []
        self.no_tab = DocTab()  # stands in while the home page is shown
        self.tab = self.no_tab
        self.typing: PageText | None = None  # text being corrected on the page
        self.tool_colors = {k: rgb_to_qcolor(c) for k, _, _, c, _, _ in TOOLS if c}
        self.text_font = (None, False, False)  # family, bold, italic last used for added text
        self.tool_sizes = {k: s for k, _, _, _, s, _ in TOOLS if s}
        self.last_stamp: dict | None = None
        self.current_tool = "select"
        self._search_key = None
        self.keeper: recovery.Keeper | None = None

        self._build_actions()
        self._build_window()
        self._build_menus()
        self._sync_tool_options()
        self.setAcceptDrops(True)
        self.resize(1360, 880)
        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        self._show_tab(0)

    @property
    def pdf(self) -> PdfDocument:
        return self.tab.pdf

    @property
    def viewer(self) -> Viewer:
        return self.tab.viewer

    # ---------------------------------------------------------------- building
    def _act(self, text, slot, shortcut=None, tip=None, ico=None):
        a = QAction(text, self)
        a.setIconText("  " + text.rstrip("."))  # beside the icon in the tool panel
        a.triggered.connect(lambda *_: self.finish_text() and slot())
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        if tip or shortcut:
            a.setToolTip((tip or text.rstrip(".")) + (f" ({shortcut})" if shortcut else ""))
        if ico:
            a.setIcon(icon(ico))
            a.setProperty("iconName", ico)
        self.addAction(a)  # keeps the shortcut working while the menu is closed
        return a

    def find_action(self, name: str) -> QAction:
        return self.tool_actions.get(name) or getattr(self, name)

    def _build_actions(self):
        A = self._act
        self.a_new = A("빈 PDF", self.new_file, "Ctrl+N", ico="create")
        self.a_open = A("열기...", self.open_dialog, "Ctrl+O", "PDF 파일 열기", "open")
        self.a_save = A("저장", self.save, "Ctrl+S", ico="save")
        self.a_saveas = A("다른 이름으로 저장...", self.save_as, "Ctrl+Shift+S")
        self.a_print = A("인쇄...", self.print_doc, "Ctrl+P", ico="print")
        self.a_close = A("닫기", self.close_file, "Ctrl+W")
        self.a_quit = A("끝내기", self.close, "Ctrl+Q")
        self.a_info = A("문서 정보...", self.info_dialog, "Ctrl+D", ico="info")

        self.a_from_files = A("파일로 PDF 만들기...", self.create_from_files, ico="image")
        self.a_combine = A("파일 합치기...", self.combine_files, ico="combine")
        self.a_split = A("PDF 나누기...", self.split_pdf, ico="split")
        self.a_compress = A("PDF 압축...", self.compress_pdf, ico="compress")
        self.a_compare = A("파일 비교...", self.compare_pdf, ico="compare")
        self.a_word = A("Word 문서로...", self.export_word, ico="word")
        self.a_hangul = A("한글(HWP) 문서로...", self.export_hangul, ico="word")
        self.a_excel = A("Excel로...", self.export_excel, ico="excel")
        self.a_images = A("그림으로...", self.export_images, ico="image")
        self.a_text = A("텍스트로...", self.export_text, ico="textfile")

        self.a_merge = A("맨 뒤에 PDF 붙이기...", self.merge_pdf, ico="combine")
        self.a_insert_pdf = A("고른 페이지 뒤에 PDF 넣기...", self.insert_pdf_here, ico="insert")
        self.a_insert_img = A("그림을 새 페이지로 넣기...", self.insert_image_page, ico="image")
        self.a_extract = A("새 PDF로 저장...", self.extract_pages, ico="extract")

        self.a_uncrop = A("자르기 되돌리기", self.uncrop, ico="undo")
        self.a_watermark = A("워터마크...", self.watermark_dialog, ico="watermark")
        self.a_header = A("머리글·바닥글·쪽번호...", self.header_dialog, ico="header")
        self.a_ocr_page = A("이 페이지 인식", self.ocr_page, ico="scan")
        self.a_ocr_all = A("스캔한 페이지 모두 인식", self.ocr_all, ico="pages")
        self.a_protect = A("암호 걸기...", self.protect_dialog, ico="lock")
        self.a_unprotect = A("암호 풀기", self.unprotect, ico="unlock")
        self.a_redact_text = A("글자 찾아 교정...", self.redact_text_dialog, ico="search")
        self.a_sanitize = A("숨은 정보 지우기", self.sanitize, ico="clean")
        self.a_new_sign = A("서명 새로 만들기...", self.new_signature, ico="edit")

        self.a_undo = A("실행 취소", self.undo, "Ctrl+Z", ico="undo")
        self.a_redo = A("다시 실행", self.redo, "Ctrl+Y", ico="redo")
        self.a_copy = A("복사", self.copy_selection, "Ctrl+C", ico="copy")
        self.a_arrange = {key: A(label, lambda k=key: self.arrange(k), ico=ico) for key, label, ico in (
            ("left", "왼쪽 맞춤", "al_left"), ("center", "가운데 맞춤", "al_center"), ("right", "오른쪽 맞춤", "al_right"),
            ("top", "위쪽 맞춤", "al_top"), ("middle", "세로 가운데 맞춤", "al_middle"),
            ("bottom", "아래쪽 맞춤", "al_bottom"), ("gap_h", "가로 간격 같게", "gap_h"),
            ("gap_v", "세로 간격 같게", "gap_v"), ("gap_set", "간격 정하기...", "gap_set"))}
        for a in self.a_arrange.values():
            a.setToolTip(a.text().rstrip("."))
        self.a_restyle = A("선택한 글자 모양 바꾸기...", self.restyle_selection, "Ctrl+Shift+D", ico="edit")
        self.a_all = A("모두 선택", self.select_all, "Ctrl+A")
        self.a_find = A("찾기", self.focus_search, "Ctrl+F", ico="search")
        self.a_replace = A("찾아 바꾸기...", self.replace_dialog, "Ctrl+H", ico="search")

        self.a_rot_r = A("오른쪽으로 회전", lambda: self.rotate_pages(90), "Ctrl+R", ico="rotate_r")
        self.a_rot_l = A("왼쪽으로 회전", lambda: self.rotate_pages(-90), "Ctrl+Shift+R", ico="rotate_l")
        self.a_del_page = A("페이지 삭제", self.delete_pages, ico="erase")
        self.a_blank = A("빈 페이지", self.insert_blank, ico="create")
        self.a_dup = A("복제", self.duplicate_page, ico="copy")
        self.a_up = A("앞으로 옮기기", lambda: self.move_page(-1), "Ctrl+Up", ico="up")
        self.a_down = A("뒤로 옮기기", lambda: self.move_page(1), "Ctrl+Down", ico="down")

        self.a_zoom_in = A("확대", lambda: self.viewer.set_zoom(next_zoom(self.viewer.zoom_pct, 1)), "Ctrl+=", ico="plus")
        self.a_zoom_out = A("축소", lambda: self.viewer.set_zoom(next_zoom(self.viewer.zoom_pct, -1)), "Ctrl+-", ico="minus")
        self.a_fit_w = A("너비 맞춤", lambda: self.viewer.fit_width(), "Ctrl+2", ico="width")
        self.a_fit_p = A("쪽 맞춤", lambda: self.viewer.fit_page(), "Ctrl+1", ico="fit")
        self.a_actual = A("실제 크기", lambda: self.viewer.set_zoom(100), "Ctrl+0")
        self.a_prev = A("이전 페이지", lambda: self._step_page(-1), ico="up")
        self.a_next = A("다음 페이지", lambda: self._step_page(1), ico="down")
        self.a_two = A("두 쪽씩 보기", self._toggle_two, ico="two")
        self.a_two.setCheckable(True)
        self.a_full = A("전체 화면", self.toggle_full, "F11", ico="full")
        self.a_tools = A("도구 패널 보이기/숨기기", self.toggle_left, "F4")
        self.a_assoc = A("PDF 연결 프로그램 등록...", self.assoc_dialog, ico="link")
        self.a_help = A("사용법", self.show_help, "F1", ico="info")
        self.a_update = A("업데이트 확인...", lambda: self.updates.check())
        self.a_ai = A("AI 도우미 (클로드)", lambda: self.open_side(None if self.side_key == "ai" else "ai"), "F9", ico="ai")

        self.tool_group = QActionGroup(self)
        self.tool_actions = {}
        for key, label, tip, *_ in TOOLS:
            a = QAction(icon(key, checked=ACCENT_DARK), label, self)
            a.setIconText("  " + label)
            a.setCheckable(True)
            a.setToolTip(f"{label} - {tip}")
            a.triggered.connect(lambda _=False, k=key: self.set_tool(k))
            self.tool_group.addAction(a)
            self.tool_actions[key] = a
        self.tool_actions["select"].setChecked(True)
        self._act("", self._escape, "Esc")

        free = {self.a_new, self.a_open, self.a_quit, self.a_from_files, self.a_combine, self.a_full, self.a_tools,
                self.a_help, self.a_update, self.a_assoc, self.a_undo, self.a_redo}
        self.doc_actions = [a for a in vars(self).values() if isinstance(a, QAction) and a not in free]
        self.doc_actions += self.tool_actions.values()

    def _build_window(self):
        # the green spine at the left edge: home, groups of tools, menu
        self.spine = Spine(QIcon(str(Path(__file__).with_name("app.ico"))))
        self.spine.home.connect(lambda: self._go_home())
        self.spine.group.connect(self._spine_clicked)
        self.menu_btn = self.spine.menu_btn

        # top row: documents, and the commands always at hand
        self.top_row = QWidget()
        self.top_row.setObjectName("tabsRow")
        h = QHBoxLayout(self.top_row)
        h.setContentsMargins(10, 3, 12, 3)
        h.setSpacing(4)
        self.tab_bar = QTabBar()
        self.tab_bar.setDrawBase(False)
        self.tab_bar.setExpanding(False)
        self.tab_bar.setUsesScrollButtons(True)
        self.tab_bar.setElideMode(Qt.TextElideMode.ElideMiddle)
        self.tab_bar.setIconSize(QSize(18, 18))
        self.tab_bar.addTab(icon("home", ACCENT), "홈")
        self.tab_bar.currentChanged.connect(self._show_tab)
        h.addWidget(self.tab_bar)
        h.addWidget(small_button("plus", "파일 열기 (Ctrl+O)", self.open_dialog, 18))
        h.addStretch(1)
        self.commands = QWidget()
        h.addWidget(self.commands)
        h = QHBoxLayout(self.commands)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        for a in (self.a_undo, self.a_redo):
            b = QToolButton()
            b.setDefaultAction(a)
            b.setIconSize(QSize(20, 20))
            h.addWidget(b)
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("search")
        self.search_edit.setPlaceholderText("문서에서 찾기")
        self.search_edit.setToolTip("Enter를 누를 때마다 다음 자리로 갑니다")
        self.search_edit.setMinimumWidth(110)
        self.search_edit.setMaximumWidth(210)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.returnPressed.connect(self.search_next)
        self.search_edit.textChanged.connect(lambda _: self._clear_search())
        self.search_info = QLabel("")
        self.search_info.setObjectName("hint")
        h.addWidget(self.search_info)
        h.addWidget(self.search_edit)
        h.addSpacing(4)
        for a, name, look, color in ((self.a_save, "save", "saveBtn", "#ffffff"),
                                     (self.a_print, "print", "printBtn", ACCENT_DARK)):
            b = QToolButton()
            b.setObjectName(look)
            b.setIcon(icon(name, color))
            b.setIconSize(QSize(17, 17))
            b.setText(a.text().rstrip("."))
            b.setToolTip(a.toolTip())
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.clicked.connect(lambda _=False, a=a: a.trigger())
            h.addWidget(b)

        # left tools, middle, right panels
        self.left = ToolsPanel(self.find_action)
        self.left.opened.connect(self._tools_opened)
        self.left.closed.connect(self.toggle_left)
        self.left.look.applied.connect(self._apply_look)
        self.left.look.more.connect(self._look_dialog)
        self._look_parts: dict = {}  # the text the card is about, by page
        self._look_of: tuple = (None, 0)  # document and its revision when that was read
        self._live: dict | None = None  # its look being changed with the card
        self._look_timer = QTimer(self)
        self._look_timer.setSingleShot(True)
        self._look_timer.timeout.connect(self._fill_look)
        self.home = HomePage(self.a_open, [
            (self.a_combine, "여러 PDF를 한 권으로"), (self.a_from_files, "그림·문서를 PDF로"),
            (self.a_new, "새 백지 문서 시작"), (self.a_help, "단축키와 편집 안내")])
        self.home.openFile.connect(self.open_file)
        self.home.forget.connect(self._forget_recent)
        self.home.forgetAll.connect(self.clear_recent)
        self.center = QStackedWidget()
        self.center.setMinimumWidth(600)  # room for the bar that lines things up
        self.center.addWidget(self.home)
        self.grid_page = QWidget()
        v = QVBoxLayout(self.grid_page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("mainRow")
        h = QHBoxLayout(bar)
        h.setContentsMargins(14, 4, 12, 4)
        t = QLabel("페이지 정리")
        t.setObjectName("title")
        h.addWidget(t)
        h.addSpacing(12)
        for a in (self.a_rot_l, self.a_rot_r, self.a_del_page, None, self.a_extract, self.a_insert_pdf, self.a_blank,
                  self.a_split):
            if a is None:
                h.addWidget(line(vertical=True))
                continue
            b = QToolButton()
            b.setDefaultAction(a)
            b.setIconSize(QSize(20, 20))
            h.addWidget(b)
        hint = QLabel("끌어서 순서 바꾸기 · Ctrl/Shift로 여러 쪽 고르기 · 두 번 눌러 열기")
        hint.setObjectName("hint")
        hint.setMinimumWidth(0)  # cut in a narrow window instead of widening it
        hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        hint.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        h.addWidget(hint, 1)
        h.addWidget(small_button("close", "페이지 정리 닫기", lambda: self.show_grid(False), 16))
        v.addWidget(bar)
        self.grid_slot = QVBoxLayout()
        v.addLayout(self.grid_slot, 1)
        self.center.addWidget(self.grid_page)
        self.center.installEventFilter(self)
        self.tab_bar.installEventFilter(self)

        self.color_btn = ColorButton(QColor("red"))
        self.color_btn.setToolTip("색")
        self.color_btn.colorChanged.connect(self._color_changed)
        self.size_spin = QSpinBox()
        self.size_spin.setRange(1, 200)
        self.size_spin.setFixedWidth(40)
        self.size_spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.size_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.size_spin.valueChanged.connect(self._size_changed)
        T = self.tool_actions
        self.quick = QuickBar(self.center, [T["select"], T["hand"], None, T["note"], T["highlight"], T["ink"], T["text"],
                                            T["edit"], T["sign"]], [self.color_btn, self.size_spin])

        self.arrange_bar = ArrangeBar(self.center, self._arrange_actions())
        self.arrange_bar.base.activated.connect(lambda _: self.update_arrange())

        self.fold = FoldShadow(self.center)
        self._build_side()
        body = QWidget()
        body.setObjectName("body")
        h = QHBoxLayout(body)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        h.addWidget(self.left)
        h.addWidget(self.center, 1)
        h.addWidget(self.side)
        h.addWidget(self.rail)
        whole = QWidget()
        v = QVBoxLayout(whole)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self.top_row)
        self.updates = UpdateBar(self)
        v.addWidget(self.updates)
        v.addWidget(body, 1)
        book = QWidget()
        h = QHBoxLayout(book)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        h.addWidget(self.spine)
        h.addWidget(whole, 1)
        self.setCentralWidget(book)
        self.left_open = True

    def _build_side(self):
        self.thumbs = Thumbs()
        self.thumbs.itemClicked.connect(self._thumb_clicked)
        self.thumbs.itemDoubleClicked.connect(self._thumb_opened)
        self.thumbs.model().rowsMoved.connect(self._thumb_moved)
        self.thumbs.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.thumbs.customContextMenuRequested.connect(self._thumb_menu)
        del_act = QAction(self.thumbs)
        del_act.setShortcut(QKeySequence.StandardKey.Delete)
        del_act.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        del_act.triggered.connect(self.delete_pages)
        self.thumbs.addAction(del_act)
        self._thumb_timer = QTimer(self)
        self._thumb_timer.timeout.connect(self._render_thumb_batch)
        self.thumbs.verticalScrollBar().valueChanged.connect(lambda _: self._thumb_timer.start(10))
        self.thumbs.verticalScrollBar().rangeChanged.connect(lambda *_: self._thumb_timer.start(10))
        self.thumbs.shown.connect(lambda: self._thumb_timer.start(10))

        self.comments = CommentList()
        self.comments.chosen.connect(lambda m: self.viewer.show_mark(m))
        self.comments.editWanted.connect(self.edit_comment)
        self.comments.deleteWanted.connect(self.delete_comment)
        self.bookmark_tree = BookmarkTree()
        self.bookmark_tree.goTo.connect(lambda p: self.viewer.go_to_page(p))
        self.bookmark_tree.changed.connect(lambda toc: QTimer.singleShot(0, lambda: self.save_bookmarks(toc)))
        grid_btn = small_button("organize", "크게 펼쳐 페이지 정리", lambda: self.show_grid(True), 18)
        self.panels = {
            "comments": SidePanel("메모", self.comments, [
                small_button("erase", "고른 메모 지우기 (Delete)", lambda: self.comments.currentItem()
                             and self.comments._send(self.comments.currentItem(), self.comments.deleteWanted), 18)]),
            "bookmarks": SidePanel("책갈피", self.bookmark_tree, [
                small_button("plus", "지금 페이지에 책갈피 추가", self.add_bookmark, 18),
                small_button("erase", "고른 책갈피 지우기", self.bookmark_tree.remove_current, 18)]),
            "pages": SidePanel("페이지", self.thumbs, [grid_btn]),
        }
        self.ai = AiPanel(self)
        self.panels["ai"] = SidePanel("AI 도우미", self.ai, [self.ai.new_btn, self.ai.set_btn])
        self.side = QStackedWidget()
        self.side.setObjectName("side")
        self.side.setFixedWidth(232)
        self.rail = QWidget()
        self.rail.setObjectName("rail")
        self.rail.setFixedWidth(52)
        v = QVBoxLayout(self.rail)
        v.setContentsMargins(4, 8, 4, 8)
        v.setSpacing(4)
        self.rail_buttons = {}
        for key, ico, tip in (("comments", "comments", "메모"), ("bookmarks", "bookmark", "책갈피"),
                              ("pages", "pages", "페이지"), ("ai", "ai", "AI 도우미 - 클로드에게 묻고 시키기 (F9)")):
            self.side.addWidget(self.panels[key])
            self.panels[key].closed.connect(lambda: self.open_side(None))
            b = QToolButton()
            b.setIcon(icon(ico, checked=ACCENT_DARK))
            b.setIconSize(QSize(22, 22))
            b.setCheckable(True)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, k=key: self.open_side(None if self.side_key == k else k))
            v.addWidget(b, 0, Qt.AlignmentFlag.AlignHCenter)
            self.rail_buttons[key] = b
        v.addStretch(1)

        def put(a, size=19):
            b = QToolButton()
            b.setDefaultAction(a)
            b.setIconSize(QSize(size, size))
            v.addWidget(b, 0, Qt.AlignmentFlag.AlignHCenter)
        self.page_edit = QLineEdit()
        self.page_edit.setObjectName("pageNo")
        self.page_edit.setFixedWidth(42)
        self.page_edit.setToolTip("쪽 번호를 쓰고 Enter")
        self.page_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_edit.returnPressed.connect(self._goto_typed_page)
        v.addWidget(self.page_edit, 0, Qt.AlignmentFlag.AlignHCenter)
        self.page_total = QLabel("")
        self.page_total.setObjectName("hint")
        v.addWidget(self.page_total, 0, Qt.AlignmentFlag.AlignHCenter)
        put(self.a_prev)
        put(self.a_next)
        v.addWidget(line())
        for a in (self.a_two, self.a_fit_w, self.a_fit_p, self.a_zoom_in):
            put(a)
        self.zoom_box = QToolButton()
        self.zoom_box.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.zoom_box.setToolTip("배율 고르기")
        m = QMenu(self.zoom_box)
        for z in ZOOM_STEPS:
            m.addAction(f"{z}%", lambda z=z: self.viewer.set_zoom(z))
        self.zoom_box.setMenu(m)
        v.addWidget(self.zoom_box, 0, Qt.AlignmentFlag.AlignHCenter)
        put(self.a_zoom_out)
        self.side_key: str | None = self.settings.value("side", "pages") or None

    def _build_menus(self):
        top = QMenu(self)

        def menu(title, *items):
            m = top.addMenu(title)
            for a in items:
                m.addSeparator() if a is None else m.addAction(a)
            return m
        m = menu("파일", self.a_new, self.a_open)
        self.recent_menu = m.addMenu("최근 파일")
        for a in (None, self.a_save, self.a_saveas, None, self.a_from_files, self.a_combine, self.a_split,
                  self.a_compress, None, self.a_print, self.a_info, None, self.a_close):
            m.addSeparator() if a is None else m.addAction(a)
        menu("편집", self.a_undo, self.a_redo, None, self.a_copy, self.a_all, self.a_restyle, None, self.a_find, self.a_replace)
        self._arrange_menu(top)
        menu("도구", *self.tool_actions.values())
        menu("페이지", self.a_rot_l, self.a_rot_r, None, self.a_up, self.a_down, None, self.a_blank, self.a_dup,
             self.a_insert_pdf, self.a_insert_img, self.a_merge, self.a_extract, None, self.a_del_page)
        menu("변환", self.a_word, self.a_hangul, self.a_excel, self.a_images, self.a_text)
        menu("보기", self.a_zoom_in, self.a_zoom_out, self.a_actual, self.a_fit_w, self.a_fit_p, self.a_two, None,
             self.a_tools, self.a_full)
        top.addSeparator()
        top.addAction(self.a_ai)
        top.addAction(self.a_assoc)
        top.addAction(self.a_update)
        top.addAction(self.a_help)
        top.addAction(self.a_quit)
        self.menu_btn.setMenu(top)
        self._refresh_recent()

    def eventFilter(self, obj, e):
        if obj is self.center and e.type() == QEvent.Type.Resize:
            self.quick.move(12, 16)
            self.fold.setGeometry(0, 0, 12, self.center.height())
            self.arrange_bar.refit()
        elif obj is self.tab_bar and e.type() == QEvent.Type.MouseButtonRelease \
                and e.button() == Qt.MouseButton.MiddleButton:
            i = self.tab_bar.tabAt(e.position().toPoint())
            if i > 0:
                self.close_tab(self.tabs[i - 1])
                return True
        return super().eventFilter(obj, e)

    # ---------------------------------------------------------------- documents and panels
    def _new_tab(self, name: str = "") -> DocTab:
        t = DocTab(name)
        v = t.viewer
        v.toolAction.connect(self.on_tool_action)
        v.pageChanged.connect(self.on_page_changed)
        v.zoomChanged.connect(self.on_zoom_changed)
        v.menuWanted.connect(self.page_menu)
        v.itemsChanged.connect(self.update_arrange)
        v.selectionChanged.connect(lambda: self._look_timer.start(150))
        return t

    def _add_tab(self, t: DocTab) -> None:
        self.tabs.append(t)
        self.center.addWidget(t.viewer)
        i = self.tab_bar.addTab(icon("pdf", ACCENT), t.title)
        b = small_button("close", "닫기 (Ctrl+W)", lambda: self.close_tab(t), 13)
        self.tab_bar.setTabButton(i, QTabBar.ButtonPosition.RightSide, b)
        self.tab_bar.setCurrentIndex(i)

    def adopt_document(self, doc: pymupdf.Document, name: str, clean: bool = False) -> None:
        """Show a document made by one of the tools in a tab of its own."""
        t = self._new_tab(name)
        t.pdf.adopt(doc)
        t.pdf.modified = not clean
        self._add_tab(t)

    def _show_tab(self, i: int) -> None:
        if not self.finish_text():
            self.drop_text()
        if self.thumbs.grid:
            self._grid_off()
        self.tab = self.tabs[i - 1] if 0 < i <= len(self.tabs) else self.no_tab
        has = self.tab is not self.no_tab
        self.center.setCurrentWidget(self.viewer if has else self.home)
        self.a_two.setChecked(self.viewer.columns == 2)
        self._sync_tool_options()
        if has and not self.viewer.pages:
            self.reload_all(0)
        else:
            self._search_key = None
            self.search_info.setText("")
            self.rebuild_thumbs()
            self.fill_side()
            self.update_ui()
        if has:
            if not self.tab.fitted:
                self.tab.fitted = True
                QTimer.singleShot(0, self.viewer.fit_width)
            self.on_page_changed(self.viewer.current_page())
            self.on_zoom_changed(self.viewer.zoom_pct)
            self.viewer.setFocus()

    def close_tab(self, t: DocTab) -> bool:
        if not self.finish_text():
            return False
        i = self.tabs.index(t) + 1
        if t is not self.tab and t.pdf.modified:
            self.tab_bar.setCurrentIndex(i)
        if not self.maybe_save(t):
            return False
        self.ai.closing(t)
        self.tabs.remove(t)
        self.tab_bar.removeTab(i)  # shows a neighbour
        if self.tab is t:
            self._show_tab(self.tab_bar.currentIndex())
        self.center.removeWidget(t.viewer)
        t.viewer.pages = []
        t.viewer.deleteLater()
        if self.keeper:
            self.keeper.forget(t.pdf)
        t.pdf.close()
        return True

    def open_tools(self, key: str):
        self.left_open = True
        self.left.setVisible(self.tab is not self.no_tab)
        self.left.open(key)
        self._sync_modes()

    def toggle_left(self):
        self.left_open = not self.left_open
        self.left.setVisible(self.left_open and self.tab is not self.no_tab)
        self._sync_modes()

    def _go_home(self):
        self.tab_bar.setCurrentIndex(0)
        self._sync_modes()

    def _spine_clicked(self, key: str):
        """Opens a group of tools; the open one is folded away."""
        if self.left_open and self.left.current == key:
            self.toggle_left()
        else:
            self.open_tools(key)

    def _tools_opened(self, key: str):
        self._sync_modes()
        if key == "organize":
            self.show_grid(True)
        elif self.thumbs.grid:
            self.show_grid(False)
        if key == "comment":
            self.open_side("comments")

    def _sync_modes(self):
        self.fold.setVisible(self.left.isVisibleTo(self))
        self.spine.show_state(self.tab is not self.no_tab, self.left.current if self.left_open else None)

    def open_side(self, key: str | None):
        if key == "pages" and self.thumbs.grid:
            self.show_grid(False)
        self.side_key = key
        self.settings.setValue("side", key or "")
        self.fill_side()
        self.update_ui()

    def fill_side(self):
        """Bring the open side panel up to date."""
        if self.side_key == "comments":
            self.comments.fill(self.pdf)
        elif self.side_key == "bookmarks":
            self.bookmark_tree.fill(marks.bookmarks(self.pdf))
        elif self.side_key == "ai":
            self.ai.fill()

    def show_grid(self, on: bool):
        """Pages as a grid over the whole middle, for sorting."""
        if on == self.thumbs.grid or self.tab is self.no_tab:
            return
        if not on:
            page = self.selected_pages()[0]
            self._grid_off()
            self.center.setCurrentWidget(self.viewer)
            QTimer.singleShot(0, lambda: self.viewer.go_to_page(page))
        else:
            page = self.viewer.current_page()
            self.grid_slot.addWidget(self.thumbs)
            self.thumbs.show()
            self.thumbs.set_grid(True)
            self.center.setCurrentWidget(self.grid_page)
            self._thumb_timer.start(10)
            self._reselect([page])
        self.update_ui()

    def _grid_off(self):
        self.thumbs.set_grid(False)
        self.panels["pages"].lay.addWidget(self.thumbs, 1)
        self.thumbs.show()
        if self.left.current == "organize":
            self.left.open("")

    def toggle_full(self):
        full = not self.isFullScreen()
        for w in (self.top_row, self.statusBar()):
            w.setVisible(not full)
        self.showFullScreen() if full else self.showNormal()
        self.update_ui()
        if full:
            self.quick.raise_()

    def _escape(self):
        if self.isFullScreen():
            self.toggle_full()
        elif self.thumbs.grid:
            self.show_grid(False)
        elif self.viewer.chosen_items()[1]:
            self.viewer.pick_image(None)
        else:
            self.set_tool("select")

    def _toggle_two(self):
        two = self.viewer.columns == 1
        self.viewer.set_columns(2 if two else 1)
        self.a_two.setChecked(two)
        QTimer.singleShot(0, self.viewer.fit_width)

    def _step_page(self, step: int):
        self.viewer.go_to_page(self.viewer.current_page() + step * self.viewer.columns)

    def select_all(self):
        if self.thumbs.grid or self.thumbs.hasFocus():
            self.thumbs.selectAll()
        else:
            self.set_tool("select")
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                self.viewer.select_all()
            finally:
                QApplication.restoreOverrideCursor()

    # ---------------------------------------------------------------- page pictures
    def rebuild_thumbs(self):
        self.thumbs.blockSignals(True)
        self.thumbs.clear()
        for pno in range(self.pdf.page_count):
            w, h = self.pdf.display_size(pno)
            it = QListWidgetItem()
            it.setData(Thumbs.SHAPE, h / w)
            self.thumbs.addItem(it)
        self.thumbs.blockSignals(False)
        self._thumb_timer.start(10)

    def _thumb_clicked(self, it):
        if not self.thumbs.grid:
            self.viewer.go_to_page(self.thumbs.row(it))

    def _thumb_opened(self, it):
        if self.thumbs.grid:
            self._reselect([self.thumbs.row(it)])
            self.show_grid(False)

    def _render_thumb_batch(self):
        """Draw the pictures in view that are missing, a few at a time."""
        until = time.monotonic() + 0.03
        view = self.thumbs.viewport().rect()
        for pno in range(self.thumbs.count()) if self.thumbs.isVisible() else ():
            area = self.thumbs.visualItemRect(self.thumbs.item(pno))
            if area.top() > view.bottom() + view.height():
                break
            if area.bottom() >= view.top() - 50 and self.thumbs.item(pno).data(Qt.ItemDataRole.UserRole) is None:
                self.update_thumb(pno)
                if time.monotonic() > until:
                    return
        self._thumb_timer.stop()

    def update_thumb(self, pno: int):
        if pno >= self.thumbs.count() or self.pdf.doc is None:
            return
        dw, dh = self.pdf.display_size(pno)
        z = min(340 / dw, 440 / dh) * 0.75
        img = pixmap_to_qimage(self.pdf.render(pno, z))
        self.thumbs.item(pno).setData(Qt.ItemDataRole.UserRole, QPixmap.fromImage(img))

    def selected_pages(self) -> list[int]:
        rows = sorted(self.thumbs.row(i) for i in self.thumbs.selectedItems())
        if rows and (self.thumbs.grid or self.side_key == "pages"):
            return rows
        return [self.viewer.current_page()]

    def _thumb_moved(self, _parent, start, end, _dest, row):
        if start != end:  # multi move: just rebuild from the document
            self.reload_all()
            return
        new = row if row < start else row - 1
        try:
            self.pdf.move_page(start, new)
        except Exception as ex:
            self.error(ex)
        QTimer.singleShot(0, lambda: self.reload_all(new))

    def _thumb_menu(self, pos):
        if self.pdf.doc is None:
            return
        m = QMenu(self)
        for a in (self.a_rot_r, self.a_rot_l, None, self.a_up, self.a_down, None, self.a_blank, self.a_insert_pdf,
                  self.a_dup, self.a_extract, None, self.a_del_page):
            m.addSeparator() if a is None else m.addAction(a)
        m.exec(self.thumbs.mapToGlobal(pos))

    # ---------------------------------------------------------------- state
    def update_ui(self):
        has = self.tab is not self.no_tab
        for a in self.doc_actions:
            a.setEnabled(has)
        self.a_undo.setEnabled(has and self.pdf.can_undo())
        self.a_redo.setEnabled(has and self.pdf.can_redo())
        grid, full = self.thumbs.grid, self.isFullScreen()
        self.spine.setVisible(not full)
        self.commands.setVisible(has)
        self.left.setVisible(has and self.left_open and not full)
        self.rail.setVisible(has and not full)
        self.side.setVisible(has and self.side_key is not None and not full and not (grid and self.side_key == "pages"))
        if self.side_key:
            self.side.setFixedWidth(AI_WIDTH if self.side_key == "ai" else 232)
            self.side.setCurrentWidget(self.panels[self.side_key])
        for key, b in self.rail_buttons.items():
            b.setChecked(key == self.side_key)
        self.quick.setVisible(has and not grid)
        self.fold.raise_()
        self.quick.raise_()
        self.update_arrange()
        self._sync_modes()
        for i, t in enumerate(self.tabs, 1):
            self.tab_bar.setTabText(i, t.title + (" *" if t.pdf.modified else ""))
            self.tab_bar.setTabToolTip(i, str(t.pdf.path or t.title))
        self.setWindowTitle(f"{self.tab.title}{' *' if self.pdf.modified else ''} - {APP_NAME}" if has else APP_NAME)
        self.page_total.setText(f"/ {self.pdf.page_count}")

    def on_page_changed(self, pno):
        if self.sender() not in (None, self.viewer) and isinstance(self.sender(), Viewer):
            return
        self.page_edit.setText(str(pno + 1))
        if 0 <= pno < self.thumbs.count() and not self.thumbs.grid:
            self.thumbs.blockSignals(True)
            if len(self.thumbs.selectedItems()) <= 1:
                self.thumbs.setCurrentRow(pno)
            self.thumbs.scrollToItem(self.thumbs.item(pno))
            self.thumbs.blockSignals(False)
            self.thumbs.viewport().update()

    def on_zoom_changed(self, pct):
        self.zoom_box.setText(f"{pct}%")

    def _goto_typed_page(self):
        try:
            self.viewer.go_to_page(int(self.page_edit.text()) - 1)
        except ValueError:
            pass

    def after_edit(self, pno: int | None = None):
        """Refresh the view after the document changed."""
        if pno is None:
            self.reload_all()
            return
        self.viewer.refresh_page(pno)
        self.update_thumb(pno)
        self._clear_search()
        self.fill_side()
        self.update_ui()

    def reload_all(self, keep_page: int | None = None):
        self.drop_text()  # the page under it goes
        chosen = self.selected_pages() if self.thumbs.grid else []
        self.viewer.rebuild(keep_page)
        self.rebuild_thumbs()
        self._clear_search()
        self.fill_side()
        self.update_ui()
        if chosen:
            self._reselect(chosen if keep_page is None else [keep_page])

    def error(self, ex):
        QMessageBox.warning(self, APP_NAME, str(ex) or ex.__class__.__name__)

    # ---------------------------------------------------------------- tools
    def set_tool(self, key: str):
        self.current_tool = key
        self.tool_actions[key].setChecked(True)
        if self.center.currentWidget() is self.grid_page:
            self.show_grid(False)
        self._sync_tool_options()
        self.statusBar().showMessage(TOOL_INFO[key][2])

    def _sync_tool_options(self):
        key = self.current_tool
        color = self.tool_colors.get(key)
        size = self.tool_sizes.get(key)
        self.color_btn.setVisible(color is not None)
        self.size_spin.setVisible(size is not None)
        if color is not None:
            self.color_btn.setColor(color)
        if size is not None:
            self.size_spin.setToolTip(TOOL_INFO[key][5])
            self.size_spin.blockSignals(True)
            self.size_spin.setValue(size)
            self.size_spin.blockSignals(False)
        self.quick.refit()
        self.viewer.set_tool(key, color, size)
        self.update_arrange()

    def _color_changed(self, c):
        if self.current_tool in self.tool_colors:
            self.tool_colors[self.current_tool] = c
            if self.typing and self.typing.adding:
                self.typing.set_style(color=qcolor_to_rgb(c))
            self.viewer.set_tool(self.current_tool, c, None)

    def _size_changed(self, v):
        if self.current_tool in self.tool_sizes:
            self.tool_sizes[self.current_tool] = v
            if self.typing and self.typing.adding:
                self.typing.set_style(size=v)
            self.viewer.set_tool(self.current_tool, None, v)

    def restyle_selection(self):
        """Change the look of the text selected with the mouse, whole lines or parts."""
        self.restyle_spans({p: self.pdf.spans_in(p, [pymupdf.Rect(r) for r in rects])
                            for p, rects in self.viewer.selected_rects().items()})

    def restyle_spans(self, parts: dict):
        """Change the look of spans, given by page."""
        pdf = self.pdf
        parts = {p: spans for p, spans in parts.items() if spans}
        if not parts:
            self.statusBar().showMessage("모양을 바꿀 글자를 먼저 끌어서 고르세요.", 6000)
            return
        pno, spans = next(iter(parts.items()))
        first, page_pdf = spans[0], pdf.page_copy(pno)
        zoom = max(1.0, min(4.0, 24 / first.size)) * self.devicePixelRatioF()

        def style(family, bold, italic, look):
            return {**dlg.changed(), "family": family, "bold": bold, "italic": italic, "look": look}

        def preview(_text, _size, _color, family, bold, italic, look):
            if not ready:  # the dialog is still being built
                return QPixmap(), ""
            return self._to_pixmap(*pdf.preview_restyle(page_pdf, spans[:40], zoom,
                                                        **style(family, bold, italic, look)))

        ready = False
        text = "\n".join(s.text for q in parts.values() for s in q)
        dlg = TextDialog(self, "선택한 글자 모양 바꾸기", text, first.size, rgb_to_qcolor(first.color),
                         bold=first.is_bold, italic=first.is_italic, preview=preview, auto_font="원래 글꼴 그대로",
                         slant=first.slant, opacity=1.0 if first.is_hidden else first.opacity, fixed_text=True)
        ready = True
        dlg._show_preview()
        if not dlg.exec():
            return
        QApplication.setOverrideCursor(QCursor(Qt.CursorShape.WaitCursor))
        try:
            with pdf.one_step():
                notes = [pdf.restyle(p, q, **style(*dlg.font_choice(), dlg.look())) for p, q in parts.items()]
        except Exception as ex:  # noqa: BLE001 - shown to the user
            self.error(ex)
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.viewer.clear_selection()
        for p in parts:
            self.after_edit(p)
        self.statusBar().showMessage(f"글자 모양을 바꿨습니다 — {notes[0]}  (되돌리기: Ctrl+Z)", 10000)

    def _chosen_text(self) -> dict:
        """Text chosen as boxes with the edit tool or marked with the mouse, by page."""
        v = self.viewer
        if self.pdf.doc is None:
            return {}
        pno, chosen = v.chosen_items()
        numbers = [i.index for i in chosen if i.kind == "text"]
        if numbers:
            return {pno: [v.page_boxes(pno)[i][0] for i in numbers]}
        found = {p: self.pdf.spans_in(p, [pymupdf.Rect(r) for r in rects]) for p, rects in v.selected_rects().items()}
        return {p: spans for p, spans in found.items() if spans}

    def _fill_look(self):
        """The card in the folio follows the chosen text."""
        self.left.look.send()  # what was set last still belongs to the text chosen before
        chosen = self._chosen_text()
        if self._live_look() and chosen and self._spots(chosen) == self._live["spots"]:
            return  # still being changed
        self._live, self._look_parts, self._look_of = None, chosen, (self.pdf, self.pdf.revision)
        self.left.look.show_spans([s for spans in chosen.values() for s in spans])

    @staticmethod
    def _spots(parts: dict) -> set:
        return {(p, s.text, round(s.origin.x), round(s.origin.y)) for p, spans in parts.items() for s in spans}

    def _live_look(self) -> bool:
        """Whether the last change of the document was the one of the card."""
        return self._live is not None and self._live["pdf"] is self.pdf and self._live["revision"] == self.pdf.revision

    def _found_again(self, parts: dict) -> dict:
        """The pieces of text of ``parts`` as they are after a change of their look."""
        out = {}
        for p, spans in parts.items():
            there = self.pdf.spans(p)
            for s in spans:
                near = min((q for q in there if q.text.strip() == s.text.strip()),
                           key=lambda q: abs(q.origin - s.origin), default=None)
                if near is not None and abs(near.origin - s.origin) < max(s.bbox.width, s.bbox.height) + s.size:
                    out.setdefault(p, []).append(near)
        return out

    def _look_dialog(self):
        self.left.look.send()
        self.restyle_spans(self._found_again(self._live["parts"]) if self._live_look() else self._look_parts)

    def _apply_look(self, change: dict):
        """Show the look of the card on the page. Each change starts from the text as it was
        when it was chosen, so that all of them together are one step to undo."""
        v, pdf = self.viewer, self.pdf
        live = self._live if self._live_look() else None
        if live is None:
            parts = self._look_parts
            if not parts or not change or self._look_of != (pdf, pdf.revision):
                return
            live = {"pdf": pdf, "parts": parts, "spots": self._spots(parts), "modified": pdf.modified, "done": False}
        # the same boxes stay chosen, also when others were chosen since; their numbers may change
        pno, boxes = v.chosen_items()
        others, held = [i.key for i in boxes if i.kind != "text"], self._spots(self._chosen_text())
        same = held == live["spots"]
        parts, problem, notes = live["parts"], None, []
        QApplication.setOverrideCursor(QCursor(Qt.CursorShape.WaitCursor))
        try:
            if live["done"]:
                pdf.take_back(live["modified"])
                live["done"] = False
            if change:
                with pdf.one_step():
                    notes = [pdf.restyle(p, spans, **change) for p, spans in parts.items()]
                live["done"] = True
        except Exception as ex:  # noqa: BLE001 - shown to the user
            problem = ex
        finally:
            QApplication.restoreOverrideCursor()
        if same:
            v.clear_selection()
        for p in parts:
            self.after_edit(p)
        now = self._found_again(parts)
        if boxes:
            spots = self._spots(now) if same else held
            v.choose(pno, [("text", i) for i, (s, _) in enumerate(v.page_boxes(pno))
                           if self._spots({pno: [s]}) <= spots] + others)
            now = self._chosen_text() if same else now
        live["spots"], live["revision"] = self._spots(now), pdf.revision
        self._live = live
        self._look_timer.stop()
        if problem is not None:
            self._live = None
            self.error(problem)
            self._fill_look()
            return
        self.statusBar().showMessage(f"글자 모양을 바꿨습니다 — {notes[0]}  (되돌리기: Ctrl+Z)" if change
                                     else "글자 모양을 원래대로 되돌렸습니다.", 10000)

    # ---------------------------------------------------------------- text corrected on the page
    def edit_text(self, pno: int, span, point=None) -> None:
        """Open a field over the text; ``point`` (on the page) is where typing starts."""
        if not self.finish_text():
            return
        self.viewer.set_hover(None)
        self._type_in(PageText(self, self.viewer, pno, span, point), "본문에서 바로 고치세요")

    def add_text_at(self, pno: int, point) -> None:
        """Open an empty field at ``point`` (on the page) for new text."""
        if self.finish_text():
            self._type_in(NewText(self, self.viewer, pno, point, self.tool_sizes["text"],
                                  qcolor_to_rgb(self.tool_colors["text"]), self.text_font), "글자를 바로 입력하세요")

    def keep_text_style(self, size: float, color, font: tuple) -> None:
        """Offered again for the next text."""
        self.text_font = font
        self.tool_sizes["text"] = max(1, round(size))
        self.tool_colors["text"] = rgb_to_qcolor(color)
        self._sync_tool_options()

    def _type_in(self, typing: PageText, what: str) -> None:
        self.typing = typing
        self.typing.finishWanted.connect(self.finish_text)
        self.typing.dropWanted.connect(self.drop_text)
        self.statusBar().showMessage(f"{what} · 완료: Ctrl+Enter 또는 다른 곳 클릭 · 취소: Esc")

    def finish_text(self) -> bool:
        """Put the text being corrected into the page. False: it could not be done and stays open."""
        self.left.look.send()  # a look just set counts too
        t = self.typing
        if t is None:
            return True
        self.typing = None  # what follows may ask again
        QApplication.setOverrideCursor(QCursor(Qt.CursorShape.WaitCursor))
        problem = note = None
        try:
            note = t.apply()
        except Exception as ex:  # noqa: BLE001 - shown to the user
            problem = ex
        finally:
            QApplication.restoreOverrideCursor()
        if problem is not None:
            self.typing = t
            self.error(problem)
            t.field.setFocus()
            return False
        t.close()
        self.viewer.setFocus()
        if note is None:
            self.statusBar().clearMessage()
        else:
            self.after_edit(t.pno)
            self.statusBar().showMessage(f"{t.told} — {note}  (되돌리기: Ctrl+Z)", 10000)
        return True

    def drop_text(self) -> None:
        """Leave the page as it was."""
        t, self.typing = self.typing, None
        if t is not None:
            t.close()
            self.viewer.setFocus()
            self.statusBar().clearMessage()

    def _to_pixmap(self, px, note):
        img = QImage(px.samples, px.width, px.height, px.stride, QImage.Format.Format_RGB888)
        out = QPixmap.fromImage(img.copy())
        out.setDevicePixelRatio(self.devicePixelRatioF())
        return out, note

    def on_tool_action(self, tool: str, pno: int, data: dict):
        pdf = self.pdf
        color = qcolor_to_rgb(self.tool_colors[tool]) if tool in self.tool_colors else None
        size = self.tool_sizes.get(tool)
        try:
            if "rect" in data:
                prect = pdf.display_rect_to_page(pno, pymupdf.Rect(data["rect"]))
            if "texts" in data:  # text marked character by character
                marks.add_text_marks(pdf, data["texts"], tool, color)
                for p in data["texts"]:
                    self.after_edit(p)
                return
            if tool == "text":
                self.add_text_at(pno, pdf.display_to_page(pno, *data["point"]))
                return
            elif tool == "arrange":
                moved = data["tables"]
                self.move_items(pno, data["moves"], "표를 옮겼습니다. 글자만 옮기려면 Alt를 누르고 끄세요" if moved else "옮겼습니다",
                                moved, data["keep"])
                return
            elif tool == "resize":
                self.resize_table(pno, data["plan"], data["by"])
                return
            elif tool == "edit" and "move" in data:
                a, b = pdf.display_to_page(pno, 0, 0), pdf.display_to_page(pno, *data["move"])
                QApplication.setOverrideCursor(QCursor(Qt.CursorShape.WaitCursor))
                try:
                    note = pdf.move_text(pno, data["spans"], b.x - a.x, b.y - a.y)
                finally:
                    QApplication.restoreOverrideCursor()
                self.after_edit(pno)
                self.statusBar().showMessage("글자를 옮겼습니다" + (f" — {note}" if note else "")
                                             + "  (되돌리기: Ctrl+Z)", 8000)
                return
            elif tool == "edit":
                span = data.get("span") or pdf.span_at(pno, pdf.display_to_page(pno, *data["point"]))
                if span is None and pdf.is_scanned(pno):
                    QMessageBox.information(
                        self, "글자 수정",
                        "이 페이지는 스캔한 그림이라 고칠 수 있는 글자가 없습니다.\n\n"
                        "‘흰색 덮기’로 가린 뒤 ‘글자 추가’로 새로 써 넣을 수 있습니다.")
                    return
                if span is None:
                    self.statusBar().showMessage("그 자리에서 고칠 글자를 찾지 못했습니다. 글자 위를 정확히 클릭하세요.", 5000)
                    return
                point = data.get("point")
                self.edit_text(pno, span, point and pdf.display_to_page(pno, *point))
                return
            elif tool == "form":
                f = data["field"]
                w = self.viewer.pages[pno]
                at = w.mapToGlobal(self.viewer._shown(f.shown).bottomLeft().toPoint())
                if not self.fill_form(pno, f, at):
                    return
            elif tool == "follow":
                self.follow(data["target"])
                return
            elif tool == "annot_move":
                marks.place_mark(pdf, pno, data["xref"], pymupdf.Rect(data["shown"]))
            elif tool == "picture_edit":
                self.edit_picture()
                return
            elif tool == "picture_move":
                self.drop_picture(pno, data)
                self.statusBar().showMessage("그림을 옮겼습니다  (되돌리기: Ctrl+Z, 지우기: Delete)", 8000)
            elif tool == "annot_edit":
                m = next((m for m in marks.marks(pdf, pno) if m.xref == data["xref"]), None)
                if m:
                    self.edit_comment(m)
                return
            elif tool in ("stamp", "sign", "check", "cross", "dot"):
                if not self.put_stamp_tool(tool, pno, data["point"]):
                    return
            elif tool == "date":
                self.put_date(pno, pdf.display_to_page(pno, *data["point"]))
            elif tool == "link":
                target, ok = QInputDialog.getText(self, "링크", "웹 주소 또는 이동할 쪽 번호:")
                if not ok or not target.strip():
                    return
                marks.add_link(pdf, pno, prect, target)
                self.statusBar().showMessage("링크를 넣었습니다. ‘선택’ 도구로 누르면 열립니다.", 6000)
            elif tool in ("field_text", "field_check"):
                marks.add_field(pdf, pno, prect, "text" if tool == "field_text" else "check")
            elif tool == "redact":
                pdf.checkpoint()
                pagetools.redact_rect(pdf.doc, pno, prect)
                self.statusBar().showMessage("완전히 지우고 검게 칠했습니다. (저장 전에는 Ctrl+Z로 되돌리기)", 8000)
            elif tool == "crop":
                self.set_tool("select")
                self.crop_to(pno, data["rect"])
                return
            elif tool == "note":
                pt = pdf.display_to_page(pno, *data["point"])
                text, ok = QInputDialog.getMultiLineText(self, "메모", "메모 내용:")
                if ok and text.strip():
                    pdf.add_note(pno, pt, text)
            elif tool == "delannot":
                pt = pdf.display_to_page(pno, *data["point"])
                if not pdf.delete_annot_at(pno, pt):
                    self.statusBar().showMessage("그 자리에 지울 표시(형광펜·도형·메모)가 없습니다.", 5000)
                    return
            elif tool in ("highlight", "underline", "strikeout"):
                pdf.add_markup(pno, prect, tool, color)
            elif tool == "rect":
                pdf.add_rect(pno, prect, color, size)
            elif tool == "ellipse":
                pdf.add_ellipse(pno, prect, color, size)
            elif tool == "arrow":
                p1 = pdf.display_to_page(pno, *data["start"])
                p2 = pdf.display_to_page(pno, *data["end"])
                pdf.add_line(pno, p1, p2, color, size, arrow=True)
            elif tool == "ink":
                pts = [pdf.display_to_page(pno, x, y) for x, y in data["points"]]
                pdf.add_ink(pno, pts, color, size)
            elif tool == "whiteout":
                pdf.whiteout(pno, prect)
            elif tool == "erase":
                if QMessageBox.question(self, APP_NAME, "선택한 영역 안의 글자·그림을 완전히 삭제할까요?\n(실행 취소로 되돌릴 수 있습니다)") \
                        != QMessageBox.StandardButton.Yes:
                    return
                pdf.erase_area(pno, prect)
            elif tool == "image":
                path, _ = QFileDialog.getOpenFileName(self, "넣을 그림 고르기", self._last_dir(), IMAGE_FILTER)
                if not path:
                    return
                self._remember_dir(path)
                if data["tiny"]:
                    x, y = data["start"]
                    prect = pdf.display_rect_to_page(pno, pymupdf.Rect(x, y, x + 150, y + 150))
                pdf.insert_image(pno, prect, path)
            else:
                return
        except Exception as ex:
            self.error(ex)
            return
        self.after_edit(pno)

    # ---------------------------------------------------------------- file ops
    def _last_dir(self):
        return self.settings.value("lastDir", str(Path.home() / "Documents"))

    def _remember_dir(self, path):
        self.settings.setValue("lastDir", str(Path(path).parent))

    def maybe_save(self, t: DocTab | None = None) -> bool:
        t = t or self.tab
        if t.pdf.doc is None or not t.pdf.modified:
            return True
        r = QMessageBox.question(self, APP_NAME, f"'{t.title}'의 바뀐 내용을 저장할까요?",
                                 QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                                 | QMessageBox.StandardButton.Cancel)
        if r == QMessageBox.StandardButton.Save:
            return self.save()
        return r == QMessageBox.StandardButton.Discard

    def new_file(self):
        t = self._new_tab()
        t.pdf.new_blank()
        self._add_tab(t)

    def open_dialog(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "열기", self._last_dir(), OPEN_FILTER)
        for path in paths:
            self.open_file(path)

    def open_file(self, path: str):
        if path.lower().endswith(HANGUL_TYPES):
            self.open_hangul(path)
            return
        for i, t in enumerate(self.tabs, 1):
            if t.pdf.path and t.pdf.path.resolve() == Path(path).resolve():
                self.tab_bar.setCurrentIndex(i)
                return
        t = self._new_tab()
        try:
            password = None
            if PdfDocument.needs_password(path):
                password, ok = QInputDialog.getText(self, "비밀번호", f"{Path(path).name}\n비밀번호를 입력하세요:",
                                                    QLineEdit.EchoMode.Password)
                if not ok:
                    return
            t.pdf.open(path, password)
        except Exception as ex:
            self.error(ex)
            return
        self._remember_dir(path)
        self._add_recent(path)
        self._add_tab(t)
        note = " · ".join(n for n, on in (("전자서명된 문서: 고쳐서 저장하면 서명이 깨집니다", t.pdf.signed),
                                          ("편집 제한이 걸린 문서: 저장해도 제한은 그대로 남습니다", t.pdf.locked)) if on)
        self.statusBar().showMessage(note or f"열었습니다: {path}", 15000 if note else 5000)

    def save(self) -> bool:
        if self.pdf.doc is None or not self.finish_text():
            return False
        if self.pdf.path is None:
            return self.save_as()
        risks = []
        if self.pdf.changed_outside():
            risks.append("이 파일을 연 뒤에 다른 프로그램이 내용을 바꿨습니다. 덮어쓰면 그쪽에서 바꾼 내용이 사라집니다.")
        if self.pdf.signed:
            risks.append(SIGNED)
        if risks:
            answer = self.ask("\n\n".join(risks), ["다른 이름으로 저장", "그대로 덮어쓰기", "취소"])
            if answer == 0:
                return self.save_as(told=True)
            if answer != 1:
                return False
        try:
            self.pdf.save()
        except Exception as ex:
            self.error(ex)
            return False
        if self.keeper:
            self.keeper.forget(self.pdf)
        self.update_ui()
        self.statusBar().showMessage(f"저장했습니다: {self.pdf.path}", 5000)
        return True

    def ask(self, text: str, answers: list[str]) -> int:
        """Number of the button pressed; the last one also stands for closing the window."""
        box = QMessageBox(QMessageBox.Icon.Warning, APP_NAME, text, parent=self)
        buttons = [box.addButton(a, QMessageBox.ButtonRole.RejectRole if i == len(answers) - 1
                                 else QMessageBox.ButtonRole.ActionRole) for i, a in enumerate(answers)]
        box.setDefaultButton(buttons[0])
        box.setEscapeButton(buttons[-1])
        box.exec()
        return next((i for i, b in enumerate(buttons) if b is box.clickedButton()), len(answers) - 1)

    def save_as(self, told: bool = False) -> bool:
        if self.pdf.doc is None or not self.finish_text():
            return False
        if self.pdf.signed and not told and self.ask(SIGNED, ["계속", "취소"]) != 0:
            return False
        start = str(self.pdf.path) if self.pdf.path else str(Path(self._last_dir()) / f"{self.tab.title}.pdf")
        path, _ = QFileDialog.getSaveFileName(self, "다른 이름으로 저장", start, PDF_FILTER)
        if not path:
            return False
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        try:
            self.pdf.save(path)
        except Exception as ex:
            self.error(ex)
            return False
        if self.keeper:
            self.keeper.forget(self.pdf)
        self._remember_dir(path)
        self._add_recent(path)
        self.update_ui()
        self.statusBar().showMessage(f"저장했습니다: {path}", 5000)
        return True

    # ---------------------------------------------------------------- unsaved work
    def start_keeping(self, folder: Path | None = None) -> None:
        """Keep copies of unsaved work from now on, and offer what an earlier window lost."""
        try:
            self.keeper = recovery.Keeper(folder)
        except OSError:  # no place to write: work on without
            return
        self._keep_timer = QTimer(self)
        self._keep_timer.timeout.connect(self.keep_copies)
        self._keep_timer.start(recovery.EVERY * 1000)
        self._offer_lost()

    def keep_copies(self) -> None:
        if self.keeper is None or QApplication.activeModalWidget() is not None:
            return
        began = time.perf_counter()
        for t in self.tabs:
            try:
                self.keeper.keep(t.pdf, t.title)
            except Exception:  # noqa: BLE001 - e.g. disk full; the next round tries again
                continue
        # large files take a moment, so they are copied less often
        self._keep_timer.setInterval(int(1000 * max(recovery.EVERY, 60 * (time.perf_counter() - began))))

    def _offer_lost(self) -> None:
        lost = self.keeper.lost()
        if not lost:
            return
        names = "\n".join(f"• {x.name}  ({datetime.fromtimestamp(x.when):%m월 %d일 %H:%M})" for x in lost[:8])
        more = f"\n그 밖에 {len(lost) - 8}개" if len(lost) > 8 else ""
        answer = self.ask(f"저장하지 못하고 끝난 작업이 있습니다.\n\n{names}{more}", ["되살리기", "버리기", "나중에"])
        if answer == 0:
            for x in lost:
                self._restore(x)
        elif answer == 1:
            for x in lost:
                recovery.drop(x.file)

    def _restore(self, x: recovery.Lost) -> None:
        t = self._new_tab(x.name)
        try:
            password = None
            if PdfDocument.needs_password(x.file):
                password, ok = QInputDialog.getText(self, "비밀번호", f"{x.name}\n비밀번호를 입력하세요:",
                                                    QLineEdit.EchoMode.Password)
                if not ok:
                    return
            t.pdf.restore(x.file.read_bytes(), x.path, password, x.stamp)
            self._add_tab(t)
            self.keeper.keep(t.pdf, x.name)  # a copy of our own before the old one goes
            recovery.drop(x.file)
        except Exception as ex:
            self.error(ex)

    def close_file(self):
        if self.tab is not self.no_tab:
            self.close_tab(self.tab)

    def open_documents(self) -> list[dict]:
        """For the Claude app: what is open here."""
        return [{"path": str(t.pdf.path) if t.pdf.path else None, "name": t.title,
                 "page": t.viewer.current_page() + 1, "pages": t.pdf.page_count,
                 "modified": bool(t.pdf.modified), "current": t is self.tab} for t in self.tabs]

    def open_from_outside(self, files: list[str]):
        """Files opened in the Explorer while the program runs."""
        for f in files:
            if f.lower().endswith(OPEN_TYPES):
                self.open_file(f)
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.raise_()
        self.activateWindow()

    def _recent(self) -> list[str]:
        items = self.settings.value("recent", []) or []
        return [items] if isinstance(items, str) else list(items)  # a list of one comes back as text

    def _forget_recent(self, path):
        self.settings.setValue("recent", [p for p in self._recent() if Path(p) != Path(path)])
        self._refresh_recent()

    def clear_recent(self):
        if QMessageBox.question(self, "최근 파일", "최근 파일 목록을 모두 지울까요?\n"
                                "목록만 비우고 파일은 그대로 둡니다.") == QMessageBox.StandardButton.Yes:
            self.settings.setValue("recent", [])
            self._refresh_recent()

    def _add_recent(self, path):
        items = [p for p in self._recent() if p != str(path)]
        items.insert(0, str(path))
        self.settings.setValue("recent", items[:10])
        self._refresh_recent()

    def _refresh_recent(self):
        self.recent_menu.clear()
        items = self._recent()
        for p in items:
            a = self.recent_menu.addAction(p)
            a.triggered.connect(lambda _=False, p=p: self.open_file(p))
        self.recent_menu.addSeparator()
        self.recent_menu.addAction("목록 지우기...", self.clear_recent)
        self.recent_menu.setEnabled(bool(items))
        self.home.set_recent(items)

    def merge_pdf(self):
        self._insert_pdf(self.pdf.page_count)

    def insert_pdf_here(self):
        self._insert_pdf(self.selected_pages()[-1] + 1)

    def _insert_pdf(self, at):
        paths, _ = QFileDialog.getOpenFileNames(self, "붙일 PDF 고르기", self._last_dir(), PDF_FILTER)
        if not paths:
            return
        total = 0
        for p in paths:
            try:
                pw = None
                if PdfDocument.needs_password(p):
                    pw, ok = QInputDialog.getText(self, "비밀번호", f"{Path(p).name} 비밀번호:", QLineEdit.EchoMode.Password)
                    if not ok:
                        continue
                n = self.pdf.insert_pdf(p, at, pw)
                at += n
                total += n
            except Exception as ex:
                self.error(ex)
        self.reload_all()
        self.statusBar().showMessage(f"{total}쪽을 붙였습니다.", 5000)

    def insert_image_page(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "그림 고르기", self._last_dir(), IMAGE_FILTER)
        at = self.selected_pages()[-1] + 1
        for p in paths:
            try:
                self.pdf.insert_image_page(p, at)
                at += 1
            except Exception as ex:
                self.error(ex)
        if paths:
            self.reload_all(at - 1)

    def extract_pages(self):
        pages = self.selected_pages()
        stem = self.pdf.path.stem if self.pdf.path else "문서"
        label = f"{pages[0] + 1}" if len(pages) == 1 else f"{pages[0] + 1}-{pages[-1] + 1}"
        start = str(Path(self._last_dir()) / f"{stem}_{label}쪽.pdf")
        path, _ = QFileDialog.getSaveFileName(self, f"{len(pages)}쪽을 새 PDF로 저장", start, PDF_FILTER)
        if not path:
            return
        try:
            self.pdf.extract_pages(pages, path)
            self.statusBar().showMessage(f"{len(pages)}쪽을 저장했습니다: {path}", 5000)
        except Exception as ex:
            self.error(ex)

    def print_doc(self):
        if self.pdf.doc is None:
            return
        chosen = self.selected_pages()
        dlg = PrintDialog(self, self.pdf, self.viewer.current_page(), chosen, self.settings.value("printer", ""))
        if not dlg.run():
            return
        self.settings.setValue("printer", dlg.printer.name)
        pages = dlg.pages()
        wait = QProgressDialog("인쇄하는 중입니다...", "취소", 0, 0, self)
        wait.setWindowTitle("인쇄")
        wait.setWindowModality(Qt.WindowModality.WindowModal)
        wait.setMinimumDuration(500)

        def progress(done, total):
            wait.setMaximum(total)
            wait.setLabelText(f"프린터로 보내는 중입니다... {done + 1} / {total}쪽")
            wait.setValue(done)
            QApplication.processEvents()
            return not wait.wasCanceled()
        try:
            sent = printing.print_pages(self.pdf, pages, dlg.printer, self.tab.title, progress=progress,
                                        **dlg.options())
        except Exception as ex:
            self.error(ex)
            return
        finally:
            wait.close()
        self.statusBar().showMessage(f"{dlg.printer.name}(으)로 {len(pages)}쪽을 보냈습니다." if sent
                                     else "인쇄를 취소했습니다.", 5000)

    # ---------------------------------------------------------------- edit ops
    def undo(self):
        if self.pdf.undo():
            self.reload_all()

    def redo(self):
        if self.pdf.redo():
            self.reload_all()

    def focus_search(self):
        self.search_edit.setFocus()
        self.search_edit.selectAll()

    def _clear_search(self):
        if self.viewer.hits:
            self.viewer.set_hits([])
        self._search_key = None
        self.search_info.setText("")

    def search_next(self):
        needle = self.search_edit.text().strip()
        if not needle or self.pdf.doc is None:
            return
        if getattr(self, "_search_key", None) != needle:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                hits = self.pdf.search(needle)
            finally:
                QApplication.restoreOverrideCursor()
            self._search_key = needle
            if not hits:
                self.viewer.set_hits([])
                self.search_info.setText("  없음 ")
                return
            cur = self.viewer.current_page()
            start = next((i for i, (p, _) in enumerate(hits) if p >= cur), 0)
            self.viewer.set_hits(hits, start)
        else:
            hits = self.viewer.hits
            self.viewer.show_hit((self.viewer.hit_index + 1) % len(hits))
        self.search_info.setText(f"  {self.viewer.hit_index + 1}/{len(self.viewer.hits)} ")

    def replace_dialog(self):
        dlg = ReplaceDialog(self, self.search_edit.text())
        if not dlg.exec() or not dlg.find.text():
            return
        try:
            n = self.pdf.replace_all(dlg.find.text(), dlg.repl.text())
        except Exception as ex:
            self.error(ex)
            return
        if n:
            self.reload_all()
        QMessageBox.information(self, APP_NAME, f"{n}곳을 바꿨습니다." if n else "찾는 글자가 없습니다.")

    # ---------------------------------------------------------------- page ops
    def rotate_pages(self, deg):
        pages = self.selected_pages()
        try:
            self.pdf.checkpoint()
            for p in pages:
                page = self.pdf.page(p)
                page.set_rotation((page.rotation + deg) % 360)
        except Exception as ex:
            self.error(ex)
        self.reload_all()
        self._reselect(pages)

    def delete_pages(self):
        pages = self.selected_pages()
        if QMessageBox.question(self, APP_NAME, f"{len(pages)}쪽을 삭제할까요?") != QMessageBox.StandardButton.Yes:
            return
        try:
            self.pdf.delete_pages(pages)
        except Exception as ex:
            self.error(ex)
            return
        self.reload_all(min(pages[0], self.pdf.page_count - 1))

    def insert_blank(self):
        try:
            n = self.pdf.insert_blank(self.selected_pages()[-1])
        except Exception as ex:
            self.error(ex)
            return
        self.reload_all(n)

    def duplicate_page(self):
        try:
            n = self.pdf.duplicate_page(self.selected_pages()[-1])
        except Exception as ex:
            self.error(ex)
            return
        self.reload_all(n)

    def move_page(self, step):
        pages = self.selected_pages()
        p = pages[0]
        try:
            n = self.pdf.move_page(p, p + step)
        except Exception as ex:
            self.error(ex)
            return
        self.reload_all(n)
        self._reselect([n])

    def _reselect(self, pages):
        self.thumbs.clearSelection()
        for p in pages:
            if p < self.thumbs.count():
                self.thumbs.item(p).setSelected(True)

    # ---------------------------------------------------------------- misc
    def show_help(self):
        QMessageBox.information(self, "사용법", (
            "• 열기: Ctrl+O 또는 파일을 창에 끌어다 놓기 (여러 개를 탭으로 엽니다)\n"
            "• 왼쪽 초록 기둥: 편집, 메모, 서명, 페이지, 변환, 보호를 누르면 옆에 도구가 펼쳐지고, 다시 누르면 접힙니다 (F4)\n"
            "• 떠 있는 막대: 자주 쓰는 도구. 색과 굵기는 맨 아래에 나옵니다\n"
            "• 선택: 글자를 끌어 선택하고 Ctrl+C로 복사, 오른쪽 클릭으로 형광펜\n"
            "• 메모·도형·스탬프: 선택 도구로 끌어서 옮기고, 모서리 점으로 크기 조절, Delete로 지우기\n"
            "• 글자·그림 수정: 글자는 클릭하면 본문에서 바로 고치기, 끌면 옮기기, Shift+끌기는 한 줄 통째로\n"
            "• 글자 추가: 넣을 곳을 클릭하고 그 자리에서 바로 입력하기\n"
            "  입력하거나 고치는 중: 완료는 Ctrl+Enter나 다른 곳 클릭, 취소는 Esc, 글꼴·크기·색은 ‘글자 모양…’ 창에서 (Ctrl+Shift+D)\n"
            "  표 안의 글자를 끌면 표가 통째로, Alt+끌기는 글자만 옮기기\n"
            "  표의 세로선을 끌면 칸 너비, 가로선을 끌면 줄 높이 조절 (Shift: 세로선은 뒤 칸을 밀고, 가로선은 표 크기를 유지)\n"
            "  그림은 끌면 옮기기, 모서리 점은 크기 조절(Shift: 비율 무시), Delete로 지우기\n"
            "• 맞추기: 글자·그림 수정에서 Ctrl+클릭하거나 빈 곳에서 끌어 여러 개를 고른 뒤 아래 막대의 단추를 누르기\n"
            "• 오른쪽 막대: 메모·책갈피·페이지 패널, 쪽 이동, 배율\n"
            "• 페이지 정리: 끌어서 순서 바꾸기, 페이지 패널에 PDF를 끌어다 놓으면 뒤에 붙습니다\n"
            "• 확대/축소: Ctrl+마우스 휠, 찾기: Ctrl+F, 찾아 바꾸기: Ctrl+H, 전체 화면: F11\n"
            "• 실행 취소: Ctrl+Z, 다시 실행: Ctrl+Y, Esc: 선택 도구로"))

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.viewer.picked_mark():
            self.delete_comment()
            return
        if e.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.viewer.chosen_image():
            self.delete_picture()
            return
        super().keyPressEvent(e)

    @staticmethod
    def _dropped(e) -> list[str]:
        return [u.toLocalFile() for u in e.mimeData().urls()
                if u.toLocalFile().lower().endswith((*OPEN_TYPES, *IMAGE_ENDS))]

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and self._dropped(e):
            e.acceptProposedAction()

    def dropEvent(self, e):
        if not self.finish_text():
            return
        files = self._dropped(e)
        spot = self.thumbs.mapFromGlobal(self.mapToGlobal(e.position().toPoint()))
        if self.thumbs.isVisible() and self.thumbs.rect().contains(spot):  # on the pages: add to this document
            for f in files:
                try:
                    if f.lower().endswith(".pdf"):
                        self.pdf.insert_pdf(f, self.pdf.page_count)
                    elif f.lower().endswith(HANGUL_TYPES):
                        self.add_hangul(f)
                    else:
                        self.pdf.insert_image_page(f, self.pdf.page_count)
                except Exception as ex:
                    self.error(ex)
            self.reload_all()
            return
        images = [f for f in files if not f.lower().endswith(OPEN_TYPES)]
        for f in files:
            if f not in images:
                self.open_file(f)
        if images:
            self._joined(images, Path(images[0]).stem)

    def closeEvent(self, e):
        if not self.finish_text():
            e.ignore()
            return
        for t in list(self.tabs):
            if t.pdf.modified:
                self.tab_bar.setCurrentIndex(self.tabs.index(t) + 1)
                if not self.maybe_save(t):
                    e.ignore()
                    return
        self.settings.setValue("geometry", self.saveGeometry())
        self.ai.stop()
        self.updates.stop()
        if self.keeper:
            self._keep_timer.stop()
            self.keeper.close()
            self.keeper = None
        e.accept()


def main():
    if sys.platform == "win32":  # otherwise the taskbar shows the icon of Python
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("JunPDF.PdfEditor")
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    files = [a for a in sys.argv[1:] if a.lower().endswith(OPEN_TYPES)]
    if files and single.hand_over(files):  # opens as a tab of the running window
        return
    theme.apply(app)
    file = Path(__file__).with_name("app.ico")
    if file.exists():
        app.setWindowIcon(QIcon(str(file)))
    fonts.warm_up_in_background()  # index installed fonts for "글자 수정"
    w = MainWindow()
    w.show()
    receiver = single.Receiver(w)
    receiver.received.connect(w.open_from_outside)
    receiver.documents = w.open_documents
    QTimer.singleShot(0, w.start_keeping)
    QTimer.singleShot(5000, w.updates.check_if_due)  # once a day, and silent without news
    for a in files:
        QTimer.singleShot(0, lambda a=a: w.open_file(a))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
