from dataclasses import dataclass
from typing import Sequence

import numpy as np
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
