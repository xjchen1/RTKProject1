# -*- coding: utf-8 -*-
"""生成“环形道正式运动段电子地图匹配实验报告”。

这是当前正式报告的总入口，数据流如下：
原始 LLH / moving-base 基线 / RINEX / 锁定的 Word 母版
→ 三车轨迹与固定 UTM 中心线
→ 地图匹配、异常与连续性、速度与圈次、基线与里程差统计
→ CSV 和 PNG
→ Markdown 正文
→ 套用母版生成 DOCX
→ 校验章节、表格、图片和 DOCX 包完整性。

维护提示：
- 常改输入输出位置时，优先看本文件顶部的路径常量。
- `START`、`END`、`ORDERED_PIECES`、EPSG:32650、异常阈值以及母版 SHA256
  都属于本次正式报告的锁定统计口径；改动后应重新审查报告结论，不能只重跑脚本。
- `main()` 只负责按顺序编排各阶段；具体计算应继续放在对应的 ``build_*``、
  ``compute_*`` 或 ``plot_*`` 函数中，便于单独测试和复用。

关键算法索引：
1. 固定轨道中心线：由指定的两个电子地图片段构成闭合主环线。
2. 轨迹融合：主站 single LLH 轨迹 + moving base RTK ENU 基线 → 两个从站 LLH 轨迹。
3. 地图匹配：`match_trajectory_to_utm_track()` 在 EPSG:32650 中把三车轨迹投影到最近的中心线有限线段。
4. 轨道连续性剔除：区分持续异常段和短时异常段，比较剔除全部异常段前后的误差变化。
5. 沿线相对位置差：展开电子地图第 5 列正式累计里程后相减。
6. 速度与速度档：相邻水平位移除以历元时间差，并用三车投影速度共同中值识别 30/50/80 km/h 档位边界。
"""

import math
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from io import BytesIO
from itertools import repeat
from pathlib import Path
from typing import Optional
from zipfile import BadZipFile, ZipFile

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
import pandas as pd
from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.shared import Inches, Pt
from PIL import Image, UnidentifiedImageError


ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from rtk_project.anomaly_analysis import (  # noqa: E402
    COORDINATE_PASS_COLUMNS,
    CONTINUITY_DIAGNOSIS_COLUMNS,
    anomaly_mask,
    build_rinex_epoch_summary,
    common_satellite_metrics,
    detect_anomaly_segments,
    diagnose_continuity_windows,
    find_coordinate_segment_passes,
    persistent_intervals_by_vehicle,
    summarize_anomaly_segments,
    continuity_metrics,
)
from rtk_project.map_validation import (  # noqa: E402
    MapPiece,
    filter_time_range,
    fuse_baseline_with_base,
    load_baseline_solution,
    load_electronic_map,
    load_llh_solution,
    plot_horizontal_baseline_validation,
    plot_map_validation,
    summarize_horizontal_baseline_errors,
    summarize_map_errors,
    validate_horizontal_baseline_against_map,
    lonlat_to_xy,
)
from rtk_project.utm_formal import (  # noqa: E402
    build_official_lap_rows,
    build_official_mileage_detail,
    compute_official_projected_speed,
)
from rtk_project.utm_map_matching import (  # noqa: E402
    build_fixed_utm_track,
    match_trajectory_to_utm_track,
)
from generate_环形道_single_base_report import build_main_loop  # noqa: E402
from compute_环形道_doppler_velocity import OBS_FILES  # noqa: E402


# ── 正式统计口径：通常不要单独修改其中一个时间点 ──────────────────────────
# FULL_START 包含准备段；START~END 才进入正式误差统计；PREP_* 标识共同静止段。
START = "2026-04-16 07:11:31"
END = "2026-04-16 07:45:00"
FULL_START = "2026-04-16 07:00:00"
PREP_START = "2026-04-16 07:10:21"
PREP_END = "2026-04-16 07:11:21"

# ── 常用调整区：本地输入与输出位置 ────────────────────────────────────────
# 更换数据批次时先核对这组路径；生成文件统一写入 outputs，不会回写原始数据。
MAP_DIR = ROOT / "data" / "环形道" / "环形道电子地图"
RESULT_DIR = ROOT / "outputs" / "环形道" / "results"
BASE_SINGLE_POS = RESULT_DIR / "rtk_absolute" / "主站_RTK绝对轨迹.pos"
BASELINE_1 = RESULT_DIR / "主站_从站1_全程_0700_0745_ON.dat"
BASELINE_2 = RESULT_DIR / "主站_从站2_全程_0700_0745_ON.dat"
OCCLUSION_KML = ROOT / "outputs/环形道/kml/diagnostics/截图坐标段_电子地图匹配.kml"
OCCLUSION_PLACEMARK = "截图原始坐标段_主站实际轨迹"
# KML 两个端点来自主站第 3 圈 07:42:25 和 07:43:35 的实际轨迹。
# DISCOVERY_SAMPLE 只记录“坐标如何发现”的来源，不是异常时间窗，也不会参与
# 空间通过检测；其余通过记录才是独立重复验证样本。
DISCOVERY_SAMPLE = ("主站", 3)
DISCOVERY_ROLE = "发现样本"
REPLICATION_ROLE = "重复验证样本"

REPORT_ROOT = ROOT / "outputs" / "环形道" / "reports"
UTM_FORMAL_ROOT = REPORT_ROOT / "utm_formal"
# 正式母版受 SHA256 锁定。若确需换母版，应同时人工核对媒体文件位置、更新哈希，
# 并重新运行最终成品校验，不能只把路径指向另一个 DOCX。
USER_REPORT_TEMPLATE = Path(
    "/Users/chenxingjian/Downloads/环形道正式运动段电子地图匹配实验报告.docx"
)
USER_REPORT_TEMPLATE_SHA256 = (
    "e0c6592f03a3971e85491bcf79b76e81d8baaeb3f2bb2a49ece9717765fea10d"
)
SOURCE_TEMPLATE_FIG_DIR = UTM_FORMAL_ROOT / "source_template_figures"
ANOMALY_REPORT_DIR = UTM_FORMAL_ROOT / "anomaly_analysis"
FORMAL_MAP_DIR = UTM_FORMAL_ROOT / "map_validation"
FORMAL_BASELINE_DIR = UTM_FORMAL_ROOT / "baseline_validation"
FORMAL_MAP_FIG_DIR = UTM_FORMAL_ROOT / "figures" / "map_validation"
FORMAL_FIG_DIR = UTM_FORMAL_ROOT / "figures" / "baseline_validation"
MAP_VALIDATION_DIR = UTM_FORMAL_ROOT / "speed"
MAP_VALIDATION_FIG_DIR = UTM_FORMAL_ROOT / "figures" / "speed"
LEGACY_DOPPLER_DIR = REPORT_ROOT / "map_validation"
LEGACY_DOPPLER_FIG_DIR = ROOT / "outputs" / "环形道" / "figures" / "map_validation"
REPORT_MD = REPORT_ROOT / "环形道正式运动段电子地图匹配实验报告_UTM正式里程综合修订版.md"
REPORT_DOCX = REPORT_ROOT / "环形道正式运动段电子地图匹配实验报告_UTM正式里程综合修订版.docx"
# ── 正式地图口径：两个片段的名称和顺序共同定义闭合主环线 ──────────────────
ORDERED_PIECES = (
    "1zT3合并总(无属性版)_pos_Pieces.txt",
    "new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt",
)
SOURCE_TEMPLATE_FIGURES = {
    "overview": (
        "word/media/image2.jpg",
        "电子地图与三车轨迹_GoogleEarth总览.jpg",
        "0610ba24dcdedcb1ce7cface75d00268d4111110c6c6072a81d46fc12c6ce08e",
    ),
    "main_filtered": (
        "word/media/image14.png",
        "主站_剔除异常后_GoogleEarth.png",
        "bd7f95b0b380979055cfdf81478c9220a9e3d104975c4c579f5c296d847d90e9",
    ),
    "rover1_filtered": (
        "word/media/image16.png",
        "从站1_剔除异常后_GoogleEarth.png",
        "07a8ab114c5e33fa2f6f30fa7c662fae5ee75189213802bc80577e704f61626a",
    ),
    "rover2_filtered": (
        "word/media/image18.png",
        "从站2_剔除异常后_GoogleEarth.png",
        "b20969d9ab164f4fb406f3b262bd2e3e78db05e42f2ca2111265b86e7df8dfff",
    ),
}

# ── 常用调整区：仅影响图件外观，不影响计算结果 ────────────────────────────
PERSISTENT_COLORS = {
    "主站": "#d62728",
    "从站1": "#2ca02c",
    "从站2": "#ff7f0e",
}
VEHICLE_COLORS = {
    "主站": "#0057b8",
    "从站1": "#e56b00",
    "从站2": "#2a8f3a",
}
ANOMALY_TYPE_COLORS = {
    "短时异常段": "#f2b701",
    "持续异常段": "#d62728",
}
SPEED_STAGE_TARGETS = [
    ("30 km/h速度阶段", 30.0),
    ("50 km/h速度阶段", 50.0),
    ("80 km/h速度阶段", 80.0),
]
RINEX_QUALITY_COLUMNS = [
    "观测卫星数最小",
    "观测卫星数中位数",
    "GPS卫星数最小",
    "GPS卫星数中位数",
    "GLO卫星数最小",
    "GLO卫星数中位数",
    "BDS卫星数最小",
    "BDS卫星数中位数",
    "SNR中位数_dBHz",
    "历元SNR_P10中位数_dBHz",
    "Doppler可用卫星数最小",
    "Doppler可用卫星数中位数",
    "Doppler可解历元数",
    "Doppler可解率_pct",
    "Doppler可解率口径",
]
COMMON_SATELLITE_COLUMNS = ["共同卫星历元数", "共同卫星数最小", "共同卫星数中位数"]
SOLUTION_QUALITY_COLUMNS = [
    "定位解质量历元数",
    "定位解Q分布",
    "定位解Fix历元数",
    "定位解Float历元数",
    "定位解Single历元数",
    "定位解其他Q历元数",
    "定位解Fix率_pct",
    "定位解Float率_pct",
    "定位解Single率_pct",
    "定位解卫星数分布",
    "定位解卫星数最小",
    "定位解卫星数中位数",
    "定位解ratio有效历元数",
    "定位解ratio最小",
    "定位解ratio中位数",
    "定位解ratio_P10",
    "定位解质量统计口径",
]
RINEX_DIAGNOSIS_OUTPUT_COLUMNS = [
    *CONTINUITY_DIAGNOSIS_COLUMNS,
    *RINEX_QUALITY_COLUMNS,
    *COMMON_SATELLITE_COLUMNS,
    *SOLUTION_QUALITY_COLUMNS,
]
COORDINATE_PASS_DIAGNOSTIC_COLUMNS = [
    *COORDINATE_PASS_COLUMNS,
    "样本性质/验证角色",
    "Doppler中位速度_kmh",
    "RINEX理论历元数",
    "RINEX实际历元数",
    "RINEX完整率_pct",
    "RINEX最大时间间隔_s",
    "RINEX是否中断",
    "Doppler可用卫星数最小",
    "最大d_perp_m",
    "是否异常段重叠",
    "重叠异常类型",
    "定位解理论历元数",
    "定位解实际历元数",
    "定位解缺失历元数",
    "定位解Q分布",
    "定位解质量统计口径",
]


def extract_source_template_figures(
    template_path: Path,
    output_dir: Path,
) -> dict[str, Path]:
    """从锁定母版提取 4 张已批准的 Google Earth 图。

    参数是母版和提取目录，返回“图件用途 → 文件路径”的映射。函数先校验母版和
    每张图片的 SHA256；任何不一致都会立即报错，防止报告悄悄混入错误版本图件。
    """
    actual_template_hash = sha256(template_path.read_bytes()).hexdigest()
    if actual_template_hash != USER_REPORT_TEMPLATE_SHA256:
        raise ValueError(f"用户报告母版SHA256不一致: {actual_template_hash}")

    output_dir.mkdir(parents=True, exist_ok=True)
    extracted = {}
    with ZipFile(template_path) as archive:
        for key, (member, filename, expected_hash) in SOURCE_TEMPLATE_FIGURES.items():
            blob = archive.read(member)
            actual_hash = sha256(blob).hexdigest()
            if actual_hash != expected_hash:
                raise ValueError(
                    f"母版图片{member}哈希不一致: {actual_hash}"
                )
            target = output_dir / filename
            target.write_bytes(blob)
            extracted[key] = target
    return extracted


def prepare_doppler_artifacts() -> None:
    """把已验证的 Doppler CSV/PNG 复制到本次正式报告目录。

    本函数不重新计算 Doppler；缺少任一源文件时直接报错。若要修改 Doppler
    算法，应先运行对应速度脚本产生并验证结果，再由这里归档。
    """
    csv_names = ["环形道_GNSS_Doppler速度对比统计.csv"]
    for vehicle in VEHICLE_COLORS:
        csv_names.extend(
            [
                f"{vehicle}_GNSS_Doppler速度时间序列.csv",
                f"{vehicle}_GNSS_Doppler速度时间序列_0700_0745.csv",
                f"{vehicle}_GNSS_Doppler速度与位置差分速度对比.csv",
            ]
        )
    for name in csv_names:
        source = LEGACY_DOPPLER_DIR / name
        if not source.is_file():
            raise FileNotFoundError(f"缺少已验证的 Doppler 输出：{source}")
        shutil.copy2(source, MAP_VALIDATION_DIR / name)

    figure_name = "环形道_GNSS_Doppler速度与位置差分速度对比.png"
    figure_source = LEGACY_DOPPLER_FIG_DIR / figure_name
    if not figure_source.is_file():
        raise FileNotFoundError(f"缺少已验证的 Doppler 图件：{figure_source}")
    shutil.copy2(figure_source, MAP_VALIDATION_FIG_DIR / figure_name)


def main() -> int:
    """依次执行正式报告全流程，成功返回 0。

    主要副作用是创建报告目录并写入 CSV、PNG、Markdown 和 DOCX。各阶段的返回值
    会继续传给下游，因此新增分析时应明确它依赖“全时段”还是“正式时段”数据。
    最后一步强制校验成品结构，校验失败时不会返回成功状态。
    """
    configure_matplotlib()
    extract_source_template_figures(
        USER_REPORT_TEMPLATE,
        SOURCE_TEMPLATE_FIG_DIR,
    )
    ANOMALY_REPORT_DIR.mkdir(parents=True, exist_ok=True)
    FORMAL_MAP_DIR.mkdir(parents=True, exist_ok=True)
    FORMAL_BASELINE_DIR.mkdir(parents=True, exist_ok=True)
    FORMAL_MAP_FIG_DIR.mkdir(parents=True, exist_ok=True)
    FORMAL_FIG_DIR.mkdir(parents=True, exist_ok=True)
    MAP_VALIDATION_DIR.mkdir(parents=True, exist_ok=True)
    MAP_VALIDATION_FIG_DIR.mkdir(parents=True, exist_ok=True)
    prepare_doppler_artifacts()

    electronic_map_pieces = load_electronic_map(MAP_DIR)
    main_loop = build_main_loop(electronic_map_pieces)
    fixed_centerline_pieces = build_fixed_centerline_pieces(main_loop)
    utm_track = build_fixed_utm_track(electronic_map_pieces, ORDERED_PIECES, epsg=32650)
    if utm_track.loop_length_m <= 0.0:
        raise ValueError("第5列正式累计里程未形成有效闭合环线长度")

    full_base_trajectory = filter_time_range(load_llh_solution(BASE_SINGLE_POS, status_filter="single"), FULL_START, END)
    full_rover_baselines = {
        "从站1": filter_time_range(load_baseline_solution(BASELINE_1, status_filter="rtk"), FULL_START, END),
        "从站2": filter_time_range(load_baseline_solution(BASELINE_2, status_filter="rtk"), FULL_START, END),
    }
    full_period_trajectories = {
        "主站": full_base_trajectory,
        "从站1": filter_time_range(fuse_baseline_with_base(full_rover_baselines["从站1"], full_base_trajectory), FULL_START, END),
        "从站2": filter_time_range(fuse_baseline_with_base(full_rover_baselines["从站2"], full_base_trajectory), FULL_START, END),
    }
    formal_base_trajectory = filter_time_range(load_llh_solution(BASE_SINGLE_POS, status_filter="single"), START, END)
    formal_rover_baselines = {
        "从站1": filter_time_range(load_baseline_solution(BASELINE_1, status_filter="rtk"), START, END),
        "从站2": filter_time_range(load_baseline_solution(BASELINE_2, status_filter="rtk"), START, END),
    }
    formal_trajectories = {
        "主站": formal_base_trajectory,
        "从站1": filter_time_range(fuse_baseline_with_base(formal_rover_baselines["从站1"], formal_base_trajectory), START, END),
        "从站2": filter_time_range(fuse_baseline_with_base(formal_rover_baselines["从站2"], formal_base_trajectory), START, END),
    }
    full_matched_by_vehicle = {
        vehicle: match_trajectory_to_utm_track(trajectory, utm_track)
        for vehicle, trajectory in full_period_trajectories.items()
    }
    matched_by_vehicle = {
        vehicle: match_trajectory_to_utm_track(trajectory, utm_track)
        for vehicle, trajectory in formal_trajectories.items()
    }
    for vehicle, matched in matched_by_vehicle.items():
        required = {
            "proj_utm_e_m",
            "proj_utm_n_m",
            "official_station_m",
            "vertical_track_error_m",
        }
        missing = required - set(matched.columns)
        if missing:
            raise ValueError(f"{vehicle} UTM正式匹配结果缺少字段: {sorted(missing)}")

    anomaly_sensitivity_summary, anomaly_detail, filtered_matched_by_vehicle, intervals_by_vehicle = build_anomaly_outputs(
        matched_by_vehicle,
        fixed_centerline_pieces,
    )
    continuity_solutions = load_continuity_solution_frames()
    continuity_diagnosis, rinex_summaries = build_rinex_continuity_outputs(
        anomaly_detail,
        continuity_solutions,
    )
    plot_anomaly_distance_series(matched_by_vehicle, anomaly_detail)
    plot_anomaly_spatial_distribution(fixed_centerline_pieces, matched_by_vehicle)
    plot_continuity_diagnosis(continuity_diagnosis)
    coordinate_passages = build_coordinate_passage_outputs(
        full_period_trajectories,
        full_matched_by_vehicle,
        utm_track,
        rinex_summaries,
        continuity_solutions,
        matched_by_vehicle,
        anomaly_detail,
    )
    speed_summary, projected_speed_summary, speed_stage_summary = build_speed_and_lap_outputs(
        main_loop,
        full_matched_by_vehicle,
        full_period_trajectories,
        intervals_by_vehicle,
        utm_track,
    )
    plot_analysis_scope(utm_track, full_matched_by_vehicle, intervals_by_vehicle)
    map_summary = build_formal_map_outputs(matched_by_vehicle, fixed_centerline_pieces, intervals_by_vehicle)
    baseline_summary, baseline_validations = build_formal_baseline_outputs(
        matched_by_vehicle,
        formal_rover_baselines,
        intervals_by_vehicle,
    )
    baseline_filtered_summary, baseline_filtered_validations = build_filtered_baseline_outputs(
        filtered_matched_by_vehicle,
        formal_rover_baselines,
        intervals_by_vehicle,
    )
    en_residual_summary = build_baseline_component_residual_summary(baseline_validations, baseline_filtered_validations)
    mileage_summary = build_formal_mileage_diff_outputs(utm_track, matched_by_vehicle, formal_rover_baselines)
    mileage_filtered_summary = build_formal_mileage_diff_outputs(
        utm_track,
        filtered_matched_by_vehicle,
        formal_rover_baselines,
        output_suffix="剔除后",
    )
    mileage_stage_summary = build_mileage_stage_outputs(speed_stage_summary)
    plot_cumulative_mileage_diff_time(speed_stage_summary, intervals_by_vehicle)
    plot_baseline_filter_improvement(baseline_summary, baseline_filtered_summary)
    plot_formal_baseline_length(baseline_validations, intervals_by_vehicle)
    plot_formal_baseline_length_speed(baseline_validations, intervals_by_vehicle)
    plot_formal_baseline_en_residuals(baseline_validations, intervals_by_vehicle)
    report = build_report(
        map_summary,
        anomaly_sensitivity_summary,
        anomaly_detail,
        continuity_diagnosis,
        coordinate_passages,
        baseline_summary,
        baseline_filtered_summary,
        en_residual_summary,
        mileage_summary,
        mileage_filtered_summary,
        speed_summary,
        projected_speed_summary,
        speed_stage_summary,
        mileage_stage_summary,
        intervals_by_vehicle,
    )
    REPORT_MD.write_text(report, encoding="utf-8")
    markdown_to_docx(REPORT_MD, REPORT_DOCX, template_path=USER_REPORT_TEMPLATE)
    validate_final_report_artifacts(REPORT_MD, REPORT_DOCX)
    return 0


def configure_matplotlib() -> None:
    """设置中文字体、负号和统一绘图风格；只影响本进程后续图件。"""
    plt.rcParams["font.sans-serif"] = ["Arial Unicode MS", "SimHei"]
    plt.rcParams["axes.unicode_minus"] = False
    plt.style.use("ggplot")


def write_csv(path: Path, df: pd.DataFrame) -> None:
    """统一写出带 ``time`` 列、毫秒精度和 Excel 友好编码的 CSV。

    输入 DataFrame 的索引应是时间索引；函数会复制并重置索引，不修改调用方数据。
    """
    output_frame = df.reset_index()
    if "time" not in output_frame.columns:
        output_frame = output_frame.rename(columns={output_frame.columns[0]: "time"})
    output_frame["time"] = pd.to_datetime(output_frame["time"]).dt.strftime("%Y-%m-%d %H:%M:%S.%f").str[:-3]
    output_frame.to_csv(path, index=False, encoding="utf-8-sig")


def persistent_highlight_intervals(intervals_by_vehicle, vehicles=None):
    """把各车持续异常时间段转换为绘图所需的起止、颜色和图例四元组。"""
    if vehicles is None:
        vehicles = ["主站", "从站1", "从站2"]
    intervals = []
    for vehicle in vehicles:
        for start, end in intervals_by_vehicle.get(vehicle, []):
            intervals.append((start, end, PERSISTENT_COLORS[vehicle], f"{vehicle}持续异常段"))
    return intervals


def add_persistent_highlights(ax, intervals_by_vehicle, vehicles=None) -> None:
    """在 Matplotlib 坐标轴上叠加持续异常半透明色带。"""
    for start, end, color, label in persistent_highlight_intervals(intervals_by_vehicle, vehicles):
        ax.axvspan(pd.Timestamp(start), pd.Timestamp(end), color=color, alpha=0.12, label=label)


def dedupe_axis_legend(ax, loc="upper right", **kwargs) -> None:
    """按标签去重图例，避免同类色带或曲线重复占位。"""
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


def strict_anomaly_epoch_points(matched: pd.DataFrame, threshold_m: float = 5.0) -> pd.DataFrame:
    """返回 ``distance_m`` 严格大于阈值的真实超限历元。

    这里故意使用 ``>`` 而不是 ``>=``，且不包含异常段合并规则带入的桥接历元。
    """
    distance = pd.to_numeric(
        matched.get("distance_m", pd.Series(index=matched.index, dtype=float)),
        errors="coerce",
    )
    return matched.loc[distance > threshold_m]


def _anomaly_figure_path(filename: str) -> Path:
    """确保异常分析目录存在，并返回其中的目标图件路径。"""
    ANOMALY_REPORT_DIR.mkdir(parents=True, exist_ok=True)
    return ANOMALY_REPORT_DIR / filename


def plot_anomaly_distance_series(
    matched_by_vehicle: dict[str, pd.DataFrame],
    anomaly_detail: pd.DataFrame,
) -> Path:
    """绘制正式全时段 d_perp 时序，并标出短时/持续异常分类。

    返回保存后的 PNG 路径；函数会关闭 figure，适合批量生成报告。
    """
    vehicles = ["主站", "从站1", "从站2"]
    fig, axes = plt.subplots(3, 1, figsize=(15, 9), sharex=True)
    for ax, vehicle in zip(axes, vehicles):
        matched = matched_by_vehicle.get(vehicle, pd.DataFrame()).sort_index()
        distance = pd.to_numeric(
            matched.get("distance_m", pd.Series(index=matched.index, dtype=float)),
            errors="coerce",
        )
        ax.plot(
            matched.index,
            distance,
            color=VEHICLE_COLORS[vehicle],
            lw=0.9,
            label="d_perp",
            zorder=3,
        )
        ax.axhline(5.0, color="#555555", ls="--", lw=1.0, label="5 m阈值", zorder=2)
        current = (
            anomaly_detail[anomaly_detail["对象"] == vehicle]
            if not anomaly_detail.empty and "对象" in anomaly_detail
            else pd.DataFrame()
        )
        for _, row in current.iterrows():
            anomaly_type = str(row["异常类型"])
            start = pd.Timestamp(row["开始时间"])
            end = pd.Timestamp(row["结束时间"])
            # A one-epoch segment otherwise has zero rendered width.
            visible_end = max(end, start + pd.Timedelta(milliseconds=500))
            ax.axvspan(
                start,
                visible_end,
                color=ANOMALY_TYPE_COLORS[anomaly_type],
                alpha=0.18,
                label=anomaly_type,
                zorder=1,
            )
        ax.set_xlim(pd.Timestamp(START), pd.Timestamp(END))
        ax.set_ylim(bottom=0.0)
        ax.set_ylabel("d_perp (m)")
        ax.set_title(f"{vehicle}（{len(current)} 个异常段）", loc="left", fontsize=11)
        ax.grid(True, alpha=0.25)
        dedupe_axis_legend(ax, loc="upper right", ncol=2, fontsize=8.5, framealpha=0.92)
    axes[-1].xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    axes[-1].xaxis.set_major_locator(mdates.MinuteLocator(interval=5))
    axes[-1].set_xlabel("时间（GPST）")
    fig.suptitle(
        "环形道正式运动段异常距离时序与分类（完整时间范围）",
        fontsize=15,
        y=0.985,
    )
    fig.tight_layout(rect=(0, 0, 1, 0.965))
    output = _anomaly_figure_path("环形道_正式运动段_异常距离时序与分类.png")
    fig.savefig(output, dpi=180, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return output


def plot_anomaly_spatial_distribution(
    reference_track_pieces,
    matched_by_vehicle: dict[str, pd.DataFrame],
) -> Path:
    """绘制真实 ``d_perp > 5 m`` 历元的空间分布，不画正常桥接历元。"""
    fig, ax = plt.subplots(figsize=(11, 9))
    latitude_values = []
    for index, piece in enumerate(reference_track_pieces):
        lon = np.asarray(piece.lon, dtype=float)
        lat = np.asarray(piece.lat, dtype=float)
        latitude_values.extend(lat[np.isfinite(lat)].tolist())
        ax.plot(
            lon,
            lat,
            color="#4d4d4d",
            lw=1.6,
            label="固定轨道中心线" if index == 0 else "",
            zorder=1,
        )
    for vehicle in ["主站", "从站1", "从站2"]:
        matched = matched_by_vehicle.get(vehicle, pd.DataFrame())
        points = strict_anomaly_epoch_points(matched)
        if points.empty or not {"lon", "lat"}.issubset(points.columns):
            continue
        valid = points[["lon", "lat"]].apply(pd.to_numeric, errors="coerce").dropna()
        latitude_values.extend(valid["lat"].tolist())
        ax.scatter(
            valid["lon"],
            valid["lat"],
            s=18,
            alpha=0.78,
            edgecolors="white",
            linewidths=0.25,
            color=VEHICLE_COLORS[vehicle],
            label=f"{vehicle}异常历元（{len(valid)}）",
            zorder=2,
        )
    if latitude_values:
        mean_latitude = float(np.mean(latitude_values))
        ax.set_aspect(1.0 / math.cos(math.radians(mean_latitude)), adjustable="datalim")
    ax.set_xlabel("经度（°）")
    ax.set_ylabel("纬度（°）")
    ax.ticklabel_format(axis="both", style="plain", useOffset=False)
    ax.set_title("环形道正式运动段 d_perp > 5 m 异常历元空间分布", fontsize=15)
    ax.grid(True, alpha=0.25)
    dedupe_axis_legend(ax, loc="best", fontsize=9, framealpha=0.94)
    fig.text(
        0.5,
        0.018,
        "图中仅绘制实际 d_perp > 5 m 的历元；不包含由“相邻超限间隔 ≤ 3 s”规则并入异常区段的正常桥接点。",
        ha="center",
        fontsize=9,
        color="#444444",
    )
    fig.tight_layout(rect=(0, 0.045, 1, 0.965))
    output = _anomaly_figure_path("环形道_正式运动段_异常空间分布.png")
    fig.savefig(output, dpi=180, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return output


def plot_continuity_diagnosis(diagnosis: pd.DataFrame) -> Path:
    """按车辆绘制 RINEX/定位解完整率与最大历元间隔诊断图。"""
    output = _anomaly_figure_path("环形道_正式运动段_RINEX与定位解连续性诊断.png")
    if diagnosis.empty:
        fig, ax = plt.subplots(figsize=(15, 8))
        ax.axis("off")
        ax.text(
            0.5,
            0.54,
            "正式运动段未检测到异常段",
            ha="center",
            va="center",
            fontsize=20,
            weight="bold",
        )
        ax.text(
            0.5,
            0.45,
            "无需生成 RINEX 与定位解连续性窗口诊断",
            ha="center",
            va="center",
            fontsize=13,
            color="#555555",
        )
        fig.savefig(output, dpi=180, bbox_inches="tight", facecolor="white")
        plt.close(fig)
        return output

    ordered = diagnosis.copy()
    if "异常开始" in ordered:
        ordered["异常开始"] = pd.to_datetime(ordered["异常开始"])
        ordered = ordered.sort_values(["对象", "异常开始"])
    fig, axes = plt.subplots(2, 3, figsize=(15, 8), squeeze=False)
    rinex_color = "#0057b8"
    solution_color = "#e56b00"
    for column, vehicle in enumerate(["主站", "从站1", "从站2"]):
        current = ordered[ordered["对象"] == vehicle].reset_index(drop=True)
        top = axes[0, column]
        bottom = axes[1, column]
        if current.empty:
            for ax in (top, bottom):
                ax.text(0.5, 0.5, "无异常段", transform=ax.transAxes, ha="center", va="center")
                ax.set_xticks([])
            top.set_title(f"{vehicle}（0 段）", fontsize=12)
            continue
        x = np.arange(1, len(current) + 1)
        top.plot(
            x,
            pd.to_numeric(current["RINEX_完整率_pct"], errors="coerce"),
            color=rinex_color,
            marker="o",
            markersize=2.8,
            lw=1.1,
            label="RINEX完整率",
        )
        top.plot(
            x,
            pd.to_numeric(current["定位解_完整率_pct"], errors="coerce"),
            color=solution_color,
            ls="--",
            marker="s",
            markersize=2.6,
            lw=1.1,
            label="定位解完整率",
        )
        top.axhline(100.0, color="#555555", ls=":", lw=1.0, label="100% 基线")
        top.set_ylim(0, 105)
        top.set_title(f"{vehicle}（{len(current)} 段）", fontsize=12)
        top.yaxis.set_major_locator(mticker.MultipleLocator(20))
        top.grid(True, alpha=0.25)

        bottom.plot(
            x,
            pd.to_numeric(current["RINEX_最大时间间隔_s"], errors="coerce"),
            color=rinex_color,
            marker="o",
            markersize=2.8,
            lw=1.1,
            label="RINEX最大间隔",
        )
        bottom.plot(
            x,
            pd.to_numeric(current["定位解_最大时间间隔_s"], errors="coerce"),
            color=solution_color,
            ls="--",
            marker="s",
            markersize=2.6,
            lw=1.1,
            label="定位解最大间隔",
        )
        bottom.set_ylim(bottom=0)
        segment_ticks = np.unique(
            np.rint(np.linspace(1, len(current), min(8, len(current)))).astype(int)
        )
        for ax in (top, bottom):
            ax.set_xlim(0.5, len(current) + 0.5)
            ax.set_xticks(segment_ticks)
        top.tick_params(axis="x", labelbottom=False)
        bottom.grid(True, alpha=0.25)
    axes[0, 0].set_ylabel("完整率（%）")
    axes[1, 0].set_ylabel("最大时间间隔（s）")
    for ax in axes[1, :]:
        ax.set_xlabel("该车异常段序号")
    legend_handles = []
    legend_labels = []
    for ax in axes.flat:
        handles, labels = ax.get_legend_handles_labels()
        for handle, label in zip(handles, labels):
            if label not in legend_labels:
                legend_handles.append(handle)
                legend_labels.append(label)
    if legend_handles:
        fig.legend(
            legend_handles,
            legend_labels,
            loc="upper center",
            bbox_to_anchor=(0.5, 0.925),
            ncol=5,
            fontsize=9,
            framealpha=0.94,
        )
    fig.suptitle(
        "环形道正式运动段异常段 RINEX 与定位解连续性诊断",
        fontsize=15,
        y=0.99,
    )
    fig.text(
        0.5,
        0.012,
        "每车按异常开始时间独立编号；上排为异常窗口历元完整率，下排为相邻历元最大时间间隔。",
        ha="center",
        fontsize=9,
        color="#444444",
    )
    fig.tight_layout(rect=(0.02, 0.045, 1, 0.88), h_pad=1.2, w_pad=1.0)
    fig.savefig(output, dpi=180, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return output


def build_fixed_centerline_pieces(loop):
    """把闭合主环线包装成唯一正式地图匹配参考 ``MapPiece``。"""
    return [
        MapPiece(
            name="固定轨道中心线",
            lon=loop["lon"],
            lat=loop["lat"],
            alt=loop["lon"] * 0.0,
            columns=[],
        )
    ]


def build_formal_map_outputs(matched_by_vehicle, reference_track_pieces, intervals_by_vehicle):
    """写出三车正式地图匹配明细、图件和汇总表，并返回汇总 DataFrame。"""
    summary_rows = []
    figure_dir = FORMAL_MAP_FIG_DIR
    figure_dir.mkdir(parents=True, exist_ok=True)
    for vehicle, matched_points in matched_by_vehicle.items():
        write_csv(FORMAL_MAP_DIR / f"{vehicle}_正式运动段_matched_points.csv", matched_points)
        plot_map_validation(
            f"{vehicle} 正式运动段固定轨道中心线匹配",
            matched_points,
            reference_track_pieces,
            figure_dir / f"{vehicle}_正式运动段_map_validation.png",
            highlight_intervals=persistent_highlight_intervals(intervals_by_vehicle, [vehicle]),
        )
        summary_rows.append(summarize_map_errors(f"{vehicle} 正式运动段", matched_points))
    summary = pd.DataFrame(summary_rows)
    summary.to_csv(FORMAL_MAP_DIR / "环形道_正式运动段_map_validation_summary.csv", index=False, encoding="utf-8-sig")
    return summary


def build_anomaly_outputs(matched_by_vehicle, reference_track_pieces):
    """检测、分类、剔除并落盘正式运动段异常结果。

    返回 ``(汇总, 明细, 各车剔除后匹配结果, 各车持续异常区间)``。异常规则由
    ``detect_anomaly_segments`` 统一实现；这里负责比较全量、仅剔除持续异常、
    剔除全部异常三种口径，避免在报告层重复定义算法。
    """
    ANOMALY_REPORT_DIR.mkdir(parents=True, exist_ok=True)
    detected = [detect_anomaly_segments(vehicle, matched) for vehicle, matched in matched_by_vehicle.items()]
    nonempty_detected = [vehicle_detail for vehicle_detail in detected if not vehicle_detail.empty]
    detail = pd.concat(nonempty_detected, ignore_index=True) if nonempty_detected else detected[0].copy()
    intervals_by_vehicle = persistent_intervals_by_vehicle(detail)
    metric_rows = []
    filtered_by_vehicle = {}
    figure_dir = FORMAL_MAP_FIG_DIR
    figure_dir.mkdir(parents=True, exist_ok=True)
    for vehicle, matched in matched_by_vehicle.items():
        vehicle_detail = detail[detail["对象"] == vehicle]
        persistent_detail = vehicle_detail[vehicle_detail["异常类型"] == "持续异常段"]
        short_detail = vehicle_detail[vehicle_detail["异常类型"] == "短时异常段"]
        persistent_mask = anomaly_mask(matched.index, persistent_detail)
        short_mask = anomaly_mask(matched.index, short_detail)
        remove_mask = anomaly_mask(matched.index, vehicle_detail)
        persistent_filtered = matched[~persistent_mask].copy()
        filtered = matched[~remove_mask].copy()
        filtered_by_vehicle[vehicle] = filtered
        write_csv(ANOMALY_REPORT_DIR / f"{vehicle}_正式运动段_剔除异常段_matched_points.csv", filtered)
        plot_map_validation(
            f"{vehicle} 正式运动段剔除异常段后固定轨道中心线匹配",
            filtered,
            reference_track_pieces,
            figure_dir / f"{vehicle}_正式运动段_剔除后_map_validation.png",
            highlight_intervals=persistent_highlight_intervals(intervals_by_vehicle, [vehicle]),
        )

        full_summary = summarize_map_errors(f"{vehicle} 固定中心线全量", matched)
        persistent_summary = summarize_map_errors(f"{vehicle} 固定中心线剔除持续异常段", persistent_filtered)
        filtered_summary = summarize_map_errors(f"{vehicle} 固定中心线剔除全部异常段", filtered)
        persistent_excluded_epochs = int(persistent_mask.sum())
        short_excluded_epochs = int(short_mask.sum())
        excluded_epochs = int(remove_mask.sum())
        metric_rows.append(
            {
                "对象": vehicle,
                "全量历元数": int(full_summary["epochs"]),
                "持续异常段剔除历元数": persistent_excluded_epochs,
                "短时异常剔除历元数": short_excluded_epochs,
                "剔除历元数": excluded_epochs,
                "保留历元数": int(filtered_summary["epochs"]),
                "保留比例_%": float(filtered_summary["epochs"] / full_summary["epochs"] * 100.0),
                "全量Mean_m": full_summary["mean_m"],
                "仅剔除持续异常段Mean_m": persistent_summary["mean_m"],
                "剔除后Mean_m": filtered_summary["mean_m"],
                "Mean变化_m": filtered_summary["mean_m"] - full_summary["mean_m"],
                "全量RMSE_m": full_summary["rmse_m"],
                "仅剔除持续异常段RMSE_m": persistent_summary["rmse_m"],
                "剔除后RMSE_m": filtered_summary["rmse_m"],
                "RMSE变化_m": filtered_summary["rmse_m"] - full_summary["rmse_m"],
                "全量P95_m": full_summary["p95_m"],
                "仅剔除持续异常段P95_m": persistent_summary["p95_m"],
                "剔除后P95_m": filtered_summary["p95_m"],
                "P95变化_m": filtered_summary["p95_m"] - full_summary["p95_m"],
                "全量Max_m": full_summary["max_m"],
                "仅剔除持续异常段Max_m": persistent_summary["max_m"],
                "剔除后Max_m": filtered_summary["max_m"],
                "Max变化_m": filtered_summary["max_m"] - full_summary["max_m"],
                "剔除时间段": persistent_interval_text(vehicle, intervals_by_vehicle),
                "短时异常规则": "剔除垂直轨道方向误差 > 5 m；相邻超限间隔 <= 3 s 合并；合并后持续时间 <= 10 s 的剩余异常段",
            }
        )
    summary = summarize_anomaly_segments(detail).merge(pd.DataFrame(metric_rows), on="对象", how="left")
    detail.to_csv(
        ANOMALY_REPORT_DIR / "环形道_正式运动段_全部异常段明细.csv",
        index=False,
        encoding="utf-8-sig",
    )
    summary.to_csv(
        ANOMALY_REPORT_DIR / "环形道_正式运动段_异常段汇总.csv",
        index=False,
        encoding="utf-8-sig",
    )
    plot_anomaly_sensitivity_improvement(summary)
    return summary, detail, filtered_by_vehicle, intervals_by_vehicle


def enrich_rinex_diagnosis(
    diagnosis: pd.DataFrame,
    summaries: dict[str, pd.DataFrame],
    solution_frames_by_vehicle: dict[str, pd.DataFrame],
    padding_s: float = 30,
) -> pd.DataFrame:
    """为每个异常窗口补充 RINEX 信号质量和未按 Q 过滤的定位解质量字段。"""
    rows = []
    for _, row in diagnosis.iterrows():
        vehicle = row["对象"]
        start = pd.Timestamp(row["异常开始"]) - pd.Timedelta(seconds=padding_s)
        end = pd.Timestamp(row["异常结束"]) + pd.Timedelta(seconds=padding_s)
        window = summaries[vehicle].loc[start:end]
        solution_window = solution_frames_by_vehicle[vehicle].loc[start:end]
        solution_window = solution_window[~solution_window.index.duplicated(keep="last")]
        enriched = {column: np.nan for column in RINEX_DIAGNOSIS_OUTPUT_COLUMNS}
        enriched.update(row.to_dict())
        enriched.update(rinex_window_quality_metrics(window))
        if vehicle != "主站":
            enriched.update(common_satellite_metrics(summaries["主站"], summaries[vehicle], start, end))
        enriched.update(solution_window_quality_metrics(solution_window))
        rows.append(enriched)
    return pd.DataFrame(rows, columns=RINEX_DIAGNOSIS_OUTPUT_COLUMNS)


def rinex_window_quality_metrics(window: pd.DataFrame) -> dict[str, object]:
    """汇总一个 RINEX 历元窗口的卫星数、SNR 和 Doppler 可解率。"""
    def minimum(column):
        """返回指定列最小整数值；空窗口按 0 处理。"""
        return int(window[column].min()) if len(window) else 0

    def median(column):
        """返回指定列中位数；空窗口返回 NaN。"""
        return float(window[column].median()) if len(window) else np.nan

    solvable_epochs = int((window["gps_l1_doppler_usable_count"] >= 4).sum()) if len(window) else 0
    return {
        "观测卫星数最小": minimum("satellite_count"),
        "观测卫星数中位数": median("satellite_count"),
        "GPS卫星数最小": minimum("gps_count"),
        "GPS卫星数中位数": median("gps_count"),
        "GLO卫星数最小": minimum("glo_count"),
        "GLO卫星数中位数": median("glo_count"),
        "BDS卫星数最小": minimum("bds_count"),
        "BDS卫星数中位数": median("bds_count"),
        "SNR中位数_dBHz": median("snr_median_dbhz"),
        "历元SNR_P10中位数_dBHz": median("snr_p10_dbhz"),
        "Doppler可用卫星数最小": minimum("gps_l1_doppler_usable_count"),
        "Doppler可用卫星数中位数": median("gps_l1_doppler_usable_count"),
        "Doppler可解历元数": solvable_epochs,
        "Doppler可解率_pct": float(solvable_epochs / len(window) * 100.0) if len(window) else np.nan,
        "Doppler可解率口径": (
            "GPS L1 D1C与S1C有效、S1C>=30 dBHz且可用卫星数>=4；分母=窗口内RINEX实际历元数"
        ),
    }


def solution_window_quality_metrics(window: pd.DataFrame) -> dict[str, object]:
    """汇总未过滤定位解窗口的 Q、卫星数和 ratio 分布。"""
    count = len(window)
    q = pd.to_numeric(window.get("Q", pd.Series(index=window.index, dtype=float)), errors="coerce")
    q_counts = q.dropna().astype(int).value_counts().sort_index()
    fix_count = int((q == 1).sum())
    float_count = int((q == 2).sum())
    single_count = int((q == 5).sum())
    other_count = int(q.notna().sum() - fix_count - float_count - single_count)
    ns = pd.to_numeric(window.get("ns", pd.Series(index=window.index, dtype=float)), errors="coerce").dropna()
    ratio = pd.to_numeric(window.get("ratio", pd.Series(index=window.index, dtype=float)), errors="coerce").dropna()
    ns_counts = ns.astype(int).value_counts().sort_index()

    def rate(value):
        """以窗口总历元数为分母计算百分比；空窗口返回 NaN。"""
        return float(value / count * 100.0) if count else np.nan

    return {
        "定位解质量历元数": count,
        "定位解Q分布": ";".join(f"Q{key}:{value}" for key, value in q_counts.items()),
        "定位解Fix历元数": fix_count,
        "定位解Float历元数": float_count,
        "定位解Single历元数": single_count,
        "定位解其他Q历元数": other_count,
        "定位解Fix率_pct": rate(fix_count),
        "定位解Float率_pct": rate(float_count),
        "定位解Single率_pct": rate(single_count),
        "定位解卫星数分布": ";".join(f"{key}:{value}" for key, value in ns_counts.items()),
        "定位解卫星数最小": float(ns.min()) if len(ns) else np.nan,
        "定位解卫星数中位数": float(ns.median()) if len(ns) else np.nan,
        "定位解ratio有效历元数": len(ratio),
        "定位解ratio最小": float(ratio.min()) if len(ratio) else np.nan,
        "定位解ratio中位数": float(ratio.median()) if len(ratio) else np.nan,
        "定位解ratio_P10": float(ratio.quantile(0.1)) if len(ratio) else np.nan,
        "定位解质量统计口径": "分母=窗口内未按Q状态过滤的定位解实际历元数",
    }


def load_continuity_solution_frames() -> dict[str, pd.DataFrame]:
    """读取正式时段前后各扩 30 秒、且不按 Q 状态过滤的三车定位解。"""
    start = pd.Timestamp(START) - pd.Timedelta(seconds=30)
    end = pd.Timestamp(END) + pd.Timedelta(seconds=30)
    return {
        "主站": filter_time_range(load_llh_solution(BASE_SINGLE_POS, status_filter="all"), start, end),
        "从站1": filter_time_range(load_baseline_solution(BASELINE_1, status_filter="all"), start, end),
        "从站2": filter_time_range(load_baseline_solution(BASELINE_2, status_filter="all"), start, end),
    }


def build_rinex_continuity_outputs(
    anomaly_detail: pd.DataFrame,
    solution_frames_by_vehicle: dict[str, pd.DataFrame],
    obs_files=None,
) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    """为每个异常段生成并保存 RINEX/定位解连续性诊断。

    返回诊断表和可供后续坐标段分析复用的三车 RINEX 历元汇总；无异常时仍写出
    具有固定列结构的空 CSV。
    """
    if obs_files is None:
        obs_files = OBS_FILES
    ANOMALY_REPORT_DIR.mkdir(parents=True, exist_ok=True)
    output_path = ANOMALY_REPORT_DIR / "环形道_正式运动段_异常段_RINEX与定位解连续性.csv"
    if anomaly_detail.empty:
        empty = pd.DataFrame(columns=RINEX_DIAGNOSIS_OUTPUT_COLUMNS)
        empty.to_csv(output_path, index=False, encoding="utf-8-sig")
        return empty, {}
    summaries = load_formal_rinex_summaries(obs_files)
    diagnosis = diagnose_continuity_windows(
        anomaly_detail,
        summaries,
        solution_frames_by_vehicle,
        padding_s=30,
    )
    enriched = enrich_rinex_diagnosis(
        diagnosis,
        summaries,
        solution_frames_by_vehicle,
        padding_s=30,
    )
    enriched.to_csv(
        output_path,
        index=False,
        encoding="utf-8-sig",
    )
    return enriched, summaries


def load_formal_rinex_summaries(obs_files=None) -> dict[str, pd.DataFrame]:
    """并行读取三车正式范围 RINEX 汇总，供异常和坐标段诊断共同复用。"""
    if obs_files is None:
        obs_files = OBS_FILES
    vehicles = ["主站", "从站1", "从站2"]
    rinex_start = pd.Timestamp(START) - pd.Timedelta(seconds=30)
    rinex_end = pd.Timestamp(END) + pd.Timedelta(seconds=30)
    paths = [obs_files[vehicle] for vehicle in vehicles]
    with ProcessPoolExecutor(max_workers=len(vehicles)) as executor:
        frames = executor.map(
            build_rinex_epoch_summary,
            paths,
            repeat(rinex_start),
            repeat(rinex_end),
        )
        summaries = dict(zip(vehicles, frames))
    return summaries


def ensure_coordinate_rinex_summaries(
    summaries: dict[str, pd.DataFrame],
    obs_files=None,
) -> dict[str, pd.DataFrame]:
    """优先复用异常分析已读的 RINEX；无异常导致缓存为空时再延迟加载。"""
    return summaries if summaries else load_formal_rinex_summaries(obs_files)


def load_occlusion_coordinate_segment(
    kml_path: Path = OCCLUSION_KML,
    placemark_name: str = OCCLUSION_PLACEMARK,
) -> tuple[tuple[float, float], tuple[float, float]]:
    """读取诊断 KML 中指定实际轨迹段的首尾经纬度。

    Placemark 必须唯一且至少有两个坐标；返回 ``((起点经度, 纬度),
    (终点经度, 纬度))``。这些坐标定义空间候选段，不定义时间窗。
    """
    if not kml_path.exists():
        raise FileNotFoundError(f"遮挡候选区段 KML 不存在: {kml_path}")
    root = ET.parse(kml_path).getroot()
    namespace = {"kml": "http://www.opengis.net/kml/2.2"}
    matches = [
        placemark
        for placemark in root.findall(".//kml:Placemark", namespace)
        if placemark.findtext("kml:name", default="", namespaces=namespace) == placemark_name
    ]
    if len(matches) != 1:
        raise ValueError(
            f"KML 中名为 {placemark_name!r} 的 Placemark 应恰好有一个，实际为 {len(matches)} 个"
        )
    coordinate_nodes = matches[0].findall(".//kml:coordinates", namespace)
    if len(coordinate_nodes) != 1:
        raise ValueError(f"Placemark {placemark_name!r} 应恰好包含一组坐标")
    coordinates = []
    for raw_coordinate in (coordinate_nodes[0].text or "").split():
        parts = raw_coordinate.split(",")
        if len(parts) < 2:
            raise ValueError(f"KML 坐标格式无效: {raw_coordinate!r}")
        coordinates.append((float(parts[0]), float(parts[1])))
    if len(coordinates) < 2:
        raise ValueError(f"Placemark {placemark_name!r} 至少需要两个坐标点")
    return coordinates[0], coordinates[-1]


def load_doppler_speed_frames() -> dict[str, pd.DataFrame]:
    """读取已生成的三车 Doppler 速度时序，并去除重复时间索引。"""
    frames = {}
    for vehicle in ["主站", "从站1", "从站2"]:
        path = MAP_VALIDATION_DIR / f"{vehicle}_GNSS_Doppler速度时间序列.csv"
        frame = pd.read_csv(path, parse_dates=["time"])
        frame = frame.set_index("time").sort_index()
        frames[vehicle] = frame[~frame.index.duplicated(keep="last")]
    return frames


def _lap_windows_for_trajectory(
    vehicle: str,
    full_matched: pd.DataFrame,
    utm_track,
    common_zero_station: float,
):
    """把圈次起点转换为互不重叠的 ``(圈次, 开始, 结束)`` 时间窗。"""
    lap_records = compute_lap_rows(
        vehicle,
        full_matched,
        utm_track,
        common_zero_station,
    )
    starts = [pd.Timestamp(record["开始时间"]) for record in lap_records]
    windows = []
    for index, record in enumerate(lap_records):
        window_end = (
            starts[index + 1] - pd.Timedelta(nanoseconds=1)
            if index + 1 < len(starts)
            else pd.Timestamp(END)
        )
        windows.append((int(record["圈次"]), starts[index], window_end))
    return windows


def enrich_coordinate_passages(
    passages: pd.DataFrame,
    rinex_summaries: dict[str, pd.DataFrame],
    solution_frames_by_vehicle: dict[str, pd.DataFrame],
    matched_by_vehicle: dict[str, pd.DataFrame],
    anomaly_detail: pd.DataFrame,
    doppler_by_vehicle: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    """为每次坐标段通过附加独立 RINEX、定位解、地图和 Doppler 诊断。"""
    passages = assign_coordinate_sample_roles(passages)
    rows = []
    for _, passage in passages.iterrows():
        vehicle = passage["对象"]
        start = pd.Timestamp(passage["进入时间"])
        end = pd.Timestamp(passage["离开时间"])
        rinex_frame = rinex_summaries[vehicle]
        rinex = continuity_metrics(rinex_frame.index, start, end)
        nominal_interval_s = rinex["名义采样间隔_s"]

        solution_frame = solution_frames_by_vehicle[vehicle].sort_index()
        solution_frame = solution_frame[~solution_frame.index.duplicated(keep="last")]
        solution = continuity_metrics(solution_frame.index, start, end, nominal_interval_s)
        solution_window = solution_frame.loc[start:end]
        solution_quality = solution_window_quality_metrics(solution_window)

        rinex_window = rinex_frame.loc[start:end]
        doppler_window = doppler_by_vehicle[vehicle].loc[start:end]
        doppler_speed = pd.to_numeric(
            doppler_window.get("doppler_speed_kmh", pd.Series(index=doppler_window.index, dtype=float)),
            errors="coerce",
        ).dropna()
        matched_window = matched_by_vehicle[vehicle].loc[start:end]
        distance = pd.to_numeric(
            matched_window.get("distance_m", pd.Series(index=matched_window.index, dtype=float)),
            errors="coerce",
        ).dropna()

        if anomaly_detail.empty:
            overlapping = anomaly_detail
        else:
            vehicle_anomalies = anomaly_detail[anomaly_detail["对象"] == vehicle]
            overlapping = vehicle_anomalies[
                (pd.to_datetime(vehicle_anomalies["开始时间"]) <= end)
                & (pd.to_datetime(vehicle_anomalies["结束时间"]) >= start)
            ]
        overlap_types = sorted(set(overlapping["异常类型"].astype(str))) if len(overlapping) else []
        rinex_broken = bool(
            rinex["实际历元数"] == 0 or rinex["中断次数"] > 0 or rinex["缺失历元数"] > 0
        )
        solution_broken = bool(
            solution["实际历元数"] == 0
            or solution["中断次数"] > 0
            or solution["缺失历元数"] > 0
        )
        row = {column: np.nan for column in COORDINATE_PASS_DIAGNOSTIC_COLUMNS}
        row.update(passage.to_dict())
        row.update(
            {
                "Doppler中位速度_kmh": float(doppler_speed.median()) if len(doppler_speed) else np.nan,
                "RINEX理论历元数": int(rinex["理论历元数"]),
                "RINEX实际历元数": int(rinex["实际历元数"]),
                "RINEX完整率_pct": float(rinex["完整率_pct"]),
                "RINEX最大时间间隔_s": float(rinex["最大时间间隔_s"]),
                "RINEX是否中断": rinex_broken,
                "Doppler可用卫星数最小": (
                    int(rinex_window["gps_l1_doppler_usable_count"].min())
                    if len(rinex_window)
                    else 0
                ),
                "最大d_perp_m": float(distance.max()) if len(distance) else np.nan,
                "是否异常段重叠": bool(len(overlapping)),
                "重叠异常类型": ";".join(overlap_types),
                "定位解理论历元数": int(solution["理论历元数"]),
                "定位解实际历元数": int(solution["实际历元数"]),
                "定位解缺失历元数": int(solution["缺失历元数"]),
                "定位解最大间隔_s": float(solution["最大时间间隔_s"]),
                "是否定位解中断": solution_broken,
                "定位解Q分布": solution_quality["定位解Q分布"],
                "定位解质量统计口径": solution_quality["定位解质量统计口径"],
            }
        )
        rows.append(row)
    return pd.DataFrame(rows, columns=COORDINATE_PASS_DIAGNOSTIC_COLUMNS)


def assign_coordinate_sample_roles(passages: pd.DataFrame) -> pd.DataFrame:
    """标记发现样本与重复验证样本，但不把 KML 来源变成检测时间窗。"""
    labeled = passages.copy()
    discovery = (
        (labeled["对象"] == DISCOVERY_SAMPLE[0])
        & (pd.to_numeric(labeled["圈次"], errors="coerce") == DISCOVERY_SAMPLE[1])
    )
    labeled["样本性质/验证角色"] = np.where(
        discovery,
        DISCOVERY_ROLE,
        REPLICATION_ROLE,
    )
    return labeled


def identify_kml_source_pass(passages: pd.DataFrame) -> tuple[str, int]:
    """以首尾端点距离之和最小为准，识别最符合 KML 来源的主站圈次。"""
    main = passages[passages["对象"] == "主站"].copy()
    start_distance = pd.to_numeric(main["起点最近距离_m"], errors="coerce")
    end_distance = pd.to_numeric(main["终点最近距离_m"], errors="coerce")
    score = start_distance + end_distance
    if not score.notna().any():
        raise ValueError("主站通过记录缺少可用的KML端点距离")
    best = main.loc[score.idxmin()]
    return str(best["对象"]), int(best["圈次"])


def coordinate_recurrence_summary(passages: pd.DataFrame) -> pd.DataFrame:
    """分别汇总全部通过记录和排除发现样本后的独立重复验证记录。"""
    if passages.empty:
        return pd.DataFrame(
            [
                {"统计口径": scope, "样本数": 0, "定位解中断数": 0, "异常段重叠数": 0, "完整通过数": 0, "末端截断数": 0}
                for scope in ("全部坐标段通过", "独立重复验证")
            ]
        )
    require_frame_columns(passages, "coordinate_recurrence_summary")
    parsed = passages.copy()
    for column in ("是否定位解中断", "是否异常段重叠", "是否完整通过坐标段"):
        parsed[column] = strict_boolean_series(parsed[column], "coordinate_recurrence_summary", column)
    scopes = [
        ("全部坐标段通过", parsed),
        (
            "独立重复验证",
            parsed[parsed["样本性质/验证角色"] == REPLICATION_ROLE],
        ),
    ]
    rows = []
    for scope, frame in scopes:
        rows.append(
            {
                "统计口径": scope,
                "样本数": int(len(frame)),
                "定位解中断数": int(frame["是否定位解中断"].sum()),
                "异常段重叠数": int(frame["是否异常段重叠"].sum()),
                "完整通过数": int(frame["是否完整通过坐标段"].sum()),
                "末端截断数": int((~frame["是否完整通过坐标段"]).sum()),
            }
        )
    return pd.DataFrame(rows)


def build_coordinate_passage_outputs(
    trajectories: dict[str, pd.DataFrame],
    full_matched_by_vehicle: dict[str, pd.DataFrame],
    utm_track,
    rinex_summaries: dict[str, pd.DataFrame],
    solution_frames_by_vehicle: dict[str, pd.DataFrame],
    matched_by_vehicle: dict[str, pd.DataFrame],
    anomaly_detail: pd.DataFrame,
    obs_files=None,
) -> pd.DataFrame:
    """按空间坐标寻找每车每圈的候选段通过，并保存增强诊断结果。

    注意：三车各自在自己的轨迹和圈次内寻找同一经纬度区段，不能用主站时间窗
    替代“同一空间”。函数同时验证 KML 记录来源是否仍对应 ``DISCOVERY_SAMPLE``。
    """
    rinex_summaries = ensure_coordinate_rinex_summaries(rinex_summaries, obs_files)
    start_lonlat, end_lonlat = load_occlusion_coordinate_segment()
    common_zero_station = main_formal_start_station(full_matched_by_vehicle)
    per_vehicle = []
    for vehicle in ["主站", "从站1", "从站2"]:
        lap_windows = _lap_windows_for_trajectory(
            vehicle,
            full_matched_by_vehicle[vehicle],
            utm_track,
            common_zero_station,
        )
        per_vehicle.append(
            find_coordinate_segment_passes(
                vehicle,
                trajectories[vehicle],
                lap_windows,
                start_lonlat,
                end_lonlat,
            )
        )
    passages = pd.concat(per_vehicle, ignore_index=True)
    identified_source = identify_kml_source_pass(passages)
    if identified_source != DISCOVERY_SAMPLE:
        raise ValueError(
            f"KML端点最佳吻合通过为{identified_source}，与记录来源{DISCOVERY_SAMPLE}不一致"
        )
    enriched = enrich_coordinate_passages(
        passages,
        rinex_summaries,
        solution_frames_by_vehicle,
        matched_by_vehicle,
        anomaly_detail,
        load_doppler_speed_frames(),
    )
    ANOMALY_REPORT_DIR.mkdir(parents=True, exist_ok=True)
    enriched.to_csv(
        ANOMALY_REPORT_DIR / "环形道_遮挡候选坐标段_三车每圈通过诊断.csv",
        index=False,
        encoding="utf-8-sig",
    )
    coordinate_recurrence_summary(enriched).to_csv(
        ANOMALY_REPORT_DIR / "环形道_遮挡候选坐标段_重复验证统计.csv",
        index=False,
        encoding="utf-8-sig",
    )
    return enriched


def persistent_interval_text(vehicle: str, intervals_by_vehicle) -> str:
    """把指定车辆的持续异常区间格式化为报告可直接使用的中文文本。"""
    intervals = intervals_by_vehicle.get(vehicle, [])
    if not intervals:
        return "无"
    return "; ".join(
        f"{pd.Timestamp(start).strftime('%Y-%m-%d %H:%M:%S')} 至 {pd.Timestamp(end).strftime('%Y-%m-%d %H:%M:%S')}"
        for start, end in intervals
    )


def plot_anomaly_sensitivity_improvement(summary: pd.DataFrame) -> None:
    """绘制异常剔除前后地图匹配指标及下降量；结果属于敏感性分析。"""
    figure_dir = FORMAL_MAP_FIG_DIR
    figure_dir.mkdir(parents=True, exist_ok=True)
    vehicles = summary["对象"].tolist()
    x = np.arange(len(vehicles))
    metrics = [
        ("Mean", "全量Mean_m", "剔除后Mean_m"),
        ("RMSE", "全量RMSE_m", "剔除后RMSE_m"),
        ("P95", "全量P95_m", "剔除后P95_m"),
        ("Max", "全量Max_m", "剔除后Max_m"),
    ]
    fig, axes = plt.subplots(1, 4, figsize=(16, 5), sharex=True)
    width = 0.34
    for ax, (title, full_col, filtered_col) in zip(axes, metrics):
        full = summary[full_col].to_numpy(dtype=float)
        filtered = summary[filtered_col].to_numpy(dtype=float)
        improvement = full - filtered
        ax.bar(x - width / 2, full, width, color="#0057b8", label="全量")
        ax.bar(x + width / 2, filtered, width, color="#ff7f0e", label="剔除后")
        for i, value in enumerate(improvement):
            ax.text(i, max(full[i], filtered[i]) + 0.25, f"下降 {value:.2f} m", ha="center", va="bottom", fontsize=9)
        ax.set_title(f"{title} 剔除前后对比")
        ax.set_ylabel("Distance (m)")
        ax.set_xticks(x)
        ax.set_xticklabels(vehicles)
        ax.grid(True, axis="y", alpha=0.25)
        ax.legend(loc="upper right")
    fig.tight_layout()
    fig.savefig(figure_dir / "环形道_正式运动段_剔除前后地图匹配误差改善.png", dpi=180)
    plt.close(fig)


def build_speed_and_lap_outputs(
    loop,
    full_matched_by_vehicle,
    trajectories,
    intervals_by_vehicle,
    utm_track,
):
    """生成原始/投影速度、圈次和速度档结果，并写出表格与图件。

    速度图保留 `FULL_START` 之后的数据，用来展示准备段和起跑判定；正式误差统计
    仍只在 `START` 到 `END` 之间计算。
    """
    raw_speed_by_vehicle = {}
    projected_speed_by_vehicle = {}
    lap_rows = []
    raw_summary_rows = []
    projected_summary_rows = []
    common_zero_station = main_formal_start_station(full_matched_by_vehicle)

    for vehicle, trajectory in trajectories.items():
        raw_speed = compute_speed_series(trajectory, loop["projection"], "speed")
        raw_speed_by_vehicle[vehicle] = raw_speed
        write_csv(MAP_VALIDATION_DIR / f"{vehicle}_速度时间序列.csv", raw_speed)
        raw_summary_rows.append(speed_summary_row(vehicle, raw_speed["speed_kmh"], "速度"))

        full_matched = full_matched_by_vehicle[vehicle]
        projected_speed = compute_projected_speed_series(full_matched, utm_track)
        projected_speed_by_vehicle[vehicle] = projected_speed
        write_csv(MAP_VALIDATION_DIR / f"{vehicle}_电子地图投影后速度时间序列.csv", projected_speed)
        projected_summary_rows.append(speed_summary_row(vehicle, projected_speed["projected_speed_kmh"], "投影后速度"))

        lap_rows.extend(
            compute_lap_rows(
                vehicle,
                full_matched,
                utm_track,
                common_zero_station,
            )
        )

    raw_summary = pd.DataFrame(raw_summary_rows)
    projected_summary = pd.DataFrame(projected_summary_rows)
    lap_summary = pd.DataFrame(lap_rows)
    speed_stage_summary = build_speed_stage_summary(projected_speed_by_vehicle)
    raw_summary.to_csv(MAP_VALIDATION_DIR / "环形道_三车速度统计.csv", index=False, encoding="utf-8-sig")
    projected_summary.to_csv(MAP_VALIDATION_DIR / "环形道_三车电子地图投影后速度统计.csv", index=False, encoding="utf-8-sig")
    lap_summary.to_csv(MAP_VALIDATION_DIR / "环形道_三车每圈开始时刻_准备段结束起算.csv", index=False, encoding="utf-8-sig")
    speed_stage_summary.to_csv(MAP_VALIDATION_DIR / "环形道_三车速度档统计_准备段结束起算.csv", index=False, encoding="utf-8-sig")
    plot_raw_speed(raw_speed_by_vehicle, speed_stage_summary, intervals_by_vehicle)
    plot_projected_speed(projected_speed_by_vehicle, speed_stage_summary, intervals_by_vehicle)
    return raw_summary, projected_summary, speed_stage_summary


def plot_analysis_scope(utm_track, full_matched_by_vehicle, intervals_by_vehicle) -> None:
    """在一张图中说明准备段、正式时段和共同沿线里程零点。"""
    colors = {"主站": "#0057b8", "从站1": "#ff7f0e", "从站2": "#2ca02c"}
    fig, axes = plt.subplots(2, 1, figsize=(15, 9), gridspec_kw={"height_ratios": [1.35, 1.0]})

    for vehicle in ["主站", "从站1", "从站2"]:
        speed = pd.read_csv(
            MAP_VALIDATION_DIR / f"{vehicle}_GNSS_Doppler速度时间序列_0700_0745.csv",
            parse_dates=["time"],
        ).set_index("time")
        smooth = pd.to_numeric(speed["doppler_speed_kmh"], errors="coerce").rolling(
            5, center=True, min_periods=1
        ).median()
        axes[0].plot(
            speed.index,
            smooth,
            color=colors[vehicle],
            lw=1.15,
            label=f"{vehicle} Doppler速度（5历元中值）",
        )

    prep_start = pd.Timestamp(PREP_START)
    prep_end = pd.Timestamp(PREP_END)
    formal_start = pd.Timestamp(START)
    formal_end = pd.Timestamp(END)
    axes[0].axvspan(prep_start, prep_end, color="#808080", alpha=0.20, label="共同静止准备段")
    axes[0].axvspan(formal_start, formal_end, color="#4c78a8", alpha=0.10, label="正式分析时段")
    axes[0].axvline(formal_start, color="black", lw=1.2, label="沿线相对位置零点时刻")
    axes[0].set_title("实验时段划分：准备段、正式分析时段与零点时刻")
    axes[0].set_ylabel("Speed (km/h)")
    axes[0].grid(True, alpha=0.25)
    dedupe_axis_legend(axes[0], loc="upper left", ncols=2)

    axes[1].plot(
        utm_track.easting_m,
        utm_track.northing_m,
        color="#555555",
        lw=1.2,
        label="固定轨道中心线",
    )
    zero = full_matched_by_vehicle["主站"].loc[formal_start:].iloc[0]
    zero_x = float(zero["proj_utm_e_m"])
    zero_y = float(zero["proj_utm_n_m"])
    zero_station = float(zero["official_station_m"])
    axes[1].scatter(zero_x, zero_y, s=90, marker="*", color="#d62728", zorder=5, label="沿线相对位置零点")
    axes[1].annotate(
        f"零点：{START}\nS={zero_station:.3f} m",
        xy=(zero_x, zero_y),
        xytext=(zero_x + 130, zero_y + 130),
        arrowprops={"arrowstyle": "->", "lw": 1.0, "color": "#333333"},
        fontsize=10,
    )
    axes[1].set_title("固定中心线上的共同零点位置")
    axes[1].set_xlabel("East (m)")
    axes[1].set_ylabel("North (m)")
    axes[1].set_aspect("equal", adjustable="box")
    axes[1].grid(True, alpha=0.25)
    axes[1].legend(loc="best")

    fig.tight_layout()
    fig.savefig(
        MAP_VALIDATION_FIG_DIR / "环形道_实验时段划分与沿线相对位置零点_三车Doppler速度.png",
        dpi=180,
    )
    plt.close(fig)


def compute_speed_series(trajectory, projection, prefix):
    """由相邻经纬度轨迹点计算逐历元水平速度。

    经纬度先投影到平面坐标，速度为水平步长除以时间差；非正时间差或超过 2 秒的
    间隔会置为 NaN，避免把数据中断误当速度。返回值保留 dt、步长和可用的 Q 字段。
    """
    east_m, north_m = lonlat_to_xy(trajectory["lon"].to_numpy(), trajectory["lat"].to_numpy(), projection)
    epoch_interval_s = trajectory.index.to_series().diff().dt.total_seconds().to_numpy()
    horizontal_step_m = np.concatenate([[np.nan], np.hypot(np.diff(east_m), np.diff(north_m))])
    speed_mps = horizontal_step_m / epoch_interval_s
    speed_mps[(epoch_interval_s <= 0.0) | (epoch_interval_s > 2.0)] = np.nan
    return pd.DataFrame(
        {
            f"{prefix}_mps": speed_mps,
            f"{prefix}_kmh": speed_mps * 3.6,
            "dt_s": epoch_interval_s,
            "horizontal_step_m": horizontal_step_m,
            "Q": trajectory["Q"] if "Q" in trajectory.columns else np.nan,
        },
        index=trajectory.index,
    )


def compute_projected_speed_series(matched, utm_track):
    """按电子地图第 5 列正式累计里程计算投影后的沿线速度。"""
    return compute_official_projected_speed(matched, utm_track.loop_length_m)


def speed_summary_row(vehicle, speed_kmh, prefix):
    """把单车速度序列汇总为历元数、均值、中位数、P95 和最大值一行。"""
    valid_speed = pd.to_numeric(speed_kmh, errors="coerce").dropna()
    return {
        "对象": vehicle,
        "历元数": int(len(valid_speed)),
        f"{prefix}均值_kmh": float(valid_speed.mean()),
        f"{prefix}中位数_kmh": float(valid_speed.median()),
        f"{prefix}P95_kmh": float(np.percentile(valid_speed, 95)),
        f"{prefix}最大值_kmh": float(valid_speed.max()),
    }


def build_speed_stage_summary(projected_speed_by_vehicle):
    """由三车投影速度共同趋势识别 30/50/80 km/h 三个实验速度阶段。"""
    speed_columns = []
    for vehicle in ["主站", "从站1", "从站2"]:
        speed_columns.append(projected_speed_by_vehicle[vehicle]["projected_speed_kmh_5epoch_median"].rename(vehicle))
    common_speed = pd.concat(speed_columns, axis=1).median(axis=1)
    common_speed = common_speed[(common_speed.index >= pd.Timestamp(START)) & (common_speed.index <= pd.Timestamp(END))]
    smooth_common_speed = common_speed.rolling(31, center=True, min_periods=1).median()

    stage2_start = first_sustained_speed_crossing(smooth_common_speed, 40.0, pd.Timestamp(START))
    stage3_start = first_sustained_speed_crossing(smooth_common_speed, 65.0, stage2_start)
    stage_starts = [pd.Timestamp(START), stage2_start, stage3_start]
    stage_ends = [stage2_start, stage3_start, pd.Timestamp(END)]

    rows = []
    for idx, ((stage_name, target_speed), start_time, end_time) in enumerate(zip(SPEED_STAGE_TARGETS, stage_starts, stage_ends), start=1):
        row = {
            "速度阶段": stage_name,
            "目标速度_kmh": target_speed,
            "开始时间": start_time.strftime("%Y-%m-%d %H:%M:%S"),
            "结束时间": end_time.strftime("%Y-%m-%d %H:%M:%S"),
            "持续时间_s": float((end_time - start_time).total_seconds()),
            "三车共同中值速度_kmh": float(smooth_common_speed[(smooth_common_speed.index >= start_time) & (smooth_common_speed.index < end_time)].median()),
            "边界说明": "三车投影后速度共同中值识别" if idx > 1 else "正式运动段起点",
        }
        for vehicle in ["主站", "从站1", "从站2"]:
            speed = projected_speed_by_vehicle[vehicle]["projected_speed_kmh_5epoch_median"]
            stage_speed = speed[(speed.index >= start_time) & (speed.index < end_time)].dropna()
            row[f"{vehicle}中位速度_kmh"] = float(stage_speed.median()) if len(stage_speed) else np.nan
        rows.append(row)
    return pd.DataFrame(rows)


def first_sustained_speed_crossing(speed, threshold_kmh, search_start):
    """寻找首次持续越过阈值的时刻，短暂尖峰不作为速度档切换点。"""
    search = speed[speed.index >= search_start]
    candidates = search[search > threshold_kmh]
    for candidate_time in candidates.index:
        confirm_window = search[(search.index >= candidate_time) & (search.index <= candidate_time + pd.Timedelta(seconds=20))]
        if len(confirm_window) and float((confirm_window > threshold_kmh).mean()) >= 0.6:
            return candidate_time
    if len(candidates):
        return candidates.index[0]
    return search.index[-1]


def main_formal_start_station(matched_by_vehicle) -> float:
    """返回正式运动起点主站的第 5 列正式累计里程坐标。"""
    main_formal = matched_by_vehicle["主站"].loc[pd.Timestamp(START) :]
    if main_formal.empty:
        raise ValueError("主站轨迹不包含正式运动起点或之后的历元")
    return float(main_formal["official_station_m"].iloc[0])


def compute_lap_rows(vehicle, full_matched, utm_track, common_zero_station):
    """用第 5 列正式累计里程返回正式起点之后的各圈起始时刻。"""
    formal_matched = full_matched.loc[pd.Timestamp(START) :]
    return build_official_lap_rows(
        vehicle,
        formal_matched,
        common_origin_station_m=common_zero_station,
        loop_length_m=utm_track.loop_length_m,
    )


def plot_raw_speed(raw_series, speed_stage_summary, intervals_by_vehicle):
    """绘制三车原始位置差分速度及相对 5 历元中值的短时波动。"""
    fig, axes = plt.subplots(2, 1, figsize=(15, 8), sharex=True, gridspec_kw={"height_ratios": [2.2, 1.0]})
    colors = {"主站": "#0057b8", "从站1": "#ff7f0e", "从站2": "#2ca02c"}
    for vehicle, data in raw_series.items():
        speed = data["speed_kmh"]
        smooth = speed.rolling(5, center=True, min_periods=1).median()
        axes[0].plot(data.index, speed, lw=1.0, color=colors[vehicle], label=f"{vehicle} 速度")
        axes[1].plot(data.index, speed - smooth, lw=0.7, color=colors[vehicle], alpha=0.9, label=f"{vehicle} 原始-平滑")
    decorate_speed_axes(axes, speed_stage_summary, intervals_by_vehicle)
    axes[0].set_title("环形道三车速度随时间变化（准备段结束起算）")
    axes[0].set_ylabel("Speed (km/h)")
    axes[1].set_title("速度短时波动（原始速度 - 5历元滑动中值）")
    axes[1].set_ylabel("Diff (km/h)")
    axes[1].set_xlabel("Time (GPST)")
    dedupe_axis_legend(axes[0], loc="upper right")
    dedupe_axis_legend(axes[1], loc="upper right")
    fig.tight_layout()
    fig.savefig(MAP_VALIDATION_FIG_DIR / "环形道_三车速度随时间变化_准备段结束起算.png", dpi=180)
    plt.close(fig)


def plot_projected_speed(projected_series, speed_stage_summary, intervals_by_vehicle):
    """分车绘制固定中心线投影速度及其 5 历元滑动中值。"""
    fig, axes = plt.subplots(3, 1, figsize=(15, 10), sharex=True)
    colors = {"主站": "#0057b8", "从站1": "#ff7f0e", "从站2": "#2ca02c"}
    for ax, vehicle in zip(axes, ["主站", "从站1", "从站2"]):
        data = projected_series[vehicle]
        ax.plot(data.index, data["projected_speed_kmh"], lw=0.55, color=colors[vehicle], alpha=0.25, label="逐历元投影速度")
        ax.plot(data.index, data["projected_speed_kmh_5epoch_median"], lw=1.25, color=colors[vehicle], label="5历元滑动中值")
        ax.set_title(f"{vehicle} 固定轨道中心线投影后速度随时间变化（准备段结束起算）")
        ax.set_ylabel("Speed (km/h)")
        dedupe_axis_legend(ax, loc="upper right")
    decorate_speed_axes(axes, speed_stage_summary, intervals_by_vehicle)
    axes[-1].set_xlabel("Time (GPST)")
    fig.tight_layout()
    fig.savefig(MAP_VALIDATION_FIG_DIR / "环形道_三车电子地图投影后速度随时间变化_准备段结束起算.png", dpi=180)
    plt.close(fig)


def decorate_speed_axes(axes, speed_stage_summary, intervals_by_vehicle):
    """给速度图统一添加准备段、正式起点和速度档边界标记。"""
    prep_start = pd.Timestamp(PREP_START)
    prep_end = pd.Timestamp(PREP_END)
    start = pd.Timestamp(START)
    for ax in axes:
        ax.axvspan(prep_start, prep_end, color="#808080", alpha=0.16, label="共同静止准备段")
        ax.axvline(start, color="black", lw=1.1)
        ax.grid(True, alpha=0.25)
    for _, row in speed_stage_summary.iloc[1:].iterrows():
        t = pd.Timestamp(row["开始时间"])
        for ax in axes:
            ax.axvline(t, color="#606060", lw=0.8, ls="--", alpha=0.65)
            ymax = ax.get_ylim()[1]
            ax.text(t, ymax, f"{int(row['目标速度_kmh'])} km/h档开始", rotation=90, va="top", ha="right", fontsize=8, color="#505050")


def build_formal_baseline_outputs(matched, baselines, intervals_by_vehicle):
    """生成全量正式时段 moving-base 基线验证明细、图件和汇总。"""
    summary_rows = []
    validation_by_rover = {}
    for rover in ["从站1", "从站2"]:
        validation = validate_horizontal_baseline_against_map(
            f"主站-{rover}",
            baselines[rover],
            matched["主站"],
            matched[rover],
        )
        validation_by_rover[rover] = validation
        write_csv(FORMAL_BASELINE_DIR / f"主站_{rover}_正式运动段基线地图误差.csv", validation)
        plot_horizontal_baseline_validation(
            f"主站-{rover} 正式运动段",
            validation,
            FORMAL_FIG_DIR / f"主站_{rover}_正式运动段基线地图验证.png",
            highlight_intervals=persistent_highlight_intervals(intervals_by_vehicle, ["主站", rover]),
        )
        summary_rows.append(summarize_horizontal_baseline_errors(f"主站-{rover}", validation))
    summary = pd.DataFrame(summary_rows)
    summary.to_csv(FORMAL_BASELINE_DIR / "环形道_正式运动段_baseline_map_validation_summary.csv", index=False, encoding="utf-8-sig")
    return summary, validation_by_rover


def build_filtered_baseline_outputs(filtered_matched, baselines, intervals_by_vehicle):
    """用剔除异常后的轨迹生成基线验证明细、图件和汇总。"""
    summary_rows = []
    validation_by_rover = {}
    for rover in ["从站1", "从站2"]:
        validation = validate_horizontal_baseline_against_map(
            f"主站-{rover} 剔除后",
            baselines[rover],
            filtered_matched["主站"],
            filtered_matched[rover],
        )
        validation_by_rover[rover] = validation
        write_csv(FORMAL_BASELINE_DIR / f"主站_{rover}_正式运动段_剔除后基线地图误差.csv", validation)
        plot_horizontal_baseline_validation(
            f"主站-{rover} 正式运动段剔除后",
            validation,
            FORMAL_FIG_DIR / f"主站_{rover}_正式运动段_剔除后基线地图验证.png",
            highlight_intervals=persistent_highlight_intervals(intervals_by_vehicle, ["主站", rover]),
        )
        summary_rows.append(summarize_horizontal_baseline_errors(f"主站-{rover} 剔除后", validation))
    summary = pd.DataFrame(summary_rows)
    summary.to_csv(
        FORMAL_BASELINE_DIR / "环形道_正式运动段_剔除后_baseline_map_validation_summary.csv",
        index=False,
        encoding="utf-8-sig",
    )
    return summary, validation_by_rover


def build_baseline_component_residual_summary(full_validations, filtered_validations):
    """汇总两条主从基线在全量/剔除后口径下的 E、N 分量残差。"""
    rows = []
    for rover in ["从站1", "从站2"]:
        rows.append(component_residual_row(f"主站-{rover}", "全量正式运动段", full_validations[rover]))
        rows.append(component_residual_row(f"主站-{rover}", "剔除全部异常段后", filtered_validations[rover]))
    summary = pd.DataFrame(rows)
    summary.to_csv(
        FORMAL_BASELINE_DIR / "环形道_正式运动段_EN_component_residual_summary.csv",
        index=False,
        encoding="utf-8-sig",
    )
    return summary


def component_residual_row(label: str, scope: str, validation: pd.DataFrame) -> dict:
    """把一份基线验证表压缩为 E/N 均值、RMSE 和相关系数一行。"""
    delta_e = pd.to_numeric(validation["delta_e_m"], errors="coerce")
    delta_n = pd.to_numeric(validation["delta_n_m"], errors="coerce")
    corr = float(delta_e.corr(delta_n)) if delta_e.notna().sum() > 1 and delta_n.notna().sum() > 1 else float("nan")
    return {
        "对象": label,
        "统计口径": scope,
        "历元数": int(len(validation)),
        "E残差均值_m": float(delta_e.mean()),
        "N残差均值_m": float(delta_n.mean()),
        "E残差RMSE_m": rmse(delta_e),
        "N残差RMSE_m": rmse(delta_n),
        "EN相关系数": corr,
    }


def plot_baseline_filter_improvement(full_summary: pd.DataFrame, filtered_summary: pd.DataFrame) -> None:
    """绘制基线验证指标在异常剔除前后的变化。"""
    rows = []
    for rover in ["主站-从站1", "主站-从站2"]:
        full = full_summary[full_summary["label"] == rover].iloc[0]
        filtered = filtered_summary[filtered_summary["label"] == f"{rover} 剔除后"].iloc[0]
        rows.append((rover, full, filtered))

    metrics = [
        ("二维向量残差模长RMSE", "horizontal_vector_error_rmse_m"),
        ("二维向量残差模长P95", "horizontal_vector_error_p95_m"),
        ("长度偏差绝对值RMSE", "abs_length_error_rmse_m"),
        ("长度偏差绝对值P95", "abs_length_error_p95_m"),
    ]
    fig, axes = plt.subplots(1, 4, figsize=(16, 4.8), sharex=True)
    x = np.arange(len(rows))
    width = 0.34
    labels = [row[0] for row in rows]
    for ax, (title, column) in zip(axes, metrics):
        full_values = np.asarray([float(row[1][column]) for row in rows])
        filtered_values = np.asarray([float(row[2][column]) for row in rows])
        improvement = full_values - filtered_values
        ax.bar(x - width / 2, full_values, width, color="#0057b8", label="全量")
        ax.bar(x + width / 2, filtered_values, width, color="#ff7f0e", label="剔除后")
        for i, value in enumerate(improvement):
            ax.text(i, max(full_values[i], filtered_values[i]) + 0.08, f"下降 {value:.2f} m", ha="center", va="bottom", fontsize=8.5)
        ax.set_title(title)
        ax.set_ylabel("Error (m)")
        ax.set_xticks(x)
        ax.set_xticklabels(labels, rotation=12)
        ax.grid(True, axis="y", alpha=0.25)
        ax.legend(loc="upper right")
    fig.tight_layout()
    fig.savefig(FORMAL_FIG_DIR / "环形道_正式运动段_基线剔除前后误差改善.png", dpi=180)
    plt.close(fig)


def build_formal_mileage_diff_outputs(utm_track, matched, baselines, output_suffix=""):
    """计算并保存闭合主环线上的有符号累计里程差。

    数学模型：
    - S_i(t)：车辆 i 投影到闭合主环线后的里程坐标，范围是 [0, loop_length)。
    - S_base(t0)：正式起点时主站投影里程，作为三车共同地图零点。
    - s_i(t) = unwrap(S_i(t) - S_base(t0))，用于消除跨越闭合零点时的跳变。
    - Delta_s_rover(t) = s_rover(t) - s_base(t)，保留从站相对主站的初始沿线偏移。
    """
    summary_rows = []
    for rover in ["从站1", "从站2"]:
        detail = build_official_mileage_detail(
            matched["主站"],
            matched[rover],
            loop_length_m=utm_track.loop_length_m,
        )
        detail = detail.join(baselines[rover][["e", "n"]], how="inner")
        if output_suffix:
            detail_path = FORMAL_BASELINE_DIR / f"{rover}_正式运动段_{output_suffix}_along_track_relative_position.csv"
        else:
            detail_path = FORMAL_BASELINE_DIR / f"{rover}_正式运动段_cumulative_mileage_diff.csv"
        write_csv(detail_path, detail)
        valid_detail = detail[detail["main_loop_valid_epoch"]]
        signed_mileage_diff_m = detail["signed_mileage_diff_m"]
        abs_mileage_diff_m = detail["abs_mileage_diff_m"]
        summary_rows.append(
            {
                "rover": f"主站-{rover}",
                "epochs": int(len(detail)),
                "loop_length_m": float(utm_track.loop_length_m),
                "initial_signed_mileage_diff_m": float(signed_mileage_diff_m.iloc[0]),
                "final_signed_mileage_diff_m": float(signed_mileage_diff_m.iloc[-1]),
                "abs_mileage_diff_p95_m": percentile(abs_mileage_diff_m, 95),
                "abs_mileage_diff_max_m": float(np.nanmax(abs_mileage_diff_m)),
                "main_loop_valid_epochs": int(len(valid_detail)),
                "main_loop_valid_percent": float(len(valid_detail) / len(detail) * 100.0),
                "valid_abs_mileage_diff_p95_m": percentile(valid_detail["abs_mileage_diff_m"], 95),
                "valid_abs_mileage_diff_max_m": float(valid_detail["abs_mileage_diff_m"].max()),
            }
        )
    summary = pd.DataFrame(summary_rows)
    if output_suffix:
        summary_path = FORMAL_BASELINE_DIR / f"环形道_正式运动段_{output_suffix}_along_track_relative_position_summary.csv"
    else:
        summary_path = FORMAL_BASELINE_DIR / "环形道_正式运动段_cumulative_mileage_diff_summary.csv"
    summary.to_csv(summary_path, index=False, encoding="utf-8-sig")
    return summary


def load_mileage_diff_detail(rover: str) -> pd.DataFrame:
    """读取指定从站的累计里程差明细，并恢复排序后的时间索引。"""
    detail = pd.read_csv(FORMAL_BASELINE_DIR / f"{rover}_正式运动段_cumulative_mileage_diff.csv")
    detail["time"] = pd.to_datetime(detail["time"])
    return detail.set_index("time").sort_index()


def build_mileage_stage_outputs(speed_stage_summary: pd.DataFrame) -> pd.DataFrame:
    """按速度阶段汇总两从站沿线相对位置差的起点、终点和变化量。"""
    rows = []
    for rover, label in [("从站1", "主站-从站1"), ("从站2", "主站-从站2")]:
        detail = load_mileage_diff_detail(rover)
        for _, stage in speed_stage_summary.iterrows():
            start_time = pd.Timestamp(stage["开始时间"])
            end_time = pd.Timestamp(stage["结束时间"])
            stage_detail = detail[(detail.index >= start_time) & (detail.index <= end_time)]
            if stage_detail.empty:
                continue
            start_diff = float(stage_detail["signed_mileage_diff_m"].iloc[0])
            end_diff = float(stage_detail["signed_mileage_diff_m"].iloc[-1])
            rows.append(
                {
                    "对象": label,
                    "速度阶段": stage["速度阶段"],
                    "开始时间": start_time.strftime("%Y-%m-%d %H:%M:%S"),
                    "结束时间": end_time.strftime("%Y-%m-%d %H:%M:%S"),
                    "起点有符号沿线位置差_m": start_diff,
                    "终点有符号沿线位置差_m": end_diff,
                    "阶段变化量_m": end_diff - start_diff,
                }
            )
    summary = pd.DataFrame(rows)
    summary.to_csv(FORMAL_BASELINE_DIR / "环形道_正式运动段_分速度阶段有符号沿线位置差.csv", index=False, encoding="utf-8-sig")
    return summary


def plot_cumulative_mileage_diff_time(speed_stage_summary: pd.DataFrame, intervals_by_vehicle) -> None:
    """绘制两条有符号累计里程差时序，并标出速度档和持续异常段。"""
    fig, axes = plt.subplots(2, 1, figsize=(15, 7.5), sharex=True)
    plot_specs = [("从站1", "主站-从站1", "#0057b8"), ("从站2", "主站-从站2", "#ff7f0e")]
    for ax, (rover, label, color) in zip(axes, plot_specs):
        detail = load_mileage_diff_detail(rover)
        ax.plot(detail.index, detail["signed_mileage_diff_m"], color=color, lw=1.05, label="有符号累计里程差")
        add_persistent_highlights(ax, intervals_by_vehicle, ["主站", rover])
        for _, stage in speed_stage_summary.iloc[1:].iterrows():
            t = pd.Timestamp(stage["开始时间"])
            ax.axvline(t, color="#606060", lw=0.9, ls="--", alpha=0.75)
            ax.text(t, ax.get_ylim()[1], stage["速度阶段"].split("速度")[0], rotation=90, va="top", ha="right", fontsize=8, color="#505050")
        ax.axhline(0.0, color="black", lw=0.8)
        ax.set_title(f"{label} 有符号累计里程差随时间变化")
        ax.set_ylabel("Signed diff (m)")
        ax.grid(True, alpha=0.25)
        dedupe_axis_legend(ax, loc="upper right")
    axes[-1].set_xlabel("Time (GPST)")
    fig.tight_layout()
    fig.savefig(FORMAL_FIG_DIR / "环形道_正式运动段_累计里程差随时间变化.png", dpi=180)
    plt.close(fig)


def unwrap_station_from_common_zero(station: np.ndarray, common_zero_station: float, loop_length: float) -> np.ndarray:
    """把闭合环线的模里程坐标展开为相对共同零点的连续里程序列。

    闭合主环线的原始里程坐标在 [0, L) 内循环。相邻历元跨越 0/L 断点时，
    直接相减会产生接近 L 的假跳变。这里把每个相邻差值折回 [-L/2, L/2)，
    再累加成连续里程。
    """
    loop_station_m = np.asarray(station, dtype=float)
    initial_offset_m = ((loop_station_m[0] - common_zero_station + loop_length / 2.0) % loop_length) - loop_length / 2.0
    if len(loop_station_m) == 1:
        return np.asarray([initial_offset_m], dtype=float)
    station_delta_m = np.diff(loop_station_m)
    station_delta_m = ((station_delta_m + loop_length / 2.0) % loop_length) - loop_length / 2.0
    return initial_offset_m + np.concatenate([[0.0], np.cumsum(station_delta_m)])


def plot_formal_baseline_length(validations, intervals_by_vehicle) -> None:
    """绘制 RTK/地图参考基线长度及二者差值的增强时序图。"""
    fig, axes = plt.subplots(4, 1, figsize=(15, 11), sharex=True, gridspec_kw={"height_ratios": [2.0, 1.0, 2.0, 1.0]})
    for i, rover in enumerate(["从站1", "从站2"]):
        validation = validations[rover]
        ax_len = axes[i * 2]
        ax_err = axes[i * 2 + 1]
        ax_len.plot(validation.index, validation["ref_horizontal_length_m"], color="#ff7f0e", lw=1.05, ls="--", alpha=0.85, label="地图参考水平长度")
        ax_len.plot(validation.index, validation["solved_horizontal_length_m"], color="#0057b8", lw=1.25, alpha=0.95, label="RTK解算水平基线长度")
        add_persistent_highlights(ax_len, intervals_by_vehicle, ["主站", rover])
        ax_len.set_title(f"主站-{rover} 正式运动段基线长度随时间变化")
        ax_len.set_ylabel("Length (m)")
        ax_len.grid(True, alpha=0.25)
        dedupe_axis_legend(ax_len, loc="upper right")
        diff = validation["solved_horizontal_length_m"] - validation["ref_horizontal_length_m"]
        ax_err.plot(validation.index, diff, color="#2ca02c", lw=0.9, label="长度差值：RTK - 电子地图")
        add_persistent_highlights(ax_err, intervals_by_vehicle, ["主站", rover])
        ax_err.axhline(0.0, color="black", lw=0.8)
        ax_err.axhline(diff.mean(), color="#d62728", lw=1.0, ls="--", label=f"均值 {diff.mean():.3f} m")
        ax_err.set_ylabel("Diff (m)")
        ax_err.grid(True, alpha=0.25)
        dedupe_axis_legend(ax_err, loc="upper right")
    axes[-1].set_xlabel("Time (GPST)")
    fig.tight_layout()
    fig.savefig(FORMAL_FIG_DIR / "环形道_正式运动段基线长度随时间变化_增强显示.png", dpi=180)
    plt.close(fig)


def load_speed_series(vehicle: str) -> pd.DataFrame:
    """读取指定车辆 GPS L1 Doppler 速度，用于正式报告组合图。"""
    speed = pd.read_csv(
        MAP_VALIDATION_DIR / f"{vehicle}_GNSS_Doppler速度时间序列_0700_0745.csv"
    )
    speed["time"] = pd.to_datetime(speed["time"])
    return speed.set_index("time").sort_index()


def plot_formal_baseline_length_speed(validations, intervals_by_vehicle) -> None:
    """把主从基线长度与对应两车 Doppler 速度叠加到组合图。"""
    speed_by_vehicle = {vehicle: load_speed_series(vehicle) for vehicle in ["主站", "从站1", "从站2"]}
    fig, axes = plt.subplots(2, 1, figsize=(15, 8.5), sharex=True)
    colors = {"主站": "#0057b8", "从站1": "#ff7f0e", "从站2": "#2ca02c"}
    for ax, rover in zip(axes, ["从站1", "从站2"]):
        validation = validations[rover]
        ax.plot(validation.index, validation["solved_horizontal_length_m"], color="#222222", lw=1.1, label="RTK水平基线长度")
        ax.plot(validation.index, validation["ref_horizontal_length_m"], color="#d62728", lw=1.0, ls="--", label="地图参考水平长度")
        add_persistent_highlights(ax, intervals_by_vehicle, ["主站", rover])
        ax.set_title(f"主站-{rover} 正式运动段基线长度与速度随时间变化")
        ax.set_ylabel("Length (m)")
        ax.grid(True, alpha=0.25)

        ax_speed = ax.twinx()
        for vehicle in ["主站", rover]:
            speed = speed_by_vehicle[vehicle].loc[validation.index.min() : validation.index.max()]
            smooth_speed = pd.to_numeric(
                speed["doppler_speed_kmh"], errors="coerce"
            ).rolling(5, center=True, min_periods=1).median()
            ax_speed.plot(
                speed.index,
                smooth_speed,
                color=colors[vehicle],
                lw=0.9,
                alpha=0.62,
                label=f"{vehicle} Doppler速度",
            )
        ax_speed.set_ylabel("Speed (km/h)")
        ax_speed.grid(False)

        handles, labels = ax.get_legend_handles_labels()
        speed_handles, speed_labels = ax_speed.get_legend_handles_labels()
        combined = {}
        for handle, label in zip(handles + speed_handles, labels + speed_labels):
            if label and label not in combined:
                combined[label] = handle
        ax.legend(combined.values(), combined.keys(), loc="upper right", ncol=2)
    axes[-1].set_xlabel("Time (GPST)")
    fig.tight_layout()
    fig.savefig(
        FORMAL_FIG_DIR / "环形道_正式运动段基线长度与Doppler速度随时间变化.png",
        dpi=180,
    )
    plt.close(fig)


def plot_formal_baseline_en_residuals(validations, intervals_by_vehicle) -> None:
    """绘制两条主从基线的 E/N 分量残差及其均值。"""
    fig, axes = plt.subplots(2, 1, figsize=(15, 8), sharex=True)
    for ax, rover in zip(axes, ["从站1", "从站2"]):
        validation = validations[rover]
        ax.plot(validation.index, validation["delta_e_m"], color="#0057b8", lw=0.9, label="E残差：RTK - 地图参考")
        ax.plot(validation.index, validation["delta_n_m"], color="#ff7f0e", lw=0.9, label="N残差：RTK - 地图参考")
        add_persistent_highlights(ax, intervals_by_vehicle, ["主站", rover])
        ax.axhline(0.0, color="black", lw=0.8)
        ax.axhline(validation["delta_e_m"].mean(), color="#0057b8", lw=0.9, ls="--", alpha=0.8, label=f"E均值 {validation['delta_e_m'].mean():.3f} m")
        ax.axhline(validation["delta_n_m"].mean(), color="#ff7f0e", lw=0.9, ls="--", alpha=0.8, label=f"N均值 {validation['delta_n_m'].mean():.3f} m")
        ax.set_title(f"主站-{rover} 正式运动段 E/N 基线残差随时间变化")
        ax.set_ylabel("Residual (m)")
        ax.grid(True, alpha=0.25)
        dedupe_axis_legend(ax, loc="upper right", ncol=2)
    axes[-1].set_xlabel("Time (GPST)")
    fig.tight_layout()
    fig.savefig(FORMAL_FIG_DIR / "环形道_正式运动段_EN残差随时间变化.png", dpi=180)
    plt.close(fig)


def rmse(values) -> float:
    """忽略非有限值后计算均方根；无有效值时返回 NaN。"""
    arr = np.asarray(values, dtype=float)
    arr = arr[np.isfinite(arr)]
    return float(math.sqrt(float(np.mean(arr * arr)))) if len(arr) else float("nan")


def percentile(values, q) -> float:
    """忽略非有限值后计算指定百分位；无有效值时返回 NaN。"""
    arr = np.asarray(values, dtype=float)
    arr = arr[np.isfinite(arr)]
    return float(np.percentile(arr, q)) if len(arr) else float("nan")


def f3(value) -> str:
    """把报告数值统一格式化为 3 位小数。"""
    return f"{float(value):.3f}"


def f2(value) -> str:
    """把报告百分比统一格式化为 2 位小数并附加百分号。"""
    return f"{float(value):.2f}%"


def table(headers, rows) -> str:
    """生成列数严格一致的 Markdown 表格文本。"""
    expected = len(headers)
    if expected == 0:
        raise ValueError("table: 表头不得为空")
    lines = [
        "| " + " | ".join(escape_markdown_table_cell(cell) for cell in headers) + " |",
        "| " + " | ".join(["---"] * expected) + " |",
    ]
    for row_number, row in enumerate(rows, start=1):
        if len(row) != expected:
            raise ValueError(f"table: 数据行{row_number}期望{expected}列，实际{len(row)}列")
        lines.append("| " + " | ".join(escape_markdown_table_cell(cell) for cell in row) + " |")
    return "\n".join(lines)


def escape_markdown_table_cell(value) -> str:
    """转义 Markdown 表格单元格中的反斜杠、竖线和换行。"""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\n", "<br>")


def parse_markdown_table_row(line: str) -> list[str]:
    """解析本项目生成的 Markdown 表格行，并还原转义字符与换行。"""
    stripped = line.strip()
    if not (stripped.startswith("|") and stripped.endswith("|")):
        raise ValueError(f"Markdown表格行格式无效: {line!r}")
    content = stripped[1:-1]
    cells = []
    current = []
    index = 0
    while index < len(content):
        char = content[index]
        if char == "\\" and index + 1 < len(content) and content[index + 1] in {"\\", "|"}:
            current.append(content[index + 1])
            index += 2
            continue
        if char == "|":
            cells.append("".join(current).strip().replace("<br>", "\n"))
            current = []
        else:
            current.append(char)
        index += 1
    cells.append("".join(current).strip().replace("<br>", "\n"))
    return cells


# 报告格式化函数依赖的 DataFrame 最小字段契约。上游列名变化时，应先更新生成端，
# 再审查这里和相应测试；不要通过静默填默认值掩盖数据接口不兼容。
REPORT_FRAME_CONTRACTS = {
    "anomaly_summary_rows": (
        "对象",
        "短时异常段数",
        "持续异常段数",
        "异常区段历元数",
        "最大垂直股道距离_m",
    ),
    "continuity_conclusion_text": (
        "RINEX_中断次数",
        "RINEX_缺失历元数",
        "定位解_中断次数",
        "定位解_缺失历元数",
    ),
    "coordinate_passage_conclusion_text": (
        "样本性质/验证角色",
        "是否定位解中断",
        "是否异常段重叠",
        "是否完整通过坐标段",
    ),
    "coordinate_recurrence_summary": (
        "样本性质/验证角色",
        "是否定位解中断",
        "是否异常段重叠",
        "是否完整通过坐标段",
    ),
    "coordinate_passage_rows": (
        "对象",
        "圈次",
        "进入时间",
        "离开时间",
        "是否定位解中断",
        "RINEX完整率_pct",
        "最大d_perp_m",
        "是否异常段重叠",
        "是否完整通过坐标段",
        "样本性质/验证角色",
    ),
}


def require_frame_columns(frame: pd.DataFrame, helper: str, required=None) -> None:
    """校验报告辅助函数所需的 DataFrame 字段契约，缺列时给出明确错误。"""
    expected = tuple(required if required is not None else REPORT_FRAME_CONTRACTS[helper])
    missing = [column for column in expected if column not in frame.columns]
    if missing:
        raise ValueError(f"{helper}: DataFrame 缺少列 {missing!r}；现有列 {frame.columns.tolist()!r}")


def strict_boolean_series(values: pd.Series, helper: str, column: str) -> pd.Series:
    """只接受明确的布尔表示，拒绝可能被 Python 错判真假的含糊值。"""
    parsed = []
    true_strings = {"true", "1", "是"}
    false_strings = {"false", "0", "否"}
    for index, value in values.items():
        result = None
        if isinstance(value, (bool, np.bool_)):
            result = bool(value)
        elif isinstance(value, (int, float, np.integer, np.floating)) and not pd.isna(value):
            if value == 1:
                result = True
            elif value == 0:
                result = False
        elif isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in true_strings:
                result = True
            elif normalized in false_strings:
                result = False
        if result is None:
            raise ValueError(
                f"{helper}: 列 {column!r} 行 {index!r} 的布尔值无效，原值={value!r}；"
                "仅接受 bool、0/1、true/false/1/0/是/否"
            )
        parsed.append(result)
    return pd.Series(parsed, index=values.index, dtype=bool, name=values.name)


def anomaly_summary_rows(anomaly_summary: pd.DataFrame) -> list[list[str]]:
    """把本次运行计算出的各车异常汇总格式化为报告表格行。"""
    if anomaly_summary.empty:
        return []
    require_frame_columns(anomaly_summary, "anomaly_summary_rows")
    rows = []
    for vehicle in ["主站", "从站1", "从站2"]:
        row = anomaly_summary[anomaly_summary["对象"] == vehicle].iloc[0]
        short_count = int(row["短时异常段数"])
        persistent_count = int(row["持续异常段数"])
        rows.append(
            [
                vehicle,
                str(short_count),
                str(persistent_count),
                str(short_count + persistent_count),
                str(int(row["异常区段历元数"])),
                f3(row["最大垂直股道距离_m"]),
            ]
        )
    return rows


def _interruption_mask(frame: pd.DataFrame, prefix: str) -> pd.Series:
    """依据中断数、缺失数和实际历元数生成 RINEX/定位解中断掩码。"""
    interruption_count = pd.to_numeric(
        frame.get(f"{prefix}_中断次数", pd.Series(0, index=frame.index)), errors="coerce"
    ).fillna(0)
    missing_count = pd.to_numeric(
        frame.get(f"{prefix}_缺失历元数", pd.Series(0, index=frame.index)), errors="coerce"
    ).fillna(0)
    actual_count = pd.to_numeric(
        frame.get(f"{prefix}_实际历元数", pd.Series(1, index=frame.index)), errors="coerce"
    ).fillna(0)
    return (interruption_count > 0) | (missing_count > 0) | (actual_count <= 0)


def continuity_conclusion_text(rinex_diagnosis: pd.DataFrame) -> str:
    """生成连续性诊断结论文字，但不据此新增或修改异常类别。"""
    if rinex_diagnosis.empty:
        return "无记录，无法评价 RINEX 原始观测与定位解连续性。"
    require_frame_columns(rinex_diagnosis, "continuity_conclusion_text")
    total = int(len(rinex_diagnosis))
    rinex_broken = int(_interruption_mask(rinex_diagnosis, "RINEX").sum()) if total else 0
    solution_broken = int(_interruption_mask(rinex_diagnosis, "定位解").sum()) if total else 0
    return (
        f"共 {total} 个异常段，分别检查前后各 30 s 窗口，发现 "
        f"RINEX 原始观测中断 {rinex_broken} 段、定位解中断 {solution_broken} 段。"
        "RINEX 原始观测连续性、定位解连续性、卫星数量与解质量均为原因诊断项，"
        "不改变短时异常段/持续异常段分类；RINEX 中断、定位解中断和地图匹配偏差也不能相互等同。"
    )


def coordinate_passage_conclusion_text(passages: pd.DataFrame) -> str:
    """生成空间重复性结论，并把 KML 发现样本排除在独立验证之外。"""
    if passages.empty:
        return "无记录，无法评价固定经纬度遮挡候选段的空间重复性。"
    require_frame_columns(passages, "coordinate_passage_conclusion_text")
    summary = coordinate_recurrence_summary(passages).set_index("统计口径")
    all_rows = summary.loc["全部坐标段通过"]
    independent = summary.loc["独立重复验证"]
    discovery_count = int((passages["样本性质/验证角色"] == DISCOVERY_ROLE).sum())
    return (
        f"全部 {int(all_rows['样本数'])} 次通过中 {int(all_rows['定位解中断数'])} 次定位解中断；"
        f"独立重复验证 {int(independent['样本数'])} 次，其中 "
        f"{int(independent['定位解中断数'])} 次定位解中断、"
        f"{int(independent['异常段重叠数'])} 次与异常段重叠，"
        f"{int(independent['完整通过数'])} 次完整通过、"
        f"{int(independent['末端截断数'])} 次末端截断。"
        f"KML 坐标来自 {discovery_count} 个发现样本，发现样本不计入独立重复验证。"
    )


def coordinate_passage_rows(passages: pd.DataFrame) -> list[list[str]]:
    """把所有车辆/圈次的空间通过记录格式化为可读报告表格行。"""
    if passages.empty:
        return []
    require_frame_columns(passages, "coordinate_passage_rows")
    parsed = passages.copy()
    for column in ("是否定位解中断", "是否异常段重叠", "是否完整通过坐标段"):
        parsed[column] = strict_boolean_series(parsed[column], "coordinate_passage_rows", column)
    rows = []
    ordered = parsed.sort_values(["对象", "圈次"])
    for _, row in ordered.iterrows():
        rows.append(
            [
                str(row["对象"]),
                str(int(row["圈次"])),
                pd.Timestamp(row["进入时间"]).strftime("%H:%M:%S"),
                pd.Timestamp(row["离开时间"]).strftime("%H:%M:%S"),
                "是" if row["是否定位解中断"] else "否",
                f3(row["RINEX完整率_pct"]),
                f3(row["最大d_perp_m"]),
                "是" if row["是否异常段重叠"] else "否",
                "完整" if row["是否完整通过坐标段"] else "末端截断",
                str(row["样本性质/验证角色"]),
            ]
        )
    return rows


def row_by_label(df, label):
    """按 ``label`` 精确取得唯一报告汇总行；缺失时让调用方立即失败。"""
    return df[df["label"] == label].iloc[0]


def build_report(
    map_summary,
    anomaly_sensitivity_summary,
    anomaly_detail,
    rinex_diagnosis,
    coordinate_passages,
    baseline_summary,
    baseline_filtered_summary,
    en_residual_summary,
    mileage_summary,
    mileage_filtered_summary,
    speed_summary,
    projected_speed_summary,
    speed_stage_summary,
    mileage_stage_summary,
    intervals_by_vehicle,
) -> str:
    """把各阶段统计结果组装为完整 Markdown 报告正文。

    本函数只负责取值、格式化和组织章节，不重新计算分析指标。返回字符串由
    ``main()`` 写入 ``REPORT_MD``；正文引用的图件必须已经由上游阶段生成。
    """
    main = row_by_label(map_summary, "主站 正式运动段")
    rover1 = row_by_label(map_summary, "从站1 正式运动段")
    rover2 = row_by_label(map_summary, "从站2 正式运动段")
    b1 = baseline_summary[baseline_summary["label"] == "主站-从站1"].iloc[0]
    b2 = baseline_summary[baseline_summary["label"] == "主站-从站2"].iloc[0]
    bf1 = baseline_filtered_summary[baseline_filtered_summary["label"] == "主站-从站1 剔除后"].iloc[0]
    bf2 = baseline_filtered_summary[baseline_filtered_summary["label"] == "主站-从站2 剔除后"].iloc[0]
    m1 = mileage_summary[mileage_summary["rover"] == "主站-从站1"].iloc[0]
    m2 = mileage_summary[mileage_summary["rover"] == "主站-从站2"].iloc[0]
    mf1 = mileage_filtered_summary[mileage_filtered_summary["rover"] == "主站-从站1"].iloc[0]
    mf2 = mileage_filtered_summary[mileage_filtered_summary["rover"] == "主站-从站2"].iloc[0]
    f_main = anomaly_sensitivity_summary[anomaly_sensitivity_summary["对象"] == "主站"].iloc[0]
    f_rover1 = anomaly_sensitivity_summary[anomaly_sensitivity_summary["对象"] == "从站1"].iloc[0]
    f_rover2 = anomaly_sensitivity_summary[anomaly_sensitivity_summary["对象"] == "从站2"].iloc[0]
    persistent_descriptions = "；".join(
        f"{vehicle} {persistent_interval_text(vehicle, intervals_by_vehicle)}"
        for vehicle in ["主站", "从站1", "从站2"]
    )

    return "\n".join(
        [
            "# 环形道正式运动段电子地图匹配实验报告",
            "",
            "## 1. 实验目的",
            "本实验关注环形道路场景下多车 GNSS/RTK 解算结果与电子地图水平参考之间的一致性。实验目的包括：",
            "",
            "1. 将主站、从站1和从站2的解算轨迹投影到固定轨道中心线，统计垂直轨道方向误差。",
            "2. 将 moving base RTK 输出的主从 E/N 水平基线，与主从轨迹点投影到固定轨道中心线后形成的地图参考基线进行对比。",
            "3. 计算主站与从站在闭合主环线上的累计里程差，用于判断车辆之间的沿线相对位置关系。",
            "",
            "需要说明的是，电子地图在本实验中作为水平几何参考，不提供有效高程，也不等同于独立三维测量真值。因此，本文主要讨论水平位置和水平基线一致性；累计里程差用于描述车辆沿线相对位置关系，不作为独立定位精度指标。",
            "",
            "## 2. 实验数据与分析范围",
            table(
                ["项目", "内容"],
                [
                    ["实验对象", "主站、从站1、从站2三车轨迹及两条主从 moving base RTK 基线"],
                    ["电子地图参考体系", "使用固定轨道中心线，即 1zT3 与 new_2Z-T1 两段拼接形成的闭合主环线；第 5 列正式累计里程给出的环线长度为 8354.069 m"],
                    ["主站轨迹来源", "主站 .O/.N 后处理 single 轨迹"],
                    ["从站轨迹来源", "主站 single 轨迹叠加 moving base RTK 相对基线得到从站 LLH 轨迹"],
                    ["准备段", f"{PREP_START} 至 {PREP_END}，用于识别车辆由静止进入运动的起点"],
                    ["正式分析时段", f"{START} 至 {END}"],
                    ["沿线相对位置零点", f"主站在 {START} 的闭合主环线投影点"],
                ],
            ),
            "",
            "为什么采用这个统计口径：正式分析时段由速度时间序列和静止准备段共同确定。准备段只用于说明运动起点的判定依据，不参与地图匹配误差和基线误差统计。这样可以避免车辆尚未进入正式运动时的静止历元影响运动段评价。",
            "",
            "图表怎么看：下图把准备段、正式分析时段和沿线相对位置零点放在同一张图中。上半部分分别展示主站、从站1和从站2的 GPS L1 Doppler 速度 5 历元滑动中值，各车速度独立计算和展示；下半部分在固定轨道中心线上标出共同零点位置。",
            "",
            "![实验时段划分与沿线相对位置零点](utm_formal/figures/speed/环形道_实验时段划分与沿线相对位置零点_三车Doppler速度.png)",
            "",
            f"结果说明：三车在 {PREP_START} 至 {PREP_END} 处于共同静止准备段，{START} 后进入正式运动过程；正式统计从准备段结束后开始，能够避免静止历元影响运动段地图匹配和基线验证结果。",
            "",
            "需要注意的是：该速度图只表达时段和各车速度，不用三车共同中值替代单车结果，也不叠加异常色带；持续异常段只在后续诊断图中标记。",
            "",
            "![电子地图与三车轨迹Google Earth总览](utm_formal/source_template_figures/电子地图与三车轨迹_GoogleEarth总览.jpg)",
            "",
            "Google Earth 总览用于把固定轨道中心线、三车运行轨迹及周边建筑和植被放在同一卫星影像中观察。它提供空间环境背景，不参与数值计算；地图匹配误差仍以 EPSG:32650 UTM 投影结果为准。",
            "",
            "数据质量核查在正式统计前完成。本文分别保留全量轨迹、RINEX 原始观测、未按 Q 状态过滤的定位解和 moving-base 基线，以便在统一正式时段内核对地图匹配结果和数据链路连续性。",
            "",
            "## 3. 异常数据分析",
            f"异常扫描只覆盖正式运动阶段 {START} 至 {END}。本文将轨迹点到固定轨道中心线最近线段的水平垂直距离正式命名为“垂直轨道方向误差”，记为 d_perp；这里的“垂直”指水平面内垂直于轨道中心线方向，不表示高程方向。d_perp > 5 m 的历元记为异常历元，相邻异常历元间隔不超过 3 s 时合并；合并后持续时间不超过 10 s 的区段为短时异常段，超过 10 s 的区段为持续异常段。三辆车均由同一程序和同一规则自动扫描。",
            "",
            table(
                ["对象", "短时异常段数", "持续异常段数", "全部异常段数", "异常区段历元数", "最大d_perp(m)"],
                anomaly_summary_rows(anomaly_sensitivity_summary),
            ),
            "",
            f"本次运行共识别 {len(anomaly_detail)} 个异常段，其中短时异常段 {int((anomaly_detail['异常类型'] == '短时异常段').sum())} 个、持续异常段 {int((anomaly_detail['异常类型'] == '持续异常段').sum())} 个。下表列出全部持续异常段和每车 d_perp 最大的两个短时异常段；具体数量均由本次运行结果动态生成。全部异常段的逐段口径和数值见 `utm_formal/anomaly_analysis/环形道_正式运动段_全部异常段明细.csv`，汇总见 `utm_formal/anomaly_analysis/环形道_正式运动段_异常段汇总.csv`。",
            "",
            table(
                ["对象", "类型", "开始时间", "结束时间", "历元数", "持续(s)", "d_perp Mean(m)", "d_perp Max(m)", "判定依据"],
                key_anomaly_rows(anomaly_detail),
            ),
            "",
            "![异常距离时序与分类](utm_formal/anomaly_analysis/环形道_正式运动段_异常距离时序与分类.png)",
            "",
            "距离时序图按车辆展示 d_perp，并用颜色区分短时异常段和持续异常段；它回答异常发生在何时以及属于哪一种持续时间分类。",
            "",
            "![异常空间分布](utm_formal/anomaly_analysis/环形道_正式运动段_异常空间分布.png)",
            "",
            "空间分布图只绘制严格满足 d_perp > 5 m 的异常历元，用于判断异常是否集中在固定经纬度位置；合并区段内未超限的桥接历元不作为异常点绘制。",
            "",
            "### 3.1 RINEX原始观测与定位解连续性",
            continuity_conclusion_text(rinex_diagnosis),
            "",
            "![RINEX与定位解连续性诊断](utm_formal/anomaly_analysis/环形道_正式运动段_RINEX与定位解连续性诊断.png)",
            "",
            "该图逐异常段比较 RINEX 和定位解窗口完整率及最大时间间隔。完整逐段诊断、卫星数量、Doppler 可解卫星数和定位解 Q 状态见 `utm_formal/anomaly_analysis/环形道_正式运动段_异常段_RINEX与定位解连续性.csv`。这些字段用于区分观测链路、解算链路与地图匹配偏差，不派生额外异常类型。",
            "",
            "### 3.2 固定经纬度遮挡候选段空间重复性",
            "遮挡候选段由 `outputs/环形道/kml/diagnostics/截图坐标段_电子地图匹配.kml` 中的经纬度端点确定。共同累计里程零点是主站在正式起点的投影位置；同一时刻三辆车所在位置不同，因此该零点和同时刻累计里程只用于圈次展开，不能替代空间判断。本节对每辆车自己的经纬度轨迹和圈次独立寻找通过，不使用共同时间窗代替同一空间。",
            "",
            coordinate_passage_conclusion_text(coordinate_passages),
            "",
            table(
                ["对象", "圈次", "进入", "离开", "定位解中断", "RINEX完整率(%)", "最大d_perp(m)", "异常重叠", "通过情况", "样本角色"],
                coordinate_passage_rows(coordinate_passages),
            ),
            "",
            f"完整的 {len(coordinate_passages)} 次通过及 RINEX、定位解、Doppler、地图匹配诊断见 `utm_formal/anomaly_analysis/环形道_遮挡候选坐标段_三车每圈通过诊断.csv`，独立重复验证统计见 `utm_formal/anomaly_analysis/环形道_遮挡候选坐标段_重复验证统计.csv`。卫星影像中邻近建筑物和树木只能作为环境证据；同一经纬度区段在多车、多圈中重复出现解算中断，使遮挡或多路径成为高可信原因，但不能将其写成唯一证明，也不能单独排除解算方法、坐标转换或地图中心线误差。",
            "",
            "## 4. 方法与数学模型",
            "本实验按固定轨道中心线口径重新统计。固定轨道中心线由电子地图中的 `1zT3合并总(无属性版)_pos_Pieces.txt` 和 `new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt` 拼接成单一闭合主环线。地图匹配、基线参考构造和累计里程差计算均使用这条中心线；线路位置只取电子地图第 5 列正式累计里程。对不符合轨道车辆连续运动约束的历元，另给出剔除前后的地图匹配误差对比。",
            "",
            "轨迹点和固定轨道中心线点由 WGS84 经纬度转换到 EPSG:32650（WGS 84 / UTM zone 50N）平面坐标。该投影的中央经线为 117°E，中央经线尺度因子为 0.9996，假东距为 500000 m。",
            "",
            "公式（1）：P_UTM = T_EPSG:32650(lon, lat)。",
            "",
            "地图匹配采用点到有限线段的垂直投影。对轨迹点 P 和候选中心线线段端点 A、B，先计算未限制投影比例：",
            "",
            "公式（2）：t_raw = ((P - A) · (B - A)) / |B - A|²。",
            "",
            "公式（3）：t = min(1, max(0, t_raw))。",
            "",
            "公式（4）：P_match = A + t(B - A)。",
            "",
            "公式（5）：d_perp = sqrt((E_P - E_match)² + (N_P - N_match)²)。",
            "",
            "公式（6）：S_match = S_A + t(S_B - S_A)。",
            "",
            "其中 S_A 和 S_B 只取所在电子地图片段第 5 列正式累计里程的端点值。对闭合环线连续展开时：",
            "",
            "公式（7）：delta_i = ((S_i - S_(i-1) + L/2) mod L) - L/2。",
            "",
            "公式（8）：s'_i = s'_(i-1) + delta_i。",
            "",
            "公式（9）：v_proj = |s'_i - s'_(i-1)| / Delta_t。",
            "",
            "moving base RTK 基线验证使用同一历元的主从 UTM 投影点构造地图参考水平基线：",
            "",
            "公式（10）：E_map = E_match,rover - E_match,base；N_map = N_match,rover - N_match,base。",
            "",
            "公式（11）：e_vec = sqrt((E_rtk - E_map)² + (N_rtk - N_map)²)。",
            "",
            "公式（12）：Delta_s_rover(t) = s'_rover(t) - s'_base(t)。",
            "",
            "其中 L 为第 5 列正式累计里程定义的闭合环线长度 8354.069 m。相邻里程差折回 [-L/2, L/2) 后连续累加，可避免跨越 0/L 断点时出现接近整圈长度的假跳变。Delta_s_rover 为有符号沿线相对位置差，正值表示从站沿定义方向位于主站前方，负值表示位于主站后方。",
            "",
            "口径切换核查：与旧平面几何里程口径逐历元对比，三车最近线段一致率均为 100%，5 m 超限分类变化历元数为 0；正式里程相对旧几何里程的最大绝对修正约为 1.81 m。因此异常类别不变，但投影速度、圈次、累计里程差和沿线相对位置统一以正式里程重算。",
            "",
            "Doppler 速度的基本观测方程来自载波多普勒与卫星-接收机距离变化率的关系。设 D 为 RINEX 中的 L1 Doppler 观测值，lambda 为 GPS L1 波长，u 为接收机指向卫星的单位视线向量，v_s 和 v_r 分别为卫星和接收机在 ECEF 坐标系下的速度，b_dot_r 和 b_dot_s 分别为接收机钟漂和卫星钟漂对应的距离率，则每颗卫星形成一个线性方程：",
            "",
            "公式（13）：u^T v_r - b_dot_r = u^T v_s + lambda D - b_dot_s。",
            "",
            "同一历元使用多颗卫星的 Doppler 方程联合最小二乘求解 v_r 和 b_dot_r，再将 v_r 从 ECEF 转到本地 ENU 坐标，得到水平速度：",
            "",
            "公式（14）：v_Doppler = sqrt(v_E^2 + v_N^2)。",
            "",
            "本报告的 Doppler 速度采用 GPS L1 D1C 观测，卫星位置、速度和卫星钟漂由 GPS 广播星历计算；参与解算的卫星需满足高度角不低于 15 deg、S1C 不低于 30 dB-Hz，且单历元至少 5 颗可用卫星。",
            "",
            "## 5. 轨迹地图匹配结果",
            table(
                ["对象", "历元数", "Mean(m)", "Median(m)", "RMSE(m)", "P95(m)", "P99(m)", "Max(m)", "状态"],
                [
                    ["主站", str(int(main["epochs"])), f3(main["mean_m"]), f3(main["median_m"]), f3(main["rmse_m"]), f3(main["p95_m"]), f3(main["p99_m"]), f3(main["max_m"]), "Single 100.00%"],
                    ["从站1", str(int(rover1["epochs"])), f3(rover1["mean_m"]), f3(rover1["median_m"]), f3(rover1["rmse_m"]), f3(rover1["p95_m"]), f3(rover1["p99_m"]), f3(rover1["max_m"]), f"Fix {f2(rover1['fix_rate_percent'])}，Float {f2(rover1['float_rate_percent'])}"],
                    ["从站2", str(int(rover2["epochs"])), f3(rover2["mean_m"]), f3(rover2["median_m"]), f3(rover2["rmse_m"]), f3(rover2["p95_m"]), f3(rover2["p99_m"]), f3(rover2["max_m"]), f"Fix {f2(rover2['fix_rate_percent'])}，Float {f2(rover2['float_rate_percent'])}"],
                ],
            ),
            "",
            "表中 Mean、Median、RMSE、P95、P99、Max 均为垂直轨道方向误差统计，即轨迹点到固定轨道中心线最近有限线段的水平垂直距离。该结果评价的是轨迹与固定中心线水平参考的一致性，不是独立三维绝对精度。",
            "",
            "三张地图匹配图的上半部分横轴为 Longitude，经度，单位 deg；纵轴为 Latitude，纬度，单位 deg；灰色线为固定轨道中心线，彩色点为解算轨迹点，颜色表示垂直轨道方向误差，单位 m。左下图横轴为 Time(GPST)，纵轴为 Distance，单位 m，表示每个历元的垂直轨道方向误差；半透明色带表示对应车辆的持续异常段。右下图横轴为 Distance，单位 m，纵轴为 Epochs，表示不同距离区间内的历元数。",
            "",
            "![主站正式运动段地图匹配](utm_formal/figures/map_validation/主站_正式运动段_map_validation.png)",
            "",
            f"图表结论：主站全量正式运动段地图匹配 Mean 为 {f3(main['mean_m'])} m、RMSE 为 {f3(main['rmse_m'])} m、P95 为 {f3(main['p95_m'])} m；图中自动检测的持续异常段对应距离残差持续抬升，是主站全量统计尾部偏大的主要来源之一。",
            "",
            "![从站1正式运动段地图匹配](utm_formal/figures/map_validation/从站1_正式运动段_map_validation.png)",
            "",
            f"图表结论：从站1全量正式运动段地图匹配 Mean 为 {f3(rover1['mean_m'])} m、RMSE 为 {f3(rover1['rmse_m'])} m、P95 为 {f3(rover1['p95_m'])} m，整体贴合程度在三车中最好；但从站1轨迹由主站 single 叠加 moving-base 基线得到，该结果只能说明固定中心线口径下的几何贴合程度，不能解释为从站1绝对定位精度最高。",
            "",
            "![从站2正式运动段地图匹配](utm_formal/figures/map_validation/从站2_正式运动段_map_validation.png)",
            "",
            f"图表结论：从站2全量正式运动段地图匹配 Mean 为 {f3(rover2['mean_m'])} m、RMSE 为 {f3(rover2['rmse_m'])} m、P95 为 {f3(rover2['p95_m'])} m，Max 达 {f3(rover2['max_m'])} m；图中持续异常段和少量短时尖峰说明从站2存在更明显的局部偏离，需要结合 RTK 状态和地图投影结果回查。",
            "",
            f"按轨道车辆运动连续性约束，本报告采用两类异常段。持续异常段为 d_perp > 5 m、按相邻间隔不超过 3 s 合并后持续时间超过 10 s 的区段：{persistent_descriptions}；短时异常段为同一次检测中持续时间不超过 10 s 的区段。敏感性分析剔除全部异常段。",
            "",
            table(
                ["对象", "全量历元", "持续异常剔除", "短时异常剔除", "保留率(%)", "Mean全量(m)", "Mean剔除(m)", "RMSE全量(m)", "RMSE剔除(m)", "P95全量(m)", "P95剔除(m)", "Max剔除(m)"],
                anomaly_sensitivity_rows(anomaly_sensitivity_summary),
            ),
            "",
            "该表用于回答“仍按固定轨道中心线匹配，但去掉全部异常段后误差如何变化”。为更直观看出改善幅度，下面给出 Mean、RMSE、P95 和 Max 的下降量及下降比例。",
            "",
            table(
                ["对象", "Mean下降(m)", "Mean下降比例", "RMSE下降(m)", "RMSE下降比例", "P95下降(m)", "P95下降比例", "Max下降(m)", "Max下降比例"],
                anomaly_sensitivity_improvement_rows(anomaly_sensitivity_summary),
            ),
            "",
            "![剔除前后地图匹配误差改善](utm_formal/figures/map_validation/环形道_正式运动段_剔除前后地图匹配误差改善.png)",
            "",
            f"图表结论：剔除全部异常段后，三车地图匹配 RMSE 均下降，主站由 {f3(main['rmse_m'])} m 降至 {f3(f_main['剔除后RMSE_m'])} m，从站1由 {f3(rover1['rmse_m'])} m 降至 {f3(f_rover1['剔除后RMSE_m'])} m，从站2由 {f3(rover2['rmse_m'])} m 降至 {f3(f_rover2['剔除后RMSE_m'])} m。该图说明异常段对统计量影响明显，但剔除依据来自垂直轨道方向误差，因此它是敏感性分析，不是独立算法改善证明。",
            "",
            "剔除后的地图匹配图仍采用与全量图相同的三联图格式：上图为空间轨迹与固定中心线，下左为距离残差时序，下右为距离残差分布。这样可以直接观察全部异常段去除后，残差时序和分布尾部是否收敛。",
            "",
            "![主站剔除后地图匹配](utm_formal/figures/map_validation/主站_正式运动段_剔除后_map_validation.png)",
            "",
            f"图表结论：主站剔除后地图匹配 Max 降至 {f3(f_main['剔除后Max_m'])} m，距离残差尾部明显收敛，说明主站全量统计中的大残差主要由少量异常时段贡献。",
            "",
            "![主站剔除异常后Google Earth轨迹](utm_formal/source_template_figures/主站_剔除异常后_GoogleEarth.png)",
            "",
            "卫星影像补充展示主站剔除异常后的轨迹在实际场景中的位置；颜色用于与原稿图件保持一致，统计结论仍以上一幅 UTM 地图匹配图和表格为准。",
            "",
            "![从站1剔除后地图匹配](utm_formal/figures/map_validation/从站1_正式运动段_剔除后_map_validation.png)",
            "",
            f"图表结论：从站1剔除后 RMSE 为 {f3(f_rover1['剔除后RMSE_m'])} m、P95 为 {f3(f_rover1['剔除后P95_m'])} m，较全量改善幅度相对较小，符合其无持续异常段、主要受短时异常影响的特征。",
            "",
            "![从站1剔除异常后Google Earth轨迹](utm_formal/source_template_figures/从站1_剔除异常后_GoogleEarth.png)",
            "",
            "卫星影像补充展示从站1剔除异常后的轨迹与周边环境关系；该图用于空间阅读，不替代垂直轨道方向误差统计。",
            "",
            "![从站2剔除后地图匹配](utm_formal/figures/map_validation/从站2_正式运动段_剔除后_map_validation.png)",
            "",
            f"图表结论：从站2剔除后 Max 降至 {f3(f_rover2['剔除后Max_m'])} m，P95 降至 {f3(f_rover2['剔除后P95_m'])} m，说明剔除规则有效压低尾部异常；但正式判断仍需同时保留全量结果和剔除后敏感性结果。",
            "",
            "![从站2剔除异常后Google Earth轨迹](utm_formal/source_template_figures/从站2_剔除异常后_GoogleEarth.png)",
            "",
            "卫星影像补充展示从站2剔除异常后的轨迹与周边环境关系；图中的空间观感用于辅助解释，数值评价仍以 UTM 统计为准。",
            "",
            "## 6. 速度特征与速度档划分",
            "速度分析用于确定车辆由共同静止准备段进入正式运动过程的时刻，并核对实验设计中的 30 km/h、50 km/h 和 80 km/h 三个速度阶段。本文同时给出 GNSS Doppler 速度和位置差分速度：Doppler 速度由 RINEX 中 GPS L1 载波多普勒观测解算，主要用于判断车辆速度平台；位置差分速度由相邻轨迹点水平位移除以时间间隔得到，容易放大 1 Hz 位置噪声，主要作为异常核查线索。固定轨道中心线投影后速度由第 5 列正式累计里程展开后的沿线里程差除以时间间隔得到，用于判断车辆沿轨道方向的速度变化。",
            "",
            "Doppler 速度对比图使用 `utm_formal/speed/主站_GNSS_Doppler速度与位置差分速度对比.csv`、`utm_formal/speed/从站1_GNSS_Doppler速度与位置差分速度对比.csv`、`utm_formal/speed/从站2_GNSS_Doppler速度与位置差分速度对比.csv` 绘制。图中浅蓝线为逐历元位置差分速度，深蓝线为位置差分速度 5 点滑动中值；浅橙线为 GPS L1 Doppler 速度，深橙线为 Doppler 速度 5 点滑动中值。横轴为 Time(GPST)，纵轴为 Speed，单位 km/h；虚线标出 50 km/h 和 80 km/h 阶段开始时刻。该纯速度图不叠加异常色带。",
            "",
            "电子地图投影后速度图使用 `utm_formal/speed/主站_电子地图投影后速度时间序列.csv`、`utm_formal/speed/从站1_电子地图投影后速度时间序列.csv`、`utm_formal/speed/从站2_电子地图投影后速度时间序列.csv` 绘制。计算公式为 v_proj = |s'_i - s'_{i-1}| / dt，v_proj_kmh = v_proj_mps × 3.6，其中 s'_i 为第 i 个轨迹点的第 5 列正式累计里程展开坐标。浅色线为逐历元投影后沿线速度估计，深色线为 5 历元滑动中值。横轴为 Time(GPST)，纵轴为 Speed，单位 km/h。该纯速度图不叠加异常色带。",
            "",
            "两张速度图保留 07:00:00 之后的准备阶段，目的是说明共同静止准备段和正式起跑时刻的判定依据；正式地图匹配和基线误差统计仍只使用 07:11:31 至 07:45:00 的正式运动段。速度阶段边界按三车投影后速度共同中值首次跨越相邻速度档中间阈值并通过短窗口确认来识别，而不是按某一辆车的投影累计里程穿越整圈长度识别；后者描述的是几何完整圈次，容易受局部地图投影异常影响，不能代表速度阶段开始。",
            "",
            table(
                ["速度阶段", "目标速度(km/h)", "开始时间", "结束时间", "边界依据"],
                speed_stage_rows(speed_stage_summary),
            ),
            "",
            "表中三行对应实验方案中的 30 km/h、50 km/h 和 80 km/h 速度阶段。速度阶段识别结果另存为 `utm_formal/speed/环形道_三车速度档统计_准备段结束起算.csv`，其中包含三车投影后速度中位数等核查值。由于 80 km/h 阶段在正式分析结束前没有完整跑完，且该段存在明显速度尖峰和掉速，正文只用它标注 80 km/h 阶段所在时间范围，不把位置差分速度统计解释为车辆真实稳态速度。",
            "",
            "![GNSS Doppler速度与位置差分速度对比](utm_formal/figures/speed/环形道_GNSS_Doppler速度与位置差分速度对比.png)",
            "",
            "图表结论：GPS L1 Doppler 速度与位置差分速度在速度平台和启停变化上整体一致，但 Doppler 曲线明显更平滑。正式运动段内三车 Doppler 速度有效比例均超过 98.8%，单历元 Doppler 拟合残差 RMSE 中位数约 0.037 至 0.041 m/s，说明 Doppler 速度更适合用于说明车辆速度阶段；位置差分速度中的尖峰主要反映定位噪声放大和局部异常。",
            "",
            "![电子地图投影后速度图](utm_formal/figures/speed/环形道_三车电子地图投影后速度随时间变化_准备段结束起算.png)",
            "",
            "图表结论：投影后沿线速度在 07:26:17 附近进入 50 km/h 阶段，在 07:37:51 附近进入 80 km/h 阶段，和速度平台变化基本一致；80 km/h 阶段内仍存在掉速和尖峰，说明该时段需要结合持续异常段诊断图和基线残差图判断数据可靠性。",
            "",
            "## 7. moving base RTK 基线验证结果",
            table(
                ["对象", "统计口径", "历元数", "向量残差Mean(m)", "向量残差RMSE(m)", "向量残差P95(m)", "E均值(m)", "N均值(m)", "E-RMSE(m)", "N-RMSE(m)", "长度偏差Mean(m)", "Fix率", "Float率"],
                baseline_integrated_rows(b1, bf1, b2, bf2, en_residual_summary),
            ),
            "",
            "表中把 moving-base 基线残差的整体大小和方向分量放在同一行中比较。水平基线向量残差为 sqrt((E_rtk - E_map)^2 + (N_rtk - N_map)^2)，其中 E_map/N_map 由同一历元主从 UTM 地图匹配点的坐标差直接构成，用于评价 RTK 基线向量与地图参考基线的整体一致性；E/N 均值和 E/N RMSE 用于判断残差是否存在方向性偏差；长度偏差为 L_rtk - L_map，用于判断 RTK 水平基线长度相对地图参考长度是否系统性偏长或偏短。剔除后口径仅保留主站和对应从站同时满足第 3 节全部异常段剔除规则的共同历元。",
            "",
            "下图比较基线验证指标在全量正式运动段和剔除全部异常段后的变化。该图与上表采用同一全量/剔除统计口径，用于直观看出剔除后水平基线向量残差和长度偏差相关指标的下降幅度。",
            "",
            "![基线剔除前后误差改善](utm_formal/figures/baseline_validation/环形道_正式运动段_基线剔除前后误差改善.png)",
            "",
            f"图表结论：剔除全部异常段后，主站-从站1的水平基线向量残差 Mean 由 {f3(b1['horizontal_vector_error_mean_m'])} m 降至 {f3(bf1['horizontal_vector_error_mean_m'])} m，P95 由 {f3(b1['horizontal_vector_error_p95_m'])} m 降至 {f3(bf1['horizontal_vector_error_p95_m'])} m；主站-从站2的 Mean 由 {f3(b2['horizontal_vector_error_mean_m'])} m 降至 {f3(bf2['horizontal_vector_error_mean_m'])} m，P95 由 {f3(b2['horizontal_vector_error_p95_m'])} m 降至 {f3(bf2['horizontal_vector_error_p95_m'])} m。该图说明异常段对基线统计量影响明显，但由于剔除依据与地图匹配距离相关，该改善应解释为异常敏感性结果，不应单独解释为算法性能提升。",
            "",
            "以下三张基线诊断图均使用全量正式运动段，不套用第 3 节剔除口径，目的是保留异常时段在时间轴上的位置，便于回查误差来源。图中的半透明色带为对应主从基线涉及车辆的持续异常段。第一张图共四行。第1行为主站-从站1基线长度，横轴为 Time(GPST)，纵轴为 Length，单位 m；第2行为主站-从站1长度差，横轴为 Time(GPST)，纵轴为 Diff，单位 m。第3、4行分别为主站-从站2的基线长度和长度差。蓝线表示 RTK 解算水平基线长度，橙色虚线表示地图参考水平长度，绿色线表示长度差，红色虚线表示长度差均值。",
            "",
            "![正式运动段基线长度随时间变化](utm_formal/figures/baseline_validation/环形道_正式运动段基线长度随时间变化_增强显示.png)",
            "",
            f"图表结论：两条基线的 RTK 水平长度整体跟随地图参考长度变化，长度有符号偏差均值均为正，分别为主站-从站1 {f3(b1['signed_length_error_mean_m'])} m、主站-从站2 {f3(b2['signed_length_error_mean_m'])} m，说明 RTK 解算长度整体略大于地图参考长度。局部时段的长度差尖峰与持续异常段在时间上有重合，需要结合轨迹投影、RTK状态和地图局部几何继续核查。",
            "",
            "为判断基线长度变化是否与车辆运动状态有关，进一步绘制基线长度与 Doppler 速度随时间变化图。该图每一行对应一条主从基线，左轴为 RTK 解算水平基线长度和地图参考水平长度，右轴为主站及对应从站的 Doppler 速度 5 历元滑动中值。若长度差或长度波动集中出现在加减速、停车或速度突变附近，说明基线一致性可能受到运动状态、轨迹投影或局部地图几何的共同影响；若速度变化明显但长度差保持平稳，则说明长度一致性对速度变化不敏感。",
            "",
            "![正式运动段基线长度与Doppler速度随时间变化](utm_formal/figures/baseline_validation/环形道_正式运动段基线长度与Doppler速度随时间变化.png)",
            "",
            "图表结论：基线长度误差并不是只在速度阶段切换时出现，部分偏差与持续异常段在时间上更一致。因此，速度变化可以作为辅助解释变量，但不能单独解释全部基线误差；更可能是运动状态、地图投影可靠性和 Float 解质量共同作用。",
            "",
            "上表已经给出 E/N 分量统计。为了进一步观察方向性误差在时间上的变化，下面给出 E/N 残差时序图，其中 E残差 = E_rtk - E_map，N残差 = N_rtk - N_map。该图用于判断误差是否表现为固定方向偏置、缓慢漂移，或某一时段的方向分量突变；这类现象通常比单一长度曲线更适合定位基线方向误差、地图参考方向误差或坐标转换问题。",
            "",
            "![正式运动段E/N残差随时间变化](utm_formal/figures/baseline_validation/环形道_正式运动段_EN残差随时间变化.png)",
            "",
            "图表结论：E/N 残差存在分段偏置、符号切换和局部尖峰，不是单纯围绕 0 随机波动。剔除全部异常段后，E/N 分量 RMSE 均下降，但仍保留方向性结构，说明后续应优先核查地图中心线局部方向、相邻线段投影、坐标转换和 moving-base Float 解分量漂移。",
            "",
            "## 8. 累计里程差与沿线相对位置",
            "累计里程差由主站和从站在同一闭合主环线上的第 5 列正式累计里程展开坐标相减得到，用于判断车辆之间的沿线相对位置关系。该指标不是地图匹配误差，也不是 moving-base 直线基线误差；正值表示从站沿定义的闭合主环线方向位于主站前方，负值表示从站位于主站后方。",
            "",
            "下图给出主站-从站1和主站-从站2的有符号累计里程差随时间变化。横轴为 Time(GPST)，纵轴为有符号累计里程差，单位 m；虚线为速度阶段边界，半透明色带为对应车辆的持续异常段。",
            "",
            "![累计里程差随时间变化](utm_formal/figures/baseline_validation/环形道_正式运动段_累计里程差随时间变化.png)",
            "",
            "图表结论：主站-从站1的累计里程差整体为负，说明从站1沿闭合主环线方向总体位于主站后方；主站-从站2的累计里程差整体为正，说明从站2总体位于主站前方。两条曲线随时间变化，反映三车在不同速度阶段下的沿线相对位置变化，而不是定位误差大小。",
            "",
            "按速度阶段统计的起点和终点有符号沿线位置差如下。该表只保留有符号位置差，不再列 P95、Max 等误差型指标，避免把车辆相对位置关系误读为定位精度。",
            "",
            table(
                ["对象", "速度阶段", "起点差(m)", "终点差(m)", "变化量(m)"],
                mileage_stage_rows(mileage_stage_summary),
            ),
            "",
            "表中“变化量”为该速度阶段终点差减去起点差。若变化量为正，表示从站相对主站沿线位置向前变化；若变化量为负，表示从站相对主站沿线位置向后变化。完整逐历元结果见 `utm_formal/baseline_validation/从站1_正式运动段_cumulative_mileage_diff.csv` 和 `utm_formal/baseline_validation/从站2_正式运动段_cumulative_mileage_diff.csv`。",
            "",
            "## 9. 讨论与注意事项",
            "电子地图只提供水平中心线参考，不提供有效高程，因此本文结果只能解释为轨迹相对固定中心线的水平一致性，不能直接外推为三维绝对定位精度。",
            "",
            "剔除全部异常段后的结果用于观察异常点对统计量的影响。由于剔除规则本身使用垂直轨道方向误差，剔除后统计属于敏感性分析，不能单独作为算法性能提升证明。",
            "",
            "两条 moving-base 基线的 Fix 率均低于 25%，全时段结果主要由 Float 解构成。因此，本实验可支持米级地图一致性分析，不能证明持续厘米级 moving-base 相对定位能力。",
            "",
            "累计里程差用于判断车辆之间的沿线相对位置关系，不是地图匹配误差，也不是 moving-base 基线残差。其数值包含车辆初始相对位置，不能与米级误差指标混为一类。",
            "",
        ]
    )


def lap_rows(lap_summary):
    """把各车圈次起点整理为报告中的固定三圈表格行，不足三圈填“无”。"""
    rows = []
    for vehicle in ["主站", "从站1", "从站2"]:
        d = lap_summary[lap_summary["对象"] == vehicle].sort_values("圈次")
        times = [pd.Timestamp(t).strftime("%H:%M:%S") for t in d["开始时间"].tolist()]
        while len(times) < 3:
            times.append("无")
        rows.append([vehicle, times[0], times[1], times[2]])
    return rows


def speed_stage_rows(speed_stage_summary):
    """把速度阶段汇总格式化为报告表格行。"""
    rows = []
    for _, row in speed_stage_summary.iterrows():
        rows.append(
            [
                row["速度阶段"],
                f"{float(row['目标速度_kmh']):.0f}",
                pd.Timestamp(row["开始时间"]).strftime("%H:%M:%S"),
                pd.Timestamp(row["结束时间"]).strftime("%H:%M:%S"),
                row["边界说明"],
            ]
        )
    return rows


def baseline_integrated_rows(b1, bf1, b2, bf2, en_residual_summary):
    """合并基线模长和 E/N 分量指标，生成全量/剔除后的综合表格行。"""
    baseline_rows = [
        ("主站-从站1", "全量正式运动段", b1),
        ("主站-从站1", "剔除全部异常段后", bf1),
        ("主站-从站2", "全量正式运动段", b2),
        ("主站-从站2", "剔除全部异常段后", bf2),
    ]
    rows = []
    for object_name, scope, baseline_row in baseline_rows:
        en_row = en_residual_summary[
            (en_residual_summary["对象"] == object_name) & (en_residual_summary["统计口径"] == scope)
        ].iloc[0]
        rows.append(
            [
                object_name,
                scope,
                str(int(baseline_row["epochs"])),
                f3(baseline_row["horizontal_vector_error_mean_m"]),
                f3(baseline_row["horizontal_vector_error_rmse_m"]),
                f3(baseline_row["horizontal_vector_error_p95_m"]),
                f3(en_row["E残差均值_m"]),
                f3(en_row["N残差均值_m"]),
                f3(en_row["E残差RMSE_m"]),
                f3(en_row["N残差RMSE_m"]),
                f3(baseline_row["signed_length_error_mean_m"]),
                f2(baseline_row["fix_rate_percent"]),
                f2(baseline_row["float_rate_percent"]),
            ]
        )
    return rows


def mileage_stage_rows(mileage_stage_summary: pd.DataFrame):
    """把分速度阶段的沿线相对位置差格式化为报告表格行。"""
    rows = []
    for _, row in mileage_stage_summary.iterrows():
        rows.append(
            [
                str(row["对象"]),
                str(row["速度阶段"]),
                f3(row["起点有符号沿线位置差_m"]),
                f3(row["终点有符号沿线位置差_m"]),
                f3(row["阶段变化量_m"]),
            ]
        )
    return rows


def key_anomaly_rows(anomaly_detail):
    """选取全部持续异常和每车距离最大的两个短时异常作为正文重点表格。"""
    rows = []
    persistent = anomaly_detail[anomaly_detail["异常类型"] == "持续异常段"]
    short = anomaly_detail[anomaly_detail["异常类型"] == "短时异常段"]
    selected = [persistent]
    for vehicle in ["主站", "从站1", "从站2"]:
        vehicle_short = short[short["对象"] == vehicle].sort_values("距离Max_m", ascending=False).head(2)
        selected.append(vehicle_short)
    table_data = pd.concat(selected, ignore_index=True) if selected else pd.DataFrame()
    table_data = table_data.sort_values(["对象", "异常类型", "开始时间"])
    for _, row in table_data.iterrows():
        rows.append(
            [
                str(row["对象"]),
                str(row["异常类型"]),
                pd.Timestamp(row["开始时间"]).strftime("%H:%M:%S"),
                pd.Timestamp(row["结束时间"]).strftime("%H:%M:%S"),
                str(int(row["区段历元数"])),
                f3(row["持续时间_s"]),
                f3(row["距离均值_m"]),
                f3(row["距离Max_m"]),
                "d_perp>5m；间隔≤3s合并；时长"
                + (">10s" if row["异常类型"] == "持续异常段" else "≤10s"),
            ]
        )
    return rows


def en_residual_rows(en_residual_summary):
    """把 E/N 基线残差汇总格式化为报告表格行。"""
    rows = []
    for _, row in en_residual_summary.iterrows():
        rows.append(
            [
                str(row["对象"]),
                str(row["统计口径"]),
                str(int(row["历元数"])),
                f3(row["E残差均值_m"]),
                f3(row["N残差均值_m"]),
                f3(row["E残差RMSE_m"]),
                f3(row["N残差RMSE_m"]),
                f3(row["EN相关系数"]),
            ]
        )
    return rows


def anomaly_sensitivity_rows(anomaly_sensitivity_summary):
    """把各车异常剔除前后核心指标格式化为敏感性分析表格行。"""
    rows = []
    for vehicle in ["主站", "从站1", "从站2"]:
        row = anomaly_sensitivity_summary[anomaly_sensitivity_summary["对象"] == vehicle].iloc[0]
        rows.append(
            [
                vehicle,
                str(int(row["全量历元数"])),
                str(int(row["持续异常段剔除历元数"])),
                str(int(row["短时异常剔除历元数"])),
                f2(row["保留比例_%"]),
                f3(row["全量Mean_m"]),
                f3(row["剔除后Mean_m"]),
                f3(row["全量RMSE_m"]),
                f3(row["剔除后RMSE_m"]),
                f3(row["全量P95_m"]),
                f3(row["剔除后P95_m"]),
                f3(row["剔除后Max_m"]),
            ]
        )
    return rows


def anomaly_sensitivity_improvement_rows(anomaly_sensitivity_summary):
    """计算并格式化各指标剔除前后的绝对下降量和下降比例。"""
    rows = []
    for vehicle in ["主站", "从站1", "从站2"]:
        row = anomaly_sensitivity_summary[anomaly_sensitivity_summary["对象"] == vehicle].iloc[0]

        def diff_and_percent(full_col, filtered_col):
            """返回指定指标剔除前后的下降量和下降百分比文本。"""
            full = float(row[full_col])
            filtered = float(row[filtered_col])
            diff = full - filtered
            percent = diff / full * 100.0 if full else 0.0
            return f3(diff), f2(percent)

        mean_diff, mean_percent = diff_and_percent("全量Mean_m", "剔除后Mean_m")
        rmse_diff, rmse_percent = diff_and_percent("全量RMSE_m", "剔除后RMSE_m")
        p95_diff, p95_percent = diff_and_percent("全量P95_m", "剔除后P95_m")
        max_diff, max_percent = diff_and_percent("全量Max_m", "剔除后Max_m")
        rows.append([vehicle, mean_diff, mean_percent, rmse_diff, rmse_percent, p95_diff, p95_percent, max_diff, max_percent])
    return rows


def clear_template_body(document: Document) -> None:
    """清空母版正文和旧图片关系，同时保留样式与最终节设置。"""
    body = document._element.body
    section_properties = body.sectPr
    for child in list(body):
        if child is not section_properties:
            body.remove(child)
    for relationship_id, relationship in list(document.part.rels.items()):
        if relationship.reltype == RT.IMAGE:
            document.part.drop_rel(relationship_id)


def markdown_to_docx(
    markdown_path: Path,
    docx_path: Path,
    template_path: Optional[Path] = None,
) -> None:
    """把本项目受限 Markdown 转换成 DOCX，并可复用锁定母版样式。

    支持三级标题、段落、图片和管道表格；宽表会临时切换横向页面再恢复纵向。
    图片缺失或表格列数不一致会立即报错。函数最终写入 ``docx_path``。
    """
    document = Document(template_path) if template_path else Document()
    if template_path:
        clear_template_body(document)
    portrait_section = document.sections[0]
    portrait_width = portrait_section.page_width
    portrait_height = portrait_section.page_height
    portrait_left = portrait_section.left_margin
    portrait_right = portrait_section.right_margin
    portrait_top = portrait_section.top_margin
    portrait_bottom = portrait_section.bottom_margin
    base_dir = markdown_path.parent
    lines = markdown_path.read_text(encoding="utf-8").splitlines()
    i = 0
    table_number = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("# "):
            document.add_heading(stripped[2:], level=1)
        elif stripped.startswith("## "):
            document.add_heading(stripped[3:], level=2)
        elif stripped.startswith("### "):
            document.add_heading(stripped[4:], level=3)
        elif stripped.startswith("![") and "](" in stripped and stripped.endswith(")"):
            image_path = stripped.split("](", 1)[1][:-1]
            full = (base_dir / image_path).resolve()
            if not full.is_file():
                raise FileNotFoundError(
                    f"Markdown第{i + 1}行图片不存在: {image_path!r}，解析路径={str(full)!r}"
                )
            document.add_picture(str(full), width=Inches(6.4))
        elif stripped.startswith("| ") and " |" in stripped:
            first_line_number = i + 1
            table_lines = []
            while i < len(lines) and lines[i].startswith("| "):
                table_lines.append(lines[i])
                i += 1
            table_number += 1
            column_count = len(parse_markdown_table_row(table_lines[0]))
            wide_table = column_count >= 10 or (
                column_count == 9 and len(table_lines) >= 9
            )
            if wide_table:
                landscape_section = document.add_section(WD_SECTION.NEW_PAGE)
                landscape_section.orientation = WD_ORIENT.LANDSCAPE
                landscape_section.page_width = portrait_height
                landscape_section.page_height = portrait_width
                landscape_section.left_margin = Inches(0.45)
                landscape_section.right_margin = Inches(0.45)
                landscape_section.top_margin = Inches(0.55)
                landscape_section.bottom_margin = Inches(0.55)
            add_markdown_table(
                document,
                table_lines,
                table_number=table_number,
                first_line_number=first_line_number,
            )
            if wide_table:
                restored_section = document.add_section(WD_SECTION.NEW_PAGE)
                restored_section.orientation = WD_ORIENT.PORTRAIT
                restored_section.page_width = portrait_width
                restored_section.page_height = portrait_height
                restored_section.left_margin = portrait_left
                restored_section.right_margin = portrait_right
                restored_section.top_margin = portrait_top
                restored_section.bottom_margin = portrait_bottom
            continue
        else:
            document.add_paragraph(stripped)
        i += 1
    docx_path.parent.mkdir(parents=True, exist_ok=True)
    document.save(docx_path)


def _markdown_image_paths(markdown: str, base_dir: Path) -> list[Path]:
    """按正文顺序解析并校验 Markdown 的本地图片路径。"""
    paths = []
    for line_number, line in enumerate(markdown.splitlines(), start=1):
        stripped = line.strip()
        if not (stripped.startswith("![") and "](" in stripped and stripped.endswith(")")):
            continue
        image_reference = stripped.split("](", 1)[1][:-1]
        image_path = (base_dir / image_reference).resolve()
        if not image_path.is_file():
            raise ValueError(
                f"Markdown第{line_number}行图片不存在: {image_reference!r}, "
                f"解析路径={str(image_path)!r}"
            )
        paths.append(image_path)
    return paths


def _validated_figure_hash(blob: bytes, *, label: str) -> str:
    """验证图片可解码、尺寸足够且非空白，再返回内容 SHA256。"""
    try:
        with Image.open(BytesIO(blob)) as image:
            image.load()
            width, height = image.size
            if width < 640 or height < 360:
                raise ValueError(
                    f"{label}像素尺寸过小: {width}x{height}, 要求至少640x360"
                )
            if "A" in image.getbands():
                visible_image = Image.new("RGBA", image.size, "white")
                visible_image.alpha_composite(image.convert("RGBA"))
            else:
                visible_image = image.convert("RGB")
            extrema = visible_image.convert("L").getextrema()
            if extrema is None or extrema[1] - extrema[0] < 8:
                raise ValueError(f"{label}是空白或近似空白占位图")
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError(f"{label}无法解码为有效图片") from exc
    return sha256(blob).hexdigest()


def validate_final_report_artifacts(markdown_path: Path, docx_path: Path) -> dict:
    """严格校验最终 Markdown/DOCX 的必需内容、结构和媒体一致性。

    校验包括章节与术语、表格/图片数量、DOCX ZIP 完整性、每张源图与嵌入图的
    顺序及哈希。返回校验计数摘要；任何失败均抛出异常，防止交付残缺报告。
    """
    markdown = markdown_path.read_text(encoding="utf-8")
    required_markdown = (
        "## 3. 异常数据分析",
        "## 4. 方法与数学模型",
        "短时异常段",
        "持续异常段",
        "发现样本",
        "公式（13）：",
        "公式（14）：v_Doppler",
    )
    required_utm = (
        "EPSG:32650",
        "第 5 列正式累计里程",
        "垂直轨道方向误差",
        "公式（6）：S_match",
        "口径切换核查",
    )
    required_markdown += required_utm
    missing = [text for text in required_markdown if text not in markdown]
    if missing:
        raise ValueError(f"最终报告缺少必需内容: {missing}")
    if "独立验证统计" not in markdown and "独立重复验证统计" not in markdown:
        raise ValueError("最终报告缺少独立验证统计说明")
    legacy_terms = tuple(
        "".join(parts)
        for parts in (("重点", "核查段"), ("重点", "核查"))
    )
    forbidden = [term for term in legacy_terms if term in markdown]
    if forbidden:
        raise ValueError(f"最终报告仍包含旧术语: {forbidden}")
    forbidden_method_terms = ("垂直股道距离", "局部东-北坐标系", "长度约 8352.675 m")
    forbidden_method = [term for term in forbidden_method_terms if term in markdown]
    if forbidden_method:
        raise ValueError(f"最终报告仍包含旧本次方法术语: {forbidden_method}")

    section_three = markdown.index("## 3. 异常数据分析")
    section_four = markdown.index("## 4. 方法与数学模型")
    doppler_formula = markdown.index("公式（13）：")
    if not section_three < section_four < doppler_formula:
        raise ValueError("章节顺序错误，或 Doppler 公式未位于第4章")
    next_section = re.search(r"^## [5-9]\. ", markdown[doppler_formula:], flags=re.MULTILINE)
    if next_section is None:
        next_section_position = len(markdown)
    else:
        next_section_position = doppler_formula + next_section.start()
    if markdown.index("公式（14）：v_Doppler") >= next_section_position:
        raise ValueError("Doppler 水平速度公式未位于第4章")

    markdown_table_count = sum(
        1 for line in markdown.splitlines() if re.fullmatch(r"\|(?:\s*:?-{3,}:?\s*\|)+", line)
    )
    markdown_image_count = sum(
        1
        for line in markdown.splitlines()
        if line.strip().startswith("![") and "](" in line and line.strip().endswith(")")
    )
    if markdown_table_count != 10 or markdown_image_count != 22:
        raise ValueError(
            f"Markdown结构数量错误: 表格={markdown_table_count}, 图片={markdown_image_count}"
        )

    try:
        with ZipFile(docx_path, "r") as package:
            bad_member = package.testzip()
            if bad_member is not None:
                raise ValueError(f"DOCX包内容损坏: {bad_member}")
            if "word/document.xml" not in package.namelist():
                raise ValueError("DOCX包缺少 word/document.xml")
    except BadZipFile as exc:
        raise ValueError("DOCX不是完整的 ZIP 包") from exc

    document = Document(docx_path)
    docx_text = "\n".join(paragraph.text for paragraph in document.paragraphs)
    docx_section_three = docx_text.index("3. 异常数据分析")
    docx_section_four = docx_text.index("4. 方法与数学模型")
    docx_formula = docx_text.index("公式（13）：")
    if not docx_section_three < docx_section_four < docx_formula:
        raise ValueError("DOCX章节或 Doppler 公式顺序错误")
    if len(document.tables) != 10 or len(document.inline_shapes) != 22:
        raise ValueError(
            f"DOCX结构数量错误: 表格={len(document.tables)}, 图片={len(document.inline_shapes)}"
        )

    source_paths = _markdown_image_paths(markdown, markdown_path.parent)
    if len(source_paths) != len(document.inline_shapes):
        raise ValueError(
            f"Markdown与DOCX图片顺序长度不一致: "
            f"源图={len(source_paths)}, 嵌入图={len(document.inline_shapes)}"
        )
    source_hashes = [
        _validated_figure_hash(path.read_bytes(), label=f"源图{position} {path.name!r}")
        for position, path in enumerate(source_paths, start=1)
    ]
    if len(set(source_hashes)) != len(source_hashes):
        raise ValueError("Markdown的22张源图存在重复内容")

    resolved_image_relationships = 0
    for position, (shape, source_hash) in enumerate(
        zip(document.inline_shapes, source_hashes), start=1
    ):
        relationship_id = shape._inline.graphic.graphicData.pic.blipFill.blip.embed
        if not relationship_id or relationship_id not in document.part.related_parts:
            raise ValueError("DOCX图片引用缺少关系")
        related_part = document.part.related_parts[relationship_id]
        embedded_blob = getattr(related_part, "blob", b"")
        if not embedded_blob:
            raise ValueError(f"DOCX图片关系 {relationship_id} 指向空内容")
        embedded_hash = _validated_figure_hash(
            embedded_blob,
            label=f"DOCX嵌入图{position} ({relationship_id})",
        )
        if embedded_hash != source_hash:
            raise ValueError(f"第{position}张源图与DOCX嵌入图内容不一致")
        resolved_image_relationships += 1

    return {
        "表格数": len(document.tables),
        "图片数": len(document.inline_shapes),
        "图片关系数": resolved_image_relationships,
        "唯一源图数": len(set(source_hashes)),
        "DOCX包完整": True,
    }


def add_markdown_table(
    document: Document,
    lines,
    *,
    table_number: int = 1,
    first_line_number: int = 1,
) -> None:
    """把 Markdown 表格写入 DOCX，并设置重复表头、禁止跨页拆行和字号。

    ``table_number`` 与 ``first_line_number`` 只用于生成可定位的错误信息；空表不写入。
    """
    if not lines:
        return
    parsed = [parse_markdown_table_row(line) for line in lines]
    expected = len(parsed[0])
    for offset, cells in enumerate(parsed):
        if len(cells) != expected:
            raise ValueError(
                f"Markdown表{table_number} 第{first_line_number + offset}行列数不一致："
                f"期望{expected}列，实际{len(cells)}列"
            )
    rows = [
        cells
        for cells in parsed
        if not all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells)
    ]
    if not rows:
        return
    table_obj = document.add_table(rows=len(rows), cols=len(rows[0]))
    table_obj.style = "Table Grid"
    table_obj.autofit = True
    font_size = Pt(8 if len(rows[0]) >= 9 else 10)
    for i, row in enumerate(rows):
        table_row = table_obj.rows[i]
        row_properties = table_row._tr.get_or_add_trPr()
        if i == 0:
            repeat_header = OxmlElement("w:tblHeader")
            repeat_header.set(qn("w:val"), "true")
            row_properties.append(repeat_header)
        cant_split = OxmlElement("w:cantSplit")
        cant_split.set(qn("w:val"), "true")
        row_properties.append(cant_split)
        for j, cell in enumerate(row):
            target_cell = table_obj.cell(i, j)
            target_cell.text = cell
            for paragraph in target_cell.paragraphs:
                paragraph.paragraph_format.space_after = Pt(0)
                paragraph.paragraph_format.line_spacing = 1
                for run in paragraph.runs:
                    run.font.size = font_size
                    if i == 0:
                        run.bold = True
    document.add_paragraph("")


if __name__ == "__main__":
    raise SystemExit(main())
