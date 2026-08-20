from pathlib import Path

import numpy as np
import pandas as pd
from PIL import Image, ImageChops
import pytest

from rtk_project.signed_mileage_analysis import (
    AnalysisInputs,
    InputConsistencyError,
    _mileage_ticks,
    build_analysis_notes,
    build_bin_edges,
    build_candidate_bins,
    derive_upper_half_station_range,
    load_loop_length,
    merge_candidate_intervals,
    plot_signed_error_mileage,
    summarize_regions,
    summarize_vehicle_bins,
    symmetric_y_limit,
    validate_vehicle_sources,
)
from rtk_project.utm_map_matching import UtmTrack


def _signed_frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time_gp_s": pd.to_datetime(
                ["2026-04-16 07:11:31", "2026-04-16 07:11:32"]
            ),
            "official_station_m": [0.0, 50.0],
            "distance_m": [2.0, 3.0],
            "signed_cross_track_m": [2.0, -3.0],
        }
    )


def _matched_frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time": pd.to_datetime(
                ["2026-04-16 07:11:31", "2026-04-16 07:11:32"]
            ),
            "official_station_m": [0.0, 50.0],
            "distance_m": [2.0, 3.0],
        }
    )


def test_load_loop_length_reads_positive_formal_value(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"loop_length_m": 8354.0688}', encoding="utf-8")

    assert load_loop_length(manifest) == pytest.approx(8354.0688)


def test_validate_vehicle_sources_accepts_exact_formal_match() -> None:
    validate_vehicle_sources(
        _signed_frame(),
        _matched_frame(),
        "主站",
        Path("signed.csv"),
        Path("matched.csv"),
        100.0,
    )


@pytest.mark.parametrize("field", ["time", "official_station_m", "distance_m"])
def test_validate_vehicle_sources_reports_file_row_and_field(field: str) -> None:
    matched = _matched_frame()
    if field == "time":
        matched.loc[1, "time"] += pd.Timedelta(seconds=1)
    else:
        matched.loc[1, field] += 0.2

    with pytest.raises(InputConsistencyError, match=rf"主站.*row 2.*{field}"):
        validate_vehicle_sources(
            _signed_frame(),
            matched,
            "主站",
            Path("signed.csv"),
            Path("matched.csv"),
            100.0,
        )


def test_validate_vehicle_sources_rejects_signed_magnitude_mismatch() -> None:
    signed = _signed_frame()
    signed.loc[1, "signed_cross_track_m"] = -2.5

    with pytest.raises(
        InputConsistencyError, match=r"row 2.*signed_cross_track_m"
    ):
        validate_vehicle_sources(
            signed,
            _matched_frame(),
            "主站",
            Path("signed.csv"),
            Path("matched.csv"),
            100.0,
        )


def test_validate_vehicle_sources_rejects_duplicate_or_unsorted_time() -> None:
    signed = _signed_frame().iloc[::-1].reset_index(drop=True)
    matched = _matched_frame().iloc[::-1].reset_index(drop=True)

    with pytest.raises(InputConsistencyError, match="strictly increasing"):
        validate_vehicle_sources(
            signed,
            matched,
            "主站",
            Path("signed.csv"),
            Path("matched.csv"),
            100.0,
        )


@pytest.mark.parametrize("station", [-0.01, 100.01, np.nan])
def test_validate_vehicle_sources_rejects_station_outside_loop(station: float) -> None:
    signed = _signed_frame()
    matched = _matched_frame()
    signed.loc[1, "official_station_m"] = station
    matched.loc[1, "official_station_m"] = station

    with pytest.raises(InputConsistencyError, match=r"row 2.*official_station_m"):
        validate_vehicle_sources(
            signed,
            matched,
            "主站",
            Path("signed.csv"),
            Path("matched.csv"),
            100.0,
        )


def test_complete_bins_keep_empty_rows_and_close_last_bin() -> None:
    frames = {
        "主站": pd.DataFrame(
            {
                "official_station_m": [0.0, 50.0, 100.0],
                "signed_cross_track_m": [0.0, 2.0, -3.0],
            }
        ),
        "从站1": pd.DataFrame(
            {
                "official_station_m": [0.0],
                "signed_cross_track_m": [1.0],
            }
        ),
        "从站2": pd.DataFrame(
            {
                "official_station_m": [100.0],
                "signed_cross_track_m": [-1.0],
            }
        ),
    }

    edges = build_bin_edges(100.0, 50.0)
    result = summarize_vehicle_bins(frames, edges)

    assert edges.tolist() == [0.0, 50.0, 100.0]
    assert len(result) == 6
    main = result[result.vehicle == "主站"].reset_index(drop=True)
    assert main["count"].tolist() == [1, 2]
    assert main.loc[0, "positive_ratio"] == 0.0
    assert main.loc[0, "negative_ratio"] == 0.0
    assert main.loc[1, "positive_ratio"] == 0.5
    assert main.loc[1, "negative_ratio"] == 0.5
    empty = result[
        (result.vehicle == "从站1")
        & (result.mileage_bin_start == 50.0)
    ].iloc[0]
    assert empty["count"] == 0
    assert pd.isna(empty["median"])
    assert pd.isna(empty["dominant_sign"])


@pytest.mark.parametrize(
    "median,expected",
    [(0.051, 1), (0.05, 0), (0.0, 0), (-0.05, 0), (-0.051, -1)],
)
def test_dominant_sign_uses_closed_instability_band(
    median: float, expected: int
) -> None:
    frames = {
        vehicle: pd.DataFrame(
            {
                "official_station_m": [1.0],
                "signed_cross_track_m": [median],
            }
        )
        for vehicle in ("主站", "从站1", "从站2")
    }

    row = summarize_vehicle_bins(frames, build_bin_edges(50.0)).iloc[0]

    assert row["dominant_sign"] == expected


def _candidate_fixture(magnitudes: list[float]) -> pd.DataFrame:
    rows = []
    for bin_index, magnitude in enumerate(magnitudes):
        for vehicle_index, vehicle in enumerate(("主站", "从站1", "从站2")):
            sign = -1 if bin_index == 3 and vehicle_index == 2 else 1
            rows.append(
                {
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
                }
            )
    return pd.DataFrame(rows)


def test_q75_uses_all_count_valid_bins_before_sign_filtering() -> None:
    magnitudes = [1.0, 2.0, 3.0, 20.0]

    candidate = build_candidate_bins(_candidate_fixture(magnitudes))

    assert candidate["Q75_bias"].nunique() == 1
    assert candidate["Q75_bias"].iloc[0] == pytest.approx(
        np.quantile(magnitudes, 0.75)
    )
    mixed_sign = candidate.loc[
        candidate.mileage_bin_start == 150.0
    ].iloc[0]
    assert mixed_sign["common_sign"] == 0
    assert not bool(mixed_sign["candidate_bin"])


def test_candidate_bin_requires_all_three_same_sign_ratios() -> None:
    binned = _candidate_fixture([1.0, 2.0, 20.0, 3.0])
    binned.loc[
        (binned.vehicle == "从站1")
        & (binned.mileage_bin_start == 100.0),
        ["positive_ratio", "dominant_sign_ratio"],
    ] = 0.74

    result = build_candidate_bins(binned)

    assert not bool(
        result.loc[result.mileage_bin_start == 100.0, "candidate_bin"].item()
    )


def _candidate_rows(
    flags: list[bool], signs: list[int], loop_length: float = 200.0
) -> pd.DataFrame:
    rows = []
    for index, (flag, sign) in enumerate(zip(flags, signs)):
        rows.append(
            {
                "mileage_bin_start": index * 50.0,
                "mileage_bin_end": min((index + 1) * 50.0, loop_length),
                "candidate_bin": flag,
                "common_sign": sign if flag else 0,
                "cross_vehicle_typical_bias": 2.0 + index,
            }
        )
    return pd.DataFrame(rows)


def test_candidate_intervals_require_two_bins_without_expansion() -> None:
    result = merge_candidate_intervals(
        _candidate_rows([False, True, True, False], [0, 1, 1, 0]),
        200.0,
        (50.0, 150.0),
    )

    assert result[
        ["start_mileage", "end_mileage", "number_of_bins"]
    ].to_dict("records") == [
        {
            "start_mileage": 50.0,
            "end_mileage": 150.0,
            "number_of_bins": 2,
        }
    ]


def test_candidate_intervals_merge_same_sign_across_loop_origin() -> None:
    result = merge_candidate_intervals(
        _candidate_rows([True, False, False, True], [1, 0, 0, 1]),
        200.0,
        (50.0, 150.0),
    )

    row = result.iloc[0]
    assert row["start_mileage"] == 150.0
    assert row["end_mileage"] == 50.0
    assert row["number_of_bins"] == 2
    assert bool(row["crosses_loop_origin"])


def test_candidate_intervals_do_not_merge_opposite_signs_across_origin() -> None:
    result = merge_candidate_intervals(
        _candidate_rows([True, False, False, True], [1, 0, 0, -1]),
        200.0,
        (50.0, 150.0),
    )

    assert result.empty


def test_candidate_intervals_break_when_common_sign_changes() -> None:
    result = merge_candidate_intervals(
        _candidate_rows([True, True, True, True], [1, 1, -1, -1]),
        200.0,
        (50.0, 150.0),
    )

    assert result[["number_of_bins", "common_sign"]].to_dict("records") == [
        {"number_of_bins": 2, "common_sign": 1},
        {"number_of_bins": 2, "common_sign": -1},
    ]


def test_upper_half_crossings_are_interpolated_from_map_northing() -> None:
    track = UtmTrack(
        epsg=32650,
        lon=np.array([0.0, 1.0, 2.0, 3.0]),
        lat=np.array([0.0, 1.0, 1.0, 0.0]),
        easting_m=np.array([0.0, 1.0, 2.0, 3.0]),
        northing_m=np.array([0.0, 2.0, 2.0, 0.0]),
        station_m=np.array([0.0, 100.0, 200.0, 300.0]),
        segment_piece=np.array(["a", "a", "a"], dtype=object),
    )

    assert derive_upper_half_station_range(
        track, expected_rounded=None
    ) == pytest.approx((50.0, 250.0))


def test_region_summary_keeps_zero_share_outside_positive_and_negative() -> None:
    frames = {
        "主站": pd.DataFrame(
            {
                "official_station_m": [10.0, 20.0, 30.0, 75.0],
                "signed_cross_track_m": [2.0, -1.0, 0.0, 6.0],
            }
        )
    }

    result = summarize_regions(frames, 100.0, (0.0, 50.0))

    upper = result[
        (result.vehicle == "主站") & (result.region == "上半环")
    ].iloc[0]
    other = result[
        (result.vehicle == "主站") & (result.region == "其余环段")
    ].iloc[0]
    assert upper["positive_ratio"] == pytest.approx(1 / 3)
    assert upper["negative_ratio"] == pytest.approx(1 / 3)
    assert upper["dominant_sign"] == 0
    assert other["abs_gt_5m_count"] == 1
    assert other["abs_gt_5m_ratio"] == 1.0


def test_symmetric_y_limit_uses_five_percent_padding_and_integer_ceiling() -> None:
    frames = {
        "主站": pd.DataFrame(
            {"signed_cross_track_m": [-9.0, 20.21]}
        )
    }

    assert symmetric_y_limit(frames) == 22.0


def test_mileage_ticks_keep_loop_endpoint_without_overlapping_last_thousand() -> None:
    assert _mileage_ticks(8354.0688) == [
        0.0,
        1000.0,
        2000.0,
        3000.0,
        4000.0,
        5000.0,
        6000.0,
        7000.0,
        8354.0688,
    ]


def _plot_fixture() -> tuple[dict[str, pd.DataFrame], pd.DataFrame, pd.DataFrame]:
    frames = {
        vehicle: pd.DataFrame(
            {
                "official_station_m": [10.0, 40.0, 60.0, 90.0],
                "signed_cross_track_m": [1.0, 2.0, 3.0, 4.0],
            }
        )
        for vehicle in ("主站", "从站1", "从站2")
    }
    binned = summarize_vehicle_bins(frames, build_bin_edges(100.0))
    intervals = pd.DataFrame(
        [
            {
                "interval_id": "C01",
                "start_mileage": 0.0,
                "end_mileage": 100.0,
                "number_of_bins": 2,
                "common_sign": 1,
                "median_typical_bias": 2.5,
                "max_typical_bias": 3.5,
                "crosses_loop_origin": False,
                "overlap_upper_half_m": 60.0,
                "overlap_upper_half_ratio": 0.6,
            }
        ]
    )
    return frames, binned, intervals


def test_shared_renderer_outputs_same_size_base_and_diagnostic_figures(
    tmp_path: Path,
) -> None:
    frames, binned, intervals = _plot_fixture()
    base = tmp_path / "base.png"
    diagnostic = tmp_path / "diagnostic.png"
    y_limit = symmetric_y_limit(frames)

    plot_signed_error_mileage(
        frames,
        binned,
        intervals,
        8354.0688,
        (2280.0, 6380.0),
        base,
        show_candidates=False,
        y_limit_m=y_limit,
    )
    plot_signed_error_mileage(
        frames,
        binned,
        intervals,
        8354.0688,
        (2280.0, 6380.0),
        diagnostic,
        show_candidates=True,
        y_limit_m=y_limit,
    )

    with Image.open(base) as base_image, Image.open(diagnostic) as diag_image:
        assert base_image.size == diag_image.size
        assert base_image.width > 1500
        white = Image.new("RGB", base_image.size, "white")
        assert ImageChops.difference(base_image.convert("RGB"), white).getbbox()
        right_edge = base_image.convert("RGB").crop(
            (base_image.width - 3, 0, base_image.width, base_image.height)
        )
        assert all(min(pixel) >= 245 for pixel in right_edge.getdata())
        assert ImageChops.difference(
            base_image.convert("RGB"), diag_image.convert("RGB")
        ).getbbox()


def test_analysis_notes_include_evidence_and_prohibit_causal_claims() -> None:
    frames, binned, intervals = _plot_fixture()
    candidate_bins = build_candidate_bins(
        binned.assign(count=5, dominant_sign_ratio=1.0)
    )
    region_summary = summarize_regions(frames, 100.0, (20.0, 80.0))
    inputs = AnalysisInputs(
        frames=frames,
        loop_length_m=100.0,
        signed_paths={vehicle: Path(f"{vehicle}_signed.csv") for vehicle in frames},
        matched_paths={vehicle: Path(f"{vehicle}_matched.csv") for vehicle in frames},
    )

    notes = build_analysis_notes(
        inputs,
        binned,
        candidate_bins,
        intervals,
        region_summary,
        (19.8, 80.2),
        (20.0, 80.0),
        5.0,
    )

    assert "全环同侧偏置" in notes
    assert "空间集中偏置候选区间" in notes
    assert "Top 25%" in notes
    assert "不是统计显著性检验" in notes
    assert "不能证明" in notes
    assert "abs(d⊥) > 5 m" in notes
    assert "三车同号率（主/从1/从2）" in notes
    assert "三车最低同号率" not in notes
    assert "证明存在第二条轨道" not in notes
