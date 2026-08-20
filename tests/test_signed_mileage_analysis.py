from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from rtk_project.signed_mileage_analysis import (
    InputConsistencyError,
    load_loop_length,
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
