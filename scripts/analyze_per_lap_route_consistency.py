#!/usr/bin/env python3
"""判断三车逐圈是否重复经过同一空间线路。

本脚本使用正式 signed cross-track 逐历元结果中的时间、S_match、UTM 坐标
和 signed d_perp。S_match 的闭环跳变先按正式闭环长度解包，再按每次跨越
0/L 的位置切分通过圈次。比较内容包括：

* 每圈覆盖的正式里程范围、signed d_perp 分布；
* 同一辆车不同圈在相同 50 m S_match 分箱的 UTM 中位位置差；
* 既有“多电子地图线匹配”逐圈主环线占比结果的交叉核查。

这里的“同一条线路”分为两个层次：
1. 是否重复沿当前正式主环线绕行；
2. 是否能据此确认同一条物理股道。
第二个问题需要独立、带属性的轨道中心线，不能仅由单中心线 GNSS 匹配结果证明。
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

plt.rcParams["font.family"] = "Hiragino Sans GB"
plt.rcParams["axes.unicode_minus"] = False

SIGNED_DIR = ROOT / "outputs/环形道/revised_analysis/signed_cross_track"
MULTILINE_DIR = ROOT / "outputs/环形道/reports/formal_motion_map_validation"
OUT_DIR = ROOT / "outputs/环形道/revised_analysis/per_lap_route_consistency"
LOOP_LENGTH_M = 8354.0688
BIN_M = 50.0


def wrap_delta(start: np.ndarray, end: np.ndarray) -> np.ndarray:
    """闭环意义下从 start 到 end 的最短有向增量。"""

    return (end - start + LOOP_LENGTH_M / 2.0) % LOOP_LENGTH_M - LOOP_LENGTH_M / 2.0


def add_lap_columns(df: pd.DataFrame) -> pd.DataFrame:
    """按时间排序并解包 S_match，生成相对通过圈次。"""

    result = df.copy()
    result["time_parsed"] = pd.to_datetime(result["time_gp_s"], errors="raise")
    if result["time_parsed"].duplicated().any():
        raise ValueError("发现重复时间戳，不能安全切分圈次")
    result = result.sort_values("time_parsed", kind="stable").reset_index(drop=True)
    s = result["official_station_m"].to_numpy(dtype=float)
    if not np.isfinite(s).all() or ((s < 0) | (s > LOOP_LENGTH_M + 1e-3)).any():
        raise ValueError("official_station_m 存在超出正式闭环范围的值")
    ds = wrap_delta(s[:-1], s[1:])
    s_unwrapped = np.r_[s[0], s[0] + np.cumsum(ds)]
    lap = np.floor((s_unwrapped - s_unwrapped[0]) / LOOP_LENGTH_M + 1e-9).astype(int)
    result["s_unwrapped_m"] = s_unwrapped
    result["pass_id"] = lap + 1
    result["mileage_bin_start"] = np.floor(result["official_station_m"] / BIN_M) * BIN_M
    return result


def summarize_passes(vehicle: str, df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows = []
    profiles = []
    for pass_id, group in df.groupby("pass_id", sort=True):
        group = group.sort_values("s_unwrapped_m")
        u0 = float(group["s_unwrapped_m"].iloc[0])
        u1 = float(group["s_unwrapped_m"].iloc[-1])
        coverage = max(0.0, u1 - u0)
        vals = group["signed_cross_track_m"].to_numpy(dtype=float)
        row = {
            "vehicle": vehicle,
            "pass_id": int(pass_id),
            "pass_type": "近完整通过" if coverage / LOOP_LENGTH_M >= 0.95 else "部分通过",
            "time_start": str(group["time_parsed"].iloc[0]),
            "time_end": str(group["time_parsed"].iloc[-1]),
            "N": int(len(group)),
            "start_station_m": float(group["official_station_m"].iloc[0]),
            "end_station_m": float(group["official_station_m"].iloc[-1]),
            "covered_length_m": coverage,
            "coverage_ratio": coverage / LOOP_LENGTH_M,
            "signed_median_m": float(np.median(vals)),
            "signed_p25_m": float(np.quantile(vals, 0.25)),
            "signed_p75_m": float(np.quantile(vals, 0.75)),
            "positive_ratio": float(np.mean(vals > 0)),
            "negative_ratio": float(np.mean(vals < 0)),
            "distance_median_m": float(np.median(group["distance_m"].to_numpy(dtype=float))),
            "distance_p95_m": float(np.quantile(group["distance_m"].to_numpy(dtype=float), 0.95)),
        }
        for region, (start, end) in {"C05": (4550.0, 5400.0), "C06": (5850.0, 5950.0)}.items():
            sub = group[(group["official_station_m"] >= start) & (group["official_station_m"] <= end)]
            v = sub["signed_cross_track_m"].to_numpy(dtype=float)
            row[f"{region}_N"] = int(len(v))
            row[f"{region}_signed_median_m"] = float(np.median(v)) if len(v) else np.nan
            row[f"{region}_positive_ratio"] = float(np.mean(v > 0)) if len(v) else np.nan
        rows.append(row)

        profile = (
            group.groupby("mileage_bin_start", as_index=False)
            .agg(
                count=("signed_cross_track_m", "size"),
                signed_median_m=("signed_cross_track_m", "median"),
                signed_p25_m=("signed_cross_track_m", lambda x: float(np.quantile(x, 0.25))),
                signed_p75_m=("signed_cross_track_m", lambda x: float(np.quantile(x, 0.75))),
                signed_mean_m=("signed_cross_track_m", "mean"),
                utm_e_median=("utm_e_m", "median"),
                utm_n_median=("utm_n_m", "median"),
                distance_median_m=("distance_m", "median"),
            )
        )
        profile["vehicle"] = vehicle
        profile["pass_id"] = int(pass_id)
        profile["mileage_bin_end"] = np.minimum(profile["mileage_bin_start"] + BIN_M, LOOP_LENGTH_M)
        profiles.append(profile)
    return pd.DataFrame(rows), pd.concat(profiles, ignore_index=True)


def pairwise_consistency(profile: pd.DataFrame, pass_summary: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for vehicle, frame in profile.groupby("vehicle", sort=True):
        pass_ids = sorted(frame["pass_id"].unique())
        summary_idx = pass_summary[pass_summary["vehicle"] == vehicle].set_index("pass_id")
        for i, pass_a in enumerate(pass_ids):
            for pass_b in pass_ids[i + 1 :]:
                a = frame[frame["pass_id"] == pass_a].set_index("mileage_bin_start")
                b = frame[frame["pass_id"] == pass_b].set_index("mileage_bin_start")
                merged = a.join(b, lsuffix="_a", rsuffix="_b", how="inner")
                if merged.empty:
                    continue
                sep = np.hypot(merged["utm_e_median_a"] - merged["utm_e_median_b"], merged["utm_n_median_a"] - merged["utm_n_median_b"])
                signed_diff = np.abs(merged["signed_median_m_a"] - merged["signed_median_m_b"])
                sa = np.sign(merged["signed_median_m_a"].to_numpy(dtype=float))
                sb = np.sign(merged["signed_median_m_b"].to_numpy(dtype=float))
                nonzero = (sa != 0) & (sb != 0)
                same_sign = float(np.mean(sa[nonzero] == sb[nonzero])) if nonzero.any() else np.nan
                rows.append(
                    {
                        "vehicle": vehicle,
                        "pass_a": int(pass_a),
                        "pass_b": int(pass_b),
                        "pass_a_type": summary_idx.loc[pass_a, "pass_type"],
                        "pass_b_type": summary_idx.loc[pass_b, "pass_type"],
                        "both_near_complete": bool(summary_idx.loc[pass_a, "coverage_ratio"] >= 0.95 and summary_idx.loc[pass_b, "coverage_ratio"] >= 0.95),
                        "common_50m_bins": int(len(merged)),
                        "utm_median_separation_m": float(np.median(sep)),
                        "utm_p75_separation_m": float(np.quantile(sep, 0.75)),
                        "utm_p95_separation_m": float(np.quantile(sep, 0.95)),
                        "abs_signed_median_difference_m": float(np.median(signed_diff)),
                        "abs_signed_p95_difference_m": float(np.quantile(signed_diff, 0.95)),
                        "signed_median_same_sign_ratio": same_sign,
                    }
                )
    return pd.DataFrame(rows)


def plot_profiles(profile: pd.DataFrame, pass_summary: pd.DataFrame, out_path: Path):
    vehicles = ["主站", "从站1", "从站2"]
    colors = {1: "#1f77b4", 2: "#ff7f0e", 3: "#2ca02c", 4: "#9467bd"}
    fig, axes = plt.subplots(3, 1, figsize=(13.2, 10.5), sharex=True, sharey=True, dpi=180)
    all_values = []
    for vehicle in vehicles:
        vals = profile.loc[profile["vehicle"] == vehicle, "signed_median_m"].to_numpy(dtype=float)
        all_values.extend(vals.tolist())
    raw_all = []
    for path in sorted(SIGNED_DIR.glob("*_signed_cross_track.csv")):
        raw_all.extend(pd.read_csv(path)["signed_cross_track_m"].to_numpy(dtype=float).tolist())
    max_abs = max(abs(np.asarray(raw_all)).max(), 1.0)
    y_lim = float(np.ceil(1.05 * max_abs))
    y_lim = max(y_lim, 6.0)
    for ax, vehicle in zip(axes, vehicles):
        frame = profile[profile["vehicle"] == vehicle]
        for pass_id in sorted(frame["pass_id"].unique()):
            p = frame[frame["pass_id"] == pass_id].sort_values("mileage_bin_start")
            label_row = pass_summary[(pass_summary["vehicle"] == vehicle) & (pass_summary["pass_id"] == pass_id)].iloc[0]
            label = f"第{pass_id}圈（{label_row['coverage_ratio']:.1%}）"
            c = colors.get(int(pass_id), "#7f7f7f")
            # 部分圈次跨越 0/L；按里程排序后不能把 L 端直接连到 0 端。
            # 同时对缺失分箱断线，避免制造不存在的空间轨迹。
            p = p.copy()
            p["segment_id"] = (p["mileage_bin_start"].diff().fillna(BIN_M) > BIN_M * 1.5).cumsum()
            first_segment = True
            for _, segment in p.groupby("segment_id", sort=True):
                ax.plot(
                    segment["mileage_bin_start"],
                    segment["signed_median_m"],
                    color=c,
                    lw=1.8,
                    label=label if first_segment else "_nolegend_",
                )
                first_segment = False
        # 原始逐历元散点按圈次着色，降低透明度以显示重复轨迹。
        path = SIGNED_DIR / f"{vehicle}_signed_cross_track.csv"
        if path.exists():
            raw = add_lap_columns(pd.read_csv(path))
            for pass_id, p in raw.groupby("pass_id"):
                ax.scatter(p["official_station_m"], p["signed_cross_track_m"], s=5, alpha=0.10, color=colors.get(int(pass_id), "#7f7f7f"), rasterized=True)
        ax.axhspan(-y_lim, y_lim, color="white", zorder=-10)
        ax.axvspan(4550, 5400, color="#F7D6A2", alpha=0.20, zorder=-5)
        ax.axvspan(5850, 5950, color="#E9B5C2", alpha=0.20, zorder=-5)
        ax.axhline(0, color="#333333", lw=0.8)
        ax.axhline(5, color="#888888", lw=0.8, ls="--")
        ax.axhline(-5, color="#888888", lw=0.8, ls="--")
        ax.set_ylabel(f"{vehicle}\n有符号 d⊥ / m")
        ax.grid(True, alpha=0.22)
        ax.set_ylim(-y_lim, y_lim)
        ax.legend(loc="upper right", ncol=3, fontsize=9, frameon=False)
    axes[-1].set_xlabel("正式累计里程 S_match / m")
    axes[-1].set_xlim(0, LOOP_LENGTH_M)
    fig.suptitle("三车逐圈正式累计里程轨迹重复性：有符号垂直轨道方向误差", fontsize=15, y=0.995)
    fig.text(0.5, 0.012, "彩色折线：每圈50 m分箱中位数；浅色背景：C05/C06；±5 m为工程筛查参考线", ha="center", fontsize=9.5)
    fig.tight_layout(rect=(0.03, 0.035, 0.995, 0.975))
    fig.savefig(out_path, dpi=220, bbox_inches="tight")
    plt.close(fig)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    all_passes = []
    all_profiles = []
    input_rows = []
    for path in sorted(SIGNED_DIR.glob("*_signed_cross_track.csv")):
        df = pd.read_csv(path)
        vehicle = str(df["vehicle"].iloc[0])
        if df["vehicle"].nunique() != 1:
            raise ValueError(f"{path.name} 包含多个 vehicle 值")
        enriched = add_lap_columns(df)
        ps, prof = summarize_passes(vehicle, enriched)
        all_passes.append(ps)
        all_profiles.append(prof)
        input_rows.append({"vehicle": vehicle, "source_file": str(path), "N": len(enriched), "duplicate_time_count": int(enriched["time_parsed"].duplicated().sum())})
    pass_summary = pd.concat(all_passes, ignore_index=True).sort_values(["vehicle", "pass_id"])
    profile = pd.concat(all_profiles, ignore_index=True).sort_values(["vehicle", "pass_id", "mileage_bin_start"])
    pairwise = pairwise_consistency(profile, pass_summary)
    pass_summary.to_csv(OUT_DIR / "per_lap_summary.csv", index=False, encoding="utf-8-sig")
    profile.to_csv(OUT_DIR / "per_lap_binned_signed_profile_50m.csv", index=False, encoding="utf-8-sig")
    pairwise.to_csv(OUT_DIR / "per_lap_pairwise_consistency.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(input_rows).to_csv(OUT_DIR / "per_lap_input_quality.csv", index=False, encoding="utf-8-sig")

    crosscheck_path = MULTILINE_DIR / "环形道_每车每圈连续路径概览.csv"
    if crosscheck_path.exists():
        crosscheck = pd.read_csv(crosscheck_path)
        crosscheck.to_csv(OUT_DIR / "per_lap_main_line_match_crosscheck.csv", index=False, encoding="utf-8-sig")
    else:
        crosscheck = pd.DataFrame()

    plot_profiles(profile, pass_summary, OUT_DIR / "per_lap_signed_cross_track_profiles.png")

    notes = """# 三车逐圈线路重复性判断

## 结论先行

按正式 `S_match` 的闭环跳变切分后，每辆车均有两次近完整环线通过和一次部分通过。三车每次通过的 `S_match` 方向一致，近完整通过均覆盖约 99% 的正式闭环；逐圈 signed d⊥ 中位数和正负侧分布总体重复。

因此：

> 如果“同一条线路”指当前正式主环线这一条空间绕行路径，三车每圈**基本都沿同一主环线运行**。

> 如果“同一条线路”指已经确认的同一条物理股道，则现有单中心线地图和 GNSS 数据**不能做到逐圈确定性证明**。数据中存在少量短时的其他地图多段线最近匹配，且各圈并不在完全相同的位置；这更适合表述为局部匹配不稳定或局部线路结构待核查，而不是确认每圈切换到了另一条线路。

## 1. 数据与圈次定义

- 输入：`outputs/环形道/revised_analysis/signed_cross_track/` 下三车正式 signed 逐历元 CSV。
- 关键字段：`time_gp_s`、`official_station_m`（报告中的 `S_match`）、`utm_e_m`、`utm_n_m`、`signed_cross_track_m`、`distance_m`。
- 正式闭环长度：8354.0688 m。
- 先按时间排序，再用闭环增量 `((S_i-S_{i-1}+L/2) mod L)-L/2` 解包里程；每次跨越 0/L 作为下一次通过圈次的边界。
- 没有删除同一空间位置的重复历元；多圈通过同一 50 m 分箱被保留并分别统计。

## 2. 每车每圈结果

|车辆|圈次|类型|历元数|覆盖长度 (m)|覆盖率|起点 S (m)|终点 S (m)|signed 中位数 (m)|正值比例|C05 signed 中位数 (m)|C06 signed 中位数 (m)|地图距离中位数 (m)|地图距离 P95 (m)|
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
"""
    for _, r in pass_summary.iterrows():
        def fmt(x):
            return "" if pd.isna(x) else f"{x:.3f}"
        notes += f"|{r['vehicle']}|{int(r['pass_id'])}|{r['pass_type']}|{int(r['N'])}|{r['covered_length_m']:.1f}|{r['coverage_ratio']:.2%}|{r['start_station_m']:.1f}|{r['end_station_m']:.1f}|{r['signed_median_m']:.3f}|{r['positive_ratio']:.2%}|{fmt(r['C05_signed_median_m'])}|{fmt(r['C06_signed_median_m'])}|{r['distance_median_m']:.3f}|{r['distance_p95_m']:.3f}|\n"
    notes += """

近完整圈次的 signed 中位数均为正，且同一车辆第1、2圈的中位数接近：主站约 1.80/1.68 m，从站1约 1.86/1.67 m，从站2约 2.33/2.13 m。第三圈为部分通过，不能与完整圈次等权解释；其仍沿同一 `S_match` 方向，并未出现整圈反向或整圈跳到另一条稳定路径的证据。

## 3. 同车跨圈空间位置复核

对同一车辆不同圈次的共同 50 m `S_match` 分箱，比较 UTM 东、北坐标中位数。该指标包含 GNSS 误差、moving-base 共用主站基准和分箱内采样差异，因此不是轨道间距估计。

|车辆|比较圈次|共同分箱|UTM中位分离 (m)|P95分离 (m)|signed中位数绝对差 (m)|signed中位数同号比例|
|---|---|---:|---:|---:|---:|---:|
"""
    for _, r in pairwise.iterrows():
        notes += f"|{r['vehicle']}|第{int(r['pass_a'])}圈–第{int(r['pass_b'])}圈|{int(r['common_50m_bins'])}|{r['utm_median_separation_m']:.3f}|{r['utm_p95_separation_m']:.3f}|{r['abs_signed_median_difference_m']:.3f}|{r['signed_median_same_sign_ratio']:.1%}|\n"
    notes += """

近完整圈之间的 UTM 分箱中位分离约为 3–3.5 m，P95 约为 7.5–11.9 m；signed 中位数差的中位数约为 0.56–0.68 m，同号比例约为 84%–90%。这说明各圈在相同正式里程上具有重复的空间模式，但轨迹点不会逐点重合，不能把米级差异直接解释为不同物理线路。

## 4. 既有多地图线逐圈匹配结果交叉核查

工作区已有 `outputs/环形道/reports/formal_motion_map_validation/环形道_每车每圈连续路径概览.csv`，它在全部电子地图多段线中比较每圈的最近地图线。其主环线片占比为：

|车辆|第1圈|第2圈|第3圈|
|---|---:|---:|---:|
|主站|97.85%|93.02%|99.60%|
|从站1|99.28%|98.75%|100.00%|
|从站2|97.87%|96.01%|91.50%|

这进一步支持“每圈主体都沿正式主环线运行”。同时也要保留一个重要细节：约 6318–6432 m 的 `new_2z-T3` 非主线最近匹配在多车、多圈中重复出现，另有主站约 3100 m 和从站2第3圈约 6433–6685 m 的非主线段。它们说明局部存在可重复的多线匹配候选，但由于匹配线并非已确认的物理轨道、覆盖长度也不一致，仍不能直接定义为车辆换轨。

## 5. C05/C06 的逐圈重复性

C05（4550–5400 m）中，主站第1/2/3圈 signed 中位数约为 2.92/3.22/3.37 m，从站1第1/2圈约为 3.00/3.05 m，从站2第1/2/3圈约为 2.57/2.01/2.53 m；各圈总体保持正向。C06 每圈样本较少（通常约 6–13 个历元），主站和从站1两次近完整通过仍为正向，但不宜作强的逐圈线路身份判据。

## 6. 最终判断与限制

### 已支持的判断

- 三车均重复沿正式中心线方向绕行；
- 每辆车的两次近完整通过在相同 `S_match` 位置呈现相近的 signed d⊥ 空间模式；
- 现有多地图线匹配中，每圈绝大多数历元属于正式主环线片。

### 尚不能确认的内容

- 不能仅凭单一正式中心线和 GNSS 轨迹确认“每圈一定是同一条物理钢轨”；
- 不能把某一圈短时最近匹配到非主地图线直接解释为换到另一条轨道；
- 不能把逐圈 UTM 分离的 3–4 m 直接解释为轨道间距。

### 需要进一步资料时的最小核查

若要把“基本沿同一主环线”提升为“同一物理股道”，需要带线路属性的多轨道中心线、现场测量或可地理配准的线路资料，并在同一 UTM 坐标系中逐圈比较轨迹到各候选中心线的距离。

本分析没有修改正式 signed CSV、matched CSV 或电子地图原始文件。
"""
    (OUT_DIR / "per_lap_route_consistency_notes.md").write_text(notes, encoding="utf-8")
    print(pass_summary.to_string(index=False))
    print("outputs written to", OUT_DIR)


if __name__ == "__main__":
    main()
