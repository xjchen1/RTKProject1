"""Convert the existing Markdown stage report into a polished Word document.

This is a packaging step only: the Markdown report remains the source of truth.
The builder preserves its text, tables, figures, and local appendix references.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Iterable

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.shared import Inches, Pt, RGBColor, Twips


ROOT = Path(__file__).resolve().parent
REPORT_DIR = ROOT / "outputs/环形道/revised_analysis"
MARKDOWN = REPORT_DIR / "环形道电子地图匹配阶段性研究进展报告.md"
OUTPUT = REPORT_DIR / "环形道电子地图匹配阶段性研究进展报告.docx"
TABLE_GEOMETRY_DIR = Path(
    "/Users/chenxingjian/.codex/plugins/cache/openai-primary-runtime/"
    "documents/26.819.11345/skills/documents/scripts"
)
sys.path.insert(0, str(TABLE_GEOMETRY_DIR))
from table_geometry import apply_table_geometry, column_widths_from_weights  # noqa: E402


BASE_FONT = "Calibri"
CJK_FONT = "Arial Unicode MS"
BLUE = RGBColor(46, 116, 181)
DARK_BLUE = RGBColor(31, 77, 120)
INK_BLUE = RGBColor(11, 37, 69)
GRAY = RGBColor(90, 90, 90)
LIGHT_GRAY = "F2F4F7"
CALLOUT_FILL = "F4F6F9"
TABLE_BORDER = "B7C4D1"


def set_font(run, *, name: str = BASE_FONT, size: float | None = None,
             color: RGBColor | None = None, bold: bool | None = None,
             italic: bool | None = None, underline: bool | None = None,
             east_asia: str = CJK_FONT) -> None:
    run.font.name = name
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.get_or_add_rFonts()
    rfonts.set(qn("w:ascii"), name)
    rfonts.set(qn("w:hAnsi"), name)
    rfonts.set(qn("w:eastAsia"), east_asia)
    rfonts.set(qn("w:cs"), name)
    if size is not None:
        run.font.size = Pt(size)
    if color is not None:
        run.font.color.rgb = color
    if bold is not None:
        run.bold = bold
    if italic is not None:
        run.italic = italic
    if underline is not None:
        run.underline = underline


def set_style_font(style, *, name: str = BASE_FONT, size: float | None = None,
                   color: RGBColor | None = None, bold: bool | None = None,
                   italic: bool | None = None, east_asia: str = CJK_FONT) -> None:
    style.font.name = name
    rpr = style._element.get_or_add_rPr()
    rfonts = rpr.get_or_add_rFonts()
    rfonts.set(qn("w:ascii"), name)
    rfonts.set(qn("w:hAnsi"), name)
    rfonts.set(qn("w:eastAsia"), east_asia)
    rfonts.set(qn("w:cs"), name)
    if size is not None:
        style.font.size = Pt(size)
    if color is not None:
        style.font.color.rgb = color
    if bold is not None:
        style.font.bold = bold
    if italic is not None:
        style.font.italic = italic


def ensure_style(doc: Document, name: str, style_type=WD_STYLE_TYPE.PARAGRAPH):
    try:
        return doc.styles[name]
    except KeyError:
        return doc.styles.add_style(name, style_type)


def set_cell_shading(cell, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def set_cell_borders(cell, color: str = TABLE_BORDER, size: str = "4") -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    borders = tc_pr.find(qn("w:tcBorders"))
    if borders is None:
        borders = OxmlElement("w:tcBorders")
        tc_pr.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        tag = qn(f"w:{edge}")
        element = borders.find(tag)
        if element is None:
            element = OxmlElement(f"w:{edge}")
            borders.append(element)
        element.set(qn("w:val"), "single")
        element.set(qn("w:sz"), size)
        element.set(qn("w:space"), "0")
        element.set(qn("w:color"), color)


def set_table_borders(table, color: str = TABLE_BORDER, size: str = "4") -> None:
    tbl_pr = table._tbl.tblPr
    borders = tbl_pr.find(qn("w:tblBorders"))
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        tbl_pr.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        tag = qn(f"w:{edge}")
        element = borders.find(tag)
        if element is None:
            element = OxmlElement(f"w:{edge}")
            borders.append(element)
        element.set(qn("w:val"), "single")
        element.set(qn("w:sz"), size)
        element.set(qn("w:space"), "0")
        element.set(qn("w:color"), color)


def set_repeat_header(row) -> None:
    tr_pr = row._tr.get_or_add_trPr()
    if tr_pr.find(qn("w:tblHeader")) is None:
        tr_pr.append(OxmlElement("w:tblHeader"))


def set_cant_split(row) -> None:
    tr_pr = row._tr.get_or_add_trPr()
    if tr_pr.find(qn("w:cantSplit")) is None:
        tr_pr.append(OxmlElement("w:cantSplit"))


def set_paragraph_shading(paragraph, fill: str) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    shd = p_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        p_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def set_left_border(paragraph, color: str = "2E74B5", size: str = "18") -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    borders = p_pr.find(qn("w:pBdr"))
    if borders is None:
        borders = OxmlElement("w:pBdr")
        p_pr.append(borders)
    left = borders.find(qn("w:left"))
    if left is None:
        left = OxmlElement("w:left")
        borders.append(left)
    left.set(qn("w:val"), "single")
    left.set(qn("w:sz"), size)
    left.set(qn("w:space"), "8")
    left.set(qn("w:color"), color)


def add_page_field(paragraph) -> None:
    run = paragraph.add_run()
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " PAGE "
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    text = OxmlElement("w:t")
    text.text = "1"
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.extend([fld_begin, instr, fld_sep, text, fld_end])
    set_font(run, size=9, color=GRAY)


def clear_paragraph(paragraph) -> None:
    for child in list(paragraph._p):
        if child.tag != qn("w:pPr"):
            paragraph._p.remove(child)


def add_hyperlink(paragraph, text: str, target: str) -> None:
    if target.startswith("http://") or target.startswith("https://"):
        url = target
    else:
        path = (MARKDOWN.parent / target).resolve()
        url = path.as_uri() if path.exists() else target
    rid = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), rid)
    new_run = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "2E74B5")
    rpr.append(color)
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    rpr.append(underline)
    rfonts = OxmlElement("w:rFonts")
    rfonts.set(qn("w:ascii"), BASE_FONT)
    rfonts.set(qn("w:hAnsi"), BASE_FONT)
    rfonts.set(qn("w:eastAsia"), CJK_FONT)
    rpr.append(rfonts)
    new_run.append(rpr)
    text_node = OxmlElement("w:t")
    text_node.text = text
    new_run.append(text_node)
    hyperlink.append(new_run)
    paragraph._p.append(hyperlink)


INLINE_TOKEN = re.compile(r"(\[[^\]]+\]\([^\)]+\)|\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)")


def add_inline_runs(paragraph, text: str, *, size: float = 11,
                    color: RGBColor | None = None) -> None:
    """Render the small Markdown inline subset used by the report."""
    pos = 0
    for match in INLINE_TOKEN.finditer(text):
        if match.start() > pos:
            run = paragraph.add_run(text[pos:match.start()])
            set_font(run, size=size, color=color)
        token = match.group(0)
        if token.startswith("["):
            m = re.match(r"\[([^\]]+)\]\(([^\)]+)\)", token)
            if m:
                add_hyperlink(paragraph, m.group(1), m.group(2))
        elif token.startswith("**"):
            run = paragraph.add_run(token[2:-2])
            set_font(run, size=size, color=color, bold=True)
        elif token.startswith("`"):
            run = paragraph.add_run(token[1:-1])
            set_font(run, name="Consolas", size=size - 0.3, color=color)
        else:
            run = paragraph.add_run(token[1:-1])
            set_font(run, size=size, color=color, italic=True)
        pos = match.end()
    if pos < len(text):
        run = paragraph.add_run(text[pos:])
        set_font(run, size=size, color=color)


def latex_to_text(text: str) -> str:
    replacements = {
        r"\operatorname{sign}": "sign",
        r"\mathrm{signed}": "signed",
        r"\mathrm{match}": "match",
        r"\times": "×",
        r"\perp": "⊥",
        r"\left": "",
        r"\right": "",
        r"\,": " ",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    text = text.replace("_{", "_").replace("}", "")
    text = text.replace("\\", "")
    return re.sub(r"\s+", " ", text).strip()


def add_equation(doc: Document, equation: str) -> None:
    p = doc.add_paragraph(style="Equation")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(latex_to_text(equation))
    set_font(run, name="Consolas", size=10, color=INK_BLUE)


def add_callout(doc: Document, text: str) -> None:
    p = doc.add_paragraph(style="Callout")
    set_paragraph_shading(p, CALLOUT_FILL)
    set_left_border(p)
    add_inline_runs(p, text, size=10.5, color=INK_BLUE)


def widths_for_columns(count: int) -> list[int]:
    weights = {
        2: [1.75, 4.75],
        3: [1.35, 2.575, 2.575],
        4: [1.25, 1.75, 1.75, 1.75],
        5: [1.15, 1.35, 1.35, 1.35, 1.3],
        6: [1.0, 0.85, 1.25, 1.25, 1.3, 1.0],
        7: [0.85, 1.0, 1.25, 1.05, 1.05, 1.05, 1.25],
        8: [0.75, 0.95, 0.7, 1.15, 1.15, 1.15, 1.15, 1.05],
    }.get(count)
    if weights is None:
        weights = [1.0] * count
    return column_widths_from_weights(weights, 9360)


def add_table(doc: Document, headers: list[str], rows: list[list[str]]) -> None:
    count = len(headers)
    table = doc.add_table(rows=1, cols=count)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    widths = widths_for_columns(count)
    header = table.rows[0]
    set_repeat_header(header)
    set_cant_split(header)
    for idx, text in enumerate(headers):
        cell = header.cells[idx]
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        set_cell_shading(cell, LIGHT_GRAY)
        set_cell_borders(cell)
        paragraph = cell.paragraphs[0]
        clear_paragraph(paragraph)
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.space_after = Pt(0)
        paragraph.paragraph_format.line_spacing = 1.0
        run = paragraph.add_run(text)
        set_font(run, size=8.4 if count >= 7 else 8.8, color=INK_BLUE, bold=True)
    for values in rows:
        row = table.add_row()
        set_cant_split(row)
        for idx, text in enumerate(values):
            cell = row.cells[idx]
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            set_cell_borders(cell)
            paragraph = cell.paragraphs[0]
            clear_paragraph(paragraph)
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            paragraph.paragraph_format.space_after = Pt(0)
            paragraph.paragraph_format.line_spacing = 1.0
            add_inline_runs(paragraph, text, size=8.0 if count >= 7 else 8.4)
    apply_table_geometry(table, widths, table_width_dxa=9360, indent_dxa=120)
    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_after = Pt(2)


def parse_table(lines: list[str], start: int) -> tuple[list[str], list[list[str]], int]:
    def split_row(line: str) -> list[str]:
        value = line.strip()
        if value.startswith("|"):
            value = value[1:]
        if value.endswith("|"):
            value = value[:-1]
        # A pipe inside backticks is literal Markdown content (for example
        # ``|d⊥|``) and must not create a new table column.
        parts: list[str] = []
        current: list[str] = []
        in_code = False
        for char in value:
            if char == "`":
                in_code = not in_code
                current.append(char)
            elif char == "|" and not in_code:
                parts.append("".join(current).strip())
                current = []
            else:
                current.append(char)
        parts.append("".join(current).strip())
        return parts

    headers = split_row(lines[start])
    i = start + 2  # skip the separator row
    rows: list[list[str]] = []
    while i < len(lines) and lines[i].strip().startswith("|"):
        values = split_row(lines[i])
        if len(values) == len(headers):
            rows.append(values)
        i += 1
    return headers, rows, i


def is_table_start(lines: list[str], i: int) -> bool:
    if i + 1 >= len(lines):
        return False
    return (
        lines[i].strip().startswith("|")
        and "|" in lines[i].strip()[1:]
        and bool(re.match(r"^\s*\|?\s*:?-{3,}:?", lines[i + 1]))
    )


def style_document(doc: Document) -> None:
    normal = doc.styles["Normal"]
    set_style_font(normal, size=11)
    normal.paragraph_format.space_before = Pt(0)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.10
    normal.paragraph_format.widow_control = True

    h1 = doc.styles["Heading 1"]
    set_style_font(h1, size=16, color=BLUE, bold=True)
    h1.paragraph_format.space_before = Pt(16)
    h1.paragraph_format.space_after = Pt(8)
    h1.paragraph_format.line_spacing = 1.0
    h1.paragraph_format.keep_with_next = True

    h2 = doc.styles["Heading 2"]
    set_style_font(h2, size=13, color=BLUE, bold=True)
    h2.paragraph_format.space_before = Pt(12)
    h2.paragraph_format.space_after = Pt(6)
    h2.paragraph_format.line_spacing = 1.0
    h2.paragraph_format.keep_with_next = True

    h3 = doc.styles["Heading 3"]
    set_style_font(h3, size=12, color=DARK_BLUE, bold=True)
    h3.paragraph_format.space_before = Pt(8)
    h3.paragraph_format.space_after = Pt(4)
    h3.paragraph_format.line_spacing = 1.0
    h3.paragraph_format.keep_with_next = True

    title = ensure_style(doc, "Report Title")
    set_style_font(title, size=23, color=INK_BLUE, bold=True)
    title.paragraph_format.space_before = Pt(0)
    title.paragraph_format.space_after = Pt(4)
    title.paragraph_format.keep_with_next = True

    subtitle = ensure_style(doc, "Report Subtitle")
    set_style_font(subtitle, size=12.5, color=GRAY)
    subtitle.paragraph_format.space_before = Pt(0)
    subtitle.paragraph_format.space_after = Pt(12)
    subtitle.paragraph_format.keep_with_next = True

    metadata = ensure_style(doc, "Metadata")
    set_style_font(metadata, size=9.5, color=GRAY)
    metadata.paragraph_format.space_before = Pt(0)
    metadata.paragraph_format.space_after = Pt(2)
    metadata.paragraph_format.line_spacing = 1.0

    caption = ensure_style(doc, "Figure Caption")
    set_style_font(caption, size=9, color=GRAY)
    caption.font.italic = True
    caption.paragraph_format.space_before = Pt(2)
    caption.paragraph_format.space_after = Pt(6)
    caption.paragraph_format.keep_with_next = False

    callout = ensure_style(doc, "Callout")
    set_style_font(callout, size=10.5, color=INK_BLUE)
    callout.paragraph_format.left_indent = Inches(0.18)
    callout.paragraph_format.right_indent = Inches(0.10)
    callout.paragraph_format.space_before = Pt(4)
    callout.paragraph_format.space_after = Pt(8)
    callout.paragraph_format.line_spacing = 1.10
    callout.paragraph_format.keep_together = True

    equation = ensure_style(doc, "Equation")
    set_style_font(equation, name="Consolas", size=10, color=INK_BLUE)
    equation.paragraph_format.space_before = Pt(3)
    equation.paragraph_format.space_after = Pt(6)
    equation.paragraph_format.keep_together = True

    for style_name in ("List Bullet", "List Bullet 2", "List Number", "List Number 2"):
        try:
            style = doc.styles[style_name]
        except KeyError:
            continue
        set_style_font(style, size=11)
        style.paragraph_format.left_indent = Inches(0.5)
        style.paragraph_format.first_line_indent = Inches(-0.25)
        style.paragraph_format.space_after = Pt(8)
        style.paragraph_format.line_spacing = 1.167


def setup_page(doc: Document) -> None:
    for section in doc.sections:
        section.page_width = Inches(8.5)
        section.page_height = Inches(11)
        section.top_margin = Inches(1.0)
        section.bottom_margin = Inches(1.0)
        section.left_margin = Inches(1.0)
        section.right_margin = Inches(1.0)
        section.header_distance = Inches(0.492)
        section.footer_distance = Inches(0.492)

        header = section.header
        hp = header.paragraphs[0]
        clear_paragraph(hp)
        hp.alignment = WD_ALIGN_PARAGRAPH.LEFT
        hp.paragraph_format.space_after = Pt(0)
        r = hp.add_run("环形道 GNSS 轨迹电子地图匹配")
        set_font(r, size=8.5, color=GRAY)
        r2 = hp.add_run("    |    阶段性研究进展")
        set_font(r2, size=8.5, color=GRAY)

        footer = section.footer
        fp = footer.paragraphs[0]
        clear_paragraph(fp)
        fp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        fp.paragraph_format.space_before = Pt(0)
        r = fp.add_run("阶段性研究进展  |  第 ")
        set_font(r, size=9, color=GRAY)
        add_page_field(fp)
        r = fp.add_run(" 页")
        set_font(r, size=9, color=GRAY)


def add_metadata_table(doc: Document, items: Iterable[tuple[str, str]]) -> None:
    rows = list(items)
    table = doc.add_table(rows=len(rows) + 1, cols=2)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    widths = column_widths_from_weights([1.35, 5.15], 9360)
    header = table.rows[0]
    set_repeat_header(header)
    set_cant_split(header)
    for idx, text in enumerate(("字段", "内容")):
        cell = header.cells[idx]
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        set_cell_shading(cell, LIGHT_GRAY)
        set_cell_borders(cell, color="D8E1EA", size="3")
        paragraph = cell.paragraphs[0]
        clear_paragraph(paragraph)
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.space_after = Pt(0)
        paragraph.paragraph_format.line_spacing = 1.0
        run = paragraph.add_run(text)
        set_font(run, size=9.2, color=INK_BLUE, bold=True)
    for row, (label, value) in zip(table.rows[1:], rows):
        set_cant_split(row)
        for idx, text in enumerate((label, value)):
            cell = row.cells[idx]
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            set_cell_borders(cell, color="D8E1EA", size="3")
            if idx == 0:
                set_cell_shading(cell, LIGHT_GRAY)
            paragraph = cell.paragraphs[0]
            clear_paragraph(paragraph)
            paragraph.paragraph_format.space_after = Pt(0)
            paragraph.paragraph_format.line_spacing = 1.0
            run = paragraph.add_run(text)
            set_font(run, size=9.2, color=INK_BLUE if idx == 0 else GRAY,
                     bold=(idx == 0))
    apply_table_geometry(table, widths, table_width_dxa=9360, indent_dxa=120)
    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_after = Pt(4)


def add_image(doc: Document, image_path: Path, alt: str) -> None:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(2)
    p.paragraph_format.keep_with_next = True
    run = p.add_run()
    inline = run.add_picture(str(image_path), width=Inches(6.15))
    inline._inline.docPr.set("descr", alt)
    inline._inline.docPr.set("title", alt)


def add_caption(doc: Document, text: str) -> None:
    p = doc.add_paragraph(style="Figure Caption")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    add_inline_runs(p, text, size=9, color=GRAY)


def add_paragraph(doc: Document, text: str, *, style: str = "Normal",
                  size: float = 11, color: RGBColor | None = None) -> None:
    p = doc.add_paragraph(style=style)
    p.paragraph_format.widow_control = True
    add_inline_runs(p, text, size=size, color=color)


def add_list_item(doc: Document, text: str, numbered: bool = False) -> None:
    style = "List Number" if numbered else "List Bullet"
    p = doc.add_paragraph(style=style)
    p.paragraph_format.widow_control = True
    add_inline_runs(p, text, size=11)


def build_document() -> Path:
    lines = MARKDOWN.read_text(encoding="utf-8").splitlines()
    doc = Document()
    style_document(doc)
    setup_page(doc)
    doc.core_properties.title = "环形道 GNSS 轨迹电子地图匹配误差空间特征分析与轨道结构假设验证阶段进展"
    doc.core_properties.subject = "环形道电子地图匹配实验阶段性研究进展"
    doc.core_properties.author = "RTKProject1"
    doc.core_properties.keywords = "GNSS, 电子地图匹配, signed cross-track, 航向差, 环形道"

    # Title block. The Markdown remains the source of truth; the metadata is
    # rearranged only for Word readability.
    title_line = next(line for line in lines if line.startswith("# "))
    title_text = title_line[2:].strip()
    p = doc.add_paragraph(style="Report Title")
    add_inline_runs(p, title_text, size=23, color=INK_BLUE)
    p = doc.add_paragraph(style="Report Subtitle")
    add_inline_runs(p, "阶段性研究进展报告 · 面向组会/导师讨论", size=12.5, color=GRAY)
    add_metadata_table(
        doc,
        [
            ("文档定位", "阶段性研究进展报告，不是论文最终稿"),
            ("数据版本", "环形道正式运动段重算结果"),
            ("正式闭环长度", "8354.0688 m"),
            ("报告范围", "signed d⊥ 空间分析、符号方向审计、轨迹航向差分析与 C05/C06 局部几何核查"),
        ],
    )

    # Skip the Markdown title and its front-matter metadata; they are rendered
    # in the dedicated title block above.
    i = 0
    while i < len(lines) and not lines[i].startswith("## 摘要"):
        i += 1

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue

        if stripped.startswith("## "):
            heading = stripped[3:].strip()
            if heading.startswith("9. 附录"):
                doc.add_page_break()
            p = doc.add_paragraph(heading, style="Heading 1")
            i += 1
            continue
        if stripped.startswith("### "):
            doc.add_paragraph(stripped[4:].strip(), style="Heading 2")
            i += 1
            continue
        if stripped.startswith("#### "):
            doc.add_paragraph(stripped[5:].strip(), style="Heading 3")
            i += 1
            continue

        if stripped == r"\[":
            formula: list[str] = []
            i += 1
            while i < len(lines) and lines[i].strip() != r"\]":
                if lines[i].strip():
                    formula.append(lines[i].strip())
                i += 1
            add_equation(doc, " ".join(formula))
            i += 1
            continue

        if stripped.startswith("> "):
            add_callout(doc, stripped[2:].strip())
            i += 1
            continue

        image_match = re.match(r"!\[([^\]]*)\]\(([^\)]+)\)", stripped)
        if image_match:
            alt, rel = image_match.groups()
            image_path = (MARKDOWN.parent / rel).resolve()
            if image_path.exists():
                add_image(doc, image_path, alt or image_path.name)
                i += 1
                # Captions follow each figure after a blank line in the source.
                while i < len(lines) and not lines[i].strip():
                    i += 1
                if i < len(lines) and lines[i].strip().startswith("图"):
                    add_caption(doc, lines[i].strip())
                    i += 1
            else:
                add_paragraph(doc, f"[图像缺失：{rel}]", style="Callout", size=10, color=GRAY)
                i += 1
            continue

        if is_table_start(lines, i):
            headers, rows, i = parse_table(lines, i)
            add_table(doc, headers, rows)
            continue

        if re.match(r"^\s*\d+\.\s+", stripped):
            add_list_item(doc, re.sub(r"^\s*\d+\.\s+", "", stripped), numbered=True)
            i += 1
            continue
        if stripped.startswith("- "):
            add_list_item(doc, stripped[2:].strip(), numbered=False)
            i += 1
            continue

        # Collect ordinary paragraph lines until the next block-level element.
        paragraph_lines = [stripped]
        i += 1
        while i < len(lines):
            nxt = lines[i].strip()
            if not nxt:
                break
            if (nxt.startswith(("## ", "### ", "#### ", "> ", "- "))
                    or re.match(r"^\s*\d+\.\s+", nxt)
                    or nxt == r"\["
                    or nxt.startswith("![")
                    or is_table_start(lines, i)):
                break
            paragraph_lines.append(nxt)
            i += 1
        add_paragraph(doc, " ".join(paragraph_lines))

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUTPUT)
    return OUTPUT


if __name__ == "__main__":
    print(build_document())
