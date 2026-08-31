"""在 UTM 平面上构造固定轨道中心线并完成轨迹最近点匹配。

正式环形道流程使用 EPSG:32650（UTM 50N）计算米制平面距离；线路纵向位置
不重新累计几何长度，而是插值电子地图第 5 列（索引 4）的正式里程。
"""

from dataclasses import dataclass
from typing import Sequence

import numpy as np
import pandas as pd
from pyproj import Transformer

from .map_validation import MapPiece


@dataclass(frozen=True)
class UtmTrack:
    """固定 UTM 轨道。

    ``lon/lat`` 单位为度，``easting_m/northing_m/station_m`` 单位为米；
    ``segment_piece`` 与线段一一对应，所以长度比轨道点数组少 1。
    """
    epsg: int
    lon: np.ndarray
    lat: np.ndarray
    easting_m: np.ndarray
    northing_m: np.ndarray
    station_m: np.ndarray
    segment_piece: np.ndarray

    @property
    def loop_length_m(self) -> float:
        """返回最后一个正式里程值，即闭合轨道全长（米）。"""
        return float(self.station_m[-1])


def _official_station(piece: MapPiece, column: int = 4) -> np.ndarray:
    """读取地图片段的正式累计里程列，并归零到该片段起点。

    里程必须数量匹配、全部有限、单调不减且总长为正，否则拒绝建立正式轨道。
    """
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
    """按指定顺序拼接地图片段，构造唯一的固定 UTM 轨道。

    ``ordered_piece_names`` 的顺序决定轨道方向。相邻片段首尾距离超过
    ``connection_tolerance_m``（米）时抛错；后续片段跳过重复连接点，但仍
    保留每条线段的来源文件名。默认 EPSG:32650 只适用于本项目所在分区。
    """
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


def match_trajectory_to_utm_track(trajectory: pd.DataFrame, track: UtmTrack) -> pd.DataFrame:
    """把每个轨迹历元投影到固定 UTM 轨道的最近有限线段。

    对每段 AB 计算 ``t=clip((P-A)·(B-A)/|B-A|², 0, 1)``，再选择距离
    最小的投影点。``official_station_m`` 在线段两端正式里程间插值；
    ``vertical_track_error_m`` 与 ``distance_m`` 均为水平最近距离（米）。
    输入索引原样作为输出时间索引，存在的 ``h/Q/ns`` 字段会被带回。
    """
    required = {"lon", "lat"}
    missing = required - set(trajectory.columns)
    if missing:
        raise ValueError(f"trajectory is missing required columns: {sorted(missing)}")
    forward = Transformer.from_crs("EPSG:4326", f"EPSG:{track.epsg}", always_xy=True)
    inverse = Transformer.from_crs(f"EPSG:{track.epsg}", "EPSG:4326", always_xy=True)
    point_e, point_n = forward.transform(
        trajectory["lon"].astype(float).tolist(),
        trajectory["lat"].astype(float).tolist(),
    )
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
        proj_lon, proj_lat = inverse.transform(
            float(projected_e[segment_index]),
            float(projected_n[segment_index]),
        )
        official_station = track.station_m[segment_index] + t * (
            track.station_m[segment_index + 1] - track.station_m[segment_index]
        )
        cross = dx[segment_index] * (north - projected_n[segment_index]) - dy[segment_index] * (
            east - projected_e[segment_index]
        )
        signed_distance = 0.0 if abs(cross) <= 1e-12 else float(
            np.copysign(distance[segment_index], cross)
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
            "signed_cross_track_m": signed_distance,
            "cross_side": "on" if signed_distance == 0.0 else ("left" if signed_distance > 0.0 else "right"),
        }
        for column in ("h", "Q", "ns"):
            if hasattr(source, column):
                row[column] = getattr(source, column)
        rows.append(row)
    return pd.DataFrame(rows).set_index("time")


def unwrap_closed_station(station, origin_station_m: float, loop_length_m: float) -> np.ndarray:
    """将闭环 ``[0, L]`` 里程展开为相对起点的连续有符号里程。

    相邻里程差先归一到 ``[-L/2, L/2)``，因此跨越零点不会产生约一整圈的
    假跳变；算法假设相邻历元真实移动不超过半圈。返回值单位与输入一致（米）。
    """
    station = np.asarray(station, dtype=float)
    if station.ndim != 1 or len(station) == 0 or loop_length_m <= 0.0:
        raise ValueError("station must be a non-empty vector and loop length must be positive")
    relative = np.empty(len(station), dtype=float)
    relative[0] = ((station[0] - origin_station_m + loop_length_m / 2.0) % loop_length_m) - loop_length_m / 2.0
    for index in range(1, len(station)):
        step = ((station[index] - station[index - 1] + loop_length_m / 2.0) % loop_length_m) - loop_length_m / 2.0
        relative[index] = relative[index - 1] + step
    return relative
