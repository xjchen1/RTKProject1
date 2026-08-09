from dataclasses import dataclass
from typing import Sequence

import numpy as np
import pandas as pd
from pyproj import Transformer

from .map_validation import MapPiece


@dataclass(frozen=True)
class UtmTrack:
    epsg: int
    lon: np.ndarray
    lat: np.ndarray
    easting_m: np.ndarray
    northing_m: np.ndarray
    station_m: np.ndarray
    segment_piece: np.ndarray

    @property
    def loop_length_m(self) -> float:
        return float(self.station_m[-1])


def _official_station(piece: MapPiece, column: int = 4) -> np.ndarray:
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
        }
        for column in ("h", "Q", "ns"):
            if hasattr(source, column):
                row[column] = getattr(source, column)
        rows.append(row)
    return pd.DataFrame(rows).set_index("time")


def unwrap_closed_station(station, origin_station_m: float, loop_length_m: float) -> np.ndarray:
    station = np.asarray(station, dtype=float)
    if station.ndim != 1 or len(station) == 0 or loop_length_m <= 0.0:
        raise ValueError("station must be a non-empty vector and loop length must be positive")
    relative = np.empty(len(station), dtype=float)
    relative[0] = ((station[0] - origin_station_m + loop_length_m / 2.0) % loop_length_m) - loop_length_m / 2.0
    for index in range(1, len(station)):
        step = ((station[index] - station[index - 1] + loop_length_m / 2.0) % loop_length_m) - loop_length_m / 2.0
        relative[index] = relative[index - 1] + step
    return relative
