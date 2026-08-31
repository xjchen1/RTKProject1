from pathlib import Path
from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.section import WD_SECTION
from docx.oxml import OxmlElement
from docx.oxml.ns import qn


ROOT = Path("/Users/chenxingjian/日常/RTKProject1")
IMG = ROOT / "outputs/环形道/revised_analysis"
FINAL_ASSETS = IMG / "final_report_assets"
OUT = ROOT / "outputs/环形道/revised_analysis/环形道电子地图匹配阶段性研究进展报告_最终版_导师讨论.docx"

BLUE = "2E74B5"
DARK_BLUE = "1F4D78"
INK = "0B2545"
MUTED = "5B6770"
LIGHT_BLUE = "E8EEF5"
LIGHT_GRAY = "F2F4F7"
CALLOUT = "F4F6F9"
GOLD = "7A5A00"
WHITE = "FFFFFF"
GRID = "B7C3D0"


def set_run_font(run, name="Microsoft YaHei", size=None, color=None, bold=None, italic=None):
    run.font.name = name
    run._element.get_or_add_rPr().rFonts.set(qn("w:ascii"), name)
    run._element.get_or_add_rPr().rFonts.set(qn("w:hAnsi"), name)
    run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), name)
    if size is not None:
        run.font.size = Pt(size)
    if color is not None:
        run.font.color.rgb = RGBColor.from_string(color)
    if bold is not None:
        run.bold = bold
    if italic is not None:
        run.italic = italic


def set_cell_shading(cell, fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def set_cell_margins(cell, top=80, start=120, bottom=80, end=120):
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for m, v in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{m}"))
        if node is None:
            node = OxmlElement(f"w:{m}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(v))
        node.set(qn("w:type"), "dxa")


def set_cell_borders(cell, color=GRID, size="6", val="single"):
    tc_pr = cell._tc.get_or_add_tcPr()
    borders = tc_pr.first_child_found_in("w:tcBorders")
    if borders is None:
        borders = OxmlElement("w:tcBorders")
        tc_pr.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        tag = f"w:{edge}"
        el = borders.find(qn(tag))
        if el is None:
            el = OxmlElement(tag)
            borders.append(el)
        el.set(qn("w:val"), val)
        el.set(qn("w:sz"), size)
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), color)


def set_table_geometry(table, widths_dxa, indent=120):
    table.autofit = False
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    tbl = table._tbl
    tbl_pr = tbl.tblPr
    tbl_w = tbl_pr.first_child_found_in("w:tblW")
    if tbl_w is None:
        tbl_w = OxmlElement("w:tblW")
        tbl_pr.append(tbl_w)
    tbl_w.set(qn("w:w"), str(sum(widths_dxa)))
    tbl_w.set(qn("w:type"), "dxa")
    tbl_ind = tbl_pr.first_child_found_in("w:tblInd")
    if tbl_ind is None:
        tbl_ind = OxmlElement("w:tblInd")
        tbl_pr.append(tbl_ind)
    tbl_ind.set(qn("w:w"), str(indent))
    tbl_ind.set(qn("w:type"), "dxa")
    grid = tbl.tblGrid
    for child in list(grid):
        grid.remove(child)
    for width in widths_dxa:
        col = OxmlElement("w:gridCol")
        col.set(qn("w:w"), str(width))
        grid.append(col)
    for row in table.rows:
        for idx, cell in enumerate(row.cells):
            cell.width = Inches(widths_dxa[idx] / 1440)
            tc_pr = cell._tc.get_or_add_tcPr()
            tc_w = tc_pr.first_child_found_in("w:tcW")
            if tc_w is None:
                tc_w = OxmlElement("w:tcW")
                tc_pr.append(tc_w)
            tc_w.set(qn("w:w"), str(widths_dxa[idx]))
            tc_w.set(qn("w:type"), "dxa")
            set_cell_margins(cell)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER


def set_paragraph_spacing(p, before=0, after=6, line=1.10, keep=False):
    pf = p.paragraph_format
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing = line
    if keep:
        pf.keep_with_next = True
        pf.keep_together = True


def style_paragraph(p, size=11, color=INK, bold=False, italic=False, align=None, before=0, after=6, line=1.10, keep=False):
    set_paragraph_spacing(p, before, after, line, keep)
    if align is not None:
        p.alignment = align
    for run in p.runs:
        set_run_font(run, size=size, color=color, bold=bold, italic=italic)
    return p


def add_text(doc, text, size=11, color=INK, bold=False, italic=False, align=None, before=0, after=6, line=1.10, keep=False):
    p = doc.add_paragraph()
    r = p.add_run(text)
    set_run_font(r, size=size, color=color, bold=bold, italic=italic)
    set_paragraph_spacing(p, before, after, line, keep)
    if align is not None:
        p.alignment = align
    return p


def add_heading(doc, text, level=1):
    size, color, before, after = {
        1: (16, BLUE, 16, 8),
        2: (13, BLUE, 12, 6),
        3: (12, DARK_BLUE, 8, 4),
    }[level]
    p = doc.add_paragraph()
    p.style = f"Heading {level}"
    r = p.add_run(text)
    set_run_font(r, size=size, color=color, bold=True)
    set_paragraph_spacing(p, before, after, 1.10, True)
    return p


def add_callout(doc, label, text, fill=CALLOUT, border=BLUE):
    table = doc.add_table(rows=1, cols=1)
    set_table_geometry(table, [9360], indent=120)
    cell = table.cell(0, 0)
    set_cell_shading(cell, fill)
    set_cell_borders(cell, color=border, size="10")
    p = cell.paragraphs[0]
    set_paragraph_spacing(p, 2, 2, 1.10)
    r = p.add_run(label + "  ")
    set_run_font(r, size=10.5, color=border, bold=True)
    r = p.add_run(text)
    set_run_font(r, size=10.5, color=INK)
    after = doc.add_paragraph()
    set_paragraph_spacing(after, 0, 5, 1.0)
    return table


def add_table(doc, headers, rows, widths_dxa, font_size=9.5, header_fill=LIGHT_GRAY, alignments=None):
    table = doc.add_table(rows=1, cols=len(headers))
    set_table_geometry(table, widths_dxa, indent=120)
    for i, value in enumerate(headers):
        cell = table.rows[0].cells[i]
        set_cell_shading(cell, header_fill)
        set_cell_borders(cell)
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        set_paragraph_spacing(p, 1, 1, 1.0)
        r = p.add_run(str(value))
        set_run_font(r, size=font_size, color=INK, bold=True)
    for row in rows:
        cells = table.add_row().cells
        for i, value in enumerate(row):
            cell = cells[i]
            set_cell_borders(cell)
            p = cell.paragraphs[0]
            if alignments:
                p.alignment = alignments[i]
            else:
                p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            set_paragraph_spacing(p, 1, 1, 1.0)
            r = p.add_run(str(value))
            set_run_font(r, size=font_size, color=INK)
    spacer = doc.add_paragraph()
    set_paragraph_spacing(spacer, 0, 4, 1.0)
    return table


def add_bullet(doc, text, size=10.5, color=INK):
    p = doc.add_paragraph(style="List Bullet")
    r = p.add_run(text)
    set_run_font(r, size=size, color=color)
    set_paragraph_spacing(p, 0, 4, 1.167)
    return p


def add_number(doc, text, size=10.5, color=INK):
    p = doc.add_paragraph(style="List Number")
    r = p.add_run(text)
    set_run_font(r, size=size, color=color)
    set_paragraph_spacing(p, 0, 5, 1.167)
    return p


def add_figure(doc, path, width_in, caption):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_paragraph_spacing(p, 2, 3, 1.0, True)
    run = p.add_run()
    run.add_picture(str(path), width=Inches(width_in))
    cap = doc.add_paragraph()
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = cap.add_run(caption)
    set_run_font(r, size=9, color=MUTED, italic=True)
    set_paragraph_spacing(cap, 0, 5, 1.0, True)


def add_page_label(doc, text):
    p = doc.add_paragraph()
    r = p.add_run(text.upper())
    set_run_font(r, size=9, color=BLUE, bold=True)
    set_paragraph_spacing(p, 0, 3, 1.0, True)
    return p


def add_page_break(doc):
    p = doc.add_paragraph()
    p.add_run().add_break(WD_BREAK.PAGE)


def add_page_field(paragraph):
    run = paragraph.add_run()
    fld_char1 = OxmlElement("w:fldChar")
    fld_char1.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " PAGE "
    fld_char2 = OxmlElement("w:fldChar")
    fld_char2.set(qn("w:fldCharType"), "end")
    run._r.append(fld_char1)
    run._r.append(instr)
    run._r.append(fld_char2)
    set_run_font(run, size=9, color=MUTED)


def configure_styles(doc):
    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = "Microsoft YaHei"
    normal._element.rPr.rFonts.set(qn("w:ascii"), "Microsoft YaHei")
    normal._element.rPr.rFonts.set(qn("w:hAnsi"), "Microsoft YaHei")
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    normal.font.size = Pt(11)
    normal.font.color.rgb = RGBColor.from_string(INK)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.10
    for name, size, color, before, after in [
        ("Heading 1", 16, BLUE, 16, 8),
        ("Heading 2", 13, BLUE, 12, 6),
        ("Heading 3", 12, DARK_BLUE, 8, 4),
    ]:
        s = styles[name]
        s.font.name = "Microsoft YaHei"
        s._element.rPr.rFonts.set(qn("w:ascii"), "Microsoft YaHei")
        s._element.rPr.rFonts.set(qn("w:hAnsi"), "Microsoft YaHei")
        s._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
        s.font.size = Pt(size)
        s.font.bold = True
        s.font.color.rgb = RGBColor.from_string(color)
        s.paragraph_format.space_before = Pt(before)
        s.paragraph_format.space_after = Pt(after)
        s.paragraph_format.line_spacing = 1.10
        s.paragraph_format.keep_with_next = True
    for name in ("List Bullet", "List Number"):
        s = styles[name]
        s.font.name = "Microsoft YaHei"
        s._element.rPr.rFonts.set(qn("w:ascii"), "Microsoft YaHei")
        s._element.rPr.rFonts.set(qn("w:hAnsi"), "Microsoft YaHei")
        s._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
        s.font.size = Pt(10.5)
        s.paragraph_format.left_indent = Inches(0.5)
        s.paragraph_format.first_line_indent = Inches(-0.25)
        s.paragraph_format.space_after = Pt(4)
        s.paragraph_format.line_spacing = 1.167


def configure_section(section):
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
    hp.alignment = WD_ALIGN_PARAGRAPH.LEFT
    hp.text = ""
    r = hp.add_run("环形道 GNSS 轨迹电子地图匹配 · 导师讨论版")
    set_run_font(r, size=9, color=MUTED)
    set_paragraph_spacing(hp, 0, 0, 1.0)
    footer = section.footer
    fp = footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    fp.text = ""
    r = fp.add_run("阶段性研究进展  ·  ")
    set_run_font(r, size=9, color=MUTED)
    add_page_field(fp)
    set_paragraph_spacing(fp, 0, 0, 1.0)


def build():
    doc = Document()
    configure_styles(doc)
    configure_section(doc.sections[0])
    core = doc.core_properties
    core.title = "环形道电子地图匹配阶段性研究进展报告（导师讨论版）"
    core.subject = "GNSS轨迹电子地图匹配误差空间特征与轨道结构假设验证"
    core.author = ""
    core.comments = "基于已验证正式重算结果的五页导师讨论版"

    # Page 1
    add_page_label(doc, "01 研究问题与数据基础")
    title = doc.add_paragraph()
    r = title.add_run("环形道 GNSS 轨迹电子地图匹配误差\n空间特征分析与轨道结构假设验证")
    set_run_font(r, size=22, color=INK, bold=True)
    set_paragraph_spacing(title, 0, 4, 1.05, True)
    subtitle = doc.add_paragraph()
    r = subtitle.add_run("阶段性研究进展 · 导师讨论版（不是论文最终稿）")
    set_run_font(r, size=11.5, color=MUTED, italic=True)
    set_paragraph_spacing(subtitle, 0, 8, 1.0)
    add_callout(doc, "核心问题", "三车相对于当前单一电子地图中心线的同侧偏置，是时间随机波动，还是与固定正式累计里程相关的空间结构？")
    add_heading(doc, "数据与定义", 2)
    rows = [
        ("数据", "主站 single；从站1/从站2 moving-base；正式电子地图中心线与正式匹配结果"),
        ("正式里程", "横轴统一使用 official_station_m（报告中记为 S_match）；闭环长度 8354.0688 m"),
        ("样本量", "主站 1932；从站1 1832；从站2 1797 个正式逐历元样本"),
        ("signed d⊥", "沿 S_match 递增方向观察：左侧为正，右侧为负；|signed d⊥|≈距离中心线的水平距离"),
    ]
    add_table(doc, ["项目", "本阶段采用的正式口径"], rows, [1800, 7560], font_size=9.5, alignments=[WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.LEFT])
    add_figure(doc, FINAL_ASSETS / "satellite_overview.jpg", 5.95, "图 1  环形道空间背景与正式中心线位置示意；影像仅作空间背景，不作为自动判据")
    add_text(doc, "本报告只讨论相对于固定二维电子地图中心线的空间关系，不把电子地图或卫星影像视为独立高精度真值。", size=9.5, color=MUTED, italic=True, after=0)

    add_page_break(doc)

    # Page 2
    add_page_label(doc, "02 signed 垂直轨道方向误差的空间集中性")
    add_heading(doc, "关键发现：偏置具有明显的正式里程空间结构", 1)
    add_callout(doc, "一句话结论", "三车全环均以正偏置为主，但偏置并非整圈均匀出现；六个自动识别的空间集中偏置候选区间全部位于几何上半环 2280–6380 m。", fill=LIGHT_BLUE, border=BLUE)
    add_figure(doc, FINAL_ASSETS / "candidate_summary.png", 4.90, "图 2  六个空间集中偏置候选区间与上半环/其余环段 signed 中位数比较")
    add_figure(doc, IMG / "signed_cross_track/signed_vertical_track_error_vs_official_mileage_diagnostic.png", 5.00, "图 3  三车 signed d⊥—正式累计里程诊断图：逐历元散点、50 m 中位数、IQR、上半环背景与候选区间背景")
    add_text(doc, "六个候选区间：C01 3100–3200 m；C02 3450–3550 m；C03 3600–3700 m；C04 3750–4350 m；C05 4550–5400 m；C06 5850–5950 m。", size=9.5, color=INK, after=3)
    add_text(doc, "全环 signed median / 正号比例：主站 1.786 m / 92.1%；从站1 1.582 m / 86.4%；从站2 2.205 m / 87.7%。上半环 |d⊥|>5 m 比例为 13.8% / 6.9% / 10.2%，其余环段为 0.7% / 0.6% / 4.4%。因此更像空间相关偏置，而不是单纯时间随机波动；但不能表述为整圈全部偏左。", size=9.0, color=MUTED, after=0)

    add_page_break(doc)

    # Page 3
    add_page_label(doc, "03 signed 方向审计：排除计算伪影")
    add_heading(doc, "当前空间偏置不是 signed 方向定义错误造成的", 1)
    add_text(doc, "由于 signed d⊥ 的正负依赖地图 segment 的 A→B 几何方向，本阶段对正式地图方向、两文件拼接处、闭环 0/L 断点、上半环及候选区间进行了独立复核，并按统一的正式里程递增切向重算 signed 符号。", size=10.5, after=7)
    rows = [
        ("正式地图 segment", "162 个", "全部沿正式累计里程递增方向；反向 segment = 0"),
        ("拼接点与 0/L 断点", "已检查", "未发现方向切换或闭环断点制造的符号翻转"),
        ("主站重算符号", "1932 / 1932", "一致率 100%；翻转历元 0"),
        ("从站1重算符号", "1832 / 1832", "一致率 100%；翻转历元 0"),
        ("从站2重算符号", "1797 / 1797", "一致率 100%；翻转历元 0"),
    ]
    add_table(doc, ["审计对象", "结果", "解释"], rows, [3000, 2100, 4260], font_size=10, alignments=[WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.LEFT])
    add_callout(doc, "审计结论", "在本审计范围内，上半环同侧偏置不是由地图 segment 方向、文件拼接方向或闭环 0/L 断点造成的符号伪影。该结论只排除了符号方向类错误，不排除地图中心线代表位置、车辆天线参考点、GNSS 共同误差、遮挡/NLOS、多路径或局部匹配等其他解释。", fill=LIGHT_BLUE, border=BLUE)
    add_heading(doc, "需要保留的解释边界", 2)
    add_bullet(doc, "三条轨迹并非三个完全独立的绝对位置解：主站为 single，从站1/从站2由主站 single 加 moving-base 相对基线构造。")
    add_bullet(doc, "多圈历元在相同正式里程位置存在相关性，因此空间模式应作为探索性证据，而不是独立样本意义上的显著性检验。")
    add_bullet(doc, "当前结果不等于证明存在第二条轨道。")

    add_page_break(doc)

    # Page 4
    add_page_label(doc, "04 C05/C06 航向与局部几何验证")
    add_heading(doc, "C05/C06：横向错位，但运行方向仍近似一致", 1)
    add_text(doc, "重点区间 C05（4550–5400 m）和 C06（5850–5950 m）同时表现出稳定正向 signed d⊥ 与较小的轨迹—轨道切线航向差，因而更符合“横向错位、方向一致”的几何模式。", size=10.5, after=6)
    add_figure(doc, IMG / "candidate_parallel_track_validation/candidate_region_geometry_overview.png", 5.95, "图 4  C05/C06 真实 UTM 几何核查：三车轨迹、正式电子地图中心线与 signed 投影方向")
    rows = [
        ("C05 · 主站", "2.964", "1.628"),
        ("C05 · 从站1", "3.015", "0.813"),
        ("C05 · 从站2", "2.431", "2.049"),
        ("C06 · 主站", "3.018", "1.042"),
        ("C06 · 从站1", "2.641", "0.692"),
        ("C06 · 从站2", "2.347", "0.921"),
    ]
    add_table(doc, ["区间 / 车辆", "signed d⊥ median / m", "|Δψ| median / °"], rows, [4300, 2530, 2530], font_size=9.5, alignments=[WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.CENTER])
    add_text(doc, "现有电子地图目录中检索到 10 条其它多段线；C05/C06 最近距离约 20.57 m / 11.50 m，但没有形成连续近邻候选中心线，也没有第二中心线降低匹配误差的直接验证。", size=9.5, color=MUTED, after=0)

    add_page_break(doc)

    # Page 5
    add_page_label(doc, "05 当前证据等级与导师讨论的下一步")
    add_heading(doc, "当前判断：中等程度间接支持，但证据尚不足以确认第二条轨道", 1)
    rows = [
        ("固定正式里程重复出现同侧偏置", "支持空间相关性；不是单纯时间随机波动"),
        ("六个候选区间全部位于上半环", "支持局部空间结构的优先核查价值"),
        ("162 个 segment、三车重算符号审计通过", "排除已检查的方向定义与拼接类符号伪影"),
        ("C05/C06 偏置约 2–3 m，航向差约 0.7–2.1°", "与“横向错位、方向一致”模式相容"),
        ("设置等长度非候选对照段（C05 对照 7000–7850 m；C06 对照 7000–7100 m）", "用于排查是否为整圈普遍存在的同类偏移"),
        ("未找到连续第二中心线", "缺少独立轨道几何的直接证据"),
        ("三车不是完全独立绝对位置解", "共同主站误差及其他 GNSS 因素仍需排查"),
    ]
    add_table(doc, ["已有证据", "当前可支持的判断"], rows, [3900, 5460], font_size=9.5, alignments=[WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.LEFT])
    add_callout(doc, "当前最稳妥表述", "结果对“局部并行轨道 / 当前单中心线地图表达不足”提供中等程度的间接支持或相容证据，但不能写成“已经发现第二条轨道”或“证明车辆运行在另一条轨道”。", fill=LIGHT_BLUE, border=BLUE)
    add_heading(doc, "下一步希望与导师讨论的三个方向", 2)
    add_number(doc, "优先寻找有属性多轨道电子地图、现场线路资料或其他独立轨道信息，直接核对是否存在遗漏的局部线路结构。")
    add_number(doc, "若缺少外部轨道资料，建立地图中心线代表误差的检查框架，判断固定中心线是否系统偏离实际运行参考线。")
    add_number(doc, "继续分析 GNSS 共同误差来源，重点检查主站误差、遮挡、NLOS、多路径等是否足以解释三车一致空间模式。")
    add_text(doc, "希望导师决定下一阶段优先推进的方向。", size=10.5, color=BLUE, bold=True, after=0)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUT)
    print(OUT)


if __name__ == "__main__":
    build()
