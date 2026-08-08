# 环形道报告 Google Earth 空间图替换 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将报告中 7 张空间图一一替换为采用 Google Earth 当前默认影像的截图，并保证轨迹、异常点、剔除点、配色、数量和报告引用均可复核。

**Architecture:** 新增一个与报告生成器解耦的 `google_earth_report` 模块，读取现有正式运动段 matched-points CSV 和固定中心线，生成 7 个仅供截图使用的 KMZ 与机器可读清单；Google Earth Web 负责显示当前默认影像并截图；同一模块再校验、裁切和添加统一图题/图例，输出 7 张最终 PNG。报告生成器只消费已验证的最终 PNG，不改变异常识别、地图匹配、Doppler、统计表和其他科研图的生成逻辑。

**Tech Stack:** Python 3.9+、pandas、NumPy、`xml.etree.ElementTree`、`zipfile`、Pillow、Google Earth Web、python-docx、unittest。

---

## 实施边界

- 只修改本计划明确列出的新模块、测试、依赖和报告引用。
- 不修改当前工作区中已有未提交变更的 `export_环形道_formal_motion_kml.py`。
- 不修改异常阈值 `distance_m > 5.0`、相邻异常合并规则、正式运动时间窗、固定中心线、圈次或地图匹配算法。
- 原 7 张科研绘图保留，不覆盖；最终截图统一写入 `outputs/环形道/reports/google_earth_figures/`。
- KMZ、原始截图和截图元数据放在 `outputs/环形道/reports/.google_earth_staging/`，不作为报告交付物。
- `outputs/` 已被 `.gitignore` 忽略；代码和测试正常提交，最终图片与报告留在用户指定目录，不强行加入 Git。

## 最终文件清单

最终目录必须恰好包含以下 7 张本次生成的图片：

1. `环形道_正式运动段_异常空间分布_GoogleEarth.png`
2. `主站_正式运动段_map_validation_GoogleEarth.png`
3. `从站1_正式运动段_map_validation_GoogleEarth.png`
4. `从站2_正式运动段_map_validation_GoogleEarth.png`
5. `主站_正式运动段_剔除后_map_validation_GoogleEarth.png`
6. `从站1_正式运动段_剔除后_map_validation_GoogleEarth.png`
7. `从站2_正式运动段_剔除后_map_validation_GoogleEarth.png`

---

### Task 1: 固化 7 张截图的数据契约与样式注册表

**Files:**

- Create: `tests/test_google_earth_report.py`
- Create: `src/rtk_project/google_earth_report.py`

- [ ] **Step 1: 先写失败测试，固定图件注册表、颜色和共同相机范围**

在 `tests/test_google_earth_report.py` 中加入：

```python
import unittest

import pandas as pd

from rtk_project.google_earth_report import (
    FINAL_FILENAMES,
    KML_COLORS,
    build_screenshot_specs,
    common_camera,
)


class GoogleEarthReportTests(unittest.TestCase):
    def setUp(self):
        self.centerline = pd.DataFrame(
            {
                "lon": [116.50, 116.54, 116.54, 116.50, 116.50],
                "lat": [39.96, 39.96, 40.00, 40.00, 39.96],
            }
        )

    def test_registry_contains_exactly_the_seven_approved_figures(self):
        specs = build_screenshot_specs(common_camera(self.centerline))
        self.assertEqual(len(specs), 7)
        self.assertEqual([spec.output_name for spec in specs], FINAL_FILENAMES)
        self.assertEqual(len(set(FINAL_FILENAMES)), 7)

    def test_approved_kml_colors_are_encoded_as_aabbggrr(self):
        self.assertEqual(KML_COLORS["centerline"], "ff00d4ff")
        self.assertEqual(KML_COLORS["main"], "ffb85700")
        self.assertEqual(KML_COLORS["rover1"], "ff006be5")
        self.assertEqual(KML_COLORS["rover2"], "ff3a8f2a")
        self.assertEqual(KML_COLORS["retained"], "ffbf2c7b")
        self.assertEqual(KML_COLORS["removed"], "ff2827d6")

    def test_all_specs_share_one_north_up_untilted_camera(self):
        camera = common_camera(self.centerline)
        self.assertEqual(camera.heading, 0.0)
        self.assertEqual(camera.tilt, 0.0)
        self.assertGreater(camera.range_m, 0.0)
        for spec in build_screenshot_specs(camera):
            self.assertEqual(spec.camera, camera)
```

- [ ] **Step 2: 运行测试并确认因模块不存在而失败**

Run:

```bash
PYTHONPATH=src .venv/bin/python -m unittest tests.test_google_earth_report -v
```

Expected: `ModuleNotFoundError: No module named 'rtk_project.google_earth_report'`。

- [ ] **Step 3: 实现最小数据模型和注册表**

在 `src/rtk_project/google_earth_report.py` 中实现：

```python
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple


STRICT_ANOMALY_THRESHOLD_M = 5.0
VEHICLES = ("主站", "从站1", "从站2")
KML_COLORS = {
    "centerline": "ff00d4ff",  # yellow
    "main": "ffb85700",        # blue
    "rover1": "ff006be5",      # orange
    "rover2": "ff3a8f2a",      # green
    "retained": "ffbf2c7b",    # purple
    "removed": "ff2827d6",     # red
}
FINAL_FILENAMES = [
    "环形道_正式运动段_异常空间分布_GoogleEarth.png",
    "主站_正式运动段_map_validation_GoogleEarth.png",
    "从站1_正式运动段_map_validation_GoogleEarth.png",
    "从站2_正式运动段_map_validation_GoogleEarth.png",
    "主站_正式运动段_剔除后_map_validation_GoogleEarth.png",
    "从站1_正式运动段_剔除后_map_validation_GoogleEarth.png",
    "从站2_正式运动段_剔除后_map_validation_GoogleEarth.png",
]


@dataclass(frozen=True)
class Camera:
    longitude: float
    latitude: float
    range_m: float
    heading: float = 0.0
    tilt: float = 0.0


@dataclass(frozen=True)
class ScreenshotSpec:
    key: str
    title: str
    output_name: str
    kind: str
    vehicle: Optional[str]
    camera: Camera
    legend_items: Tuple[Tuple[str, str, str], ...]
```

`common_camera(centerline)` 是纯函数，必须从调用方传入的固定中心线经纬度边界计算中心和统一 `range_m`，四周保留 8% 边距；不得在模块导入时读磁盘，也不得为每张图单独自适应缩放。`build_screenshot_specs(camera)` 按“最终文件清单”的固定顺序返回 7 个规格。

- [ ] **Step 4: 运行测试并确认通过**

Run:

```bash
PYTHONPATH=src .venv/bin/python -m unittest tests.test_google_earth_report -v
```

Expected: 3 tests pass。

- [ ] **Step 5: 提交本任务**

```bash
git add src/rtk_project/google_earth_report.py tests/test_google_earth_report.py
git commit -m "feat: define Google Earth report figure specs"
```

---

### Task 2: 以现有分析结果生成可核对的 7 个 KMZ 图层

**Files:**

- Modify: `src/rtk_project/google_earth_report.py`
- Modify: `tests/test_google_earth_report.py`

- [ ] **Step 1: 写失败测试，固定严格异常、剔除集合和断线规则**

用临时 DataFrame 覆盖下列行为：

```python
def test_strict_anomalies_use_greater_than_not_greater_or_equal(self):
    frame = sample_frame(distances=[4.9, 5.0, 5.1])
    strict = strict_anomaly_points(frame)
    self.assertEqual(strict["distance_m"].tolist(), [5.1])

def test_removed_points_are_full_minus_retained_by_timestamp(self):
    full = sample_frame(times=["00:00:00", "00:00:01", "00:00:02"])
    retained = full.iloc[[0, 2]].copy()
    removed = excluded_points(full, retained)
    self.assertEqual(removed["time"].dt.strftime("%H:%M:%S").tolist(), ["00:00:01"])

def test_track_segments_break_when_time_gap_exceeds_two_seconds(self):
    frame = sample_frame(times=["00:00:00", "00:00:01", "00:00:04"])
    segments = split_track_segments(frame, max_gap_seconds=2.0)
    self.assertEqual([len(segment) for segment in segments], [2, 1])
```

同时测试：缺少 `time/lat/lon/distance_m`、重复时间、无效经纬度、filtered 中出现 full 不存在的历元时，函数必须抛出包含文件/车辆上下文的 `ValueError`，不得静默丢点。

- [ ] **Step 2: 运行测试并确认新测试失败**

Run:

```bash
PYTHONPATH=src .venv/bin/python -m unittest tests.test_google_earth_report -v
```

Expected: 新 helper 尚不存在或断言失败。

- [ ] **Step 3: 实现输入校验和点集派生**

在模块中新增 `load_matched_points(path, context)`、`strict_anomaly_points(frame)`、`excluded_points(full, retained)` 和 `split_track_segments(frame, max_gap_seconds=2.0)` 四个纯数据处理入口。

具体约束：

- `time` 统一解析为 `datetime64[ns]`；`lat/lon/distance_m` 强制为有限数值。
- 严格异常只用 `distance_m > STRICT_ANOMALY_THRESHOLD_M`。
- 剔除位置以 full 和 retained 的时间戳集合差得到，不按 `distance_m > 5` 反推，因为“全部异常段”还含合并区间中的桥接历元。
- 轨迹按时间排序，相邻间隔 `> 2.0 s` 时断开，避免 Google Earth 用直线跨越定位中断。
- 中心线直接使用项目现有 `load_electronic_map(MAP_DIR)` 与 `build_main_loop(...)` 的结果；不重新解释或简化中心线。

- [ ] **Step 4: 写失败测试，检查 KMZ 内容、样式和数量清单**

对临时数据执行 `build_kmz_bundle(...)`，解压每个 KMZ 的 `doc.kml` 后断言：

```python
self.assertEqual(len(list(staging.glob("*.kmz"))), 7)
self.assertIn("<heading>0.0</heading>", kml)
self.assertIn("<tilt>0.0</tilt>", kml)
self.assertIn(KML_COLORS["centerline"], kml)
self.assertEqual(manifest_view["layer_counts"]["strict_anomaly"], 1)
self.assertEqual(count_point_coordinates(kml, folder_name="严格异常点"), 1)
```

并读取 `capture_manifest.json` 断言：

- `schema_version == 1`；
- 恰好 7 个视图；
- 每个视图记录 `source_csv_sha256`、中心线 SHA-256、相机参数和各层点数；
- 三车全量图的异常数分别等于各 CSV 的 `distance_m > 5` 数；
- 剔除后图满足 `full_count == retained_count + removed_count`；
- 三车异常图按车辆分别记数，不合并成一个不可核查的总数。

- [ ] **Step 5: 实现 KMZ 构建**

新增 `build_kmz_bundle(centerline, full_by_vehicle, retained_by_vehicle, staging_dir)`，返回生成的 `capture_manifest.json` 路径。

每个 `.kmz` 包含 `doc.kml` 和 `files/red_x.png`：

- 固定中心线：黄色 LineString；
- 单车全量：车辆身份色 LineString + 严格异常红色实心点；
- 单车剔除后：紫色 LineString + full-retained 的红色叉号；
- 三车异常：主站蓝、从站1橙、从站2绿的严格异常点；
- KML 使用 WGS84 `lon,lat,0`，不得写成 `lat,lon,0`；
- 红叉图标打包进 KMZ，避免依赖外部图标 URL；
- 所有视图写入完全相同的 `<LookAt>`；
- 每个 Placemark 的 description 写明车辆、层类型和实际点数。

- [ ] **Step 6: 运行单元测试**

Run:

```bash
PYTHONPATH=src .venv/bin/python -m unittest tests.test_google_earth_report -v
```

Expected: all pass。

- [ ] **Step 7: 提交本任务**

```bash
git add src/rtk_project/google_earth_report.py tests/test_google_earth_report.py
git commit -m "feat: build auditable Google Earth KMZ layers"
```

---

### Task 3: 增加 prepare/finalize/verify 命令与截图质量闸门

**Files:**

- Create: `prepare_环形道_google_earth_report_figures.py`
- Modify: `src/rtk_project/google_earth_report.py`
- Modify: `tests/test_google_earth_report.py`
- Modify: `pyproject.toml`

- [ ] **Step 1: 写失败测试，固定原始截图元数据和成品图验证**

新增六个明确测试：`test_finalize_requires_capture_metadata_for_every_view`、`test_finalize_rejects_capture_smaller_than_1600_by_900`、`test_finalize_rejects_non_north_up_or_nonzero_tilt`、`test_finalize_rejects_hidden_attribution_flag`、`test_verify_requires_seven_distinct_png_hashes`、`test_finalize_keeps_bottom_attribution_strip_unchanged`。

`capture_metadata.json` 的每个视图必须包含：

```json
{
  "capture_date": "2026-08-08",
  "source": "Google Earth Web current default imagery",
  "source_url": "https://earth.google.com/web/",
  "north_up": true,
  "tilt_degrees": 0,
  "same_extent": true,
  "attribution_visible": true,
  "raw_png": "raw/视图名.png"
}
```

注意：`attribution_visible` 是人工核对后的可审计声明，不尝试用脆弱 OCR 猜测；程序另外保证最终处理时底部 80 px 归属区域像素不被覆盖。

- [ ] **Step 2: 运行测试并确认失败**

Run:

```bash
PYTHONPATH=src .venv/bin/python -m unittest tests.test_google_earth_report -v
```

- [ ] **Step 3: 实现截图成品处理与验证**

新增 `finalize_captures(staging_dir, output_dir)` 和 `verify_final_figures(output_dir, manifest_path)` 两个入口；前者返回 7 个成品路径，后者返回包含 `verified_figures`、尺寸、哈希和逐图计数核对结果的字典。

处理规则：

- 原始截图不得低于 1600×900；若各图尺寸不同则失败，不自动拉伸。
- 只在顶部安全区叠加统一中文图题，在左上安全区叠加半透明图例；不覆盖底部 Google Earth 版权/影像来源标识。
- 图例文字与 spec 完全一致：中心线、实际轨迹/保留轨迹、严格异常点/被剔除位置。
- 最终保持统一尺寸和 sRGB PNG；不对卫星底图做会改变判读的增强或降噪。
- 成品验证检查 7 个文件均存在、尺寸一致、SHA-256 各异、非空且与 manifest 一一对应。

- [ ] **Step 4: 添加可重复执行的根目录命令脚本**

`prepare_环形道_google_earth_report_figures.py` 使用 `argparse`，提供三个子命令：

```bash
PYTHONPATH=src .venv/bin/python prepare_环形道_google_earth_report_figures.py prepare
PYTHONPATH=src .venv/bin/python prepare_环形道_google_earth_report_figures.py finalize
PYTHONPATH=src .venv/bin/python prepare_环形道_google_earth_report_figures.py verify
```

行为：

- `prepare`：读取现有 6 个 CSV、加载固定中心线、生成 7 个 KMZ 和 `capture_manifest.json`；终端打印每图各层点数。
- `finalize`：读取人工放入 `raw/` 的 7 张截图及 `capture_metadata.json`，生成最终 PNG。
- `verify`：核对最终 PNG、数据清单和截图元数据，输出一张汇总表并以非零状态码报告失败。
- 所有默认路径都相对项目根目录解析，不依赖当前 shell 的工作目录。

- [ ] **Step 5: 显式声明 Pillow 依赖**

在 `pyproject.toml` 的 dependencies 中加入：

```toml
  "Pillow",
```

虽然当前环境可由 python-docx 间接获得 Pillow，本项目现在直接导入它做截图处理，因此必须成为直接依赖。

- [ ] **Step 6: 运行测试与帮助命令**

Run:

```bash
PYTHONPATH=src .venv/bin/python -m unittest tests.test_google_earth_report -v
PYTHONPATH=src .venv/bin/python prepare_环形道_google_earth_report_figures.py --help
PYTHONPATH=src .venv/bin/python prepare_环形道_google_earth_report_figures.py prepare --help
```

Expected: tests pass；两个 help 命令退出码为 0。

- [ ] **Step 7: 提交本任务**

```bash
git add pyproject.toml prepare_环形道_google_earth_report_figures.py src/rtk_project/google_earth_report.py tests/test_google_earth_report.py
git commit -m "feat: prepare and validate Google Earth captures"
```

---

### Task 4: 使用 Google Earth 当前默认影像采集 7 张原始截图

**Files:**

- Generate (ignored): `outputs/环形道/reports/.google_earth_staging/*.kmz`
- Generate (ignored): `outputs/环形道/reports/.google_earth_staging/capture_manifest.json`
- Create (ignored): `outputs/环形道/reports/.google_earth_staging/capture_metadata.json`
- Create (ignored): `outputs/环形道/reports/.google_earth_staging/raw/*.png`
- Generate (ignored): `outputs/环形道/reports/google_earth_figures/*.png`

- [ ] **Step 1: 从当前正式运动分析产物生成 staging bundle**

Run:

```bash
PYTHONPATH=src .venv/bin/python prepare_环形道_google_earth_report_figures.py prepare
```

Expected real-data counts must be reconciled against the current CSVs, not hard-coded. The current baseline is expected to be approximately:

| 车辆 | 全量 | `distance_m > 5` | 剔除后保留 | 被剔除 |
|---|---:|---:|---:|---:|
| 主站 | 1932 | 156 | 1737 | 195 |
| 从站1 | 1832 | 59 | 1764 | 68 |
| 从站2 | 1797 | 139 | 1627 | 170 |

如实际 CSV 已变化，以脚本从源数据重新计算的值为准，但必须逐项解释差异后才能继续。

- [ ] **Step 2: 在 Google Earth Web 中逐个导入和截图**

执行时使用 `computer-use:computer-use` skill 操作 Chrome 中的 `https://earth.google.com/web/`：

1. 逐个导入 staging 目录中的 KMZ；每次只显示当前视图，避免旧图层叠加。
2. 等待影像瓦片全部清晰加载。
3. 使用 KMZ 的共同 LookAt；确认指南针正北朝上、倾斜角 0，且 7 张图范围相同。
4. 折叠不必要侧栏，但保留 Google Earth 版权、影像来源和影像日期（若界面提供）。
5. 截取至少 1600×900 的 PNG，按 manifest 中 `raw_png` 名称保存。
6. 每张截图人工核对中心线落在环形道上，无经纬度颠倒、整体平移、残留图层或未加载瓦片。

这是唯一需要浏览器视觉确认的步骤。若 Google Earth Web 拒绝本地 KMZ、不能稳定保持共同视角或无法保留归属标识，应停止并报告阻塞，不得用其他卫星底图冒充 Google Earth。

- [ ] **Step 3: 写入真实截图元数据**

按 Task 3 契约创建 `capture_metadata.json`。`capture_date` 填实际截图日期；只有亲眼确认后才能把 `north_up`、`same_extent`、`attribution_visible` 写为 `true`。

- [ ] **Step 4: 生成并验证最终 7 张 PNG**

Run:

```bash
PYTHONPATH=src .venv/bin/python prepare_环形道_google_earth_report_figures.py finalize
PYTHONPATH=src .venv/bin/python prepare_环形道_google_earth_report_figures.py verify
```

Expected: `verified_figures == 7`，所有数据计数一致，所有图片尺寸一致，底部归属区域未被后处理覆盖。

- [ ] **Step 5: 人工打开 7 张成品图逐张核对**

检查：

- 三张全量图分别为蓝/橙/绿轨迹，中心线黄，严格异常红点；
- 三张剔除后图均为紫色保留轨迹，红叉表示全部被剔除位置；
- 三车异常图只有严格 `distance_m > 5 m` 点，主站蓝、从站1橙、从站2绿；
- 7 张图方向、范围、清晰度、字号一致；
- 归属标识完整，图题/图例不遮挡重要轨迹。

本任务只生成 ignored outputs，不创建 Git commit。

---

### Task 5: 把报告的 7 个空间图引用切换到 Google Earth 成品图

**Files:**

- Modify: `generate_环形道_formal_motion_report.py:93-100`
- Modify: `generate_环形道_formal_motion_report.py:2215`
- Modify: `generate_环形道_formal_motion_report.py:2301-2341`
- Modify: `tests/test_anomaly_report_integration.py`
- Modify: `tests/test_final_anomaly_report.py`

- [ ] **Step 1: 写失败的报告集成测试**

在 `tests/test_anomaly_report_integration.py` 增加常量和断言：

```python
expected_google_earth_images = [
    "google_earth_figures/环形道_正式运动段_异常空间分布_GoogleEarth.png",
    "google_earth_figures/主站_正式运动段_map_validation_GoogleEarth.png",
    "google_earth_figures/从站1_正式运动段_map_validation_GoogleEarth.png",
    "google_earth_figures/从站2_正式运动段_map_validation_GoogleEarth.png",
    "google_earth_figures/主站_正式运动段_剔除后_map_validation_GoogleEarth.png",
    "google_earth_figures/从站1_正式运动段_剔除后_map_validation_GoogleEarth.png",
    "google_earth_figures/从站2_正式运动段_剔除后_map_validation_GoogleEarth.png",
]
for image in expected_google_earth_images:
    self.assertIn(image, self.source)
self.assertNotIn("![异常空间分布](anomaly_analysis/环形道_正式运动段_异常空间分布.png)", self.source)
self.assertNotIn("../figures/formal_motion_map_validation/主站_正式运动段_map_validation.png", self.source)
self.assertIn("Google Earth 当前默认影像", self.source)
self.assertIn("d_perp > 5 m", self.source)
```

在最终报告测试中保留总图片数 18 的断言，并新增“7 个新空间图路径存在且 SHA-256 各异”。不要把真实 Google Earth 文件带入单元测试；使用临时 PNG fixture 覆盖 `markdown_to_docx`/validator 路径。

- [ ] **Step 2: 运行相关测试并确认失败**

Run:

```bash
PYTHONPATH=src .venv/bin/python -m unittest tests.test_anomaly_report_integration tests.test_final_anomaly_report -v
```

- [ ] **Step 3: 更新报告常量、引用和图注**

在报告生成器增加：

```python
GOOGLE_EARTH_FIG_DIR = REPORT_ROOT / "google_earth_figures"
```

将 7 个 Markdown 图片路径改为 `google_earth_figures/<最终文件名>`。配套文字必须说明：

- 底图为 Google Earth 当前默认影像，截图日期来自 `capture_metadata.json`；
- 全量单车图红点为严格 `d_perp > 5 m`；
- 剔除后红叉为被“全部异常段”规则剔除的位置，因此数量可能大于严格超限点数；
- Google Earth 图只表达空间背景，Mean/RMSE/P95/Max 等精确指标仍以表格为准；
- 不把卫星图中看见的建筑或植被直接写成唯一遮挡成因。

新增 `load_google_earth_capture_date()`，缺失或无效元数据时报告生成应明确失败，避免图注写入虚构日期。

- [ ] **Step 4: 先运行相关测试，再运行全套测试**

Run:

```bash
PYTHONPATH=src .venv/bin/python -m unittest tests.test_anomaly_report_integration tests.test_final_anomaly_report -v
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```

Expected: all tests pass；原基线约 118 个测试，新增测试后总数应增加，不得减少或跳过原测试。

- [ ] **Step 5: 提交本任务**

```bash
git add generate_环形道_formal_motion_report.py tests/test_anomaly_report_integration.py tests/test_final_anomaly_report.py
git commit -m "feat: embed Google Earth spatial figures in report"
```

---

### Task 6: 重新生成 Markdown/Word 报告并做完整回归核对

**Files:**

- Regenerate (ignored): `outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_异常数据分析修订版.md`
- Regenerate (ignored): `outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_异常数据分析修订版.docx`
- Render temporarily: a `mktemp -d` directory outside delivery outputs

- [ ] **Step 1: 再次验证 7 张 Google Earth 成品图**

Run:

```bash
PYTHONPATH=src .venv/bin/python prepare_环形道_google_earth_report_figures.py verify
```

Expected: 7/7 verified。

- [ ] **Step 2: 重新运行报告生成器**

Run:

```bash
PYTHONPATH=src .venv/bin/python generate_环形道_formal_motion_report.py
```

Expected: Markdown 和 DOCX 均写入 `outputs/环形道/reports/`，生成器内置 artifact validation 通过。

- [ ] **Step 3: 对数值结果做不变性核对**

将生成前后以下 CSV 的 SHA-256 或 DataFrame 内容作比较；空间截图替换不得改变它们：

- `formal_motion_map_validation/环形道_正式运动段_map_validation_summary.csv`
- `anomaly_analysis/环形道_正式运动段_全部异常段明细.csv`
- `anomaly_analysis/环形道_正式运动段_异常剔除前后对比.csv`
- Doppler 与投影速度统计 CSV；
- moving-base baseline 统计 CSV。

若报告生成器按设计重写相同内容，文件时间可变，但数值与行列必须相同。

- [ ] **Step 4: 做源码和完整测试验证**

Run:

```bash
git ls-files '*.py' -z | xargs -0 .venv/bin/python -m py_compile
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```

Expected: compile exit 0；all tests pass。

- [ ] **Step 5: 使用 documents skill 渲染最终 DOCX**

执行时先读取并遵循 `documents:documents` skill，然后运行其渲染脚本，例如：

```bash
render_dir="$(mktemp -d)"
.venv/bin/python /Users/chenxingjian/.codex/plugins/cache/openai-primary-runtime/documents/26.805.11740/skills/documents/render_docx.py \
  outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_异常数据分析修订版.docx \
  --output_dir "$render_dir"
```

不要删除用户交付目录中的任何文件。临时渲染目录仅用于逐页检查。

- [ ] **Step 6: 逐页视觉检查并形成验收记录**

检查全部页面，重点确认：

- 7 张 Google Earth 图均已替换且没有旧图混入；
- 图像不模糊、不拉伸、不裁掉归属标识；
- 图题、图注、图号、分页正常；
- 其余 11 张图、统计表、公式和章节顺序不变；
- 报告总图片数仍为 18；
- Word 包内 18 个图片引用均能解析，7 个空间图哈希各异。

- [ ] **Step 7: 检查 Git 边界和最终交付路径**

Run:

```bash
git status --short
git log --oneline -6
```

确认没有修改用户现有的 `export_环形道_formal_motion_kml.py` 变更，也没有提交 `.workbuddy*`、`.codex/` 或 ignored outputs。最终向用户提供两个可点击路径：

- `outputs/环形道/reports/google_earth_figures/`
- `outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_异常数据分析修订版.docx`

---

## 完成定义

- 7 个截图规格、KMZ 数据层和数据计数有单元测试。
- 7 张真实 Google Earth 当前默认影像截图均通过人工与程序核查。
- Google 归属标识保留，截图日期有真实元数据来源。
- 报告 7 个指定位置全部换图，图片总数仍为 18。
- 异常阈值和所有既有数值结果不变。
- 全套测试、Python 编译、DOCX 结构验证和逐页视觉检查全部通过。
