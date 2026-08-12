"""把普通轨迹或 RTKLIB 解算结果导出为 Google Earth KML。

输入可以是经纬度轨迹、ECEF XYZ 轨迹、RTKLIB LLH 结果，或相对某个
原点的 ENU baseline 结果。模块负责格式识别、状态筛选、坐标转换、按时间/
空间断点分段和 KML 写出。KML 坐标顺序始终为 ``lon,lat,alt``。
"""

import math
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape

from .trajectory import is_ecef_track_file, load_ecef_track, load_track


# WGS84 椭球常量；ECEF、ENU 和高程的长度单位统一为米。
WGS84_A = 6378137.0
WGS84_F = 1.0 / 298.257223563
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)


TimedCoordinate = Tuple[datetime, float, float, float]
TimedStatusCoordinate = Tuple[datetime, float, float, float, str]
StatusSegment = Tuple[str, List[Tuple[float, float, float]]]


# RTKLIB Q 状态与 KML 样式映射。KML 颜色采用 aabbggrr 顺序。
STATUS_MAP = {"fix": 1, "float": 2, "single": 5}
Q_TO_STATUS = {1: "fix", 2: "float", 5: "single"}
STATUS_STYLES = {
    "fix": ("fixStyle", "ff00ff00"),
    "float": ("floatStyle", "ff00ffff"),
    "single": ("singleStyle", "ff0000ff"),
    "other": ("otherStyle", "ff808080"),
}


def load_track_for_kml(
    path: str,
    input_format: str = "auto",
    origin_lat: Optional[float] = None,
    origin_lon: Optional[float] = None,
    origin_alt: float = 0.0,
    status_filter: str = "all",
) -> List[Tuple[float, float, float]]:
    """自动读取轨迹并统一返回 ``(lon, lat, alt)`` 坐标。

    ``input_format`` 可强制为普通 ``track`` 或 RTK 解算 ``rtk``。ENU 解算
    是相对坐标，必须提供原点纬度、经度和可选高程；LLH/ECEF 不需要原点。
    ``status_filter`` 仅筛选 RTKLIB Q 状态，过滤后少于 2 点会报错。
    """
    if input_format not in {"auto", "track", "rtk"}:
        raise ValueError("input_format must be one of: auto, track, rtk")
    if status_filter not in {"all", "fix", "float", "single"}:
        raise ValueError("status_filter must be one of: all, fix, float, single")

    solution_kind = detect_rtk_solution_kind(path) if input_format in {"auto", "rtk"} else None
    if input_format == "rtk" and solution_kind is None:
        raise ValueError("RTK input selected but file does not look like a RTK solution file")
    if solution_kind == "enu":
        if origin_lat is None or origin_lon is None:
            raise ValueError("origin_lat and origin_lon are required for ENU RTK solution input")
        return load_rtk_solution_for_kml(path, origin_lat, origin_lon, origin_alt, status_filter)
    if solution_kind == "llh":
        return load_llh_solution_for_kml(path, status_filter)

    if is_ecef_track_file(path):
        _, rows = load_ecef_track(path)
        return [ecef_to_geodetic(row.x, row.y, row.z) for row in rows]

    points = load_track(path)
    return [(point.lon, point.lat, point.alt) for point in points]


def is_rtk_solution_file(path: str) -> bool:
    """判断文件能否识别为 RTKLIB ENU 或 LLH 解算结果。"""
    return detect_rtk_solution_kind(path) is not None


def detect_rtk_solution_kind(path: str) -> Optional[str]:
    """识别 RTKLIB 结果坐标类型，返回 ``enu``、``llh`` 或 ``None``。

    优先读取百分号表头；没有描述表头时，用日期/时间列和坐标数值范围推断。
    因启发式判断无法覆盖任意自定义格式，重要数据建议保留 RTKLIB 原表头。
    """
    raw_lines = Path(path).read_text(encoding="utf-8").splitlines()
    for raw_line in raw_lines:
        line = raw_line.strip().lower()
        if not line.startswith("%"):
            continue
        if "e/n/u-baseline" in line:
            return "enu"
        if "lat/lon/height" in line:
            return "llh"

    # Fallback heuristic when no header descriptor exists.
    for raw_line in raw_lines:
        line = raw_line.strip()
        if not line or line.startswith("%"):
            continue
        parts = line.split()
        if len(parts) < 6 or "/" not in parts[0] or ":" not in parts[1]:
            return None
        try:
            v2 = float(parts[2])
            v3 = float(parts[3])
            float(parts[4])
            int(float(parts[5]))
        except ValueError:
            return None
        if abs(v2) <= 90 and abs(v3) <= 180:
            return "llh"
        return "enu"
    return None


def _iter_solution_rows(path: str):
    """逐行产生满足日期、时间、三坐标和 Q 状态结构的 RTKLIB 字段。"""
    for raw_line in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("%"):
            continue
        parts = line.split()
        if len(parts) < 6:
            continue
        if "/" not in parts[0] or ":" not in parts[1]:
            continue
        try:
            float(parts[2])  # reserved for coordinate-1
            float(parts[3])  # reserved for coordinate-2
            float(parts[4])  # reserved for coordinate-3
            int(float(parts[5]))  # Q
        except ValueError:
            continue
        yield parts


def _iter_solution_rows_with_dt(path: str):
    """在有效 RTKLIB 行上继续解析时间，产生 ``(datetime, fields)``。"""
    for parts in _iter_solution_rows(path):
        try:
            dt = datetime.strptime(f"{parts[0]} {parts[1]}", "%Y/%m/%d %H:%M:%S.%f")
        except ValueError:
            continue
        yield dt, parts


def load_rtk_solution_for_kml(
    path: str,
    origin_lat: float,
    origin_lon: float,
    origin_alt: float = 0.0,
    status_filter: str = "all",
) -> List[Tuple[float, float, float]]:
    """将 ENU baseline 叠加到 LLH 原点并返回 KML 坐标。

    E/N/U 分别指东、北、天，单位为米。计算路径为原点 LLH → ECEF，
    ENU 旋转并平移到 ECEF，再转回经纬高。
    """
    x0, y0, z0 = geodetic_to_ecef(origin_lon, origin_lat, origin_alt)

    coordinates: List[Tuple[float, float, float]] = []
    for parts in _iter_solution_rows(path):
        try:
            e = float(parts[2])
            n = float(parts[3])
            u = float(parts[4])
            q = int(float(parts[5]))
        except ValueError:
            continue

        if status_filter != "all" and q != STATUS_MAP[status_filter]:
            continue

        x, y, z = enu_to_ecef(e, n, u, origin_lat, origin_lon, x0, y0, z0)
        coordinates.append(ecef_to_geodetic(x, y, z))

    if len(coordinates) < 2:
        raise ValueError("RTK solution input has fewer than 2 valid points after filtering")
    return coordinates


def load_llh_solution_for_kml(path: str, status_filter: str = "all") -> List[Tuple[float, float, float]]:
    """读取 RTKLIB LLH 结果，并把 ``lat,lon,h`` 调整为 KML 所需顺序。"""
    coordinates: List[Tuple[float, float, float]] = []
    for parts in _iter_solution_rows(path):
        try:
            lat = float(parts[2])
            lon = float(parts[3])
            alt = float(parts[4])
            q = int(float(parts[5]))
        except ValueError:
            continue
        if status_filter != "all" and q != STATUS_MAP[status_filter]:
            continue
        coordinates.append((lon, lat, alt))

    if len(coordinates) < 2:
        raise ValueError("LLH solution input has fewer than 2 valid points after filtering")
    return coordinates


def load_track_segments_for_kml(
    path: str,
    input_format: str = "auto",
    origin_lat: Optional[float] = None,
    origin_lon: Optional[float] = None,
    origin_alt: float = 0.0,
    status_filter: str = "all",
    break_gap_sec: float = 2.0,
    break_distance_m: float = 200.0,
) -> List[List[Tuple[float, float, float]]]:
    """读取轨迹并按时间间隔或空间跳变拆分为多条 KML 线段。

    ``break_gap_sec`` 单位为秒，``break_distance_m`` 单位为米；设为不大于
    0 可关闭对应断点规则。普通无时间轨迹不会拆分。
    """
    if input_format not in {"auto", "track", "rtk"}:
        raise ValueError("input_format must be one of: auto, track, rtk")

    solution_kind = detect_rtk_solution_kind(path) if input_format in {"auto", "rtk"} else None
    if solution_kind == "enu":
        if origin_lat is None or origin_lon is None:
            raise ValueError("origin_lat and origin_lon are required for ENU RTK solution input")
        entries = load_rtk_solution_entries_for_kml(path, origin_lat, origin_lon, origin_alt, status_filter)
        return split_timed_coordinates(entries, break_gap_sec, break_distance_m)
    if solution_kind == "llh":
        entries = load_llh_solution_entries_for_kml(path, status_filter)
        return split_timed_coordinates(entries, break_gap_sec, break_distance_m)

    return [load_track_for_kml(path, input_format, origin_lat, origin_lon, origin_alt, status_filter)]


def load_track_status_segments_for_kml(
    path: str,
    input_format: str = "auto",
    origin_lat: Optional[float] = None,
    origin_lon: Optional[float] = None,
    origin_alt: float = 0.0,
    status_filter: str = "all",
    break_gap_sec: float = 2.0,
    break_distance_m: float = 200.0,
) -> List[StatusSegment]:
    """读取 RTK 结果，并同时按断点和 Q 状态变化拆分着色线段。"""
    if input_format not in {"auto", "track", "rtk"}:
        raise ValueError("input_format must be one of: auto, track, rtk")
    if status_filter not in {"all", "fix", "float", "single"}:
        raise ValueError("status_filter must be one of: all, fix, float, single")

    solution_kind = detect_rtk_solution_kind(path) if input_format in {"auto", "rtk"} else None
    if solution_kind == "enu":
        if origin_lat is None or origin_lon is None:
            raise ValueError("origin_lat and origin_lon are required for ENU RTK solution input")
        entries = load_rtk_solution_status_entries_for_kml(path, origin_lat, origin_lon, origin_alt, status_filter)
        return split_timed_status_coordinates(entries, break_gap_sec, break_distance_m)
    if solution_kind == "llh":
        entries = load_llh_solution_status_entries_for_kml(path, status_filter)
        return split_timed_status_coordinates(entries, break_gap_sec, break_distance_m)

    raise ValueError("Status color export requires RTK solution input (ENU or LLH)")


def load_rtk_solution_entries_for_kml(
    path: str,
    origin_lat: float,
    origin_lon: float,
    origin_alt: float = 0.0,
    status_filter: str = "all",
) -> List[TimedCoordinate]:
    """读取 ENU 解算并保留时间，供断点检测使用。"""
    x0, y0, z0 = geodetic_to_ecef(origin_lon, origin_lat, origin_alt)

    entries: List[TimedCoordinate] = []
    for dt, parts in _iter_solution_rows_with_dt(path):
        try:
            e = float(parts[2])
            n = float(parts[3])
            u = float(parts[4])
            q = int(float(parts[5]))
        except ValueError:
            continue
        if status_filter != "all" and q != STATUS_MAP[status_filter]:
            continue
        x, y, z = enu_to_ecef(e, n, u, origin_lat, origin_lon, x0, y0, z0)
        lon, lat, alt = ecef_to_geodetic(x, y, z)
        entries.append((dt, lon, lat, alt))

    if len(entries) < 2:
        raise ValueError("RTK solution input has fewer than 2 valid points after filtering")
    return entries


def load_llh_solution_entries_for_kml(path: str, status_filter: str = "all") -> List[TimedCoordinate]:
    """读取带时间的 LLH 解算记录，统一坐标为 ``lon,lat,alt``。"""
    entries: List[TimedCoordinate] = []
    for dt, parts in _iter_solution_rows_with_dt(path):
        try:
            lat = float(parts[2])
            lon = float(parts[3])
            alt = float(parts[4])
            q = int(float(parts[5]))
        except ValueError:
            continue
        if status_filter != "all" and q != STATUS_MAP[status_filter]:
            continue
        entries.append((dt, lon, lat, alt))

    if len(entries) < 2:
        raise ValueError("LLH solution input has fewer than 2 valid points after filtering")
    return entries


def load_rtk_solution_status_entries_for_kml(
    path: str,
    origin_lat: float,
    origin_lon: float,
    origin_alt: float = 0.0,
    status_filter: str = "all",
) -> List[TimedStatusCoordinate]:
    """读取带时间和文字状态的 ENU 解算记录。未知 Q 状态标为 ``other``。"""
    x0, y0, z0 = geodetic_to_ecef(origin_lon, origin_lat, origin_alt)
    entries: List[TimedStatusCoordinate] = []
    for dt, parts in _iter_solution_rows_with_dt(path):
        try:
            e = float(parts[2])
            n = float(parts[3])
            u = float(parts[4])
            q = int(float(parts[5]))
        except ValueError:
            continue
        if status_filter != "all" and q != STATUS_MAP[status_filter]:
            continue
        x, y, z = enu_to_ecef(e, n, u, origin_lat, origin_lon, x0, y0, z0)
        lon, lat, alt = ecef_to_geodetic(x, y, z)
        entries.append((dt, lon, lat, alt, Q_TO_STATUS.get(q, "other")))

    if len(entries) < 2:
        raise ValueError("RTK solution input has fewer than 2 valid points after filtering")
    return entries


def load_llh_solution_status_entries_for_kml(
    path: str,
    status_filter: str = "all",
) -> List[TimedStatusCoordinate]:
    """读取带时间和文字状态的 LLH 解算记录。"""
    entries: List[TimedStatusCoordinate] = []
    for dt, parts in _iter_solution_rows_with_dt(path):
        try:
            lat = float(parts[2])
            lon = float(parts[3])
            alt = float(parts[4])
            q = int(float(parts[5]))
        except ValueError:
            continue
        if status_filter != "all" and q != STATUS_MAP[status_filter]:
            continue
        entries.append((dt, lon, lat, alt, Q_TO_STATUS.get(q, "other")))

    if len(entries) < 2:
        raise ValueError("LLH solution input has fewer than 2 valid points after filtering")
    return entries


def split_timed_coordinates(
    entries: Sequence[TimedCoordinate],
    break_gap_sec: float = 2.0,
    break_distance_m: float = 200.0,
) -> List[List[Tuple[float, float, float]]]:
    """在时间中断或水平距离突跳处切断坐标序列。

    每段至少保留 2 点；孤立点会被丢弃。如果切分后没有可画线段则报错。
    """
    if not entries:
        return []

    segments: List[List[Tuple[float, float, float]]] = []
    current: List[Tuple[float, float, float]] = [(entries[0][1], entries[0][2], entries[0][3])]
    prev_dt, prev_lon, prev_lat, _ = entries[0]
    for dt, lon, lat, alt in entries[1:]:
        gap_sec = (dt - prev_dt).total_seconds()
        jump_m = _approx_distance_m(prev_lon, prev_lat, lon, lat)
        should_break = False
        if break_gap_sec > 0 and gap_sec > break_gap_sec:
            should_break = True
        if break_distance_m > 0 and jump_m > break_distance_m:
            should_break = True

        if should_break:
            if len(current) >= 2:
                segments.append(current)
            current = [(lon, lat, alt)]
        else:
            current.append((lon, lat, alt))

        prev_dt, prev_lon, prev_lat = dt, lon, lat

    if len(current) >= 2:
        segments.append(current)
    if not segments:
        raise ValueError("All segments are too short after split")
    return segments


def split_timed_status_coordinates(
    entries: Sequence[TimedStatusCoordinate],
    break_gap_sec: float = 2.0,
    break_distance_m: float = 200.0,
) -> List[StatusSegment]:
    """同时按时间、距离和解状态切分轨迹。

    仅状态变化而时间/距离连续时，转换顶点会同时放入前后相邻线段，避免
    不同颜色之间出现肉眼可见的缺口。
    """
    if not entries:
        return []

    first_dt, first_lon, first_lat, first_alt, first_status = entries[0]
    segments: List[StatusSegment] = []
    current_status = first_status
    current: List[Tuple[float, float, float]] = [(first_lon, first_lat, first_alt)]
    prev_dt, prev_lon, prev_lat, prev_alt = first_dt, first_lon, first_lat, first_alt

    for dt, lon, lat, alt, status in entries[1:]:
        gap_sec = (dt - prev_dt).total_seconds()
        jump_m = _approx_distance_m(prev_lon, prev_lat, lon, lat)
        gap_break = break_gap_sec > 0 and gap_sec > break_gap_sec
        distance_break = break_distance_m > 0 and jump_m > break_distance_m
        status_break = status != current_status
        should_break = gap_break or distance_break or status_break

        if should_break:
            if len(current) >= 2:
                segments.append((current_status, current))
            current_status = status
            if status_break and not (gap_break or distance_break):
                # Duplicate the transition vertex to avoid dropping short status spans.
                current = [(prev_lon, prev_lat, prev_alt), (lon, lat, alt)]
            else:
                current = [(lon, lat, alt)]
        else:
            current.append((lon, lat, alt))

        prev_dt, prev_lon, prev_lat, prev_alt = dt, lon, lat, alt

    if len(current) >= 2:
        segments.append((current_status, current))
    if not segments:
        raise ValueError("All segments are too short after split")
    return segments


def ecef_to_geodetic(x: float, y: float, z: float) -> Tuple[float, float, float]:
    """将 WGS84 ECEF XYZ（米）迭代转换为 ``lon°, lat°, alt_m``。"""
    lon = _atan2_degrees(y, x)
    p = (x * x + y * y) ** 0.5
    lat = _atan2_radians(z, p * (1.0 - WGS84_E2))

    for _ in range(8):
        sin_lat = math.sin(lat)
        n = WGS84_A / (1.0 - WGS84_E2 * sin_lat * sin_lat) ** 0.5
        alt = p / max(math.cos(lat), 1e-12) - n
        lat = _atan2_radians(z, p * (1.0 - WGS84_E2 * n / (n + alt)))

    sin_lat = math.sin(lat)
    n = WGS84_A / (1.0 - WGS84_E2 * sin_lat * sin_lat) ** 0.5
    alt = p / max(math.cos(lat), 1e-12) - n
    return lon, _degrees(lat), alt


def geodetic_to_ecef(lon: float, lat: float, alt: float) -> Tuple[float, float, float]:
    """将 ``lon°, lat°, alt_m`` 转换为 WGS84 ECEF XYZ（米）。"""
    lon_rad = math.radians(lon)
    lat_rad = math.radians(lat)
    sin_lat = math.sin(lat_rad)
    cos_lat = math.cos(lat_rad)
    sin_lon = math.sin(lon_rad)
    cos_lon = math.cos(lon_rad)
    n = WGS84_A / math.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    x = (n + alt) * cos_lat * cos_lon
    y = (n + alt) * cos_lat * sin_lon
    z = (n * (1.0 - WGS84_E2) + alt) * sin_lat
    return x, y, z


def enu_to_ecef(
    east: float,
    north: float,
    up: float,
    origin_lat: float,
    origin_lon: float,
    x0: float,
    y0: float,
    z0: float,
) -> Tuple[float, float, float]:
    """把原点处 ENU 向量旋转到 ECEF 并叠加原点坐标。

    ``east/north/up`` 和原点 ECEF 坐标均以米为单位；原点经纬度以度为单位。
    """
    lat_rad = math.radians(origin_lat)
    lon_rad = math.radians(origin_lon)
    sin_lat = math.sin(lat_rad)
    cos_lat = math.cos(lat_rad)
    sin_lon = math.sin(lon_rad)
    cos_lon = math.cos(lon_rad)

    x = x0 + (-sin_lon * east) + (-sin_lat * cos_lon * north) + (cos_lat * cos_lon * up)
    y = y0 + (cos_lon * east) + (-sin_lat * sin_lon * north) + (cos_lat * sin_lon * up)
    z = z0 + (cos_lat * north) + (sin_lat * up)
    return x, y, z


def write_kml(
    output_path: str,
    coordinates: Sequence[Tuple[float, float, float]],
    name: str,
    altitude_mode: str = "absolute",
    stride: int = 1,
) -> Path:
    """把单条坐标序列写为 KML；具体采样和写入由 ``write_kml_segments`` 完成。"""
    return write_kml_segments(
        output_path=output_path,
        segments=[list(coordinates)],
        name=name,
        altitude_mode=altitude_mode,
        stride=stride,
    )


def write_kml_segments(
    output_path: str,
    segments: Sequence[Sequence[Tuple[float, float, float]]],
    name: str,
    altitude_mode: str = "absolute",
    stride: int = 1,
) -> Path:
    """写出多段同色 KML 轨迹并返回输出路径。

    ``stride`` 每隔若干点采样一次，但总会补回每段末点。每段至少 2 点；
    同名文件会被覆盖，调用方需要预先创建父目录。
    """
    if stride <= 0:
        raise ValueError("stride must be positive")

    sampled_segments: List[List[Tuple[float, float, float]]] = []
    for segment in segments:
        sampled = list(segment[::stride])
        if segment and sampled and sampled[-1] != segment[-1]:
            sampled.append(segment[-1])
        if len(sampled) >= 2:
            sampled_segments.append(sampled)

    if not sampled_segments:
        raise ValueError("No coordinates to export")

    placemarks = []
    for index, sampled in enumerate(sampled_segments, start=1):
        coordinate_text = "\n".join(
            f"{lon:.10f},{lat:.10f},{alt:.3f}"
            for lon, lat, alt in sampled
        )
        placemarks.append(
            f"""    <Placemark>
      <name>{escape(name)}-{index}</name>
      <styleUrl>#trackStyle</styleUrl>
      <LineString>
        <tessellate>1</tessellate>
        <altitudeMode>{escape(altitude_mode)}</altitudeMode>
        <coordinates>
{coordinate_text}
        </coordinates>
      </LineString>
    </Placemark>"""
        )

    placemark_text = "\n".join(placemarks)
    content = f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <name>{escape(name)}</name>
    <Style id="trackStyle">
      <LineStyle>
        <color>ff00a5ff</color>
        <width>4</width>
      </LineStyle>
    </Style>
{placemark_text}
  </Document>
</kml>
"""
    output = Path(output_path)
    output.write_text(content, encoding="utf-8")
    return output


def write_kml_status_segments(
    output_path: str,
    segments: Sequence[StatusSegment],
    name: str,
    altitude_mode: str = "absolute",
    stride: int = 1,
) -> Path:
    """按 FIX/FLOAT/SINGLE/other 样式写出多段 KML 轨迹。"""
    if stride <= 0:
        raise ValueError("stride must be positive")

    sampled_segments: List[StatusSegment] = []
    for status, segment in segments:
        sampled = list(segment[::stride])
        if segment and sampled and sampled[-1] != segment[-1]:
            sampled.append(segment[-1])
        if len(sampled) >= 2:
            sampled_segments.append((status, sampled))

    if not sampled_segments:
        raise ValueError("No coordinates to export")

    styles = "\n".join(
        (
            f"""    <Style id="{style_id}">
      <LineStyle>
        <color>{color}</color>
        <width>4</width>
      </LineStyle>
    </Style>"""
        )
        for style_id, color in STATUS_STYLES.values()
    )

    placemarks = []
    for index, (status, sampled) in enumerate(sampled_segments, start=1):
        style_id = STATUS_STYLES.get(status, STATUS_STYLES["other"])[0]
        coordinate_text = "\n".join(f"{lon:.10f},{lat:.10f},{alt:.3f}" for lon, lat, alt in sampled)
        placemarks.append(
            f"""    <Placemark>
      <name>{escape(name)}-{index}-{escape(status)}</name>
      <styleUrl>#{style_id}</styleUrl>
      <LineString>
        <tessellate>1</tessellate>
        <altitudeMode>{escape(altitude_mode)}</altitudeMode>
        <coordinates>
{coordinate_text}
        </coordinates>
      </LineString>
    </Placemark>"""
        )

    placemark_text = "\n".join(placemarks)
    content = f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <name>{escape(name)}</name>
{styles}
{placemark_text}
  </Document>
</kml>
"""
    output = Path(output_path)
    output.write_text(content, encoding="utf-8")
    return output


def build_default_kml_output(input_path: str) -> str:
    """把输入文件后缀替换为 ``.kml``，生成默认输出名。"""
    input_file = Path(input_path)
    return str(input_file.with_suffix(".kml"))


def _atan2_degrees(y: float, x: float) -> float:
    """计算 ``atan2(y, x)`` 并直接返回角度值。"""
    return _degrees(_atan2_radians(y, x))


def _atan2_radians(y: float, x: float) -> float:
    """计算保留象限信息的反正切，返回弧度。"""
    return math.atan2(y, x)


def _degrees(value: float) -> float:
    """把弧度转换为角度。"""
    return math.degrees(value)


def _approx_distance_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """用局部等距近似计算两经纬度点的水平距离（米），用于跳点检测。"""
    x = math.radians(lon2 - lon1) * WGS84_A * math.cos(math.radians((lat1 + lat2) * 0.5))
    y = math.radians(lat2 - lat1) * WGS84_A
    return math.hypot(x, y)
