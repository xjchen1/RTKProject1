"""Content, terminology, and structure checks for the final Word report."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from docx import Document


ROOT = Path(__file__).resolve().parent
REPORTS = ROOT / "outputs/环形道/reports"
REVISED = ROOT / "outputs/环形道/revised_analysis"
ORIGINAL = REPORTS / "环形道正式运动段电子地图匹配实验报告_UTM正式里程综合修订版.docx"
OUTPUT = REPORTS / "环形道正式运动段电子地图匹配实验报告_最终版.docx"
CHANGELOG = REPORTS / "报告修改说明_最终版.md"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> int:
    manifest = json.loads((REVISED / "manifest.json").read_text(encoding="utf-8"))
    expected_original_hash = next(item["sha256"] for item in manifest["inputs"] if item["input_kind"] == "report")
    require(sha256(ORIGINAL) == expected_original_hash, "Original Word hash changed")
    require(OUTPUT.exists() and OUTPUT.stat().st_size > 1_000_000, "Final Word missing or unexpectedly small")
    require(CHANGELOG.exists() and CHANGELOG.stat().st_size > 3_000, "Final change log missing or unexpectedly small")

    doc = Document(OUTPUT)
    para_text = "\n".join(p.text for p in doc.paragraphs)
    table_text = "\n".join(" | ".join(cell.text for cell in row.cells) for table in doc.tables for row in table.rows)
    footer_text = "\n".join(p.text for section in doc.sections for p in section.footer.paragraphs)
    text = para_text + "\n" + table_text

    prohibited = [
        "专业修订最终版", "修订说明：", "9.3 技术自审",
        "historical_audit_only_not_scientific_conclusion", "BLOCKED", "no_eligible_control",
        "replay", "provenance", "原处理链图，术语按正文解释", "定位置信度", "Fix概率",
        "6–7 m", "6-7 m", "RTK RMSE 6.348", "RTK RMSE 7.194",
    ]
    for term in prohibited:
        require(term not in text, f"Prohibited report wording remains: {term}")

    required_phrases = [
        "环形道正式运动段电子地图匹配实验报告",
        "3. 数据处理方法与数学模型",
        "4. 轨迹—轨道几何一致性结果",
        "5. 异常识别与数据连续性分析",
        "6. 速度特征与速度阶段划分",
        "7. Moving-base RTK解质量与坐标框架说明",
        "图3 三车轨道横向匹配残差时序及5 m工程筛查异常段",
        "三车均表现出明显同侧方向性偏置",
        "提示其中可能存在共同误差来源",
        "5 m 作为统一工程筛查阈值",
        "同车、同阶段、等长度",
        "无可匹配正常对照窗口",
        "[07:11:31, 07:26:18)", "[07:26:18, 07:37:50)", "[07:37:50, 07:45:00]",
        "AR ratio（ambiguity validation ratio）为整数模糊度检验比值",
        "sde、sdn、sdu 为 RTKLIB 输出的 East、North、Up 分量形式标准差",
        "主站–从站1为 190 段", "主站–从站2为 134 段",
        "旧分析直接比较UTM网格E/N与RTKLIB局部真ENU",
        "暂不报告统一局部ENU框架下的基线残差统计",
        "Δs 不是定位误差", "9.2 研究限制",
    ]
    for phrase in required_phrases:
        require(phrase in text, f"Required report content missing: {phrase}")

    require(doc.paragraphs[0].text == "环形道正式运动段电子地图匹配实验报告", "Cover title is not exact")
    require(footer_text.strip().replace("\n", "") and "专业修订最终版" not in footer_text, "Footer still contains revision label")
    require(len(doc.tables) == 8, f"Unexpected table count: {len(doc.tables)}")
    require(len(doc.inline_shapes) == 10, f"Unexpected figure count: {len(doc.inline_shapes)}")
    require(len(doc.sections) == 4, f"Unexpected section count: {len(doc.sections)}")

    log = CHANGELOG.read_text(encoding="utf-8")
    for phrase in [
        "Phase 1 的 186/132", "最终值 190/134", "4 个缺秒切分边界", "2 个缺秒切分边界",
        "## 5. A–H 技术自审记录",
    ]:
        require(phrase in log, f"Change-log content missing: {phrase}")

    print("PASS: final report terminology, structure, core values, and change log verified")
    print(f"output_sha256={sha256(OUTPUT)}")
    print(f"paragraphs={len(doc.paragraphs)} tables={len(doc.tables)} figures={len(doc.inline_shapes)} sections={len(doc.sections)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
