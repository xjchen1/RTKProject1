import datetime as dt
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Union

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


WGS84_A = 6378137.0
WGS84_F = 1.0 / 298.257223563
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)
GPS_EPOCH = dt.datetime(1980, 1, 6)
BESTGNSSPOS_PATTERN = re.compile(rb"#BESTGNSSPOSA,[^\r\n]*")


@dataclass(frozen=True)
class MapPiece:
    name: str
    lon: np.ndarray
    lat: np.ndarray
    alt: np.ndarray
    columns: List[List[str]]


@dataclass(frozen=True)
class LocalProjection:
    origin_lon: float
    origin_lat: float
    meters_per_rad_lon: float
    meters_per_rad_lat: float


@dataclass(frozen=True)
class MapSegment:
    piece: str
    segment_index: int
    ax: float
    ay: float
    bx: float
    by: float
    dx: float
    dy: float
    length2: float
    start_lon: float
    start_lat: float
    end_lon: float
    end_lat: float


def load_electronic_map(map_dir: Union[str, Path]) -> List[MapPiece]:
    pieces: List[MapPiece] = []
    for path in sorted(Path(map_dir).glob("*.txt")):
        rows: List[List[str]] = []
        lon: List[float] = []
        lat: List[float] = []
        alt: List[float] = []
        for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            try:
                lon_value = float(parts[0])
                lat_value = float(parts[1])
                alt_value = float(parts[2]) if len(parts) >= 3 else 0.0
            except ValueError:
                continue
            rows.append(parts)
            lon.append(lon_value)
            lat.append(lat_value)
            alt.append(alt_value)

        if len(lon) < 2:
            continue
        pieces.append(
            MapPiece(
                name=path.name,
                lon=np.asarray(lon, dtype=float),
                lat=np.asarray(lat, dtype=float),
                alt=np.asarray(alt, dtype=float),
                columns=rows,
            )
        )

    if not pieces:
        raise ValueError(f"no valid electronic map pieces found under {map_dir}")
    return pieces


def load_novatel_bestgnsspos(log_path: Union[str, Path]) -> pd.DataFrame:
    rows = []
    data = Path(log_path).read_bytes()
    for match in BESTGNSSPOS_PATTERN.finditer(data):
        line = match.group(0).decode("ascii", errors="ignore")
        if ";" not in line:
            continue
        header_text, body_text = line.split(";", 1)
        header = header_text.split(",")
        body = body_text.split("*", 1)[0].split(",")
        if len(header) < 7 or len(body) < 5:
            continue
        try:
            week = int(header[5])
            sow = float(header[6])
            lat = float(body[2])
            lon = float(body[3])
            height = float(body[4])
        except ValueError:
            continue

        rows.append(
            {
                "dt": gps_week_seconds_to_datetime(week, sow),
                "lat": lat,
                "lon": lon,
                "h": height,
                "solution_status": body[0],
                "position_type": body[1],
            }
        )

    if not rows:
        raise ValueError(f"no BESTGNSSPOSA records parsed from {log_path}")

    df = pd.DataFrame(rows).drop_duplicates("dt").set_index("dt").sort_index()
    return df


def gps_week_seconds_to_datetime(week: int, seconds_of_week: float) -> dt.datetime:
    return GPS_EPOCH + dt.timedelta(weeks=week, seconds=seconds_of_week)


def load_baseline_solution(path: Union[str, Path], status_filter: str = "all") -> pd.DataFrame:
    df = pd.read_csv(path, comment="%", sep=r"\s+", header=None, engine="python")
    if df.empty:
        raise ValueError(f"empty baseline solution: {path}")

    df["dt"] = pd.to_datetime(
        df[0].astype(str) + " " + df[1].astype(str),
        format="%Y/%m/%d %H:%M:%S.%f",
        errors="coerce",
    )
    df = df[df["dt"].notna()].copy()
    for column in range(2, 15):
        if column in df.columns:
            df[column] = pd.to_numeric(df[column], errors="coerce")

    df = df.rename(
        columns={
            2: "e",
            3: "n",
            4: "u",
            5: "Q",
            6: "ns",
            7: "sde",
            8: "sdn",
            9: "sdu",
            10: "sden",
            11: "sdnu",
            12: "sdue",
            13: "age",
            14: "ratio",
        }
    ).set_index("dt")

    if status_filter == "rtk":
        df = df[df["Q"].isin([1, 2])]
    elif status_filter != "all":
        q_value = {"fix": 1, "float": 2, "single": 5}[status_filter]
        df = df[df["Q"] == q_value]

    if df.empty:
        raise ValueError(f"no baseline epochs after status filter {status_filter}: {path}")
    return df.sort_index()


def load_llh_solution(path: Union[str, Path], status_filter: str = "all") -> pd.DataFrame:
    df = pd.read_csv(path, comment="%", sep=r"\s+", header=None, engine="python")
    if df.empty:
        raise ValueError(f"empty LLH solution: {path}")

    df["dt"] = pd.to_datetime(
        df[0].astype(str) + " " + df[1].astype(str),
        format="%Y/%m/%d %H:%M:%S.%f",
        errors="coerce",
    )
    df = df[df["dt"].notna()].copy()
    for column in range(2, 15):
        if column in df.columns:
            df[column] = pd.to_numeric(df[column], errors="coerce")

    df = df.rename(
        columns={
            2: "lat",
            3: "lon",
            4: "h",
            5: "Q",
            6: "ns",
            7: "sdn",
            8: "sde",
            9: "sdu",
            10: "sden",
            11: "sdue",
            12: "sdnu",
            13: "age",
            14: "ratio",
        }
    ).set_index("dt")

    if status_filter == "rtk":
        df = df[df["Q"].isin([1, 2])]
    elif status_filter != "all":
        q_value = {"fix": 1, "float": 2, "single": 5}[status_filter]
        df = df[df["Q"] == q_value]

    required = ["lat", "lon", "h"]
    df = df[df[required].notna().all(axis=1)]
    if df.empty:
        raise ValueError(f"no LLH epochs after status filter {status_filter}: {path}")
    return df.sort_index()


def fuse_baseline_with_base(baseline: pd.DataFrame, base_llh: pd.DataFrame) -> pd.DataFrame:
    required = {"e", "n", "u"}
    missing = required - set(baseline.columns)
    if missing:
        raise ValueError(f"baseline is missing required columns: {sorted(missing)}")

    base = base_llh.rename(columns={"lat_base": "lat", "lon_base": "lon", "h_base": "h"})
    merged = baseline.join(base[["lat", "lon", "h"]].add_suffix("_base"), how="inner")
    if merged.empty:
        raise ValueError("no aligned epochs between baseline solution and base LLH")

    x0, y0, z0 = llh_to_ecef(
        merged["lat_base"].to_numpy(),
        merged["lon_base"].to_numpy(),
        merged["h_base"].to_numpy(),
    )
    base_lat = np.deg2rad(merged["lat_base"].to_numpy())
    base_lon = np.deg2rad(merged["lon_base"].to_numpy())
    sin_lat = np.sin(base_lat)
    cos_lat = np.cos(base_lat)
    sin_lon = np.sin(base_lon)
    cos_lon = np.cos(base_lon)

    east = merged["e"].to_numpy()
    north = merged["n"].to_numpy()
    up = merged["u"].to_numpy()

    x = x0 + (-sin_lon * east) + (-sin_lat * cos_lon * north) + (cos_lat * cos_lon * up)
    y = y0 + (cos_lon * east) + (-sin_lat * sin_lon * north) + (cos_lat * sin_lon * up)
    z = z0 + (cos_lat * north) + (sin_lat * up)
    lat, lon, height = ecef_to_llh(x, y, z)

    out = pd.DataFrame(index=merged.index)
    out["lat"] = lat
    out["lon"] = lon
    out["h"] = height
    for column in ["Q", "ns", "sde", "sdn", "sdu", "sden", "sdnu", "sdue", "age", "ratio"]:
        if column in merged.columns:
            out[column] = merged[column]
    return out.sort_index()


def llh_to_ecef(lat_deg: np.ndarray, lon_deg: np.ndarray, height: np.ndarray):
    lat = np.deg2rad(lat_deg)
    lon = np.deg2rad(lon_deg)
    sin_lat = np.sin(lat)
    cos_lat = np.cos(lat)
    sin_lon = np.sin(lon)
    cos_lon = np.cos(lon)
    n = WGS84_A / np.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    x = (n + height) * cos_lat * cos_lon
    y = (n + height) * cos_lat * sin_lon
    z = (n * (1.0 - WGS84_E2) + height) * sin_lat
    return x, y, z


def ecef_to_llh(x: np.ndarray, y: np.ndarray, z: np.ndarray):
    lon = np.arctan2(y, x)
    p = np.sqrt(x * x + y * y)
    lat = np.arctan2(z, p * (1.0 - WGS84_E2))
    for _ in range(8):
        sin_lat = np.sin(lat)
        n = WGS84_A / np.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
        height = p / np.maximum(np.cos(lat), 1e-12) - n
        lat = np.arctan2(z, p * (1.0 - WGS84_E2 * n / (n + height)))
    sin_lat = np.sin(lat)
    n = WGS84_A / np.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    height = p / np.maximum(np.cos(lat), 1e-12) - n
    return np.rad2deg(lat), np.rad2deg(lon), height


def llh_to_enu_delta(
    origin_lat_deg: np.ndarray,
    origin_lon_deg: np.ndarray,
    origin_height_m: np.ndarray,
    target_lat_deg: np.ndarray,
    target_lon_deg: np.ndarray,
    target_height_m: np.ndarray,
):
    origin_lat = np.deg2rad(np.asarray(origin_lat_deg, dtype=float))
    origin_lon = np.deg2rad(np.asarray(origin_lon_deg, dtype=float))
    x0, y0, z0 = llh_to_ecef(
        np.asarray(origin_lat_deg, dtype=float),
        np.asarray(origin_lon_deg, dtype=float),
        np.asarray(origin_height_m, dtype=float),
    )
    x1, y1, z1 = llh_to_ecef(
        np.asarray(target_lat_deg, dtype=float),
        np.asarray(target_lon_deg, dtype=float),
        np.asarray(target_height_m, dtype=float),
    )

    dx = x1 - x0
    dy = y1 - y0
    dz = z1 - z0
    sin_lat = np.sin(origin_lat)
    cos_lat = np.cos(origin_lat)
    sin_lon = np.sin(origin_lon)
    cos_lon = np.cos(origin_lon)

    east = -sin_lon * dx + cos_lon * dy
    north = -sin_lat * cos_lon * dx - sin_lat * sin_lon * dy + cos_lat * dz
    up = cos_lat * cos_lon * dx + cos_lat * sin_lon * dy + sin_lat * dz
    return east, north, up


def filter_time_range(
    df: pd.DataFrame,
    start: Optional[str] = None,
    end: Optional[str] = None,
) -> pd.DataFrame:
    filtered = df
    if start:
        filtered = filtered[filtered.index >= pd.Timestamp(start)]
    if end:
        filtered = filtered[filtered.index <= pd.Timestamp(end)]
    if filtered.empty:
        raise ValueError(f"empty trajectory after time filter start={start} end={end}")
    return filtered


def match_trajectory_to_map(trajectory: pd.DataFrame, pieces: Sequence[MapPiece]) -> pd.DataFrame:
    required = {"lat", "lon"}
    missing = required - set(trajectory.columns)
    if missing:
        raise ValueError(f"trajectory is missing required columns: {sorted(missing)}")

    projection = build_projection(trajectory, pieces)
    segments = build_map_segments(pieces, projection)
    if not segments:
        raise ValueError("electronic map contains no valid segments")

    px, py = lonlat_to_xy(
        trajectory["lon"].to_numpy(),
        trajectory["lat"].to_numpy(),
        projection,
    )

    matched_rows = []
    for timestamp, row, point_x, point_y in zip(trajectory.index, trajectory.itertuples(), px, py):
        best = None
        for segment in segments:
            t = ((point_x - segment.ax) * segment.dx + (point_y - segment.ay) * segment.dy) / segment.length2
            t = min(1.0, max(0.0, float(t)))
            proj_x = segment.ax + t * segment.dx
            proj_y = segment.ay + t * segment.dy
            residual_x = point_x - proj_x
            residual_y = point_y - proj_y
            distance = math.hypot(residual_x, residual_y)
            signed_distance = (
                segment.dx * (point_y - segment.ay) - segment.dy * (point_x - segment.ax)
            ) / math.sqrt(segment.length2)
            if best is None or distance < best["distance_m"]:
                proj_lon = segment.start_lon + t * (segment.end_lon - segment.start_lon)
                proj_lat = segment.start_lat + t * (segment.end_lat - segment.start_lat)
                best = {
                    "time": timestamp,
                    "lat": float(getattr(row, "lat")),
                    "lon": float(getattr(row, "lon")),
                    "h": float(getattr(row, "h")) if hasattr(row, "h") and pd.notna(getattr(row, "h")) else np.nan,
                    "Q": int(getattr(row, "Q")) if hasattr(row, "Q") and pd.notna(getattr(row, "Q")) else np.nan,
                    "ns": int(getattr(row, "ns")) if hasattr(row, "ns") and pd.notna(getattr(row, "ns")) else np.nan,
                    "distance_m": float(distance),
                    "signed_distance_m": float(signed_distance),
                    "map_piece": segment.piece,
                    "map_segment_index": int(segment.segment_index),
                    "segment_fraction": float(t),
                    "proj_lon": float(proj_lon),
                    "proj_lat": float(proj_lat),
                }
        matched_rows.append(best)

    return pd.DataFrame(matched_rows).set_index("time")


def build_projection(trajectory: pd.DataFrame, pieces: Sequence[MapPiece]) -> LocalProjection:
    lon_values = [trajectory["lon"].to_numpy()]
    lat_values = [trajectory["lat"].to_numpy()]
    lon_values.extend(piece.lon for piece in pieces)
    lat_values.extend(piece.lat for piece in pieces)
    origin_lon = float(np.mean(np.concatenate(lon_values)))
    origin_lat = float(np.mean(np.concatenate(lat_values)))

    lat_rad = math.radians(origin_lat)
    sin_lat = math.sin(lat_rad)
    meridian_radius = WGS84_A * (1.0 - WGS84_E2) / ((1.0 - WGS84_E2 * sin_lat * sin_lat) ** 1.5)
    prime_vertical = WGS84_A / math.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    return LocalProjection(
        origin_lon=origin_lon,
        origin_lat=origin_lat,
        meters_per_rad_lon=prime_vertical * math.cos(lat_rad),
        meters_per_rad_lat=meridian_radius,
    )


def lonlat_to_xy(lon: np.ndarray, lat: np.ndarray, projection: LocalProjection):
    x = np.deg2rad(np.asarray(lon, dtype=float) - projection.origin_lon) * projection.meters_per_rad_lon
    y = np.deg2rad(np.asarray(lat, dtype=float) - projection.origin_lat) * projection.meters_per_rad_lat
    return x, y


def build_map_segments(pieces: Sequence[MapPiece], projection: LocalProjection) -> List[MapSegment]:
    segments: List[MapSegment] = []
    for piece in pieces:
        x, y = lonlat_to_xy(piece.lon, piece.lat, projection)
        for index in range(len(piece.lon) - 1):
            ax = float(x[index])
            ay = float(y[index])
            bx = float(x[index + 1])
            by = float(y[index + 1])
            dx = bx - ax
            dy = by - ay
            length2 = dx * dx + dy * dy
            if length2 < 1e-9:
                continue
            segments.append(
                MapSegment(
                    piece=piece.name,
                    segment_index=index,
                    ax=ax,
                    ay=ay,
                    bx=bx,
                    by=by,
                    dx=dx,
                    dy=dy,
                    length2=length2,
                    start_lon=float(piece.lon[index]),
                    start_lat=float(piece.lat[index]),
                    end_lon=float(piece.lon[index + 1]),
                    end_lat=float(piece.lat[index + 1]),
                )
            )
    return segments


def summarize_map_errors(label: str, matched: pd.DataFrame, source_file: Optional[str] = None) -> dict:
    distance = pd.to_numeric(matched["distance_m"], errors="coerce").dropna()
    if distance.empty:
        raise ValueError(f"no valid map distances for {label}")

    summary = {
        "label": label,
        "source_file": source_file,
        "epochs": int(len(distance)),
        "mean_m": float(distance.mean()),
        "median_m": float(distance.median()),
        "rmse_m": float(math.sqrt(float(np.mean(distance.to_numpy() ** 2)))),
        "std_m": float(distance.std(ddof=1)) if len(distance) > 1 else 0.0,
        "p68_m": float(np.percentile(distance, 68)),
        "p95_m": float(np.percentile(distance, 95)),
        "p99_m": float(np.percentile(distance, 99)),
        "max_m": float(distance.max()),
    }
    if "Q" in matched.columns and matched["Q"].notna().any():
        q = pd.to_numeric(matched["Q"], errors="coerce")
        summary["fix_rate_percent"] = float((q == 1).sum() / q.notna().sum() * 100.0)
        summary["float_rate_percent"] = float((q == 2).sum() / q.notna().sum() * 100.0)
        summary["single_rate_percent"] = float((q == 5).sum() / q.notna().sum() * 100.0)
    return summary


def validate_horizontal_baseline_against_map(
    label: str,
    baseline: pd.DataFrame,
    base_matched: pd.DataFrame,
    rover_matched: pd.DataFrame,
    source_file: Optional[str] = None,
) -> pd.DataFrame:
    required = {"e", "n"}
    missing = required - set(baseline.columns)
    if missing:
        raise ValueError(f"baseline is missing required columns: {sorted(missing)}")

    solved = baseline[["e", "n", "u", "Q", "ns"]].copy()
    solved = solved.rename(columns={"e": "solved_e_m", "n": "solved_n_m", "u": "solved_u_m"})
    base_ref = base_matched[["proj_lon", "proj_lat", "distance_m", "map_piece"]].rename(
        columns={
            "proj_lon": "base_ref_lon",
            "proj_lat": "base_ref_lat",
            "distance_m": "base_map_distance_m",
            "map_piece": "base_map_piece",
        }
    )
    rover_ref = rover_matched[["proj_lon", "proj_lat", "distance_m", "map_piece"]].rename(
        columns={
            "proj_lon": "rover_ref_lon",
            "proj_lat": "rover_ref_lat",
            "distance_m": "rover_map_distance_m",
            "map_piece": "rover_map_piece",
        }
    )

    merged = solved.join(base_ref, how="inner").join(rover_ref, how="inner")
    if merged.empty:
        raise ValueError(f"no aligned epochs for map-constrained baseline validation: {label}")

    zeros = np.zeros(len(merged), dtype=float)
    ref_e, ref_n, ref_u = llh_to_enu_delta(
        merged["base_ref_lat"].to_numpy(),
        merged["base_ref_lon"].to_numpy(),
        zeros,
        merged["rover_ref_lat"].to_numpy(),
        merged["rover_ref_lon"].to_numpy(),
        zeros,
    )

    merged["ref_e_m"] = ref_e
    merged["ref_n_m"] = ref_n
    merged["ref_u_m"] = ref_u
    merged["delta_e_m"] = merged["solved_e_m"] - merged["ref_e_m"]
    merged["delta_n_m"] = merged["solved_n_m"] - merged["ref_n_m"]
    merged["horizontal_vector_error_m"] = np.hypot(merged["delta_e_m"], merged["delta_n_m"])
    merged["solved_horizontal_length_m"] = np.hypot(merged["solved_e_m"], merged["solved_n_m"])
    merged["ref_horizontal_length_m"] = np.hypot(merged["ref_e_m"], merged["ref_n_m"])
    merged["signed_length_error_m"] = (
        merged["solved_horizontal_length_m"] - merged["ref_horizontal_length_m"]
    )
    merged["abs_length_error_m"] = merged["signed_length_error_m"].abs()

    ref_length = merged["ref_horizontal_length_m"].to_numpy()
    valid_ref = ref_length > 1e-6
    along = np.full(len(merged), np.nan, dtype=float)
    cross = np.full(len(merged), np.nan, dtype=float)
    heading = np.full(len(merged), np.nan, dtype=float)
    if valid_ref.any():
        ref_e_arr = merged["ref_e_m"].to_numpy()
        ref_n_arr = merged["ref_n_m"].to_numpy()
        delta_e_arr = merged["delta_e_m"].to_numpy()
        delta_n_arr = merged["delta_n_m"].to_numpy()
        solved_e_arr = merged["solved_e_m"].to_numpy()
        solved_n_arr = merged["solved_n_m"].to_numpy()
        ref_unit_e = ref_e_arr[valid_ref] / ref_length[valid_ref]
        ref_unit_n = ref_n_arr[valid_ref] / ref_length[valid_ref]
        along[valid_ref] = delta_e_arr[valid_ref] * ref_unit_e + delta_n_arr[valid_ref] * ref_unit_n
        cross[valid_ref] = delta_e_arr[valid_ref] * ref_unit_n - delta_n_arr[valid_ref] * ref_unit_e

        dot = solved_e_arr[valid_ref] * ref_e_arr[valid_ref] + solved_n_arr[valid_ref] * ref_n_arr[valid_ref]
        det = solved_e_arr[valid_ref] * ref_n_arr[valid_ref] - solved_n_arr[valid_ref] * ref_e_arr[valid_ref]
        heading[valid_ref] = np.rad2deg(np.arctan2(det, dot))

    merged["along_error_m"] = along
    merged["cross_error_m"] = cross
    merged["heading_error_deg"] = heading
    merged["label"] = label
    merged["source_file"] = source_file
    return merged


def summarize_horizontal_baseline_errors(
    label: str,
    validation: pd.DataFrame,
    source_file: Optional[str] = None,
) -> dict:
    vector_error = pd.to_numeric(validation["horizontal_vector_error_m"], errors="coerce").dropna()
    abs_length_error = pd.to_numeric(validation["abs_length_error_m"], errors="coerce").dropna()
    signed_length_error = pd.to_numeric(validation["signed_length_error_m"], errors="coerce").dropna()
    if vector_error.empty or abs_length_error.empty:
        raise ValueError(f"no valid horizontal baseline errors for {label}")

    summary = {
        "label": label,
        "source_file": source_file,
        "epochs": int(len(vector_error)),
        "solved_horizontal_length_mean_m": float(validation["solved_horizontal_length_m"].mean()),
        "ref_horizontal_length_mean_m": float(validation["ref_horizontal_length_m"].mean()),
        "horizontal_vector_error_mean_m": float(vector_error.mean()),
        "horizontal_vector_error_rmse_m": float(math.sqrt(float(np.mean(vector_error.to_numpy() ** 2)))),
        "horizontal_vector_error_p95_m": float(np.percentile(vector_error, 95)),
        "horizontal_vector_error_max_m": float(vector_error.max()),
        "abs_length_error_mean_m": float(abs_length_error.mean()),
        "abs_length_error_rmse_m": float(math.sqrt(float(np.mean(abs_length_error.to_numpy() ** 2)))),
        "abs_length_error_p95_m": float(np.percentile(abs_length_error, 95)),
        "abs_length_error_max_m": float(abs_length_error.max()),
        "signed_length_error_mean_m": float(signed_length_error.mean()),
        "signed_length_error_std_m": float(signed_length_error.std(ddof=1)) if len(signed_length_error) > 1 else 0.0,
        "along_error_rmse_m": _rmse(validation["along_error_m"]),
        "cross_error_rmse_m": _rmse(validation["cross_error_m"]),
        "abs_heading_error_mean_deg": float(validation["heading_error_deg"].abs().mean()),
        "abs_heading_error_p95_deg": float(np.percentile(validation["heading_error_deg"].abs().dropna(), 95)),
        "base_map_distance_mean_m": float(validation["base_map_distance_m"].mean()),
        "rover_map_distance_mean_m": float(validation["rover_map_distance_m"].mean()),
    }
    if "Q" in validation.columns and validation["Q"].notna().any():
        q = pd.to_numeric(validation["Q"], errors="coerce")
        summary["fix_rate_percent"] = float((q == 1).sum() / q.notna().sum() * 100.0)
        summary["float_rate_percent"] = float((q == 2).sum() / q.notna().sum() * 100.0)
    return summary


def _rmse(values: pd.Series) -> float:
    numeric = pd.to_numeric(values, errors="coerce").dropna()
    if numeric.empty:
        return float("nan")
    return float(math.sqrt(float(np.mean(numeric.to_numpy() ** 2))))


def plot_map_validation(
    label: str,
    matched: pd.DataFrame,
    pieces: Sequence[MapPiece],
    figure_path: Union[str, Path],
) -> Path:
    figure_path = Path(figure_path)
    figure_path.parent.mkdir(parents=True, exist_ok=True)

    fig = plt.figure(figsize=(13, 9))
    grid = fig.add_gridspec(2, 2, height_ratios=[1.25, 1.0])

    ax_map = fig.add_subplot(grid[0, :])
    for piece in pieces:
        ax_map.plot(piece.lon, piece.lat, color="#9aa0a6", lw=0.8, alpha=0.8)
    sc = ax_map.scatter(
        matched["lon"],
        matched["lat"],
        c=matched["distance_m"],
        cmap="viridis",
        s=8,
        alpha=0.9,
        linewidths=0,
    )
    ax_map.set_title(f"{label} 轨迹与电子地图")
    ax_map.set_xlabel("Longitude (deg)")
    ax_map.set_ylabel("Latitude (deg)")
    ax_map.axis("equal")
    ax_map.grid(True, alpha=0.25)
    fig.colorbar(sc, ax=ax_map, label="Nearest-map distance (m)")

    ax_time = fig.add_subplot(grid[1, 0])
    ax_time.plot(matched.index, matched["distance_m"], color="#1f77b4", lw=0.8)
    ax_time.axhline(matched["distance_m"].mean(), color="#d62728", ls="--", lw=1.0, label="Mean")
    ax_time.set_title("距离随时间变化")
    ax_time.set_xlabel("Time (GPST)")
    ax_time.set_ylabel("Distance (m)")
    ax_time.grid(True, alpha=0.25)
    ax_time.legend(loc="upper right")

    ax_hist = fig.add_subplot(grid[1, 1])
    ax_hist.hist(matched["distance_m"], bins=50, color="#2ca02c", alpha=0.75, edgecolor="white")
    ax_hist.axvline(np.percentile(matched["distance_m"], 95), color="#d62728", ls="--", lw=1.0, label="P95")
    ax_hist.set_title("距离分布")
    ax_hist.set_xlabel("Distance (m)")
    ax_hist.set_ylabel("Epochs")
    ax_hist.grid(axis="y", alpha=0.25)
    ax_hist.legend(loc="upper right")

    fig.tight_layout()
    fig.savefig(figure_path, dpi=160)
    plt.close(fig)
    return figure_path


def plot_horizontal_baseline_validation(
    label: str,
    validation: pd.DataFrame,
    figure_path: Union[str, Path],
) -> Path:
    figure_path = Path(figure_path)
    figure_path.parent.mkdir(parents=True, exist_ok=True)

    fig = plt.figure(figsize=(13, 9))
    grid = fig.add_gridspec(2, 2)

    ax_len = fig.add_subplot(grid[0, 0])
    ax_len.plot(validation.index, validation["solved_horizontal_length_m"], lw=0.8, label="Solved")
    ax_len.plot(validation.index, validation["ref_horizontal_length_m"], lw=0.8, label="Map reference")
    ax_len.set_title(f"{label} 水平基线长度")
    ax_len.set_ylabel("Length (m)")
    ax_len.grid(True, alpha=0.25)
    ax_len.legend(loc="upper right")

    ax_length_error = fig.add_subplot(grid[0, 1])
    ax_length_error.plot(validation.index, validation["signed_length_error_m"], color="#1f77b4", lw=0.8)
    ax_length_error.axhline(0.0, color="black", lw=0.8)
    ax_length_error.axhline(
        validation["signed_length_error_m"].mean(),
        color="#d62728",
        ls="--",
        lw=1.0,
        label="Mean",
    )
    ax_length_error.set_title("基线长度误差")
    ax_length_error.set_ylabel("Solved - Map ref (m)")
    ax_length_error.grid(True, alpha=0.25)
    ax_length_error.legend(loc="upper right")

    ax_vec = fig.add_subplot(grid[1, 0])
    ax_vec.plot(validation.index, validation["horizontal_vector_error_m"], color="#9467bd", lw=0.8)
    ax_vec.axhline(
        np.percentile(validation["horizontal_vector_error_m"], 95),
        color="#d62728",
        ls="--",
        lw=1.0,
        label="P95",
    )
    ax_vec.set_title("水平向量误差")
    ax_vec.set_xlabel("Time (GPST)")
    ax_vec.set_ylabel("Vector error (m)")
    ax_vec.grid(True, alpha=0.25)
    ax_vec.legend(loc="upper right")

    ax_scatter = fig.add_subplot(grid[1, 1])
    ax_scatter.scatter(validation["delta_e_m"], validation["delta_n_m"], s=8, alpha=0.45, linewidths=0)
    ax_scatter.axhline(0.0, color="black", lw=0.8)
    ax_scatter.axvline(0.0, color="black", lw=0.8)
    ax_scatter.set_title("水平向量误差散点")
    ax_scatter.set_xlabel("dE (m)")
    ax_scatter.set_ylabel("dN (m)")
    ax_scatter.grid(True, alpha=0.25)

    fig.tight_layout()
    fig.savefig(figure_path, dpi=160)
    plt.close(fig)
    return figure_path


def piece_counts(matched: pd.DataFrame, limit: int = 5) -> List[dict]:
    counts = matched["map_piece"].value_counts().head(limit)
    return [{"map_piece": name, "epochs": int(count)} for name, count in counts.items()]


def iter_default_full_baselines(results_dir: Union[str, Path], pattern: str) -> Iterable[Path]:
    return sorted(Path(results_dir).glob(pattern))
