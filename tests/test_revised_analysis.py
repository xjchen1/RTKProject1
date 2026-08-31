from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.revised_analysis import (  # noqa: E402
    first_sustained_crossing,
    grid_vector_to_true_enu,
    map_points_to_base_enu,
    merge_buffered_windows,
    resolve_revised_output_root,
    signed_cross_track,
    split_intervals_at_boundaries,
    summarize_threshold,
    validate_analysis_inputs,
    validate_rb_consistency,
    wrap_degrees,
)


def _time(second: int) -> pd.Timestamp:
    return pd.Timestamp("2026-04-16 07:11:31") + pd.Timedelta(seconds=second)


def _matched(distances: list[float]) -> pd.DataFrame:
    index = pd.date_range("2026-04-16 07:11:31", periods=len(distances), freq="s")
    return pd.DataFrame(
        {
            "distance_m": distances,
            "official_station_m": np.arange(len(distances), dtype=float),
            "map_segment_index": np.zeros(len(distances), dtype=int),
            "segment_fraction": np.zeros(len(distances)),
            "proj_lon": np.full(len(distances), 116.5),
            "proj_lat": np.full(len(distances), 40.0),
        },
        index=index,
    )


def test_input_contract_and_output_isolation(tmp_path: Path):
    with pytest.raises(ValueError, match="official_station_m"):
        validate_analysis_inputs(
            {"主站": pd.DataFrame({"distance_m": [1.0]}, index=[_time(0)])}
        )
    output = resolve_revised_output_root(tmp_path)
    assert output == tmp_path / "outputs/环形道/revised_analysis"
    with pytest.raises(ValueError, match="formal input tree"):
        resolve_revised_output_root(tmp_path, tmp_path / "outputs/环形道/results/new")


def test_signed_cross_track_uses_official_station_direction():
    assert signed_cross_track(0, 0, 10, 0, 5, 2, 5, 0) == pytest.approx(2.0)
    assert signed_cross_track(0, 0, 10, 0, 5, -3, 5, 0) == pytest.approx(-3.0)
    assert abs(signed_cross_track(0, 0, 10, 0, 5, 2, 5, 0)) == pytest.approx(2.0)


def test_threshold_is_strictly_greater_than_limit():
    result = summarize_threshold(_matched([4.0, 5.0, 5.0001, 8.0]), threshold_m=5.0)
    assert result["strict_exceedance_epochs"] == 2


def test_buffered_windows_merge_then_split_at_stage_boundaries():
    merged = merge_buffered_windows(
        [(_time(100), _time(100)), (_time(120), _time(120))],
        padding_s=30,
        clip_start=_time(0),
        clip_end=_time(300),
    )
    assert merged == [(_time(70), _time(150))]
    split = split_intervals_at_boundaries(merged, [_time(110)])
    assert split == [(_time(70), _time(109)), (_time(110), _time(150))]
    assert all(not (start < _time(110) < end) for start, end in split)
    assert split[0][1] < split[1][0]


def test_map_reference_uses_explicit_common_auxiliary_height():
    ref = map_points_to_base_enu(
        base_llh=(40.0, 116.5, 50.0),
        base_map_lonlat=(116.5, 40.0),
        rover_map_lonlat=(116.50001, 40.0),
        common_auxiliary_height_m=0.0,
    )
    assert ref["height_convention"] == "common_auxiliary_only_not_map_truth"
    assert ref["e_m"] > 0
    assert abs(ref["n_m"]) < 0.01
    assert "u_m" not in ref


def test_grid_convergence_rotation_agrees_with_true_axes():
    east, north = grid_vector_to_true_enu(100.0, 0.0, convergence_deg=1.0)
    assert east == pytest.approx(99.9847695, rel=1e-7)
    assert north == pytest.approx(-1.7452406, rel=1e-7)


def test_rb_consistency_gate_uses_three_components_and_tolerance():
    expected = pd.DataFrame(
        {"e": [10.0, 20.0], "n": [1.0, 2.0], "u": [-0.5, 0.5]},
        index=[_time(0), _time(1)],
    )
    reconstructed = expected + pd.DataFrame(
        {"e": [0.001, -0.001], "n": [0.0, 0.001], "u": [-0.002, 0.002]},
        index=expected.index,
    )
    result = validate_rb_consistency(expected, reconstructed, tolerance_m=0.005)
    assert result["locked_for_formal_analysis"] is True
    bad = reconstructed.copy()
    bad.loc[_time(1), "u"] += 0.02
    assert validate_rb_consistency(expected, bad, tolerance_m=0.005)[
        "locked_for_formal_analysis"
    ] is False


def test_heading_wrap_and_sustained_stage_boundary():
    assert wrap_degrees(181.0) == pytest.approx(-179.0)
    assert wrap_degrees(-181.0) == pytest.approx(179.0)
    values = [30.0] * 40 + [45.0] * 2 + [30.0] * 20 + [50.0] * 30
    speed = pd.Series(values, index=pd.date_range(_time(0), periods=len(values), freq="s"))
    boundary = first_sustained_crossing(
        speed, threshold_kmh=40.0, confirm_s=20, required_fraction=0.6
    )
    assert boundary == speed.index[62]
