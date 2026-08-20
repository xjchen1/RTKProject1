from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from rtk_project.signed_mileage_analysis import (
    InputConsistencyError,
    build_bin_edges,
    build_candidate_bins,
    load_loop_length,
    summarize_vehicle_bins,
    validate_vehicle_sources,
)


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
