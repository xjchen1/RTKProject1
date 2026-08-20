# Signed Track Error vs Official Mileage Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Generate two publication-ready three-panel PNG figures, four reproducible CSV summaries, and a cautious Markdown interpretation of signed cross-track error versus official mileage for all three vehicles.

**Architecture:** Put deterministic calculations and rendering in a focused reusable module, keep the root script as a thin project-specific entry point, and exercise all boundary rules with unit tests before running against formal data. The command validates signed CSVs against formal matched CSVs, derives the independent upper-half mileage range from the electronic map, computes complete 50 m bins and circular candidate intervals, writes artifacts, and then runs artifact-level checks.

**Tech Stack:** Python 3.9, pandas, NumPy, Matplotlib, pyproj, pytest, existing `rtk_project.map_validation` and `rtk_project.utm_map_matching` helpers.

## Global Constraints

- Use `official_station_m` as `S_match`; do not use time or unwrapped mileage as the chart x-axis.
- Preserve every formal-motion epoch and allow multi-lap points to overlap at the same mileage.
- Define signed error as left-positive/right-negative along increasing official mileage and verify `abs(signed_cross_track_m) ≈ distance_m`.
- Stop with file, row, and field details on signed/matched inconsistency; never silently repair formal inputs.
- Use complete 50 m bins from 0 to formal loop length, retaining empty vehicle-bin rows.
- Define `dominant_sign = 0` when `|median| <= 0.05 m`.
- Compute `Q75_bias` from every bin where all three vehicle counts are at least 5, before applying sign filters.
- Mark only constant-sign runs of at least two consecutive candidate bins; permit same-sign circular merging across 0/L.
- Derive the upper half from map UTM Northing independently, verify it rounds to 2280–6380 m, then use fixed `[2280, 6380] m` for display and region statistics.
- Use identical symmetric y-limits for the base and diagnostic figures: `ceil(1.05 * max_abs_signed)`.
- Treat Top 25%, 75% same-sign ratio, and ±5 m as exploratory/engineering rules, not significance tests or railway standards.
- Never claim that another track has been proved.
- Write outputs only under `outputs/环形道/revised_analysis/signed_cross_track/` and do not overwrite the three epoch-level signed CSVs.

---

## File Structure

- Create `src/rtk_project/signed_mileage_analysis.py`: pure validation, binning, candidate, upper-half, region-summary, plotting, and notes functions.
- Create `generate_signed_vertical_track_error_vs_official_mileage.py`: resolve formal project paths, call the module, and print an artifact summary.
- Create `tests/test_signed_mileage_analysis.py`: unit tests for numerical, circular, validation, and rendering rules.
- Create `tests/test_signed_mileage_analysis_pipeline.py`: run the command against the real formal inputs and validate all required artifacts.
- Generate seven required artifacts in `outputs/环形道/revised_analysis/signed_cross_track/`.

---

### Task 1: Formal input loading and fail-fast consistency checks

**Files:**
- Create: `src/rtk_project/signed_mileage_analysis.py`
- Test: `tests/test_signed_mileage_analysis.py`

**Interfaces:**
- Produces: `AnalysisInputs`, `InputConsistencyError`, `load_loop_length()`, `validate_vehicle_sources()`, and `load_analysis_inputs()`.
- Consumes: signed CSV paths, matched CSV paths, and revised-analysis `manifest.json`.

- [ ] **Step 1: Write validation tests**

```python
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from rtk_project.signed_mileage_analysis import (
    InputConsistencyError,
    load_loop_length,
    validate_vehicle_sources,
)


def _signed_frame():
    return pd.DataFrame({
        "time_gp_s": pd.to_datetime(["2026-04-16 07:11:31", "2026-04-16 07:11:32"]),
        "official_station_m": [0.0, 50.0],
        "distance_m": [2.0, 3.0],
        "signed_cross_track_m": [2.0, -3.0],
    })


def _matched_frame():
    return pd.DataFrame({
        "time": pd.to_datetime(["2026-04-16 07:11:31", "2026-04-16 07:11:32"]),
        "official_station_m": [0.0, 50.0],
        "distance_m": [2.0, 3.0],
    })


def test_validate_vehicle_sources_accepts_exact_formal_match():
    validate_vehicle_sources(
        _signed_frame(), _matched_frame(), "主站",
        Path("signed.csv"), Path("matched.csv"), 100.0,
    )


@pytest.mark.parametrize("field", ["time", "official_station_m", "distance_m"])
def test_validate_vehicle_sources_reports_file_row_and_field(field):
    matched = _matched_frame()
    if field == "time":
        matched.loc[1, "time"] += pd.Timedelta(seconds=1)
    else:
        matched.loc[1, field] += 0.2
    with pytest.raises(InputConsistencyError, match=rf"主站.*row 2.*{field}"):
        validate_vehicle_sources(
            _signed_frame(), matched, "主站",
            Path("signed.csv"), Path("matched.csv"), 100.0,
        )


def test_validate_vehicle_sources_rejects_signed_magnitude_mismatch():
    signed = _signed_frame()
    signed.loc[1, "signed_cross_track_m"] = -2.5
    with pytest.raises(InputConsistencyError, match=r"row 2.*signed_cross_track_m"):
        validate_vehicle_sources(
            signed, _matched_frame(), "主站",
            Path("signed.csv"), Path("matched.csv"), 100.0,
        )


def test_validate_vehicle_sources_rejects_duplicate_or_unsorted_time():
    signed = _signed_frame().iloc[::-1].reset_index(drop=True)
    matched = _matched_frame().iloc[::-1].reset_index(drop=True)
    with pytest.raises(InputConsistencyError, match="strictly increasing"):
        validate_vehicle_sources(
            signed, matched, "主站", Path("signed.csv"), Path("matched.csv"), 100.0,
        )
```

- [ ] **Step 2: Run the validation tests and confirm red state**

Run: `.venv/bin/pytest tests/test_signed_mileage_analysis.py -v`

Expected: collection fails because `rtk_project.signed_mileage_analysis` does not exist.

- [ ] **Step 3: Implement the formal input contract**

```python
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Mapping

import numpy as np
import pandas as pd

VEHICLES = ("主站", "从站1", "从站2")
FLOAT_ATOL = 1e-8


class InputConsistencyError(ValueError):
    pass


@dataclass(frozen=True)
class AnalysisInputs:
    frames: Mapping[str, pd.DataFrame]
    loop_length_m: float
    signed_paths: Mapping[str, Path]
    matched_paths: Mapping[str, Path]


def load_loop_length(manifest_path: Path) -> float:
    value = float(json.loads(manifest_path.read_text(encoding="utf-8"))["loop_length_m"])
    if not np.isfinite(value) or value <= 0:
        raise InputConsistencyError(f"invalid loop_length_m in {manifest_path}: {value}")
    return value


def _raise_mismatch(vehicle, signed_path, matched_path, row, field, left, right):
    raise InputConsistencyError(
        f"{vehicle}: {signed_path} vs {matched_path}, row {row + 1}, "
        f"field {field}: signed={left!r}, matched={right!r}"
    )


def validate_vehicle_sources(signed, matched, vehicle, signed_path, matched_path, loop_length_m):
    if len(signed) != len(matched):
        raise InputConsistencyError(
            f"{vehicle}: row count mismatch: {signed_path}={len(signed)}, {matched_path}={len(matched)}"
        )
    signed_time = pd.to_datetime(signed["time_gp_s"])
    matched_time = pd.to_datetime(matched["time"])
    if signed_time.duplicated().any() or not signed_time.is_monotonic_increasing:
        raise InputConsistencyError(f"{vehicle}: signed timestamps must be unique and strictly increasing")
    if matched_time.duplicated().any() or not matched_time.is_monotonic_increasing:
        raise InputConsistencyError(f"{vehicle}: matched timestamps must be unique and strictly increasing")
    for row in np.flatnonzero(signed_time.to_numpy() != matched_time.to_numpy()):
        _raise_mismatch(vehicle, signed_path, matched_path, row, "time", signed_time.iloc[row], matched_time.iloc[row])
    for field in ("official_station_m", "distance_m"):
        left = signed[field].to_numpy(float)
        right = matched[field].to_numpy(float)
        bad = np.flatnonzero(~np.isclose(left, right, rtol=0.0, atol=FLOAT_ATOL, equal_nan=False))
        if len(bad):
            row = int(bad[0])
            _raise_mismatch(vehicle, signed_path, matched_path, row, field, left[row], right[row])
    signed_value = signed["signed_cross_track_m"].to_numpy(float)
    distance = signed["distance_m"].to_numpy(float)
    bad = np.flatnonzero(~np.isclose(np.abs(signed_value), distance, rtol=0.0, atol=FLOAT_ATOL))
    if len(bad):
        row = int(bad[0])
        _raise_mismatch(vehicle, signed_path, matched_path, row, "signed_cross_track_m", signed_value[row], distance[row])
    station = signed["official_station_m"].to_numpy(float)
    bad = np.flatnonzero(~np.isfinite(station) | (station < 0.0) | (station > loop_length_m))
    if len(bad):
        row = int(bad[0])
        raise InputConsistencyError(
            f"{vehicle}: {signed_path}, row {row + 1}, field official_station_m outside [0, {loop_length_m}]"
        )
```

Complete `load_analysis_inputs(project_root)` with the exact project mappings:

```python
signed_root = project_root / "outputs/环形道/revised_analysis/signed_cross_track"
matched_root = project_root / "outputs/环形道/reports/utm_formal/map_validation"
manifest_path = project_root / "outputs/环形道/revised_analysis/manifest.json"
```

Read signed files with `time_gp_s`, matched files with `time`, validate each pair, and return signed frames without deduplication.

- [ ] **Step 4: Run validation tests**

Run: `.venv/bin/pytest tests/test_signed_mileage_analysis.py -v`

Expected: all Task 1 tests pass.

- [ ] **Step 5: Commit Task 1**

```bash
git add src/rtk_project/signed_mileage_analysis.py tests/test_signed_mileage_analysis.py
git commit -m "feat: validate signed mileage analysis inputs"
```

---

### Task 2: Complete 50 m bin statistics and cross-vehicle candidate bins

**Files:**
- Modify: `src/rtk_project/signed_mileage_analysis.py`
- Modify: `tests/test_signed_mileage_analysis.py`

**Interfaces:**
- Consumes: `AnalysisInputs.frames`, `AnalysisInputs.loop_length_m`.
- Produces: `build_bin_edges()`, `summarize_vehicle_bins()`, and `build_candidate_bins()` DataFrames.

- [ ] **Step 1: Add binning and sign tests**

```python
from rtk_project.signed_mileage_analysis import (
    build_bin_edges,
    build_candidate_bins,
    summarize_vehicle_bins,
)


def test_complete_bins_keep_empty_rows_and_close_last_bin():
    frames = {
        "主站": pd.DataFrame({"official_station_m": [0.0, 50.0, 100.0], "signed_cross_track_m": [0.0, 2.0, -3.0]}),
        "从站1": pd.DataFrame({"official_station_m": [0.0], "signed_cross_track_m": [1.0]}),
        "从站2": pd.DataFrame({"official_station_m": [100.0], "signed_cross_track_m": [-1.0]}),
    }
    edges = build_bin_edges(100.0, 50.0)
    result = summarize_vehicle_bins(frames, edges)
    assert len(result) == 6
    main = result[result.vehicle == "主站"].reset_index(drop=True)
    assert main["count"].tolist() == [1, 2]
    assert main.loc[1, "negative_ratio"] == 0.5
    empty = result[(result.vehicle == "从站1") & (result.mileage_bin_start == 50.0)].iloc[0]
    assert empty["count"] == 0 and pd.isna(empty["median"])


@pytest.mark.parametrize(
    "median,expected",
    [(0.051, 1), (0.05, 0), (0.0, 0), (-0.05, 0), (-0.051, -1)],
)
def test_dominant_sign_uses_closed_instability_band(median, expected):
    frames = {v: pd.DataFrame({"official_station_m": [1.0], "signed_cross_track_m": [median]}) for v in ("主站", "从站1", "从站2")}
    row = summarize_vehicle_bins(frames, build_bin_edges(50.0)).iloc[0]
    assert row["dominant_sign"] == expected


def test_q75_uses_all_count_valid_bins_before_sign_filtering():
    rows = []
    magnitudes = [1.0, 2.0, 3.0, 20.0]
    for bin_index, magnitude in enumerate(magnitudes):
        for vehicle_index, vehicle in enumerate(("主站", "从站1", "从站2")):
            sign = -1 if bin_index == 3 and vehicle_index == 2 else 1
            rows.append({
                "vehicle": vehicle,
                "mileage_bin_start": 50.0 * bin_index,
                "mileage_bin_end": 50.0 * (bin_index + 1),
                "count": 5,
                "median": sign * magnitude,
                "p25": sign * magnitude,
                "p75": sign * magnitude,
                "mean": sign * magnitude,
                "positive_ratio": 1.0 if sign > 0 else 0.0,
                "negative_ratio": 1.0 if sign < 0 else 0.0,
                "dominant_sign": sign,
                "dominant_sign_ratio": 1.0,
            })
    candidate = build_candidate_bins(pd.DataFrame(rows))
    assert candidate["Q75_bias"].nunique() == 1
    assert candidate["Q75_bias"].iloc[0] == pytest.approx(np.quantile(magnitudes, 0.75))
    assert not candidate.loc[candidate.mileage_bin_start == 150.0, "candidate_bin"].item()
```

- [ ] **Step 2: Run focused tests and confirm failure**

Run: `.venv/bin/pytest tests/test_signed_mileage_analysis.py -k 'bins or sign or q75' -v`

Expected: fails because binning functions are missing.

- [ ] **Step 3: Implement complete bins and candidate diagnostics**

Implement these exact signatures:

```python
def build_bin_edges(loop_length_m: float, bin_width_m: float = 50.0) -> np.ndarray:
    if not np.isfinite(loop_length_m) or loop_length_m <= 0.0 or bin_width_m <= 0.0:
        raise ValueError("loop length and bin width must be positive")
    starts = np.arange(0.0, loop_length_m, bin_width_m, dtype=float)
    return np.append(starts, float(loop_length_m))


def _dominant_sign(median: float) -> int:
    if not np.isfinite(median) or abs(median) <= 0.05:
        return 0
    return 1 if median > 0.0 else -1


def summarize_vehicle_bins(frames: Mapping[str, pd.DataFrame], edges: np.ndarray) -> pd.DataFrame:
    rows = []
    for vehicle in VEHICLES:
        frame = frames[vehicle]
        station = frame["official_station_m"].to_numpy(float)
        signed = frame["signed_cross_track_m"].to_numpy(float)
        bin_index = np.searchsorted(edges, station, side="right") - 1
        bin_index = np.clip(bin_index, 0, len(edges) - 2)
        for index in range(len(edges) - 1):
            values = signed[bin_index == index]
            count = int(len(values))
            median = float(np.median(values)) if count else np.nan
            sign = _dominant_sign(median)
            positive_ratio = float(np.mean(values > 0.0)) if count else np.nan
            negative_ratio = float(np.mean(values < 0.0)) if count else np.nan
            rows.append({
                "vehicle": vehicle,
                "mileage_bin_start": float(edges[index]),
                "mileage_bin_end": float(edges[index + 1]),
                "count": count,
                "median": median,
                "p25": float(np.quantile(values, 0.25)) if count else np.nan,
                "p75": float(np.quantile(values, 0.75)) if count else np.nan,
                "mean": float(np.mean(values)) if count else np.nan,
                "positive_ratio": positive_ratio,
                "negative_ratio": negative_ratio,
                "dominant_sign": sign if count else np.nan,
                "dominant_sign_ratio": (
                    positive_ratio if sign == 1 else negative_ratio if sign == -1 else np.nan
                ),
            })
    return pd.DataFrame(rows)


def build_candidate_bins(
    binned: pd.DataFrame, min_count: int = 5, sign_ratio: float = 0.75
) -> pd.DataFrame:
    aliases = {"主站": "base", "从站1": "rover1", "从站2": "rover2"}
    rows = []
    for start, group in binned.groupby("mileage_bin_start", sort=True):
        by_vehicle = group.set_index("vehicle")
        row = {
            "mileage_bin_start": float(start),
            "mileage_bin_end": float(group["mileage_bin_end"].iloc[0]),
        }
        medians = []
        signs = []
        for vehicle, alias in aliases.items():
            source = by_vehicle.loc[vehicle]
            row[f"{alias}_count"] = int(source["count"])
            row[f"{alias}_median"] = float(source["median"])
            medians.append(float(source["median"]))
            signs.append(int(source["dominant_sign"]) if pd.notna(source["dominant_sign"]) else 0)
        common_sign = signs[0] if signs[0] != 0 and signs.count(signs[0]) == 3 else 0
        row["common_sign"] = common_sign
        for vehicle, alias in aliases.items():
            source = by_vehicle.loc[vehicle]
            row[f"{alias}_same_sign_ratio"] = (
                float(source["dominant_sign_ratio"]) if common_sign else np.nan
            )
        row["cross_vehicle_typical_bias"] = float(np.median(np.abs(medians)))
        rows.append(row)
    result = pd.DataFrame(rows)
    count_columns = ["base_count", "rover1_count", "rover2_count"]
    ratio_columns = [
        "base_same_sign_ratio", "rover1_same_sign_ratio", "rover2_same_sign_ratio"
    ]
    valid = result[count_columns].ge(min_count).all(axis=1)
    q75 = float(result.loc[valid, "cross_vehicle_typical_bias"].quantile(0.75))
    result["Q75_bias"] = q75
    result["candidate_bin"] = (
        valid
        & result["common_sign"].ne(0)
        & result[ratio_columns].ge(sign_ratio).all(axis=1)
        & result["cross_vehicle_typical_bias"].ge(q75)
    )
    return result
```

Use `np.searchsorted(edges, station, side="right") - 1`, clip the exact loop endpoint to the last bin, and calculate positive and negative ratios independently. Use `np.quantile(valid_typical_bias, 0.75)` once, before sign filtering. Name candidate columns exactly as specified, mapping 主站→`base`, 从站1→`rover1`, 从站2→`rover2`.

- [ ] **Step 4: Run Task 2 tests**

Run: `.venv/bin/pytest tests/test_signed_mileage_analysis.py -v`

Expected: all tests through Task 2 pass.

- [ ] **Step 5: Commit Task 2**

```bash
git add src/rtk_project/signed_mileage_analysis.py tests/test_signed_mileage_analysis.py
git commit -m "feat: compute signed error mileage bins"
```

---

### Task 3: Circular candidate intervals and independent upper-half summaries

**Files:**
- Modify: `src/rtk_project/signed_mileage_analysis.py`
- Modify: `tests/test_signed_mileage_analysis.py`

**Interfaces:**
- Consumes: candidate-bin DataFrame, `UtmTrack`, formal signed frames, loop length.
- Produces: `merge_candidate_intervals()`, `derive_upper_half_station_range()`, and `summarize_regions()`.

- [ ] **Step 1: Add candidate continuity tests**

```python
from rtk_project.signed_mileage_analysis import merge_candidate_intervals


def _candidate_rows(flags, signs, loop_length=200.0):
    rows = []
    for i, (flag, sign) in enumerate(zip(flags, signs)):
        rows.append({
            "mileage_bin_start": i * 50.0,
            "mileage_bin_end": min((i + 1) * 50.0, loop_length),
            "candidate_bin": flag,
            "common_sign": sign if flag else 0,
            "cross_vehicle_typical_bias": 2.0 + i,
        })
    return pd.DataFrame(rows)


def test_candidate_intervals_require_two_bins_without_expansion():
    result = merge_candidate_intervals(
        _candidate_rows([False, True, True, False], [0, 1, 1, 0]),
        200.0, (50.0, 150.0),
    )
    assert result[["start_mileage", "end_mileage", "number_of_bins"]].to_dict("records") == [
        {"start_mileage": 50.0, "end_mileage": 150.0, "number_of_bins": 2}
    ]


def test_candidate_intervals_merge_same_sign_across_loop_origin():
    result = merge_candidate_intervals(
        _candidate_rows([True, False, False, True], [1, 0, 0, 1]),
        200.0, (50.0, 150.0),
    )
    row = result.iloc[0]
    assert row["start_mileage"] == 150.0
    assert row["end_mileage"] == 50.0
    assert row["number_of_bins"] == 2
    assert bool(row["crosses_loop_origin"])


def test_candidate_intervals_do_not_merge_opposite_signs_across_origin():
    result = merge_candidate_intervals(
        _candidate_rows([True, False, False, True], [1, 0, 0, -1]),
        200.0, (50.0, 150.0),
    )
    assert result.empty
```

- [ ] **Step 2: Add upper-half and region-summary tests**

Construct a small `UtmTrack` whose Northing crosses its midrange twice and assert the crossing stations are interpolated, not snapped to vertices. Add a region test containing positive, negative, and zero errors and assert `positive_ratio` and `negative_ratio` are independently calculated and do not sum to one when zeros exist.

```python
from rtk_project.utm_map_matching import UtmTrack


def test_upper_half_crossings_are_interpolated_from_map_northing():
    track = UtmTrack(
        epsg=32650,
        lon=np.array([0.0, 1.0, 2.0, 3.0]),
        lat=np.array([0.0, 1.0, 1.0, 0.0]),
        easting_m=np.array([0.0, 1.0, 2.0, 3.0]),
        northing_m=np.array([0.0, 2.0, 2.0, 0.0]),
        station_m=np.array([0.0, 100.0, 200.0, 300.0]),
        segment_piece=np.array(["a", "a", "a"], dtype=object),
    )
    assert derive_upper_half_station_range(track, expected_rounded=None) == pytest.approx((50.0, 250.0))


def test_region_summary_keeps_zero_share_outside_positive_and_negative():
    frames = {"主站": pd.DataFrame({
        "official_station_m": [10.0, 20.0, 30.0],
        "signed_cross_track_m": [2.0, -1.0, 0.0],
    })}
    result = summarize_regions(frames, 100.0, (0.0, 50.0))
    row = result[(result.vehicle == "主站") & (result.region == "上半环")].iloc[0]
    assert row["positive_ratio"] == pytest.approx(1 / 3)
    assert row["negative_ratio"] == pytest.approx(1 / 3)
```

- [ ] **Step 3: Run Task 3 tests and confirm failure**

Run: `.venv/bin/pytest tests/test_signed_mileage_analysis.py -k 'candidate_intervals or upper_half or region' -v`

Expected: fails because interval and region functions are missing.

- [ ] **Step 4: Implement intervals, upper-half derivation, and region summaries**

Implement:

```python
def _linear_overlap(start: float, end: float, region: tuple[float, float]) -> float:
    return max(0.0, min(end, region[1]) - max(start, region[0]))


def merge_candidate_intervals(candidate_bins, loop_length_m, upper_half):
    runs = []
    current = []
    current_sign = 0
    for index, row in candidate_bins.reset_index(drop=True).iterrows():
        flag = bool(row["candidate_bin"])
        sign = int(row["common_sign"])
        if flag and (not current or sign == current_sign):
            current.append(index)
            current_sign = sign
        else:
            if current:
                runs.append(current)
            current = [index] if flag else []
            current_sign = sign if flag else 0
    if current:
        runs.append(current)
    last_index = len(candidate_bins) - 1
    if (
        len(runs) >= 2
        and runs[0][0] == 0
        and runs[-1][-1] == last_index
        and int(candidate_bins.iloc[runs[0][0]]["common_sign"])
        == int(candidate_bins.iloc[runs[-1][0]]["common_sign"])
    ):
        circular = runs[-1] + runs[0]
        runs = [circular] + runs[1:-1]
    rows = []
    for run in runs:
        if len(run) < 2:
            continue
        selected = candidate_bins.iloc[run]
        crosses = any(np.diff(run) < 0)
        start = float(selected.iloc[0]["mileage_bin_start"])
        end = float(selected.iloc[-1]["mileage_bin_end"])
        pieces = [(start, loop_length_m), (0.0, end)] if crosses else [(start, end)]
        length = sum(piece_end - piece_start for piece_start, piece_end in pieces)
        overlap = sum(_linear_overlap(piece_start, piece_end, upper_half) for piece_start, piece_end in pieces)
        rows.append({
            "interval_id": f"C{len(rows) + 1:02d}",
            "start_mileage": start,
            "end_mileage": end,
            "number_of_bins": len(run),
            "common_sign": int(selected["common_sign"].iloc[0]),
            "median_typical_bias": float(selected["cross_vehicle_typical_bias"].median()),
            "max_typical_bias": float(selected["cross_vehicle_typical_bias"].max()),
            "crosses_loop_origin": crosses,
            "overlap_upper_half_m": overlap,
            "overlap_upper_half_ratio": overlap / length,
        })
    return pd.DataFrame(rows, columns=[
        "interval_id", "start_mileage", "end_mileage", "number_of_bins",
        "common_sign", "median_typical_bias", "max_typical_bias",
        "crosses_loop_origin", "overlap_upper_half_m", "overlap_upper_half_ratio",
    ])


def derive_upper_half_station_range(track, expected_rounded=(2280.0, 6380.0)):
    midline = (float(track.northing_m.min()) + float(track.northing_m.max())) / 2.0
    entries, exits = [], []
    for index in range(len(track.station_m) - 1):
        n0, n1 = float(track.northing_m[index]), float(track.northing_m[index + 1])
        if n0 < midline <= n1 or n0 >= midline > n1:
            fraction = (midline - n0) / (n1 - n0)
            station = float(track.station_m[index] + fraction * (track.station_m[index + 1] - track.station_m[index]))
            (entries if n0 < midline <= n1 else exits).append(station)
    if len(entries) != 1 or len(exits) != 1 or entries[0] >= exits[0]:
        raise InputConsistencyError(
            f"expected one non-circular upper-half interval, got entries={entries}, exits={exits}"
        )
    derived = (entries[0], exits[0])
    if expected_rounded is not None:
        rounded = tuple(float(round(value / 10.0) * 10.0) for value in derived)
        if rounded != expected_rounded:
            raise InputConsistencyError(
                f"derived upper half {derived} rounds to {rounded}, expected {expected_rounded}"
            )
        return expected_rounded
    return derived


def summarize_regions(frames, loop_length_m, upper_half=(2280.0, 6380.0)) -> pd.DataFrame:
    rows = []
    for vehicle, frame in frames.items():
        station = frame["official_station_m"].to_numpy(float)
        upper_mask = (station >= upper_half[0]) & (station <= upper_half[1])
        for region, mask in (("上半环", upper_mask), ("其余环段", ~upper_mask)):
            values = frame.loc[mask, "signed_cross_track_m"].to_numpy(float)
            median = float(np.median(values))
            sign = _dominant_sign(median)
            positive_ratio = float(np.mean(values > 0.0))
            negative_ratio = float(np.mean(values < 0.0))
            rows.append({
                "vehicle": vehicle, "region": region, "N": int(len(values)),
                "signed_mean": float(np.mean(values)), "signed_median": median,
                "positive_ratio": positive_ratio, "negative_ratio": negative_ratio,
                "dominant_sign": sign,
                "dominant_sign_ratio": positive_ratio if sign == 1 else negative_ratio if sign == -1 else np.nan,
                "abs_gt_5m_count": int(np.sum(np.abs(values) > 5.0)),
                "abs_gt_5m_ratio": float(np.mean(np.abs(values) > 5.0)),
                "abs_signed_median": float(np.median(np.abs(values))),
                "abs_signed_p95": float(np.quantile(np.abs(values), 0.95)),
            })
    return pd.DataFrame(rows)
```

Break linear runs when either `candidate_bin` is false or `common_sign` changes. Before enforcing the two-bin minimum, combine first and last runs only when both touch the closed-loop boundary and share the same sign. For circular intervals, store the high-mileage start and low-mileage end and calculate overlap using two linear pieces. Derive Northing midline as `(min_northing + max_northing) / 2`, linearly interpolate crossing station on each map segment, require one continuous upper run, and require derived endpoints to round to `2280` and `6380` at 10 m resolution before returning fixed `(2280.0, 6380.0)`.

- [ ] **Step 5: Run Task 3 tests**

Run: `.venv/bin/pytest tests/test_signed_mileage_analysis.py -v`

Expected: all unit tests pass.

- [ ] **Step 6: Commit Task 3**

```bash
git add src/rtk_project/signed_mileage_analysis.py tests/test_signed_mileage_analysis.py
git commit -m "feat: detect circular spatial bias intervals"
```

---

### Task 4: Shared plotting function and evidence-backed notes

**Files:**
- Modify: `src/rtk_project/signed_mileage_analysis.py`
- Modify: `tests/test_signed_mileage_analysis.py`

**Interfaces:**
- Consumes: formal frames, binned rows, candidate intervals, region summary, loop length, upper-half range.
- Produces: `symmetric_y_limit()`, `plot_signed_error_mileage()`, `build_analysis_notes()`, and the private formatter `render_notes_sections()` used only by `build_analysis_notes()`.

- [ ] **Step 1: Add scale and rendering tests**

```python
from PIL import Image

from rtk_project.signed_mileage_analysis import symmetric_y_limit


def test_symmetric_y_limit_uses_five_percent_padding_and_integer_ceiling():
    assert symmetric_y_limit({"主站": pd.DataFrame({"signed_cross_track_m": [-9.0, 20.21]})}) == 22.0
```

Create a three-vehicle fixture with two bins, render base and diagnostic PNGs into `tmp_path`, and assert both images exist, have identical pixel dimensions, exceed 1500 px width, and contain non-white pixels. The diagnostic call passes one candidate interval; the base call passes `show_candidates=False`.

- [ ] **Step 2: Run plotting tests and confirm failure**

Run: `.venv/bin/pytest tests/test_signed_mileage_analysis.py -k 'symmetric_y or render' -v`

Expected: fails because plotting functions are missing.

- [ ] **Step 3: Implement the shared renderer**

Add these imports with the existing Matplotlib import:

```python
from matplotlib import font_manager
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
import matplotlib.pyplot as plt
```

```python
def symmetric_y_limit(frames):
    max_abs = max(float(frame["signed_cross_track_m"].abs().max()) for frame in frames.values())
    return float(np.ceil(1.05 * max_abs))


def plot_signed_error_mileage(
    frames, binned, intervals, loop_length_m, upper_half, output_path,
    *, show_candidates: bool, y_limit_m: float,
) -> None:
    available_fonts = {font.name for font in font_manager.fontManager.ttflist}
    font_name = next(
        name for name in ("PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans CJK SC", "SimHei")
        if name in available_fonts
    )
    plt.rcParams.update({"font.family": font_name, "axes.unicode_minus": False})
    fig, axes = plt.subplots(3, 1, figsize=(14, 12), sharex=True, sharey=True)
    for ax, vehicle in zip(axes, VEHICLES):
        source = frames[vehicle]
        stats = binned[(binned["vehicle"] == vehicle) & binned["count"].gt(0)]
        centers = (stats["mileage_bin_start"] + stats["mileage_bin_end"]) / 2.0
        ax.axvspan(upper_half[0], upper_half[1], color="#D9DDE3", alpha=0.32, zorder=0)
        if show_candidates:
            for row in intervals.itertuples():
                pieces = (
                    [(row.start_mileage, loop_length_m), (0.0, row.end_mileage)]
                    if row.crosses_loop_origin else [(row.start_mileage, row.end_mileage)]
                )
                for start, end in pieces:
                    ax.axvspan(start, end, color="#F4D58D", alpha=0.28, zorder=1)
        ax.scatter(
            source["official_station_m"], source["signed_cross_track_m"],
            s=10, alpha=0.25, color="#2F6B9A", edgecolors="none", zorder=2,
        )
        ax.fill_between(centers, stats["p25"], stats["p75"], color="#79A9D1", alpha=0.22, zorder=3)
        ax.plot(centers, stats["median"], color="#174A73", linewidth=1.8, zorder=4)
        ax.axhline(0.0, color="#343A40", linewidth=1.0, zorder=5)
        ax.axhline(5.0, color="#6C757D", linewidth=1.0, linestyle="--", zorder=5)
        ax.axhline(-5.0, color="#6C757D", linewidth=1.0, linestyle="--", zorder=5)
        ax.set_title(vehicle, loc="left", fontsize=13)
        ax.set_ylabel("有符号垂直轨道方向误差 / m")
        ax.set_xlim(0.0, loop_length_m)
        ax.set_ylim(-y_limit_m, y_limit_m)
        ax.grid(axis="both", color="#D9DEE5", linewidth=0.6, alpha=0.65)
    axes[-1].set_xlabel(r"正式累计里程 $S_{match}$ / m")
    fig.suptitle("有符号垂直轨道方向误差—正式累计里程", fontsize=17, y=0.985)
    fig.text(
        0.5, 0.012,
        "正值：相对正式累计里程递增方向位于轨道中心线左侧；负值：位于右侧。±5 m 为当前工程筛查阈值。",
        ha="center", fontsize=10, color="#343A40",
    )
    handles = [
        Line2D([], [], marker="o", linestyle="none", color="#2F6B9A", alpha=0.45, label="逐历元"),
        Line2D([], [], color="#174A73", linewidth=1.8, label="50 m 中位数"),
        Patch(facecolor="#79A9D1", alpha=0.22, label="P25–P75"),
        Line2D([], [], color="#343A40", linewidth=1.0, label="0 m"),
        Line2D([], [], color="#6C757D", linewidth=1.0, linestyle="--", label="±5 m 工程筛查阈值"),
        Patch(facecolor="#D9DDE3", alpha=0.32, label="几何上半环（2280–6380 m）"),
    ]
    if show_candidates:
        handles.append(Patch(facecolor="#F4D58D", alpha=0.28, label="空间集中偏置候选区间"))
    fig.legend(handles=handles, loc="upper center", bbox_to_anchor=(0.5, 0.955), ncol=4, frameon=False)
    fig.tight_layout(rect=(0.04, 0.04, 0.99, 0.96))
    fig.savefig(output_path, dpi=220, bbox_inches="tight", facecolor="white")
    plt.close(fig)
```

Use `figsize=(14, 12)`, `dpi=220`, `sharex=True`, `sharey=True`, a local CJK font selected from `PingFang SC`, `Hiragino Sans GB`, `Microsoft YaHei`, `Noto Sans CJK SC`, or `SimHei`, and explicit blue colors. Shade the upper half with light gray on both plots. Shade candidate intervals with pale gold only when `show_candidates=True`; draw circular intervals as `[start, L]` and `[0, end]`. Use scatter alpha about 0.25, a 1.8 pt median line, IQR alpha about 0.22, a charcoal zero line, and gray dashed ±5 m lines. Apply exactly `(-y_limit_m, y_limit_m)` to every panel and save with `bbox_inches="tight"`.

- [ ] **Step 4: Implement Markdown notes from computed tables**

Implement this exact interface:

```python
def build_analysis_notes(
    inputs: AnalysisInputs,
    binned: pd.DataFrame,
    candidate_bins: pd.DataFrame,
    intervals: pd.DataFrame,
    region_summary: pd.DataFrame,
    derived_upper_half: tuple[float, float],
    fixed_upper_half: tuple[float, float],
    y_limit_m: float,
) -> str:
    sections = [
        "# 有符号垂直轨道方向误差—正式累计里程分析说明",
        "## 1. 数据与方法",
        "## 2. 全环同侧偏置",
        "## 3. 空间集中偏置候选区间",
        "## 4. 上半环与其余环段比较",
        "## 5. 对局部轨道结构假设的解释",
        "## 6. 统计解释限制",
    ]
    text = render_notes_sections(
        sections, inputs, binned, candidate_bins, intervals, region_summary,
        derived_upper_half, fixed_upper_half, y_limit_m,
    )
    forbidden = ("证明存在第二条轨道", "确定有另一条轨道", "异常由第二条轨道导致")
    if any(phrase in text for phrase in forbidden):
        raise AssertionError("notes contain prohibited causal wording")
    return text
```

`render_notes_sections()` must format tables without adding a new dependency, list the three epoch counts and source filenames, report per-vehicle whole-loop mean/median/positive/negative ratios, list local opposite-sign bins, give Q75 and every retained interval, summarize each interval's minimum per-vehicle same-sign ratio from `candidate_bins`, and compare all six upper/other rows. It must include the derived map crossings before the fixed `2280–6380 m` range, state the identical symmetric y-limit, include every statistical limitation and alternative explanation in the approved design, and use only “提示”“支持进一步检查”“相容”“值得核查” language for the track-structure hypothesis.

Define its exact signature as:

```python
def render_notes_sections(
    section_titles: list[str],
    inputs: AnalysisInputs,
    binned: pd.DataFrame,
    candidate_bins: pd.DataFrame,
    intervals: pd.DataFrame,
    region_summary: pd.DataFrame,
    derived_upper_half: tuple[float, float],
    fixed_upper_half: tuple[float, float],
    y_limit_m: float,
) -> str:
```

The implementation returns one newline-terminated Markdown string and uses a small local row formatter (`"| " + " | ".join(cells) + " |"`) so it does not depend on `tabulate`.

- [ ] **Step 5: Run Task 4 tests**

Run: `.venv/bin/pytest tests/test_signed_mileage_analysis.py -v`

Expected: all unit tests pass and temporary figures open successfully with Pillow.

- [ ] **Step 6: Commit Task 4**

```bash
git add src/rtk_project/signed_mileage_analysis.py tests/test_signed_mileage_analysis.py
git commit -m "feat: render signed mileage diagnostics"
```

---

### Task 5: Project command, real-data artifacts, and end-to-end verification

**Files:**
- Create: `generate_signed_vertical_track_error_vs_official_mileage.py`
- Create: `tests/test_signed_mileage_analysis_pipeline.py`
- Generate: `outputs/环形道/revised_analysis/signed_cross_track/signed_vertical_track_error_vs_official_mileage.png`
- Generate: `outputs/环形道/revised_analysis/signed_cross_track/signed_vertical_track_error_vs_official_mileage_diagnostic.png`
- Generate: `outputs/环形道/revised_analysis/signed_cross_track/signed_vertical_track_error_binned_50m.csv`
- Generate: `outputs/环形道/revised_analysis/signed_cross_track/cross_vehicle_candidate_bins_50m.csv`
- Generate: `outputs/环形道/revised_analysis/signed_cross_track/spatial_bias_candidate_intervals.csv`
- Generate: `outputs/环形道/revised_analysis/signed_cross_track/upper_half_vs_other_summary.csv`
- Generate: `outputs/环形道/revised_analysis/signed_cross_track/signed_vertical_track_error_vs_official_mileage_notes.md`

**Interfaces:**
- Consumes: all module functions from Tasks 1–4 and existing map helpers.
- Produces: a `main(project_root: Path = ROOT) -> dict[str, Path]` entry point and the seven requested artifacts.

- [ ] **Step 1: Write the end-to-end test**

```python
from pathlib import Path

import pandas as pd
import pytest

from generate_signed_vertical_track_error_vs_official_mileage import main


def test_formal_signed_mileage_pipeline_generates_required_artifacts():
    root = Path(__file__).resolve().parents[1]
    artifacts = main(root)
    assert set(artifacts) == {
        "base_figure", "diagnostic_figure", "binned", "candidate_bins",
        "candidate_intervals", "region_summary", "notes",
    }
    assert all(path.exists() and path.stat().st_size > 0 for path in artifacts.values())
    binned = pd.read_csv(artifacts["binned"], encoding="utf-8-sig")
    assert binned.groupby("vehicle")["count"].sum().to_dict() == {
        "主站": 1932, "从站1": 1832, "从站2": 1797,
    }
    assert len(binned) == 3 * 168
    assert (binned.groupby("mileage_bin_start")["vehicle"].nunique() == 3).all()
    candidate = pd.read_csv(artifacts["candidate_bins"], encoding="utf-8-sig")
    valid = (candidate[["base_count", "rover1_count", "rover2_count"]] >= 5).all(axis=1)
    expected_q75 = candidate.loc[valid, "cross_vehicle_typical_bias"].quantile(0.75)
    assert candidate["Q75_bias"].dropna().nunique() == 1
    assert candidate["Q75_bias"].dropna().iloc[0] == pytest.approx(expected_q75)
```

Also verify the interval CSV has no run shorter than two bins, every listed interval maps only to `candidate_bin=True` bins, circular flags match `start_mileage > end_mileage`, and the notes contain `2280–6380 m`, `Top 25%`, `不是统计显著性检验`, and `不能证明`.

- [ ] **Step 2: Run the end-to-end test and confirm failure**

Run: `.venv/bin/pytest tests/test_signed_mileage_analysis_pipeline.py -v`

Expected: import fails because the command does not exist.

- [ ] **Step 3: Implement the thin project command**

The command must:

1. call `load_analysis_inputs(root)`;
2. rebuild the fixed UTM track from the two approved map pieces;
3. derive and verify the upper half;
4. build bins, candidate-bin diagnostics, circular intervals, and region summaries;
5. write all four CSVs with `utf-8-sig` and stable column order;
6. compute one symmetric y-limit and call the same renderer twice;
7. write Markdown notes from the saved calculation tables;
8. return the seven paths and print a concise summary when run as `__main__`.

- [ ] **Step 4: Run unit and end-to-end tests**

Run: `.venv/bin/pytest tests/test_signed_mileage_analysis.py tests/test_signed_mileage_analysis_pipeline.py -v`

Expected: all tests pass.

- [ ] **Step 5: Run the command on formal data**

Run: `.venv/bin/python generate_signed_vertical_track_error_vs_official_mileage.py`

Expected: exits 0, reports loop length, Q75, candidate intervals, and all seven output paths.

- [ ] **Step 6: Independently recompute artifact invariants**

Run a separate read-only verification script that reloads the signed epoch files and saved CSVs, then checks:

- per-vehicle binned counts equal source row counts;
- saved median/P25/P75/mean/positive/negative ratios match independent pandas groupby calculations;
- Q75 comes from all count-valid bins;
- every interval consists only of at least two consecutive candidate bins of constant sign;
- circular intervals are handled as two plotted mileage pieces;
- region counts sum to each vehicle source count;
- base and diagnostic images have identical dimensions;
- both images use the same symmetric y-limit recorded in notes.

Expected: print one `PASS` line per invariant and exit 0.

- [ ] **Step 7: Inspect both final PNG files visually**

Open both PNGs with `view_image` at original detail. Confirm Chinese glyphs, three panel titles, complete 0–L x-range, symmetric common y-range, y=0 and ±5 m lines, independent gray upper-half shading, diagnostic-only pale candidate shading, legends, footnote, and absence of clipping. If any check fails, adjust only the shared renderer and rerun Steps 4–7.

- [ ] **Step 8: Run the project regression suite relevant to touched modules**

Run: `.venv/bin/pytest tests/test_signed_mileage_analysis.py tests/test_signed_mileage_analysis_pipeline.py tests/test_revised_analysis.py tests/test_utm_map_matching.py -v`

Expected: all selected tests pass with zero failures.

- [ ] **Step 9: Commit implementation and reproducibility artifacts**

```bash
git add generate_signed_vertical_track_error_vs_official_mileage.py \
  src/rtk_project/signed_mileage_analysis.py \
  tests/test_signed_mileage_analysis.py \
  tests/test_signed_mileage_analysis_pipeline.py
git commit -m "feat: analyze signed track error by official mileage"
```

Generated outputs may be ignored by repository rules; verify their absolute paths and sizes in the final handoff even when they are not committed.
