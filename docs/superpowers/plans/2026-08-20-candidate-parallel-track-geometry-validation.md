# Candidate Parallel Track Geometry Validation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (inline execution is selected for this task). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a reproducible C05/C06/control geometry audit that tests whether stable three-vehicle signed cross-track offsets are compatible with an unexpressed parallel track, without claiming a second track has been proven.

**Architecture:** Reuse the formal `UtmTrack`, matched trajectories, signed cross-track epochs, and heading epochs produced by the preceding validation. Add a focused analysis module that (1) searches every non-formal map polyline for continuous local proximity, (2) summarizes candidate/control regions per vehicle, and (3) writes CSV, PNG, and cautious Markdown outputs under a new validation directory. Formal signed results remain read-only; an independent map line is accepted only when it is spatially close and continuous across a target region, otherwise it is reported as absent direct evidence.

**Tech Stack:** Python, pandas, NumPy, Matplotlib, pyproj, pytest, existing `rtk_project` map and heading utilities.

## Global Constraints

- All mileage axes and region filters use formal `official_station_m` / `S_match`, never time or expanded mileage.
- C05 is `[4550, 5400] m`; C06 is `[5850, 5950] m`; controls are explicitly documented non-candidate ranges.
- Use real UTM coordinates with equal aspect for geometry figures.
- Candidate evidence values are only `strong`, `moderate`, `weak`, or `none`; wording must remain compatible with / supports / suggests, never proves a second track.
- Do not modify formal signed or matched CSV files.
- If no continuous independent centerline is found, omit the optional comparison figure and state why.

---

### Task 1: Define testable region and independent-line search behavior

**Files:**
- Create: `tests/test_candidate_parallel_track_analysis.py`
- Modify: none

**Interfaces:**
- Tests will import `REGIONS`, `classify_second_track_evidence`, `summarize_region_metrics`, and `search_independent_map_lines` from the new module.

- [ ] **Step 1: Write failing tests**

```python
def test_regions_include_two_candidates_and_explicit_controls():
    assert REGIONS["C05"] == (4550.0, 5400.0)
    assert REGIONS["C06"] == (5850.0, 5950.0)
    assert "control_c05" in REGIONS and "control_c06" in REGIONS


def test_stable_parallel_metrics_without_direct_line_are_moderate():
    row = classify_second_track_evidence(
        stable_bias=True, parallel_score=0.90, independent_line=False,
        distance_reduction=False, is_control=False,
    )
    assert row == "moderate"


def test_line_search_requires_continuous_proximity_not_one_endpoint():
    formal = np.array([[0.0, 0.0], [100.0, 0.0]])
    candidate = np.array([[0.0, 3.0], [5.0, 3.0], [100.0, 30.0]])
    result = search_independent_map_lines(formal, {"candidate.txt": candidate}, max_distance_m=10.0)
    assert not result.loc[result["source_file"] == "candidate.txt", "continuous_candidate"].item()
```

- [ ] **Step 2: Run the focused tests to verify the expected import/behavior failures**

Run: `PYTHONPATH=src pytest -q tests/test_candidate_parallel_track_analysis.py`

Expected: FAIL because `candidate_parallel_track_analysis` and its public interfaces do not yet exist.

---

### Task 2: Implement region summaries and map-line search

**Files:**
- Create: `src/rtk_project/candidate_parallel_track_analysis.py`
- Test: `tests/test_candidate_parallel_track_analysis.py`

**Interfaces:**
- `REGIONS: dict[str, tuple[float, float]]`
- `summarize_region_metrics(frame, region_name, start, end) -> dict`
- `classify_second_track_evidence(stable_bias, parallel_score, independent_line, distance_reduction, is_control) -> str`
- `search_independent_map_lines(formal_xy, other_lines, max_distance_m=15.0, min_contiguous_fraction=0.60) -> pandas.DataFrame`
- `build_candidate_analysis(...) -> tuple[pandas.DataFrame, pandas.DataFrame, dict[str, Path]]`

- [ ] **Step 1: Implement the smallest metric helpers required by the failing tests**

Implement inclusive station filtering, finite-value statistics (`N`, signed median/mean/std/P25/P75, absolute P95, heading median/P95), and evidence classification. Define “parallel score” as the valid-epoch fraction with `abs_delta_heading_deg < 10°`; define stable bias as median signed d⊥ positive and absolute median in `[2, 5] m` for candidate regions. Controls never receive stronger than `none` unless explicitly requested by the caller.

- [ ] **Step 2: Implement continuous independent-line search**

For every non-formal polyline, project its vertices and segment midpoints to the formal region segments in UTM. Report minimum/median distance, number and fraction of vertices within 5/10/15 m, nearest formal mileage, and `continuous_candidate`. Require at least two close samples and a contiguous close run covering at least 60% of the polyline samples that fall in the target region; a single endpoint near a candidate is not sufficient.

- [ ] **Step 3: Run the focused tests and refactor only after green**

Run: `PYTHONPATH=src pytest -q tests/test_candidate_parallel_track_analysis.py`

Expected: PASS. Preserve public column names and add regression assertions for zero/one-valid-epoch summaries.

---

### Task 3: Add pipeline, figures, CSVs, and notes

**Files:**
- Create: `generate_candidate_parallel_track_validation.py`
- Modify: `src/rtk_project/candidate_parallel_track_analysis.py`
- Test: `tests/test_candidate_parallel_track_pipeline.py`

**Interfaces:**
- Script entry point: `main(project_root: Path = ROOT) -> dict[str, Path]`.
- Output directory: `outputs/环形道/revised_analysis/candidate_parallel_track_validation/`.

- [ ] **Step 1: Write failing pipeline tests**

Assert the pipeline writes `candidate_parallel_track_analysis.csv`, `candidate_region_geometry_overview.png`, `candidate_region_cross_track_profile.png`, `candidate_region_heading_profile.png`, `candidate_parallel_track_validation_notes.md`, and a map-line search CSV; assert required CSV columns and that notes contain “不能证明存在第二条轨道”.

- [ ] **Step 2: Implement formal input loading and controls**

Load the prior formal inputs through `load_analysis_inputs`, combine each vehicle’s matched/signed/heading epochs by timestamp, and use `control_c05 = [7000, 7850] m` and `control_c06 = [7000, 7100] m` as explicitly labeled outside-candidate controls. Preserve all epochs and report valid heading counts separately from cross-track counts.

- [ ] **Step 3: Implement statistics and evidence classification**

Write one row per `region × vehicle` with the requested fields plus `vehicle`, `control_for`, `signed_d_mean`, `signed_d_p25`, `signed_d_p75`, `heading_diff_valid_N`, and `independent_line_found`. Set C05/C06 to `moderate` when stable bias and heading score support exist but no continuous independent line is found; set controls to `none`; use `strong` only if a continuous independent line also materially reduces distance.

- [ ] **Step 4: Implement the three required figures**

Use a shared pale candidate/control background scheme. Geometry overview uses two rows (C05/C06) × three vehicle panels, formal UTM centerline, track points, projection connectors, sign-coded points/arrows, and `ax.set_aspect("equal", "box")`. Cross-track and heading profiles use three vehicle panels, epoch scatter, 50 m median/IQR overlays, candidate and control backgrounds, and ±5 m / 5°/10° references. Keep colors muted and identical across figures.

- [ ] **Step 5: Write map search results and cautious notes**

Write `candidate_centerline_search.csv`; if no continuous independent line qualifies, do not create the optional comparison figure and say so. Notes must answer C05/C06 stability, sign consistency, independent geometry evidence, distance reduction, ranked alternatives (parallel structure, centerline representation, antenna reference, GNSS/common error, multipath/NLOS), and the non-independence of the three trajectories.

- [ ] **Step 6: Run pipeline tests and inspect images**

Run: `PYTHONPATH=src pytest -q tests/test_candidate_parallel_track_pipeline.py`

Open all generated PNGs with the image viewer; verify Chinese text, equal UTM aspect, region labels, three vehicles, projection connectors, S_match ranges, and no clipped legends.

---

### Task 4: Full validation and handoff

**Files:**
- Modify: generated output files only under `outputs/环形道/revised_analysis/candidate_parallel_track_validation/`

- [ ] **Step 1: Run focused and full test suites**

Run: `PYTHONPATH=src pytest -q tests/test_candidate_parallel_track_analysis.py tests/test_candidate_parallel_track_pipeline.py` then `PYTHONPATH=src pytest -q`.

- [ ] **Step 2: Independently check CSV and map-search invariants**

Verify each region’s `N` equals the finite epoch count, C05/C06 signed medians are positive and approximately 2–5 m when data support it, controls remain separate, no formal input was overwritten, and no line is called independent on endpoint proximity alone.

- [ ] **Step 3: Review notes against the research question**

Ensure conclusions say only “相容/支持进一步核查/提示”; explicitly state whether direct second-centerline evidence exists and whether the result is moderate or weaker support. Then report output paths and the central conclusion to the user.
