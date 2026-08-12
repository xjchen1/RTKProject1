"""基于固定 UTM 中心线生成正式速度、圈次和相对里程数据。

这里是正式报告的统一纵向里程口径。所有计算都使用电子地图正式里程列，
而不是轨迹点之间的直线距离或 RTK baseline 长度。
"""

import numpy as np
import pandas as pd

from .utm_map_matching import unwrap_closed_station


def _require_columns(frame: pd.DataFrame, columns, label: str) -> None:
    """校验 DataFrame 非空且包含指定列，错误信息带业务标签。"""
    missing = set(columns) - set(frame.columns)
    if missing:
        raise ValueError(f"{label} is missing required columns: {sorted(missing)}")
    if frame.empty:
        raise ValueError(f"{label} must not be empty")


def compute_official_projected_speed(matched: pd.DataFrame, loop_length_m: float) -> pd.DataFrame:
    """用展开后的正式里程差计算中心线投影速度。

    速度为相邻历元绝对沿线位移除以时间差；时间差不大于 0 或超过 2 秒时
    置为 NaN，避免倒序或数据中断造成虚假速度。输出同时包含 m/s、km/h、
    居中 5 历元中值、时间差、步长和连续里程。
    """
    _require_columns(matched, {"official_station_m"}, "matched")
    station = pd.to_numeric(matched["official_station_m"], errors="raise").to_numpy(dtype=float)
    continuous = unwrap_closed_station(station, float(station[0]), loop_length_m)
    dt_s = matched.index.to_series().diff().dt.total_seconds().to_numpy(dtype=float)
    step_m = np.concatenate([[np.nan], np.abs(np.diff(continuous))])
    speed_mps = step_m / dt_s
    speed_mps[(dt_s <= 0.0) | (dt_s > 2.0)] = np.nan
    speed_kmh = speed_mps * 3.6
    result = pd.DataFrame(
        {
            "projected_speed_mps": speed_mps,
            "projected_speed_kmh": speed_kmh,
            "projected_speed_kmh_5epoch_median": pd.Series(
                speed_kmh, index=matched.index
            ).rolling(5, center=True, min_periods=1).median(),
            "dt_s": dt_s,
            "projected_along_track_step_m": step_m,
            "official_continuous_station_m": continuous,
        },
        index=matched.index,
    )
    for column in ("map_piece", "map_segment_index", "Q"):
        if column in matched.columns:
            result[column] = matched[column]
    return result


def build_official_lap_rows(
    vehicle: str,
    matched: pd.DataFrame,
    common_origin_station_m: float,
    loop_length_m: float,
):
    """生成某辆车第 1–3 圈的正式起始记录。

    所有车辆共用主站正式起点的空间里程作为零点。第 2/3 圈取连续里程
    首次达到 1/2 个闭环长度的历元；未完成对应圈次时不生成该行。
    """
    _require_columns(matched, {"official_station_m"}, "matched")
    station = pd.to_numeric(matched["official_station_m"], errors="raise").to_numpy(dtype=float)
    continuous = unwrap_closed_station(station, common_origin_station_m, loop_length_m)
    rows = [
        {
            "对象": vehicle,
            "圈次": 1,
            "开始时间": matched.index[0].strftime("%Y-%m-%d %H:%M:%S"),
            "累计里程_m": float(continuous[0]),
            "闭合主环线长度_m": float(loop_length_m),
            "说明": "正式运动起点；累计里程公共零点由主站正式起点的空间位置定义",
        }
    ]
    for lap in (2, 3):
        hits = np.flatnonzero(continuous >= (lap - 1) * loop_length_m)
        if len(hits):
            position = int(hits[0])
            rows.append(
                {
                    "对象": vehicle,
                    "圈次": lap,
                    "开始时间": matched.index[position].strftime("%Y-%m-%d %H:%M:%S"),
                    "累计里程_m": float(continuous[position]),
                    "闭合主环线长度_m": float(loop_length_m),
                    "说明": f"从正式里程公共零点起累计超过{lap - 1}圈",
                }
            )
    return rows


def build_official_mileage_detail(
    base_matched: pd.DataFrame,
    rover_matched: pd.DataFrame,
    loop_length_m: float,
) -> pd.DataFrame:
    """按共同历元计算从站相对主站的有符号累计里程差。

    两车均从主站首个共同历元的正式里程展开。``rover-base`` 为正表示从站
    在轨道正方向上领先，负值表示落后。``main_loop_valid_epoch`` 要求两车
    到中心线距离都不超过 5 米；该指标描述沿线位置，不是直线基线长度。
    """
    required = ["official_station_m", "distance_m"]
    _require_columns(base_matched, required, "base_matched")
    _require_columns(rover_matched, required, "rover_matched")
    common = base_matched[required].join(
        rover_matched[required],
        how="inner",
        lsuffix="_base",
        rsuffix="_rover",
    )
    if common.empty:
        raise ValueError("base and rover matched frames have no common epochs")
    origin = float(common["official_station_m_base"].iloc[0])
    base_continuous = unwrap_closed_station(
        common["official_station_m_base"].to_numpy(dtype=float), origin, loop_length_m
    )
    rover_continuous = unwrap_closed_station(
        common["official_station_m_rover"].to_numpy(dtype=float), origin, loop_length_m
    )
    detail = pd.DataFrame(index=common.index)
    detail["base_official_station_m"] = common["official_station_m_base"]
    detail["rover_official_station_m"] = common["official_station_m_rover"]
    detail["base_common_station_m"] = base_continuous
    detail["rover_common_station_m"] = rover_continuous
    detail["signed_mileage_diff_m"] = rover_continuous - base_continuous
    detail["abs_mileage_diff_m"] = detail["signed_mileage_diff_m"].abs()
    detail["base_vertical_track_error_m"] = common["distance_m_base"]
    detail["rover_vertical_track_error_m"] = common["distance_m_rover"]
    detail["main_loop_valid_epoch"] = (
        (detail["base_vertical_track_error_m"] <= 5.0)
        & (detail["rover_vertical_track_error_m"] <= 5.0)
    )
    return detail
