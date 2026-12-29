"""Main window commands of the tool panels: converting, joining, protecting, OCR and so on."""

from __future__ import annotations

import os
import shutil
import tempfile
import webbrowser
from datetime import date
from pathlib import Path

import pymupdf
from PySide6.QtCore import QStandardPaths, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QInputDialog, QLabel, QLineEdit, QMenu,
                               QMessageBox, QProgressDialog, QPlainTextEdit, QPushButton, QRadioButton, QSpinBox, QWidget,
                               QHBoxLayout, QApplication)

from . import arrange, marks, pagetools, pictures
from .common import APP_NAME, HANGUL_TYPES, IMAGE_FILTER, PDF_FILTER, qcolor_to_rgb
from .dialogs import (ColorButton, FileListDialog, FormDialog, SignatureDialog, StampDialog, mark_picture,
                      page_choice, spin, to_png)
from .document import PdfDocument
from .icons import icon
from .picture_dialog import PictureDialog, read_picture_file


def size_text(n: int) -> str:
    return f"{n / 1024 / 1024:.1f} MB" if n >= 1024 * 1024 else f"{max(1, round(n / 1024))} KB"


class Features:
    """Mixed into MainWindow."""

    # ---------------------------------------------------------------- helpers
    def _stem(self) -> str:
        return self.pdf.path.stem if self.pdf.path else "문서"

    def _pages(self, field: QLineEdit) -> list[int] | None:
        text = field.text().strip()
        if not text:
            return None
        return sorted({p for part in pagetools.parse_ranges(text, self.pdf.page_count) for p in part})

    def _change(self, work, done: str | None = None) -> bool:
        """Run an edit of the whole document as one undo step."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        made = False
        try:
            self.pdf.checkpoint()
            made = True
            result = work(self.pdf.doc)
        except Exception as ex:  # noqa: BLE001 - shown to the user
            if made:
                self.pdf.undo()
                self.pdf._redo.clear()
            QApplication.restoreOverrideCursor()
            self.reload_all()
            self.error(ex)
            return False
        QApplication.restoreOverrideCursor()
        self.reload_all()
        if done:
            self.statusBar().showMessage(done.format(result), 8000)
        return True

    def _busy(self, title: str, work, total: int = 0):
        """Run ``work(progress)`` behind a progress window. None if cancelled or failed."""
        box = QProgressDialog(title, "취소", 0, total, self)
        box.setWindowTitle(APP_NAME)
        box.setWindowModality(Qt.WindowModality.WindowModal)
        box.setMinimumDuration(400)

        def progress(done, whole):
            box.setMaximum(whole)
            box.setValue(done)
            QApplication.processEvents()
            return not box.wasCanceled()
        try:
            progress(0, total or 1)
            return work(progress)
        except InterruptedError:
            self.statusBar().showMessage("취소했습니다.", 5000)
        except Exception as ex:  # noqa: BLE001 - shown to the user
            box.close()
            self.error(ex)
        finally:
            box.close()
            box.deleteLater()
        return None

    def _save_name(self, title: str, name: str, kinds: str) -> str:
        path, _ = QFileDialog.getSaveFileName(self, title, str(Path(self._last_dir()) / name), kinds)
        if path:
            self._remember_dir(path)
        return path

    def _done(self, text: str, path) -> None:
        """Tell where a file went and offer to open it."""
        box = QMessageBox(QMessageBox.Icon.Information, APP_NAME, f"{text}\n\n{path}", parent=self)
        show = box.addButton("폴더 열기", QMessageBox.ButtonRole.ActionRole)
        box.addButton("확인", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        if box.clickedButton() is show:
            os.startfile(str(Path(path) if Path(path).is_dir() else Path(path).parent))

    # ---------------------------------------------------------------- converting
    def export_word(self):
        from . import convert
        path = self._save_name("Word로 저장", f"{self._stem()}.docx", "Word 문서 (*.docx)")
        if path and self._busy("Word 문서로 바꾸는 중...", lambda p: (convert.to_docx(self.pdf.doc, path, progress=p), 1)):
            self._done("Word 문서로 저장했습니다.", path)

    def export_hangul(self):
        from . import convert
        path = self._save_name("한글로 저장", f"{self._stem()}.hwp", "한글 문서 (*.hwp);;한글 표준 문서 (*.hwpx)")
        if path and not path.lower().endswith(HANGUL_TYPES):
            path += ".hwp"
        if path and self._busy("한글 문서로 바꾸는 중...", lambda p: (convert.to_hwp(self.pdf.doc, path, progress=p), 1)):
            self._done("한글 문서로 저장했습니다.", path)

    def export_excel(self):
        from . import convert
        path = self._save_name("Excel로 저장", f"{self._stem()}.xlsx", "Excel 통합 문서 (*.xlsx)")
        if path and self._busy("Excel로 바꾸는 중...", lambda p: (convert.to_xlsx(self.pdf.doc, path, progress=p), 1)):
            self._done("Excel 파일로 저장했습니다.", path)

    def export_text(self):
        from . import convert
        path = self._save_name("텍스트로 저장", f"{self._stem()}.txt", "텍스트 (*.txt)")
        if path and self._busy("글자를 뽑는 중...", lambda p: (convert.to_text(self.pdf.doc, path), 1)):
            self._done("텍스트로 저장했습니다.", path)

    def export_images(self):
        from . import convert
        dlg = FormDialog(self, "그림으로 저장", "쪽마다 그림 파일 하나로 저장합니다.", "저장")
        kind = dlg.add("형식", QComboBox())
        kind.addItems(["PNG", "JPG"])
        dpi = dlg.add("해상도", QComboBox())
        for label, value in (("보통 (150 dpi)", 150), ("선명하게 (200 dpi)", 200), ("인쇄용 (300 dpi)", 300)):
            dpi.addItem(label, value)
        dpi.setCurrentIndex(1)
        which = dlg.add("페이지", page_choice())
        if not dlg.run():
            return
        try:
            pages = self._pages(which)
        except ValueError as ex:
            self.error(ex)
            return
        folder = QFileDialog.getExistingDirectory(self, "저장할 폴더", self._last_dir())
        if not folder:
            return
        made = self._busy("그림으로 바꾸는 중...", lambda p: convert.to_images(
            self.pdf.doc, folder, self._stem(), fmt=kind.currentText().lower(), dpi=dpi.currentData(),
            pages=pages, progress=p))
        if made:
            self._done(f"그림 {len(made)}개로 저장했습니다.", folder)

    # ---------------------------------------------------------------- creating and joining
    def _choose_files(self) -> list[str]:
        from . import convert
        others = " ".join(f"*{x}" for x in (*HANGUL_TYPES, *convert.OFFICE_TYPES))
        kinds = f"PDF, 한글, Office, 그림 파일 (*.pdf {others} {IMAGE_FILTER.split('(')[1]}"
        paths, _ = QFileDialog.getOpenFileNames(self, "파일 고르기", self._last_dir(), kinds)
        if paths:
            self._remember_dir(paths[0])
        return paths

    def _from_hangul(self, path: str) -> pymupdf.Document | None:
        from . import hwp
        return self._busy("한글 파일을 PDF로 바꾸는 중...", lambda p: hwp.to_pdf(path, lambda: p(0, 0)))

    def add_hangul(self, path: str) -> None:
        """Add the pages of a Hangul document at the end of this one."""
        made = self._from_hangul(path)
        if made is not None:
            with made, tempfile.TemporaryDirectory(prefix="pdf-editor-", ignore_cleanup_errors=True) as folder:
                made.save(Path(folder) / "pages.pdf")
                self.pdf.insert_pdf(str(Path(folder) / "pages.pdf"), self.pdf.page_count)

    def open_hangul(self, path: str) -> None:
        """Show a Hangul document as a new PDF."""
        made = self._from_hangul(path)
        if made is not None:
            self._remember_dir(path)
            self.adopt_document(made, Path(path).stem)
            self.statusBar().showMessage("한글 파일을 PDF로 바꿨습니다. 저장해 주세요.", 8000)

    def _joined(self, files: list[str], name: str) -> bool:
        from . import convert, hwp
        convertible = (*convert.OFFICE_TYPES, *HANGUL_TYPES)
        passwords = {}
        for f in files:
            if f.lower().endswith(".pdf"):
                try:
                    locked = PdfDocument.needs_password(f)
                except Exception:  # noqa: BLE001 - combine() reports unreadable files
                    continue
                if locked:
                    pw, ok = QInputDialog.getText(self, "비밀번호", f"{Path(f).name} 비밀번호:",
                                                  QLineEdit.EchoMode.Password)
                    if not ok:
                        return False
                    passwords[f] = pw
        def work(progress):
            with tempfile.TemporaryDirectory(prefix="pdf-editor-", ignore_cleanup_errors=True) as folder:
                ready, words = [], {}
                for i, f in enumerate(files):
                    if not progress(i, len(files) + 1):
                        raise InterruptedError
                    target = f
                    if Path(f).suffix.lower() in convertible:
                        # the name is kept: it becomes the bookmark
                        target = str(Path(folder) / str(i) / f"{Path(f).stem}.pdf")
                        Path(target).parent.mkdir()
                        make = hwp.to_pdf if f.lower().endswith(HANGUL_TYPES) else convert.from_office
                        with make(f, lambda: progress(i, len(files) + 1)) as made:
                            made.save(target)
                    ready.append(target)
                    if f in passwords:
                        words[target] = passwords[f]
                return pagetools.combine(ready, words)
        other = any(Path(f).suffix.lower() in convertible for f in files)
        doc = self._busy("파일을 PDF로 바꿔 합치는 중..." if other else "파일을 합치는 중...", work)
        if doc is None:
            return False
        self.adopt_document(doc, name)
        return True

    def create_from_files(self):
        files = self._choose_files()
        if files and self._joined(files, Path(files[0]).stem):
            self.statusBar().showMessage(f"파일 {len(files)}개로 새 PDF를 만들었습니다. 저장해 주세요.", 8000)

    def combine_files(self):
        here = [str(t.pdf.path) for t in self.tabs if t.pdf.path]
        dlg = FileListDialog(self, "파일 합치기", "PDF, 한글(HWP), Word·Excel·PowerPoint, 그림 파일을 위에서부터 차례로 이어 붙여 새 PDF를 만듭니다. "
                             "끌어서 순서를 바꿀 수 있습니다.", "합치기", self._choose_files, here)
        dlg.check = lambda: None if len(dlg.files()) > 1 else "파일을 두 개 이상 넣으세요."
        if dlg.run() and self._joined(dlg.files(), "합친 문서"):
            self.statusBar().showMessage(f"파일 {len(dlg.files())}개를 합쳤습니다. 저장해 주세요.", 8000)

    def split_pdf(self):
        dlg = FormDialog(self, "PDF 나누기", "원본은 그대로 두고 나눈 파일을 새로 만듭니다.", "나누기")
        each = QRadioButton("일정한 쪽수마다")
        each.setChecked(True)
        n = QSpinBox()
        n.setRange(1, max(1, self.pdf.page_count))
        n.setSuffix("쪽씩")
        ranges = QRadioButton("범위를 직접 정하기")
        text = QLineEdit()
        text.setPlaceholderText("예: 1-3, 4-6, 7-   (쉼표마다 파일 하나)")
        text.textEdited.connect(lambda _: ranges.setChecked(True))
        for a, b in ((each, n), (ranges, text)):
            dlg.form.addRow(a, b)
        if not dlg.run():
            return
        folder = QFileDialog.getExistingDirectory(self, "나눈 파일을 저장할 폴더", self._last_dir())
        if not folder:
            return
        if each.isChecked():
            made = self._busy("나누는 중...", lambda p: pagetools.split_every(self.pdf.doc, n.value(), folder, self._stem()))
        else:
            made = self._busy("나누는 중...", lambda p: pagetools.split_ranges(self.pdf.doc, text.text(), folder, self._stem()))
        if made:
            self._done(f"파일 {len(made)}개로 나눴습니다.", folder)

    def compress_pdf(self):
        dlg = FormDialog(self, "PDF 압축", "그림의 해상도를 낮춰 파일 크기를 줄입니다. 원본은 그대로 두고 새 파일로 저장합니다.",
                         "압축해서 저장")
        level = dlg.add("정도", QComboBox())
        for label, key in (("조금 (화질 우선)", "low"), ("보통 (권장)", "medium"), ("많이 (크기 우선)", "high")):
            level.addItem(label, key)
        level.setCurrentIndex(1)
        if not dlg.run():
            return
        path = self._save_name("압축한 PDF 저장", f"{self._stem()}_압축.pdf", PDF_FILTER)
        if not path:
            return
        if self.pdf.path and Path(path).resolve() == self.pdf.path.resolve():
            self.error(ValueError("원본과 다른 이름으로 저장해 주세요."))
            return

        def work(_):
            same = self.pdf.path and self.pdf.path.exists() and not self.pdf.modified
            before = self.pdf.path.stat().st_size if same else pagetools.saved_size(self.pdf.doc)
            copy = PdfDocument()
            copy.doc = pymupdf.open(stream=self.pdf._snapshot(), filetype="pdf")
            if copy.doc.needs_pass:
                copy.doc.authenticate(self.pdf.password or "")
            copy.protection, copy._keep = self.pdf.protection, self.pdf._keep
            try:
                pagetools.compress(copy.doc, level.currentData())
                with tempfile.TemporaryDirectory(prefix="pdf-editor-") as folder:
                    small = copy.save(Path(folder) / "small.pdf")
                    after = small.stat().st_size
                    if after < 0.98 * before:
                        shutil.copyfile(small, path)
            finally:
                copy.close()
            return before, after
        sizes = self._busy("압축하는 중...", work)
        if not sizes:
            return
        before, after = sizes
        if after < 0.98 * before:
            self._done(f"{size_text(before)} → {size_text(after)} ({100 - after * 100 // before}% 줄임)", path)
        else:
            QMessageBox.information(self, APP_NAME, "이미 충분히 작은 파일이라 더 줄일 수 없습니다. 새 파일은 만들지 않았습니다.")

    def compare_pdf(self):
        other, _ = QFileDialog.getOpenFileName(self, "비교할 새 파일 고르기 (지금 문서가 이전 파일)", self._last_dir(), PDF_FILTER)
        if not other:
            return

        def work(_):
            new = PdfDocument()
            pw = None
            if PdfDocument.needs_password(other):
                pw, ok = QInputDialog.getText(self, "비밀번호", f"{Path(other).name} 비밀번호:", QLineEdit.EchoMode.Password)
                if not ok:
                    raise InterruptedError
            new.open(other, pw)
            try:
                return pagetools.compare(self.pdf.doc, new.doc)
            finally:
                new.close()
        result = self._busy("두 파일을 비교하는 중...", work)
        if not result:
            return
        doc, changes = result
        self.adopt_document(doc, "비교 결과", clean=True)
        QMessageBox.information(self, "파일 비교", (
            f"바뀐 곳 {len(changes)}군데를 찾았습니다.\n\n왼쪽이 지금 문서, 오른쪽이 고른 파일입니다.\n"
            "빨간색은 없어진 글자, 초록색은 새로 들어간 글자입니다.") if changes else "글자가 달라진 곳이 없습니다.")

    # ---------------------------------------------------------------- page decoration
    def watermark_dialog(self):
        dlg = FormDialog(self, "워터마크", "", "넣기")
        text = dlg.add("문구", QLineEdit("대외비"))
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        pic = QLineEdit()
        pic.setPlaceholderText("그림을 고르면 문구 대신 그림을 넣습니다")
        pick = QPushButton("찾기")
        pick.clicked.connect(lambda: pic.setText(
            QFileDialog.getOpenFileName(self, "그림", self._last_dir(), IMAGE_FILTER)[0] or pic.text()))
        h.addWidget(pic, 1)
        h.addWidget(pick)
        dlg.add("그림", row)
        size = dlg.add("글자 크기", spin(60, 8, 300, " pt"))
        color = dlg.add("색", ColorButton(QColor("#9a9a9a")))
        angle = dlg.add("기울기", spin(45, -90, 90, "°"))
        op = dlg.add("진하기", spin(30, 5, 100, " %"))
        behind = dlg.add("", QCheckBox("본문 글자 뒤에 깔기"))
        which = dlg.add("페이지", page_choice())
        if not dlg.run():
            return
        try:
            pages = self._pages(which)
            if not pic.text().strip() and not text.text().strip():
                raise ValueError("문구를 쓰거나 그림을 고르세요.")
        except ValueError as ex:
            self.error(ex)
            return
        if pic.text().strip():
            def work(d): pagetools.add_image_watermark(d, pic.text().strip(), opacity=op.value() / 100,
                                                       behind=behind.isChecked(), pages=pages)
        else:
            def work(d): pagetools.add_watermark(d, text.text().strip(), size=size.value(),
                                                 color=qcolor_to_rgb(color.color()), opacity=op.value() / 100,
                                                 angle=angle.value(), behind=behind.isChecked(), pages=pages)
        self._change(work, "워터마크를 넣었습니다. (되돌리기: Ctrl+Z)")

    def header_dialog(self):
        dlg = FormDialog(self, "머리글·바닥글·쪽번호",
                         "{page} 쪽번호, {total} 전체 쪽수, {date} 오늘 날짜, {bates:6} 여섯 자리 일련번호로 바뀝니다.",
                         "넣기", 480)
        quick = dlg.add("간편 설정", QComboBox())
        presets = [("쪽번호 아래 가운데: 1", {4: "{page}"}), ("쪽번호 아래 가운데: 1 / 10", {4: "{page} / {total}"}),
                   ("쪽번호 아래 오른쪽: - 1 -", {5: "- {page} -"}), ("일련번호 오른쪽 아래: 000001", {5: "{bates:6}"}),
                   ("날짜 위 오른쪽", {2: "{date}"}), ("직접 입력", {})]
        quick.addItems([p[0] for p in presets])
        cells = []
        for label in ("머리글", "바닥글"):
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            for hint in ("왼쪽", "가운데", "오른쪽"):
                e = QLineEdit()
                e.setPlaceholderText(hint)
                h.addWidget(e)
                cells.append(e)
            dlg.add(label, row)

        def use(i):
            for k, e in enumerate(cells):
                e.setText(presets[i][1].get(k, ""))
        quick.currentIndexChanged.connect(use)
        use(0)
        size = dlg.add("글자 크기", spin(9, 5, 40, " pt"))
        margin = dlg.add("가장자리 여백", spin(28, 5, 120, " pt"))
        start = dlg.add("시작 번호", spin(1, 0, 999999))
        which = dlg.add("페이지", page_choice())
        dlg.check = lambda: None if any(e.text().strip() for e in cells) else "넣을 내용을 쓰세요."
        if not dlg.run():
            return
        t = [e.text() for e in cells]
        try:
            pages = self._pages(which)
        except ValueError as ex:
            self.error(ex)
            return
        self._change(lambda d: pagetools.add_header_footer(
            d, header=tuple(t[:3]), footer=tuple(t[3:]), size=size.value(), margin=margin.value(),
            start=int(start.value()), pages=pages), "머리글·바닥글을 넣었습니다. (되돌리기: Ctrl+Z)")

    def crop_to(self, pno: int, shown: tuple):
        box = QMessageBox(QMessageBox.Icon.Question, "페이지 자르기",
                          "고른 영역만 남기고 자를까요?\n잘린 부분은 보이지 않을 뿐, ‘자르기 되돌리기’로 다시 볼 수 있습니다.",
                          parent=self)
        one = box.addButton("이 페이지만", QMessageBox.ButtonRole.AcceptRole)
        every = box.addButton("모든 페이지", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("취소", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() in (one, every):
            pages = [pno] if box.clickedButton() is one else None
            self._change(lambda d: pagetools.crop_pages(d, shown, pages), "페이지를 잘랐습니다. (되돌리기: Ctrl+Z)")

    def uncrop(self):
        self._change(lambda d: pagetools.reset_crop(d), "잘린 부분을 다시 보이게 했습니다.")

    # ---------------------------------------------------------------- protection
    def _may_change_protection(self) -> bool:
        """Files that limit printing or editing ask for their edit password first."""
        if not self.pdf.locked:
            return True
        password, ok = QInputDialog.getText(self, APP_NAME, "이 문서에는 편집 제한이 걸려 있습니다.\n편집 암호를 입력하세요:",
                                            QLineEdit.EchoMode.Password)
        if ok and not self.pdf.unlock(password):
            QMessageBox.warning(self, APP_NAME, "편집 암호가 틀렸습니다.")
        return ok and not self.pdf.locked

    def protect_dialog(self):
        if not self._may_change_protection():
            return
        dlg = FormDialog(self, "암호 걸기", "저장할 때 암호가 적용됩니다. 암호를 잊으면 열 수 없으니 꼭 적어 두세요.", "적용")
        pw = [QLineEdit() for _ in range(3)]
        for e in pw:
            e.setEchoMode(QLineEdit.EchoMode.Password)
        dlg.add("열기 암호", pw[0]).setPlaceholderText("파일을 열 때 묻습니다")
        dlg.add("열기 암호 확인", pw[1])
        dlg.add("편집 암호 (선택)", pw[2]).setPlaceholderText("인쇄·복사·편집 제한을 풀 때 필요합니다")
        allow = []
        for label, bits in (("인쇄 허용", pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_PRINT_HQ),
                            ("글자 복사 허용", pymupdf.PDF_PERM_COPY),
                            ("편집 허용", pymupdf.PDF_PERM_MODIFY | pymupdf.PDF_PERM_ASSEMBLE),
                            ("메모·양식 입력 허용", pymupdf.PDF_PERM_ANNOTATE | pymupdf.PDF_PERM_FORM)):
            c = QCheckBox(label)
            c.setChecked(True)
            dlg.add("" if allow else "권한", c)
            allow.append((c, bits))

        def check():
            if not pw[0].text() and not pw[2].text():
                return "암호를 하나 이상 쓰세요."
            if pw[0].text() != pw[1].text():
                return "열기 암호가 서로 다릅니다."
            if pw[0].text() and pw[0].text() == pw[2].text():
                return "편집 암호는 열기 암호와 다르게 쓰세요."
            if not all(c.isChecked() for c, _ in allow) and not pw[2].text():
                return "권한을 제한하려면 편집 암호가 필요합니다."
        dlg.check = check
        if not dlg.run():
            return
        perms = pymupdf.PDF_PERM_ACCESSIBILITY
        for c, bits in allow:
            perms |= bits if c.isChecked() else 0
        self.pdf.protect(pw[0].text(), pw[2].text(), perms)
        self.update_ui()
        self.statusBar().showMessage("암호를 정했습니다. 저장하면 적용됩니다.", 10000)

    def unprotect(self):
        if not self.pdf.is_protected():
            QMessageBox.information(self, APP_NAME, "이 문서에는 암호가 걸려 있지 않습니다.")
            return
        if QMessageBox.question(self, "암호 풀기", "암호와 제한을 없앨까요? 저장하면 누구나 이 파일을 열고 고칠 수 있습니다.") \
                == QMessageBox.StandardButton.Yes and self._may_change_protection():
            self.pdf.protect("", "")
            self.update_ui()
            self.statusBar().showMessage("암호를 없앴습니다. 저장하면 적용됩니다.", 10000)

    def redact_text_dialog(self):
        needle, ok = QInputDialog.getText(self, "글자 찾아 교정", "문서 전체에서 완전히 지우고 검게 칠할 글자:")
        if not ok or not needle.strip():
            return
        n = len(self.pdf.search(needle.strip()))
        if not n:
            QMessageBox.information(self, APP_NAME, "찾는 글자가 없습니다.")
            return
        if QMessageBox.question(self, "글자 찾아 교정", f"{n}곳을 지우고 검게 칠할까요?\n저장하면 되살릴 수 없습니다.") \
                == QMessageBox.StandardButton.Yes:
            self._change(lambda d: pagetools.redact_text(d, needle.strip()), "{}곳을 교정했습니다. (저장 전에는 Ctrl+Z로 되돌리기)")

    def sanitize(self):
        if QMessageBox.question(self, "숨은 정보 지우기",
                                "작성자 등 문서 정보, 첨부 파일, 스크립트, 숨은 글자를 지웁니다.\n"
                                "스캔 문서에서 인식한 글자(찾기용)도 함께 지워집니다. 계속할까요?") \
                == QMessageBox.StandardButton.Yes:
            self._change(lambda d: pagetools.sanitize(d), "숨은 정보를 지웠습니다. (되돌리기: Ctrl+Z)")

    # ---------------------------------------------------------------- recognising scans
    def ocr_page(self):
        self._ocr([self.viewer.current_page()])

    def ocr_all(self):
        from . import ocr
        pages = [p for p in range(self.pdf.page_count) if ocr.needs_ocr(self.pdf.doc, p)]
        if not pages:
            QMessageBox.information(self, APP_NAME, "스캔한 페이지가 없습니다. 모든 페이지에 이미 글자가 있습니다.")
            return
        self._ocr(pages)

    def _ocr(self, pages):
        from . import ocr
        if not ocr.available():
            self.error(RuntimeError("Windows의 글자 인식 기능을 쓸 수 없습니다.\nWindows 설정 > 시간 및 언어 > 언어에서 한국어를 설치해 주세요."))
            return
        if len(pages) == 1 and not ocr.needs_ocr(self.pdf.doc, pages[0]) and QMessageBox.question(
                self, "글자 인식", "이 페이지에는 이미 글자가 있습니다. 그래도 인식할까요?") != QMessageBox.StandardButton.Yes:
            return
        self.pdf.checkpoint()

        def work(progress):
            words = 0
            for i, p in enumerate(pages):
                if not progress(i, len(pages)):
                    raise InterruptedError
                words += ocr.ocr_page(self.pdf.doc, p)
            return words, len(pages)
        got = self._busy("글자를 인식하는 중...", work, len(pages))
        if got is None:
            self.pdf.undo()
            self.pdf._redo.clear()
        self.reload_all()
        if got:
            self.statusBar().showMessage(f"{got[1]}쪽에서 낱말 {got[0]}개를 인식했습니다. 이제 찾기와 복사를 할 수 있습니다.", 10000)

    # ---------------------------------------------------------------- information
    def info_dialog(self):
        info = pagetools.document_info(self.pdf.doc)
        dlg = FormDialog(self, "문서 정보", "", "저장", 460)
        edits = {k: dlg.add(label, QLineEdit(str(info.get(k) or ""))) for k, label in
                 (("title", "제목"), ("author", "작성자"), ("subject", "주제"), ("keywords", "키워드"))}
        w, h = self.pdf.display_size(self.viewer.current_page())
        rows = [("위치", str(self.pdf.path or "(저장 안 함)")), ("쪽수", f"{self.pdf.page_count}쪽"),
                ("페이지 크기", f"{w * 25.4 / 72:.0f} × {h * 25.4 / 72:.0f} mm"),
                ("암호", "편집 제한" if self.pdf.locked else "있음" if self.pdf.is_protected() else "없음"),
                ("전자서명", "있음" if self.pdf.signed else "없음")]
        if self.pdf.path and self.pdf.path.exists():
            rows.insert(1, ("파일 크기", size_text(self.pdf.path.stat().st_size)))
        for label, value in rows:
            t = QLabel(value)
            t.setWordWrap(True)
            t.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            dlg.add(label, t)
        if dlg.run():
            new = {k: e.text().strip() for k, e in edits.items()}
            if any(new[k] != str(info.get(k) or "") for k in new):
                self.pdf.checkpoint()
                pagetools.set_document_info(self.pdf.doc, **new)
                self.update_ui()

    # ---------------------------------------------------------------- stamps, signature, form marks
    def _sign_file(self) -> Path:
        folder = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation))
        return folder / "signature.png"

    def new_signature(self) -> bytes | None:
        dlg = SignatureDialog(self)
        if not dlg.run():
            return None
        png = to_png(dlg.picture())
        f = self._sign_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(png)
        self.set_tool("sign")
        self.statusBar().showMessage("서명을 저장했습니다. 넣을 곳을 클릭하세요.", 8000)
        return png

    def put_stamp_tool(self, tool: str, pno: int, point: tuple) -> bool:
        """Stamp, signature and check marks: a picture around the clicked point."""
        if tool == "stamp":
            dlg = StampDialog(self, self.last_stamp)
            if not dlg.run():
                return False
            self.last_stamp = dlg.choice()
            img, name, height = dlg.picture(), self.last_stamp["text"], 46 if self.last_stamp["date"] else 36
        elif tool == "sign":
            f = self._sign_file()
            png = f.read_bytes() if f.exists() else self.new_signature()
            if not png:
                return False
            img, name, height = QImage.fromData(png), "서명", 40
        else:
            img, name, height = mark_picture(tool, QColor("#10131a")), {"check": "체크", "cross": "X", "dot": "점"}[tool], 13
        w = height * img.width() / max(1, img.height())
        page_w, page_h = self.pdf.display_size(pno)
        k = min(1, page_w * 0.8 / w)
        w, h = w * k, height * k
        x = max(0, min(page_w - w, point[0] - w / 2))
        y = max(0, min(page_h - h, point[1] - h / 2))
        marks.add_stamp(self.pdf, pno, pymupdf.Rect(x, y, x + w, y + h), to_png(img), name)
        return True

    def put_date(self, pno: int, pt) -> None:
        self.pdf.add_text(pno, pt, date.today().strftime("%Y. %m. %d."), self.tool_sizes.get("text", 12))

    # ---------------------------------------------------------------- comments, links, forms
    def fill_form(self, pno: int, field: marks.Field, at) -> bool:
        if field.readonly:
            self.statusBar().showMessage("잠겨 있는 입력란입니다.", 5000)
            return False
        if field.kind in ("CheckBox", "RadioButton"):
            marks.fill_field(self.pdf, pno, field.xref, field.value in ("", "Off", "False"))
            return True
        if field.kind in ("ComboBox", "ListBox") and field.choices:
            m = QMenu(self)
            for c in field.choices:
                m.addAction(str(c)).setData(c)
            a = m.exec(at)
            if a is None:
                return False
            marks.fill_field(self.pdf, pno, field.xref, a.data())
            return True
        if field.kind != "Text":
            self.statusBar().showMessage("이 입력란은 여기서 채울 수 없습니다.", 5000)
            return False
        dlg = FormDialog(self, "양식 채우기", ok="입력")
        if field.multiline:
            e = dlg.add(field.name, QPlainTextEdit(field.value))
            read = e.toPlainText
        else:
            e = dlg.add(field.name, QLineEdit(field.value))
            e.selectAll()
            read = e.text
        e.setFocus()
        if not dlg.run() or read() == field.value:
            return False
        marks.fill_field(self.pdf, pno, field.xref, read())
        return True

    def follow(self, target):
        if isinstance(target, int):
            self.viewer.go_to_page(target)
        elif target.lower().startswith(("http://", "https://", "mailto:")):
            if QMessageBox.question(self, "링크 열기", f"이 주소를 열까요?\n\n{target}") == QMessageBox.StandardButton.Yes:
                webbrowser.open(target)
        else:
            self.statusBar().showMessage(f"열 수 없는 링크입니다: {target}", 6000)

    def edit_comment(self, m: marks.Mark):
        text, ok = QInputDialog.getMultiLineText(self, m.name, "메모 내용:", m.text)
        if ok and text != m.text:
            marks.set_mark_text(self.pdf, m.pno, m.xref, text)
            self.after_edit(m.pno)

    def delete_comment(self, m: marks.Mark | None = None):
        m = m or self.viewer.picked_mark()
        if m:
            marks.delete_mark(self.pdf, m.pno, m.xref)
            self.viewer.pick(None)
            self.after_edit(m.pno)

    def copy_selection(self):
        text = self.viewer.selected_text()
        if text:
            QGuiApplication.clipboard().setText(text)
            self.statusBar().showMessage(f"{len(text)}자를 복사했습니다.", 4000)

    def mark_selection(self, kind: str):
        rects = self.viewer.selected_rects()
        if rects:
            marks.add_text_marks(self.pdf, rects, kind, qcolor_to_rgb(self.tool_colors[kind]))
            self.viewer.clear_selection()
            for p in rects:
                self.after_edit(p)

    def page_menu(self, pno: int, m, at):
        menu = QMenu(self)
        if self.viewer.selected_text():
            menu.addAction(icon("copy"), "복사", self.copy_selection)
            menu.addAction(icon("edit"), "글자 모양 바꾸기…", self.restyle_selection)
            menu.addSeparator()
            for kind, label in (("highlight", "형광펜"), ("underline", "밑줄"), ("strikeout", "취소선")):
                menu.addAction(icon(kind), label, lambda k=kind: self.mark_selection(k))
        elif self.viewer.group and self.viewer.group_page == pno:
            self._fill_arrange(menu)
            if all(k == "text" for k, _ in self.viewer.group):
                menu.addSeparator()
                spans = [self.viewer.page_boxes(pno)[i][0] for _, i in self.viewer.group]
                menu.addAction(icon("edit"), "글자 모양 바꾸기…", lambda: self.restyle_spans({pno: spans}))
        elif self.viewer.chosen_image():
            menu.addAction(icon("edit"), "그림 수정…", self.edit_picture)
            turn = menu.addMenu(icon("rotate_r"), "회전 · 뒤집기")
            turn.addAction(icon("rotate_l"), "왼쪽으로 90°", lambda: self.turn_picture(-90))
            turn.addAction(icon("rotate_r"), "오른쪽으로 90°", lambda: self.turn_picture(90))
            turn.addSeparator()
            turn.addAction(icon("width"), "좌우 뒤집기", self.mirror_picture)
            turn.addAction(icon("compress"), "상하 뒤집기", lambda: self.mirror_picture(vertical=True))
            self._arrange_menu(menu)
            menu.addAction(icon("image"), "다른 그림으로 바꾸기…", self.replace_picture)
            menu.addSeparator()
            menu.addAction(icon("copy"), "그림 복사", self.copy_picture)
            menu.addAction(icon("plus"), "이 쪽에 하나 더 놓기", self.duplicate_picture)
            menu.addAction(icon("save"), "그림을 파일로 저장…", self.save_picture)
            menu.addSeparator()
            menu.addAction(icon("up"), "맨 앞으로", self.picture_to_front)
            menu.addAction(icon("down"), "맨 뒤로", self.picture_to_back)
            menu.addSeparator()
            menu.addAction(icon("erase"), "그림 지우기", self.delete_picture)
        elif m:
            menu.addAction(icon("edit"), "메모 내용 고치기", lambda: self.edit_comment(m))
            menu.addAction(icon("erase"), "지우기", lambda: self.delete_comment(m))
        else:
            for name in ("select", "hand", "note", "text", "edit"):
                menu.addAction(self.find_action(name))
            menu.addSeparator()
            for a in (self.a_rot_l, self.a_rot_r, self.a_print, self.a_info):
                menu.addAction(a)
        menu.exec(at)

    # ---------------------------------------------------------------- lining up
    def _arrange_actions(self) -> list:
        a = self.a_arrange
        return [a["left"], a["center"], a["right"], None, a["top"], a["middle"], a["bottom"], None,
                a["gap_h"], a["gap_v"], a["gap_set"]]

    def _fill_arrange(self, menu: QMenu):
        for a in self._arrange_actions():
            menu.addSeparator() if a is None else menu.addAction(a)

    def _arrange_menu(self, menu: QMenu):
        self._fill_arrange(menu.addMenu(icon("al_left"), "맞추기"))

    def update_arrange(self):
        """The bar, the card for the look of text and the commands follow what is chosen."""
        self._look_timer.start(150)
        shown = self.quick.isVisibleTo(self.center) and self.current_tool == "edit"
        groups = self._groups(*self.viewer.chosen_items())[0] if shown else []
        for key, a in self.a_arrange.items():
            a.setEnabled(len(groups) > (1 if key == "gap_set" else 0))
        self.arrange_bar.setVisible(shown)
        if shown:
            self.arrange_bar.show_count(len(groups))
            for key in ("gap_h", "gap_v"):
                self.a_arrange[key].setEnabled(len(groups) > (2 if self.arrange_bar.base.currentData() == "each" else 1))
            self.arrange_bar.raise_()

    def _groups(self, pno: int, chosen: list, each: bool = True) -> tuple[list, list]:
        """What is lined up: lines of text, pictures and whole tables; and those tables. Pieces
        of a single table are lined up with ``each`` other inside of it."""
        v, groups = self.viewer, arrange.units(chosen)
        found = v.tables_of(pno, chosen) if chosen else []
        held = [{i.key for i in v.in_table(pno, t)} for t in found]
        keys = {i.key for i in chosen}
        if len(found) == 1 and keys < held[0] and each and len(groups) > 1:
            return groups, []
        rest = [i for i in chosen if not any(i.key in h for h in held)]
        return [*([arrange.Item("table", n, t.rect)] for n, t in enumerate(found)), *arrange.units(rest)], found

    def arrange(self, how: str) -> bool:
        """Line up the chosen text boxes and pictures."""
        v = self.viewer
        pno, chosen = v.chosen_items()
        if not chosen:
            self.statusBar().showMessage("맞출 글상자나 그림을 먼저 고르세요. Ctrl+클릭하거나 빈 곳에서 끌면 됩니다.", 6000)
            return False
        base = self.arrange_bar.base.currentData()
        groups, moved = self._groups(pno, chosen, base == "each" or how == "gap_set")
        area, gap, across = None, None, how == "gap_h"
        page = pymupdf.Rect(0, 0, *self.pdf.display_size(pno))
        if how == "gap_set":
            asked = self._ask_gap(groups)
            if asked is None:
                return False
            across, gap = asked
        else:
            if base == "page":
                area = page
            elif base == "text" or len(groups) == 1:
                keys = {i.key for i in chosen} | {i.key for t in moved for i in v.in_table(pno, t)}
                area = arrange.text_area([i for i in v.items(pno) if i.key not in keys], page)
        try:
            if how.startswith("gap"):
                shifts = arrange.distribute(groups, across, area, gap)
            else:
                shifts = arrange.align(groups, how, area)
        except ValueError as ex:
            self.statusBar().showMessage(str(ex), 8000)
            return False
        for g, (dx, dy) in zip(groups, shifts):
            to = arrange.box(g) + (dx, dy, dx, dy)
            if gap is not None and (to.x1 > page.x1 + 1 or to.y1 > page.y1 + 1):
                self.statusBar().showMessage("그 간격으로는 쪽 밖으로 나갑니다. 더 작은 간격을 넣으세요.", 8000)
                return False
        moves = [(i.key, dx, dy) for g, (dx, dy) in zip(groups, shifts) for i in g if i.kind != "table"]
        with_table = [(moved[i.index], dx, dy) for g, (dx, dy) in zip(groups, shifts) for i in g if i.kind == "table"]
        for t, dx, dy in with_table:
            held = {i.key for i in v.in_table(pno, t)}
            moves += [(i.key, dx, dy) for i in chosen if i.key in held]
        return self.move_items(pno, moves, "간격을 맞췄습니다" if how.startswith("gap") else "맞췄습니다", with_table)

    def _ask_gap(self, groups) -> tuple[bool, float] | None:
        """(side by side, distance in points) from the user."""
        across = len(arrange.rows(groups, True)) > len(arrange.rows(groups, False))
        dlg = FormDialog(self, "간격 정하기", "첫 번째 것은 그대로 두고 나머지를 정한 간격으로 놓습니다.", "맞추기", 340)
        way = dlg.add("방향", QComboBox())
        way.addItem("가로 (옆으로)", True)
        way.addItem("세로 (아래로)", False)
        way.setCurrentIndex(0 if across else 1)
        size = dlg.add("간격", spin(5.0, 0, 500, " mm", 1, 1))
        return (way.currentData(), size.value() * 72 / 25.4) if dlg.run() else None

    def move_items(self, pno: int, moves: list[tuple[tuple[str, int], float, float]], done: str,
                   moved_tables: list[tuple] = (), keep: bool = True) -> bool:
        """Move text boxes and pictures by distances on the page as displayed; they stay chosen
        (``keep``). Those in ``moved_tables`` move with their table."""
        v, pdf = self.viewer, self.pdf
        if all(abs(dx) < 0.01 and abs(dy) < 0.01 for _, dx, dy in moves):
            self.statusBar().showMessage("이미 맞춰져 있습니다.", 5000)
            return False
        turn = pdf.page(pno).rotation_matrix
        texts = [(v.page_boxes(pno)[i][0], dx, dy) for (kind, i), dx, dy in moves if kind == "text"]
        images = [(i, dx, dy) for (kind, i), dx, dy in moves if kind == "image"]
        moved_tables = [m for m in moved_tables if abs(m[1]) >= 0.01 or abs(m[2]) >= 0.01]
        held = {i.key for t, _, _ in moved_tables for i in v.in_table(pno, t)}
        spots = [(s.text.strip(), s.origin * turn + (dx, dy)) for s, dx, dy in texts]
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            note, numbers = pdf.arrange(
                pno, [m for (key, _, _), m in zip([q for q in moves if q[0][0] == "text"], texts) if key not in held],
                [(i, *((0, 0) if ("image", i) in held else (dx, dy))) for i, dx, dy in images], moved_tables)
        except Exception as ex:  # noqa: BLE001 - shown to the user
            QApplication.restoreOverrideCursor()
            self.reload_all()
            self.error(ex)
            return False
        QApplication.restoreOverrideCursor()
        self.after_edit(pno)
        boxes = v.page_boxes(pno)
        keys = [("image", n) for n in numbers]
        for text, at in spots:
            near = [(abs(s.origin * turn - at), i) for i, (s, _) in enumerate(boxes) if text in s.text]
            if near and min(near)[0] < 1:
                keys.append(("text", min(near)[1]))
        if keep:
            v.choose(pno, keys)
        self.statusBar().showMessage(done + (f" — {note}" if note else "") + "  (되돌리기: Ctrl+Z)", 8000)
        return True

    def resize_table(self, pno: int, plan, by: float) -> bool:
        """Change the width of a column or the height of a row (``plan``: ``tables.Resize``)."""
        name = "줄 높이" if plan.axis else "칸 너비"
        if abs(by) < 0.1:
            self.statusBar().showMessage(f"안에 든 내용 때문에 {name}를 더 줄일 수 없습니다.", 5000)
            return False
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            note = self.pdf.resize_table(pno, plan, by)
        except Exception as ex:  # noqa: BLE001 - shown to the user
            QApplication.restoreOverrideCursor()
            self.reload_all()
            self.error(ex)
            return False
        QApplication.restoreOverrideCursor()
        self.after_edit(pno)
        self.statusBar().showMessage(f"{name}를 바꿨습니다" + (f" — {note}" if note else "") + "  (되돌리기: Ctrl+Z)", 8000)
        return True

    # ---------------------------------------------------------------- pictures of the page
    def _on_picture(self, work, done: str) -> bool:
        """Change the chosen picture as one undo step: ``work(doc, page, number)`` gives its
        new number, or None if it is gone. If that fails, the document stays as it was."""
        m, pdf = self.viewer.chosen_image(), self.pdf
        if not m:
            return False
        before = list(pdf._undo), list(pdf._redo), pdf.modified
        made = False
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            pdf.checkpoint()
            made = True
            index = work(pdf.doc, m.pno, m.index)
        except Exception as ex:  # noqa: BLE001 - shown to the user
            if made:
                pdf.undo()
                pdf._undo[:], pdf._redo[:], pdf.modified = before
            QApplication.restoreOverrideCursor()
            if made:
                self.reload_all()
                self.viewer.pick_image(m)
            self.error(ex)
            return False
        QApplication.restoreOverrideCursor()
        self.viewer.pick_image(None)
        self.after_edit(m.pno)
        if index is not None:
            self.viewer.pick_image(next((p for p in self.viewer.page_images(m.pno) if p.index == index), None))
        self.statusBar().showMessage(f"{done}  (되돌리기: Ctrl+Z)", 8000)
        return True

    def _change_look(self, how, done: str) -> bool:
        return self._on_picture(lambda doc, pno, i: pictures.apply_look(
            doc, pno, i, how(pictures.read_look(doc, pno, i))), done)

    def edit_picture(self) -> bool:
        """The window with everything about how the chosen picture looks."""
        m = self.viewer.chosen_image()
        if not m:
            return False
        try:
            dlg = PictureDialog(self, self.pdf.page_copy(m.pno), m.index)
        except Exception as ex:  # noqa: BLE001 - shown to the user
            self.error(ex)
            return False
        if not dlg.exec() or dlg.look == dlg.first:
            return False
        return self._change_look(lambda _: dlg.look, "그림을 고쳤습니다")

    def drop_picture(self, pno: int, data: dict):
        """The picture was dragged to a new place or size."""
        old, new = pymupdf.Rect(data["old"]), pymupdf.Rect(data["shown"])
        kx, ky = new.width / old.width, new.height / old.height
        look = pictures.read_look(self.pdf.doc, pno, data["index"]) if abs(kx - ky) > 0.001 else None
        if look and abs(look.angle % 90) > 0.05:  # stretching a tilted picture would slant it
            self._change_look(lambda v: v.resized(v.width * kx, v.height * ky), "그림의 크기를 바꿨습니다")
        else:
            self.pdf.place_picture(pno, data["index"], data["old"], data["shown"])

    def turn_picture(self, degrees: float) -> bool:
        return self._change_look(lambda v: v.turned(degrees), "그림을 돌렸습니다")

    def mirror_picture(self, vertical: bool = False) -> bool:
        return self._change_look(lambda v: v.mirrored(vertical), "그림을 뒤집었습니다")

    def replace_picture(self) -> bool:
        if not self.viewer.chosen_image():
            return False
        path, _ = QFileDialog.getOpenFileName(self, "바꿔 넣을 그림 고르기", "", IMAGE_FILTER)
        if not path:
            return False
        return self._on_picture(lambda doc, pno, i: pictures.replace_picture(doc, pno, i, read_picture_file(path)),
                                "그림을 바꿨습니다")

    def duplicate_picture(self) -> bool:
        return self._on_picture(pictures.duplicate_picture, "그림을 하나 더 놓았습니다. 끌어서 옮기세요")

    def picture_to_front(self) -> bool:
        return self._on_picture(pictures.bring_to_front, "그림을 맨 앞으로 보냈습니다")

    def picture_to_back(self) -> bool:
        return self._on_picture(pictures.send_to_back, "그림을 맨 뒤로 보냈습니다. 다른 내용에 가려질 수 있습니다")

    def delete_picture(self) -> bool:
        return self._on_picture(pictures.remove_picture, "그림을 지웠습니다")

    def copy_picture(self) -> bool:
        """The picture as it is seen to the clipboard."""
        m = self.viewer.chosen_image()
        if not m:
            return False
        try:
            img = QImage.fromData(pictures.picture_file(self.pdf.doc, m.pno, m.index, as_seen=True)[0])
            if img.isNull():
                raise ValueError("그림을 읽지 못했습니다.")
        except Exception as ex:  # noqa: BLE001 - shown to the user
            self.error(ex)
            return False
        QGuiApplication.clipboard().setImage(img)
        self.statusBar().showMessage(f"그림을 복사했습니다 ({img.width()} × {img.height()} 픽셀).", 5000)
        return True

    def save_picture(self) -> bool:
        """The picture to a file, as it is stored in the document."""
        m = self.viewer.chosen_image()
        if not m:
            return False
        try:
            data, ext = pictures.picture_file(self.pdf.doc, m.pno, m.index)
            kinds = {"jpg": "JPG 그림 (*.jpg)", "png": "PNG 그림 (*.png)"}
            types = [kinds[ext]] + ([kinds["png"]] if ext == "jpg" else [])
            path, _ = QFileDialog.getSaveFileName(self, "그림을 파일로 저장", f"{self._stem()}_{m.pno + 1}쪽_그림.{ext}",
                                                  ";;".join(types))
            if not path:
                return False
            to = Path(path)
            if to.suffix.lower() == ".png" and ext == "jpg":
                pix = pymupdf.Pixmap(data)
                data = (pix if pix.n < 4 else pymupdf.Pixmap(pymupdf.csRGB, pix)).tobytes("png")
            elif to.suffix.lower() not in (f".{ext}", ".jpeg" if ext == "jpg" else f".{ext}"):
                to = to.with_name(f"{to.name}.{ext}")  # the name tells what is inside
                if to.exists():
                    raise ValueError(f"같은 이름의 파일이 이미 있습니다: {to.name}")
            to.write_bytes(data)
        except Exception as ex:  # noqa: BLE001 - shown to the user
            self.error(ex)
            return False
        self.statusBar().showMessage(f"그림을 저장했습니다: {to.name}", 8000)
        return True

    # ---------------------------------------------------------------- Windows
    def assoc_dialog(self):
        from . import assoc
        there, default = assoc.registered(), assoc.is_default()
        if there and default:
            text = "PDF 파일을 더블클릭하면 이 프로그램으로 열리도록 되어 있습니다."
        elif there:
            text = ("연결 프로그램으로 등록되어 있습니다.\n\n더블클릭으로 바로 열리게 하려면 Windows 설정에서 "
                    "기본 앱으로 골라 주세요.")
        else:
            text = ("이 프로그램을 PDF 연결 프로그램으로 등록할까요?\n\n"
                    "PDF 파일을 오른쪽 클릭 → ‘연결 프로그램’에 나타납니다. 더블클릭으로 바로 열리게 하려면 "
                    "이어서 열리는 Windows 설정에서 .pdf를 이 프로그램으로 골라 주세요. "
                    "(기본 앱은 Windows 규칙상 직접 고르셔야 합니다)")
        box = QMessageBox(QMessageBox.Icon.Question, "PDF 연결 프로그램", text, parent=self)
        role = QMessageBox.ButtonRole
        go = box.addButton("기본 앱 설정 열기" if there else "등록", role.AcceptRole)
        remove = box.addButton("등록 해제", role.DestructiveRole) if there and not assoc.by_installer() else None
        box.addButton("닫기", role.RejectRole)
        box.exec()
        try:
            if box.clickedButton() is go:
                if not there:
                    assoc.register()
                    self.statusBar().showMessage("PDF 연결 프로그램으로 등록했습니다.", 8000)
                assoc.open_settings()
            elif remove and box.clickedButton() is remove:
                assoc.unregister()
                self.statusBar().showMessage("PDF 연결 프로그램 등록을 해제했습니다.", 8000)
        except OSError as ex:
            self.error(ex)

    # ---------------------------------------------------------------- bookmarks
    def add_bookmark(self):
        pno = self.viewer.current_page()
        guess = self.viewer.selected_text().split("\n")[0][:60] or f"{pno + 1}쪽"
        title, ok = QInputDialog.getText(self, "책갈피 추가", "이름:", text=guess)
        if ok and title.strip():
            toc = marks.bookmarks(self.pdf)
            at = next((i for i, e in enumerate(toc) if e[2] > pno + 1), len(toc))
            level = 1 if at == 0 else toc[at][0] if at < len(toc) else 1
            toc.insert(at, [level, title.strip(), pno + 1])
            self.save_bookmarks(toc)

    def save_bookmarks(self, toc):
        try:
            marks.set_bookmarks(self.pdf, toc)
        except Exception as ex:  # noqa: BLE001 - shown to the user
            self.error(ex)
        self.fill_side()
        self.update_ui()

    # ---------------------------------------------------------------- Claude
    def claude_link_dialog(self):
        """Let the Claude apps on this computer use the program."""
        from .link_dialog import LinkDialog
        LinkDialog(self).exec()
