"""Turns the Word document made by convert.py into a Hangul document (HWPX).

Only what that writer uses is translated: paragraphs, runs, tab stops, tables, pictures
and text boxes. Lengths are in HWPUNIT, a hundredth of a point."""

from __future__ import annotations

import io
import math
import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

BLANK = Path(__file__).with_name("assets") / "blank.hwpx"
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_WPS = "{http://schemas.microsoft.com/office/word/2010/wordprocessingShape}"
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_LANGS = ("HANGUL", "LATIN", "HANJA", "JAPANESE", "OTHER", "SYMBOL", "USER")
_BAD = re.compile(r"[\x00-\x08\x0b-\x1f\ud800-\udfff\ufffe\uffff]")


def _all(value) -> str:
    return " ".join(f'{x.lower()}="{value}"' for x in _LANGS)


def _emu(value) -> int:
    return round(int(value) / 127)


def _tw(value) -> int:
    return round(float(value) * 5)


class _Pool:
    """Numbered definitions of the header, each written once."""

    def __init__(self, first: int):
        self.first, self.items = first, {}

    def __call__(self, xml: str) -> int:
        return self.items.setdefault(xml, self.first + len(self.items))

    def xml(self) -> str:
        return "".join(x.replace("@id@", str(i)) for x, i in self.items.items())


class _Writer:
    def __init__(self, doc):
        self.doc = doc
        with zipfile.ZipFile(BLANK) as z:
            self.files = {i.filename: z.read(i) for i in z.infolist()}
        self.head = self.files["Contents/header.xml"].decode()
        self.section = self.files["Contents/section0.xml"].decode()

        def count(name):
            return int(re.search(rf'<hh:{name} itemCnt="(\d+)"', self.head).group(1))
        self.fonts = _Pool(int(re.search(r'fontCnt="(\d+)"', self.head).group(1)))
        self.chars, self.paras = _Pool(count("charProperties")), _Pool(count("paraProperties"))
        self.tabs, self.fills = _Pool(count("tabProperties")), _Pool(count("borderFills") + 1)
        self.pictures: dict[str, tuple[str, str, bytes, int, int]] = {}
        self.ids = 1000
        self.words: list[str] = []

    # ------------------------------------------------------------ definitions
    def char(self, rpr, height: int | None = None) -> int:
        def get(tag):
            return rpr.find(_W + tag) if rpr is not None else None

        def on(tag):
            el = get(tag)
            return el is not None and el.get(_W + "val") not in ("0", "false", "none")
        size = get("sz")
        size = round(float(size.get(_W + "val")) * 50) if size is not None else 1000
        size = max(100, min(size, height or size))
        face, color, spacing = get("rFonts"), get("color"), get("spacing")
        name = escape((face.get(_W + "eastAsia") if face is not None else None) or "맑은 고딕", {'"': "&quot;"})
        font = self.fonts(f'<hh:font id="@id@" face="{name}" type="TTF" isEmbedded="0"/>')
        color = "#" + (color.get(_W + "val") if color is not None else "000000")
        # rounded down, or lines would become too long by a hair
        extra = math.floor(float(spacing.get(_W + "val")) * 5 / size * 100) if spacing is not None else 0
        return self.chars(
            f'<hh:charPr id="@id@" height="{size}" textColor="{color}" shadeColor="none" useFontSpace="1" '
            f'useKerning="0" symMark="NONE" borderFillIDRef="1"><hh:fontRef {_all(font)}/><hh:ratio {_all(100)}/>'
            f'<hh:spacing {_all(max(-50, min(50, extra)))}/><hh:relSz {_all(100)}/><hh:offset {_all(0)}/>'
            f'{"<hh:italic/>" if on("i") else ""}{"<hh:bold/>" if on("b") else ""}'
            f'<hh:underline type="{"BOTTOM" if on("u") else "NONE"}" shape="SOLID" color="{color}"/>'
            f'<hh:strikeout shape="{"SOLID" if on("strike") else "NONE"}" color="{color}"/>'
            '<hh:outline type="NONE"/><hh:shadow type="NONE" color="#B2B2B2" offsetX="10" offsetY="10"/></hh:charPr>')

    def para(self, align: str, left: int, first: int, right: int, before: int, after: int,
             line: int | None, tabs: list[int], cut: bool, squeeze: bool) -> int:
        tab = 0
        if tabs:
            def stops(k):
                return "".join(f'<hh:tabItem pos="{t * k}" type="LEFT" leader="NONE" unit="HWPUNIT"/>' for t in tabs)
            tab = self.tabs('<hh:tabPr id="@id@" autoTabLeft="0" autoTabRight="0"><hp:switch>'
                            '<hp:case hp:required-namespace="http://www.hancom.co.kr/hwpml/2016/HwpUnitChar">'
                            f'{stops(1)}</hp:case><hp:default>{stops(2)}</hp:default></hp:switch></hh:tabPr>')

        def lengths(k):
            kind, value = ("FIXED", line * k) if line else ("PERCENT", 100)
            return (f'<hh:margin><hc:intent value="{first * k}" unit="HWPUNIT"/><hc:left value="{left * k}" unit="HWPUNIT"/>'
                    f'<hc:right value="{right * k}" unit="HWPUNIT"/><hc:prev value="{before * k}" unit="HWPUNIT"/>'
                    f'<hc:next value="{after * k}" unit="HWPUNIT"/></hh:margin>'
                    f'<hh:lineSpacing type="{kind}" value="{value}" unit="HWPUNIT"/>')
        return self.paras(
            f'<hh:paraPr id="@id@" tabPrIDRef="{tab}" condense="0" fontLineHeight="0" snapToGrid="0" '
            f'suppressLineNumbers="0" checked="0"><hh:align horizontal="{align}" vertical="BASELINE"/>'
            '<hh:heading type="NONE" idRef="0" level="0"/><hh:breakSetting breakLatinWord="KEEP_WORD" '
            f'breakNonLatinWord="{"BREAK_WORD" if cut else "KEEP_WORD"}" widowOrphan="0" keepWithNext="0" '
            f'keepLines="0" pageBreakBefore="0" lineWrap="{"SQUEEZE" if squeeze else "BREAK"}"/>'
            '<hh:autoSpacing eAsianEng="0" eAsianNum="0"/><hp:switch>'
            '<hp:case hp:required-namespace="http://www.hancom.co.kr/hwpml/2016/HwpUnitChar">'
            f'{lengths(1)}</hp:case><hp:default>{lengths(2)}</hp:default></hp:switch>'
            '<hh:border borderFillIDRef="1" offsetLeft="0" offsetRight="0" offsetTop="0" offsetBottom="0" '
            'connect="0" ignoreMargin="0"/></hh:paraPr>')

    def fill(self, lines: bool, color: str | None) -> int:
        kind = "SOLID" if lines else "NONE"
        sides = "".join(f'<hh:{s}Border type="{kind}" width="0.12 mm" color="#000000"/>'
                        for s in ("left", "right", "top", "bottom"))
        brush = (f'<hc:fillBrush><hc:winBrush faceColor="#{color}" hatchColor="#999999" alpha="0"/></hc:fillBrush>'
                 if color else "")
        return self.fills(
            '<hh:borderFill id="@id@" threeD="0" shadow="0" centerLine="NONE" breakCellSeparateLine="0">'
            '<hh:slash type="NONE" Crooked="0" isCounter="0"/><hh:backSlash type="NONE" Crooked="0" isCounter="0"/>'
            f'{sides}<hh:diagonal type="SOLID" width="0.1 mm" color="#000000"/>{brush}</hh:borderFill>')

    # ------------------------------------------------------------- paragraphs
    def write_para(self, p, state: dict) -> str:
        """``state["shift"]`` is how far the text before was lowered: Word puts letters at the
        bottom of a line of fixed height, Hangul at the top."""
        ppr = p.find(_W + "pPr")

        def get(tag):
            return ppr.find(_W + tag) if ppr is not None else None

        def number(el, key):
            return float(el.get(_W + key) or 0) if el is not None else 0.0
        spacing, ind, jc = get("spacing"), get("ind"), get("jc")
        exact = spacing is not None and spacing.get(_W + "lineRule") == "exact"
        line = _tw(number(spacing, "line")) if exact else None
        left = _tw(number(ind, "left") or number(ind, "start"))
        right = _tw(number(ind, "right") or number(ind, "end"))
        first = _tw(number(ind, "firstLine") - number(ind, "hanging"))
        tabs = [_tw(t.get(_W + "pos")) for t in ppr.iter(_W + "tab")] if ppr is not None else []
        runs = p.findall(_W + "r")
        indent = ""
        if tabs and left > 0:  # tab stops are counted from the edge: reach the first one by a tab, too
            tabs, left, indent = [left, *tabs], 0, f'<hp:tab width="{left}" leader="0" type="1"/>'
        if first < 0:  # in Hangul the first line stands at the left margin and the others further in
            left = max(0, left + first)
        text = "".join(t.text or "" for t in p.iter(_W + "t"))
        parts, biggest = [], 0
        for r in runs:
            words = ""
            for el in r:
                if el.tag == _W + "t":
                    words += escape(_BAD.sub("", el.text or ""))
                elif el.tag == _W + "tab":
                    words += '<hp:tab width="4000" leader="0" type="1"/>'
                elif el.tag == _W + "drawing":
                    parts.append(f'<hp:run charPrIDRef="{self.char(None, 100)}">{self.drawing(el)}<hp:t/></hp:run>')
            if words:
                rpr = r.find(_W + "rPr")
                size = rpr.find(_W + "sz") if rpr is not None else None
                biggest = max(biggest, float(size.get(_W + "val")) * 50 if size is not None else 1000)
                parts.append(f'<hp:run charPrIDRef="{self.char(rpr)}"><hp:t>{indent}{words}</hp:t></hp:run>')
                indent = ""
        if not parts:
            parts.append(f'<hp:run charPrIDRef="{self.char(None, line)}"><hp:t/></hp:run>')
        self.words.append(text)
        shift = max(0, round(0.8 * line - 0.85 * biggest)) if line and biggest and not state["middle"] else 0
        before = max(0, _tw(number(spacing, "before")) + shift - state.get("shift", 0))
        state["shift"] = shift
        align = {"center": "CENTER", "right": "RIGHT", "both": "JUSTIFY"}.get(jc.get(_W + "val") if jc is not None else "", "LEFT")
        wrap = get("wordWrap")
        style = self.para(align, max(0, left), first, max(0, right), before, _tw(number(spacing, "after")), line, tabs,
                          wrap is not None, right < 0)
        new_page = get("pageBreakBefore")
        new_page = int(new_page is not None and new_page.get(_W + "val") not in ("0", "false"))
        return self.p(style, "".join(parts), new_page)

    @staticmethod
    def p(style: int, content: str, new_page: int = 0) -> str:
        return (f'<hp:p id="0" paraPrIDRef="{style}" styleIDRef="0" pageBreak="{new_page}" columnBreak="0" merged="0">'
                f'{content}</hp:p>')

    def write_flow(self, elements, middle: bool = False) -> str:
        out, state = [], {"middle": middle}
        for el in elements:
            if el.tag == _W + "p":
                out.append(self.write_para(el, state))
            elif el.tag == _W + "tbl":
                out.append(self.write_table(el))
                state = {"middle": middle}
        return "".join(out)

    def sub_list(self, content: str, middle: bool = False) -> str:
        return ('<hp:subList id="" textDirection="HORIZONTAL" lineWrap="BREAK" '
                f'vertAlign="{"CENTER" if middle else "TOP"}" linkListIDRef="0" linkListNextIDRef="0" textWidth="0" '
                f'textHeight="0" hasTextRef="0" hasNumRef="0">{content}</hp:subList>')

    # ----------------------------------------------------------------- tables
    def write_table(self, tbl) -> str:
        grid = [_tw(c.get(_W + "w")) for c in tbl.find(_W + "tblGrid")]
        props = tbl.find(_W + "tblPr")
        lines = next(props.iter(_W + "tblBorders"))[0].get(_W + "val") == "single"
        ind = props.find(_W + "tblInd")
        indent = max(0, _tw(ind.get(_W + "w"))) if ind is not None else 0
        side = _tw(next(props.iter(_W + "tblCellMar"))[0].get(_W + "w"))
        rows = tbl.findall(_W + "tr")
        heights = [_tw(next(r.iter(_W + "trHeight")).get(_W + "val")) for r in rows]
        cells: list[list[dict]] = []
        above: dict[int, dict] = {}  # cells reaching down, by column
        for i, tr in enumerate(rows):
            j, row = 0, []
            for tc in tr.findall(_W + "tc"):
                pr = tc.find(_W + "tcPr")
                span, merge, shade = (pr.find(_W + x) for x in ("gridSpan", "vMerge", "shd"))
                n = int(span.get(_W + "val")) if span is not None else 1
                if merge is not None and merge.get(_W + "val") != "restart" and j in above:
                    above[j]["rows"] += 1
                else:
                    cell = {"tc": tc, "row": i, "col": j, "rows": 1, "cols": n, "middle": pr.find(_W + "vAlign") is not None,
                            "fill": shade.get(_W + "fill") if shade is not None else None}
                    row.append(cell)
                    above[j] = cell
                j += n
            cells.append(row)
        body = []
        for row in cells:
            body.append("<hp:tr>")
            for c in row:
                content = self.write_flow(c["tc"], c["middle"])
                body.append(
                    '<hp:tc name="" header="0" hasMargin="1" protect="0" editable="0" dirty="0" '
                    f'borderFillIDRef="{self.fill(lines, c["fill"])}">{self.sub_list(content, c["middle"])}'
                    f'<hp:cellAddr colAddr="{c["col"]}" rowAddr="{c["row"]}"/>'
                    f'<hp:cellSpan colSpan="{c["cols"]}" rowSpan="{c["rows"]}"/>'
                    f'<hp:cellSz width="{sum(grid[c["col"]:c["col"] + c["cols"]])}" '
                    f'height="{sum(heights[c["row"]:c["row"] + c["rows"]])}"/>'
                    f'<hp:cellMargin left="{side}" right="{side}" top="0" bottom="0"/></hp:tc>')
            body.append("</hp:tr>")
        self.ids += 1
        table = (
            f'<hp:tbl id="{self.ids}" zOrder="{self.ids - 1000}" numberingType="TABLE" textWrap="TOP_AND_BOTTOM" '
            'textFlow="BOTH_SIDES" lock="0" dropcapstyle="None" pageBreak="CELL" repeatHeader="0" '
            f'rowCnt="{len(rows)}" colCnt="{len(grid)}" cellSpacing="0" borderFillIDRef="{self.fill(False, None)}" '
            f'noAdjust="0">{self.place(sum(grid), sum(heights), char=True)}'
            f'<hp:inMargin left="{side}" right="{side}" top="0" bottom="0"/>{"".join(body)}</hp:tbl>')
        style = self.para("LEFT", indent, 0, 0, 0, 0, None, [], False, False)
        return self.p(style, f'<hp:run charPrIDRef="{self.char(None, 100)}">{table}<hp:t/></hp:run>')

    # --------------------------------------------------------------- drawings
    @staticmethod
    def place(width: int, height: int, x: int = 0, y: int = 0, char: bool = False) -> str:
        rel = 'vertRelTo="PARA" horzRelTo="COLUMN"' if char else 'vertRelTo="PAPER" horzRelTo="PAPER"'
        return (f'<hp:sz width="{width}" widthRelTo="ABSOLUTE" height="{height}" heightRelTo="ABSOLUTE" protect="0"/>'
                f'<hp:pos treatAsChar="{int(char)}" affectLSpacing="0" flowWithText="{int(char)}" '
                f'allowOverlap="{int(not char)}" holdAnchorAndSO="0" {rel} vertAlign="TOP" horzAlign="LEFT" '
                f'vertOffset="{y}" horzOffset="{x}"/><hp:outMargin left="0" right="0" top="0" bottom="0"/>')

    def drawing(self, el) -> str:
        frame = el[0]
        extent = frame.find(_WP + "extent")
        w, h = max(1, _emu(extent.get("cx"))), max(1, _emu(extent.get("cy")))
        char = frame.tag == _WP + "inline"
        x = y = 0
        if not char:
            x, y = (max(0, _emu(frame.find(_WP + f"position{a}")[0].text)) for a in "HV")
        behind = not char and frame.get("behindDoc") == "1"
        wrap = "TOP_AND_BOTTOM" if char else "BEHIND_TEXT" if behind else "IN_FRONT_OF_TEXT"
        self.ids += 1
        start = (f'id="{self.ids}" zOrder="{self.ids - 1000}" numberingType="PICTURE" textWrap="{wrap}" '
                 f'textFlow="BOTH_SIDES" lock="0" dropcapstyle="None" href="" groupLevel="0" instid="{self.ids + 100000}"')
        unit = " ".join(f'e{i}="{int(i in (1, 5))}"' for i in range(1, 7))
        shape = (f'<hp:offset x="0" y="0"/><hp:orgSz width="{w}" height="{h}"/><hp:curSz width="{w}" height="{h}"/>'
                 f'<hp:flip horizontal="0" vertical="0"/><hp:rotationInfo angle="0" centerX="{w // 2}" centerY="{h // 2}" '
                 f'rotateimage="1"/><hp:renderingInfo><hc:transMatrix {unit}/><hc:scaMatrix {unit}/><hc:rotMatrix {unit}/>'
                 '</hp:renderingInfo>')
        corners = (f'<hc:pt0 x="0" y="0"/><hc:pt1 x="{w}" y="0"/><hc:pt2 x="{w}" y="{h}"/><hc:pt3 x="0" y="{h}"/>')
        place = self.place(w, h, x, y, char)
        content = next(el.iter(_W + "txbxContent"), None)
        if content is not None:
            inner = self.sub_list(self.write_flow(content))
            return (f'<hp:rect {start} ratio="0">{shape}<hp:lineShape color="#000000" width="0" style="NONE" endCap="FLAT" '
                    'headStyle="NORMAL" tailStyle="NORMAL" headfill="1" tailfill="1" headSz="SMALL_SMALL" '
                    'tailSz="SMALL_SMALL" outlineStyle="NORMAL" alpha="0"/><hp:shadow type="NONE" color="#B2B2B2" '
                    f'offsetX="0" offsetY="0" alpha="0"/><hp:drawText lastWidth="{w}" name="" editable="0">{inner}'
                    f'<hp:textMargin left="0" right="0" top="0" bottom="0"/></hp:drawText>{corners}{place}</hp:rect>')
        name, _, _, dw, dh = self.picture(next(el.iter(_A + "blip")).get(_REL + "embed"))
        return (f'<hp:pic {start} reverse="0">{shape}<hc:img binaryItemIDRef="{name}" bright="0" contrast="0" '
                f'effect="REAL_PIC" alpha="0"/><hp:imgRect>{corners}</hp:imgRect><hp:imgClip left="0" right="{dw}" top="0" '
                f'bottom="{dh}"/><hp:inMargin left="0" right="0" top="0" bottom="0"/><hp:imgDim dimwidth="{dw}" '
                f'dimheight="{dh}"/><hp:effects/>{place}</hp:pic>')

    def picture(self, rid: str) -> tuple:
        if rid not in self.pictures:
            part = self.doc.part.related_parts[rid]
            data, image = part.blob, part.image
            kind = "jpg" if data[:2] == b"\xff\xd8" else "png"
            self.pictures[rid] = (f"image{len(self.pictures) + 1}", kind, data, image.px_width * 75, image.px_height * 75)
        return self.pictures[rid]

    # --------------------------------------------------------------- the file
    def write(self) -> bytes:
        parts, group = [], []
        for el in self.doc.element.body:
            ends = el if el.tag == _W + "sectPr" else el.find(f"{_W}pPr/{_W}sectPr")
            if el.tag != _W + "sectPr":
                group.append(el)
            if ends is not None:
                parts.append((ends, group))
                group = []
        sections = []
        for props, elements in parts:
            size, margin = props.find(_W + "pgSz"), props.find(_W + "pgMar")
            content = self.write_flow(elements) or self.p(0, '<hp:run charPrIDRef="0"><hp:t/></hp:run>')
            w, h = (_tw(size.get(_W + k)) for k in "wh")
            m = {k: _tw(margin.get(_W + k)) for k in ("left", "right", "top", "bottom")}
            page = re.sub(r"<hp:pagePr .*?</hp:pagePr>",
                          f'<hp:pagePr landscape="WIDELY" width="{w}" height="{h}" gutterType="LEFT_ONLY"><hp:margin header="0" '
                          f'footer="0" gutter="0" left="{m["left"]}" right="{m["right"]}" top="{m["top"]}" '
                          f'bottom="{m["bottom"]}"/></hp:pagePr>', self.section, flags=re.S)
            start, setup = re.match(r"(.*?<hs:sec [^>]*>).*?(<hp:secPr .*?</hp:secPr>.*?</hp:ctrl>)", page, re.S).groups()
            # the settings of a section live in its first paragraph, in letters as small as the rest of it
            small = re.search(r'<hp:run charPrIDRef="(\d+)"', content).group(1)
            content = re.sub(r'(<hp:p [^>]*?pageBreak=")\d("[^>]*>)',
                             lambda k: f'{k[1]}0{k[2]}<hp:run charPrIDRef="{small}">{setup}</hp:run>', content, count=1)
            sections.append(f"{start}{content}</hs:sec>")
        return self.pack(sections)

    def pack(self, sections: list[str]) -> bytes:
        head = re.sub(r'secCnt="\d+"', f'secCnt="{len(sections)}"', self.head)
        n = self.fonts.first + len(self.fonts.items)
        head = re.sub(r'fontCnt="\d+"', f'fontCnt="{n}"', head).replace("</hh:fontface>", self.fonts.xml() + "</hh:fontface>")
        for name, pool in (("charProperties", self.chars), ("paraProperties", self.paras),
                           ("tabProperties", self.tabs), ("borderFills", self.fills)):
            total = len(pool.items) + int(re.search(rf'<hh:{name} itemCnt="(\d+)"', head).group(1))
            head = re.sub(rf'(<hh:{name} itemCnt=)"\d+"', rf'\1"{total}"', head)
            head = head.replace(f"</hh:{name}>", pool.xml() + f"</hh:{name}>")
        listing = self.files["Contents/content.hpf"].decode()
        item = re.search(r'<opf:item id="section0"[^>]*/>', listing).group(0)
        ref = re.search(r'<opf:itemref idref="section0"[^>]*/>', listing).group(0)
        numbers = range(len(sections))
        types = {"png": "image/png", "jpg": "image/jpeg"}
        listing = listing.replace(item, "".join(item.replace("section0", f"section{i}") for i in numbers) + "".join(
            f'<opf:item id="{name}" href="BinData/{name}.{kind}" media-type="{types[kind]}" isEmbeded="1"/>'
            for name, kind, *_ in self.pictures.values()))
        listing = listing.replace(ref, "".join(ref.replace("section0", f"section{i}") for i in numbers))
        files = {**self.files, "Contents/header.xml": head.encode(), "Contents/content.hpf": listing.encode(),
                 "Preview/PrvText.txt": "\r\n".join(w for w in self.words if w)[:1000].encode()}
        files |= {f"Contents/section{i}.xml": s.encode() for i, s in enumerate(sections)}
        files |= {f"BinData/{name}.{kind}": data for name, kind, data, *_ in self.pictures.values()}
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("mimetype", files.pop("mimetype"), zipfile.ZIP_STORED)
            for name, data in files.items():
                z.writestr(name, data)
        return out.getvalue()


def from_word(doc) -> bytes:
    """The HWPX file for a python-docx document."""
    return _Writer(doc).write()
