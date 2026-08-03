import base64
import importlib
import tempfile
import unittest
from pathlib import Path


EXPECTED_MD_NAME = "环形道正式运动段电子地图匹配实验报告_异常数据分析修订版.md"
EXPECTED_DOCX_NAME = "环形道正式运动段电子地图匹配实验报告_异常数据分析修订版.docx"
LEGACY_FINALIZE_NAME = "环形道正式运动段电子地图匹配实验报告_Doppler速度修订_legacy_finalize.docx"


class FinalReportOutputContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = importlib.import_module("generate_环形道_formal_motion_report")
        cls.legacy = importlib.import_module("finalize_环形道_doppler_report")

    def test_final_report_uses_distinct_revision_filenames_under_report_root(self):
        self.assertEqual(self.report.REPORT_MD.parent, self.report.REPORT_ROOT)
        self.assertEqual(self.report.REPORT_DOCX.parent, self.report.REPORT_ROOT)
        self.assertEqual(self.report.REPORT_MD.name, EXPECTED_MD_NAME)
        self.assertEqual(self.report.REPORT_DOCX.name, EXPECTED_DOCX_NAME)
        self.assertNotEqual(
            self.report.REPORT_DOCX.name,
            "环形道正式运动段电子地图匹配实验报告.docx",
        )
        self.assertNotEqual(
            self.report.REPORT_DOCX.name,
            "环形道正式运动段电子地图匹配实验报告_Doppler速度修订_最终版.docx",
        )

    def test_legacy_finalize_helper_cannot_overwrite_any_report_delivery(self):
        self.assertEqual(self.legacy.OUTPUT_DOCX.parent, self.legacy.REPORT_DIR)
        self.assertEqual(self.legacy.OUTPUT_DOCX.name, LEGACY_FINALIZE_NAME)
        self.assertNotEqual(self.legacy.OUTPUT_DOCX, self.report.REPORT_DOCX)


class FinalReportArtifactValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = importlib.import_module("generate_环形道_formal_motion_report")

    def test_validator_checks_titles_terms_dynamic_evidence_tables_figures_and_package(self):
        one_pixel_png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
            "/w8AAusB9Y9Z4YQAAAAASUVORK5CYII="
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            image_path = root / "figure.png"
            image_path.write_bytes(one_pixel_png)
            lines = [
                "# 环形道正式运动段电子地图匹配实验报告",
                "",
                "## 1. 实验目的",
                "## 2. 实验数据与分析范围",
                "## 3. 异常数据分析",
                "短时异常段和持续异常段由统一规则动态识别。",
                "发现样本与独立验证统计均已给出。",
                "## 4. 方法与数学模型",
                "Doppler 速度的基本观测方程。",
                "公式（13）：u^T v_r - b_dot_r = u^T v_s + lambda D - b_dot_s。",
                "公式（14）：v_Doppler = sqrt(v_E^2 + v_N^2)。",
            ]
            for index in range(10):
                lines.extend(["", f"| 表{index + 1} | 值 |", "| --- | --- |", f"| {index + 1} | ok |"])
            for index in range(18):
                lines.extend(["", f"![图{index + 1}](figure.png)"])
            markdown = root / EXPECTED_MD_NAME
            docx = root / EXPECTED_DOCX_NAME
            markdown.write_text("\n".join(lines) + "\n", encoding="utf-8")
            self.report.markdown_to_docx(markdown, docx)

            result = self.report.validate_final_report_artifacts(markdown, docx)

        self.assertEqual(result["表格数"], 10)
        self.assertEqual(result["图片数"], 18)
        self.assertEqual(result["图片关系数"], 18)
        self.assertTrue(result["DOCX包完整"])


if __name__ == "__main__":
    unittest.main()
