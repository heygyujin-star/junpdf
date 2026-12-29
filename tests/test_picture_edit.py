"""Changing how a picture of a page looks, checked by the pixels of the page."""

import os
import random
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest

from pdf_editor import pictures as P

R, G, B, Y, W = (255, 0, 0), (0, 200, 0), (0, 0, 255), (250, 220, 0), (255, 255, 255)
BOX = pymupdf.Rect(100, 100, 220, 180)


def quarters(w=120, h=80, colors=(R, G, B, Y)):
    """Red and green above, blue and yellow below."""
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), 0)
    for i, c in enumerate(colors):
        x, y = i % 2 * w // 2, i // 2 * h // 2
        pix.set_rect(pymupdf.IRect(x, y, x + w // 2, y + h // 2), c)
    return pix


def make(code=None, rotation=0, cropped=False, pix=None, **image):
    """``code``: draws /Im, in PDF units (page 600 x 800)."""
    d = pymupdf.open()
    page = d.new_page(width=600, height=800)
    page.insert_image(BOX, **(image or {"pixmap": pix or quarters()}), keep_proportion=False)
    if code is not None:
        name = page.get_images(full=True)[0][7].encode()
        x = page.get_contents()[-1]
        page.set_contents(x)
        d.update_stream(x, code.replace(b"/Im", b"/" + name))
    if cropped:
        page.set_cropbox(pymupdf.Rect(40, 50, 500, 700))
    page.set_rotation(rotation)
    return d


def resource(d, kind, value):
    kind_of, v = d.xref_get_key(d[0].xref, "Resources")
    if kind_of == "xref":
        d.xref_set_key(int(v.split()[0]), kind, value)
    else:
        d.xref_set_key(d[0].xref, "Resources/" + kind, value)


DRAW = b"q 120 0 0 80 100 620 cm /Im Do Q"


def at(d, *points, pno=0, tolerance=12):
    """Names of the colors at these points of the page."""
    pix, out = d[pno].get_pixmap(), []
    for x, y in points:
        c = pix.pixel(round(x), round(y))
        out.append(next((n for n, v in (("R", R), ("G", G), ("B", B), ("Y", Y), ("W", W))
                         if max(abs(a - b) for a, b in zip(c, v)) <= tolerance), c))
    return "".join(map(str, out))


def four(d, look=None, index=0, pno=0):
    """Colors in the middle of the quarters as seen: top left, top right, bottom left, bottom right."""
    r = P.pictures(d, pno)[index].shown
    return at(d, *[(r.x0 + r.width * x, r.y0 + r.height * y) for y in (.25, .75) for x in (.25, .75)], pno=pno)


def near(a, b, by=0.05):
    return all(abs(x - y) < by for x, y in zip(a, b))


def change(d, how, index=0, pno=0):
    return P.apply_look(d, pno, index, how(P.read_look(d, pno, index)))


PAGES = [(r, c) for r in (0, 90, 180, 270) for c in (False, True)]


@pytest.mark.parametrize("rotation,cropped", PAGES)
def test_quarter_turns_and_mirrors(rotation, cropped):
    d = make(rotation=rotation, cropped=cropped)
    first = four(d)
    tl, tr, bl, br = first
    r = P.pictures(d, 0)[0].shown
    whole = d[0].get_pixmap().samples
    change(d, lambda v: v.turned(90))
    assert four(d) == bl + tl + br + tr
    s = P.pictures(d, 0)[0].shown
    assert near((s.width, s.height), (r.height, r.width)) and near((s.tl + s.br) / 2, (r.tl + r.br) / 2)
    change(d, lambda v: v.mirrored())  # as seen, although it is turned
    assert four(d) == tl + bl + tr + br
    change(d, lambda v: v.mirrored())
    change(d, lambda v: v.turned(-90))
    assert four(d) == first and near(P.pictures(d, 0)[0].shown, r)
    change(d, lambda v: v.mirrored(vertical=True))
    assert four(d) == bl + br + tl + tr
    change(d, lambda v: v.mirrored(vertical=True))
    assert sum(abs(a - b) > 30 for a, b in zip(whole, d[0].get_pixmap().samples)) < 1500


@pytest.mark.parametrize("rotation,cropped", PAGES)
def test_any_angle(rotation, cropped):
    d = make(rotation=rotation, cropped=cropped)
    look = P.read_look(d, 0, 0)
    change(d, lambda v: v.turned(30))
    new = P.read_look(d, 0, 0)
    assert abs((new.angle - look.angle) % 360 - 30) < 0.01 and near((new.cx, new.cy), (look.cx, look.cy))
    assert near((new.width, new.height), (look.width, look.height))
    # the quarters are where the turned picture should have them
    points = [pymupdf.Point(x, y) * look.turned(30).matrix() for y in (.25, .75) for x in (.25, .75)]
    assert at(d, *points) == "RGBY"
    outside = [pymupdf.Point(x, y) * new.matrix() for x, y in ((-.05, .5), (1.05, .5), (.5, -.08), (.5, 1.08))]
    assert at(d, *outside) == "WWWW"
    change(d, lambda v: replace(v, angle=look.angle))
    assert near(P.pictures(d, 0)[0].shown, look.shown)
    assert at(d, *[pymupdf.Point(x, y) * look.matrix() for y in (.25, .75) for x in (.25, .75)]) == "RGBY"


def test_look_is_read_from_the_code():
    d = make(b"q 0 80 120 0 100 600 cm /Im Do Q")  # mirrored and turned
    v = P.read_look(d, 0, 0)
    assert v.flip_h != v.flip_v
    assert P.apply_look(d, 0, 0, v) == 0
    d = make(b"q 100 0 30 80 100 600 cm /Im Do Q")  # slanted
    v = P.read_look(d, 0, 0)
    m = v.matrix()
    assert near((m.a, m.b, m.c, m.d), (100, 0, -30, 80))
    before = P.pictures(d, 0)[0].shown
    change(d, lambda v: v.moved_to(before.x0 + 50, before.y0))
    assert near(P.pictures(d, 0)[0].shown, before + (50, 0, 50, 0))


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_crop_and_back(rotation):
    d = make(rotation=rotation)
    old, first = P.pictures(d, 0)[0].shown, four(d)
    change(d, lambda v: v.cropped(.5, 0, 0, .25))
    r = P.pictures(d, 0)[0].shown
    assert near(r, (old.x0 + old.width / 2, old.y0, old.x1, old.y1 - old.height / 4))
    assert at(d, (old.x0 + 5, old.y0 + 5), (old.x1 - 5, old.y1 - 5), (old.x1 - 5, old.y0 + 5)) == "WW" + first[1]
    v = P.read_look(d, 0, 0)
    assert near(v.seen_crop, (.5, 0, 0, .25), .001)
    # turning a cropped picture keeps the middle of what is seen
    change(d, lambda v: v.turned(45))
    s = P.pictures(d, 0)[0].shown
    assert near((s.tl + s.br) / 2, (r.tl + r.br) / 2)
    change(d, lambda v: v.turned(-45))
    assert near(P.pictures(d, 0)[0].shown, r)
    size = len(d[0].read_contents())
    for _ in range(4):
        change(d, lambda v: v.cropped(.1, .1, .1, .1))
        change(d, lambda v: v.cropped(0, 0, 0, 0))
    assert near(P.pictures(d, 0)[0].shown, old) and four(d) == first
    assert len(d[0].read_contents()) < size + 100
    assert P.read_look(d, 0, 0).crop == (0, 0, 0, 0)


def test_crop_sides_follow_the_eye():
    d = make()
    change(d, lambda v: v.turned(90).mirrored())
    r, seen = P.pictures(d, 0)[0].shown, four(d)
    change(d, lambda v: v.cropped(0, .5, 0, 0))
    assert near(P.pictures(d, 0)[0].shown, (r.x0, r.y0 + r.height / 2, r.x1, r.y1))
    assert at(d, (r.x0 + 10, r.y1 - 10), (r.x1 - 10, r.y1 - 10), (r.x0 + 10, r.y0 + 10)) == seen[2:] + "W"
    assert P.read_look(d, 0, 0).seen_crop == pytest.approx((0, .5, 0, 0), abs=1e-4)


def test_crop_by_area_and_with_a_crop_of_the_document():
    d = make(b"q 100 620 60 80 re W n q 120 0 0 80 100 620 cm /Im Do Q Q")  # left half only
    v = P.read_look(d, 0, 0)
    assert near(v.shown, (100, 100, 160, 180)) and v.crop == (0, 0, 0, 0)
    P.apply_look(d, 0, 0, v.cropped_to([(110, 90), (150, 140)]))
    assert near(P.pictures(d, 0)[0].shown, (110, 100, 150, 140))
    assert at(d, (105, 120), (120, 120), (120, 150), (170, 120)) == "WRWW"
    P.apply_look(d, 0, 0, P.read_look(d, 0, 0).cropped(0, 0, 0, 0).turned(90))
    assert near(P.pictures(d, 0)[0].shown, (90, 110, 170, 170)) and four(d) == "BRBR"
    with pytest.raises(ValueError, match="그림 안에서"):
        v.cropped_to([(300, 300), (400, 400)])


@pytest.mark.parametrize("rotation", [0, 90])
def test_size_and_place(rotation):
    d = make(rotation=rotation)
    change(d, lambda v: v.moved_to(40, 60).resized(200, 50))
    assert near(P.pictures(d, 0)[0].shown, (40, 60, 240, 110))
    change(d, lambda v: v.turned(90).resized(30, 90))
    r = P.pictures(d, 0)[0].shown
    assert near((r.width, r.height), (30, 90)) and P.read_look(d, 0, 0).size == pytest.approx((30, 90), abs=.01)


def test_opacity():
    code = b"0 0 1 rg 100 620 60 80 re f q /Half gs 120 0 0 80 100 620 cm /Im Do Q 0 1 0 rg 300 620 20 20 re f"
    d = make(code)
    resource(d, "ExtGState", "<</Half <</ca .5>>>>")
    assert P.read_look(d, 0, 0).opacity == .5
    change(d, lambda v: replace(v, opacity=.25))
    assert P.read_look(d, 0, 0).opacity == pytest.approx(.25)
    pix = d[0].get_pixmap()
    assert max(abs(a - b) for a, b in zip(pix.pixel(130, 120), (64, 0, 191))) < 4
    assert max(abs(a - b) for a, b in zip(pix.pixel(190, 120), (191, 241, 191))) < 4
    assert pix.pixel(310, 170) == (0, 255, 0)  # the rest is not see-through
    for v in (.7, .3, 1.0):
        change(d, lambda look: replace(look, opacity=v))
    assert at(d, (130, 120), (190, 120)) == "RG" and d[0].read_contents().count(b"PdAlpha") == 1
    change(d, lambda look: replace(look, opacity=.5))
    assert b"PdAlpha" not in d[0].read_contents()


def tone(d, x, y, pno=0):
    return d[pno].get_pixmap().pixel(x, y)


def test_colors():
    d = make()
    change(d, lambda v: replace(v, saturation=-100))
    assert all(max(c) - min(c) <= 1 for c in [tone(d, x, y) for x in (120, 200) for y in (120, 160)])
    assert abs(tone(d, 120, 120)[0] - 76) < 3 and abs(tone(d, 120, 160)[0] - 29) < 3
    d = make()
    change(d, lambda v: replace(v, brightness=50))
    assert max(abs(a - b) for a, b in zip(tone(d, 120, 120), (255, 128, 128))) < 3
    d = make(pix=quarters(colors=((100, 100, 100), (160, 160, 160), W, W)))
    change(d, lambda v: replace(v, contrast=50))
    assert abs(tone(d, 120, 120)[0] - 72) < 4 and abs(tone(d, 200, 120)[0] - 192) < 4
    change(d, lambda v: replace(v, contrast=-100))
    assert abs(tone(d, 120, 120)[0] - tone(d, 200, 160)[0]) < 3
    assert len(d[0].get_images()) == 1  # replaced ones do not pile up


def other_kinds():
    grey = pymupdf.Pixmap(pymupdf.csGRAY, quarters())
    cmyk = pymupdf.Pixmap(pymupdf.csCMYK, quarters())
    jpeg = quarters().tobytes("jpeg", jpg_quality=98)

    def indexed(d):
        d.update_object(x := d[0].get_images()[0][0],
                        "<</Type/XObject/Subtype/Image/Width 2/Height 2/BitsPerComponent 8/ColorSpace"
                        "[/Indexed/DeviceRGB 3<ff000000c8000000fffadc00>]>>")
        d.update_stream(x, bytes(range(4)))
    return {"grey": ({"pixmap": grey}, None), "cmyk": ({"pixmap": cmyk}, None), "jpeg": ({"stream": jpeg}, None),
            "indexed": ({}, indexed)}


@pytest.mark.parametrize("kind", ["grey", "cmyk", "jpeg", "indexed"])
def test_colors_of_other_kinds(kind):
    image, then = other_kinds()[kind]
    d = make(**image)
    if then:
        then(d)
    before = [tone(d, x, y) for y in (120, 160) for x in (120, 200)]
    change(d, lambda v: replace(v, brightness=-50))
    after = [tone(d, x, y) for y in (120, 160) for x in (120, 200)]
    assert all(abs(a / 2 - b) < 6 for p, q in zip(before, after) for a, b in zip(p, q)), (before, after)
    assert P.picture_file(d, 0, 0)[1] == ("jpg" if kind == "jpeg" else "png")


def see_through():
    """The quarters, solid in the left half and half see-through in the right one."""
    solid = quarters()
    mask = pymupdf.Pixmap(pymupdf.csGRAY, solid.irect, 0)
    mask.set_rect(mask.irect, (255,))
    mask.set_rect(pymupdf.IRect(60, 0, 120, 80), (128,))
    return pymupdf.Pixmap(solid, mask)


def test_soft_mask_stays():
    d = make(b"0 g 100 660 120 40 re f " + DRAW, stream=see_through().tobytes("png"))
    assert max(abs(a - b) for a, b in zip(tone(d, 200, 120), (0, 100, 0))) < 4
    change(d, lambda v: replace(v, saturation=-100))
    grey = tone(d, 120, 120)[0]
    assert abs(grey - 76) < 3 and abs(tone(d, 200, 120)[0] - 117 / 2) < 4 and tone(d, 200, 160)[0] > 220
    change(d, lambda v: v.turned(180))
    assert abs(tone(d, 200, 160)[0] - grey) < 3 and tone(d, 120, 160)[0] > 170
    data, ext = P.picture_file(d, 0, 0)
    pix = pymupdf.Pixmap(data)
    assert ext == "png" and pix.alpha and pix.pixel(90, 20)[3] == 128 and pix.pixel(20, 20)[3] == 255


def test_transparent_color_stays():
    d = make(b"1 0 0 rg 90 610 140 100 re f " + DRAW, pix=quarters(colors=(B, W, B, B)))
    x = d[0].get_images()[0][0]
    d.xref_set_key(x, "Mask", "[250 255 250 255 250 255]")
    assert at(d, (120, 120), (200, 120)) == "BR"
    change(d, lambda v: replace(v, brightness=-100))
    assert tone(d, 120, 120) == (0, 0, 0) and at(d, (200, 120)) == "R"


def test_shared_picture():
    d = make(DRAW + b" q 120 0 0 80 300 620 cm /Im Do Q")
    d.new_page(width=600, height=800)
    d.xref_set_key(d[1].xref, "Contents", d.xref_get_key(d[0].xref, "Contents")[1])
    d.xref_set_key(d[1].xref, "Resources", d.xref_get_key(d[0].xref, "Resources")[1])
    other = d[1].get_pixmap().samples
    change(d, lambda v: replace(v, saturation=-100, opacity=.5).turned(90), index=0)
    assert at(d, (320, 120), (400, 120), (320, 160), (400, 160)) == "RGBY"
    assert at(d, (145, 105)) not in "RGBYW"
    assert d[1].get_pixmap().samples == other
    P.replace_picture(d, 0, 1, quarters(colors=(B, B, B, B)).tobytes("png"))
    assert at(d, (320, 120), (400, 160)) == "BB"
    assert d[1].get_pixmap().samples == other


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_replace(rotation):
    d = make(DRAW + b" 0 0 1 rg 90 610 20 20 re f", rotation=rotation)
    r = P.pictures(d, 0)[0].shown
    before = d[0].get_pixmap()
    P.replace_picture(d, 0, 0, quarters(50, 50, (Y, R, G, G)).tobytes("png"))
    s = P.pictures(d, 0)[0].shown
    side = min(r.width, r.height)
    assert near((s.width, s.height), (side, side)) and near((s.tl + s.br) / 2, (r.tl + r.br) / 2)
    # turned as before: upright on a page that is not
    want = {0: "YRGG", 90: "GYGR", 180: "GGRY", 270: "RGYG"}[rotation]
    assert four(d) == want
    p = pymupdf.Point(95, 795 - 610) * d[0].rotation_matrix  # the blue box in front stays
    assert d[0].get_pixmap().pixel(int(p.x), int(p.y)) == before.pixel(int(p.x), int(p.y)) == B
    assert len(d[0].get_images()) == 1
    P.replace_picture(d, 0, 0, quarters().tobytes("jpeg"), keep_proportion=False)
    assert near(P.pictures(d, 0)[0].shown, s)
    with pytest.raises(ValueError, match="열 수 없"):
        P.replace_picture(d, 0, 0, b"no picture")


def test_replace_a_turned_cropped_one_with_transparency():
    d = make()
    change(d, lambda v: replace(v.cropped(.5, 0, 0, 0).turned(30), opacity=.5))
    old = P.read_look(d, 0, 0)
    P.replace_picture(d, 0, 0, see_through().tobytes("png"))
    new = P.read_look(d, 0, 0)
    assert near((new.angle, new.opacity), (30, .5)) and near(new.center, old.center) and new.crop == (0, 0, 0, 0)
    assert near(new.size, (60, 40))
    p = pymupdf.Point(.75, .25) * new.matrix()
    assert max(abs(a - b) for a, b in zip(tone(d, int(p.x), int(p.y)), (191, 241, 191))) < 5


def test_order_stays_and_changes():
    front = b" 1 0 0 rg 90 610 40 100 re f"
    d = make(b"0 0 1 rg 90 610 200 100 re f " + DRAW + front, pix=quarters(colors=(G, G, G, G)))
    spots = (115, 140), (200, 140), (250, 140)
    assert at(d, *spots) == "RGB"
    change(d, lambda v: replace(v, brightness=0, contrast=0, saturation=1, opacity=1.0))
    assert at(d, *spots) == "RGB"
    assert P.send_to_back(d, 0, 0) == 0
    assert at(d, *spots) == "RBB"
    assert P.send_to_back(d, 0, 0) == 0 and P.bring_to_front(d, 0, 0) == 0
    assert at(d, *spots) == "GGB"


def test_back_is_before_the_background():
    ground = b"q 1 0 0 1 0 0 cm 1 1 1 rg 0 0 600 800 re f 0 0 1 rg 90 610 20 100 re f "
    d = make(ground + b"Q " + DRAW + b" q 60 0 0 40 130 640 cm /Im Do Q")
    size = len(P.pictures(d, 0))
    assert P.send_to_back(d, 0, 1) == 0
    assert at(d, (105, 130), (145, 130), (200, 130)) == "RRG"  # small one below the large one
    assert near(P.pictures(d, 0)[0].shown, (130, 120, 190, 160)) and len(P.pictures(d, 0)) == size
    P.apply_look(d, 0, 0, P.read_look(d, 0, 0).moved_to(80, 110))
    assert at(d, (85, 120), (95, 120), (105, 185)) == "RBB"  # on the white, below the blue


@pytest.mark.parametrize("rotation", [0, 270])
def test_duplicate(rotation):
    d = make(rotation=rotation)
    r, first = P.pictures(d, 0)[0].shown, four(d)
    new = P.duplicate_picture(d, 0, 0)
    assert new == 1 and near(P.pictures(d, 0)[1].shown, r + (14, 14, 14, 14))
    P.apply_look(d, 0, 1, replace(P.read_look(d, 0, 1), saturation=-100).moved_to(300, 300))
    assert four(d) == first and near(P.pictures(d, 0)[0].shown, r)
    c = tone(d, 320, 320)
    assert max(c) - min(c) <= 1 and c != W


def test_inline_picture():
    raw = b"BI /W 2 /H 2 /CS [/I /RGB 3 (\\377\\000\\000\\000\\310\\000\\000\\000\\377\\372\\334\\000)] /BPC 8 ID \0\1\2\3\nEI"
    d = make(b"q 120 0 0 80 100 620 cm " + raw + b" Q")
    assert four(d) == "RGBY"
    change(d, lambda v: replace(v.turned(90), opacity=1.0))
    assert four(d) == "BRYG" and b"BI" in d[0].read_contents()
    data, ext = P.picture_file(d, 0, 0)
    pix = pymupdf.Pixmap(data)
    assert ext == "png" and (pix.width, pix.pixel(0, 0)[:3], pix.pixel(1, 1)[:3]) == (2, R, Y)
    change(d, lambda v: replace(v, brightness=-50))
    assert max(abs(a - b) for a, b in zip(tone(d, 130, 100), (0, 0, 128))) < 3
    assert b"BI" not in d[0].read_contents()


def test_inline_with_a_color_space_of_the_page():
    d = make(b"q 120 0 0 80 100 620 cm BI /W 1 /H 1 /CS /Mine /BPC 8 /F /AHx ID 00>\nEI Q")
    resource(d, "ColorSpace", "<</Mine [/Indexed/DeviceRGB 0<0000ff>]>>")
    assert at(d, (150, 150)) == "B"
    change(d, lambda v: replace(v, brightness=50))
    assert max(abs(a - b) for a, b in zip(tone(d, 150, 150), (128, 128, 255))) < 3


def group(extra=b""):
    """A page with a group (Form XObject) that holds the picture, drawn twice."""
    d = make(b"q 1 0 0 1 100 620 cm /Fm Do Q q 1 0 0 1 300 620 cm /Fm Do Q")
    x = d.get_new_xref()
    d.update_object(x, f"<</Type/XObject/Subtype/Form/BBox[0 0 120 80]/Resources<</XObject<</Pic {d[0].get_images()[0][0]} 0 R>>>>>>")
    d.update_stream(x, b"q 120 0 0 80 0 0 cm /Pic Do Q" + extra)
    d.xref_set_key(d[0].xref, "Resources", f"<</XObject<</Fm {x} 0 R>>>>")
    return d


def test_group():
    d = group()
    assert len(P.pictures(d, 0)) == 2 and four(d) == "RGBY"
    change(d, lambda v: v.turned(90).cropped(0, 0, 0, .5))
    r = P.pictures(d, 0)[0].shown
    assert near(r, (120, 80, 200, 140)) and at(d, (130, 100), (190, 100), (130, 160)) == "BRW"
    change(d, lambda v: replace(v, saturation=-100, opacity=.5))
    c = tone(d, 190, 100)
    assert max(c) - min(c) <= 1 and abs(c[0] - (76 + 255) / 2) < 4
    assert four(d, index=1) == "RGBY" and len(P.pictures(d, 0)) == 2
    assert P.picture_file(d, 0, 1)[1] == "png" and pymupdf.Pixmap(P.picture_file(d, 0, 1)[0]).width == 120
    P.replace_picture(d, 0, 1, quarters(colors=(B, B, B, B)).tobytes("png"))
    assert four(d, index=1) == "BBBB"


def test_group_with_drawings():
    d = group(b" 1 0 0 rg 0 0 120 40 re f")
    before = d[0].read_contents()
    with pytest.raises(ValueError, match="도형"):
        change(d, lambda v: replace(v, brightness=20))
    assert d[0].read_contents() == before
    change(d, lambda v: replace(v, opacity=.5))  # one piece: the blue below the red box is not seen
    assert max(abs(a - b) for a, b in zip(tone(d, 120, 160), (255, 128, 128))) < 3
    data, ext = P.picture_file(d, 0, 1)
    pix = pymupdf.Pixmap(data)
    assert ext == "png" and pix.width == 500 and pix.pixel(30, 300)[:3] == R


def test_stencil():
    d = make(b"q 1 0 0 rg 120 0 0 80 100 620 cm /Im Do Q")
    x = d[0].get_images()[0][0]
    d.update_object(x, "<</Type/XObject/Subtype/Image/Width 8/Height 2/ImageMask true/BitsPerComponent 1>>")
    d.update_stream(x, b"\x0f\xf0")
    assert four(d) == "RWWR"
    with pytest.raises(ValueError, match="한 가지 색"):
        change(d, lambda v: replace(v, brightness=20))
    change(d, lambda v: v.mirrored())
    assert four(d) == "WRRW"
    assert pymupdf.Pixmap(P.picture_file(d, 0, 0)[0]).pixel(400, 50) in ((*R, 255), (254, 0, 0, 254))


def test_file_and_copy():
    jpeg = quarters().tobytes("jpeg")
    d = make(stream=jpeg)
    assert P.picture_file(d, 0, 0) == (jpeg, "jpg")
    code = d[0].read_contents()
    change(d, lambda v: v.cropped(.5, 0, 0, 0).turned(90))
    assert P.picture_file(d, 0, 0) == (jpeg, "jpg")
    pix = pymupdf.Pixmap(P.picture_file(d, 0, 0, as_seen=True)[0])
    assert (pix.width, pix.height) == (80, 60)
    assert pix.pixel(20, 30)[0] > 200 and pix.pixel(60, 30)[1] > 150  # yellow, green
    assert code != d[0].read_contents()


def test_settings_outside_any_group_and_open_code():
    code = (b"Q 1 0 0 1 10 0 cm 0 1 0 rg q 0 0 500 900 re W n 2 w 120 0 0 80 90 620 cm /Im Do Q "
            b"300 620 20 20 re f q 0 0 1 rg 340 620 20 20 re f")
    d = make(code)
    change(d, lambda v: replace(v.turned(180).cropped(0, 0, .5, 0), opacity=.9999))
    assert at(d, (120, 120), (120, 160), (200, 120)) == "YGW"
    pix = d[0].get_pixmap()
    assert pix.pixel(320, 170) == (0, 255, 0) and pix.pixel(360, 170) == B
    P.send_to_back(d, 0, 0)
    P.duplicate_picture(d, 0, 0)
    pix = d[0].get_pixmap()
    assert pix.pixel(320, 170) == (0, 255, 0) and pix.pixel(360, 170) == B and len(P.pictures(d, 0)) == 2


def test_resources_of_all_pages():
    """The list of pictures is kept at the root of the pages: the others keep theirs."""
    d = make()
    res = d.xref_get_key(d[0].xref, "Resources")[1]
    d.new_page(width=600, height=800)
    root = int(d.xref_get_key(d[0].xref, "Parent")[1].split()[0])
    d.xref_set_key(root, "Resources", res)
    for p in d:
        d.xref_set_key(p.xref, "Resources", "null")
    d.xref_set_key(d[1].xref, "Contents", d.xref_get_key(d[0].xref, "Contents")[1])
    d = pymupdf.open(stream=d.tobytes(), filetype="pdf")
    assert four(d) == four(d, pno=1) == "RGBY"
    P.replace_picture(d, 0, 0, quarters(colors=(B, B, B, B)).tobytes("png"))
    assert four(d) == "BBBB" and four(d, pno=1) == "RGBY"
    assert four(pymupdf.open(stream=d.tobytes(garbage=4), filetype="pdf"), pno=0) == "BBBB"


def test_random_nesting():
    """Whatever stands around the picture stays; the picture is where a page written anew has it."""
    rnd = random.Random(7)
    here = b"q 120 0 0 80 100 620 cm /Im Do Q"
    for _ in range(40):
        parts, depth, spot = [], 0, rnd.randrange(2, 12)
        for i in range(14):
            if i == spot:
                parts.append(here)
            k = rnd.randrange(5)
            if k == 0:
                parts.append(b"q")
                depth += 1
            elif k == 1 and depth:
                parts.append(b"Q")
                depth -= 1
            elif k == 2:
                parts.append(b"%.2f 0 .5 rg %d w" % (rnd.random(), rnd.randrange(1, 5)))
            elif k == 3:
                parts.append(b"%d 100 30 560 re f" % rnd.randrange(0, 500))
            else:
                parts.append(b"0 0 600 %d re W n" % rnd.randrange(740, 800))
        code = b"\n".join([*parts, b"Q " * depth])
        d = make(code)
        change(d, lambda v: v.mirrored().moved_to(300, 400))
        want = make(code.replace(b"120 0 0 80 100 620 cm", b"-120 0 0 80 420 320 cm"))
        assert d[0].get_pixmap().samples == want[0].get_pixmap().samples, code
        for move, new in ((P.send_to_back, here + b" " + code.replace(here, b"")),
                          (P.bring_to_front, code.replace(here, b"") + b" " + here), (P.duplicate_picture, None)):
            d = make(code)
            n = move(d, 0, 0)
            assert n == (move is P.duplicate_picture)
            if new:
                assert d[0].get_pixmap().samples == make(new)[0].get_pixmap().samples, code


# ====================================================================== the window
@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def w(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings

    from pdf_editor import app as appmod
    monkeypatch.setattr(appmod, "QSettings",
                        lambda *a: QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    win = appmod.MainWindow()
    win.errors = []
    monkeypatch.setattr(win, "error", lambda ex: win.errors.append(str(ex)))
    win.show()
    make(DRAW + b" q 120 0 0 80 300 620 cm /Im Do Q", rotation=90).save(tmp_path / "in.pdf")
    win.open_file(str(tmp_path / "in.pdf"))
    qapp.processEvents()
    win.viewer.pick_image(win.viewer.page_images(0)[0])
    yield win
    for t in win.tabs:
        t.pdf.modified = False
    win.close()


def seen(win):
    return win.pdf.doc[0].get_pixmap().samples


def test_commands_are_one_undo_step(w, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    new = tmp_path / "new.png"
    quarters(colors=(B, B, B, B)).save(new)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(new), ""))
    first = seen(w)
    for command, left in ((lambda: w.turn_picture(90), 0), (lambda: w.turn_picture(-90), 0), (w.mirror_picture, 0),
                          (lambda: w.mirror_picture(vertical=True), 0), (w.replace_picture, 0),
                          (w.duplicate_picture, 2), (w.picture_to_front, 1)):
        w.viewer.pick_image(w.viewer.page_images(0)[0])
        assert command() and not w.errors
        assert w.viewer.chosen_image().index == left and "Ctrl+Z" in w.statusBar().currentMessage()
        if command != w.picture_to_front:  # the two do not overlap
            assert seen(w) != first
        assert len(w.pdf._undo) == 1
        w.undo()
        assert seen(w) == first and not w.pdf.can_undo()
    w.viewer.pick_image(w.viewer.page_images(0)[1])
    assert w.picture_to_back() and w.viewer.chosen_image().index == 0
    assert w.delete_picture() and w.viewer.chosen_image() is None and len(w.viewer.page_images(0)) == 1


def test_failure_leaves_everything(w, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    w.turn_picture(90)
    w.undo()
    w.viewer.pick_image(w.viewer.page_images(0)[0])
    w.pdf.modified = False
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"nothing")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(bad), ""))
    first = seen(w)
    assert not w.replace_picture()
    assert w.errors == ["그림 파일을 열 수 없습니다."]
    assert seen(w) == first and not w.pdf.modified and w.pdf.can_redo() and not w.pdf.can_undo()
    assert w.viewer.chosen_image().index == 0


def test_save_and_copy(w, tmp_path, monkeypatch, qapp):
    from PySide6.QtWidgets import QFileDialog
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "out"), ""))
    assert w.save_picture() and pymupdf.Pixmap(str(tmp_path / "out.png")).pixel(5, 5)[:3] == R
    assert not w.pdf.modified
    assert w.copy_picture()
    img = qapp.clipboard().image()  # as seen: the page is turned
    assert (img.width(), img.height()) == (80, 120) and img.pixelColor(70, 10).getRgb()[:3] == R


def test_dialog(w, monkeypatch):
    from pdf_editor import features
    from pdf_editor.picture_dialog import MM
    first, asked = seen(w), []

    def answer(dlg):
        asked.append(dlg)
        v = dlg.first
        dlg.w.setValue(20)  # keeps the proportion
        assert near(dlg.look.size, (20 * MM, 30 * MM)) and dlg.h.value() == 30
        dlg.lock.setChecked(False)
        dlg.h.setValue(20)
        assert near(dlg.look.size, (20 * MM, 20 * MM))
        assert near(dlg.look.shown.tl, v.shown.tl)
        dlg.x.setValue(50)
        dlg.y.setValue(60)
        assert near(dlg.look.shown.tl, (50 * MM, 60 * MM))
        dlg.crop[0].setValue(50)
        assert near(dlg.look.shown.tl, (60 * MM, 60 * MM)) and dlg.x.value() == 60 and dlg.w.value() == 10
        dlg.crop[2].setValue(80)  # the other side gives way
        assert dlg.crop[0].value() == 15
        dlg.reset()
        assert dlg.look == v and not dlg.reset_button.isEnabled()
        dlg.crop[1].setValue(50)
        dlg.angle.box.setValue(dlg.angle.value() + 10)
        dlg.opacity.box.setValue(50)
        dlg.grey.setChecked(True)
        assert dlg.tones["saturation"].value() == -100
        assert dlg._timer.isActive()
        dlg.accept()
        assert not dlg._timer.isActive() and not dlg.view.image.isNull()
        return True
    monkeypatch.setattr(features.PictureDialog, "exec", answer)
    assert w.edit_picture() and asked and not w.errors
    assert len(w.pdf._undo) == 1 and w.viewer.chosen_image().index == 0
    v = P.read_look(w.pdf.doc, 0, 0)
    assert v.opacity == .5 and v.seen_crop[1] == pytest.approx(.5) and v.angle == pytest.approx(asked[0].first.angle + 10)
    w.undo()
    assert seen(w) == first
    monkeypatch.setattr(features.PictureDialog, "exec", lambda dlg: True)  # nothing changed: no step
    w.viewer.pick_image(w.viewer.page_images(0)[0])
    assert not w.edit_picture() and not w.pdf.can_undo()


def test_part_marked_with_the_mouse(qapp):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtTest import QTest

    from pdf_editor.picture_dialog import PictureDialog
    dlg = PictureDialog(None, make().tobytes(), 0)
    dlg.show()
    qapp.processEvents()
    dlg.show_preview()
    dlg.pick.setChecked(True)
    k, x, y = dlg.view.place()

    def spot(px, py):
        return QPoint(round((px - dlg.view.area.x0) * k + x), round((py - dlg.view.area.y0) * k + y))
    assert near(dlg.view.to_page(QPointF(spot(130, 120))), (130, 120), 1)
    QTest.mousePress(dlg.view, Qt.MouseButton.LeftButton, pos=spot(130, 120))
    QTest.mouseMove(dlg.view, spot(180, 150))
    QTest.mouseRelease(dlg.view, Qt.MouseButton.LeftButton, pos=spot(190, 160))
    assert near(dlg.look.shown, (130, 120, 190, 160), 1) and not dlg.pick.isChecked()
    dlg.close()


def test_impossible_change_is_told_in_the_dialog(qapp):
    from pdf_editor.picture_dialog import PictureDialog
    dlg = PictureDialog(None, group(b" 1 0 0 rg 0 0 120 40 re f").tobytes(), 0)
    dlg.tones["brightness"].box.setValue(20)
    dlg.accept()
    assert "도형" in dlg.note.text() and not dlg.result()
    dlg.reset()
    dlg.accept()
    assert dlg.result()


def test_photo_stored_turned(qapp, tmp_path):
    from pdf_editor.picture_dialog import read_picture_file
    jpeg = quarters().tobytes("jpeg", jpg_quality=98)
    exif = b"Exif\0\0MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01\0\x06\0\0\0\0\0\0"  # turn by 90 to the right
    (tmp_path / "a.jpg").write_bytes(jpeg)
    (tmp_path / "b.jpg").write_bytes(jpeg[:2] + b"\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif + jpeg[2:])
    assert read_picture_file(str(tmp_path / "a.jpg")) == jpeg
    d = make()
    P.replace_picture(d, 0, 0, read_picture_file(str(tmp_path / "b.jpg")))
    r = P.pictures(d, 0)[0].shown
    assert near((r.width, r.height), (80 * 80 / 120, 80)) and four(d) == "BRYG"


def test_menu(w, monkeypatch):
    from PySide6.QtCore import QPoint

    from pdf_editor import features
    shown = []

    class Menu(features.QMenu):
        def exec(self, *a):
            shown.extend(a.text() for a in self.actions() if a.text())
    monkeypatch.setattr(features, "QMenu", Menu)
    w.page_menu(0, None, QPoint(0, 0))
    assert shown == ["그림 수정…", "회전 · 뒤집기", "맞추기", "다른 그림으로 바꾸기…", "그림 복사", "이 쪽에 하나 더 놓기",
                     "그림을 파일로 저장…", "맨 앞으로", "맨 뒤로", "그림 지우기"]
