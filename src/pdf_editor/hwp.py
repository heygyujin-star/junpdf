"""Hangul documents (HWP, HWPX) to PDF and back without the Hangul program.

The open source renderer rhwp (assets/rhwp, MIT) draws the pages as SVG in the browser
engine of Qt, which prints them. That happens in a process of its own without access to
the network: a broken file cannot harm the editor, and cancelling just ends the process."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

import pymupdf

TIMEOUT = 600  # seconds
ENGINE = Path(__file__).with_name("assets") / "rhwp"

_PAGE = """<!doctype html><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src hwp: 'wasm-unsafe-eval';
connect-src hwp:; img-src data: blob:; font-src data:; style-src 'unsafe-inline'">
<style>html,body{margin:0}.p{break-after:page;overflow:hidden}.p:last-child{break-after:auto}
.p>svg{display:block}.hide{display:none}</style><body><script type="module" src="run.js"></script>"""

_RUN = r"""
import init, {HwpDocument} from './rhwp.js';
let ctx = null, last = '';
globalThis.measureTextWidth = (font, text) => {
  ctx ??= document.createElement('canvas').getContext('2d');
  if (font !== last) { ctx.font = font; last = font; }
  return ctx.measureText(text).width;
};
// The renderer places every character by itself and leaves the spaces out. Put them back
// where the gap is clearly wider than usual in the line, for searching and copying.
const place = (e) => {
  const at = /translate\(([-\d.]+),([-\d.]+)\)(?: scale\(([-\d.]+),1\))?$/.exec(e.getAttribute('transform') || '');
  if (at) return {x: +at[1], y: +at[2], scale: +(at[3] || 1)};
  if (e.hasAttribute('transform') || !e.hasAttribute('x')) return null;
  return {x: +e.getAttribute('x'), y: +e.getAttribute('y'), scale: 1};
};
function addSpaces(svg) {
  let line = [];
  const finish = () => {
    const gaps = line.slice(1).map((c, i) => (c.x - line[i].end) / line[i].size);
    const usual = Math.min(0.3, Math.max(0, [...gaps].sort((a, b) => a - b)[Math.floor(gaps.length / 4)] || 0));
    gaps.forEach((gap, i) => {
      if (gap < usual + 0.18) return;
      const c = line[i], space = c.e.cloneNode(false);
      for (const a of ['textLength', 'lengthAdjust', 'stroke', 'stroke-width']) space.removeAttribute(a);
      if (space.hasAttribute('transform')) space.setAttribute('transform', `translate(${c.end},${c.y})`);
      else space.setAttribute('x', c.end);
      space.style.whiteSpace = 'pre';
      space.textContent = ' ';
      c.e.after(space);
    });
    line = [];
  };
  for (const e of svg.querySelectorAll('text')) {
    const at = e.childElementCount || !e.textContent.trim() ? null : place(e);
    const size = parseFloat(e.getAttribute('font-size'));
    if (!at || !size) { finish(); continue; }
    const before = line[line.length - 1];
    if (before && (before.e.parentNode !== e.parentNode || Math.abs(before.y - at.y) > size * 0.2 || at.x < before.x)) finish();
    const font = `${e.getAttribute('font-weight') || ''} ${size}px ${e.getAttribute('font-family') || 'serif'}`;
    const wide = parseFloat(e.getAttribute('textLength')) || measureTextWidth(font.trim(), e.textContent);
    line.push({e, x: at.x, y: at.y, size, end: at.x + wide * at.scale});
  }
  finish();
}
try {
  await init({module_or_path: './rhwp_bg.wasm'});
  const doc = new HwpDocument(new Uint8Array(await (await fetch('./document')).arrayBuffer()));
  const count = doc.pageCount();
  globalThis.sizes = [];
  for (let i = 0; i < count; i++) {
    const box = document.createElement('div');
    box.className = 'p';
    box.innerHTML = doc.renderPageSvg(i);
    const svg = box.querySelector('svg');
    // invisible text beside a drawn middle dot: fully clear text would not be printed at all
    for (const e of svg.querySelectorAll('text[fill-opacity="0"]')) e.setAttribute('fill-opacity', '0.01');
    addSpaces(svg);
    // every page counts its names from the start: keep them apart
    const mine = `p${i}-`;
    for (const e of svg.querySelectorAll('*')) {
      for (const a of [...e.attributes]) {
        if (a.name === 'id') a.value = mine + a.value;
        else if (a.value.includes('url(#')) a.value = a.value.replace(/url\((["']?)#/g, `url($1#${mine}`);
        else if (/(^|:)href$/.test(a.name) && a.value.startsWith('#')) a.value = '#' + mine + a.value.slice(1);
      }
    }
    sizes.push([parseFloat(svg.getAttribute('width')), parseFloat(svg.getAttribute('height'))]);
    box.style.width = sizes[i][0] + 'px';
    box.style.height = sizes[i][1] + 'px';
    document.body.append(box);
  }
  await Promise.all([...document.querySelectorAll('image')].map(e => {
    const src = e.getAttribute('href') || e.getAttribute('xlink:href');
    // not decode(): it never ends in a page that is not on the screen
    return src && new Promise(done => {
      const im = new Image();
      im.onload = im.onerror = done;
      im.src = src;
    });
  }));
  await document.fonts.ready;
  globalThis.only = (list) => {
    const pages = document.querySelectorAll('.p');
    pages.forEach((p, i) => p.classList.toggle('hide', !list.includes(i)));
    list.forEach((n, k) => pages[n].style.breakAfter = k === list.length - 1 ? 'auto' : 'page');
  };
  document.title = 'ready';
} catch (e) {
  globalThis.problem = String(e && e.message || e);
  document.title = 'failed';
}
"""


_EXPORT = r"""
import init, {HwpDocument} from './rhwp.js';
""" + _RUN[_RUN.index("let ctx"):_RUN.index("// The renderer")] + r"""
try {
  await init({module_or_path: './rhwp_bg.wasm'});
  const doc = new HwpDocument(new Uint8Array(await (await fetch('./document')).arrayBuffer()));
  const bytes = globalThis.wantsHwpx ? doc.exportHwpx() : doc.exportHwp();
  const again = new HwpDocument(bytes);  // has to open again
  globalThis.sizes = Array(again.pageCount()).fill([0, 0]);
  const reader = new FileReader();
  reader.onload = () => { globalThis.made = reader.result.split(',')[1]; document.title = 'made'; };
  reader.onerror = () => { globalThis.problem = String(reader.error); document.title = 'failed'; };
  reader.readAsDataURL(new Blob([bytes]));
} catch (e) {
  globalThis.problem = String(e && e.message || e);
  document.title = 'failed';
}
"""


def to_pdf(path: str | os.PathLike, waiting: Callable[[], bool] | None = None) -> pymupdf.Document:
    """Convert a HWP or HWPX file. ``waiting()`` is called all the time; False cancels."""
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError:
        raise RuntimeError(f"'{path.name}' 파일을 읽을 수 없습니다.") from None
    made, result = _convert(data, path.name, "pdf", waiting)
    return _assemble(made, result["sizes"], result["order"])


def from_hwpx(data: bytes, name: str, waiting: Callable[[], bool] | None = None) -> tuple[bytes, int]:
    """The file ``name`` (HWP or HWPX) for a HWPX document, and its number of pages."""
    made, result = _convert(data, name, "hwpx" if name.lower().endswith(".hwpx") else "hwp", waiting)
    return made, len(result["sizes"])


def _convert(data: bytes, name: str, kind: str, waiting: Callable[[], bool] | None) -> tuple[bytes, dict]:
    import tempfile
    with tempfile.TemporaryDirectory(prefix="pdf-editor-", ignore_cleanup_errors=True) as folder:
        source, target, answer = (Path(folder) / n for n in ("document", "out", "answer.json"))
        source.write_bytes(data)
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QTWEBENGINE_CHROMIUM_FLAGS": "--disable-gpu"}
        process = subprocess.Popen(
            [sys.executable, "-P", "-m", "pdf_editor.hwp", str(source), str(target), str(answer), kind],
            cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        until = time.monotonic() + TIMEOUT
        try:
            while process.poll() is None:
                if waiting is not None and not waiting():
                    raise InterruptedError
                if time.monotonic() > until:
                    raise RuntimeError(f"'{name}' 파일을 변환하는 데 너무 오래 걸려 멈췄습니다.")
                try:
                    process.wait(0.05)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        try:
            result = json.loads(answer.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            result = {"problem": "변환기가 멈췄습니다"}
        if "sizes" not in result:
            raise RuntimeError(f"'{name}': {_explain(result.get('problem', ''))}")
        return target.read_bytes(), result


def _explain(problem: str) -> str:
    low = problem.lower()
    if "password" in low or "encrypt" in low or "암호" in problem:
        return "암호가 걸린 한글 파일입니다. 한글에서 암호를 푼 뒤 다시 해 주세요."
    return f"한글 파일을 바꾸지 못했습니다. ({problem[:200]})"


def _assemble(data: bytes, sizes: list, order: list[int]) -> pymupdf.Document:
    """Cut the paper to the size of the pages and put them in order."""
    doc = pymupdf.open(stream=data, filetype="pdf")
    if len(doc) != len(sizes):
        doc.close()
        raise RuntimeError("한글 파일을 PDF로 바꾸지 못했습니다. (쪽수가 맞지 않습니다)")
    for i, n in enumerate(order):
        w, h = sizes[n][0] * 0.75, sizes[n][1] * 0.75
        box = doc[i].mediabox
        doc[i].set_mediabox(pymupdf.Rect(box.x0, box.y1 - h, box.x0 + w, box.y1))
    if order != sorted(order):
        doc.select([order.index(i) for i in range(len(order))])
    return doc


# ---------------------------------------------------------------------- the other process
def _main(source: str, target: str, answer: str, kind: str = "pdf") -> int:
    import base64
    from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QSizeF, QUrl
    from PySide6.QtGui import QPageLayout, QPageSize
    from PySide6.QtWebEngineCore import (QWebEnginePage, QWebEngineProfile, QWebEngineUrlRequestInterceptor,
                                         QWebEngineUrlRequestJob, QWebEngineUrlScheme,
                                         QWebEngineUrlSchemeHandler)
    from PySide6.QtWidgets import QApplication

    scheme = QWebEngineUrlScheme(b"hwp")
    scheme.setSyntax(QWebEngineUrlScheme.Syntax.Host)
    flag = QWebEngineUrlScheme.Flag
    scheme.setFlags(flag.SecureScheme | flag.CorsEnabled | flag.FetchApiAllowed)
    QWebEngineUrlScheme.registerScheme(scheme)
    files = {
        "": (b"text/html", lambda: _PAGE.encode()),
        "run.js": (b"text/javascript", lambda: (_RUN if kind == "pdf" else f"globalThis.wantsHwpx = {str(kind == 'hwpx').lower()};"
                                      + _EXPORT).encode()),
        "rhwp.js": (b"text/javascript", (ENGINE / "rhwp.js").read_bytes),
        "rhwp_bg.wasm": (b"application/wasm", (ENGINE / "rhwp_bg.wasm").read_bytes),
        "document": (b"application/octet-stream", Path(source).read_bytes),
    }

    class Files(QWebEngineUrlSchemeHandler):
        def requestStarted(self, job):
            found = files.get(job.requestUrl().path().strip("/"))
            if not found:
                job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
                return
            buffer = QBuffer(job)
            buffer.setData(found[1]())
            buffer.open(QIODevice.OpenModeFlag.ReadOnly)
            job.reply(found[0], buffer)

    class NothingElse(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info):
            if info.requestUrl().scheme() not in ("hwp", "data", "blob"):
                info.block(True)

    app = QApplication(sys.argv[:1])
    profile = QWebEngineProfile()  # keeps nothing on disk
    handler, guard = Files(), NothingElse()
    profile.installUrlSchemeHandler(b"hwp", handler)
    profile.setUrlRequestInterceptor(guard)
    page = QWebEnginePage(profile)
    parts: list[bytes] = []

    def finish(result: dict):
        Path(answer).write_text(json.dumps(result), encoding="utf-8")
        app.quit()

    def titled(title: str):
        if title == "failed":
            page.runJavaScript("problem", lambda v: finish({"problem": str(v)}))
        elif title == "made":
            page.runJavaScript("made", written)
        elif title == "ready":
            page.runJavaScript("JSON.stringify(sizes)", lambda v: start(json.loads(v)))

    def written(text: str):
        Path(target).write_bytes(base64.b64decode(text))
        page.runJavaScript("sizes.length", lambda n: finish({"sizes": [[0, 0]] * int(n)}))

    def start(sizes: list):
        if not sizes:
            finish({"problem": "내용이 없는 파일입니다"})
            return
        groups: dict[tuple, list[int]] = {}
        for i, size in enumerate(sizes):
            groups.setdefault(tuple(size), []).append(i)
        todo = list(groups.items())
        order = [i for _, pages in todo for i in pages]

        def step(done=None):
            if done is not None:
                if not len(done):
                    finish({"problem": "인쇄하지 못했습니다"})
                    return
                parts.append(bytes(done))
            if len(parts) == len(todo):
                with pymupdf.open(stream=parts[0], filetype="pdf") as out:
                    for more in parts[1:]:
                        with pymupdf.open(stream=more, filetype="pdf") as d:
                            out.insert_pdf(d)
                    out.save(target, garbage=3, deflate=True, use_objstms=1)
                finish({"sizes": sizes, "order": order})
                return
            (w, h), pages = todo[len(parts)]
            # a little larger than the page, or rounding would add empty sheets
            paper = QPageSize(QSizeF(w * 0.75 + 3, h * 0.75 + 3), QPageSize.Unit.Point, "page",
                              QPageSize.SizeMatchPolicy.ExactMatch)
            layout = QPageLayout(paper, QPageLayout.Orientation.Portrait, QMarginsF(0, 0, 0, 0))
            page.runJavaScript(f"only({json.dumps(pages)}); 1", lambda _: page.printToPdf(step, layout))
        step()

    page.titleChanged.connect(titled)
    page.renderProcessTerminated.connect(lambda *_: finish({"problem": "변환기가 멈췄습니다"}))
    page.load(QUrl("hwp://x/"))
    app.exec()
    page.deleteLater()
    app.processEvents()
    return 0


if __name__ == "__main__":
    sys.exit(_main(*sys.argv[1:5]))
