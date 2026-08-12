"""电子地图匹配、坐标转换和 moving-base 水平基线验证工具。

关键算法索引：
1. `build_projection()` / `lonlat_to_xy()`：把经纬度近似投影到局部东-北平面坐标。
2. `match_trajectory_to_map()`：把轨迹点投影到电子地图折线的最近线段，输出点到线水平距离。
3. `llh_to_ecef()` / `ecef_to_llh()` / `llh_to_enu_delta()`：WGS84 LLH、ECEF、ENU 坐标转换。
4. `fuse_baseline_with_base()`：把 moving base RTK 的 ENU 相对基线叠加到主站 LLH 轨迹。
5. `validate_horizontal_baseline_against_map()`：用地图投影点构造参考水平基线，并与 RTK E/N 向量比较。
"""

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
    """一个电子地图片段；经纬度为度、高程为米，``columns`` 保留原始字段。"""

    name: str
    lon: np.ndarray
    lat: np.ndarray
    alt: np.ndarray
    columns: List[List[str]]


@dataclass(frozen=True)
class LocalProjection:
    """局部东/北平面近似参数；原点为度，弧度尺度为米/弧度。"""

    origin_lon: float
    origin_lat: float
    meters_per_rad_lon: float
    meters_per_rad_lat: float


@dataclass(frozen=True)
class MapSegment:
    """一条局部平面地图线段。

    A/B 端点、方向 ``dx/dy`` 单位为米，``length2`` 为平方米；经纬度端点
    用于把段内投影比例插值回地理坐标。
    """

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
    """读取目录内所有有效 TXT 地图片段。

    每行前两列必须为经纬度，第三列缺失时高程补 0；其余列保留供正式里程
    等后续用途。少于 2 个有效点的文件跳过，最终没有片段时抛错。
    """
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
    """从二进制/文本混合日志中提取 NovAtel ``BESTGNSSPOSA`` 记录。

    GPS 周与周内秒转为时间索引；重复时间保留第一条，输出按时间排序。
    """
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
    """将 GPS 周和周内秒转换为从 GPS epoch 起算的朴素 datetime。"""
    return GPS_EPOCH + dt.timedelta(weeks=week, seconds=seconds_of_week)


def load_baseline_solution(path: Union[str, Path], status_filter: str = "all") -> pd.DataFrame:
    """读取 RTKLIB ENU baseline 文件并按 Q 状态筛选。

    E/N/U 和标准差字段单位为米；``rtk`` 保留 Q=1/2，``fix``、``float``、
    ``single`` 分别保留 Q=1/2/5，``all`` 不筛选。
    """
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
    """读取 RTKLIB 纬度/经度/椭球高结果并按 Q 状态筛选。"""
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
    """把相对 ENU baseline 叠加到同历元主站，得到从站 LLH 轨迹。

    `baseline` stores rover coordinates in the base-station local ENU frame:
    east/north/up are relative to the same epoch of `base_llh`. The conversion is:

    1. base LLH -> base ECEF;
    2. rotate ENU baseline into ECEF delta;
    3. rover ECEF = base ECEF + ECEF delta;
    4. rover ECEF -> rover LLH.
    """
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
    """Convert WGS84 geodetic latitude/longitude/height to ECEF XYZ.

    N = a / sqrt(1 - e^2 sin^2(lat)) is the prime-vertical radius of curvature.
    The returned coordinates are in meters in the Earth-Centered, Earth-Fixed frame.
    """
    latitude_rad = np.deg2rad(lat_deg)
    longitude_rad = np.deg2rad(lon_deg)
    sin_lat = np.sin(latitude_rad)
    cos_lat = np.cos(latitude_rad)
    sin_lon = np.sin(longitude_rad)
    cos_lon = np.cos(longitude_rad)
    prime_vertical_radius = WGS84_A / np.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    x = (prime_vertical_radius + height) * cos_lat * cos_lon
    y = (prime_vertical_radius + height) * cos_lat * sin_lon
    z = (prime_vertical_radius * (1.0 - WGS84_E2) + height) * sin_lat
    return x, y, z


def ecef_to_llh(x: np.ndarray, y: np.ndarray, z: np.ndarray):
    """Convert ECEF XYZ to WGS84 geodetic latitude/longitude/height.

    Latitude is solved iteratively because height and prime-vertical radius depend
    on latitude. Eight iterations are more than enough for the meter-level outputs
    used by this validation report.
    """
    longitude_rad = np.arctan2(y, x)
    horizontal_radius = np.sqrt(x * x + y * y)
    latitude_rad = np.arctan2(z, horizontal_radius * (1.0 - WGS84_E2))
    for _ in range(8):
        sin_lat = np.sin(latitude_rad)
        prime_vertical_radius = WGS84_A / np.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
        height = horizontal_radius / np.maximum(np.cos(latitude_rad), 1e-12) - prime_vertical_radius
        latitude_rad = np.arctan2(
            z,
            horizontal_radius * (1.0 - WGS84_E2 * prime_vertical_radius / (prime_vertical_radius + height)),
        )
    sin_lat = np.sin(latitude_rad)
    prime_vertical_radius = WGS84_A / np.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    height = horizontal_radius / np.maximum(np.cos(latitude_rad), 1e-12) - prime_vertical_radius
    return np.rad2deg(latitude_rad), np.rad2deg(longitude_rad), height


def llh_to_enu_delta(
    origin_lat_deg: np.ndarray,
    origin_lon_deg: np.ndarray,
    origin_height_m: np.ndarray,
    target_lat_deg: np.ndarray,
    target_lon_deg: np.ndarray,
    target_height_m: np.ndarray,
):
    """Return target-origin delta expressed in the origin's local ENU frame.

    The function first computes the ECEF vector from origin to target, then rotates
    that vector into east/north/up axes at the origin latitude and longitude.
    """
    origin_latitude_rad = np.deg2rad(np.asarray(origin_lat_deg, dtype=float))
    origin_longitude_rad = np.deg2rad(np.asarray(origin_lon_deg, dtype=float))
    origin_x, origin_y, origin_z = llh_to_ecef(
        np.asarray(origin_lat_deg, dtype=float),
        np.asarray(origin_lon_deg, dtype=float),
        np.asarray(origin_height_m, dtype=float),
    )
    target_x, target_y, target_z = llh_to_ecef(
        np.asarray(target_lat_deg, dtype=float),
        np.asarray(target_lon_deg, dtype=float),
        np.asarray(target_height_m, dtype=float),
    )

    delta_x = target_x - origin_x
    delta_y = target_y - origin_y
    delta_z = target_z - origin_z
    sin_lat = np.sin(origin_latitude_rad)
    cos_lat = np.cos(origin_latitude_rad)
    sin_lon = np.sin(origin_longitude_rad)
    cos_lon = np.cos(origin_longitude_rad)

    east = -sin_lon * delta_x + cos_lon * delta_y
    north = -sin_lat * cos_lon * delta_x - sin_lat * sin_lon * delta_y + cos_lat * delta_z
    up = cos_lat * cos_lon * delta_x + cos_lat * sin_lon * delta_y + sin_lat * delta_z
    return east, north, up


def filter_time_range(
    df: pd.DataFrame,
    start: Optional[str] = None,
    end: Optional[str] = None,
) -> pd.DataFrame:
    """按闭区间裁剪时间索引；起止值可分别省略，空结果时报错。"""
    filtered = df
    if start:
        filtered = filtered[filtered.index >= pd.Timestamp(start)]
    if end:
        filtered = filtered[filtered.index <= pd.Timestamp(end)]
    if filtered.empty:
        raise ValueError(f"empty trajectory after time filter start={start} end={end}")
    return filtered


def match_trajectory_to_map(trajectory: pd.DataFrame, map_pieces: Sequence[MapPiece]) -> pd.DataFrame:
    """Project every trajectory epoch to the nearest electronic-map segment.

    数学模型：
    - 轨迹点 P 和地图折线端点 A、B 先用 `lonlat_to_xy()` 转到局部 EN 平面。
    - 线段参数 t = clip(((P - A) dot (B - A)) / |B - A|^2, 0, 1)。
    - 投影点 P' = A + t(B - A)。
    - `distance_m = |P - P'|`，用于正式地图匹配误差统计。

    输出字段名保持稳定，供报告脚本、KML 导出和测试复用。
    """
    required = {"lat", "lon"}
    missing = required - set(trajectory.columns)
    if missing:
        raise ValueError(f"trajectory is missing required columns: {sorted(missing)}")

    local_projection = build_projection(trajectory, map_pieces)
    map_segments = build_map_segments(map_pieces, local_projection)
    if not map_segments:
        raise ValueError("electronic map contains no valid segments")

    trajectory_x_m, trajectory_y_m = lonlat_to_xy(
        trajectory["lon"].to_numpy(),
        trajectory["lat"].to_numpy(),
        local_projection,
    )

    matched_rows = []
    for timestamp, row, point_x_m, point_y_m in zip(
        trajectory.index,
        trajectory.itertuples(),
        trajectory_x_m,
        trajectory_y_m,
    ):
        best_match = None
        for segment in map_segments:
            projection_fraction = (
                (point_x_m - segment.ax) * segment.dx + (point_y_m - segment.ay) * segment.dy
            ) / segment.length2
            projection_fraction = min(1.0, max(0.0, float(projection_fraction)))
            projected_x_m = segment.ax + projection_fraction * segment.dx
            projected_y_m = segment.ay + projection_fraction * segment.dy
            residual_x_m = point_x_m - projected_x_m
            residual_y_m = point_y_m - projected_y_m
            distance_m = math.hypot(residual_x_m, residual_y_m)
            # 二维叉积给出点位于线段方向左/右侧的符号距离；正式统计使用绝对距离。
            signed_distance = (
                segment.dx * (point_y_m - segment.ay) - segment.dy * (point_x_m - segment.ax)
            ) / math.sqrt(segment.length2)
            if best_match is None or distance_m < best_match["distance_m"]:
                projected_lon = segment.start_lon + projection_fraction * (segment.end_lon - segment.start_lon)
                projected_lat = segment.start_lat + projection_fraction * (segment.end_lat - segment.start_lat)
                best_match = {
                    "time": timestamp,
                    "lat": float(getattr(row, "lat")),
                    "lon": float(getattr(row, "lon")),
                    "h": float(getattr(row, "h")) if hasattr(row, "h") and pd.notna(getattr(row, "h")) else np.nan,
                    "Q": int(getattr(row, "Q")) if hasattr(row, "Q") and pd.notna(getattr(row, "Q")) else np.nan,
                    "ns": int(getattr(row, "ns")) if hasattr(row, "ns") and pd.notna(getattr(row, "ns")) else np.nan,
                    "distance_m": float(distance_m),
                    "signed_distance_m": float(signed_distance),
                    "map_piece": segment.piece,
                    "map_segment_index": int(segment.segment_index),
                    "segment_fraction": float(projection_fraction),
                    "proj_lon": float(projected_lon),
                    "proj_lat": float(projected_lat),
                }
        matched_rows.append(best_match)

    return pd.DataFrame(matched_rows).set_index("time")


def build_projection(trajectory: pd.DataFrame, map_pieces: Sequence[MapPiece]) -> LocalProjection:
    """Build a local tangent-plane approximation for map matching.

    局部原点取轨迹点和地图点经纬度均值。由于环形道尺度远小于地球半径，
    在该原点处用 WGS84 曲率半径将经纬度差换算为米级东-北坐标：

    M = a(1 - e^2) / (1 - e^2 sin^2(lat0))^(3/2)
    N = a / sqrt(1 - e^2 sin^2(lat0))
    E = radians(lon - lon0) * N * cos(lat0)
    N_local = radians(lat - lat0) * M
    """
    lon_values = [trajectory["lon"].to_numpy()]
    lat_values = [trajectory["lat"].to_numpy()]
    lon_values.extend(piece.lon for piece in map_pieces)
    lat_values.extend(piece.lat for piece in map_pieces)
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
    """Convert longitude/latitude arrays to local east/north meters."""
    x = np.deg2rad(np.asarray(lon, dtype=float) - projection.origin_lon) * projection.meters_per_rad_lon
    y = np.deg2rad(np.asarray(lat, dtype=float) - projection.origin_lat) * projection.meters_per_rad_lat
    return x, y


def build_map_segments(map_pieces: Sequence[MapPiece], projection: LocalProjection) -> List[MapSegment]:
    """Convert map polylines into local-XY line segments for nearest projection."""
    segments: List[MapSegment] = []
    for piece in map_pieces:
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
    """汇总点到地图距离的均值、RMSE、分位数、最大值和可选 Q 状态比例。"""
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
    """Compare moving base RTK horizontal vector with map-constrained reference.

    同一历元下：
    - RTK 解算向量来自 `baseline.e`、`baseline.n`。
    - 地图参考向量来自主站和从站投影到电子地图后的两个点。
    - 两个投影点先通过 `llh_to_enu_delta()` 得到 ENU 参考向量，再计算
      `delta_e_m`、`delta_n_m`、水平向量误差和长度误差。

    注意：这里验证的是水平 E/N 向量一致性，不把沿环线里程差等价为直线基线长度。
    """
    required = {"e", "n"}
    missing = required - set(baseline.columns)
    if missing:
        raise ValueError(f"baseline is missing required columns: {sorted(missing)}")

    solved_baseline = baseline[["e", "n", "u", "Q", "ns"]].copy()
    solved_baseline = solved_baseline.rename(columns={"e": "solved_e_m", "n": "solved_n_m", "u": "solved_u_m"})
    utm_columns = {"proj_utm_e_m", "proj_utm_n_m"}
    utm_reference = utm_columns.issubset(base_matched.columns) and utm_columns.issubset(
        rover_matched.columns
    )
    reference_columns = ["proj_lon", "proj_lat", "distance_m", "map_piece"]
    if utm_reference:
        reference_columns.extend(["proj_utm_e_m", "proj_utm_n_m"])
    base_reference = base_matched[reference_columns].rename(
        columns={
            "proj_lon": "base_ref_lon",
            "proj_lat": "base_ref_lat",
            "proj_utm_e_m": "base_ref_utm_e_m",
            "proj_utm_n_m": "base_ref_utm_n_m",
            "distance_m": "base_map_distance_m",
            "map_piece": "base_map_piece",
        }
    )
    rover_reference = rover_matched[reference_columns].rename(
        columns={
            "proj_lon": "rover_ref_lon",
            "proj_lat": "rover_ref_lat",
            "proj_utm_e_m": "rover_ref_utm_e_m",
            "proj_utm_n_m": "rover_ref_utm_n_m",
            "distance_m": "rover_map_distance_m",
            "map_piece": "rover_map_piece",
        }
    )

    aligned_epochs = solved_baseline.join(base_reference, how="inner").join(rover_reference, how="inner")
    if aligned_epochs.empty:
        raise ValueError(f"no aligned epochs for map-constrained baseline validation: {label}")

    if utm_reference:
        aligned_epochs["ref_e_m"] = (
            aligned_epochs["rover_ref_utm_e_m"] - aligned_epochs["base_ref_utm_e_m"]
        )
        aligned_epochs["ref_n_m"] = (
            aligned_epochs["rover_ref_utm_n_m"] - aligned_epochs["base_ref_utm_n_m"]
        )
        aligned_epochs["ref_u_m"] = 0.0
    else:
        zero_heights = np.zeros(len(aligned_epochs), dtype=float)
        ref_east_m, ref_north_m, ref_up_m = llh_to_enu_delta(
            aligned_epochs["base_ref_lat"].to_numpy(),
            aligned_epochs["base_ref_lon"].to_numpy(),
            zero_heights,
            aligned_epochs["rover_ref_lat"].to_numpy(),
            aligned_epochs["rover_ref_lon"].to_numpy(),
            zero_heights,
        )
        aligned_epochs["ref_e_m"] = ref_east_m
        aligned_epochs["ref_n_m"] = ref_north_m
        aligned_epochs["ref_u_m"] = ref_up_m
    aligned_epochs["delta_e_m"] = aligned_epochs["solved_e_m"] - aligned_epochs["ref_e_m"]
    aligned_epochs["delta_n_m"] = aligned_epochs["solved_n_m"] - aligned_epochs["ref_n_m"]
    aligned_epochs["horizontal_vector_error_m"] = np.hypot(aligned_epochs["delta_e_m"], aligned_epochs["delta_n_m"])
    aligned_epochs["solved_horizontal_length_m"] = np.hypot(aligned_epochs["solved_e_m"], aligned_epochs["solved_n_m"])
    aligned_epochs["ref_horizontal_length_m"] = np.hypot(aligned_epochs["ref_e_m"], aligned_epochs["ref_n_m"])
    aligned_epochs["signed_length_error_m"] = (
        aligned_epochs["solved_horizontal_length_m"] - aligned_epochs["ref_horizontal_length_m"]
    )
    aligned_epochs["abs_length_error_m"] = aligned_epochs["signed_length_error_m"].abs()

    reference_length_m = aligned_epochs["ref_horizontal_length_m"].to_numpy()
    valid_reference_length = reference_length_m > 1e-6
    along_error_m = np.full(len(aligned_epochs), np.nan, dtype=float)
    cross_error_m = np.full(len(aligned_epochs), np.nan, dtype=float)
    heading_error_deg = np.full(len(aligned_epochs), np.nan, dtype=float)
    if valid_reference_length.any():
        ref_east_array = aligned_epochs["ref_e_m"].to_numpy()
        ref_north_array = aligned_epochs["ref_n_m"].to_numpy()
        delta_east_array = aligned_epochs["delta_e_m"].to_numpy()
        delta_north_array = aligned_epochs["delta_n_m"].to_numpy()
        solved_east_array = aligned_epochs["solved_e_m"].to_numpy()
        solved_north_array = aligned_epochs["solved_n_m"].to_numpy()

        # 沿向误差是误差向量在参考基线方向上的投影；横向误差是垂直方向分量。
        ref_unit_east = ref_east_array[valid_reference_length] / reference_length_m[valid_reference_length]
        ref_unit_north = ref_north_array[valid_reference_length] / reference_length_m[valid_reference_length]
        along_error_m[valid_reference_length] = (
            delta_east_array[valid_reference_length] * ref_unit_east
            + delta_north_array[valid_reference_length] * ref_unit_north
        )
        cross_error_m[valid_reference_length] = (
            delta_east_array[valid_reference_length] * ref_unit_north
            - delta_north_array[valid_reference_length] * ref_unit_east
        )

        # atan2(det, dot) gives the signed horizontal angle from solved vector to reference vector.
        vector_dot = (
            solved_east_array[valid_reference_length] * ref_east_array[valid_reference_length]
            + solved_north_array[valid_reference_length] * ref_north_array[valid_reference_length]
        )
        vector_det = (
            solved_east_array[valid_reference_length] * ref_north_array[valid_reference_length]
            - solved_north_array[valid_reference_length] * ref_east_array[valid_reference_length]
        )
        heading_error_deg[valid_reference_length] = np.rad2deg(np.arctan2(vector_det, vector_dot))

    aligned_epochs["along_error_m"] = along_error_m
    aligned_epochs["cross_error_m"] = cross_error_m
    aligned_epochs["heading_error_deg"] = heading_error_deg
    aligned_epochs["label"] = label
    aligned_epochs["source_file"] = source_file
    return aligned_epochs


def summarize_horizontal_baseline_errors(
    label: str,
    validation: pd.DataFrame,
    source_file: Optional[str] = None,
) -> dict:
    """汇总水平向量、长度、沿向/横向和航向误差。

    长度单位为米、航向单位为度。向量误差 RMSE 与绝对长度误差 RMSE 是不同
    指标；空有效输入会报错，避免生成误导性的 NaN 汇总。
    """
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
    """忽略不可解析值后计算 RMSE；没有数值时返回 NaN。"""
    numeric = pd.to_numeric(values, errors="coerce").dropna()
    if numeric.empty:
        return float("nan")
    return float(math.sqrt(float(np.mean(numeric.to_numpy() ** 2))))


def _dedupe_axis_legend(ax, loc: str = "upper right", **kwargs) -> None:
    """按标签去除 Matplotlib 图例重复项。"""
    handles, labels = ax.get_legend_handles_labels()
    unique_handles = []
    unique_labels = []
    seen = set()
    for handle, label in zip(handles, labels):
        if not label or label in seen:
            continue
        unique_handles.append(handle)
        unique_labels.append(label)
        seen.add(label)
    if unique_handles:
        ax.legend(unique_handles, unique_labels, loc=loc, **kwargs)


def plot_map_validation(
    label: str,
    matched: pd.DataFrame,
    pieces: Sequence[MapPiece],
    figure_path: Union[str, Path],
    highlight_intervals: Optional[Sequence[tuple]] = None,
) -> Path:
    """绘制空间轨迹、距离时序和距离直方图，并覆盖写入目标图片。"""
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
    if highlight_intervals:
        for start, end, color, interval_label in highlight_intervals:
            ax_time.axvspan(pd.Timestamp(start), pd.Timestamp(end), color=color, alpha=0.12, label=interval_label)
    ax_time.axhline(matched["distance_m"].mean(), color="#d62728", ls="--", lw=1.0, label="Mean")
    ax_time.set_title("距离随时间变化")
    ax_time.set_xlabel("Time (GPST)")
    ax_time.set_ylabel("Distance (m)")
    ax_time.grid(True, alpha=0.25)
    _dedupe_axis_legend(ax_time, loc="upper right")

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
    highlight_intervals: Optional[Sequence[tuple]] = None,
) -> Path:
    """绘制基线长度、长度误差、向量误差和 EN 残差散点图。"""
    figure_path = Path(figure_path)
    figure_path.parent.mkdir(parents=True, exist_ok=True)

    fig = plt.figure(figsize=(13, 9))
    grid = fig.add_gridspec(2, 2)

    ax_len = fig.add_subplot(grid[0, 0])
    ax_len.plot(validation.index, validation["solved_horizontal_length_m"], lw=0.8, label="Solved")
    ax_len.plot(validation.index, validation["ref_horizontal_length_m"], lw=0.8, label="Map reference")
    if highlight_intervals:
        for start, end, color, interval_label in highlight_intervals:
            ax_len.axvspan(pd.Timestamp(start), pd.Timestamp(end), color=color, alpha=0.12, label=interval_label)
    ax_len.set_title(f"{label} 水平基线长度")
    ax_len.set_ylabel("Length (m)")
    ax_len.grid(True, alpha=0.25)
    _dedupe_axis_legend(ax_len, loc="upper right")

    ax_length_error = fig.add_subplot(grid[0, 1])
    ax_length_error.plot(validation.index, validation["signed_length_error_m"], color="#1f77b4", lw=0.8)
    if highlight_intervals:
        for start, end, color, interval_label in highlight_intervals:
            ax_length_error.axvspan(pd.Timestamp(start), pd.Timestamp(end), color=color, alpha=0.12, label=interval_label)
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
    _dedupe_axis_legend(ax_length_error, loc="upper right")

    ax_vec = fig.add_subplot(grid[1, 0])
    ax_vec.plot(validation.index, validation["horizontal_vector_error_m"], color="#9467bd", lw=0.8)
    if highlight_intervals:
        for start, end, color, interval_label in highlight_intervals:
            ax_vec.axvspan(pd.Timestamp(start), pd.Timestamp(end), color=color, alpha=0.12, label=interval_label)
    ax_vec.axhline(
        np.percentile(validation["horizontal_vector_error_m"], 95),
        color="#d62728",
        ls="--",
        lw=1.0,
        label="P95",
    )
    ax_vec.set_title("二维向量残差模长")
    ax_vec.set_xlabel("Time (GPST)")
    ax_vec.set_ylabel("Vector error (m)")
    ax_vec.grid(True, alpha=0.25)
    _dedupe_axis_legend(ax_vec, loc="upper right")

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
    """返回命中历元数最多的前 ``limit`` 个地图片段。"""
    counts = matched["map_piece"].value_counts().head(limit)
    return [{"map_piece": name, "epochs": int(count)} for name, count in counts.items()]


def iter_default_full_baselines(results_dir: Union[str, Path], pattern: str) -> Iterable[Path]:
    """按文件名排序返回结果目录中匹配 glob 模式的 baseline 文件。"""
    return sorted(Path(results_dir).glob(pattern))
