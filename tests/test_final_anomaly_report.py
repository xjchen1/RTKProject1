import importlib
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw


EXPECTED_MD_NAME = "环形道正式运动段电子地图匹配实验报告_UTM正式里程综合修订版.md"
EXPECTED_DOCX_NAME = "环形道正式运动段电子地图匹配实验报告_UTM正式里程综合修订版.docx"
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

    def test_utm_formal_outputs_are_isolated_below_reports(self):
        self.assertEqual(
            self.report.UTM_FORMAL_ROOT,
            self.report.REPORT_ROOT / "utm_formal",
        )
        for path in (
            self.report.ANOMALY_REPORT_DIR,
            self.report.FORMAL_MAP_DIR,
            self.report.FORMAL_BASELINE_DIR,
            self.report.FORMAL_MAP_FIG_DIR,
            self.report.FORMAL_FIG_DIR,
            self.report.MAP_VALIDATION_DIR,
            self.report.MAP_VALIDATION_FIG_DIR,
        ):
            self.assertTrue(path.is_relative_to(self.report.UTM_FORMAL_ROOT))

    def test_user_template_is_external_read_only_input_with_locked_hash(self):
        self.assertEqual(
            self.report.USER_REPORT_TEMPLATE,
            Path("/Users/chenxingjian/Downloads/环形道正式运动段电子地图匹配实验报告.docx"),
        )
        self.assertEqual(
            self.report.USER_REPORT_TEMPLATE_SHA256,
            "e0c6592f03a3971e85491bcf79b76e81d8baaeb3f2bb2a49ece9717765fea10d",
        )
        self.assertNotEqual(self.report.REPORT_DOCX, self.report.USER_REPORT_TEMPLATE)
        self.assertEqual(
            self.report.SOURCE_TEMPLATE_FIG_DIR,
            self.report.UTM_FORMAL_ROOT / "source_template_figures",
        )


class FinalReportArtifactValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = importlib.import_module("generate_环形道_formal_motion_report")

    @staticmethod
    def _write_figure(path: Path, index: int, size=(640, 360)) -> None:
        image = Image.new("RGB", size, "white")
        if size[0] > 1 and size[1] > 1:
            draw = ImageDraw.Draw(image)
            accent = (
                (index * 37) % 220 + 20,
                (index * 71) % 220 + 20,
                (index * 103) % 220 + 20,
            )
            draw.rectangle((12, 12, size[0] - 13, size[1] - 13), outline=accent, width=8)
            for offset in range(0, size[0], 40):
                endpoint = min(size[0] - 1, offset + 100)
                draw.line(
                    (offset, size[1] - 30, endpoint, 30),
                    fill=accent,
                    width=3,
                )
            draw.text((24, 24), f"figure-{index}", fill="black")
        image.save(path)

    def _build_fixture(self, root: Path, *, references=None, small_index=None):
        image_paths = []
        for index in range(22):
            image_path = root / f"figure-{index}.png"
            size = (1, 1) if index == small_index else (640, 360)
            self._write_figure(image_path, index, size=size)
            image_paths.append(image_path)
        if references is None:
            references = list(range(22))

        lines = [
            "# 环形道正式运动段电子地图匹配实验报告",
            "",
            "## 1. 实验目的",
            "## 2. 实验数据与分析范围",
            "## 3. 异常数据分析",
            "短时异常段和持续异常段由统一规则动态识别。",
            "发现样本与独立验证统计均已给出。",
            "## 4. 方法与数学模型",
            "采用 EPSG:32650 进行 UTM 平面坐标转换。",
            "线路位置只取第 5 列正式累计里程。",
            "误差正式名称为垂直轨道方向误差。",
            "公式（6）：S_match = S_A + t(S_B - S_A)。",
            "口径切换核查已完成。",
            "Doppler 速度的基本观测方程。",
            "公式（13）：u^T v_r - b_dot_r = u^T v_s + lambda D - b_dot_s。",
            "公式（14）：v_Doppler = sqrt(v_E^2 + v_N^2)。",
        ]
        for index in range(10):
            lines.extend(["", f"| 表{index + 1} | 值 |", "| --- | --- |", f"| {index + 1} | ok |"])
        for position, image_index in enumerate(references, start=1):
            lines.extend(["", f"![图{position}]({image_paths[image_index].name})"])

        markdown = root / EXPECTED_MD_NAME
        docx = root / EXPECTED_DOCX_NAME
        markdown.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.report.markdown_to_docx(markdown, docx)
        return markdown, docx, image_paths

    def test_extract_source_template_figures_checks_template_and_four_images(self):
        expected_hashes = {
            "overview": "0610ba24dcdedcb1ce7cface75d00268d4111110c6c6072a81d46fc12c6ce08e",
            "main_filtered": "bd7f95b0b380979055cfdf81478c9220a9e3d104975c4c579f5c296d847d90e9",
            "rover1_filtered": "07a8ab114c5e33fa2f6f30fa7c662fae5ee75189213802bc80577e704f61626a",
            "rover2_filtered": "b20969d9ab164f4fb406f3b262bd2e3e78db05e42f2ca2111265b86e7df8dfff",
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            result = self.report.extract_source_template_figures(
                self.report.USER_REPORT_TEMPLATE,
                Path(temp_dir),
            )
            hashes = {
                key: self.report.sha256(path.read_bytes()).hexdigest()
                for key, path in result.items()
            }

        self.assertEqual(set(result), set(expected_hashes))
        self.assertEqual(hashes, expected_hashes)

    def test_validator_checks_titles_terms_dynamic_evidence_tables_figures_and_package(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            markdown, docx, _ = self._build_fixture(Path(temp_dir))

            result = self.report.validate_final_report_artifacts(markdown, docx)

        self.assertEqual(result["表格数"], 10)
        self.assertEqual(result["图片数"], 22)
        self.assertEqual(result["图片关系数"], 22)
        self.assertTrue(result["DOCX包完整"])

    def test_validator_rejects_repeated_source_figure(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            markdown, docx, _ = self._build_fixture(
                Path(temp_dir), references=[*range(21), 0]
            )

            with self.assertRaisesRegex(ValueError, "重复"):
                self.report.validate_final_report_artifacts(markdown, docx)

    def test_validator_rejects_one_pixel_placeholder(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            markdown, docx, _ = self._build_fixture(Path(temp_dir), small_index=0)

            with self.assertRaisesRegex(ValueError, "像素尺寸"):
                self.report.validate_final_report_artifacts(markdown, docx)

    def test_validator_rejects_source_and_embedded_figure_mismatch(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            markdown, docx, image_paths = self._build_fixture(Path(temp_dir))
            self._write_figure(image_paths[0], 99)

            with self.assertRaisesRegex(ValueError, "内容不一致"):
                self.report.validate_final_report_artifacts(markdown, docx)

    def test_validator_rejects_legacy_map_matching_method_terms(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            markdown, _, _ = self._build_fixture(Path(temp_dir))
            with markdown.open("a", encoding="utf-8") as stream:
                stream.write("垂直股道距离\n")
            docx = markdown.with_suffix(".docx")
            self.report.markdown_to_docx(markdown, docx)

            with self.assertRaisesRegex(ValueError, "旧本次方法术语"):
                self.report.validate_final_report_artifacts(markdown, docx)


if __name__ == "__main__":
    unittest.main()
