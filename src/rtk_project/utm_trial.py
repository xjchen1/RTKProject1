"""比较旧地图匹配与 UTM 固定中心线匹配的试验辅助模块。

维护提示：本模块只生成方法差异诊断，不是正式报告口径入口。正式速度、
圈次和累计里程应使用 :mod:`rtk_project.utm_formal`。
"""

import math
from pathlib import Path

import numpy as np
import pandas as pd


def _rmse(values) -> float:
    """计算包含符号输入的均方根，返回单位与输入一致。"""
    values = np.asarray(values, dtype=float)
    return float(math.sqrt(float(np.mean(values * values))))


def build_method_comparison(current_by_vehicle, utm_by_vehicle, threshold_m=5.0):
    """按共同历元比较两种匹配误差、线段选择和阈值分类。

    ``threshold_m`` 单位为米，仅用于统计两种方法是否改变超阈分类。
    返回车辆汇总表和每辆车逐历元对照表，不修改输入 DataFrame。
    """
    summary_rows = []
    epoch_outputs = {}
    for vehicle in current_by_vehicle:
        current = current_by_vehicle[vehicle][["distance_m", "map_segment_index"]].rename(
            columns={"distance_m": "current_error_m", "map_segment_index": "current_segment_index"}
        )
        utm = utm_by_vehicle[vehicle][
            ["vertical_track_error_m", "map_segment_index", "official_station_m"]
        ].rename(columns={"map_segment_index": "utm_segment_index"})
        detail = current.join(utm, how="inner")
        detail["error_difference_m"] = detail["vertical_track_error_m"] - detail["current_error_m"]
        detail["current_over_5m"] = detail["current_error_m"] > threshold_m
        detail["utm_over_5m"] = detail["vertical_track_error_m"] > threshold_m
        detail["threshold_class_changed"] = detail["current_over_5m"] != detail["utm_over_5m"]
        detail["same_segment"] = detail["current_segment_index"] == detail["utm_segment_index"]
        summary_rows.append(
            {
                "对象": vehicle,
                "共同历元数": len(detail),
                "当前Mean_m": float(detail["current_error_m"].mean()),
                "UTM_Mean_m": float(detail["vertical_track_error_m"].mean()),
                "当前RMSE_m": _rmse(detail["current_error_m"]),
                "UTM_RMSE_m": _rmse(detail["vertical_track_error_m"]),
                "当前P95_m": float(detail["current_error_m"].quantile(0.95)),
                "UTM_P95_m": float(detail["vertical_track_error_m"].quantile(0.95)),
                "当前Max_m": float(detail["current_error_m"].max()),
                "UTM_Max_m": float(detail["vertical_track_error_m"].max()),
                "同线段比例_%": float(detail["same_segment"].mean() * 100.0),
                "5m分类变化历元数": int(detail["threshold_class_changed"].sum()),
            }
        )
        epoch_outputs[vehicle] = detail
    return pd.DataFrame(summary_rows), epoch_outputs


def write_trial_outputs(output_dir, summary, epoch_outputs, mileage_outputs, relative_outputs):
    """把试验汇总、逐历元明细和说明写入隔离目录。

    目录会自动创建，同名 CSV/Markdown 会覆盖；返回实际写入的 Path 列表。
    """
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    written = []
    summary_path = output_dir / "环形道_UTM与当前地图匹配统计对比.csv"
    summary.to_csv(summary_path, index=False, encoding="utf-8-sig")
    written.append(summary_path)
    for vehicle, detail in epoch_outputs.items():
        path = output_dir / f"{vehicle}_UTM与当前地图匹配逐历元对比.csv"
        detail.to_csv(path, encoding="utf-8-sig")
        written.append(path)
    for vehicle, detail in mileage_outputs.items():
        path = output_dir / f"{vehicle}_正式累计里程对比.csv"
        detail.to_csv(path, encoding="utf-8-sig")
        written.append(path)
    for rover, detail in relative_outputs.items():
        path = output_dir / f"{rover}_UTM与当前沿线相对位置差.csv"
        detail.to_csv(path, encoding="utf-8-sig")
        written.append(path)
    report_path = output_dir / "环形道_UTM地图匹配试算说明.md"
    report_path.write_text(
        "# 环形道 UTM 地图匹配试算说明\n\n"
        "本试算以既有闭合主环线为唯一参考，采用 EPSG:32650 垂直投影，"
        "一维线路位置来自电子地图第5列正式累计里程。\n\n"
        "```text\n"
        + summary.to_string(index=False)
        + "\n```\n",
        encoding="utf-8",
    )
    written.append(report_path)
    return written
