"""Local DOCX rendering. Drawing and Word helpers adapted from
ohos-xts-auto-reporter/scripts/waiver_docx.py (MIT, copyright 2026 Juniar).
"""

from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from PIL import Image, ImageDraw, ImageFont

MONO = next(
    (
        str(p)
        for p in [
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
            Path("/mnt/c/Windows/Fonts/consola.ttf"),
        ]
        if p.is_file()
    ),
    None,
)
CJK = next(
    (
        str(p)
        for p in [
            Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
            Path.home() / ".fonts/msyh.ttc",
            Path("/mnt/c/Windows/Fonts/msyh.ttc"),
        ]
        if p.is_file()
    ),
    None,
)
BODY_CN = "微软雅黑"
BODY_EN = "Calibri"
CODE_FONT = "Consolas"


def _is_cjk(ch: str) -> bool:
    return ord(ch) > 0x2E7F


class FontPair:
    def __init__(self, size: int, mono_size: int | None = None):
        self.mono = (
            ImageFont.truetype(MONO, mono_size or size) if MONO else ImageFont.load_default()
        )
        self.cjk = ImageFont.truetype(CJK, size) if CJK else self.mono
        self.mono_size = mono_size or size
        self.size = size

    def measure(self, text: str) -> int:
        w = 0
        for ch in text:
            f = self.cjk if _is_cjk(ch) else self.mono
            w += f.getlength(ch)
        return int(w)

    def draw(self, draw: ImageDraw.ImageDraw, x: int, y: int, text: str, fill):
        for ch in text:
            f = self.cjk if _is_cjk(ch) else self.mono
            draw.text((x, y), ch, font=f, fill=fill)
            x += f.getlength(ch)


def render_block(
    lines: list[tuple[int, str]],
    header: str,
    out: Path,
    highlight: int | None = None,
    max_chars: int = 120,
    font_size: int = 15,
) -> Path:
    """渲染代码/日志块为 PNG。lines: [(行号, 文本)]。"""
    fp = FontPair(font_size)
    header_fp = FontPair(14)
    disp = []
    for no, text in lines:
        text = text.rstrip("\n").replace("\t", "    ")
        if len(text) > max_chars:
            text = text[: max_chars - 1] + "…"
        disp.append((no, text))
    line_h = int(font_size * 1.55)
    num_w = max([fp.mono.getlength(str(no)) for no, _ in disp] + [30])
    content_w = max([fp.measure(t) for _, t in disp] + [400])
    width = int(min(1900, max(760, num_w + content_w + 70)))
    height = 44 + line_h * len(disp) + 18
    img = Image.new("RGB", (width, height), "#FBFBFB")
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, width, 36], fill="#2F3A45")
    header_fp.draw(d, 14, 8, header, "#FFFFFF")
    y = 44
    for no, text in disp:
        if highlight is not None and no == highlight:
            d.rectangle([0, y - 2, width, y + line_h - 2], fill="#FFF1B8")
        d.text((14, y), str(no), font=fp.mono, fill="#9AA4AE")
        fp.draw(d, int(14 + num_w + 14), y, text, "#1F2933")
        y += line_h
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


def set_cell_bg(cell, hex_color: str):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color)
    tcPr.append(shd)


def set_run_font(run, size=10.5, bold=False, color=None, mono=False):
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.name = CODE_FONT if mono else BODY_EN
    rPr = run._element.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.append(rFonts)
    rFonts.set(qn("w:eastAsia"), BODY_CN)
    rFonts.set(qn("w:ascii"), CODE_FONT if mono else BODY_EN)
    rFonts.set(qn("w:hAnsi"), CODE_FONT if mono else BODY_EN)
    if color:
        run.font.color.rgb = RGBColor(*color)


def add_para(
    doc,
    text="",
    size=10.5,
    bold=False,
    color=None,
    mono=False,
    space_before=2,
    space_after=4,
    align=None,
    indent=0,
):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(space_before)
    p.paragraph_format.space_after = Pt(space_after)
    p.paragraph_format.line_spacing = 1.25
    if indent:
        p.paragraph_format.first_line_indent = Cm(indent)
    if align is not None:
        p.alignment = align
    if text:
        run = p.add_run(text)
        set_run_font(run, size=size, bold=bold, color=color, mono=mono)
    return p


def add_heading(doc, text, level=1):
    h = doc.add_heading(level=level)
    h.paragraph_format.space_before = Pt(12 if level == 1 else 8)
    h.paragraph_format.space_after = Pt(6)
    run = h.add_run(text)
    set_run_font(run, size=16 if level == 1 else 13, bold=True, color=(0x1B, 0x3A, 0x5C))
    return h


def add_caption(doc, text):
    p = add_para(
        doc,
        text,
        size=8.5,
        color=(0x5A, 0x66, 0x72),
        align=WD_ALIGN_PARAGRAPH.CENTER,
        space_after=8,
    )
    return p


def add_table(doc, headers, rows, widths=None, font_size=9, header_bg="DCE6F1"):
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.autofit = False
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    trPr = t.rows[0]._tr.get_or_add_trPr()
    tblHeader = OxmlElement("w:tblHeader")
    trPr.append(tblHeader)
    hdr = t.rows[0].cells
    for i, htext in enumerate(headers):
        hdr[i].text = ""
        p = hdr[i].paragraphs[0]
        run = p.add_run(htext)
        set_run_font(run, size=font_size, bold=True)
        set_cell_bg(hdr[i], header_bg)
    for row in rows:
        cells = t.add_row().cells
        for i, val in enumerate(row):
            cells[i].text = ""
            p = cells[i].paragraphs[0]
            run = p.add_run(str(val))
            set_run_font(run, size=font_size, mono=False)
    if widths:
        for row in t.rows:
            for i, w in enumerate(widths):
                row.cells[i].width = Cm(w)
    return t


def add_page_number_footer(section):
    footer = section.footer
    p = footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run("第 ")
    set_run_font(run, size=8, color=(0x66, 0x66, 0x66))
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    p._p.append(fld)
    run2 = p.add_run(" 页 / 共 ")
    set_run_font(run2, size=8, color=(0x66, 0x66, 0x66))
    fld2 = OxmlElement("w:fldSimple")
    fld2.set(qn("w:instr"), "NUMPAGES")
    p._p.append(fld2)
    run3 = p.add_run(" 页")
    set_run_font(run3, size=8, color=(0x66, 0x66, 0x66))


def add_header(section, text):
    header = section.header
    p = header.paragraphs[0]
    p.text = ""
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = p.add_run(text)
    set_run_font(run, size=8, color=(0x7A, 0x86, 0x92))


def build_doc(folder, module, suites, meta, cause, reason):
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = Cm(2)
    add_header(sec, f"{module} · 豁免说明草稿")
    add_page_number_footer(sec)
    doc.core_properties.author = "DebugLoop"
    doc.core_properties.title = f"{module} 测试豁免说明"
    rows = [item for group in suites.values() for item in group]
    add_para(doc, "OpenHarmony 兼容性测试", size=12, bold=True, space_before=16)
    add_para(doc, "豁免说明草稿", size=24, bold=True, color=(20, 54, 98))
    add_para(doc, module, size=14)
    add_table(
        doc,
        ["项目", "内容"],
        [
            ["测试分类", meta.category],
            ["设备代号", meta.device or "待补充"],
            ["系统版本", meta.version or "待补充"],
            ["报告标识", meta.report or "待补充"],
            ["覆盖范围", f"{len(suites)} 个套件，共 {len(rows)} 条异常记录"],
        ],
        widths=[4, 13],
    )
    add_heading(doc, "结论摘要")
    add_para(doc, cause)
    add_heading(doc, "测试环境与执行报告")
    add_para(doc, meta.environment or "待补充测试环境及复现步骤")
    add_heading(doc, "失败用例清单")
    add_table(
        doc,
        ["套件", "用例", "报告结果"],
        [[item["suite"], item["name"], item["status"]] for item in rows],
        widths=[6, 8, 3],
    )
    for suite, items in suites.items():
        doc.add_page_break()
        add_heading(doc, f"套件分析 · {suite}")
        for item in items:
            add_heading(doc, item["name"], 2)
            add_para(doc, item["reason"] or "报告未提供断言正文，请核对执行日志。")
            for kind in ("log", "code"):
                shot = item["shots"].get(kind)
                label = "用例日志" if kind == "log" else "源码定位"
                if shot:
                    doc.add_picture(str(folder / shot), width=Cm(16))
                    add_caption(doc, f"{label} · {shot}")
                else:
                    add_para(doc, f"{label}待补充")
        add_heading(doc, "根因与定性", 2)
        add_para(doc, cause)
        add_heading(doc, "申请豁免理由", 2)
        add_para(doc, reason)
    add_heading(doc, "举证材料与用例对应关系")
    add_table(
        doc,
        ["用例", "佐证及定位"],
        [[item["name"], "\n".join(item["refs"])] for item in rows],
        widths=[6, 11],
    )
    add_heading(doc, "结论与申请")
    add_para(doc, reason)
    add_para(doc, "本材料仅供复核，尚未向平台提交。")
    add_heading(doc, "附录 · 报告摘录")
    for item in rows:
        add_para(doc, item["excerpt"], size=9, mono=True)
    doc.save(folder / f"{module}-豁免说明.docx")
