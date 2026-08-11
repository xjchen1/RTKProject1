# 用户原稿与 UTM 正式里程成果合并 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 以用户提供的 Word 原稿为写作与版式母版，合并最新 UTM 垂直投影、第 5 列正式累计里程、异常分析和逐车 Doppler 结果，生成不覆盖原稿的综合修订版报告。

**Architecture:** 保留现有报告生成器的已验证计算数据流，只增加三层适配：固定并校验用户 Word 母版、提取原稿中仍有效的 4 幅 Google Earth 图片、使用母版样式生成新 DOCX。报告正文继续由动态结构化结果驱动，但改写为用户原稿的“统计理由—图表读法—结果判断—适用边界”顺序。

**Tech Stack:** Python 3.9+、python-docx、ZipFile、Pillow、pandas、matplotlib、unittest、Microsoft Word/文档渲染工具。

## Global Constraints

- 用户原稿固定为 `/Users/chenxingjian/Downloads/环形道正式运动段电子地图匹配实验报告.docx`，只读使用，SHA256 为 `e0c6592f03a3971e85491bcf79b76e81d8baaeb3f2bb2a49ece9717765fea10d`。
- 最终文件固定为 `outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_UTM正式里程综合修订版.docx`，不得覆盖原稿或已有修订版。
- 正式运动阶段固定为 2026-04-16 07:11:31 至 07:45:00。
- 地图匹配固定使用 EPSG:32650、固定两段主环线和有限线段垂直投影。
- 一维线路位置及下游分析只使用电子地图第 5 列正式累计里程。
- 第一幅速度图按三车分别展示 GPS L1 Doppler 速度；其他速度时间图不得保留“重点核查”标记。
- 异常分类只保留短时异常段和持续异常段；连续性和遮挡分析只是诊断维度。
- 原稿中的 4 幅 Google Earth 图片作为补充空间图保留；旧局部坐标公式截图和旧统计图不复用。
- 工作区已有的 KML 脚本修改和无关未跟踪文件不得加入提交。

---

## 文件结构

- Create: `artifact.md` — 已批准 Word 母版、输出文件和合并约束。
- Modify: `generate_环形道_formal_motion_report.py` — 新输出、母版校验、图片提取、用户式正文和母版化 DOCX。
- Modify: `tests/test_final_anomaly_report.py` — 交付文件、母版、图片与制品契约。
- Modify: `tests/test_anomaly_report_integration.py` — 正文、章节和 Word 样式回归测试。
- Generate: `outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_UTM正式里程综合修订版.md`。
- Generate: `outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_UTM正式里程综合修订版.docx`。
- Generate: `outputs/环形道/reports/utm_formal/source_template_figures/`。

---

### Task 1: 锁定母版和输出边界

**Files:**

- Create: `artifact.md`
- Modify: `tests/test_final_anomaly_report.py`
- Modify: `generate_环形道_formal_motion_report.py`

**Interfaces:**

- Produces: `USER_REPORT_TEMPLATE`、`USER_REPORT_TEMPLATE_SHA256`、`SOURCE_TEMPLATE_FIG_DIR`。

- [ ] **Step 1: 写失败测试**

在 `FinalReportOutputContractTests` 中加入：

```python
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
```

同时把测试中的期望输出名改成 `UTM正式里程综合修订版.md/.docx`。

- [ ] **Step 2: 验证测试失败**

Run: `.venv/bin/python -m unittest tests.test_final_anomaly_report.FinalReportOutputContractTests -v`

Expected: FAIL，母版常量不存在且输出名仍为旧修订版。

- [ ] **Step 3: 写最小实现**

创建 `artifact.md`，写明母版只读、九章结构、UTM/第 5 列口径、保留四幅 Google Earth 图片和新输出路径。生成器常量区加入：

```python
USER_REPORT_TEMPLATE = Path(
    "/Users/chenxingjian/Downloads/环形道正式运动段电子地图匹配实验报告.docx"
)
USER_REPORT_TEMPLATE_SHA256 = (
    "e0c6592f03a3971e85491bcf79b76e81d8baaeb3f2bb2a49ece9717765fea10d"
)
SOURCE_TEMPLATE_FIG_DIR = UTM_FORMAL_ROOT / "source_template_figures"
REPORT_MD = REPORT_ROOT / "环形道正式运动段电子地图匹配实验报告_UTM正式里程综合修订版.md"
REPORT_DOCX = REPORT_ROOT / "环形道正式运动段电子地图匹配实验报告_UTM正式里程综合修订版.docx"
```

- [ ] **Step 4: 验证测试通过**

Run: `.venv/bin/python -m unittest tests.test_final_anomaly_report.FinalReportOutputContractTests -v`

Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add artifact.md generate_环形道_formal_motion_report.py tests/test_final_anomaly_report.py
git commit -m "feat: lock user report integration template"
```

---

### Task 2: 提取并校验四幅 Google Earth 图片

**Files:**

- Modify: `tests/test_final_anomaly_report.py`
- Modify: `generate_环形道_formal_motion_report.py`

**Interfaces:**

- Consumes: Task 1 的母版常量。
- Produces: `extract_source_template_figures(template_path: Path, output_dir: Path) -> dict[str, Path]`。

- [ ] **Step 1: 写失败测试**

```python
def test_extract_source_template_figures_checks_template_and_four_images(self):
    with tempfile.TemporaryDirectory() as temp_dir:
        result = self.report.extract_source_template_figures(
            self.report.USER_REPORT_TEMPLATE, Path(temp_dir)
        )
        hashes = {
            key: self.report.sha256(path.read_bytes()).hexdigest()
            for key, path in result.items()
        }
    self.assertEqual(set(result), {"overview", "main_filtered", "rover1_filtered", "rover2_filtered"})
    self.assertEqual(
        hashes["overview"],
        "0610ba24dcdedcb1ce7cface75d00268d4111110c6c6072a81d46fc12c6ce08e",
    )
```

- [ ] **Step 2: 验证测试失败**

Run: `.venv/bin/python -m unittest tests.test_final_anomaly_report.FinalReportArtifactValidationTests.test_extract_source_template_figures_checks_template_and_four_images -v`

Expected: ERROR，提取函数尚不存在。

- [ ] **Step 3: 写最小实现**

```python
SOURCE_TEMPLATE_FIGURES = {
    "overview": ("word/media/image2.jpg", "电子地图与三车轨迹_GoogleEarth总览.jpg", "0610ba24dcdedcb1ce7cface75d00268d4111110c6c6072a81d46fc12c6ce08e"),
    "main_filtered": ("word/media/image14.png", "主站_剔除异常后_GoogleEarth.png", "bd7f95b0b380979055cfdf81478c9220a9e3d104975c4c579f5c296d847d90e9"),
    "rover1_filtered": ("word/media/image16.png", "从站1_剔除异常后_GoogleEarth.png", "07a8ab114c5e33fa2f6f30fa7c662fae5ee75189213802bc80577e704f61626a"),
    "rover2_filtered": ("word/media/image18.png", "从站2_剔除异常后_GoogleEarth.png", "b20969d9ab164f4fb406f3b262bd2e3e78db05e42f2ca2111265b86e7df8dfff"),
}

def extract_source_template_figures(template_path: Path, output_dir: Path) -> dict[str, Path]:
    actual = sha256(template_path.read_bytes()).hexdigest()
    if actual != USER_REPORT_TEMPLATE_SHA256:
        raise ValueError(f"用户报告母版SHA256不一致: {actual}")
    output_dir.mkdir(parents=True, exist_ok=True)
    result = {}
    with ZipFile(template_path) as archive:
        for key, (member, filename, expected) in SOURCE_TEMPLATE_FIGURES.items():
            blob = archive.read(member)
            if sha256(blob).hexdigest() != expected:
                raise ValueError(f"母版图片哈希不一致: {member}")
            target = output_dir / filename
            target.write_bytes(blob)
            result[key] = target
    return result
```

- [ ] **Step 4: 验证测试通过**

Run: `.venv/bin/python -m unittest tests.test_final_anomaly_report.FinalReportArtifactValidationTests.test_extract_source_template_figures_checks_template_and_four_images -v`

Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add generate_环形道_formal_motion_report.py tests/test_final_anomaly_report.py
git commit -m "feat: preserve approved Google Earth report figures"
```

---

### Task 3: 使用用户母版样式生成 DOCX

**Files:**

- Modify: `tests/test_anomaly_report_integration.py`
- Modify: `generate_环形道_formal_motion_report.py`

**Interfaces:**

- Produces: `clear_template_body(document) -> None`；扩展 `markdown_to_docx(markdown_path: Path, docx_path: Path, template_path: Optional[Path] = None) -> None`。

- [ ] **Step 1: 写失败测试**

```python
def test_markdown_to_docx_keeps_template_style_but_removes_old_body(self):
    with tempfile.TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        template = root / "template.docx"
        source = self.report.Document()
        source.styles["Normal"].font.name = "SimSun"
        source.sections[0].left_margin = self.report.Inches(1.25)
        source.add_paragraph("必须被清除的旧正文")
        source.save(template)
        markdown = root / "report.md"
        markdown.write_text("# 新标题\n\n新正文\n", encoding="utf-8")
        output = root / "output.docx"
        self.report.markdown_to_docx(markdown, output, template_path=template)
        result = self.report.Document(output)
    body = "\n".join(p.text for p in result.paragraphs)
    self.assertEqual(result.styles["Normal"].font.name, "SimSun")
    self.assertEqual(result.sections[0].left_margin, self.report.Inches(1.25))
    self.assertNotIn("必须被清除的旧正文", body)
    self.assertIn("新正文", body)
```

- [ ] **Step 2: 验证测试失败**

Run: `.venv/bin/python -m unittest tests.test_anomaly_report_integration.MarkdownDocxContractTests.test_markdown_to_docx_keeps_template_style_but_removes_old_body -v`

Expected: ERROR，旧函数不接受 `template_path`。

- [ ] **Step 3: 写最小实现**

```python
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from typing import Optional

def clear_template_body(document) -> None:
    body = document._element.body
    section_properties = body.sectPr
    for child in list(body):
        if child is not section_properties:
            body.remove(child)
    for relationship_id, relationship in list(document.part.rels.items()):
        if relationship.reltype == RT.IMAGE:
            document.part.drop_rel(relationship_id)

def markdown_to_docx(markdown_path: Path, docx_path: Path, template_path: Optional[Path] = None) -> None:
    document = Document(template_path) if template_path else Document()
    if template_path:
        clear_template_body(document)
    portrait_section = document.sections[0]
    portrait_width = portrait_section.page_width
    portrait_height = portrait_section.page_height
    portrait_left = portrait_section.left_margin
    portrait_right = portrait_section.right_margin
    portrait_top = portrait_section.top_margin
    portrait_bottom = portrait_section.bottom_margin
```

从现有函数的 `base_dir = markdown_path.parent` 开始保留既有解析循环；其输入、宽表横排、表格校验、图片插入和 `document.save(docx_path)` 行为不变。

主流程调用改为：

```python
markdown_to_docx(REPORT_MD, REPORT_DOCX, template_path=USER_REPORT_TEMPLATE)
```

- [ ] **Step 4: 验证全部转换契约**

Run: `.venv/bin/python -m unittest tests.test_anomaly_report_integration.MarkdownDocxContractTests -v`

Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add generate_环形道_formal_motion_report.py tests/test_anomaly_report_integration.py
git commit -m "feat: render report with approved Word template styles"
```

---

### Task 4: 合并用户式正文与最新图表

**Files:**

- Modify: `tests/test_anomaly_report_integration.py`
- Modify: `tests/test_final_anomaly_report.py`
- Modify: `generate_环形道_formal_motion_report.py`

**Interfaces:**

- Consumes: 现有 `build_report` 动态数据参数和 Task 2 的四图。
- Produces: 九章、10 表、22 图的综合修订 Markdown。

- [ ] **Step 1: 写失败测试**

```python
def test_report_uses_user_explanation_order_and_four_google_earth_figures(self):
    report_source = self.source[self.source.index("def build_report("):self.source.index("def lap_rows(")]
    for phrase in ("为什么采用这个统计口径", "图表怎么看", "结果说明", "需要注意的是"):
        self.assertIn(phrase, report_source)
    for filename in (
        "电子地图与三车轨迹_GoogleEarth总览.jpg",
        "主站_剔除异常后_GoogleEarth.png",
        "从站1_剔除异常后_GoogleEarth.png",
        "从站2_剔除异常后_GoogleEarth.png",
    ):
        self.assertIn(filename, report_source)
    self.assertNotIn("三车投影后速度共同中值识别", report_source)
    self.assertNotIn("重点核查", report_source)
```

最终制品 fixture 和验证器期望图片数由 18 改为 22。

- [ ] **Step 2: 验证测试失败**

Run:

```bash
.venv/bin/python -m unittest tests.test_anomaly_report_integration.AnomalyReportIntegrationTests.test_report_uses_user_explanation_order_and_four_google_earth_figures tests.test_final_anomaly_report.FinalReportArtifactValidationTests -v
```

Expected: FAIL，正文尚未插入四图且制品仍按 18 图验证。

- [ ] **Step 3: 写最小实现**

`main()` 创建输出目录后调用：

```python
extract_source_template_figures(USER_REPORT_TEMPLATE, SOURCE_TEMPLATE_FIG_DIR)
```

`build_report()` 保持九章和动态表格，在关键图表前后使用以下固定顺序：

```python
"为什么采用这个统计口径：正式时段只评价列车稳定运动过程，准备段仅用于确定运动起点。",
"图表怎么看：横轴为 GPST，三条曲线分别对应主站、从站1和从站2，各车速度独立计算和展示。",
"结果说明：三车速度平台与实验设定阶段总体一致，局部尖峰需要结合定位解和轨迹误差共同判断。",
"需要注意的是：速度图用于阶段识别和数据核查，不把单个尖峰直接解释为车辆真实瞬时加减速。",
```

第 2 章加入卫星影像总览；第 5 章三车剔除异常后的最新统计图后分别加入对应 Google Earth 图。图注明确“卫星影像用于空间展示，数值评价仍以 UTM 统计为准”。删除旧局部坐标、`d_map`、几何累计里程、三车共同速度中值和“重点核查”表述。

- [ ] **Step 4: 验证内容与制品契约**

Run:

```bash
.venv/bin/python -m unittest tests.test_anomaly_report_integration.AnomalyReportIntegrationTests tests.test_anomaly_report_integration.MarkdownDocxContractTests tests.test_final_anomaly_report -v
```

Expected: PASS，九章、10 表、22 图及最新术语全部满足契约。

- [ ] **Step 5: 提交**

```bash
git add generate_环形道_formal_motion_report.py tests/test_anomaly_report_integration.py tests/test_final_anomaly_report.py
git commit -m "feat: integrate user-authored report with UTM results"
```

---

### Task 5: 生成、核验并逐页检查最终 Word

**Files:**

- Generate: `outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_UTM正式里程综合修订版.md`
- Generate: `outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_UTM正式里程综合修订版.docx`

- [ ] **Step 1: 验证原稿哈希并运行完整测试**

```bash
shasum -a 256 '/Users/chenxingjian/Downloads/环形道正式运动段电子地图匹配实验报告.docx'
.venv/bin/python -m unittest discover -s tests -v
```

Expected: 哈希与 Global Constraints 一致，全部测试 PASS。

- [ ] **Step 2: 运行生成器**

Run: `.venv/bin/python generate_环形道_formal_motion_report.py`

Expected: 新综合修订版 Markdown、DOCX 和四幅母版图片生成成功，旧文件未覆盖。

- [ ] **Step 3: 验证制品结构**

```python
from generate_环形道_formal_motion_report import REPORT_DOCX, REPORT_MD, validate_final_report_artifacts
result = validate_final_report_artifacts(REPORT_MD, REPORT_DOCX)
assert result["表格数"] == 10
assert result["图片数"] == 22
assert result["图片关系数"] == 22
assert result["DOCX包完整"]
```

Expected: 10 表、22 幅唯一图片、DOCX 包完整；再次执行 `shasum` 确认原稿未变。

- [ ] **Step 4: 渲染全部页面**

```bash
.venv/bin/python /Users/chenxingjian/.codex/plugins/cache/openai-primary-runtime/documents/26.805.11740/skills/documents/render_docx.py 'outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_UTM正式里程综合修订版.docx' --output_dir /private/tmp/ringroad-user-report-render --emit_pdf --verbose
```

Expected: 若 LibreOffice 可用，输出全部页面 PNG；若仍缺少 `soffice`，使用 Microsoft Word 导出同一 DOCX 为 PDF，再用 `pdftoppm -png -r 150` 生成逐页 PNG。

- [ ] **Step 5: 逐页视觉检查和最终回归**

生成全部页面联系表并逐页检查：标题层级、正文与图表邻接、宽表横排、22 图无裁切/重复、中文无乱码、无异常空白页。发现问题只修改生成器并重复本任务。

Run:

```bash
.venv/bin/python -m unittest discover -s tests -v
git diff --check
```

Expected: 全部测试 PASS，`git diff --check` 无输出。

- [ ] **Step 6: 提交视觉修订（如有）**

```bash
git add generate_环形道_formal_motion_report.py tests/test_anomaly_report_integration.py tests/test_final_anomaly_report.py
git commit -m "fix: polish integrated Word report layout"
```

无代码变化时不创建空提交；生成的报告按项目既有策略留在输出目录。
