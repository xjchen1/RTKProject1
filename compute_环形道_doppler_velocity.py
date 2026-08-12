# -*- coding: utf-8 -*-
"""估计三车 GPS L1 Doppler 速度，并与位置差分速度比较。

脚本使用 RINEX D1C/S1C 和 GPS 广播星历。已有接收机位置只提供视线几何的
线性化点，速度与接收机钟漂由每个历元的 Doppler 方程最小二乘独立求解。

常用调整区：``START/END`` 为正式时间窗；``OBS_FILES``、``GPS_NAV`` 和三类
结果路径可随数据位置调整。SNR 30 dB-Hz、仰角 15°、至少 5 颗卫星是当前
质量门槛，修改会改变有效率和速度统计口径。
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from pathlib import Path

import georinex as gr
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.map_validation import (  # noqa: E402
    filter_time_range,
    fuse_baseline_with_base,
    load_baseline_solution,
    load_llh_solution,
    llh_to_ecef,
)


START = "2026-04-16 07:11:31"
END = "2026-04-16 07:45:00"

DATA_DIR = ROOT / "data" / "环形道"
RESULT_DIR = ROOT / "outputs" / "环形道" / "results"
REPORT_DIR = ROOT / "outputs" / "环形道" / "reports" / "map_validation"
FIG_DIR = ROOT / "outputs" / "环形道" / "figures" / "map_validation"

BASE_SINGLE_POS = RESULT_DIR / "rtk_absolute" / "主站_RTK绝对轨迹.pos"
BASELINE_1 = RESULT_DIR / "主站_从站1_全程_0700_0745_ON.dat"
BASELINE_2 = RESULT_DIR / "主站_从站2_全程_0700_0745_ON.dat"

GPS_NAV = DATA_DIR / "环形道主站原始数据NMNE17310001U_2026-04-16_07-48-56.26N"
OBS_FILES = {
    "主站": DATA_DIR / "环形道主站原始数据NMNE17310001U_2026-04-16_07-48-56.26O",
    "从站1": DATA_DIR / "环形道从站1原始数据NMPM17510019U_2026-04-16_07-46-12.26O",
    "从站2": DATA_DIR / "环形道从站2原始数据NMPM17490017E_2026-04-16_07-45-50.26O",
}

SPEED_CSV = {
    "主站": REPORT_DIR / "主站_速度时间序列.csv",
    "从站1": REPORT_DIR / "从站1_速度时间序列.csv",
    "从站2": REPORT_DIR / "从站2_速度时间序列.csv",
}

# GPS 广播星历模型常量：MU(m³/s²)、地球自转角速度(rad/s)、光速(m/s)。
MU = 3.986005e14
OMEGA_E = 7.2921151467e-5
C = 299792458.0
GPS_L1_HZ = 1575.42e6
GPS_L1_WAVELENGTH_M = C / GPS_L1_HZ
GPS_EPOCH = pd.Timestamp("1980-01-06 00:00:00")


@dataclass
class Eph:
    """单颗 GPS 卫星的一组广播星历：卫星号、参考时刻和数值字段。"""

    sv: str
    toc: pd.Timestamp
    values: dict[str, float]


def gps_tow(timestamp: pd.Timestamp) -> float:
    """将时间转换为 GPS 周内秒，范围为 ``[0, 604800)``。"""
    seconds = (timestamp - GPS_EPOCH).total_seconds()
    return seconds % 604800.0


def wrap_gps_seconds(seconds: float) -> float:
    """把星历时间差归一到正负半周，处理周界回绕。"""
    if seconds > 302400.0:
        seconds -= 604800.0
    elif seconds < -302400.0:
        seconds += 604800.0
    return seconds


def build_eph_index(nav_path: Path) -> dict[str, list[Eph]]:
    """读取导航文件，按卫星号建立按 toc 排序的广播星历索引。"""
    nav = gr.load(nav_path)
    eph_by_sv: dict[str, list[Eph]] = {}
    frame = nav.to_dataframe().reset_index()
    frame = frame[frame["sqrtA"].notna()].copy()
    for _, row in frame.iterrows():
        values = {name: float(row[name]) for name in nav.data_vars if name in row and pd.notna(row[name])}
        eph_by_sv.setdefault(str(row["sv"]), []).append(Eph(str(row["sv"]), pd.Timestamp(row["time"]), values))
    for records in eph_by_sv.values():
        records.sort(key=lambda item: item.toc)
    return eph_by_sv


def select_eph(records: list[Eph], tow: float) -> Eph | None:
    """选择 Toe 与历元最近且相差不超过 4 小时的星历。"""
    if not records:
        return None
    best = None
    best_abs_dt = float("inf")
    for eph in records:
        toe = eph.values.get("Toe")
        if toe is None:
            continue
        dt = abs(wrap_gps_seconds(tow - toe))
        if dt < best_abs_dt:
            best = eph
            best_abs_dt = dt
    if best is None or best_abs_dt > 14400.0:
        return None
    return best


def solve_kepler(mean_anomaly: float, eccentricity: float) -> float:
    """固定迭代 12 次求偏近点角，角度单位为弧度。"""
    eccentric_anomaly = mean_anomaly
    for _ in range(12):
        eccentric_anomaly = mean_anomaly + eccentricity * math.sin(eccentric_anomaly)
    return eccentric_anomaly


def satellite_position_ecef(eph: Eph, tow: float) -> np.ndarray:
    """按 GPS 广播星历模型计算卫星 ECEF 位置（米）。"""
    v = eph.values
    toe = v["Toe"]
    tk = wrap_gps_seconds(tow - toe)
    sqrt_a = v["sqrtA"]
    a = sqrt_a * sqrt_a
    mean_motion = math.sqrt(MU / (a**3)) + v["DeltaN"]
    mean_anomaly = v["M0"] + mean_motion * tk
    eccentricity = v["Eccentricity"]
    eccentric_anomaly = solve_kepler(mean_anomaly, eccentricity)
    true_anomaly = math.atan2(
        math.sqrt(1.0 - eccentricity * eccentricity) * math.sin(eccentric_anomaly),
        math.cos(eccentric_anomaly) - eccentricity,
    )
    phi = true_anomaly + v["omega"]
    sin_2phi = math.sin(2.0 * phi)
    cos_2phi = math.cos(2.0 * phi)
    corrected_argument = phi + v.get("Cus", 0.0) * sin_2phi + v.get("Cuc", 0.0) * cos_2phi
    corrected_radius = a * (1.0 - eccentricity * math.cos(eccentric_anomaly))
    corrected_radius += v.get("Crs", 0.0) * sin_2phi + v.get("Crc", 0.0) * cos_2phi
    corrected_inclination = v["Io"] + v.get("IDOT", 0.0) * tk
    corrected_inclination += v.get("Cis", 0.0) * sin_2phi + v.get("Cic", 0.0) * cos_2phi
    x_orb = corrected_radius * math.cos(corrected_argument)
    y_orb = corrected_radius * math.sin(corrected_argument)
    omega = v["Omega0"] + (v["OmegaDot"] - OMEGA_E) * tk - OMEGA_E * toe
    cos_omega = math.cos(omega)
    sin_omega = math.sin(omega)
    cos_i = math.cos(corrected_inclination)
    sin_i = math.sin(corrected_inclination)
    return np.array(
        [
            x_orb * cos_omega - y_orb * cos_i * sin_omega,
            x_orb * sin_omega + y_orb * cos_i * cos_omega,
            y_orb * sin_i,
        ],
        dtype=float,
    )


def satellite_velocity_ecef(eph: Eph, tow: float) -> np.ndarray:
    """用前后 0.5 秒中心差分计算卫星 ECEF 速度（m/s）。"""
    return (satellite_position_ecef(eph, tow + 0.5) - satellite_position_ecef(eph, tow - 0.5))


def satellite_clock_drift_mps(eph: Eph, tow: float) -> float:
    """将广播钟漂从 s/s 乘光速换算为等效距离率（m/s）。"""
    toc_tow = gps_tow(eph.toc)
    dt = wrap_gps_seconds(tow - toc_tow)
    drift_sps = eph.values.get("SVclockDrift", 0.0) + 2.0 * eph.values.get("SVclockDriftRate", 0.0) * dt
    return C * drift_sps


def ecef_to_enu_velocity(vxyz: np.ndarray, lat_deg: float, lon_deg: float) -> np.ndarray:
    """将 ECEF 三分量旋转为接收机位置处的 East/North/Up。"""
    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)
    sin_lat = math.sin(lat)
    cos_lat = math.cos(lat)
    sin_lon = math.sin(lon)
    cos_lon = math.cos(lon)
    return np.array(
        [
            -sin_lon * vxyz[0] + cos_lon * vxyz[1],
            -sin_lat * cos_lon * vxyz[0] - sin_lat * sin_lon * vxyz[1] + cos_lat * vxyz[2],
            cos_lat * cos_lon * vxyz[0] + cos_lat * sin_lon * vxyz[1] + sin_lat * vxyz[2],
        ],
        dtype=float,
    )


def elevation_deg(receiver_xyz: np.ndarray, sat_xyz: np.ndarray, lat_deg: float, lon_deg: float) -> float:
    """根据单位视线向量的 Up 分量计算卫星仰角（度）。"""
    los = sat_xyz - receiver_xyz
    los /= np.linalg.norm(los)
    enu_los = ecef_to_enu_velocity(los, lat_deg, lon_deg)
    return math.degrees(math.asin(float(enu_los[2])))


def estimate_doppler_velocity(
    vehicle: str,
    obs_path: Path,
    position_llh: pd.DataFrame,
    eph_by_sv: dict[str, list[Eph]],
) -> pd.DataFrame:
    """逐历元最小二乘估计接收机 ECEF 速度和钟漂。

    观测方程右端综合卫星沿视线速度、L1 波长×Doppler 与卫星钟漂。设计矩阵
    四个未知数为接收机 XYZ 速度和接收机钟漂，因此至少保留 5 颗合格卫星；
    秩小于 4 或卫星不足时输出 NaN 速度而不终止整车处理。
    """
    obs = gr.load(obs_path, use="G", meas=["D1C", "S1C"])
    rows = []
    positions = position_llh[["lat", "lon", "h"]].copy()
    for raw_time in obs.time.values:
        timestamp = pd.Timestamp(raw_time)
        if timestamp < pd.Timestamp(START) or timestamp > pd.Timestamp(END):
            continue
        if timestamp not in positions.index:
            continue
        pos = positions.loc[timestamp]
        receiver_xyz = np.array(llh_to_ecef(pos["lat"], pos["lon"], pos["h"]), dtype=float)
        tow = gps_tow(timestamp)
        design = []
        rhs = []
        used_sats = []
        for sv in obs.sv.values:
            sv_name = str(sv)
            doppler = obs["D1C"].sel(time=raw_time, sv=sv).item()
            snr = obs["S1C"].sel(time=raw_time, sv=sv).item()
            if not np.isfinite(doppler) or not np.isfinite(snr) or snr < 30.0:
                continue
            eph = select_eph(eph_by_sv.get(sv_name, []), tow)
            if eph is None:
                continue
            sat_xyz = satellite_position_ecef(eph, tow)
            elev = elevation_deg(receiver_xyz, sat_xyz, pos["lat"], pos["lon"])
            if elev < 15.0:
                continue
            sat_vel = satellite_velocity_ecef(eph, tow)
            los = sat_xyz - receiver_xyz
            los /= np.linalg.norm(los)
            design.append([los[0], los[1], los[2], -1.0])
            rhs.append(float(np.dot(los, sat_vel) + GPS_L1_WAVELENGTH_M * doppler - satellite_clock_drift_mps(eph, tow)))
            used_sats.append(sv_name)
        if len(design) < 5:
            rows.append({"time": timestamp, "vehicle": vehicle, "doppler_speed_kmh": np.nan, "doppler_ns": len(design)})
            continue
        a = np.asarray(design, dtype=float)
        b = np.asarray(rhs, dtype=float)
        solution, residuals, rank, _ = np.linalg.lstsq(a, b, rcond=None)
        if rank < 4:
            rows.append({"time": timestamp, "vehicle": vehicle, "doppler_speed_kmh": np.nan, "doppler_ns": len(design)})
            continue
        enu_velocity = ecef_to_enu_velocity(solution[:3], pos["lat"], pos["lon"])
        horizontal_speed_mps = float(np.hypot(enu_velocity[0], enu_velocity[1]))
        residual = b - a @ solution
        rows.append(
            {
                "time": timestamp,
                "vehicle": vehicle,
                "doppler_e_mps": float(enu_velocity[0]),
                "doppler_n_mps": float(enu_velocity[1]),
                "doppler_u_mps": float(enu_velocity[2]),
                "doppler_speed_mps": horizontal_speed_mps,
                "doppler_speed_kmh": horizontal_speed_mps * 3.6,
                "doppler_ns": len(design),
                "doppler_residual_rmse_mps": float(math.sqrt(np.mean(residual**2))) if len(residual) else np.nan,
                "doppler_sats": ",".join(used_sats),
            }
        )
    return pd.DataFrame(rows).set_index("time").sort_index()


def build_position_trajectories() -> dict[str, pd.DataFrame]:
    """构造 Doppler 视线几何所需的三车近似 LLH 轨迹。"""
    base = filter_time_range(load_llh_solution(BASE_SINGLE_POS, status_filter="single"), START, END)
    baseline1 = filter_time_range(load_baseline_solution(BASELINE_1, status_filter="rtk"), START, END)
    baseline2 = filter_time_range(load_baseline_solution(BASELINE_2, status_filter="rtk"), START, END)
    return {
        "主站": base,
        "从站1": filter_time_range(fuse_baseline_with_base(baseline1, base), START, END),
        "从站2": filter_time_range(fuse_baseline_with_base(baseline2, base), START, END),
    }


def write_speed_outputs(doppler_by_vehicle: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """对齐位置差分与 Doppler 速度，写逐车明细和总览统计。"""
    rows = []
    for vehicle, doppler in doppler_by_vehicle.items():
        diff_speed = pd.read_csv(SPEED_CSV[vehicle])
        diff_speed["time"] = pd.to_datetime(diff_speed["time"])
        diff_speed = diff_speed[(diff_speed["time"] >= START) & (diff_speed["time"] <= END)].set_index("time")
        combined = diff_speed.join(doppler, how="left")
        combined["position_speed_kmh_5epoch_median"] = combined["speed_kmh"].rolling(5, center=True, min_periods=1).median()
        combined["doppler_speed_kmh_5epoch_median"] = combined["doppler_speed_kmh"].rolling(5, center=True, min_periods=1).median()
        combined["speed_diff_position_minus_doppler_kmh"] = combined["speed_kmh"] - combined["doppler_speed_kmh"]
        combined["smooth_speed_diff_position_minus_doppler_kmh"] = (
            combined["position_speed_kmh_5epoch_median"] - combined["doppler_speed_kmh_5epoch_median"]
        )
        output = REPORT_DIR / f"{vehicle}_GNSS_Doppler速度与位置差分速度对比.csv"
        combined.reset_index().to_csv(output, index=False, encoding="utf-8-sig")

        valid = combined["doppler_speed_kmh"].notna() & combined["speed_kmh"].notna()
        diff_abs = combined.loc[valid, "speed_diff_position_minus_doppler_kmh"].abs()
        smooth_abs = combined.loc[valid, "smooth_speed_diff_position_minus_doppler_kmh"].abs()
        rows.append(
            {
                "对象": vehicle,
                "位置差分速度历元数": int(combined["speed_kmh"].notna().sum()),
                "Doppler速度有效历元数": int(combined["doppler_speed_kmh"].notna().sum()),
                "Doppler有效比例_%": float(combined["doppler_speed_kmh"].notna().mean() * 100.0),
                "Doppler有效卫星数中位数": float(combined["doppler_ns"].median()),
                "Doppler残差RMSE中位数_mps": float(combined["doppler_residual_rmse_mps"].median()),
                "位置差分-Doppler速度差Mean_abs_kmh": float(diff_abs.mean()),
                "位置差分-Doppler速度差P95_abs_kmh": float(np.percentile(diff_abs.dropna(), 95)),
                "平滑速度差Mean_abs_kmh": float(smooth_abs.mean()),
                "平滑速度差P95_abs_kmh": float(np.percentile(smooth_abs.dropna(), 95)),
            }
        )
    summary = pd.DataFrame(rows)
    summary.to_csv(REPORT_DIR / "环形道_GNSS_Doppler速度对比统计.csv", index=False, encoding="utf-8-sig")
    return summary


def add_speed_stage_boundaries(ax) -> None:
    """在图上标出当前锁定的 50/80 km/h 阶段起始时刻。"""
    boundaries = [
        ("2026-04-16 07:26:17", "50 km/h阶段开始"),
        ("2026-04-16 07:37:51", "80 km/h阶段开始"),
    ]
    for when, label in boundaries:
        timestamp = pd.Timestamp(when)
        ax.axvline(timestamp, color="#505050", ls="--", lw=0.9, alpha=0.75)
        ymax = ax.get_ylim()[1]
        ax.text(timestamp, ymax * 0.98, label, rotation=90, va="top", ha="right", fontsize=8, color="#505050")


def plot_comparison() -> Path:
    """绘制三车原始/5 历元中值速度对比并返回图片路径。"""
    plt.rcParams["font.sans-serif"] = ["Arial Unicode MS", "SimHei"]
    plt.rcParams["axes.unicode_minus"] = False
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    fig, axes = plt.subplots(3, 1, figsize=(14, 9), sharex=True, constrained_layout=True)
    for ax, vehicle in zip(axes, ["主站", "从站1", "从站2"]):
        df = pd.read_csv(REPORT_DIR / f"{vehicle}_GNSS_Doppler速度与位置差分速度对比.csv")
        df["time"] = pd.to_datetime(df["time"])
        ax.plot(df["time"], df["speed_kmh"], color="#9ecae1", lw=0.7, alpha=0.75, label="位置差分速度")
        ax.plot(df["time"], df["position_speed_kmh_5epoch_median"], color="#3182bd", lw=1.2, label="位置差分速度-5点滑动中值")
        ax.plot(df["time"], df["doppler_speed_kmh"], color="#fdae6b", lw=0.8, alpha=0.75, label="GPS L1 Doppler速度")
        ax.plot(df["time"], df["doppler_speed_kmh_5epoch_median"], color="#e6550d", lw=1.2, label="Doppler速度-5点滑动中值")
        ax.set_title(f"{vehicle} 速度对比")
        ax.set_ylabel("Speed (km/h)")
        ax.grid(True, alpha=0.25)
        ax.set_ylim(bottom=0)
        add_speed_stage_boundaries(ax)
        handles, labels = ax.get_legend_handles_labels()
        unique = dict(zip(labels, handles))
        ax.legend(unique.values(), unique.keys(), loc="upper left", ncols=3, fontsize=8)
    axes[-1].set_xlabel("Time (GPST)")
    fig.suptitle("GNSS Doppler速度与位置差分速度对比（正式运动段）", fontsize=14)
    output = FIG_DIR / "环形道_GNSS_Doppler速度与位置差分速度对比.png"
    fig.savefig(output, dpi=180)
    plt.close(fig)
    return output


def main() -> int:
    """建立星历索引、估计三车速度、写 CSV 并生成比较图。"""
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    eph_by_sv = build_eph_index(GPS_NAV)
    trajectories = build_position_trajectories()
    doppler_by_vehicle = {}
    for vehicle, obs_path in OBS_FILES.items():
        doppler = estimate_doppler_velocity(vehicle, obs_path, trajectories[vehicle], eph_by_sv)
        output = REPORT_DIR / f"{vehicle}_GNSS_Doppler速度时间序列.csv"
        doppler.reset_index().to_csv(output, index=False, encoding="utf-8-sig")
        doppler_by_vehicle[vehicle] = doppler
    summary = write_speed_outputs(doppler_by_vehicle)
    figure = plot_comparison()
    print(summary.to_string(index=False, float_format=lambda value: f"{value:.3f}"))
    print(figure)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
