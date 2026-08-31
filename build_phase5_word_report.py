"""Build the final formal experiment report and change log."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pandas as pd
from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor


ROOT = Path(__file__).resolve().parent
REPORTS = ROOT / "outputs/环形道/reports"
REVISED = ROOT / "outputs/环形道/revised_analysis"
ASSETS = REVISED / "phase5_report_assets"
ORIGINAL = REPORTS / "环形道正式运动段电子地图匹配实验报告_UTM正式里程综合修订版.docx"
OUTPUT = REPORTS / "环形道正式运动段电子地图匹配实验报告_最终版.docx"
CHANGELOG = REPORTS / "报告修改说明_最终版.md"
CSV_ENCODING = "utf-8-sig"


def clear_body(doc: Document) -> None:
    body = doc.element.body
    for child in list(body):
        if child.tag != qn("w:sectPr"):
            body.remove(child)


def set_cell_shading(cell, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def set_cell_margins(cell, top=38, start=55, bottom=38, end=55) -> None:
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for m, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{m}"))
        if node is None:
            node = OxmlElement(f"w:{m}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def set_repeat_table_header(row) -> None:
    tr_pr = row._tr.get_or_add_trPr()
    tbl_header = OxmlElement("w:tblHeader")
    tbl_header.set(qn("w:val"), "true")
    tr_pr.append(tbl_header)


def set_keep_together(row) -> None:
    tr_pr = row._tr.get_or_add_trPr()
    cant_split = OxmlElement("w:cantSplit")
    tr_pr.append(cant_split)


def style_document(doc: Document) -> None:
    normal = doc.styles["Normal"]
    normal.font.name = "Arial Unicode MS"
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Arial Unicode MS")
    normal.font.size = Pt(10)
    normal.paragraph_format.space_after = Pt(3)
    normal.paragraph_format.line_spacing = 1.1
    for style_name, size in (("Heading 1", 16), ("Heading 2", 13), ("Heading 3", 11.5)):
        style = doc.styles[style_name]
        style.font.name = "Arial Unicode MS"
        style._element.rPr.rFonts.set(qn("w:eastAsia"), "Arial Unicode MS")
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = RGBColor(47, 111, 177)
        style.paragraph_format.keep_with_next = True
        style.paragraph_format.space_before = Pt(8 if style_name != "Heading 1" else 11)
        style.paragraph_format.space_after = Pt(4)
    if "Report Title" not in doc.styles:
        title_style = doc.styles.add_style("Report Title", WD_STYLE_TYPE.PARAGRAPH)
    else:
        title_style = doc.styles["Report Title"]
    title_style.font.name = "Arial Unicode MS"
    title_style._element.rPr.rFonts.set(qn("w:eastAsia"), "Arial Unicode MS")
    title_style.font.size = Pt(21)
    title_style.font.bold = True
    title_style.font.color.rgb = RGBColor(47, 111, 177)
    title_style.paragraph_format.space_after = Pt(8)
    title_style.paragraph_format.keep_with_next = True
    if "Figure Caption" not in doc.styles:
        caption = doc.styles.add_style("Figure Caption", WD_STYLE_TYPE.PARAGRAPH)
    else:
        caption = doc.styles["Figure Caption"]
    caption.font.name = "Arial Unicode MS"
    caption._element.rPr.rFonts.set(qn("w:eastAsia"), "Arial Unicode MS")
    caption.font.size = Pt(9)
    caption.font.color.rgb = RGBColor(80, 80, 80)
    caption.paragraph_format.space_before = Pt(2)
    caption.paragraph_format.space_after = Pt(4)
    caption.paragraph_format.keep_with_next = False
    if "Note" not in doc.styles:
        note = doc.styles.add_style("Note", WD_STYLE_TYPE.PARAGRAPH)
    else:
        note = doc.styles["Note"]
    note.font.name = "Arial Unicode MS"
    note._element.rPr.rFonts.set(qn("w:eastAsia"), "Arial Unicode MS")
    note.font.size = Pt(9)
    note.font.color.rgb = RGBColor(90, 90, 90)
    note.paragraph_format.left_indent = Cm(0.5)
    note.paragraph_format.right_indent = Cm(0.5)
    note.paragraph_format.space_after = Pt(5)
    for section in doc.sections:
        section.top_margin = Cm(1.65)
        section.bottom_margin = Cm(1.55)
        section.left_margin = Cm(2.0)
        section.right_margin = Cm(2.0)
        section.header_distance = Cm(1.0)
        section.footer_distance = Cm(1.0)


def add_para(doc: Document, text: str = "", *, style: str | None = None, bold_prefix: str | None = None):
    p = doc.add_paragraph(style=style)
    p.paragraph_format.widow_control = True
    if bold_prefix and text.startswith(bold_prefix):
        p.add_run(bold_prefix).bold = True
        p.add_run(text[len(bold_prefix):])
    else:
        p.add_run(text)
    return p


def add_bullet(doc: Document, text: str, level: int = 0):
    p = doc.add_paragraph(style="List Bullet" if level == 0 else "List Bullet 2")
    p.paragraph_format.space_after = Pt(2)
    p.paragraph_format.widow_control = True
    p.add_run(text)
    return p


def add_table(doc: Document, headers: list[str], rows: list[list[str]], widths_cm: list[float] | None = None, font_size=8.6):
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = widths_cm is None
    hdr = table.rows[0]
    set_repeat_table_header(hdr)
    for idx, text in enumerate(headers):
        cell = hdr.cells[idx]
        cell.text = str(text)
        set_cell_shading(cell, "D9EAF7")
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        set_cell_margins(cell)
        if widths_cm:
            cell.width = Cm(widths_cm[idx])
        for p in cell.paragraphs:
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            for run in p.runs:
                run.bold = True
                run.font.size = Pt(font_size)
    for row_values in rows:
        row = table.add_row()
        set_keep_together(row)
        for idx, text in enumerate(row_values):
            cell = row.cells[idx]
            cell.text = str(text)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            set_cell_margins(cell)
            if widths_cm:
                cell.width = Cm(widths_cm[idx])
            for p in cell.paragraphs:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p.paragraph_format.space_after = Pt(0)
                for run in p.runs:
                    run.font.size = Pt(font_size)
    return table


def add_picture(doc: Document, image_path: Path, caption: str, width_cm: float = 16.0):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.keep_with_next = True
    p.add_run().add_picture(str(image_path), width=Cm(width_cm))
    cap = doc.add_paragraph(caption, style="Figure Caption")
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    return p, cap


def add_page_break_heading(doc: Document, text: str, *, first=False):
    return doc.add_paragraph(text, style="Heading 1")


def add_landscape_section(doc: Document):
    section = doc.add_section(WD_SECTION.NEW_PAGE)
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = Cm(29.7), Cm(21.0)
    section.top_margin = Cm(1.15)
    section.bottom_margin = Cm(1.15)
    section.left_margin = Cm(1.5)
    section.right_margin = Cm(1.5)
    return section


def add_portrait_section(doc: Document):
    section = doc.add_section(WD_SECTION.NEW_PAGE)
    section.orientation = WD_ORIENT.PORTRAIT
    section.page_width, section.page_height = Cm(21.0), Cm(29.7)
    section.top_margin = Cm(1.65)
    section.bottom_margin = Cm(1.55)
    section.left_margin = Cm(2.0)
    section.right_margin = Cm(2.0)
    return section


def enforce_unicode_font(doc: Document) -> None:
    """Use a locally available CJK-capable font for portable Word/PDF rendering."""
    font_name = "Arial Unicode MS"
    for style in doc.styles:
        if style.type == WD_STYLE_TYPE.PARAGRAPH:
            style.font.name = font_name
            style._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), font_name)
    containers = list(doc.paragraphs)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                containers.extend(cell.paragraphs)
    for paragraph in containers:
        for run in paragraph.runs:
            run.font.name = font_name
            run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), font_name)


def build_report() -> None:
    signed = pd.read_csv(REVISED / "signed_cross_track/signed_cross_track_summary.csv", encoding=CSV_ENCODING)
    threshold = pd.read_csv(REVISED / "threshold_sensitivity/threshold_sensitivity_summary.csv", encoding=CSV_ENCODING)
    controls = pd.read_csv(REVISED / "abnormal_vs_normal/abnormal_vs_normal_control_summary.csv", encoding=CSV_ENCODING)
    spatial = pd.read_csv(REVISED / "threshold_sensitivity/spatial_stability_25_50_100m.csv", encoding=CSV_ENCODING)
    quality = pd.read_csv(ASSETS / "archived_rtk_solution_quality_summary.csv", encoding=CSV_ENCODING)
    along = pd.read_csv(ASSETS / "along_track_relative_position_stage_summary.csv", encoding=CSV_ENCODING)
    manifest = json.loads((REVISED / "manifest.json").read_text(encoding="utf-8"))

    doc = Document(ORIGINAL)
    clear_body(doc)
    style_document(doc)
    section = doc.sections[0]
    section.orientation = WD_ORIENT.PORTRAIT
    section.page_width, section.page_height = Cm(21.0), Cm(29.7)

    title = doc.add_paragraph("环形道正式运动段电子地图匹配实验报告", style="Report Title")
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle = doc.add_paragraph("实验日期：2026年4月16日", style="Subtitle")
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    add_picture(doc, ASSETS / "data_processing_flow.png", "图1 实验数据处理流程", 15.5)

    add_page_break_heading(doc, "1. 实验目的", first=True)
    add_para(doc, "本实验使用一套主站和两套从站 GNSS/RTK 数据，结合固定电子轨道中心线，评估正式运动段内轨迹与地图的水平几何一致性、数据连续性、速度阶段特征以及多车沿轨相对位置。")
    add_para(doc, "本文不具备独立高精度轨迹真值，因而不将地图匹配量直接解释为绝对定位精度。研究重点为：（1）轨迹—轨道水平几何一致性；（2）异常窗口与观测及定位解连续性的关联；（3）归档 moving-base RTK 解状态质量；（4）坐标框架与解算过程可复现性。")

    add_page_break_heading(doc, "2. 实验数据与分析范围")
    data_rows = [
        ["车辆/解类型", "主站 single；从站由主站 single 与归档 moving-base E/N/U 组合形成绝对轨迹"],
        ["电子地图", "两段二维 DTM 中心线，固定顺序拼接；闭合主环线长度 8354.069 m"],
        ["坐标系统", "WGS84 经纬度输入；EPSG:32650（UTM 50N）用于二维地图匹配"],
        ["正式时段", "2026-04-16 07:11:31–07:45:00（GPST）"],
        ["核心样本数", "主站 1932；从站1 1832；从站2 1797"],
        ["RTK质量信息", "FIX/FLOAT 解状态、有效卫星数、AR ratio 与三分量形式标准差"],
        ["地图高度约定", "地图点共同使用 0 m 辅助椭球高，仅服务水平坐标转换；不是地图真实高程"],
    ]
    add_table(doc, ["项目", "范围与口径"], data_rows, [4.1, 11.7], 9)
    add_para(doc, "本报告仅针对上述正式运动时段展开分析，不将静止段或其他时段纳入统计。", style="Note")

    add_page_break_heading(doc, "3. 数据处理方法与数学模型")
    add_para(doc, "本文将 GNSS/RTK 生成轨迹点到固定电子轨道中心线最近有限线段的水平距离定义为轨道横向匹配残差 d_perp。该指标反映轨迹与当前固定电子轨道地图之间的水平几何一致性，不等同于具有独立高精度真值支撑的水平定位误差 HPE，也不能外推为三维绝对定位精度。")
    add_picture(doc, ASSETS / "map_matching_geometry.png", "图2 轨道横向匹配残差与有符号方向定义示意", 12.8)
    add_para(doc, "轨迹点与二维电子地图首先转换至 EPSG:32650。对轨迹点 P 和候选有限线段 A–B，计算投影参数并裁剪至 [0,1]，得到最近点 P_match；d_perp 为 P 与 P_match 的水平欧氏距离。匹配点累计里程由线段两端的正式累计里程线性插值获得。")
    add_para(doc, "有符号轨道横向匹配残差以电子地图正式累计里程递增方向为参考：轨迹位于该方向左侧时为正，右侧时为负，其绝对值逐历元等于 d_perp。")
    add_para(doc, "地图为二维 DTM，没有独立高程。将地图点由经纬度转为 ECEF 时，统一采用 0 m 共同辅助椭球高；该数值只服务于水平坐标转换，不代表地图真实高程，也不进入垂向结论。经尺度和子午线收敛角修正的 UTM 网格水平向量与 ECEF→ENU 水平分量已交叉核对。")
    add_para(doc, "速度阶段以三车 GPS L1 Doppler 水平速度为正式依据，沿轨投影速度仅作独立交叉核查。单历元 Doppler 观测方程拟合残差 RMSE 的中位数约为主站 0.037 m/s、从站1 0.039 m/s、从站2 0.041 m/s，仅表示观测方程内部拟合程度，不是车辆速度真值误差。")
    add_para(doc, "闭合环线累计里程首先按环长展开为连续坐标 s′。从站相对主站的沿轨前后位置定义为 Δs = s′_rover − s′_base；正值表示从站位于主站前方，负值表示位于后方。Δs 不是定位误差。")

    add_landscape_section(doc)
    doc.add_paragraph("4. 轨迹—轨道几何一致性结果", style="Heading 1")
    add_picture(doc, ASSETS / "cross_track_residual_5m_anomalies.png", "图3 三车轨道横向匹配残差时序及5 m工程筛查异常段", 18.0)
    rows = []
    for _, r in signed.iterrows():
        rows.append([
            r.vehicle, f"{int(r.valid_n)}", f"{r.distance_median_m:.3f}",
            f"{r.distance_rmse_m:.3f}", f"{r.distance_p95_m:.3f}",
            f"{r.signed_bias_m:+.3f}", f"{r.signed_median_m:+.3f}",
            f"{r.left_pct:.2f}% / {r.right_pct:.2f}%", f"{r.strict_gt_5m_pct:.2f}%",
        ])
    add_table(doc, ["车辆", "N", "d_perp中位数(m)", "RMSE(m)", "P95(m)", "有符号均值(m)", "有符号中位数(m)", "左/右比例", ">5 m"], rows, [1.8, 1.3, 2.8, 1.9, 1.8, 2.5, 2.8, 2.9, 1.6], 7.8)
    add_para(doc, "三车轨迹相对于当前固定电子地图中心线均表现为米级几何不一致。这里比较的是地图几何一致性，不能据此宣称某一车辆具有更高的绝对定位精度。")
    add_para(doc, "三车均表现出明显同侧方向性偏置，说明无符号 d_perp 中包含较强的系统性几何偏差成分。三车偏置方向一致，提示其中可能存在共同误差来源，但现有数据尚不足以分离电子地图、主站绝对位置、天线安装位置及其他坐标基准因素的具体贡献。", style="Note")
    add_picture(doc, ASSETS / "signed_cross_track_timeseries.png", "图4 三车有符号轨道横向匹配残差时序", 15.2)

    doc.add_paragraph("5. 异常识别与数据连续性分析", style="Heading 1")
    add_para(doc, "本文采用 5 m 作为统一工程筛查阈值，并通过 4/5/6/8 m 敏感性分析考察结论稳定性。严格超限规则为 d_perp > 阈值，等于阈值的历元不计入。5 m、3 s 与 10 s 均为工程分析规则，不是铁路领域标准或统计最优阈值。")
    doc.add_paragraph("5.1 4/5/6/8 m 阈值敏感性", style="Heading 2")
    rows = []
    for _, r in threshold.iterrows():
        rows.append([
            r.vehicle,
            f"{r.threshold_m:.0f}",
            f"{int(r.strict_exceedance_epochs)}",
            f"{r.strict_exceedance_pct:.2f}%",
            f"{int(r.merged_segments)}",
            f"{int(r.persistent_segments)}",
            f"{r.formal_time_coverage_pct:.2f}%",
            f"{r.along_track_coverage_m:.2f}",
        ])
    add_table(doc, ["车辆", "阈值(m)", "严格超限历元", "超限比例", "合并段", "持续段", "时间覆盖", "沿轨覆盖(m)"], rows, [2.0, 1.5, 2.4, 2.0, 1.6, 1.6, 2.0, 2.4], 7.4)
    add_para(doc, "异常历元比例和异常段数量随阈值提高而明显下降，因此异常段数量不宜作为独立性能指标。5 m 下时间覆盖率为主站 6.77%、从站1 1.94%、从站2 5.92%；沿轨覆盖距离分别为 560.37 m、295.35 m、753.08 m，仍依赖阈值与区段合并规则。", style="Note")
    add_picture(doc, ASSETS / "threshold_sensitivity_4_5_6_8m.png", "图5 4/5/6/8 m工程筛查阈值敏感性", 14.5)

    add_portrait_section(doc)
    doc.add_paragraph("5.2 空间离散化稳定性", style="Heading 2")
    spatial_rows = []
    for vehicle in ["主站", "从站1", "从站2"]:
        g = spatial[spatial.vehicle.eq(vehicle)]
        ranges = []
        for t in (4.0, 6.0, 8.0):
            vals = g[g.threshold_m.eq(t)].jaccard_vs_5m
            ranges.append(f"{int(t)}m:{vals.min():.3f}–{vals.max():.3f}")
        consistent = bool(g.three_bin_conclusion_consistent.iloc[0])
        spatial_rows.append([vehicle, "；".join(ranges), "一致" if consistent else "不一致", "鲁棒性证据" if consistent else "辅助指标"])
    add_table(doc, ["车辆", "Jaccard vs 5 m（25/50/100 m范围）", "三尺度结论", "报告角色"], spatial_rows, [2.0, 8.8, 2.2, 2.8], 8.3)
    add_para(doc, "25/50/100 m 分箱与 Jaccard 是分析离散化参数，不是铁路领域标准。仅从站1的主要空间稳定性判断在三种尺度下保持一致；主站和从站2不一致，因此其 Jaccard 降级为辅助指标，不能据此声称三车异常位置均高度稳定重复。")

    doc.add_paragraph("5.3 异常窗口与匹配正常窗口对照", style="Heading 2")
    add_para(doc, "异常窗口先扩展 ±30 s、裁剪并合并；若跨越 Doppler 速度阶段边界，则在边界处切分，使每个窗口完全属于单一速度阶段，再按同车、同阶段、等长度无放回匹配正常窗口。对于无可匹配正常对照窗口的情形，不跨阶段归类，也不缩短窗口。")
    control_rows = []
    for _, r in controls.iterrows():
        control_rows.append([
            r.vehicle,
            f"{r.match_rate_pct_median:.2f}%",
            f"{r.abnormal_rinex_interruption_pct_median:.2f}% / {r.control_rinex_interruption_pct_median:.2f}%",
            f"{r.abnormal_solution_interruption_pct_median:.2f}% / {r.control_solution_interruption_pct_median:.2f}%",
        ])
    add_table(doc, ["车辆", "正常窗口匹配率中位数", "RINEX中断：异常/正常", "定位解中断：异常/正常"], control_rows, [2.0, 4.2, 4.9, 4.9], 8.4)
    add_picture(doc, ASSETS / "abnormal_vs_matched_normal_continuity.png", "图6 可匹配异常窗口与正常窗口的连续性对照", 15.0)
    add_para(doc, "在可匹配的同车、同速度阶段、等长度正常对照窗口中，异常窗口表现出更高的 RINEX 原始观测中断比例；从站1和从站2的定位解中断比例也明显高于匹配正常窗口。主站和从站2匹配率仅约 44%–45%，样本匹配限制明显。100 个固定种子的 Fisher 结果多数不稳定或不显著，故本报告只解释为异常与数据链路/定位解连续性退化存在共现或关联，不解释因果。")

    doc.add_paragraph("5.4 固定空间候选区段", style="Heading 2")
    add_para(doc, "固定空间候选区段的 9 次通过均出现定位解中断；剔除用于发现候选区段的 1 次样本后，8 次独立重复中 8 次仍出现定位解中断，其中 5 次与较大的 d_perp 重叠。该区域呈现多车、多圈重复的环境相关 GNSS 性能退化特征。遮挡、NLOS 与多路径均为候选因素，但现有数据不能唯一归因于其中某一种机制。")
    add_picture(doc, ASSETS / "original_retained/image30.png", "图7 5 m工程筛查超限历元空间分布（用于候选区段诊断）", 13.0)

    add_portrait_section(doc)
    doc.add_paragraph("6. 速度特征与速度阶段划分", style="Heading 1")
    stage_rows = [
        ["30 km/h", "[07:11:31, 07:26:18)"],
        ["50 km/h", "[07:26:18, 07:37:50)"],
        ["80 km/h", "[07:37:50, 07:45:00]"],
    ]
    add_table(doc, ["速度阶段", "时间区间（GPST）"], stage_rows, [4.2, 11.6], 9.0)
    add_picture(doc, ASSETS / "doppler_speed_stage_boundaries.png", "图8 三车Doppler速度与正式阶段边界", 14.5)
    add_para(doc, "正式阶段边界为 07:11:31、07:26:18、07:37:50 和 07:45:00。投影后沿轨速度给出的 50/80 km/h 阶段边界分别相差 −1 s 和 +1 s，说明两种方法在阶段判定上相互支持；该 ±1 s 仅为算法边界交叉核查结果，不代表车辆物理速度切换精度。")

    add_page_break_heading(doc, "7. Moving-base RTK解质量与坐标框架说明")
    add_para(doc, "本章报告归档 moving-base RTK 解中可直接获得的解状态和质量信息。AR ratio（ambiguity validation ratio）为整数模糊度检验比值，不表示定位成功概率。")
    quality_rows = []
    for _, r in quality.iterrows():
        run_text = "—"
        if r.solution_status == "FIX":
            run_text = f"{int(r.fix_run_count)} / {r.fix_run_median_s:.0f}s / {r.fix_run_longest_s:.0f}s"
        quality_rows.append([
            r.baseline,
            r.solution_status,
            f"{int(r.epochs)}",
            f"{r.status_pct_of_fix_float:.2f}%",
            f"{r.ns_median:.0f}",
            f"{r.ar_ratio_median:.2f} / {r.ar_ratio_p95:.2f}",
            f"{r.sde_median_m:.4f} / {r.sdn_median_m:.4f} / {r.sdu_median_m:.4f}",
            run_text,
        ])
    add_table(doc, ["基线", "状态", "历元", "占FIX/FLOAT", "ns中位", "AR ratio中位/P95", "sde/sdn/sdu中位(m)", "FIX段数/中位/最长"], quality_rows, [2.5, 1.5, 1.5, 2.2, 1.6, 3.0, 4.2, 3.7], 7.3)
    add_para(doc, "其中，ns 为参与该历元定位解算的有效卫星数；AR ratio 为整数模糊度检验比值；sde、sdn、sdu 为 RTKLIB 输出的 East、North、Up 分量形式标准差，用于描述解算内部不确定度，不等同于具有外部真值支撑的位置误差。", style="Note")
    add_picture(doc, ASSETS / "archived_rtk_fix_float_composition.png", "图9 归档moving-base RTK的FIX/FLOAT历元构成", 11.5)
    add_para(doc, "主站–从站1为 FIX 434、FLOAT 1398，FIX 占 23.69%；主站–从站2为 FIX 303、FLOAT 1494，FIX 占 16.86%。两条基线均以 FLOAT 为主。FIX 连续段统计按相邻历元严格 1 s 连续定义，主站–从站1为 190 段（中位 1 s、最长 15 s），主站–从站2为 134 段（中位 2 s、最长 13 s）。这些结果不能证明持续厘米级 moving-base 相对定位能力。")

    doc.add_paragraph("7.1 坐标框架说明", style="Heading 2")
    add_para(doc, "旧分析直接比较UTM网格E/N与RTKLIB局部真ENU，参考方向不同，因此旧基线残差统计不再作为正式结果。当前保存的数据尚不足以完整复现归档moving-base解算过程，因此暂不报告统一局部ENU框架下的基线残差统计。")

    doc.add_page_break()
    add_page_break_heading(doc, "8. 累计里程差与沿线相对位置")
    add_para(doc, "累计里程差由主站和从站在同一闭合主环线上的展开累计里程相减得到，仅用于描述从站相对主站的沿轨前后位置和阶段内变化，不是地图匹配误差，也不是 moving-base 直线基线残差。")
    add_picture(doc, ASSETS / "along_track_relative_position.png", "图10 从站相对主站的沿轨前后位置Δs", 14.5)
    along_rows = []
    for _, r in along.iterrows():
        along_rows.append([
            r.baseline,
            r.stage,
            f"{int(r.epochs)}",
            f"{r.start_delta_s_m:.1f}",
            f"{r.end_delta_s_m:.1f}",
            f"{r.end_delta_s_m-r.start_delta_s_m:+.1f}",
        ])
    add_table(doc, ["基线", "阶段", "历元", "起点Δs(m)", "终点Δs(m)", "阶段变化(m)"], along_rows, [3.0, 2.8, 1.6, 2.8, 2.8, 2.8], 8.2)
    add_para(doc, "主站–从站1的 Δs 整体为负，表示从站1总体位于主站后方；主站–从站2整体为正，表示从站2总体位于主站前方。80 km/h 阶段的相对位置变化较大，反映多车运行组织与相对前后位置变化，不应用 RMSE/P95 解释精度。")

    doc.add_page_break()
    add_page_break_heading(doc, "9. 结论与限制")
    doc.add_paragraph("9.1 主要结论", style="Heading 2")
    conclusions = [
        "固定电子轨道地图可以提供水平几何参考和沿轨一维位置参考，但不是独立高精度真值。",
        "三车均表现出明显同侧方向性偏置，无符号 d_perp 中包含较强的系统性几何偏差成分；一致的偏置方向提示可能存在共同误差来源，但现有数据无法分离各因素的具体贡献。",
        "5 m 为统一工程筛查口径。4/5/6/8 m 敏感性分析显示异常历元比例和异常段数量明显依赖阈值选择。",
        "在可匹配正常对照样本中，异常窗口表现出更高的 RINEX 中断比例；从站1和从站2的定位解中断比例也更高，支持异常与 GNSS 数据链路/定位解连续性退化之间存在关联，但不证明因果。",
        "固定空间区域存在重复定位解中断，提示环境相关 GNSS 性能退化；现有数据不能唯一归因于遮挡、NLOS 或多路径中的某一机制。",
        "Doppler 速度为正式速度阶段依据，与投影后沿轨速度的边界只相差约 1 s。",
        "归档 moving-base 正式解 FIX 占比为 23.69% 和 16.86%，全程主要由 FLOAT 状态构成。",
        "旧 UTM 网格基线比较与 RTKLIB 局部真 ENU 的参考方向不同，旧结果不再作为正式科学结论。",
        "归档 moving-base RTK 解目前不能由保存输入链完整复现，true-ENU 基线残差、FIX/FLOAT 条件残差和基线航向残差当前暂不发布。",
        "累计里程差只描述多车沿闭合轨道方向的相对前后位置，不属于定位误差。",
    ]
    for item in conclusions:
        add_bullet(doc, item)

    doc.add_paragraph("9.2 研究限制", style="Heading 2")
    limitations = [
        "缺少独立高精度厘米级轨迹真值。",
        "DTM 只作为二维水平几何参考，没有独立高程；0 m 仅为水平转换辅助椭球高。",
        "地图自身的位置不确定度未显式建模。",
        "有符号轨道横向匹配残差的同侧偏置来源尚无法唯一分离，且缺少沿正式里程分段结果。",
        "5 m、3 s 和 10 s 属于工程分析规则。",
        "异常—正常窗口的可匹配率有限，特别是主站和从站2。",
        "空间 Jaccard 受 25/50/100 m 离散尺度影响。",
        "归档 RTK 解的输入、配置与解算过程尚不足以支持完整复现。",
        "true-ENU 基线残差统计当前暂不发布。",
        "FLOAT 占比高，不能证明持续厘米级 moving-base 能力。",
    ]
    for item in limitations:
        add_bullet(doc, item)

    footer_text = "环形道正式运动段电子地图匹配实验报告"
    for sec in doc.sections:
        footer = sec.footer.paragraphs[0]
        footer.text = footer_text
        footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
        for run in footer.runs:
            run.font.size = Pt(8)
            run.font.color.rgb = RGBColor(120, 120, 120)
    doc.core_properties.title = "环形道正式运动段电子地图匹配实验报告"
    doc.core_properties.subject = "轨迹—轨道几何一致性、异常识别、速度阶段与 moving-base RTK 解质量"
    doc.core_properties.comments = f"Source report hash: {manifest['inputs'][0]['sha256']}"
    enforce_unicode_font(doc)
    doc.save(OUTPUT)


def build_changelog() -> None:
    text = f"""# 报告修改说明（最终版）

## 1. 交付文件与修改边界

- 来源报告：`{ORIGINAL}`
- 最终报告：`{OUTPUT}`
- 本轮只进行结构、语言、图题与版式收尾，未修改原始数据，未新增实验，未重新定义指标，也未发布 true-ENU 基线残差结果。

## 2. 正式报告化修改

1. 封面标题统一为《环形道正式运动段电子地图匹配实验报告》，删除版本字样与首页修订说明，页脚仅保留报告名。
2. 正文重排为“实验目的—数据与范围—方法与模型—几何一致性结果—异常与连续性—速度阶段—RTK解质量与坐标框架—沿线相对位置—结论与限制”九章结构。
3. 删除正文“9.3 技术自审”及 A–H 表，自审记录改为仅在本说明中保留。
4. 正文删除代码式字段名、内部状态标签和过度审计化表达，改为可直接阅读的专业中文。
5. 重绘图3，图中统一使用“轨道横向匹配残差 d_perp”，图题改为“图3 三车轨道横向匹配残差时序及5 m工程筛查异常段”。
6. 有符号横向残差结论改为“同侧偏置提示可能存在共同误差来源”，不再将共同来源写成已确定事实。
7. 速度阶段表改用“时间区间”，不再使用容易误解的“终点”。
8. RTK质量表下补充 ns、AR ratio 与 sde/sdn/sdu 的正式定义，并明确三分量形式标准差不等同于具有外部真值支撑的位置误差。
9. 坐标框架正文只保留科学结论：旧 UTM 网格 E/N 与 RTKLIB 局部真 ENU 参考方向不同，旧基线残差不再作为正式结果；归档运行的输入、配置与解算过程尚不足以支持完整复现，因此暂不报告统一局部 ENU 框架下的基线残差统计。

## 3. FIX 连续段 186/132 与 190/134 的差异原因

本轮核对了 `archived_rtk_solution_quality_summary.csv` 及其生成代码。Phase 1 的 186/132 使用“归档记录中相邻行均为 FIX”的状态连续定义，没有在中间缺失归档历元时切断。最终值 190/134 使用更严格的“相邻 FIX 历元时间差必须恰为 1 s”定义，会在缺秒处切分连续段。

- 主站–从站1共有 4 个缺秒切分边界：07:24:52→07:24:54、07:25:41→07:25:44、07:36:49→07:36:52、07:36:52→07:36:54，因此 186 段修正为 190 段。
- 主站–从站2共有 2 个缺秒切分边界：07:39:00→07:39:03、07:41:30→07:41:32，因此 132 段修正为 134 段。

故正式报告保留 190/134，其含义为“FIX 状态连续且时间严格 1 Hz 连续”。

## 4. 未发布项与技术边界

- true-ENU 基线残差、FIX/FLOAT 条件残差和基线航向残差仍不发布；旧 6–7 m 结果仅保留为坐标框架历史核查对照。
- d_perp 是轨道横向匹配残差，不是 HPE；5 m 是工程筛查阈值；异常—正常匹配对照只支持关联判断，不支持因果结论。
- AR ratio 是整数模糊度检验比值，不是定位置信度或 FIX 概率；Δs 只描述沿轨前后位置，不是定位误差。
- 二维 DTM 没有独立高程；0 m 只是水平坐标转换的共同辅助椭球高，不进入垂向结论。

## 5. A–H 技术自审记录

- A：未将地图参考写成独立真值。
- B：未将 d_perp 写成 HPE。
- C：未将异常与连续性的关联写成因果。
- D：未恢复旧 6–7 m 基线结果为正式科学结论。
- E：未将当前暂不发布的 true-ENU 结果伪装为正式结果。
- F：未将 AR ratio 写成定位置信度或 FIX 概率。
- G：未将累计里程差 Δs 写成定位误差。
- H：已报告三车同侧方向性偏置，但仅表述为“可能存在共同误差来源”，未将其写成已确定事实。
"""
    CHANGELOG.write_text(text, encoding="utf-8")


def main() -> int:
    build_report()
    build_changelog()
    print(OUTPUT)
    print(CHANGELOG)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
