# 环形道异常数据分析 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 对环形道正式运动段自动识别全部短时/持续地图匹配异常，诊断 RINEX 和定位解连续性，完成空间重复性分析，并将结果写入新版 Word 报告。

**Architecture:** 新增独立的 `rtk_project.anomaly_analysis` 模块，将纯异常分段、连续性计算、RINEX 历元概览和经纬度区段通过检查与大型报告脚本分离。`generate_环形道_formal_motion_report.py` 负责组织数据流、生成图表和组装正文；纯速度图删除异常色带，误差诊断图使用自动检出的持续异常段。

**Tech Stack:** Python 3.9，pandas，NumPy，GeoRinex/xarray，Matplotlib，python-docx，`unittest`，KML/XML。

---

## File structure

- Create `src/rtk_project/anomaly_analysis.py`: 纯异常分段、异常掩码、汇总、RINEX/定位解连续性和经纬度区段通过检查。
- Create `tests/test_anomaly_analysis.py`: 阈值、合并、分类、连续性和不同车辆独立时间窗口测试。
- Create `tests/test_anomaly_report_integration.py`: 报告编排、自动异常来源、速度图标记和输出目录的集成测试。
- Modify `generate_环形道_formal_motion_report.py`: 用自动分段替换手工 `FOCUS_EXCLUSION_INTERVALS`，生成异常分析数据/图表/正文，传递动态持续异常区间。
- Modify `compute_环形道_doppler_velocity.py`: 从 Doppler 与位置差分速度图删除异常色带。
- Modify `update_环形道_speed_metric_figures.py`: 从首张三车 Doppler 速度图删除异常色带，基线联合诊断图保留动态持续异常标记。
- Modify `tests/test_doppler_report_revision.py`: 更新章节编号并验证纯速度图不再取异常色带。
- Modify `finalize_环形道_doppler_report.py`: 输出文件改为异常数据分析修订版，不覆盖上一版报告。

### Task 1: 建立通用异常分段核心

**Files:**
- Create: `src/rtk_project/anomaly_analysis.py`
- Create: `tests/test_anomaly_analysis.py`

- [ ] **Step 1: Write failing tests for merge and classification boundaries**

```python
# tests/test_anomaly_analysis.py
import unittest

import pandas as pd

from rtk_project.anomaly_analysis import (
    AnomalyRules,
    anomaly_mask,
    detect_anomaly_segments,
)


class AnomalySegmentationTests(unittest.TestCase):
    def test_merges_high_distance_epochs_with_gap_at_most_three_seconds(self):
        index = pd.date_range("2026-04-16 07:11:31", periods=8, freq="s")
        matched = pd.DataFrame(
            {"distance_m": [0.0, 6.0, 0.0, 7.0, 0.0, 0.0, 0.0, 8.0]},
            index=index,
        )

        result = detect_anomaly_segments("主站", matched)

        self.assertEqual(len(result), 2)
        self.assertEqual(result.iloc[0]["开始时间"], index[1])
        self.assertEqual(result.iloc[0]["结束时间"], index[3])
        self.assertEqual(result.iloc[0]["异常历元数"], 2)
        self.assertEqual(result.iloc[0]["区段历元数"], 3)

    def test_ten_seconds_is_short_and_more_than_ten_is_persistent(self):
        index = pd.date_range("2026-04-16 07:11:31", periods=25, freq="s")
        matched = pd.DataFrame({"distance_m": 0.0}, index=index)
        matched.loc[index[0:11], "distance_m"] = 6.0
        matched.loc[index[13:25], "distance_m"] = 7.0

        result = detect_anomaly_segments("从站2", matched)

        self.assertEqual(result["异常类型"].tolist(), ["短时异常段", "持续异常段"])
        self.assertEqual(result["持续时间_s"].tolist(), [10.0, 11.0])

    def test_anomaly_mask_covers_full_merged_interval(self):
        index = pd.date_range("2026-04-16 07:11:31", periods=5, freq="s")
        matched = pd.DataFrame({"distance_m": [0.0, 6.0, 0.0, 7.0, 0.0]}, index=index)
        detail = detect_anomaly_segments("主站", matched)

        mask = anomaly_mask(index, detail)

        self.assertEqual(mask.tolist(), [False, True, True, True, False])


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the tests and verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_anomaly_analysis.AnomalySegmentationTests -v
```

Expected: import failure because `rtk_project.anomaly_analysis` does not exist.

- [ ] **Step 3: Implement the minimal pure segmentation module**

```python
# src/rtk_project/anomaly_analysis.py
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class AnomalyRules:
    distance_threshold_m: float = 5.0
    merge_gap_s: float = 3.0
    persistent_duration_s: float = 10.0


ANOMALY_COLUMNS = [
    "对象",
    "异常类型",
    "开始时间",
    "结束时间",
    "异常历元数",
    "区段历元数",
    "持续时间_s",
    "距离均值_m",
    "距离P95_m",
    "距离Max_m",
]


def detect_anomaly_segments(
    vehicle: str,
    matched: pd.DataFrame,
    rules: AnomalyRules = AnomalyRules(),
) -> pd.DataFrame:
    if "distance_m" not in matched.columns:
        raise ValueError("matched must contain distance_m")
    ordered = matched.sort_index()
    high_times = pd.DatetimeIndex(
        ordered.index[pd.to_numeric(ordered["distance_m"], errors="coerce") > rules.distance_threshold_m]
    )
    if high_times.empty:
        return pd.DataFrame(columns=ANOMALY_COLUMNS)

    groups: list[list[pd.Timestamp]] = [[pd.Timestamp(high_times[0])]]
    for raw_time in high_times[1:]:
        timestamp = pd.Timestamp(raw_time)
        gap_s = (timestamp - groups[-1][-1]).total_seconds()
        if gap_s <= rules.merge_gap_s:
            groups[-1].append(timestamp)
        else:
            groups.append([timestamp])

    rows = []
    for group in groups:
        start, end = group[0], group[-1]
        duration_s = float((end - start).total_seconds())
        window = ordered.loc[start:end]
        distances = pd.to_numeric(window["distance_m"], errors="coerce").dropna()
        rows.append(
            {
                "对象": vehicle,
                "异常类型": "持续异常段" if duration_s > rules.persistent_duration_s else "短时异常段",
                "开始时间": start,
                "结束时间": end,
                "异常历元数": len(group),
                "区段历元数": int(len(window)),
                "持续时间_s": duration_s,
                "距离均值_m": float(distances.mean()),
                "距离P95_m": float(np.percentile(distances, 95)),
                "距离Max_m": float(distances.max()),
            }
        )
    return pd.DataFrame(rows, columns=ANOMALY_COLUMNS)


def anomaly_mask(index: pd.Index, segments: pd.DataFrame) -> pd.Series:
    timestamps = pd.DatetimeIndex(index)
    mask = pd.Series(False, index=index)
    for _, row in segments.iterrows():
        start = pd.Timestamp(row["开始时间"])
        end = pd.Timestamp(row["结束时间"])
        mask.loc[(timestamps >= start) & (timestamps <= end)] = True
    return mask
```

- [ ] **Step 4: Run the focused tests and verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_anomaly_analysis.AnomalySegmentationTests -v
```

Expected: 3 tests pass.

- [ ] **Step 5: Commit the pure anomaly detector**

```bash
git add src/rtk_project/anomaly_analysis.py tests/test_anomaly_analysis.py
git commit -m "Add automatic anomaly segmentation"
```

### Task 2: 汇总异常并替换手工持续区间

**Files:**
- Modify: `src/rtk_project/anomaly_analysis.py`
- Modify: `tests/test_anomaly_analysis.py`
- Modify: `generate_环形道_formal_motion_report.py:68-84,189-201,252-420`
- Create: `tests/test_anomaly_report_integration.py`

- [ ] **Step 1: Add failing summary and integration tests**

```python
# append to tests/test_anomaly_analysis.py
from rtk_project.anomaly_analysis import persistent_intervals_by_vehicle, summarize_anomaly_segments


class AnomalySummaryTests(unittest.TestCase):
    def test_summary_and_persistent_intervals_come_from_detected_rows(self):
        detail = pd.DataFrame(
            [
                {"对象": "主站", "异常类型": "短时异常段", "开始时间": pd.Timestamp("2026-04-16 07:20:00"), "结束时间": pd.Timestamp("2026-04-16 07:20:02"), "区段历元数": 3, "距离Max_m": 8.0},
                {"对象": "主站", "异常类型": "持续异常段", "开始时间": pd.Timestamp("2026-04-16 07:31:58"), "结束时间": pd.Timestamp("2026-04-16 07:32:48"), "区段历元数": 51, "距离Max_m": 15.5},
            ]
        )

        summary = summarize_anomaly_segments(detail)
        intervals = persistent_intervals_by_vehicle(detail)

        self.assertEqual(summary.iloc[0]["短时异常段数"], 1)
        self.assertEqual(summary.iloc[0]["持续异常段数"], 1)
        self.assertEqual(intervals["主站"][0][0], pd.Timestamp("2026-04-16 07:31:58"))
```

```python
# tests/test_anomaly_report_integration.py
import unittest
from pathlib import Path

import generate_环形道_formal_motion_report as report


class AnomalyReportIntegrationTests(unittest.TestCase):
    def test_report_does_not_hardcode_focus_intervals(self):
        source = Path(report.__file__).read_text(encoding="utf-8")
        self.assertNotIn("FOCUS_EXCLUSION_INTERVALS", source)
        self.assertIn("detect_anomaly_segments", source)

    def test_anomaly_outputs_stay_under_reports_root(self):
        self.assertEqual(report.ANOMALY_REPORT_DIR, report.REPORT_ROOT / "anomaly_analysis")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run tests and verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_anomaly_analysis.AnomalySummaryTests tests.test_anomaly_report_integration -v
```

Expected: missing summary functions and `ANOMALY_REPORT_DIR`; source still contains `FOCUS_EXCLUSION_INTERVALS`.

- [ ] **Step 3: Add summary helpers**

```python
# append to src/rtk_project/anomaly_analysis.py
def summarize_anomaly_segments(detail: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for vehicle in ["主站", "从站1", "从站2"]:
        current = detail[detail["对象"] == vehicle]
        short = current[current["异常类型"] == "短时异常段"]
        persistent = current[current["异常类型"] == "持续异常段"]
        rows.append(
            {
                "对象": vehicle,
                "短时异常段数": int(len(short)),
                "持续异常段数": int(len(persistent)),
                "异常区段历元数": int(current.get("区段历元数", pd.Series(dtype=int)).sum()),
                "最大垂直股道距离_m": float(current["距离Max_m"].max()) if len(current) else np.nan,
            }
        )
    return pd.DataFrame(rows)


def persistent_intervals_by_vehicle(detail: pd.DataFrame) -> dict[str, list[tuple[pd.Timestamp, pd.Timestamp]]]:
    result = {vehicle: [] for vehicle in ["主站", "从站1", "从站2"]}
    persistent = detail[detail["异常类型"] == "持续异常段"]
    for _, row in persistent.iterrows():
        result[row["对象"]].append(
            (pd.Timestamp(row["开始时间"]), pd.Timestamp(row["结束时间"]))
        )
    return result
```

- [ ] **Step 4: Replace manual intervals with automatic detection in the report workflow**

Add imports and output directory:

```python
from rtk_project.anomaly_analysis import (
    anomaly_mask,
    detect_anomaly_segments,
    persistent_intervals_by_vehicle,
    summarize_anomaly_segments,
)

ANOMALY_REPORT_DIR = REPORT_ROOT / "anomaly_analysis"
```

Delete `FOCUS_EXCLUSION_INTERVALS`. Replace `build_focus_exclusion_outputs` with:

```python
def build_anomaly_outputs(matched_by_vehicle, reference_track_pieces):
    details = []
    filtered_by_vehicle = {}
    for vehicle, matched in matched_by_vehicle.items():
        vehicle_detail = detect_anomaly_segments(vehicle, matched)
        details.append(vehicle_detail)
        remove = anomaly_mask(matched.index, vehicle_detail)
        filtered_by_vehicle[vehicle] = matched.loc[~remove].copy()

    detail = pd.concat(details, ignore_index=True)
    summary = summarize_anomaly_segments(detail)
    intervals = persistent_intervals_by_vehicle(detail)
    ANOMALY_REPORT_DIR.mkdir(parents=True, exist_ok=True)
    detail.to_csv(ANOMALY_REPORT_DIR / "环形道_正式运动段_全部异常段明细.csv", index=False, encoding="utf-8-sig")
    summary.to_csv(ANOMALY_REPORT_DIR / "环形道_正式运动段_异常段汇总.csv", index=False, encoding="utf-8-sig")
    for vehicle, filtered in filtered_by_vehicle.items():
        write_csv(ANOMALY_REPORT_DIR / f"{vehicle}_正式运动段_剔除异常段_matched_points.csv", filtered)
    return summary, detail, filtered_by_vehicle, intervals
```

Change all highlight helpers to accept the detected intervals explicitly:

```python
def persistent_highlight_intervals(intervals_by_vehicle, vehicles=None):
    vehicles = vehicles or ["主站", "从站1", "从站2"]
    colors = {"主站": "#d62728", "从站1": "#2ca02c", "从站2": "#ff7f0e"}
    for vehicle in vehicles:
        for start, end in intervals_by_vehicle.get(vehicle, []):
            yield start, end, colors[vehicle], f"{vehicle}持续异常段"


def add_persistent_highlights(ax, intervals_by_vehicle, vehicles=None):
    for start, end, color, label in persistent_highlight_intervals(intervals_by_vehicle, vehicles):
        ax.axvspan(start, end, color=color, alpha=0.12, label=label)
```

Reorder `main()` so `matched_by_vehicle` is built before map/baseline diagnostic plots, call `build_anomaly_outputs`, and pass `intervals` only to diagnostic plotting functions.

- [ ] **Step 5: Run focused tests and the existing suite**

Run:

```bash
.venv/bin/python -m unittest tests.test_anomaly_analysis tests.test_anomaly_report_integration -v
.venv/bin/python -m unittest discover -s tests -v
```

Expected: all tests pass.

- [ ] **Step 6: Commit automatic report integration**

```bash
git add src/rtk_project/anomaly_analysis.py generate_环形道_formal_motion_report.py tests/test_anomaly_analysis.py tests/test_anomaly_report_integration.py
git commit -m "Replace manual anomaly windows with automatic detection"
```

### Task 3: 诊断 RINEX 与定位解连续性

**Files:**
- Modify: `src/rtk_project/anomaly_analysis.py`
- Modify: `tests/test_anomaly_analysis.py`
- Modify: `generate_环形道_formal_motion_report.py`

- [ ] **Step 1: Write failing continuity tests**

```python
# append to tests/test_anomaly_analysis.py
from rtk_project.anomaly_analysis import common_satellite_metrics, continuity_metrics, diagnose_continuity_windows


class ContinuityTests(unittest.TestCase):
    def test_reports_missing_epochs_and_max_gap_for_one_hz_data(self):
        times = pd.DatetimeIndex(
            [
                "2026-04-16 07:20:00",
                "2026-04-16 07:20:01",
                "2026-04-16 07:20:04",
                "2026-04-16 07:20:05",
            ]
        )

        result = continuity_metrics(times, pd.Timestamp("2026-04-16 07:20:00"), pd.Timestamp("2026-04-16 07:20:05"), 1.0)

        self.assertEqual(result["理论历元数"], 6)
        self.assertEqual(result["实际历元数"], 4)
        self.assertEqual(result["缺失历元数"], 2)
        self.assertEqual(result["最大时间间隔_s"], 3.0)
        self.assertEqual(result["中断次数"], 1)

    def test_distinguishes_rinex_continuity_from_solution_interruption(self):
        detail = pd.DataFrame([{"\u5bf9\u8c61": "\u4e3b\u7ad9", "\u5f02\u5e38\u7c7b\u578b": "\u6301\u7eed\u5f02\u5e38\u6bb5", "\u5f00\u59cb\u65f6\u95f4": pd.Timestamp("2026-04-16 07:20:02"), "\u7ed3\u675f\u65f6\u95f4": pd.Timestamp("2026-04-16 07:20:04")}])
        rinex = {"主站": pd.DataFrame(index=pd.date_range("2026-04-16 07:19:32", periods=63, freq="s"))}
        solution = {"主站": pd.DatetimeIndex(["2026-04-16 07:19:32", "2026-04-16 07:20:34"])}

        result = diagnose_continuity_windows(detail, rinex, solution, padding_s=30)

        self.assertEqual(result.iloc[0]["连续性结论"], "RINEX连续，但定位解中断")

    def test_common_satellites_are_computed_at_shared_epochs(self):
        base = pd.DataFrame(
            {"observed_sats": [("G01", "G02", "R01"), ("G01", "G03")]},
            index=pd.date_range("2026-04-16 07:20:00", periods=2, freq="s"),
        )
        rover = pd.DataFrame(
            {"observed_sats": [("G02", "R01"), ("G01", "G03", "C01")]},
            index=base.index,
        )

        result = common_satellite_metrics(base, rover, base.index.min(), base.index.max())

        self.assertEqual(result["共同卫星数最小"], 2)
        self.assertEqual(result["共同卫星数中位数"], 2.0)
```

- [ ] **Step 2: Run tests and verify RED**

```bash
.venv/bin/python -m unittest tests.test_anomaly_analysis.ContinuityTests -v
```

Expected: continuity functions are missing.

- [ ] **Step 3: Implement continuity calculation and window diagnosis**

```python
# append to src/rtk_project/anomaly_analysis.py
def continuity_metrics(times, start, end, nominal_interval_s=None):
    timestamps = pd.DatetimeIndex(times).sort_values().unique()
    if nominal_interval_s is None:
        all_diffs = pd.Series(timestamps).diff().dt.total_seconds().dropna()
        nominal_interval_s = float(all_diffs.median()) if len(all_diffs) else 1.0
    window = timestamps[(timestamps >= start) & (timestamps <= end)]
    expected = int(np.floor((end - start).total_seconds() / nominal_interval_s)) + 1
    diffs = pd.Series(window).diff().dt.total_seconds().dropna()
    break_threshold_s = max(2.0, nominal_interval_s * 1.5)
    return {
        "名义采样间隔_s": nominal_interval_s,
        "理论历元数": expected,
        "实际历元数": int(len(window)),
        "完整率_pct": float(min(len(window) / expected * 100.0, 100.0)) if expected else np.nan,
        "缺失历元数": max(expected - len(window), 0),
        "最大时间间隔_s": float(diffs.max()) if len(diffs) else 0.0,
        "中断次数": int((diffs > break_threshold_s).sum()),
    }


def diagnose_continuity_windows(anomaly_detail, rinex_epoch_summary_by_vehicle, solution_times_by_vehicle, padding_s=30):
    rows = []
    for _, segment in anomaly_detail.iterrows():
        vehicle = segment["对象"]
        start = pd.Timestamp(segment["开始时间"]) - pd.Timedelta(seconds=padding_s)
        end = pd.Timestamp(segment["结束时间"]) + pd.Timedelta(seconds=padding_s)
        rinex_frame = rinex_epoch_summary_by_vehicle[vehicle]
        rinex = continuity_metrics(rinex_frame.index, start, end)
        solution = continuity_metrics(solution_times_by_vehicle[vehicle], start, end, rinex["名义采样间隔_s"])
        rinex_broken = rinex["中断次数"] > 0 or rinex["缺失历元数"] > 0
        solution_broken = solution["中断次数"] > 0 or solution["缺失历元数"] > 0
        if rinex_broken and solution_broken:
            conclusion = "RINEX与定位解均中断"
        elif solution_broken:
            conclusion = "RINEX连续，但定位解中断"
        else:
            conclusion = "RINEX和定位解均连续"
        rows.append(
            {
                "对象": vehicle,
                "异常类型": segment["异常类型"],
                "异常开始": pd.Timestamp(segment["开始时间"]),
                "异常结束": pd.Timestamp(segment["结束时间"]),
                **{f"RINEX_{key}": value for key, value in rinex.items()},
                **{f"定位解_{key}": value for key, value in solution.items()},
                "连续性结论": conclusion,
            }
        )
    return pd.DataFrame(rows)
```

- [ ] **Step 4: Build per-epoch RINEX quality summaries with GeoRinex**

```python
# append to src/rtk_project/anomaly_analysis.py
def build_rinex_epoch_summary(obs_path) -> pd.DataFrame:
    import georinex as gr

    obs = gr.load(obs_path)
    times = pd.DatetimeIndex(obs.time.values)
    satellites = np.asarray(obs.sv.values).astype(str)
    any_observation = obs.to_array().notnull().any(dim="variable")
    snr_names = [name for name in obs.data_vars if name.startswith("S")]
    rows = []
    for position, timestamp in enumerate(times):
        present_mask = np.asarray(any_observation.isel(time=position).values, dtype=bool)
        present = satellites[present_mask]
        snr_values = []
        for name in snr_names:
            values = np.asarray(obs[name].isel(time=position).values, dtype=float)
            snr_values.extend(values[np.isfinite(values)].tolist())
        if "D1C" in obs and "S1C" in obs:
            d1c = np.asarray(obs["D1C"].isel(time=position).values, dtype=float)
            s1c = np.asarray(obs["S1C"].isel(time=position).values, dtype=float)
            doppler_usable = int(np.sum(np.isfinite(d1c) & np.isfinite(s1c) & (s1c >= 30.0)))
        else:
            doppler_usable = 0
        rows.append(
            {
                "time": timestamp,
                "observed_sats": tuple(present.tolist()),
                "satellite_count": int(len(present)),
                "gps_count": int(sum(sat.startswith("G") for sat in present)),
                "glo_count": int(sum(sat.startswith("R") for sat in present)),
                "bds_count": int(sum(sat.startswith("C") for sat in present)),
                "snr_median_dbhz": float(np.median(snr_values)) if snr_values else np.nan,
                "snr_p10_dbhz": float(np.percentile(snr_values, 10)) if snr_values else np.nan,
                "gps_l1_doppler_usable_count": doppler_usable,
            }
        )
    return pd.DataFrame(rows).set_index("time").sort_index()


def common_satellite_metrics(base_summary, rover_summary, start, end):
    joined = base_summary.loc[start:end, ["observed_sats"]].rename(columns={"observed_sats": "base_sats"}).join(
        rover_summary.loc[start:end, ["observed_sats"]].rename(columns={"observed_sats": "rover_sats"}),
        how="inner",
    )
    counts = [len(set(base) & set(rover)) for base, rover in zip(joined["base_sats"], joined["rover_sats"])]
    return {
        "共同卫星历元数": len(counts),
        "共同卫星数最小": int(min(counts)) if counts else 0,
        "共同卫星数中位数": float(np.median(counts)) if counts else np.nan,
    }
```

In `generate_环形道_formal_motion_report.py`, build summaries from `compute_环形道_doppler_velocity.OBS_FILES`. For every anomaly row, select the same ±30 s window from its vehicle summary, add median/minimum satellite and SNR fields, and call `common_satellite_metrics` for the corresponding base-rover pair:

```python
def enrich_rinex_diagnosis(diagnosis, summaries):
    rows = []
    for _, row in diagnosis.iterrows():
        vehicle = row["对象"]
        start = pd.Timestamp(row["异常开始"]) - pd.Timedelta(seconds=30)
        end = pd.Timestamp(row["异常结束"]) + pd.Timedelta(seconds=30)
        window = summaries[vehicle].loc[start:end]
        enriched = row.to_dict()
        enriched.update(
            {
                "观测卫星数最小": int(window["satellite_count"].min()) if len(window) else 0,
                "观测卫星数中位数": float(window["satellite_count"].median()) if len(window) else np.nan,
                "SNR中位数_dBHz": float(window["snr_median_dbhz"].median()) if len(window) else np.nan,
                "Doppler可用卫星数最小": int(window["gps_l1_doppler_usable_count"].min()) if len(window) else 0,
            }
        )
        if vehicle != "主站":
            enriched.update(common_satellite_metrics(summaries["主站"], summaries[vehicle], start, end))
        rows.append(enriched)
    return pd.DataFrame(rows)
```

Write the enriched table:

```python
rinex_diagnosis.to_csv(
    ANOMALY_REPORT_DIR / "环形道_正式运动段_异常段_RINEX与定位解连续性.csv",
    index=False,
    encoding="utf-8-sig",
)
```

- [ ] **Step 5: Run continuity tests and a real-source smoke check**

```bash
.venv/bin/python -m unittest tests.test_anomaly_analysis.ContinuityTests -v
.venv/bin/python - <<'PY'
from compute_环形道_doppler_velocity import OBS_FILES
from rtk_project.anomaly_analysis import build_rinex_epoch_summary
for vehicle, path in OBS_FILES.items():
    frame = build_rinex_epoch_summary(path)
    assert len(frame) > 0
    assert frame.index.is_monotonic_increasing
    print(vehicle, len(frame), frame.index.min(), frame.index.max())
PY
```

Expected: tests pass; all three RINEX files produce non-empty, ordered epoch summaries.

- [ ] **Step 6: Commit RINEX continuity diagnostics**

```bash
git add src/rtk_project/anomaly_analysis.py tests/test_anomaly_analysis.py generate_环形道_formal_motion_report.py
git commit -m "Add RINEX and solution continuity diagnostics"
```

### Task 4: 按经纬度检查遮挡候选区段的重复通过

**Files:**
- Modify: `src/rtk_project/anomaly_analysis.py`
- Modify: `tests/test_anomaly_analysis.py`
- Modify: `generate_环形道_formal_motion_report.py`

- [ ] **Step 1: Write a failing test proving each vehicle uses its own passage time**

```python
# append to tests/test_anomaly_analysis.py
from rtk_project.anomaly_analysis import find_coordinate_segment_passes


class CoordinatePassageTests(unittest.TestCase):
    def test_finds_same_coordinate_segment_at_different_vehicle_times(self):
        start = (116.51408296, 39.99858623)
        end = (116.51619254, 40.00014143)
        main = pd.DataFrame(
            {"lon": [start[0], end[0]], "lat": [start[1], end[1]]},
            index=pd.DatetimeIndex(["2026-04-16 07:18:06", "2026-04-16 07:18:37"]),
        )
        rover = pd.DataFrame(
            {"lon": [start[0], end[0]], "lat": [start[1], end[1]]},
            index=pd.DatetimeIndex(["2026-04-16 07:21:05", "2026-04-16 07:21:36"]),
        )

        main_pass = find_coordinate_segment_passes("主站", main, [(1, main.index.min(), main.index.max())], start, end)
        rover_pass = find_coordinate_segment_passes("从站1", rover, [(1, rover.index.min(), rover.index.max())], start, end)

        self.assertEqual(main_pass.iloc[0]["进入时间"], main.index[0])
        self.assertEqual(rover_pass.iloc[0]["进入时间"], rover.index[0])
        self.assertNotEqual(main_pass.iloc[0]["进入时间"], rover_pass.iloc[0]["进入时间"])
```

- [ ] **Step 2: Run the test and verify RED**

```bash
.venv/bin/python -m unittest tests.test_anomaly_analysis.CoordinatePassageTests -v
```

Expected: `find_coordinate_segment_passes` is missing.

- [ ] **Step 3: Implement geodetic endpoint matching and passage metrics**

```python
# append to src/rtk_project/anomaly_analysis.py
def _local_xy(lon, lat, reference_lon, reference_lat):
    radius_m = 6371008.8
    x = np.radians(np.asarray(lon, dtype=float) - reference_lon) * radius_m * np.cos(np.radians(reference_lat))
    y = np.radians(np.asarray(lat, dtype=float) - reference_lat) * radius_m
    return x, y


def coordinate_corridor_mask(lon, lat, start_lonlat, end_lonlat, lateral_buffer_m=20.0, endpoint_extension_m=10.0):
    reference_lon = (start_lonlat[0] + end_lonlat[0]) / 2.0
    reference_lat = (start_lonlat[1] + end_lonlat[1]) / 2.0
    px, py = _local_xy(lon, lat, reference_lon, reference_lat)
    start_x, start_y = _local_xy([start_lonlat[0]], [start_lonlat[1]], reference_lon, reference_lat)
    end_x, end_y = _local_xy([end_lonlat[0]], [end_lonlat[1]], reference_lon, reference_lat)
    vx, vy = end_x[0] - start_x[0], end_y[0] - start_y[0]
    length_m = float(np.hypot(vx, vy))
    along_m = ((px - start_x[0]) * vx + (py - start_y[0]) * vy) / length_m
    cross_m = np.abs((px - start_x[0]) * vy - (py - start_y[0]) * vx) / length_m
    return (cross_m <= lateral_buffer_m) & (along_m >= -endpoint_extension_m) & (along_m <= length_m + endpoint_extension_m)


def _endpoint_distance_m(lon, lat, endpoint):
    x, y = _local_xy(lon, lat, endpoint[0], endpoint[1])
    return np.hypot(x, y)


def find_coordinate_segment_passes(vehicle, trajectory, lap_windows, start_lonlat, end_lonlat, endpoint_tolerance_m=30.0):
    rows = []
    for lap, window_start, window_end in lap_windows:
        window = trajectory.loc[pd.Timestamp(window_start):pd.Timestamp(window_end)].sort_index()
        if window.empty:
            continue
        corridor = coordinate_corridor_mask(window["lon"], window["lat"], start_lonlat, end_lonlat)
        start_distance = _endpoint_distance_m(window["lon"], window["lat"], start_lonlat)
        end_distance = _endpoint_distance_m(window["lon"], window["lat"], end_lonlat)
        start_pos = int(np.argmin(start_distance))
        end_pos = int(np.argmin(end_distance))
        if start_distance[start_pos] > endpoint_tolerance_m or end_distance[end_pos] > endpoint_tolerance_m:
            continue
        enter = pd.Timestamp(window.index[min(start_pos, end_pos)])
        leave = pd.Timestamp(window.index[max(start_pos, end_pos)])
        crossing = window.loc[enter:leave]
        diffs = crossing.index.to_series().diff().dt.total_seconds().dropna()
        rows.append(
            {
                "对象": vehicle,
                "圈次": int(lap),
                "进入时间": enter,
                "离开时间": leave,
                "通过历元数": int(len(crossing)),
                "走廊内有效历元数": int(np.sum(corridor)),
                "定位解最大间隔_s": float(diffs.max()) if len(diffs) else 0.0,
                "是否定位解中断": bool(len(diffs) and (diffs > 2.0).any()),
                "起点最近距离_m": float(start_distance[start_pos]),
                "终点最近距离_m": float(end_distance[end_pos]),
            }
        )
    return pd.DataFrame(rows)
```

- [ ] **Step 4: Parse the KML actual segment and enrich all passage rows**

In the report workflow, parse the Placemark named `截图原始坐标段_主站实际轨迹`, call `find_coordinate_segment_passes` separately for every vehicle/lap, then join Doppler median speed, RINEX completeness, minimum usable Doppler satellites, maximum `d_perp`, and anomaly overlap. Write:

```python
passages.to_csv(
    ANOMALY_REPORT_DIR / "环形道_遮挡候选坐标段_三车每圈通过诊断.csv",
    index=False,
    encoding="utf-8-sig",
)
```

Use the existing KML at `outputs/环形道/kml/diagnostics/截图坐标段_电子地图匹配.kml`, not the Downloads copy.

- [ ] **Step 5: Run the focused test and verify the real output has nine passages**

```bash
.venv/bin/python -m unittest tests.test_anomaly_analysis.CoordinatePassageTests -v
.venv/bin/python generate_环形道_formal_motion_report.py
.venv/bin/python - <<'PY'
import pandas as pd
p = "outputs/环形道/reports/anomaly_analysis/环形道_遮挡候选坐标段_三车每圈通过诊断.csv"
df = pd.read_csv(p)
assert len(df) == 9, len(df)
assert set(df["对象"]) == {"主站", "从站1", "从站2"}
assert (df.groupby("对象").size() == 3).all()
print(df[["对象", "圈次", "进入时间", "离开时间", "是否定位解中断"]])
PY
```

Expected: unit test passes; the real file has three passages per vehicle and uses different passage times.

- [ ] **Step 6: Commit spatial recurrence analysis**

```bash
git add src/rtk_project/anomaly_analysis.py tests/test_anomaly_analysis.py generate_环形道_formal_motion_report.py
git commit -m "Add coordinate-based anomaly recurrence analysis"
```

### Task 5: 生成异常分析图表

**Files:**
- Modify: `generate_环形道_formal_motion_report.py`
- Modify: `tests/test_anomaly_report_integration.py`

- [ ] **Step 1: Add failing tests for expected anomaly artifacts**

```python
# append to tests/test_anomaly_report_integration.py
class AnomalyArtifactTests(unittest.TestCase):
    def test_anomaly_artifact_names_are_declared(self):
        source = Path(report.__file__).read_text(encoding="utf-8")
        for name in (
            "环形道_正式运动段_异常距离时序与分类.png",
            "环形道_正式运动段_异常空间分布.png",
            "环形道_正式运动段_RINEX与定位解连续性诊断.png",
        ):
            self.assertIn(name, source)
```

- [ ] **Step 2: Run test and verify RED**

```bash
.venv/bin/python -m unittest tests.test_anomaly_report_integration.AnomalyArtifactTests -v
```

Expected: artifact filenames are not yet declared.

- [ ] **Step 3: Add the three focused plotting functions**

Add functions that:

```python
def plot_anomaly_distance_series(matched_by_vehicle, detail):
    colors = {"主站": "#0057b8", "从站1": "#ff7f0e", "从站2": "#2ca02c"}
    fig, axes = plt.subplots(3, 1, figsize=(15, 9), sharex=True)
    for ax, vehicle in zip(axes, ["主站", "从站1", "从站2"]):
        matched = matched_by_vehicle[vehicle]
        ax.plot(matched.index, matched["distance_m"], color=colors[vehicle], lw=0.75, label="d_perp")
        ax.axhline(5.0, color="#d62728", ls="--", lw=0.9, label="5 m阈值")
        current = detail[detail["对象"] == vehicle]
        for _, row in current.iterrows():
            color = "#d62728" if row["异常类型"] == "持续异常段" else "#ffbf00"
            ax.axvspan(row["开始时间"], row["结束时间"], color=color, alpha=0.12)
        ax.set_title(f"{vehicle} 异常距离时序")
        ax.set_ylabel("d_perp (m)")
        ax.grid(True, alpha=0.25)
    axes[-1].set_xlabel("Time (GPST)")
    fig.tight_layout()
    out = ANOMALY_REPORT_DIR / "环形道_正式运动段_异常距离时序与分类.png"
    fig.savefig(out, dpi=180)
    plt.close(fig)
    return out
```

```python
def plot_anomaly_spatial_distribution(reference_track_pieces, matched_by_vehicle, detail):
    fig, ax = plt.subplots(figsize=(11, 9))
    for piece in reference_track_pieces:
        ax.plot(piece.lon, piece.lat, color="#777777", lw=1.1, label="固定轨道中心线")
    colors = {"主站": "#0057b8", "从站1": "#ff7f0e", "从站2": "#2ca02c"}
    for vehicle, matched in matched_by_vehicle.items():
        mask = anomaly_mask(matched.index, detail[detail["对象"] == vehicle])
        points = matched.loc[mask]
        ax.scatter(points["lon"], points["lat"], s=9, alpha=0.65, color=colors[vehicle], label=f"{vehicle}异常点")
    ax.set_xlabel("Longitude (deg)")
    ax.set_ylabel("Latitude (deg)")
    ax.set_title("正式运动段异常数据空间分布")
    ax.grid(True, alpha=0.25)
    dedupe_axis_legend(ax, loc="best")
    fig.tight_layout()
    out = ANOMALY_REPORT_DIR / "环形道_正式运动段_异常空间分布.png"
    fig.savefig(out, dpi=180)
    plt.close(fig)
    return out
```

```python
def plot_continuity_diagnosis(diagnosis):
    ordered = diagnosis.sort_values(["对象", "异常开始"]).reset_index(drop=True)
    x = np.arange(len(ordered))
    fig, axes = plt.subplots(2, 1, figsize=(15, 8), sharex=True)
    axes[0].bar(x - 0.2, ordered["RINEX_完整率_pct"], width=0.4, label="RINEX完整率")
    axes[0].bar(x + 0.2, ordered["定位解_完整率_pct"], width=0.4, label="定位解完整率")
    axes[0].set_ylabel("Completeness (%)")
    axes[0].legend()
    axes[0].grid(True, axis="y", alpha=0.25)
    axes[1].plot(x, ordered["RINEX_最大时间间隔_s"], "o-", label="RINEX最大间隔")
    axes[1].plot(x, ordered["定位解_最大时间间隔_s"], "o-", label="定位解最大间隔")
    axes[1].set_ylabel("Max gap (s)")
    axes[1].set_xlabel("异常段序号")
    axes[1].legend()
    axes[1].grid(True, alpha=0.25)
    fig.tight_layout()
    out = ANOMALY_REPORT_DIR / "环形道_正式运动段_RINEX与定位解连续性诊断.png"
    fig.savefig(out, dpi=180)
    plt.close(fig)
    return out
```

- [ ] **Step 4: Run the generator and inspect all three images**

```bash
.venv/bin/python generate_环形道_formal_motion_report.py
ls -lh outputs/环形道/reports/anomaly_analysis/*.png
```

Expected: all three PNG files exist and are non-empty. Inspect each with the local image viewer; verify axes, legends, Chinese text, anomaly colors and no clipped labels.

- [ ] **Step 5: Commit anomaly figures**

```bash
git add generate_环形道_formal_motion_report.py tests/test_anomaly_report_integration.py
git commit -m "Add anomaly analysis figures"
```

### Task 6: 从纯速度图删除异常色带

**Files:**
- Modify: `update_环形道_speed_metric_figures.py:81-98`
- Modify: `compute_环形道_doppler_velocity.py:319-368`
- Modify: `generate_环形道_formal_motion_report.py:491-518,688-739`
- Modify: `tests/test_doppler_report_revision.py`
- Modify: `tests/test_anomaly_report_integration.py`

- [ ] **Step 1: Write failing source-boundary and rendered-legend tests**

```python
# append to tests/test_doppler_report_revision.py
import matplotlib.pyplot as plt


class SpeedFigureAnnotationTests(unittest.TestCase):
    def test_revised_scope_speed_marks_do_not_add_anomaly_bands(self):
        fig, ax = plt.subplots()
        try:
            speed_figures.add_time_marks(ax)
            labels = ax.get_legend_handles_labels()[1]
            self.assertFalse(any("异常" in label or "核查" in label for label in labels))
        finally:
            plt.close(fig)
```

```python
# append to tests/test_anomaly_report_integration.py
class SpeedChartSourceTests(unittest.TestCase):
    def test_pure_speed_plot_functions_do_not_call_persistent_highlights(self):
        source = Path(report.__file__).read_text(encoding="utf-8")
        for start, end in (("def plot_analysis_scope", "def compute_speed_series"), ("def decorate_speed_axes", "def build_formal_baseline_outputs")):
            block = source[source.index(start):source.index(end, source.index(start))]
            self.assertNotIn("add_persistent_highlights", block)
```

- [ ] **Step 2: Run tests and verify RED**

```bash
.venv/bin/python -m unittest tests.test_doppler_report_revision.SpeedFigureAnnotationTests tests.test_anomaly_report_integration.SpeedChartSourceTests -v
```

Expected: current speed plotting helpers still add focus highlights.

- [ ] **Step 3: Remove bands only from pure speed plots**

Make these exact changes:

```python
# update_环形道_speed_metric_figures.py:add_time_marks
def add_time_marks(ax) -> None:
    prep_start = pd.Timestamp(PREP_START)
    prep_end = pd.Timestamp(PREP_END)
    formal_start = pd.Timestamp(FORMAL_START)
    formal_end = pd.Timestamp(FORMAL_END)
    ax.axvspan(prep_start, prep_end, color="#808080", alpha=0.18, label="共同静止准备段")
    ax.axvspan(formal_start, formal_end, color="#4c78a8", alpha=0.08, label="正式分析时段")
    ax.axvline(formal_start, color="black", lw=1.15, label="正式起点/里程零点时刻")
    for when, label in [("2026-04-16 07:26:17", "50 km/h阶段开始"), ("2026-04-16 07:37:51", "80 km/h阶段开始")]:
        timestamp = pd.Timestamp(when)
        ax.axvline(timestamp, color="#606060", lw=0.85, ls="--", alpha=0.75)
        ax.text(timestamp, ax.get_ylim()[1] * 0.96, label, rotation=90, va="top", ha="right", fontsize=8, color="#505050")
```

- Delete `add_focus_highlights(ax)` from `compute_环形道_doppler_velocity.py:plot_comparison`.
- Delete anomaly highlighting from `plot_analysis_scope` and `decorate_speed_axes`.
- Keep dynamic `add_persistent_highlights(..., intervals_by_vehicle, ...)` in map-error, baseline-length, baseline+Doppler and E/N residual diagnostics.

- [ ] **Step 4: Regenerate pure speed figures and verify legends**

```bash
.venv/bin/python compute_环形道_doppler_velocity.py
.venv/bin/python update_环形道_speed_metric_figures.py
.venv/bin/python generate_环形道_formal_motion_report.py
```

Expected: the three-vehicle Doppler scope figure, Doppler comparison figure and projected-speed figure have no anomaly bands; diagnostic figures retain `持续异常段` bands.

- [ ] **Step 5: Run tests and commit speed-chart cleanup**

```bash
.venv/bin/python -m unittest tests.test_doppler_report_revision tests.test_anomaly_report_integration -v
git add update_环形道_speed_metric_figures.py compute_环形道_doppler_velocity.py generate_环形道_formal_motion_report.py tests/test_doppler_report_revision.py tests/test_anomaly_report_integration.py
git commit -m "Remove anomaly bands from pure speed charts"
```

### Task 7: 写入“异常数据分析”正文并统一术语

**Files:**
- Modify: `generate_环形道_formal_motion_report.py:1137-1603`
- Modify: `tests/test_anomaly_report_integration.py`
- Modify: `tests/test_doppler_report_revision.py`

- [ ] **Step 1: Write failing report-structure tests**

```python
# append to tests/test_anomaly_report_integration.py
class AnomalyReportStructureTests(unittest.TestCase):
    def test_anomaly_section_precedes_algorithm_section(self):
        source = Path(report.__file__).read_text(encoding="utf-8")
        anomaly = source.index('"## 3. 异常数据分析"')
        algorithm = source.index('"## 4. 方法与数学模型"')
        mapping = source.index('"## 5. 轨迹地图匹配结果"')
        self.assertLess(anomaly, algorithm)
        self.assertLess(algorithm, mapping)

    def test_report_uses_simplified_anomaly_terms(self):
        source = Path(report.__file__).read_text(encoding="utf-8")
        self.assertNotIn("重点核查段", source)
        self.assertIn("短时异常段", source)
        self.assertIn("持续异常段", source)
```

Update the Doppler formula test expectation:

```python
algorithm_start = source.index('"## 4. 方法与数学模型"')
next_section = source.index('"## 5. 轨迹地图匹配结果"')
```

- [ ] **Step 2: Run tests and verify RED**

```bash
.venv/bin/python -m unittest tests.test_anomaly_report_integration.AnomalyReportStructureTests tests.test_doppler_report_revision.DopplerReportRevisionTests.test_doppler_model_formulas_are_in_algorithm_section -v
```

Expected: section 3 is still the algorithm section and old terminology remains.

- [ ] **Step 3: Add the report section and renumber downstream sections**

Pass `anomaly_summary`, `anomaly_detail`, `rinex_diagnosis`, and `passages` into `build_report`. Insert after current data-quality content:

```python
"## 3. 异常数据分析",
"",
"正式运动段异常扫描范围为 2026-04-16 07:11:31 至 07:45:00。轨迹点到固定轨道中心线的水平垂直距离 d_perp > 5 m 时记为异常历元；相邻异常历元间隔不超过 3 s 时合并。合并后持续时间不超过 10 s 的区段记为短时异常段，超过 10 s 的区段记为持续异常段。三辆车均由同一程序规则自动扫描。",
"",
table(
    ["对象", "短时异常段数", "持续异常段数", "异常区段历元数", "最大垂直股道距离(m)"],
    anomaly_summary_rows(anomaly_summary),
),
"",
"![异常距离时序与分类](anomaly_analysis/环形道_正式运动段_异常距离时序与分类.png)",
"",
"![异常空间分布](anomaly_analysis/环形道_正式运动段_异常空间分布.png)",
"",
"### 3.1 RINEX原始观测与定位解连续性",
"",
rinex_conclusion_text(rinex_diagnosis),
"",
"![RINEX与定位解连续性诊断](anomaly_analysis/环形道_正式运动段_RINEX与定位解连续性诊断.png)",
"",
"### 3.2 异常的空间重复性",
"",
coordinate_passage_conclusion_text(passages),
"",
table(
    ["对象", "圈次", "进入时间", "离开时间", "最大定位解间隔(s)", "RINEX完整率(%)", "最大d_perp(m)"],
    coordinate_passage_rows(passages),
),
"",
"截图坐标段在卫星影像中邻近建筑物和树木。不同车辆、不同圈次通过同一经纬度区段时出现重复解算中断，可支持遮挡和多路径的高可信解释；但卫星影像不能单独排除解算、坐标转换和地图中心线误差。",
```

Renumber: algorithm 4, map matching 5, speed 6, baseline 7, cumulative mileage 8, discussion 9. Replace all user-facing `重点核查段` with `持续异常段` and `重点及短时异常` with `全部异常段`.

- [ ] **Step 4: Regenerate Markdown and inspect factual claims against CSVs**

```bash
.venv/bin/python generate_环形道_formal_motion_report.py
rg -n '异常数据分析|RINEX|持续异常段|重点核查段' outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告.md
```

Expected: section 3 exists, old terminology is absent, and all reported counts match the generated CSV files.

- [ ] **Step 5: Run tests and commit report content**

```bash
.venv/bin/python -m unittest tests.test_anomaly_report_integration tests.test_doppler_report_revision -v
git add generate_环形道_formal_motion_report.py tests/test_anomaly_report_integration.py tests/test_doppler_report_revision.py
git commit -m "Add anomaly data analysis report section"
```

### Task 8: 生成不覆盖旧版的最终 Word 报告

**Files:**
- Modify: `generate_环形道_formal_motion_report.py:59-66,1605-1660`
- Modify: `finalize_环形道_doppler_report.py:19-24,106-130`
- Modify: `tests/test_anomaly_report_integration.py`

- [ ] **Step 1: Add failing output and DOCX-structure tests**

```python
# append to tests/test_anomaly_report_integration.py
from zipfile import ZipFile
from docx import Document


class FinalAnomalyReportTests(unittest.TestCase):
    def test_final_report_name_is_new_and_under_reports(self):
        self.assertEqual(
            report.REPORT_DOCX,
            report.REPORT_ROOT / "环形道正式运动段电子地图匹配实验报告_异常数据分析修订版.docx",
        )

    def test_generated_docx_contains_anomaly_section_before_algorithm(self):
        document = Document(report.REPORT_DOCX)
        texts = [paragraph.text for paragraph in document.paragraphs]
        anomaly = texts.index("3. 异常数据分析")
        algorithm = texts.index("4. 方法与数学模型")
        self.assertLess(anomaly, algorithm)
        self.assertTrue(any("短时异常段" in text for text in texts))
        self.assertTrue(any("持续异常段" in text for text in texts))
```

- [ ] **Step 2: Run the output-name test and verify RED**

```bash
.venv/bin/python -m unittest tests.test_anomaly_report_integration.FinalAnomalyReportTests.test_final_report_name_is_new_and_under_reports -v
```

Expected: `REPORT_DOCX` still points to the old filename.

- [ ] **Step 3: Change final output names without overwriting old reports**

```python
REPORT_MD = REPORT_ROOT / "环形道正式运动段电子地图匹配实验报告_异常数据分析修订版.md"
REPORT_DOCX = REPORT_ROOT / "环形道正式运动段电子地图匹配实验报告_异常数据分析修订版.docx"
```

The generator already contains the corrected three-vehicle Doppler scope figure reference and Doppler formulas in the algorithm section; generate the new DOCX directly from the revised Markdown. Keep `finalize_环形道_doppler_report.py` as a legacy reproducibility helper, but change its `OUTPUT_DOCX` to a distinct `_legacy_finalize.docx` filename so it cannot overwrite the anomaly-analysis report.

- [ ] **Step 4: Generate the final DOCX and validate its package**

```bash
.venv/bin/python generate_环形道_formal_motion_report.py
unzip -t 'outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告_异常数据分析修订版.docx'
.venv/bin/python -m unittest tests.test_anomaly_report_integration.FinalAnomalyReportTests -v
```

Expected: ZIP integrity passes and both DOCX tests pass.

- [ ] **Step 5: Render and visually verify the document**

Use the installed documents workflow renderer if available. If LibreOffice remains unavailable, open the final report with Microsoft Word and export a temporary PDF outside the project. Inspect at minimum:

- the first Doppler scope figure;
- the complete anomaly analysis section;
- the RINEX continuity figure and passage table;
- the algorithm/Doppler formula section;
- the pure speed figures without anomaly bands;
- the diagnostic figures with `持续异常段` bands.

Expected: no clipped text, blank image frames, broken tables, duplicate sections or stale `重点核查段` labels.

- [ ] **Step 6: Commit final report generation changes**

```bash
git add generate_环形道_formal_motion_report.py finalize_环形道_doppler_report.py tests/test_anomaly_report_integration.py
git commit -m "Generate anomaly analysis revision report"
```

### Task 9: 全量验证和交付

**Files:**
- Verify all changed source, tests and generated report artifacts

- [ ] **Step 1: Run syntax and full unit-test checks**

```bash
.venv/bin/python -m py_compile \
  src/rtk_project/anomaly_analysis.py \
  generate_环形道_formal_motion_report.py \
  compute_环形道_doppler_velocity.py \
  update_环形道_speed_metric_figures.py \
  finalize_环形道_doppler_report.py
.venv/bin/python -m unittest discover -s tests -v
git diff --check
```

Expected: compilation succeeds, every test passes, and `git diff --check` prints nothing.

- [ ] **Step 2: Reconcile generated analytical outputs**

```bash
.venv/bin/python - <<'PY'
from pathlib import Path
import pandas as pd

root = Path("outputs/环形道/reports/anomaly_analysis")
detail = pd.read_csv(root / "环形道_正式运动段_全部异常段明细.csv")
summary = pd.read_csv(root / "环形道_正式运动段_异常段汇总.csv")
continuity = pd.read_csv(root / "环形道_正式运动段_异常段_RINEX与定位解连续性.csv")
passages = pd.read_csv(root / "环形道_遮挡候选坐标段_三车每圈通过诊断.csv")

assert len(continuity) == len(detail)
assert set(detail["异常类型"]) <= {"短时异常段", "持续异常段"}
assert summary["短时异常段数"].sum() + summary["持续异常段数"].sum() == len(detail)
assert len(passages) == 9
assert passages.groupby("对象").size().eq(3).all()
print(summary.to_string(index=False))
print(continuity["连续性结论"].value_counts().to_string())
PY
```

Expected: every anomaly has one continuity diagnosis; all segments belong to one of two categories; summary totals reconcile; nine coordinate-segment passages exist.

- [ ] **Step 3: Review the final diff against the approved design**

```bash
git diff HEAD~5 --stat
git diff HEAD~5 -- src/rtk_project/anomaly_analysis.py generate_环形道_formal_motion_report.py compute_环形道_doppler_velocity.py update_环形道_speed_metric_figures.py tests
```

Confirm every requirement in `docs/superpowers/specs/2026-08-03-anomaly-data-analysis-design.md` maps to code, a test, or a generated artifact. Confirm unrelated user changes are not reverted.

- [ ] **Step 4: Commit any verification-only fixes, then report output paths**

If verification required a correction, commit only the relevant files:

```bash
git add \
  src/rtk_project/anomaly_analysis.py \
  generate_环形道_formal_motion_report.py \
  compute_环形道_doppler_velocity.py \
  update_环形道_speed_metric_figures.py \
  finalize_环形道_doppler_report.py \
  tests/test_anomaly_analysis.py \
  tests/test_anomaly_report_integration.py \
  tests/test_doppler_report_revision.py
git commit -m "Fix anomaly report verification findings"
```

Final handoff must name the revised DOCX, anomaly-analysis CSV directory and three core PNGs under `outputs/环形道/reports` and report the final test count.
