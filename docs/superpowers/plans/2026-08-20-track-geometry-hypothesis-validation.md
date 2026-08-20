# 环形道轨迹几何假设验证 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 对现有正式 signed d⊥ 完成地图 segment 方向审计，并生成三车轨迹航向与正式轨道切线航向差的空间分析产物。

**Architecture:** 新增独立的 `track_geometry_validation` 模块，复用既有 `UtmTrack`、正式 matched/signed 输入和候选区间。先以 `track.station_m` 对全部 162 个 finite segment 进行方向审计，再以审计后的切线计算 signed 重算、逐历元航向和 50 m 联合统计。图像统一使用正式里程横轴，输出与原有 signed 分析隔离。

**Tech Stack:** Python 3.9, pandas, NumPy, Matplotlib, pyproj, pytest, 现有 `rtk_project.utm_map_matching` 和 `signed_mileage_analysis` 模块。

## Global Constraints

- 正式闭环长度使用 manifest 的 `8354.0688 m`；横轴只使用 `official_station_m` / `S_match`。
- 地图 segment 方向必须以正式累计里程增长方向审计，0/L 闭环关系使用闭环差分判断。
- 重算 signed d⊥ 必须保持 `abs(recomputed_signed) ≈ distance_m`，不修改原始 signed CSV。
- 轨迹航向使用 UTM 位置差分，Doppler 速度 `<3 m/s` 的历元不计航向差，`dt>2 s` 不跨断点。
- 几何上半环固定为 `2280–6380 m`，候选区间从既有 CSV 读取，两者仅作背景。
- 结论只能写“不支持/弱支持/中等支持/较强支持”和“与假设相容”，不得写成已证明存在第二条轨道。

### Task 1: 方向审计与 signed 重算

**Files:**
- Create: `src/rtk_project/track_geometry_validation.py`
- Test: `tests/test_track_geometry_validation.py`

**Interfaces:**
- Consumes: `UtmTrack`, `AnalysisInputs`, 既有候选区间 CSV、Doppler 正式 CSV。
- Produces: `audit_map_segments`, `recompute_signed_cross_track`, `summarize_signed_audit`, `plot_direction_flip_locations` 和输入校验函数。

- [ ] 先写方向判定、闭环差分、零值符号、方向重算的失败测试，检查完整字段输出。
- [ ] 运行新测试确认红灯失败。
- [ ] 实现 162 个 segment 的 `S_A/S_B/delta_S_raw/delta_S_loop` 审计与三车重算比较。
- [ ] 运行新测试确认绿灯，并输出审计 CSV、符号翻转图和说明。

### Task 2: 航向差逐历元和 50 m 统计

**Files:**
- Modify: `src/rtk_project/track_geometry_validation.py`
- Test: `tests/test_track_geometry_validation.py`

**Interfaces:**
- Consumes: 方向审计后 segment 方向、正式 matched/signed 历元、Doppler 速度。
- Produces: `compute_heading_epochwise`, `build_cross_track_heading_bins`, `summarize_candidate_heading`, `summarize_heading_regions`。

- [ ] 先写中心差分、`dt>2 s` 断点、`<3 m/s` 过滤、`wrap_to_180`、分箱分位数和候选区间归属的失败测试。
- [ ] 运行测试确认红灯。
- [ ] 实现 Doppler 对齐、轨迹航向、审计后轨道切线航向、航向差和所有指定统计。
- [ ] 运行测试确认绿灯，并检查三车正式样本量和有效航向样本量。

### Task 3: 双图、说明和流水线

**Files:**
- Create: `generate_track_geometry_hypothesis_validation.py`
- Modify: `src/rtk_project/track_geometry_validation.py`
- Test: `tests/test_track_geometry_validation_pipeline.py`

**Interfaces:**
- Consumes: Task 1/2 实现和既有候选区间。
- Produces: 指定目录中 12 个输出文件。

- [ ] 先写输出列表、图像尺寸、说明文件必备词和因果禁用词的测试。
- [ ] 运行测试确认红灯。
- [ ] 实现流水线，生成 CSV、PNG 和 `heading_difference_vs_official_mileage_notes.md`。
- [ ] 重新运行测试、独立复算、打开图像完成 QA。

### Task 4: 最终验证与交付

**Files:**
- Verify: `outputs/\u73af\u5f62\u9053/revised_analysis/track_geometry_hypothesis_validation/`
- Verify: 相关 pytest 和全项目测试

- [ ] 独立复算 segment 方向、signed 符号一致率、航向分箱和区域统计。
- [ ] 打开三张 PNG，检查中文、坐标、背景、图例和尺寸。
- [ ] 运行 `PYTHONPATH=.:src .venv/bin/pytest tests -q` 并做最终说明。
