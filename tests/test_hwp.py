"""Hangul documents to PDF, with a small file: portrait, landscape and portrait again."""

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest

from pdf_editor import convert, hwp

THREE = Path(__file__).with_name("data") / "three_sections.hwpx"


def test_not_a_hangul_file(tmp_path):
    (tmp_path / "x.hwp").write_bytes(b"nothing of the kind" * 50)
    with pytest.raises(RuntimeError, match="x.hwp"):
        hwp.to_pdf(tmp_path / "x.hwp")


def test_missing_file(tmp_path):
    with pytest.raises(RuntimeError, match="읽을 수 없습니다"):
        hwp.to_pdf(tmp_path / "none.hwp")


def test_cancel_ends_the_process(tmp_path, monkeypatch):
    started = []
    real = hwp.subprocess.Popen
    monkeypatch.setattr(hwp.subprocess, "Popen", lambda *a, **k: started.append(real(*a, **k)) or started[0])
    (tmp_path / "x.hwp").write_bytes(b"x")
    with pytest.raises(InterruptedError):
        hwp.to_pdf(tmp_path / "x.hwp", lambda: False)
    assert started[0].poll() is not None


def test_password_is_explained():
    assert "암호" in hwp._explain("Document is encrypted")


def test_pages_keep_their_order_size_and_spaces():
    with hwp.to_pdf(THREE) as d:
        assert [p.get_text().strip() for p in d] == [f"{n} 쪽 한글 문서" for n in ("첫째", "둘째", "셋째")]
        assert [(round(p.rect.width), round(p.rect.height)) for p in d] == [(595, 842), (842, 595), (595, 842)]


@pytest.fixture
def paper():
    """Text, a table and a picture, then a landscape page."""
    d = pymupdf.open()
    p = d.new_page()
    font = dict(fontname="ko", fontfile=r"C:\Windows\Fonts\malgun.ttf")
    p.insert_text((72, 80), "공사 계약 변경 통지 <A&B>", fontsize=18, color=(0.8, 0, 0), **font)
    for y in (150, 180, 210):
        p.draw_line((72, y), (400, y))
    for x in (72, 200, 400):
        p.draw_line((x, 150), (x, 210))
    for x, y, t in ((80, 170, "이름"), (210, 170, "홍길동"), (80, 200, "금액"), (210, 200, "51,000")):
        p.insert_text((x, y), t, fontsize=11, **font)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 40), 0)
    pix.clear_with(120)
    p.insert_image(pymupdf.Rect(72, 300, 192, 380), pixmap=pix)
    d.new_page(width=842, height=595).insert_text((72, 80), "가로 쪽", fontsize=12, **font)
    yield d
    d.close()


@pytest.mark.parametrize("name", ["a.hwp", "a.hwpx"])
def test_pdf_to_hangul_and_back(paper, tmp_path, name):
    convert.to_hwp(paper, tmp_path / name)
    start = (tmp_path / name).read_bytes()[:4]
    assert start == (b"PK\x03\x04" if name.endswith("x") else b"\xd0\xcf\x11\xe0")
    with hwp.to_pdf(tmp_path / name) as d:
        assert [(round(p.rect.width), round(p.rect.height)) for p in d] == [(595, 842), (842, 595)]
        text = d[0].get_text()
        assert "공사 계약 변경 통지" in text and "<A&B>" in text and "가로 쪽" in d[1].get_text()
        table = d[0].find_tables().tables[0].extract()
        assert [[c.strip() for c in r] for r in table] == [["이름", "홍길동"], ["금액", "51,000"]]
        assert d[0].get_images()
        title = next(s for b in d[0].get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"])
        assert abs(title["size"] - 18) < 0.3 and title["color"] == 0xCC0000


def test_cancelled_export_leaves_the_old_file(paper, tmp_path):
    (tmp_path / "a.hwp").write_bytes(b"old")
    with pytest.raises(InterruptedError):
        convert.to_hwp(paper, tmp_path / "a.hwp", progress=lambda i, n: i < n // 2)
    assert (tmp_path / "a.hwp").read_bytes() == b"old" and len(list(tmp_path.iterdir())) == 1
