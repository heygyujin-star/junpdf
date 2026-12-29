import random

import pymupdf
import pytest

from pdf_editor.pictures import _operators, bring_to_front, pictures, place_picture, remove_picture

RED, BLUE, WHITE = (255, 0, 0), (0, 0, 255), (255, 255, 255)


def two_colors():
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 40), 0)
    pix.set_rect(pix.irect, BLUE)
    pix.set_rect(pymupdf.IRect(0, 0, 40, 40), RED)
    return pix


def make(code: bytes | None = None, rotation=0, cropped=False):
    """A page with one picture /fzImg0 at (100, 100, 180, 140) or drawn by ``code``."""
    d = pymupdf.open()
    page = d.new_page(width=600, height=800)
    page.insert_image(pymupdf.Rect(100, 100, 180, 140), pixmap=two_colors())
    name = page.get_images(full=True)[0][7].encode()
    if code is not None:
        x = page.get_contents()[-1]
        page.set_contents(x)
        d.update_stream(x, code.replace(b"/Im", b"/" + name))
    if cropped:
        page.set_cropbox(pymupdf.Rect(40, 50, 500, 700))
    page.set_rotation(rotation)
    return d


def colors(d, *pts):
    pix = d[0].get_pixmap()
    return [pix.pixel(int(p[0]), int(p[1])) for p in pts]


def near(r, want):
    return all(abs(a - b) < 0.1 for a, b in zip(r, want))


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("cropped", [False, True])
def test_move_and_resize(rotation, cropped):
    d = make(rotation=rotation, cropped=cropped)
    r = pictures(d, 0)[0].shown
    before = d[0].get_pixmap(clip=r).samples
    to = r + (30, 50, 30, 50)
    place_picture(d, 0, 0, r, to)
    assert near(pictures(d, 0)[0].shown, to)
    after = d[0].get_pixmap(clip=to).samples
    assert sum(abs(a - b) > 40 for a, b in zip(before, after)) < 0.05 * len(after)
    assert colors(d, (r.x0 + 5, r.y0 + 5)) == [WHITE]
    big = pymupdf.Rect(to.x0, to.y0, to.x0 + 2 * to.width, to.y0 + 3 * to.height)
    place_picture(d, 0, 0, to, big)
    assert near(pictures(d, 0)[0].shown, big)


def test_cropping_travels_with_the_picture():
    d = make(b"q 100 660 20 40 re W n q 80 0 0 40 100 660 cm /Im Do Q Q")
    p = pictures(d, 0)[0]
    assert near(p.shown, (100, 100, 120, 140))  # only the visible part
    place_picture(d, 0, 0, p.shown, p.shown + (200, 0, 200, 0))
    assert colors(d, (310, 120), (330, 120), (110, 120)) == [RED, WHITE, WHITE]


def test_rest_of_the_page_stays():
    code = (b"1 0 0 1 10 0 cm 0 1 0 rg q 0 0 1 RG 5 w 200 200 50 50 re f "
            b"80 0 0 40 90 660 cm /Im Do 0 0 1 1 re f Q 300 300 50 50 re f")
    ref = make(code.replace(b"/Im Do", b""))[0].get_pixmap()
    d = make(code)
    r = pictures(d, 0)[0].shown
    place_picture(d, 0, 0, r, r + (300, 200, 300, 200))
    r = pictures(d, 0)[0].shown
    page = d[0]
    assert near(r, (400, 300, 480, 340))
    page.draw_rect(r + (-1, -1, 1, 1), color=None, fill=(1, 1, 1))
    got = page.get_pixmap()
    ref_doc = make(code.replace(b"/Im Do", b""))
    ref_doc[0].draw_rect(r + (-1, -1, 1, 1), color=None, fill=(1, 1, 1))
    ref = ref_doc[0].get_pixmap()
    assert got.samples == ref.samples


def test_order_and_unbalanced_code():
    # a stray Q, an open q, and a green box over the left half of the picture
    code = b"Q q 80 0 0 40 100 660 cm /Im Do Q 0 1 0 rg q 100 660 40 40 re f"
    d = make(code)
    r = pictures(d, 0)[0].shown
    place_picture(d, 0, 0, r, r + (0, 10, 0, 10))
    assert colors(d, (110, 120), (170, 120), (170, 145), (110, 145)) == [(0, 255, 0), BLUE, BLUE, RED]


def test_many_moves_do_not_grow_the_page():
    d = make(b"q 0 0 600 800 re W n q 80 0 0 40 100 660 cm /Im Do Q 0 0 5 5 re f Q")
    sizes = []
    for i in range(30):
        r = pictures(d, 0)[0].shown
        place_picture(d, 0, 0, r, r + (5, 5, 5, 5))
        sizes.append(len(d[0].read_contents()))
    assert near(pictures(d, 0)[0].shown, (250, 250, 330, 290))
    assert sizes[-1] < sizes[0] + 30 * 40


def test_inline_picture_and_removal():
    code = (b"q 40 0 0 40 50 700 cm BI /W 1 /H 1 /CS /RGB /BPC 8 ID \xff\x00\x00\nEI Q "
            b"q 80 0 0 40 100 660 cm /Im Do Q")
    d = make(code)
    a, b = pictures(d, 0)
    assert near(a.shown, (50, 60, 90, 100))
    place_picture(d, 0, 0, a.shown, a.shown + (300, 0, 300, 0))
    assert colors(d, (370, 80), (70, 80), (110, 120)) == [RED, WHITE, RED]
    remove_picture(d, 0, 1)
    assert colors(d, (370, 80), (110, 120)) == [RED, WHITE] and len(pictures(d, 0)) == 1


def test_scan_is_not_offered_and_shared_code_is_kept():
    d = pymupdf.open()
    page = d.new_page()
    page.insert_image(page.rect, pixmap=two_colors(), keep_proportion=False)
    assert pictures(d, 0) == []
    d = make()
    d.new_page(width=600, height=800)
    d.xref_set_key(d[1].xref, "Contents", d.xref_get_key(d[0].xref, "Contents")[1])
    d.xref_set_key(d[1].xref, "Resources", d.xref_get_key(d[0].xref, "Resources")[1])
    r = pictures(d, 0)[0].shown
    place_picture(d, 0, 0, r, r + (50, 0, 50, 0))
    assert near(pictures(d, 1)[0].shown, r)


def test_strings_do_not_confuse_the_reader():
    ops = [o[3] for o in _operators(rb"BT (a \) Q ( /Im Do ) q) Tj <51> Tj [(x)] TJ ET % Q" + b"\nq Q")]
    assert ops == [b"BT", b"Tj", b"Tj", b"TJ", b"ET", b"q", b"Q"]


def test_random_nesting():
    rnd = random.Random(1)
    for _ in range(40):
        parts, depth = [], 0
        spot = rnd.randrange(3, 12)
        for i in range(14):
            if i == spot:
                parts.append(b"q 1 0 0 1 0 0 cm 80 0 0 40 100 660 cm /Im Do Q" if rnd.random() < .5 else
                             b"q 80 0 0 40 100 660 cm /Im Do Q")
            k = rnd.randrange(5)
            if k == 0:
                parts.append(b"q")
                depth += 1
            elif k == 1 and depth:
                parts.append(b"Q")
                depth -= 1
            elif k == 2:
                parts.append(b"%.2f 0 0 rg %d w" % (rnd.random(), rnd.randrange(1, 5)))
            elif k == 3:
                parts.append(b"%d 100 30 200 re f" % rnd.randrange(0, 500))
            else:
                parts.append(b"0 0 600 %d re W n" % rnd.randrange(720, 800))
        parts += [b"Q"] * depth
        code = b"\n".join(parts)
        d = make(code)
        r = pictures(d, 0)[0].shown
        place_picture(d, 0, 0, r, r + (200, 300, 200, 300))
        want = make(code.replace(b"80 0 0 40 100 660 cm /Im", b"80 0 0 40 300 360 cm /Im"))
        assert d[0].get_pixmap().samples == want[0].get_pixmap().samples, code


def test_bring_to_front():
    code = (b"Q 1 0 0 1 10 0 cm 0 1 0 rg q 100 660 60 40 re W n q 80 0 0 40 90 660 cm /Im Do Q Q "
            b"90 660 40 40 re f q 0 0 1 rg")
    d = make(code)
    assert colors(d, (115, 120), (105, 120)) == [(0, 255, 0), (0, 255, 0)]
    r = pictures(d, 0)[0].shown
    bring_to_front(d, 0, 0)
    assert near(pictures(d, 0)[0].shown, r)
    # in front now, and still cropped at the left
    assert colors(d, (115, 120), (105, 120), (165, 120)) == [RED, (0, 255, 0), BLUE]
    bring_to_front(d, 0, 0)
    assert colors(d, (115, 120), (105, 120), (165, 120)) == [RED, (0, 255, 0), BLUE]
