import math
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple


EARTH_RADIUS_M = 6378137.0


@dataclass
class TrajectoryPoint:
    lon: float
    lat: float
    alt: float
    time_text: str


@dataclass
class EcefTrackRow:
    prefix_columns: List[str]
    x: float
    y: float
    z: float
    suffix_columns: List[str]


ECEF_HEADER_PREFIX = "WN dSOW PosX(m) PosY(m) PosZ(m)"


def is_ecef_track_file(path: str) -> bool:
    for raw_line in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        return line.startswith(ECEF_HEADER_PREFIX)
    return False


def load_track(path: str) -> List[TrajectoryPoint]:
    points: List[TrajectoryPoint] = []
    for raw_line in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("%"):
            continue
        parts = line.split()
        if len(parts) < 4:
            raise ValueError(f"Invalid track row: {raw_line}")
        points.append(
            TrajectoryPoint(
                lon=float(parts[0]),
                lat=float(parts[1]),
                alt=float(parts[2]),
                time_text=parts[3],
            )
        )
    if len(points) < 2:
        raise ValueError("Track must contain at least 2 valid points")
    return points


def load_ecef_track(path: str) -> Tuple[str, List[EcefTrackRow]]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    if not lines:
        raise ValueError("Track file is empty")

    header = lines[0].strip()
    if not header.startswith(ECEF_HEADER_PREFIX):
        raise ValueError("Not an ECEF trajectory file")

    rows: List[EcefTrackRow] = []
    for raw_line in lines[1:]:
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 14:
            raise ValueError(f"Invalid ECEF track row: {raw_line}")
        rows.append(
            EcefTrackRow(
                prefix_columns=parts[:2],
                x=float(parts[2]),
                y=float(parts[3]),
                z=float(parts[4]),
                suffix_columns=parts[5:],
            )
        )
    if len(rows) < 2:
        raise ValueError("Track must contain at least 2 valid points")
    return header, rows


def generate_following_track(
    points: Sequence[TrajectoryPoint],
    baseline_m: float,
    relation: str = "behind",
    closed_loop: Optional[bool] = None,
) -> List[TrajectoryPoint]:
    if baseline_m <= 0:
        raise ValueError("baseline_m must be positive")
    if relation not in {"behind", "ahead"}:
        raise ValueError("relation must be 'behind' or 'ahead'")
    if closed_loop is None:
        closed_loop = is_closed_loop(points)

    xy_points = _local_xy_sequence(points)
    cumulative_lengths, segment_lengths, total_length = _build_path_lengths(xy_points, closed_loop)
    if total_length <= 0:
        raise ValueError("Track length must be positive")

    shift_m = -baseline_m if relation == "behind" else baseline_m
    origin_lon = points[0].lon
    origin_lat = points[0].lat
    cos_origin_lat = math.cos(math.radians(origin_lat))

    generated: List[TrajectoryPoint] = []
    for source_point, current_s in zip(points, cumulative_lengths):
        target_s = _normalize_path_position(current_s + shift_m, total_length, closed_loop)
        segment_index, ratio = _locate_segment(target_s, cumulative_lengths, segment_lengths, closed_loop)
        ratio = max(0.0, min(1.0, ratio))
        start_point = points[segment_index]
        end_index = (segment_index + 1) % len(points) if closed_loop else min(segment_index + 1, len(points) - 1)
        end_point = points[end_index]
        start_xy = xy_points[segment_index]
        end_xy = xy_points[end_index]

        target_x = start_xy[0] + ratio * (end_xy[0] - start_xy[0])
        target_y = start_xy[1] + ratio * (end_xy[1] - start_xy[1])
        target_alt = start_point.alt + ratio * (end_point.alt - start_point.alt)
        target_lon, target_lat = _from_local_xy(target_x, target_y, origin_lon, origin_lat, cos_origin_lat)

        generated.append(
            TrajectoryPoint(
                lon=target_lon,
                lat=target_lat,
                alt=target_alt,
                time_text=source_point.time_text,
            )
        )
    return generated


def generate_following_ecef_track(
    rows: Sequence[EcefTrackRow],
    baseline_m: float,
    relation: str = "behind",
    closed_loop: Optional[bool] = None,
) -> List[EcefTrackRow]:
    if baseline_m <= 0:
        raise ValueError("baseline_m must be positive")
    if relation not in {"behind", "ahead"}:
        raise ValueError("relation must be 'behind' or 'ahead'")
    if closed_loop is None:
        closed_loop = is_closed_loop_xyz([(row.x, row.y, row.z) for row in rows])

    xyz_points = [(row.x, row.y, row.z) for row in rows]
    cumulative_lengths, segment_lengths, total_length = _build_path_lengths_xyz(xyz_points, closed_loop)
    if total_length <= 0:
        raise ValueError("Track length must be positive")

    shift_m = -baseline_m if relation == "behind" else baseline_m

    generated: List[EcefTrackRow] = []
    for source_row, current_s in zip(rows, cumulative_lengths):
        target_s = _normalize_path_position(current_s + shift_m, total_length, closed_loop)
        segment_index, ratio = _locate_segment(target_s, cumulative_lengths, segment_lengths, closed_loop)
        ratio = max(0.0, min(1.0, ratio))

        start_row = rows[segment_index]
        end_index = (segment_index + 1) % len(rows) if closed_loop else min(segment_index + 1, len(rows) - 1)
        end_row = rows[end_index]

        generated.append(
            EcefTrackRow(
                prefix_columns=list(source_row.prefix_columns),
                x=start_row.x + ratio * (end_row.x - start_row.x),
                y=start_row.y + ratio * (end_row.y - start_row.y),
                z=start_row.z + ratio * (end_row.z - start_row.z),
                suffix_columns=list(source_row.suffix_columns),
            )
        )

    return generated


def is_closed_loop(points: Sequence[TrajectoryPoint], closure_factor: float = 3.0) -> bool:
    if len(points) < 3:
        return False
    xy_points = _local_xy_sequence(points)
    step_lengths = [
        math.hypot(x2 - x1, y2 - y1)
        for (x1, y1), (x2, y2) in zip(xy_points, xy_points[1:])
    ]
    valid_steps = [step for step in step_lengths if step > 1e-6]
    if not valid_steps:
        return False
    typical_step = sorted(valid_steps)[len(valid_steps) // 2]
    start_x, start_y = xy_points[0]
    end_x, end_y = xy_points[-1]
    closure_distance = math.hypot(end_x - start_x, end_y - start_y)
    return closure_distance <= closure_factor * typical_step


def is_closed_loop_xyz(points: Sequence[Tuple[float, float, float]], closure_factor: float = 3.0) -> bool:
    if len(points) < 3:
        return False
    step_lengths = [
        math.dist(points[index], points[index + 1])
        for index in range(len(points) - 1)
    ]
    valid_steps = [step for step in step_lengths if step > 1e-6]
    if not valid_steps:
        return False
    typical_step = sorted(valid_steps)[len(valid_steps) // 2]
    closure_distance = math.dist(points[0], points[-1])
    return closure_distance <= closure_factor * typical_step


def save_track(path: str, points: Sequence[TrajectoryPoint]) -> Path:
    lines = [
        f"{point.lon:.10f}\t{point.lat:.10f}\t{point.alt:.3f}\t{point.time_text}"
        for point in points
    ]
    output = Path(path)
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output


def save_ecef_track(path: str, header: str, rows: Sequence[EcefTrackRow]) -> Path:
    lines = [header]
    lines.extend(
        " ".join(
            row.prefix_columns
            + [f"{row.x:.15e}", f"{row.y:.15e}", f"{row.z:.15e}"]
            + row.suffix_columns
        )
        for row in rows
    )
    output = Path(path)
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output


def build_track_summary(
    input_path: str,
    output_path: str,
    baseline_m: float,
    relation: str,
    point_count: int,
    closed_loop: bool,
) -> dict:
    return {
        "input": str(Path(input_path).resolve()),
        "output": str(Path(output_path).resolve()),
        "epochs": point_count,
        "baseline_m": float(baseline_m),
        "relation": relation,
        "closed_loop": closed_loop,
    }


def _build_path_lengths(
    xy_points: Sequence[Tuple[float, float]],
    closed_loop: bool,
) -> Tuple[List[float], List[float], float]:
    cumulative_lengths: List[float] = [0.0]
    segment_lengths: List[float] = []

    for index in range(len(xy_points) - 1):
        length = math.hypot(
            xy_points[index + 1][0] - xy_points[index][0],
            xy_points[index + 1][1] - xy_points[index][1],
        )
        segment_lengths.append(length)
        cumulative_lengths.append(cumulative_lengths[-1] + length)

    total_length = cumulative_lengths[-1]
    if closed_loop:
        closing_length = math.hypot(
            xy_points[0][0] - xy_points[-1][0],
            xy_points[0][1] - xy_points[-1][1],
        )
        segment_lengths.append(closing_length)
        total_length += closing_length

    return cumulative_lengths, segment_lengths, total_length


def _build_path_lengths_xyz(
    xyz_points: Sequence[Tuple[float, float, float]],
    closed_loop: bool,
) -> Tuple[List[float], List[float], float]:
    cumulative_lengths: List[float] = [0.0]
    segment_lengths: List[float] = []

    for index in range(len(xyz_points) - 1):
        length = math.dist(xyz_points[index], xyz_points[index + 1])
        segment_lengths.append(length)
        cumulative_lengths.append(cumulative_lengths[-1] + length)

    total_length = cumulative_lengths[-1]
    if closed_loop:
        closing_length = math.dist(xyz_points[-1], xyz_points[0])
        segment_lengths.append(closing_length)
        total_length += closing_length

    return cumulative_lengths, segment_lengths, total_length


def _normalize_path_position(position_m: float, total_length: float, closed_loop: bool) -> float:
    if closed_loop:
        return position_m % total_length
    if position_m <= 0:
        return 0.0
    if position_m >= total_length:
        return total_length
    return position_m


def _locate_segment(
    target_s: float,
    cumulative_lengths: Sequence[float],
    segment_lengths: Sequence[float],
    closed_loop: bool,
) -> Tuple[int, float]:
    if not closed_loop and target_s >= cumulative_lengths[-1]:
        return len(cumulative_lengths) - 2, 1.0

    if closed_loop and target_s >= cumulative_lengths[-1]:
        segment_index = len(segment_lengths) - 1
        segment_start = cumulative_lengths[-1]
    else:
        segment_index = max(0, bisect_right(cumulative_lengths, target_s) - 1)
        segment_start = cumulative_lengths[segment_index]

    segment_length = segment_lengths[segment_index]
    if segment_length <= 1e-9:
        return segment_index % len(cumulative_lengths), 0.0

    return segment_index % len(cumulative_lengths), (target_s - segment_start) / segment_length


def _to_local_xy(
    point: TrajectoryPoint,
    origin_lon: float,
    origin_lat: float,
    cos_origin_lat: float,
) -> Tuple[float, float]:
    dlon = math.radians(point.lon - origin_lon)
    dlat = math.radians(point.lat - origin_lat)
    x = EARTH_RADIUS_M * dlon * cos_origin_lat
    y = EARTH_RADIUS_M * dlat
    return x, y


def _from_local_xy(
    x: float,
    y: float,
    origin_lon: float,
    origin_lat: float,
    cos_origin_lat: float,
) -> Tuple[float, float]:
    lon = origin_lon + math.degrees(x / (EARTH_RADIUS_M * cos_origin_lat))
    lat = origin_lat + math.degrees(y / EARTH_RADIUS_M)
    return lon, lat


def _local_xy_sequence(points: Sequence[TrajectoryPoint]) -> List[Tuple[float, float]]:
    origin_lat_rad = math.radians(points[0].lat)
    cos_origin_lat = math.cos(origin_lat_rad)
    if abs(cos_origin_lat) < 1e-12:
        raise ValueError("Track latitude is too close to the poles")
    return [_to_local_xy(point, points[0].lon, points[0].lat, cos_origin_lat) for point in points]
