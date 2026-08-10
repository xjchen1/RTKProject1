# 环形道 UTM 正式里程报告修订 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将环形道正式报告的地图匹配及其下游分析统一切换为 EPSG:32650 UTM 垂直投影和电子地图第 5 列正式累计里程，并生成不覆盖旧版的新 Word 报告。

**Architecture:** 复用已验证的 `utm_map_matching` 作为唯一地图匹配后端，新增小型 `utm_formal` 模块集中处理正式里程速度、圈次和沿线相对位置；现有正式报告生成器负责加载数据、调用这些纯计算接口、绘图和组装报告。全部新 CSV、图片和诊断成果写入 `reports/utm_formal/`，报告正文只引用该目录内的依赖图件。

**Tech Stack:** Python 3.9+、NumPy、pandas、pyproj、matplotlib、python-docx、georinex、unittest、LibreOffice 文档渲染。

---

## 实施边界

- 固定中心线顺序为 `1zT3合并总(无属性版)_pos_Pieces.txt`、`new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt`。
- 正式地图匹配只调用 `match_trajectory_to_utm_track()`。
- `official_station_m` 是投影速度、圈次、累计里程差和沿线相对位置的唯一线路位置来源。
- 原始位置差分速度和 Doppler 速度保持原算法；现有 Doppler CSV 可复用，但复制到新输出目录并校验存在。
- 异常阈值、合并间隔、持续时间分类、RINEX 连续性和遮挡坐标段不变。
- 新报告和辅助成果不得覆盖异常数据分析修订版、Doppler 修订版、`utm_trial` 或 Google Earth 图件。
- 主工作区已有的 `export_环形道_formal_motion_kml.py` 修改和未跟踪文件不属于本计划，不得加入提交。

## 文件结构

- Create: `src/rtk_project/utm_formal.py` — 正式里程速度、圈次、沿线相对位置纯计算函数。
- Create: `tests/test_utm_formal.py` — 正式里程下游计算单元测试。
- Modify: `src/rtk_project/map_validation.py` — 基线验证在 UTM 匹配字段存在时直接使用投影点坐标差。
- Modify: `tests/test_map_validation.py` — UTM 地图参考基线回归测试。
- Modify: `generate_环形道_formal_motion_report.py` — 输出隔离、UTM 数据流、图件和报告文字。
- Modify: `tests/test_anomaly_report_integration.py` — UTM 生成器数据流和术语契约。
- Modify: `tests/test_final_anomaly_report.py` — 新报告文件名、内容和 DOCX 结构契约。
- Generate: `outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_UTM正式里程修订版.md`。
- Generate: `outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_UTM正式里程修订版.docx`。
- Generate: `outputs/环形道/reports/utm_formal/` — 新版逐历元 CSV、统计表和 18 张报告图。

---

### Task 1: 建立正式里程下游计算模块

**Files:**

- Create: `tests/test_utm_formal.py`
- Create: `src/rtk_project/utm_formal.py`

- [ ] **Step 1: 写投影速度、圈次和相对位置失败测试**

创建 `tests/test_utm_formal.py`：

```python
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.utm_formal import (
    build_official_mileage_detail,
    build_official_lap_rows,
    compute_official_projected_speed,
)


def matched(station, distance=None):
    index = pd.date_range("2026-04-16 07:11:31", periods=len(station), freq="s")
    if distance is None:
        distance = np.zeros(len(station))
    return pd.DataFrame(
        {
            "official_station_m": station,
            "distance_m": distance,
            "map_piece": ["track.txt"] * len(station),
            "map_segment_index": np.arange(len(station)),
            "Q": [1] * len(station),
        },
        index=index,
    )


class UtmFormalTests(unittest.TestCase):
    def test_projected_speed_uses_official_station_and_unwraps_loop_zero(self):
        result = compute_official_projected_speed(
            matched([98.0, 99.0, 1.0, 4.0]),
            loop_length_m=100.0,
        )
        self.assertTrue(np.isnan(result.iloc[0]["projected_speed_mps"]))
        self.assertTrue(np.allclose(result["projected_speed_mps"].iloc[1:], [1.0, 2.0, 3.0]))
        self.assertTrue(np.allclose(result["official_continuous_station_m"], [0.0, 1.0, 3.0, 6.0]))

    def test_lap_rows_use_common_main_origin_and_official_loop_length(self):
        frame = matched([90.0, 95.0, 2.0, 50.0, 91.0])
        rows = build_official_lap_rows(
            "主站",
            frame,
            common_origin_station_m=90.0,
            loop_length_m=100.0,
        )
        self.assertEqual([row["圈次"] for row in rows], [1, 2])
        self.assertEqual(rows[1]["开始时间"], frame.index[-1].strftime("%Y-%m-%d %H:%M:%S"))
        self.assertEqual(rows[0]["闭合主环线长度_m"], 100.0)

    def test_mileage_detail_preserves_signed_relative_position(self):
        base = matched([95.0, 99.0, 3.0], [1.0, 2.0, 3.0])
        rover = matched([5.0, 9.0, 13.0], [2.0, 3.0, 4.0])
        detail = build_official_mileage_detail(base, rover, loop_length_m=100.0)
        self.assertTrue(np.allclose(detail["base_common_station_m"], [0.0, 4.0, 8.0]))
        self.assertTrue(np.allclose(detail["rover_common_station_m"], [10.0, 14.0, 18.0]))
        self.assertTrue(np.allclose(detail["signed_mileage_diff_m"], [10.0, 10.0, 10.0]))
        self.assertEqual(detail["main_loop_valid_epoch"].tolist(), [True, True, True])


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行测试并确认模块不存在**

Run:

```bash
python3 -m unittest tests.test_utm_formal -v
```

Expected: ERROR，`ModuleNotFoundError: No module named 'rtk_project.utm_formal'`。

- [ ] **Step 3: 实现正式里程纯计算函数**

创建 `src/rtk_project/utm_formal.py`：

```python
import numpy as np
import pandas as pd

from .utm_map_matching import unwrap_closed_station


def _require_columns(frame: pd.DataFrame, columns, label: str) -> None:
    missing = set(columns) - set(frame.columns)
    if missing:
        raise ValueError(f"{label} is missing required columns: {sorted(missing)}")
    if frame.empty:
        raise ValueError(f"{label} must not be empty")


def compute_official_projected_speed(matched: pd.DataFrame, loop_length_m: float) -> pd.DataFrame:
    _require_columns(matched, {"official_station_m"}, "matched")
    station = pd.to_numeric(matched["official_station_m"], errors="raise").to_numpy(dtype=float)
    continuous = unwrap_closed_station(station, float(station[0]), loop_length_m)
    dt_s = matched.index.to_series().diff().dt.total_seconds().to_numpy(dtype=float)
    step_m = np.concatenate([[np.nan], np.abs(np.diff(continuous))])
    speed_mps = step_m / dt_s
    speed_mps[(dt_s <= 0.0) | (dt_s > 2.0)] = np.nan
    speed_kmh = speed_mps * 3.6
    result = pd.DataFrame(
        {
            "projected_speed_mps": speed_mps,
            "projected_speed_kmh": speed_kmh,
            "projected_speed_kmh_5epoch_median": pd.Series(
                speed_kmh, index=matched.index
            ).rolling(5, center=True, min_periods=1).median(),
            "dt_s": dt_s,
            "projected_along_track_step_m": step_m,
            "official_continuous_station_m": continuous,
        },
        index=matched.index,
    )
    for column in ("map_piece", "map_segment_index", "Q"):
        if column in matched.columns:
            result[column] = matched[column]
    return result


def build_official_lap_rows(
    vehicle: str,
    matched: pd.DataFrame,
    common_origin_station_m: float,
    loop_length_m: float,
):
    _require_columns(matched, {"official_station_m"}, "matched")
    station = pd.to_numeric(matched["official_station_m"], errors="raise").to_numpy(dtype=float)
    continuous = unwrap_closed_station(station, common_origin_station_m, loop_length_m)
    rows = [
        {
            "对象": vehicle,
            "圈次": 1,
            "开始时间": matched.index[0].strftime("%Y-%m-%d %H:%M:%S"),
            "累计里程_m": float(continuous[0]),
            "闭合主环线长度_m": float(loop_length_m),
            "说明": "正式运动起点；累计里程公共零点由主站正式起点的空间位置定义",
        }
    ]
    for lap in (2, 3):
        hits = np.flatnonzero(continuous >= (lap - 1) * loop_length_m)
        if len(hits):
            position = int(hits[0])
            rows.append(
                {
                    "对象": vehicle,
                    "圈次": lap,
                    "开始时间": matched.index[position].strftime("%Y-%m-%d %H:%M:%S"),
                    "累计里程_m": float(continuous[position]),
                    "闭合主环线长度_m": float(loop_length_m),
                    "说明": f"从正式里程公共零点起累计超过{lap - 1}圈",
                }
            )
    return rows


def build_official_mileage_detail(
    base_matched: pd.DataFrame,
    rover_matched: pd.DataFrame,
    loop_length_m: float,
) -> pd.DataFrame:
    required = {"official_station_m", "distance_m"}
    _require_columns(base_matched, required, "base_matched")
    _require_columns(rover_matched, required, "rover_matched")
    common = base_matched[list(required)].join(
        rover_matched[list(required)],
        how="inner",
        lsuffix="_base",
        rsuffix="_rover",
    )
    if common.empty:
        raise ValueError("base and rover matched frames have no common epochs")
    origin = float(common["official_station_m_base"].iloc[0])
    base_continuous = unwrap_closed_station(
        common["official_station_m_base"].to_numpy(dtype=float), origin, loop_length_m
    )
    rover_continuous = unwrap_closed_station(
        common["official_station_m_rover"].to_numpy(dtype=float), origin, loop_length_m
    )
    detail = pd.DataFrame(index=common.index)
    detail["base_official_station_m"] = common["official_station_m_base"]
    detail["rover_official_station_m"] = common["official_station_m_rover"]
    detail["base_common_station_m"] = base_continuous
    detail["rover_common_station_m"] = rover_continuous
    detail["signed_mileage_diff_m"] = rover_continuous - base_continuous
    detail["abs_mileage_diff_m"] = detail["signed_mileage_diff_m"].abs()
    detail["base_vertical_track_error_m"] = common["distance_m_base"]
    detail["rover_vertical_track_error_m"] = common["distance_m_rover"]
    detail["main_loop_valid_epoch"] = (
        (detail["base_vertical_track_error_m"] <= 5.0)
        & (detail["rover_vertical_track_error_m"] <= 5.0)
    )
    return detail
```

- [ ] **Step 4: 运行测试并确认通过**

Run:

```bash
python3 -m unittest tests.test_utm_formal -v
```

Expected: 3 tests pass。

- [ ] **Step 5: 提交本任务**

```bash
git add src/rtk_project/utm_formal.py tests/test_utm_formal.py
git commit -m "feat: add official-station report calculations"
```

---

### Task 2: 让基线验证直接使用 UTM 地图匹配点

**Files:**

- Modify: `tests/test_map_validation.py`
- Modify: `src/rtk_project/map_validation.py`

- [ ] **Step 1: 写 UTM 地图参考基线失败测试**

在 `MapValidationTests` 中加入：

```python
def test_baseline_validation_uses_projected_utm_coordinates_when_available(self):
    index = pd.to_datetime(["2026-04-16 07:11:31"])
    baseline = pd.DataFrame(
        {"e": [3.5], "n": [4.5], "u": [0.0], "Q": [1], "ns": [12]},
        index=index,
    )
    base = pd.DataFrame(
        {
            "proj_lon": [117.0], "proj_lat": [40.0],
            "proj_utm_e_m": [500000.0], "proj_utm_n_m": [4400000.0],
            "distance_m": [1.0], "map_piece": ["track"],
        },
        index=index,
    )
    rover = pd.DataFrame(
        {
            "proj_lon": [117.0], "proj_lat": [40.0],
            "proj_utm_e_m": [500003.0], "proj_utm_n_m": [4400004.0],
            "distance_m": [2.0], "map_piece": ["track"],
        },
        index=index,
    )

    result = validate_horizontal_baseline_against_map("test", baseline, base, rover)

    self.assertEqual(float(result.iloc[0]["ref_e_m"]), 3.0)
    self.assertEqual(float(result.iloc[0]["ref_n_m"]), 4.0)
    self.assertEqual(float(result.iloc[0]["delta_e_m"]), 0.5)
    self.assertEqual(float(result.iloc[0]["delta_n_m"]), 0.5)
```

- [ ] **Step 2: 运行测试并确认旧 LLH 路径导致失败**

Run:

```bash
python3 -m unittest tests.test_map_validation.MapValidationTests.test_baseline_validation_uses_projected_utm_coordinates_when_available -v
```

Expected: FAIL，`ref_e_m` 或 `ref_n_m` 不等于 3、4。

- [ ] **Step 3: 在现有验证函数中加入 UTM 优先分支**

在 `validate_horizontal_baseline_against_map()` 中保留原 LLH 回退路径；构造主从参考字段时同时检测：

```python
utm_reference = {
    "proj_utm_e_m",
    "proj_utm_n_m",
}.issubset(base_matched.columns) and {
    "proj_utm_e_m",
    "proj_utm_n_m",
}.issubset(rover_matched.columns)
```

当 `utm_reference` 为真时，主从参考框加入重命名后的 `base_ref_utm_e_m`、`base_ref_utm_n_m`、`rover_ref_utm_e_m`、`rover_ref_utm_n_m`，并使用：

```python
aligned_epochs["ref_e_m"] = (
    aligned_epochs["rover_ref_utm_e_m"] - aligned_epochs["base_ref_utm_e_m"]
)
aligned_epochs["ref_n_m"] = (
    aligned_epochs["rover_ref_utm_n_m"] - aligned_epochs["base_ref_utm_n_m"]
)
aligned_epochs["ref_u_m"] = 0.0
```

否则执行现有 `llh_to_enu_delta()`。后续残差、长度、沿向、横向和航向角计算保持原样。

- [ ] **Step 4: 运行新旧基线测试**

Run:

```bash
python3 -m unittest tests.test_map_validation -v
```

Expected: 全部通过，旧 LLH 测试继续通过。

- [ ] **Step 5: 提交本任务**

```bash
git add src/rtk_project/map_validation.py tests/test_map_validation.py
git commit -m "feat: validate baselines from UTM map projections"
```

---

### Task 3: 固化新报告输出边界和 UTM 数据流

**Files:**

- Modify: `tests/test_final_anomaly_report.py`
- Modify: `tests/test_anomaly_report_integration.py`
- Modify: `generate_环形道_formal_motion_report.py`

- [ ] **Step 1: 写新文件名与目录失败测试**

将 `tests/test_final_anomaly_report.py` 的期望文件名改为：

```python
EXPECTED_MD_NAME = "环形道正式运动段电子地图匹配实验报告_UTM正式里程修订版.md"
EXPECTED_DOCX_NAME = "环形道正式运动段电子地图匹配实验报告_UTM正式里程修订版.docx"
```

加入：

```python
def test_utm_formal_outputs_are_isolated_below_reports(self):
    self.assertEqual(self.report.UTM_FORMAL_ROOT, self.report.REPORT_ROOT / "utm_formal")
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
```

- [ ] **Step 2: 写生成器 UTM 数据流失败测试**

在 `tests/test_anomaly_report_integration.py` 加入：

```python
def test_formal_report_main_uses_utm_matching_and_official_station_helpers(self):
    source = (ROOT / "generate_环形道_formal_motion_report.py").read_text(encoding="utf-8")
    main_source = source[source.index("def main() -> int:") : source.index("def configure_matplotlib")]
    self.assertIn("build_fixed_utm_track", main_source)
    self.assertIn("match_trajectory_to_utm_track", main_source)
    self.assertIn("full_matched_by_vehicle", main_source)
    self.assertNotIn("match_trajectory_to_map(", main_source)
    self.assertIn("utm_track.loop_length_m", main_source)
```

- [ ] **Step 3: 运行并确认旧输出和旧匹配后端导致失败**

Run:

```bash
python3 -m unittest \
  tests.test_final_anomaly_report.FinalReportOutputContractTests \
  tests.test_anomaly_report_integration.AnomalyReportIntegrationTests.test_formal_report_main_uses_utm_matching_and_official_station_helpers -v
```

Expected: FAIL，文件名仍为异常数据分析修订版且 `main()` 未调用 UTM 接口。

- [ ] **Step 4: 修改常量与导入**

在报告生成器导入：

```python
import shutil

from rtk_project.utm_formal import (
    build_official_lap_rows,
    build_official_mileage_detail,
    compute_official_projected_speed,
)
from rtk_project.utm_map_matching import (
    build_fixed_utm_track,
    match_trajectory_to_utm_track,
)
```

将输出常量定义为：

```python
REPORT_ROOT = ROOT / "outputs" / "环形道" / "reports"
UTM_FORMAL_ROOT = REPORT_ROOT / "utm_formal"
ANOMALY_REPORT_DIR = UTM_FORMAL_ROOT / "anomaly_analysis"
FORMAL_MAP_DIR = UTM_FORMAL_ROOT / "map_validation"
FORMAL_BASELINE_DIR = UTM_FORMAL_ROOT / "baseline_validation"
FORMAL_MAP_FIG_DIR = UTM_FORMAL_ROOT / "figures" / "map_validation"
FORMAL_FIG_DIR = UTM_FORMAL_ROOT / "figures" / "baseline_validation"
MAP_VALIDATION_DIR = UTM_FORMAL_ROOT / "speed"
MAP_VALIDATION_FIG_DIR = UTM_FORMAL_ROOT / "figures" / "speed"
LEGACY_DOPPLER_DIR = REPORT_ROOT / "map_validation"
LEGACY_DOPPLER_FIG_DIR = ROOT / "outputs" / "环形道" / "figures" / "map_validation"
REPORT_MD = REPORT_ROOT / "环形道正式运动段电子地图匹配实验报告_UTM正式里程修订版.md"
REPORT_DOCX = REPORT_ROOT / "环形道正式运动段电子地图匹配实验报告_UTM正式里程修订版.docx"
ORDERED_PIECES = (
    "1zT3合并总(无属性版)_pos_Pieces.txt",
    "new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt",
)
```

- [ ] **Step 5: 复制并校验不受影响的 Doppler 成果**

新增：

```python
def prepare_doppler_artifacts() -> None:
    MAP_VALIDATION_DIR.mkdir(parents=True, exist_ok=True)
    MAP_VALIDATION_FIG_DIR.mkdir(parents=True, exist_ok=True)
    names = []
    for vehicle in ("主站", "从站1", "从站2"):
        names.extend(
            [
                f"{vehicle}_GNSS_Doppler速度时间序列.csv",
                f"{vehicle}_GNSS_Doppler速度时间序列_0700_0745.csv",
                f"{vehicle}_GNSS_Doppler速度与位置差分速度对比.csv",
            ]
        )
    names.append("环形道_GNSS_Doppler速度对比统计.csv")
    for name in names:
        source = LEGACY_DOPPLER_DIR / name
        if not source.is_file():
            raise FileNotFoundError(f"Doppler输入不存在: {source}")
        shutil.copy2(source, MAP_VALIDATION_DIR / name)
    source_figure = LEGACY_DOPPLER_FIG_DIR / "环形道_GNSS_Doppler速度与位置差分速度对比.png"
    if not source_figure.is_file():
        raise FileNotFoundError(f"Doppler图不存在: {source_figure}")
    shutil.copy2(source_figure, MAP_VALIDATION_FIG_DIR / source_figure.name)
```

在 `main()` 创建目录后立即调用 `prepare_doppler_artifacts()`。

- [ ] **Step 6: 将主数据流切换到 UTM**

在加载电子地图后构建：

```python
utm_track = build_fixed_utm_track(electronic_map_pieces, ORDERED_PIECES, epsg=32650)
```

正式段和全时段分别计算一次：

```python
matched_by_vehicle = {
    vehicle: match_trajectory_to_utm_track(trajectory, utm_track)
    for vehicle, trajectory in formal_trajectories.items()
}
full_matched_by_vehicle = {
    vehicle: match_trajectory_to_utm_track(trajectory, utm_track)
    for vehicle, trajectory in full_period_trajectories.items()
}
```

将 `utm_track` 和 `full_matched_by_vehicle` 传给圈次、速度、时段图和累计里程函数；绘图参考折线仍使用 `fixed_centerline_pieces`。正式数据流中不再调用 `match_trajectory_to_map()`。

- [ ] **Step 7: 运行输出与数据流测试**

Run:

```bash
python3 -m unittest \
  tests.test_final_anomaly_report.FinalReportOutputContractTests \
  tests.test_anomaly_report_integration.AnomalyReportIntegrationTests.test_formal_report_main_uses_utm_matching_and_official_station_helpers -v
```

Expected: PASS。

- [ ] **Step 8: 提交本任务**

```bash
git add generate_环形道_formal_motion_report.py tests/test_final_anomaly_report.py tests/test_anomaly_report_integration.py
git commit -m "feat: switch formal report pipeline to UTM matching"
```

---

### Task 4: 切换投影速度、圈次、基线和累计里程

**Files:**

- Modify: `generate_环形道_formal_motion_report.py`
- Modify: `tests/test_anomaly_report_integration.py`

- [ ] **Step 1: 写正式里程下游契约失败测试**

加入：

```python
def test_formal_downstream_calculations_use_official_station(self):
    source = (ROOT / "generate_环形道_formal_motion_report.py").read_text(encoding="utf-8")
    speed = source[source.index("def compute_projected_speed_series") : source.index("def speed_summary_row")]
    mileage = source[source.index("def build_formal_mileage_diff_outputs") : source.index("def load_mileage_diff_detail")]
    self.assertIn("compute_official_projected_speed", speed)
    self.assertNotIn("project_to_loop(", speed)
    self.assertIn("build_official_mileage_detail", mileage)
    self.assertNotIn("project_to_loop(", mileage)
```

- [ ] **Step 2: 运行并确认旧几何里程仍被使用**

Run:

```bash
python3 -m unittest tests.test_anomaly_report_integration.AnomalyReportIntegrationTests.test_formal_downstream_calculations_use_official_station -v
```

Expected: FAIL。

- [ ] **Step 3: 替换投影速度与圈次函数**

将 `compute_projected_speed_series()` 改为：

```python
def compute_projected_speed_series(matched, utm_track):
    return compute_official_projected_speed(matched, utm_track.loop_length_m)
```

`build_speed_and_lap_outputs()` 不再内部匹配，而是接收 `full_matched_by_vehicle`；公共零点为主站正式起点匹配结果的 `official_station_m`。每车正式时段调用：

```python
formal_matched = full_matched_by_vehicle[vehicle].loc[pd.Timestamp(START) :]
lap_rows.extend(
    build_official_lap_rows(
        vehicle,
        formal_matched,
        common_origin_station_m=common_zero_station,
        loop_length_m=utm_track.loop_length_m,
    )
)
```

圈次窗口 `_lap_windows_for_trajectory()` 改为接收该车 `full_matched` 并用同一函数生成起始时间，空间通过检测仍使用原始经纬度轨迹。

- [ ] **Step 4: 替换累计里程差计算**

在 `build_formal_mileage_diff_outputs()` 中，对每个从站先调用：

```python
detail = build_official_mileage_detail(
    matched["主站"],
    matched[rover],
    loop_length_m=utm_track.loop_length_m,
)
detail = detail.join(baselines[rover][["e", "n"]], how="inner")
```

摘要的 `loop_length_m` 使用 `utm_track.loop_length_m`；有效历元使用 `main_loop_valid_epoch`。删除该函数中的两次 `project_to_loop()` 和几何 `loop["length"]`。

- [ ] **Step 5: 让基线输出自动走 UTM 分支**

保持 `build_formal_baseline_outputs()` 和 `build_filtered_baseline_outputs()` 的调用结构不变；由于 UTM 匹配帧包含 `proj_utm_e_m`、`proj_utm_n_m`，Task 2 的验证函数会直接使用 UTM 投影点坐标差。加入运行期断言：

```python
for vehicle, matched in matched_by_vehicle.items():
    required = {"proj_utm_e_m", "proj_utm_n_m", "official_station_m", "vertical_track_error_m"}
    missing = required - set(matched.columns)
    if missing:
        raise ValueError(f"{vehicle} UTM正式匹配结果缺少字段: {sorted(missing)}")
```

- [ ] **Step 6: 重绘两张 Doppler 组合图**

修改 `plot_analysis_scope()`：上半部分读取 `*_GNSS_Doppler速度时间序列_0700_0745.csv`，逐车绘制 5 历元中值；下半部分绘制 `utm_track.easting_m/northing_m`，以主站正式起点匹配结果的 `proj_utm_e_m/n_m` 和 `official_station_m` 标记零点。输出：

```text
utm_formal/figures/speed/环形道_实验时段划分与沿线相对位置零点_三车Doppler速度.png
```

修改 `plot_formal_baseline_length_speed()`：右轴读取同一 Doppler 文件，不再读取位置差分速度；输出文件名改为：

```text
utm_formal/figures/baseline_validation/环形道_正式运动段基线长度与Doppler速度随时间变化.png
```

- [ ] **Step 7: 运行正式里程下游测试**

Run:

```bash
python3 -m unittest tests.test_utm_formal tests.test_map_validation tests.test_anomaly_report_integration -v
```

Expected: 全部通过。

- [ ] **Step 8: 提交本任务**

```bash
git add generate_环形道_formal_motion_report.py tests/test_anomaly_report_integration.py
git commit -m "feat: use official station across formal analyses"
```

---

### Task 5: 更新报告术语、公式、图件引用和验收器

**Files:**

- Modify: `generate_环形道_formal_motion_report.py`
- Modify: `tests/test_final_anomaly_report.py`
- Modify: `tests/test_anomaly_report_integration.py`

- [ ] **Step 1: 写正文术语和公式失败测试**

在生成器源码契约测试中加入：

```python
def test_report_text_declares_utm_and_official_station_without_legacy_terms(self):
    source = (ROOT / "generate_环形道_formal_motion_report.py").read_text(encoding="utf-8")
    report_source = source[source.index("def build_report(") : source.index("def lap_rows(")]
    self.assertIn("EPSG:32650", report_source)
    self.assertIn("第 5 列正式累计里程", report_source)
    self.assertIn("垂直轨道方向误差", report_source)
    self.assertIn("公式（6）：S_match", report_source)
    self.assertNotIn("垂直股道距离", report_source)
    self.assertNotIn("局部东-北坐标系", report_source)
    self.assertNotIn("长度约 8352.675 m", report_source)
```

- [ ] **Step 2: 运行并确认旧正文导致失败**

Run:

```bash
python3 -m unittest tests.test_anomaly_report_integration.AnomalyReportIntegrationTests.test_report_text_declares_utm_and_official_station_without_legacy_terms -v
```

Expected: FAIL。

- [ ] **Step 3: 用 UTM 模型替换第 4 章公式（1）至（12）**

正文使用以下公式文本，保留 Doppler 公式（13）、（14）编号：

```text
公式（1）：P_UTM = T_EPSG:32650(lon, lat)。
公式（2）：t_raw = ((P - A) · (B - A)) / |B - A|²。
公式（3）：t = min(1, max(0, t_raw))。
公式（4）：P_match = A + t(B - A)。
公式（5）：d_perp = sqrt((E_P - E_match)² + (N_P - N_match)²)。
公式（6）：S_match = S_A + t(S_B - S_A)。
公式（7）：delta_i = ((S_i - S_(i-1) + L/2) mod L) - L/2。
公式（8）：s'_i = s'_(i-1) + delta_i。
公式（9）：v_proj = |s'_i - s'_(i-1)| / Delta_t。
公式（10）：E_map = E_match,rover - E_match,base；N_map = N_match,rover - N_match,base。
公式（11）：e_vec = sqrt((E_rtk - E_map)² + (N_rtk - N_map)²)。
公式（12）：Delta_s_rover(t) = s'_rover(t) - s'_base(t)。
```

公式前明确 EPSG:32650 的中央经线为 117°E、中央经线尺度因子为 0.9996、假东距为 500000 m；第 5 列是 `S_A/S_B` 的唯一来源。

- [ ] **Step 4: 统一全文术语和结论**

在报告正文中作以下确定性替换：

- `垂直股道距离` → `垂直轨道方向误差`；
- `固定股道中心线` → `固定轨道中心线`；
- `原固定轨道中心线` → `固定轨道中心线`；
- 电子地图参考长度写为第 5 列正式环线长度 `8354.069 m`；
- 投影速度说明明确使用第 5 列正式里程；
- 基线说明明确地图参考 E/N 为 UTM 投影点坐标差；
- 累计里程差说明明确线路位置来自第 5 列；
- 异常结论继续使用重新检测后的动态数字，不硬编码旧统计。

在第 4 章末加入“口径切换核查”：三车最近线段一致率均为 100%，5 m 超限分类变化历元数为 0；正式里程相对旧几何里程最大绝对修正约 1.81 m。

- [ ] **Step 5: 将 18 张 Markdown 图片全部指向 `utm_formal`**

统一路径：

```text
utm_formal/figures/speed/...
utm_formal/anomaly_analysis/...
utm_formal/figures/map_validation/...
utm_formal/figures/baseline_validation/...
```

文中 CSV 相对路径同样改为 `utm_formal/...`。Markdown 继续保持 10 张表、18 张图片。

- [ ] **Step 6: 强化最终报告验证器**

`validate_final_report_artifacts()` 增加必需内容：

```python
required_utm = (
    "EPSG:32650",
    "第 5 列正式累计里程",
    "垂直轨道方向误差",
    "公式（6）：S_match",
    "口径切换核查",
)
```

增加禁止内容：

```python
forbidden_method_terms = ("垂直股道距离", "局部东-北坐标系", "长度约 8352.675 m")
```

保持 DOCX ZIP、章节顺序、10 张表、18 张图、图片唯一性和嵌入哈希一致性检查。

- [ ] **Step 7: 运行正文与验证器测试**

Run:

```bash
python3 -m unittest tests.test_anomaly_report_integration tests.test_final_anomaly_report -v
```

Expected: 全部通过。

- [ ] **Step 8: 提交本任务**

```bash
git add generate_环形道_formal_motion_report.py tests/test_anomaly_report_integration.py tests/test_final_anomaly_report.py
git commit -m "docs: revise formal report for UTM official station"
```

---

### Task 6: 生成真实报告并核对数值

**Files:**

- Generate: `outputs/环形道/reports/utm_formal/`
- Generate: `outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_UTM正式里程修订版.md`
- Generate: `outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_UTM正式里程修订版.docx`

- [ ] **Step 1: 运行完整报告生成器**

Run:

```bash
python3 generate_环形道_formal_motion_report.py
```

Expected: 退出码 0；新 Markdown、DOCX 和 `utm_formal` 成果生成，旧报告文件时间不变。

- [ ] **Step 2: 核对三车地图匹配统计与试算一致**

Run:

```bash
python3 - <<'PY'
from pathlib import Path
import numpy as np
import pandas as pd

root = Path("outputs/环形道/reports")
formal = pd.read_csv(root / "utm_formal/map_validation/环形道_正式运动段_map_validation_summary.csv")
trial = pd.read_csv(root / "utm_trial/环形道_UTM与当前地图匹配统计对比.csv")
labels = {"主站 正式运动段": "主站", "从站1 正式运动段": "从站1", "从站2 正式运动段": "从站2"}
for formal_label, vehicle in labels.items():
    actual = formal[formal["label"] == formal_label].iloc[0]
    expected = trial[trial["对象"] == vehicle].iloc[0]
    pairs = (("mean_m", "UTM_Mean_m"), ("rmse_m", "UTM_RMSE_m"), ("p95_m", "UTM_P95_m"), ("max_m", "UTM_Max_m"))
    for actual_name, expected_name in pairs:
        if not np.isclose(actual[actual_name], expected[expected_name], atol=1e-9):
            raise SystemExit(f"{vehicle} {actual_name} mismatch")
print(formal[["label", "epochs", "mean_m", "rmse_m", "p95_m", "max_m"]].to_string(index=False))
PY
```

Expected: 打印三车 UTM 统计且退出码为 0。

- [ ] **Step 3: 核对异常结果与试算一致**

Run:

```bash
python3 - <<'PY'
from pathlib import Path
import pandas as pd

root = Path("outputs/环形道/reports")
detail = pd.read_csv(root / "utm_formal/anomaly_analysis/环形道_正式运动段_全部异常段明细.csv")
trial = pd.read_csv(root / "utm_trial/环形道_UTM与当前异常分段对比.csv")
trial = trial[trial["方法"] == "UTM+正式里程"].set_index("对象")
for vehicle in ("主站", "从站1", "从站2"):
    rows = detail[detail["对象"] == vehicle]
    actual = {
        "短时异常段数": int((rows["异常类型"] == "短时异常段").sum()),
        "持续异常段数": int((rows["异常类型"] == "持续异常段").sum()),
        "全部异常段数": int(len(rows)),
    }
    for column, value in actual.items():
        if value != int(trial.loc[vehicle, column]):
            raise SystemExit(f"{vehicle} {column} mismatch: {value}")
print(detail.groupby(["对象", "异常类型"]).size())
PY
```

Expected: 主站 57/2、从站1 29/0、从站2 48/3，退出码为 0。

- [ ] **Step 4: 核对正式里程字段和输出边界**

Run:

```bash
python3 - <<'PY'
from pathlib import Path
import pandas as pd

root = Path("outputs/环形道/reports")
for vehicle in ("主站", "从站1", "从站2"):
    path = root / "utm_formal/map_validation" / f"{vehicle}_正式运动段_matched_points.csv"
    frame = pd.read_csv(path)
    required = {"proj_utm_e_m", "proj_utm_n_m", "official_station_m", "vertical_track_error_m"}
    missing = required - set(frame.columns)
    if missing or frame[list(required)].isna().any().any():
        raise SystemExit(f"{vehicle}: invalid UTM fields {sorted(missing)}")
    if not frame["official_station_m"].between(0.0, 8354.0688).all():
        raise SystemExit(f"{vehicle}: official station outside track")
required_reports = [
    root / "环形道正式运动段电子地图匹配实验报告_UTM正式里程修订版.md",
    root / "环形道正式运动段电子地图匹配实验报告_UTM正式里程修订版.docx",
]
if not all(path.is_file() for path in required_reports):
    raise SystemExit("new report files missing")
print("UTM fields and output boundary verified")
PY
```

Expected: `UTM fields and output boundary verified`。

- [ ] **Step 5: 运行报告结构验证测试**

Run:

```bash
python3 -m unittest tests.test_final_anomaly_report -v
unzip -t 'outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_UTM正式里程修订版.docx'
```

Expected: 测试通过且 `No errors detected`。

---

### Task 7: Word 渲染、逐页视觉核查和全量回归

**Files:**

- Verify: `outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_UTM正式里程修订版.docx`
- Temporary QA: a `mktemp -d` directory outside delivery paths

- [ ] **Step 1: 阅读 Word 创建与渲染核查指南**

完整阅读：

```text
/Users/chenxingjian/.codex/plugins/cache/openai-primary-runtime/documents/26.805.11740/skills/documents/tasks/create_edit.md
/Users/chenxingjian/.codex/plugins/cache/openai-primary-runtime/documents/26.805.11740/skills/documents/tasks/verify_render.md
```

- [ ] **Step 2: 使用工作区依赖加载器解析文档运行时**

调用 `codex_app__load_workspace_dependencies`，使用其返回的 Python 可执行文件运行文档技能脚本，不使用系统 Python 代替。

- [ ] **Step 3: 渲染 DOCX 全部页面**

创建临时目录后运行：

```bash
DOCX='/Users/chenxingjian/日常/RTKProject1/outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_UTM正式里程修订版.docx'
QA_DIR="$(mktemp -d)"
"$BUNDLED_PYTHON" "/Users/chenxingjian/.codex/plugins/cache/openai-primary-runtime/documents/26.805.11740/skills/documents/render_docx.py" \
  "$DOCX" --output_dir "$QA_DIR" --emit_pdf
find "$QA_DIR" -maxdepth 1 -name 'page-*.png' -print | sort
```

Expected: 每页均有 PNG，PDF 非空。

- [ ] **Step 4: 逐页打开并检查全部 PNG**

使用 `view_image` 逐页检查，确认：

- 标题、正文和公式无乱码或截断；
- 10 张表无越界、行列错位或文字贴边；
- 18 张图均清晰、无重复、无拉伸；
- 页眉页脚和页码位置正常；
- 无大面积异常空白、孤立标题或图片跨页断裂。

若发现问题，修改生成器或 DOCX 生成逻辑，重新生成并从 Step 3 开始完整复核。

- [ ] **Step 5: 运行完整项目测试**

Run:

```bash
python3 -m unittest discover -s tests -v
```

Expected: 全部通过，无 ERROR 或 FAIL。

- [ ] **Step 6: 完成最终边界检查**

Run:

```bash
git diff --check
git status --short
find outputs/环形道/reports/utm_formal -type f -print | sort
```

Expected: `git diff --check` 无输出；Git 状态不包含用户原有文件以外的未提交代码；所有新辅助成果位于 `utm_formal`。

- [ ] **Step 7: 仅在视觉核查修正了代码时提交修正**

```bash
git add \
  generate_环形道_formal_motion_report.py \
  src/rtk_project/utm_formal.py \
  src/rtk_project/map_validation.py \
  tests/test_utm_formal.py \
  tests/test_map_validation.py \
  tests/test_anomaly_report_integration.py \
  tests/test_final_anomaly_report.py
git commit -m "test: verify UTM formal report delivery"
```

若没有代码修正，不创建空提交。忽略的报告、CSV、PNG 和临时 QA 文件不加入 Git。

---

## 最终验收清单

```text
[ ] 正式地图匹配使用 EPSG:32650
[ ] 固定中心线只使用指定两段并按指定顺序拼接
[ ] 地图匹配正式术语为“垂直轨道方向误差”
[ ] 第 5 列是正式线路位置唯一来源
[ ] 异常、投影速度、圈次和沿线相对位置已统一重算
[ ] 地图参考基线使用 UTM 投影点坐标差
[ ] 三车地图匹配统计与 utm_trial 一致
[ ] 异常分段统计与 utm_trial 一致
[ ] Doppler、RINEX 和遮挡判断方法未改变
[ ] 新报告和辅助成果未覆盖旧版
[ ] DOCX 10 张表、18 张图和 ZIP 包结构通过验证
[ ] 每一页 PNG 已完成视觉检查
[ ] 完整项目测试通过
```
