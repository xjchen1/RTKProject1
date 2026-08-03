"""生成环形道 Doppler 速度修订报告的最终 Word 文件。

脚本仅修改报告中的相关段落和图片：
1. 将试验时段图替换为三车独立 Doppler 速度图；
2. 将 Doppler 观测方程和水平速度公式移到“算法与数学模型”；
3. 将基线图替换为基线长度与 Doppler 速度图。
"""

from __future__ import annotations

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from lxml import etree


ROOT = Path(__file__).resolve().parent
REPORT_DIR = ROOT / "outputs" / "环形道" / "reports"
SOURCE_DOCX = Path(
    "/Users/chenxingjian/Downloads/"
    "环形道正式运动段电子地图匹配实验报告_Doppler速度修订_基线Doppler图替换.docx"
)
OUTPUT_DOCX = REPORT_DIR / "环形道正式运动段电子地图匹配实验报告_Doppler速度修订_legacy_finalize.docx"
SCOPE_FIGURE = REPORT_DIR / "环形道_实验时段划分与沿线相对位置零点_三车Doppler速度.png"
BASELINE_FIGURE = REPORT_DIR / "环形道_正式运动段基线长度与Doppler速度随时间变化.png"

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W_NS}

DESCRIPTION_START = "下图把准备段、正式分析时段和沿线相对位置零点放在同一张图中。"
NEW_DESCRIPTION = (
    "下图把准备段、正式分析时段和沿线相对位置零点放在同一张图中。"
    "上半部分别展示主站、从站1和从站2的 GPS L1 Doppler 速度 5 历元滑动中值，"
    "用于说明各车从静止进入正式运动的时间边界；该纯速度图不叠加异常色带。"
    "下半部分在固定轨道中心线上标出共同零点位置。"
)

FORMULA_PARAGRAPH_STARTS = (
    "Doppler 速度的基本观测方程",
    "公式（13）：",
    "同一历元使用多颗卫星的 Doppler 方程",
    "公式（14）：",
    "本报告的 Doppler 速度采用 GPS L1 D1C 观测",
)


def _paragraph_text(paragraph: etree._Element) -> str:
    return "".join(paragraph.xpath(".//w:t/text()", namespaces=NS))


def _find_single_paragraph(paragraphs: list[etree._Element], start: str) -> etree._Element:
    matches = [paragraph for paragraph in paragraphs if _paragraph_text(paragraph).startswith(start)]
    if len(matches) != 1:
        raise RuntimeError(f"期望唯一段落以 {start!r} 开头，实际找到 {len(matches)} 个")
    return matches[0]


def _replace_paragraph_text(paragraph: etree._Element, text: str) -> None:
    text_nodes = paragraph.xpath(".//w:t", namespaces=NS)
    if not text_nodes:
        raise RuntimeError("目标段落不包含文本节点")
    text_nodes[0].text = text
    for node in text_nodes[1:]:
        node.text = ""


def _updated_document_xml(document_xml: bytes) -> bytes:
    parser = etree.XMLParser(remove_blank_text=False)
    root = etree.fromstring(document_xml, parser=parser)
    body = root.find("w:body", namespaces=NS)
    if body is None:
        raise RuntimeError("无法找到 Word 文档主体")

    paragraph_tag = f"{{{W_NS}}}p"
    paragraphs = [element for element in body if element.tag == paragraph_tag]
    description = _find_single_paragraph(paragraphs, DESCRIPTION_START)
    _replace_paragraph_text(description, NEW_DESCRIPTION)

    section_four = _find_single_paragraph(paragraphs, "4. 轨迹地图匹配结果")
    formula_paragraphs = [
        _find_single_paragraph(paragraphs, start) for start in FORMULA_PARAGRAPH_STARTS
    ]
    for paragraph in formula_paragraphs:
        section_four.addprevious(paragraph)

    return etree.tostring(
        root,
        xml_declaration=True,
        encoding="UTF-8",
        standalone=True,
    )


def _copy_zip_entry(target: ZipFile, info: ZipInfo, data: bytes) -> None:
    copied = ZipInfo(info.filename, date_time=info.date_time)
    copied.compress_type = info.compress_type
    copied.comment = info.comment
    copied.extra = info.extra
    copied.internal_attr = info.internal_attr
    copied.external_attr = info.external_attr
    copied.create_system = info.create_system
    copied.flag_bits = info.flag_bits
    target.writestr(copied, data, compress_type=info.compress_type or ZIP_DEFLATED)


def build_report() -> Path:
    for path in (SOURCE_DOCX, SCOPE_FIGURE, BASELINE_FIGURE):
        if not path.is_file():
            raise FileNotFoundError(path)

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    replacements = {
        "word/media/image1.png": SCOPE_FIGURE.read_bytes(),
        "word/media/image25.png": BASELINE_FIGURE.read_bytes(),
    }

    with ZipFile(SOURCE_DOCX, "r") as source:
        document_xml = _updated_document_xml(source.read("word/document.xml"))
        with ZipFile(OUTPUT_DOCX, "w") as target:
            for info in source.infolist():
                if info.filename == "word/document.xml":
                    data = document_xml
                else:
                    data = replacements.get(info.filename, source.read(info.filename))
                _copy_zip_entry(target, info, data)

    return OUTPUT_DOCX


if __name__ == "__main__":
    print(build_report())
