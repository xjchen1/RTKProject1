# 环形道 UTM 轨道地图匹配试算 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在不改变正式报告默认口径的前提下，以 EPSG:32650 对既有闭合主环线执行垂直投影，并使用电子地图第 5 列正式累计里程生成三车并行试算和新旧结果对比。

**Architecture:** 新增独立的 `utm_map_matching` 纯计算模块，负责按指定顺序拼接两段固定中心线、校验正式累计里程、执行 UTM 垂直投影和闭合里程展开；新增 `utm_trial` 汇总模块和根目录试算入口，只向 `outputs/环形道/reports/utm_trial/` 写入对照成果。现有 `map_validation`、正式报告生成器和 Google Earth 图件流程保持不变。

**Tech Stack:** Python 3.9+、NumPy、pandas、pyproj、unittest、现有 `rtk_project` 地图匹配与异常分析模块。

---

## 实施边界

- 固定中心线仍由 `1zT3合并总(无属性版)_pos_Pieces.txt` 和 `new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt` 按此顺序构成。
- 不使用目录中的其他轨道片段，不增加轨道占用识别、误差椭圆候选集、航向概率或拓扑推断。
- UTM 坐标系固定为 WGS84 / UTM 50N（EPSG:32650）。
- 一维线路位置只允许来自电子地图第 5 列，禁止用 UTM 几何线段长度替代。
- `distance_m > 5.0`、3 s 合并间隔、10 s 分类边界和正式运动时间窗保持不变。
- 所有试算输出写入 `outputs/环形道/reports/utm_trial/`，不得覆盖正式报告和现有 CSV/图片。

## 文件结构

- Create: `src/rtk_project/utm_map_matching.py` — UTM 固定中心线模型、垂直投影和正式里程连续展开。
- Create: `src/rtk_project/utm_trial.py` — 新旧口径统计、异常对比、相对位置对比和试算文件写出。
- Create: `trial_环形道_utm_map_matching.py` — 加载正式数据并调用试算模块的项目入口。
- Create: `tests/test_utm_map_matching.py` — 纯计算模块单元测试。
- Create: `tests/test_utm_trial.py` — 对比表和隔离输出测试。
- Modify: `tests/test_project_dependencies.py` — 固化 `pyproj` 运行依赖。
- Modify: `pyproject.toml` — 声明 `pyproj`。

---

### Task 1: 声明 pyproj 并构建正式里程 UTM 轨道模型

**Files:**

- Modify: `tests/test_project_dependencies.py`
- Modify: `pyproject.toml`
- Create: `tests/test_utm_map_matching.py`
- Create: `src/rtk_project/utm_map_matching.py`

- [ ] **Step 1: 写依赖失败测试**

将 `tests/test_project_dependencies.py` 中的依赖断言改为：

```python
required = {"georinex", "python-docx", "pyproj"}
self.assertTrue(
    required.issubset(dependency_names),
    f"missing report runtime dependencies: {sorted(required - dependency_names)}",
)
```

- [ ] **Step 2: 运行测试并确认缺少 pyproj**

Run:

```bash
python3 -m unittest tests.test_project_dependencies -v
```

Expected: FAIL，失败信息包含 `pyproj`。

- [ ] **Step 3: 在 pyproject.toml 中声明依赖**

在 `[project].dependencies` 中加入：

```toml
  "pyproj",
```

Run:

```bash
python3 -m pip install -e .
```

Expected: 安装成功，`python3 -c "import pyproj"` 退出码为 0。

- [ ] **Step 4: 写固定中心线拼接失败测试**

创建 `tests/test_utm_map_matching.py`：

```python
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import MapPiece
from rtk_project.utm_map_matching import build_fixed_utm_track


def piece(name, lon, lat, station):
    return MapPiece(
        name=name,
        lon=np.asarray(lon, dtype=float),
        lat=np.asarray(lat, dtype=float),
        alt=np.zeros(len(lon)),
        columns=[
            [str(x), str(y), "0", str(round(s * 100)), str(s)]
            for x, y, s in zip(lon, lat, station)
        ],
    )


class UtmTrackTests(unittest.TestCase):
    def test_builds_ordered_closed_track_from_official_station_column(self):
        first = piece("first.txt", [116.0, 116.001], [40.0, 40.0], [0.0, 100.0])
        second = piece("second.txt", [116.001, 116.0], [40.0, 40.0], [0.0, 120.0])

        track = build_fixed_utm_track(
            [second, first],
            ["first.txt", "second.txt"],
            epsg=32650,
        )

        self.assertEqual(track.epsg, 32650)
        self.assertEqual(track.segment_piece.tolist(), ["first.txt", "second.txt"])
        self.assertTrue(np.allclose(track.station_m, [0.0, 100.0, 220.0]))
        self.assertAlmostEqual(track.loop_length_m, 220.0)

    def test_rejects_non_monotonic_official_station(self):
        bad = piece("bad.txt", [116.0, 116.001, 116.002], [40.0] * 3, [0.0, 100.0, 90.0])
        with self.assertRaisesRegex(ValueError, "monotonic"):
            build_fixed_utm_track([bad], ["bad.txt"], epsg=32650)

    def test_rejects_disconnected_ordered_pieces(self):
        first = piece("first.txt", [116.0, 116.001], [40.0, 40.0], [0.0, 100.0])
        second = piece("second.txt", [116.01, 116.011], [40.0, 40.0], [0.0, 100.0])
        with self.assertRaisesRegex(ValueError, "connect"):
            build_fixed_utm_track([first, second], ["first.txt", "second.txt"], epsg=32650)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 5: 运行轨道模型测试并确认模块不存在**

Run:

```bash
python3 -m unittest tests.test_utm_map_matching.UtmTrackTests -v
```

Expected: ERROR，`ModuleNotFoundError: No module named 'rtk_project.utm_map_matching'`。

- [ ] **Step 6: 实现最小 UTM 轨道模型**

创建 `src/rtk_project/utm_map_matching.py`，实现以下公开接口：

```python
from dataclasses import dataclass
from typing import Sequence

import numpy as np
from pyproj import Transformer

from .map_validation import MapPiece


@dataclass(frozen=True)
class UtmTrack:
    epsg: int
    lon: np.ndarray
    lat: np.ndarray
    easting_m: np.ndarray
    northing_m: np.ndarray
    station_m: np.ndarray
    segment_piece: np.ndarray

    @property
    def loop_length_m(self) -> float:
        return float(self.station_m[-1])


def _official_station(piece: MapPiece, column: int = 4) -> np.ndarray:
    try:
        station = np.asarray([float(row[column]) for row in piece.columns], dtype=float)
    except (IndexError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid official station column: {piece.name}") from exc
    if len(station) != len(piece.lon) or not np.isfinite(station).all():
        raise ValueError(f"invalid official station values: {piece.name}")
    station = station - station[0]
    if np.any(np.diff(station) < 0.0):
        raise ValueError(f"official station must be monotonic: {piece.name}")
    if station[-1] <= 0.0:
        raise ValueError(f"official station length must be positive: {piece.name}")
    return station


def build_fixed_utm_track(
    pieces: Sequence[MapPiece],
    ordered_piece_names: Sequence[str],
    epsg: int = 32650,
    connection_tolerance_m: float = 0.5,
) -> UtmTrack:
    by_name = {piece.name: piece for piece in pieces}
    ordered = [by_name[name] for name in ordered_piece_names]
    forward = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    lon_parts = []
    lat_parts = []
    station_parts = []
    segment_piece = []
    offset = 0.0
    previous_end_xy = None
    for index, piece in enumerate(ordered):
        official = _official_station(piece)
        piece_x, piece_y = forward.transform(piece.lon, piece.lat)
        if previous_end_xy is not None:
            gap = float(np.hypot(piece_x[0] - previous_end_xy[0], piece_y[0] - previous_end_xy[1]))
            if gap > connection_tolerance_m:
                raise ValueError(f"ordered map pieces do not connect: {piece.name}")
        start = 0 if index == 0 else 1
        lon_parts.append(piece.lon[start:])
        lat_parts.append(piece.lat[start:])
        station_parts.append(offset + official[start:])
        segment_piece.extend([piece.name] * (len(piece.lon) - 1))
        offset += float(official[-1])
        previous_end_xy = (piece_x[-1], piece_y[-1])
    lon = np.concatenate(lon_parts)
    lat = np.concatenate(lat_parts)
    station = np.concatenate(station_parts)
    easting, northing = forward.transform(lon, lat)
    return UtmTrack(
        epsg=epsg,
        lon=lon,
        lat=lat,
        easting_m=np.asarray(easting, dtype=float),
        northing_m=np.asarray(northing, dtype=float),
        station_m=station,
        segment_piece=np.asarray(segment_piece, dtype=object),
    )
```

- [ ] **Step 7: 运行依赖和轨道模型测试**

Run:

```bash
python3 -m unittest tests.test_project_dependencies tests.test_utm_map_matching.UtmTrackTests -v
```

Expected: 4 tests pass。

- [ ] **Step 8: 提交本任务**

```bash
git add pyproject.toml tests/test_project_dependencies.py tests/test_utm_map_matching.py src/rtk_project/utm_map_matching.py
git commit -m "feat: build UTM track from official station data"
```

---

### Task 2: 实现垂直投影与正式一维线路位置

**Files:**

- Modify: `tests/test_utm_map_matching.py`
- Modify: `src/rtk_project/utm_map_matching.py`

- [ ] **Step 1: 写垂直投影和闭合展开失败测试**

在 `UtmTrackTests` 中加入：

```python
def test_matches_to_segment_and_interpolates_official_station(self):
    track_piece = piece("line.txt", [117.0, 117.001], [40.0, 40.0], [0.0, 200.0])
    track = build_fixed_utm_track([track_piece], ["line.txt"], epsg=32650)
    trajectory = pd.DataFrame(
        {"lon": [117.0005], "lat": [40.00001], "h": [0.0], "Q": [5], "ns": [10]},
        index=pd.to_datetime(["2026-04-16 07:11:31"]),
    )

    matched = match_trajectory_to_utm_track(trajectory, track)

    self.assertEqual(matched.iloc[0]["map_piece"], "line.txt")
    self.assertAlmostEqual(float(matched.iloc[0]["segment_fraction"]), 0.5, places=3)
    self.assertAlmostEqual(float(matched.iloc[0]["official_station_m"]), 100.0, places=2)
    self.assertGreater(float(matched.iloc[0]["vertical_track_error_m"]), 1.0)
    self.assertEqual(float(matched.iloc[0]["distance_m"]), float(matched.iloc[0]["vertical_track_error_m"]))

def test_projection_outside_finite_segment_uses_endpoint(self):
    track_piece = piece("line.txt", [117.0, 117.001], [40.0, 40.0], [0.0, 200.0])
    track = build_fixed_utm_track([track_piece], ["line.txt"], epsg=32650)
    trajectory = pd.DataFrame(
        {"lon": [116.999], "lat": [40.0]},
        index=pd.to_datetime(["2026-04-16 07:11:31"]),
    )
    matched = match_trajectory_to_utm_track(trajectory, track)
    self.assertEqual(float(matched.iloc[0]["segment_fraction"]), 0.0)
    self.assertEqual(float(matched.iloc[0]["official_station_m"]), 0.0)

def test_unwraps_official_station_across_closed_zero(self):
    result = unwrap_closed_station(
        np.asarray([210.0, 218.0, 3.0, 12.0]),
        origin_station_m=210.0,
        loop_length_m=220.0,
    )
    self.assertTrue(np.allclose(result, [0.0, 8.0, 13.0, 22.0]))
```

并补充导入：

```python
import pandas as pd
from rtk_project.utm_map_matching import (
    build_fixed_utm_track,
    match_trajectory_to_utm_track,
    unwrap_closed_station,
)
```

- [ ] **Step 2: 运行测试并确认公开函数缺失**

Run:

```bash
python3 -m unittest tests.test_utm_map_matching.UtmTrackTests -v
```

Expected: ERROR，缺少 `match_trajectory_to_utm_track` 或 `unwrap_closed_station`。

- [ ] **Step 3: 实现垂直投影和连续展开**

在 `utm_map_matching.py` 中加入：

```python
import pandas as pd


def match_trajectory_to_utm_track(trajectory: pd.DataFrame, track: UtmTrack) -> pd.DataFrame:
    required = {"lon", "lat"}
    missing = required - set(trajectory.columns)
    if missing:
        raise ValueError(f"trajectory is missing required columns: {sorted(missing)}")
    forward = Transformer.from_crs("EPSG:4326", f"EPSG:{track.epsg}", always_xy=True)
    inverse = Transformer.from_crs(f"EPSG:{track.epsg}", "EPSG:4326", always_xy=True)
    point_e, point_n = forward.transform(trajectory["lon"].to_numpy(), trajectory["lat"].to_numpy())
    ax = track.easting_m[:-1]
    ay = track.northing_m[:-1]
    dx = np.diff(track.easting_m)
    dy = np.diff(track.northing_m)
    length2 = dx * dx + dy * dy
    rows = []
    for timestamp, source, east, north in zip(trajectory.index, trajectory.itertuples(), point_e, point_n):
        fraction = np.clip(((east - ax) * dx + (north - ay) * dy) / length2, 0.0, 1.0)
        projected_e = ax + fraction * dx
        projected_n = ay + fraction * dy
        distance = np.hypot(east - projected_e, north - projected_n)
        segment_index = int(np.argmin(distance))
        t = float(fraction[segment_index])
        proj_lon, proj_lat = inverse.transform(projected_e[segment_index], projected_n[segment_index])
        official_station = track.station_m[segment_index] + t * (
            track.station_m[segment_index + 1] - track.station_m[segment_index]
        )
        row = {
            "time": timestamp,
            "lon": float(source.lon),
            "lat": float(source.lat),
            "utm_e_m": float(east),
            "utm_n_m": float(north),
            "proj_utm_e_m": float(projected_e[segment_index]),
            "proj_utm_n_m": float(projected_n[segment_index]),
            "proj_lon": float(proj_lon),
            "proj_lat": float(proj_lat),
            "map_piece": str(track.segment_piece[segment_index]),
            "map_segment_index": segment_index,
            "segment_fraction": t,
            "official_station_m": float(official_station),
            "vertical_track_error_m": float(distance[segment_index]),
            "distance_m": float(distance[segment_index]),
        }
        for column in ("h", "Q", "ns"):
            if hasattr(source, column):
                row[column] = getattr(source, column)
        rows.append(row)
    return pd.DataFrame(rows).set_index("time")


def unwrap_closed_station(station, origin_station_m: float, loop_length_m: float) -> np.ndarray:
    station = np.asarray(station, dtype=float)
    if station.ndim != 1 or len(station) == 0 or loop_length_m <= 0.0:
        raise ValueError("station must be a non-empty vector and loop length must be positive")
    relative = np.empty(len(station), dtype=float)
    relative[0] = ((station[0] - origin_station_m + loop_length_m / 2.0) % loop_length_m) - loop_length_m / 2.0
    for index in range(1, len(station)):
        step = ((station[index] - station[index - 1] + loop_length_m / 2.0) % loop_length_m) - loop_length_m / 2.0
        relative[index] = relative[index - 1] + step
    return relative
```

- [ ] **Step 4: 运行测试并确认通过**

Run:

```bash
python3 -m unittest tests.test_utm_map_matching -v
```

Expected: 6 tests pass。

- [ ] **Step 5: 提交本任务**

```bash
git add src/rtk_project/utm_map_matching.py tests/test_utm_map_matching.py
git commit -m "feat: match trajectories to UTM reference track"
```

---

### Task 3: 构建新旧口径对比和隔离输出

**Files:**

- Create: `tests/test_utm_trial.py`
- Create: `src/rtk_project/utm_trial.py`

- [ ] **Step 1: 写统计和输出隔离失败测试**

创建 `tests/test_utm_trial.py`：

```python
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.utm_trial import build_method_comparison, write_trial_outputs


class UtmTrialTests(unittest.TestCase):
    def setUp(self):
        index = pd.to_datetime(["2026-04-16 07:11:31", "2026-04-16 07:11:32"])
        self.current = {
            "主站": pd.DataFrame(
                {"distance_m": [4.9, 5.1], "map_segment_index": [0, 1]}, index=index
            )
        }
        self.utm = {
            "主站": pd.DataFrame(
                {
                    "distance_m": [4.8, 5.2],
                    "vertical_track_error_m": [4.8, 5.2],
                    "map_segment_index": [0, 1],
                    "official_station_m": [10.0, 20.0],
                },
                index=index,
            )
        }

    def test_comparison_quantifies_statistics_and_threshold_changes(self):
        summary, epoch = build_method_comparison(self.current, self.utm, threshold_m=5.0)
        row = summary.iloc[0]
        self.assertEqual(row["对象"], "主站")
        self.assertEqual(int(row["5m分类变化历元数"]), 0)
        self.assertAlmostEqual(float(row["当前Mean_m"]), 5.0)
        self.assertAlmostEqual(float(row["UTM_Mean_m"]), 5.0)
        self.assertEqual(len(epoch["主站"]), 2)

    def test_writer_only_creates_files_below_requested_trial_directory(self):
        summary, epoch = build_method_comparison(self.current, self.utm, threshold_m=5.0)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            output_dir = root / "utm_trial"
            paths = write_trial_outputs(output_dir, summary, epoch, {}, {})
            self.assertTrue(paths)
            self.assertTrue(all(path.is_relative_to(output_dir) for path in paths))
            self.assertFalse((root / "formal_motion_map_validation").exists())
            self.assertTrue((output_dir / "环形道_UTM地图匹配试算说明.md").exists())


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: 运行测试并确认模块不存在**

Run:

```bash
python3 -m unittest tests.test_utm_trial -v
```

Expected: ERROR，`ModuleNotFoundError: No module named 'rtk_project.utm_trial'`。

- [ ] **Step 3: 实现统计和输出模块**

创建 `src/rtk_project/utm_trial.py`，提供以下接口：

```python
import math
from pathlib import Path

import numpy as np
import pandas as pd


def _rmse(values) -> float:
    values = np.asarray(values, dtype=float)
    return float(math.sqrt(float(np.mean(values * values))))


def build_method_comparison(current_by_vehicle, utm_by_vehicle, threshold_m=5.0):
    summary_rows = []
    epoch_outputs = {}
    for vehicle in current_by_vehicle:
        current = current_by_vehicle[vehicle][["distance_m", "map_segment_index"]].rename(
            columns={"distance_m": "current_error_m", "map_segment_index": "current_segment_index"}
        )
        utm = utm_by_vehicle[vehicle][
            ["vertical_track_error_m", "map_segment_index", "official_station_m"]
        ].rename(columns={"map_segment_index": "utm_segment_index"})
        detail = current.join(utm, how="inner")
        detail["error_difference_m"] = detail["vertical_track_error_m"] - detail["current_error_m"]
        detail["current_over_5m"] = detail["current_error_m"] > threshold_m
        detail["utm_over_5m"] = detail["vertical_track_error_m"] > threshold_m
        detail["threshold_class_changed"] = detail["current_over_5m"] != detail["utm_over_5m"]
        detail["same_segment"] = detail["current_segment_index"] == detail["utm_segment_index"]
        summary_rows.append(
            {
                "对象": vehicle,
                "共同历元数": len(detail),
                "当前Mean_m": float(detail["current_error_m"].mean()),
                "UTM_Mean_m": float(detail["vertical_track_error_m"].mean()),
                "当前RMSE_m": _rmse(detail["current_error_m"]),
                "UTM_RMSE_m": _rmse(detail["vertical_track_error_m"]),
                "当前P95_m": float(detail["current_error_m"].quantile(0.95)),
                "UTM_P95_m": float(detail["vertical_track_error_m"].quantile(0.95)),
                "当前Max_m": float(detail["current_error_m"].max()),
                "UTM_Max_m": float(detail["vertical_track_error_m"].max()),
                "同线段比例_%": float(detail["same_segment"].mean() * 100.0),
                "5m分类变化历元数": int(detail["threshold_class_changed"].sum()),
            }
        )
        epoch_outputs[vehicle] = detail
    return pd.DataFrame(summary_rows), epoch_outputs


def write_trial_outputs(output_dir, summary, epoch_outputs, mileage_outputs, relative_outputs):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    written = []
    summary_path = output_dir / "环形道_UTM与当前地图匹配统计对比.csv"
    summary.to_csv(summary_path, index=False, encoding="utf-8-sig")
    written.append(summary_path)
    for vehicle, detail in epoch_outputs.items():
        path = output_dir / f"{vehicle}_UTM与当前地图匹配逐历元对比.csv"
        detail.to_csv(path, encoding="utf-8-sig")
        written.append(path)
    for vehicle, detail in mileage_outputs.items():
        path = output_dir / f"{vehicle}_正式累计里程对比.csv"
        detail.to_csv(path, encoding="utf-8-sig")
        written.append(path)
    for rover, detail in relative_outputs.items():
        path = output_dir / f"{rover}_UTM与当前沿线相对位置差.csv"
        detail.to_csv(path, encoding="utf-8-sig")
        written.append(path)
    report_path = output_dir / "环形道_UTM地图匹配试算说明.md"
    report_path.write_text(
        "# 环形道 UTM 地图匹配试算说明\n\n"
        "本试算以既有闭合主环线为唯一参考，采用 EPSG:32650 垂直投影，"
        "一维线路位置来自电子地图第5列正式累计里程。\n\n"
        "```text\n"
        + summary.to_string(index=False)
        + "\n```\n",
        encoding="utf-8",
    )
    written.append(report_path)
    return written
```

- [ ] **Step 4: 运行测试并确认通过**

Run:

```bash
python3 -m unittest tests.test_utm_trial -v
```

Expected: 2 tests pass。

- [ ] **Step 5: 提交本任务**

```bash
git add src/rtk_project/utm_trial.py tests/test_utm_trial.py
git commit -m "feat: compare UTM and legacy map matching"
```

---

### Task 4: 生成三车真实数据试算与异常、里程对比

**Files:**

- Create: `trial_环形道_utm_map_matching.py`
- Modify: `tests/test_utm_trial.py`

- [ ] **Step 1: 写入口契约失败测试**

在 `tests/test_utm_trial.py` 中加入：

```python
def test_project_entrypoint_uses_isolated_trial_output(self):
    source = (ROOT / "trial_环形道_utm_map_matching.py").read_text(encoding="utf-8")
    self.assertIn('REPORT_ROOT / "utm_trial"', source)
    self.assertIn("build_fixed_utm_track", source)
    self.assertIn("detect_anomaly_segments", source)
    self.assertNotIn("REPORT_MD.write_text", source)
    self.assertNotIn("REPORT_DOCX", source)
```

- [ ] **Step 2: 运行测试并确认入口不存在**

Run:

```bash
python3 -m unittest tests.test_utm_trial.UtmTrialTests.test_project_entrypoint_uses_isolated_trial_output -v
```

Expected: ERROR，`FileNotFoundError`。

- [ ] **Step 3: 实现项目试算入口**

创建 `trial_环形道_utm_map_matching.py`。入口必须：

```python
from pathlib import Path

import pandas as pd

from generate_环形道_formal_motion_report import (
    BASELINE_1,
    BASELINE_2,
    BASE_SINGLE_POS,
    END,
    MAP_DIR,
    REPORT_ROOT,
    START,
    build_fixed_centerline_pieces,
)
from generate_环形道_single_base_report import build_main_loop, project_to_loop
from rtk_project.anomaly_analysis import detect_anomaly_segments
from rtk_project.map_validation import (
    filter_time_range,
    fuse_baseline_with_base,
    load_baseline_solution,
    load_electronic_map,
    load_llh_solution,
    match_trajectory_to_map,
)
from rtk_project.utm_map_matching import (
    build_fixed_utm_track,
    match_trajectory_to_utm_track,
    unwrap_closed_station,
)
from rtk_project.utm_trial import build_method_comparison, write_trial_outputs


OUTPUT_DIR = REPORT_ROOT / "utm_trial"
ORDERED_PIECES = (
    "1zT3合并总(无属性版)_pos_Pieces.txt",
    "new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt",
)
```

在常量定义后实现完整试算流程：

```python
def load_formal_inputs():
    pieces = load_electronic_map(MAP_DIR)
    legacy_loop = build_main_loop(pieces)
    fixed_centerline = build_fixed_centerline_pieces(legacy_loop)
    base = filter_time_range(load_llh_solution(BASE_SINGLE_POS, status_filter="single"), START, END)
    baselines = {
        "从站1": filter_time_range(load_baseline_solution(BASELINE_1, status_filter="rtk"), START, END),
        "从站2": filter_time_range(load_baseline_solution(BASELINE_2, status_filter="rtk"), START, END),
    }
    trajectories = {
        "主站": base,
        "从站1": filter_time_range(fuse_baseline_with_base(baselines["从站1"], base), START, END),
        "从站2": filter_time_range(fuse_baseline_with_base(baselines["从站2"], base), START, END),
    }
    return pieces, legacy_loop, fixed_centerline, trajectories


def build_mileage_outputs(trajectories, legacy_loop, utm_matched):
    outputs = {}
    for vehicle, trajectory in trajectories.items():
        legacy_station, _, _, _ = project_to_loop(
            legacy_loop,
            trajectory["lon"].to_numpy(),
            trajectory["lat"].to_numpy(),
        )
        outputs[vehicle] = pd.DataFrame(
            {
                "current_recomputed_station_m": legacy_station,
                "official_station_m": utm_matched[vehicle]["official_station_m"].to_numpy(),
            },
            index=trajectory.index,
        )
        outputs[vehicle]["official_minus_current_m"] = (
            outputs[vehicle]["official_station_m"] - outputs[vehicle]["current_recomputed_station_m"]
        )
    return outputs


def build_relative_outputs(mileage_outputs, legacy_loop_length_m, official_loop_length_m):
    outputs = {}
    for rover in ("从站1", "从站2"):
        common = mileage_outputs["主站"].join(
            mileage_outputs[rover],
            how="inner",
            lsuffix="_base",
            rsuffix="_rover",
        )
        legacy_origin = float(common["current_recomputed_station_m_base"].iloc[0])
        official_origin = float(common["official_station_m_base"].iloc[0])
        legacy_base = unwrap_closed_station(
            common["current_recomputed_station_m_base"], legacy_origin, legacy_loop_length_m
        )
        legacy_rover = unwrap_closed_station(
            common["current_recomputed_station_m_rover"], legacy_origin, legacy_loop_length_m
        )
        official_base = unwrap_closed_station(
            common["official_station_m_base"], official_origin, official_loop_length_m
        )
        official_rover = unwrap_closed_station(
            common["official_station_m_rover"], official_origin, official_loop_length_m
        )
        detail = pd.DataFrame(index=common.index)
        detail["current_signed_relative_position_m"] = legacy_rover - legacy_base
        detail["utm_official_signed_relative_position_m"] = official_rover - official_base
        detail["utm_official_minus_current_m"] = (
            detail["utm_official_signed_relative_position_m"]
            - detail["current_signed_relative_position_m"]
        )
        outputs[rover] = detail
    return outputs


def build_anomaly_comparison(current_matched, utm_matched):
    rows = []
    for method, matched_by_vehicle in (("当前局部东-北", current_matched), ("UTM+正式里程", utm_matched)):
        for vehicle, matched in matched_by_vehicle.items():
            segments = detect_anomaly_segments(vehicle, matched)
            rows.append(
                {
                    "方法": method,
                    "对象": vehicle,
                    "超5m历元数": int((matched["distance_m"] > 5.0).sum()),
                    "短时异常段数": int((segments["异常类型"] == "短时异常段").sum()),
                    "持续异常段数": int((segments["异常类型"] == "持续异常段").sum()),
                    "全部异常段数": int(len(segments)),
                }
            )
    return pd.DataFrame(rows)


def main() -> int:
    pieces, legacy_loop, fixed_centerline, trajectories = load_formal_inputs()
    utm_track = build_fixed_utm_track(pieces, ORDERED_PIECES, epsg=32650)
    current_matched = {
        vehicle: match_trajectory_to_map(trajectory, fixed_centerline)
        for vehicle, trajectory in trajectories.items()
    }
    utm_matched = {
        vehicle: match_trajectory_to_utm_track(trajectory, utm_track)
        for vehicle, trajectory in trajectories.items()
    }
    summary, epoch_outputs = build_method_comparison(current_matched, utm_matched, threshold_m=5.0)
    mileage_outputs = build_mileage_outputs(trajectories, legacy_loop, utm_matched)
    relative_outputs = build_relative_outputs(
        mileage_outputs,
        legacy_loop_length_m=float(legacy_loop["length"]),
        official_loop_length_m=utm_track.loop_length_m,
    )
    anomaly_compare = build_anomaly_comparison(current_matched, utm_matched)
    written = write_trial_outputs(
        OUTPUT_DIR,
        summary,
        epoch_outputs,
        mileage_outputs,
        relative_outputs,
    )
    for vehicle, matched in utm_matched.items():
        path = OUTPUT_DIR / f"{vehicle}_UTM地图匹配逐历元.csv"
        matched.to_csv(path, encoding="utf-8-sig")
        written.append(path)
    anomaly_path = OUTPUT_DIR / "环形道_UTM与当前异常分段对比.csv"
    anomaly_compare.to_csv(anomaly_path, index=False, encoding="utf-8-sig")
    written.append(anomaly_path)
    report_path = OUTPUT_DIR / "环形道_UTM地图匹配试算说明.md"
    with report_path.open("a", encoding="utf-8") as report:
        report.write("\n## 异常分段对比\n\n```text\n")
        report.write(anomaly_compare.to_string(index=False))
        report.write("\n```\n\n")
        report.write(f"当前重算环线长度：{legacy_loop['length']:.6f} m。  \n")
        report.write(f"第5列正式环线长度：{utm_track.loop_length_m:.6f} m。\n")
        changed_epochs = int(summary["5m分类变化历元数"].sum())
        if changed_epochs == 0:
            report.write("\n5 m超限分类未发生变化，现有异常判定结论保持不变。\n")
        else:
            report.write(f"\n共有{changed_epochs}个历元的5 m超限分类发生变化，正式切换前需要逐历元复核。\n")
    for path in written:
        print(path.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: 运行入口契约测试**

Run:

```bash
python3 -m unittest tests.test_utm_trial -v
```

Expected: 3 tests pass。

- [ ] **Step 5: 运行真实三车试算**

Run:

```bash
python3 trial_环形道_utm_map_matching.py
```

Expected: 退出码 0；`outputs/环形道/reports/utm_trial/` 中生成三车逐历元 UTM CSV、统计对比、异常分段对比、正式累计里程对比、两条沿线相对位置差对比和 Markdown 说明；其他报告目录的文件修改时间和内容不变。

- [ ] **Step 6: 检查真实结果完整性**

Run:

```bash
python3 - <<'PY'
from pathlib import Path
import pandas as pd

root = Path("outputs/环形道/reports/utm_trial")
required = [
    "主站_UTM地图匹配逐历元.csv",
    "从站1_UTM地图匹配逐历元.csv",
    "从站2_UTM地图匹配逐历元.csv",
    "环形道_UTM与当前地图匹配统计对比.csv",
    "环形道_UTM与当前异常分段对比.csv",
    "环形道_UTM地图匹配试算说明.md",
]
missing = [name for name in required if not (root / name).is_file()]
if missing:
    raise SystemExit(f"missing trial outputs: {missing}")
summary = pd.read_csv(root / "环形道_UTM与当前地图匹配统计对比.csv")
if set(summary["对象"]) != {"主站", "从站1", "从站2"}:
    raise SystemExit("trial summary does not contain all three vehicles")
print(summary.to_string(index=False))
PY
```

Expected: 打印三车统计表且退出码为 0。

- [ ] **Step 7: 提交本任务**

```bash
git add trial_环形道_utm_map_matching.py tests/test_utm_trial.py
git commit -m "feat: add circular-track UTM trial runner"
```

---

### Task 5: 全量回归与交付核查

**Files:**

- Verify: `src/rtk_project/utm_map_matching.py`
- Verify: `src/rtk_project/utm_trial.py`
- Verify: `trial_环形道_utm_map_matching.py`
- Verify: `outputs/环形道/reports/utm_trial/`

- [ ] **Step 1: 运行新增测试**

Run:

```bash
python3 -m unittest tests.test_project_dependencies tests.test_utm_map_matching tests.test_utm_trial -v
```

Expected: 全部通过，无 ERROR 或 FAIL。

- [ ] **Step 2: 运行完整项目测试**

Run:

```bash
python3 -m unittest discover -s tests -v
```

Expected: 全部通过，无 ERROR 或 FAIL。

- [ ] **Step 3: 检查代码和试算目录边界**

Run:

```bash
git diff --check
git status --short
find outputs/环形道/reports/utm_trial -maxdepth 1 -type f -print | sort
```

Expected: `git diff --check` 无输出；Git 状态只包含本计划范围内的已知变更或用户原有未提交文件；所有试算成果只位于 `utm_trial`。

- [ ] **Step 4: 核对设计验收项**

逐项确认：

```text
[ ] EPSG:32650 正反转换用于地图匹配点计算
[ ] 两段固定中心线按指定顺序拼接
[ ] 第5列是正式一维线路位置唯一来源
[ ] 三车均有逐历元 UTM 结果
[ ] 新旧 Mean/RMSE/P95/Max 已对比
[ ] 5 m 分类和异常分段已对比
[ ] 正式累计里程和沿线相对位置差已对比
[ ] 正式报告和 Google Earth 图件未被覆盖
```

- [ ] **Step 5: 提交必要的最终修正**

仅当步骤1至4发现计划范围内的问题并完成修正时执行：

```bash
git add pyproject.toml src/rtk_project/utm_map_matching.py src/rtk_project/utm_trial.py tests/test_project_dependencies.py tests/test_utm_map_matching.py tests/test_utm_trial.py trial_环形道_utm_map_matching.py
git commit -m "test: verify UTM map matching trial"
```

如果无需修正，不创建空提交。
