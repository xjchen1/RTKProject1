# Ring Track Professional Recalculation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在不修改 Word、不覆盖原始数据和既有正式结果的前提下，完成 signed cross-track、异常阈值敏感性、异常/正常对照、FIX/FLOAT 基线一致性、基线方向角残差与 Doppler 速度阶段边界复核，并生成可追溯 CSV、图件和汇总表。

**Architecture:** 保留现有 UTM 地图匹配与 RINEX/Doppler 解析链，把新增计算封装为可测试的纯函数，再由独立脚本写入 `outputs/环形道/revised_analysis/`。地图横向残差继续在 EPSG:32650 中计算；Moving-base RTK 基线比较改为把地图匹配点差转换到每个历元主站位置定义的局部真 ENU，避免把 UTM 网格北与 RTKLIB 真北的子午线收敛角混入残差。

**Tech Stack:** Python 3、pandas、NumPy、SciPy（Fisher exact test）、pyproj、Matplotlib、georinex、pytest。

## Global Constraints

- 正式运动段固定为 GPST `2026-04-16 07:11:31` 至 `2026-04-16 07:45:00`，端点均包含。
- 正式 Moving-base 源固定为 `outputs/环形道/results/主站_从站1_全程_0700_0745_ON.dat` 和 `主站_从站2_全程_0700_0745_ON.dat`；`ratio_test/*ratio1.dat` 只作为灵敏度旁证，不替代正式 `arthres=3.0` 结果。
- 地图片段顺序固定为 `1zT3合并总(无属性版)_pos_Pieces.txt` 后接 `new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt`；该顺序和第 5 列正式累计里程递增方向共同定义正方向。
- 不覆盖 `data/`、`outputs/环形道/results/`、`outputs/环形道/reports/utm_formal/` 下的任何文件。
- 首次正式重算前，把目标原 Word、实际使用的三车 RINEX/导航文件、两段正式地图、主站 single 解、两条正式 moving-base 解及对应 conf 复制到 `outputs/环形道/revised_analysis/_backup/20260813/`，并用 SHA256 manifest 验证备份与源文件一致；已有平铺/嵌套重复 RINEX 不重复备份两份。
- 所有新增产物写入 `outputs/环形道/revised_analysis/` 的六个专题子目录与 `figures/`，CSV 使用 UTF-8 BOM。
- 不插值制造缺失 RTK 解；所有状态、ratio、标准差和基线量只按完全相同 GPST 时间戳内连接。
- Q=1 定义为 FIX，Q=2 定义为 FLOAT；Q=5 只进入连续性统计，不进入 FIX/FLOAT 基线一致性表。
- `age` 字段虽然存在但正式时段全部为 0，只报告“字段存在但无诊断信息量”；主站 single 的 ratio 同样全 0。
- Doppler 复核使用已验证的逐历元 Doppler CSV；如需从 RINEX 重跑，先把 `compute_环形道_doppler_velocity.py` 的 `GPS_NAV` 修正为实际存在的转换目录 `.26N`，不得依赖当前不存在的根目录导航文件路径。
- 距离单位统一为 m，速度单位明确为 km/h 或 m/s，角度单位为 deg，时间单位为 s/GPST，比例输出统一为 `%` 并以 `_pct` 结尾。
- 无解、非有限值和无匹配历元保留在数据完整性计数中，但不进入对应数值分布统计；每张汇总表同时给出有效 N。
- Phase 3 完成前不改 Word；Phase 5 另行执行。

---

## Planned File Structure

- Create: `src/rtk_project/revised_analysis.py` — 六项新增分析的纯函数、字段校验和统一统计口径。
- Create: `generate_环形道_revised_analysis.py` — 只读加载现有输入，写入独立重算目录，生成 manifest。
- Create: `tests/test_revised_analysis.py` — signed residual、窗口匹配、阈值、坐标框架、方向角和速度阶段单元测试。
- Create: `tests/test_revised_analysis_pipeline.py` — 输出隔离、字段完整性、数字可追溯与端到端冒烟测试。
- Modify: `src/rtk_project/utm_map_matching.py` — 在 UTM 最近有限线段匹配结果中增加有符号横向残差。
- Modify: `src/rtk_project/map_validation.py` — 增加地图基线转主站局部 ENU 的正式接口；保留旧函数用于历史结果复现。
- Modify: `src/rtk_project/anomaly_analysis.py` — 增加阈值批量统计、异常缓冲窗口去重和正常对照窗口构造。
- Modify: `compute_环形道_doppler_velocity.py` — 仅在从 RINEX 重跑 Doppler 时修正导航文件定位，并用存在性测试保护。

### Task 1: 输入契约、输出隔离与坐标框架前置校验

**Files:**
- Create: `src/rtk_project/revised_analysis.py`
- Create: `generate_环形道_revised_analysis.py`
- Create: `tests/test_revised_analysis.py`
- Create: `tests/test_revised_analysis_pipeline.py`

**Interfaces:**
- Consumes: 正式 UTM matched CSV、正式 RTKLIB 基线解、主站 single LLH、三车 Doppler CSV、RINEX 观测文件、两段正式地图。
- Produces: `AnalysisInputs`、`validate_analysis_inputs()`、`write_manifest()`，以及 `outputs/环形道/revised_analysis/input_audit.csv` 和 `manifest.json`。

- [ ] **Step 1: 写输入契约失败测试**

```python
def test_input_contract_rejects_missing_required_columns():
    matched = pd.DataFrame({"time": ["2026-04-16 07:11:31"], "distance_m": [1.0]})
    with pytest.raises(ValueError, match="official_station_m"):
        validate_matched_frame(matched, "主站")

def test_output_root_isolated_from_formal_results(tmp_path):
    output = resolve_revised_output_root(tmp_path)
    assert output == tmp_path / "outputs/环形道/revised_analysis"
    assert "utm_formal" not in output.parts
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `pytest tests/test_revised_analysis.py tests/test_revised_analysis_pipeline.py -q`

Expected: FAIL，提示新模块或函数尚不存在。

- [ ] **Step 3: 实现输入审计和目录约束**

实现时逐项记录路径、SHA256、行数、列名、首末时间、重复时间戳数、非有限值数、Q 状态分布及时间覆盖率；`resolve_revised_output_root()` 必须拒绝 `data/`、`results/`、`utm_formal/` 目标。

- [ ] **Step 4: 创建并验证只读输入备份**

在 `_backup/20260813/` 中按 `report/`、`rinex/`、`map/`、`solutions/`、`configs/` 保留相对路径副本；复制后逐文件比较大小和 SHA256。若目标已存在且哈希一致则复用，哈希不同则停止，不覆盖旧备份。

- [ ] **Step 5: 增加坐标框架前置断言**

对正式地图计算闭合误差、片段连接误差、正式总里程和场地 UTM 子午线收敛角；manifest 中同时写明：地图横向残差使用 UTM，RTK 基线一致性使用主站局部真 ENU。

- [ ] **Step 6: 运行定向测试**

Run: `pytest tests/test_revised_analysis.py tests/test_revised_analysis_pipeline.py -q`

Expected: PASS；测试临时目录中只出现 `revised_analysis/`。

- [ ] **Step 7: 提交执行检查点（仅在用户授权提交时）**

```bash
git add src/rtk_project/revised_analysis.py generate_环形道_revised_analysis.py tests/test_revised_analysis.py tests/test_revised_analysis_pipeline.py
git commit -m "feat: add isolated revised analysis pipeline"
```

### Task 2: Signed Cross-track `e_cross`

**Files:**
- Modify: `src/rtk_project/utm_map_matching.py:107`
- Modify: `src/rtk_project/revised_analysis.py`
- Modify: `generate_环形道_revised_analysis.py`
- Test: `tests/test_revised_analysis.py`

**Interfaces:**
- Consumes: 匹配线段 A→B、轨迹 UTM 点 P、投影点 Pmatch、`distance_m`。
- Produces: `signed_cross_track_m`、`cross_side`（left/right/on）、逐历元 CSV、三车核心统计 CSV 和时序图。

- [ ] **Step 1: 写符号方向与绝对值等价测试**

```python
def test_signed_cross_track_uses_official_station_direction():
    # A=(0,0), B=(10,0)，正式里程向东递增；北侧为正，南侧为负。
    assert signed_cross_track(0, 0, 10, 0, 5, 2, 5, 0) == pytest.approx(2.0)
    assert signed_cross_track(0, 0, 10, 0, 5, -3, 5, 0) == pytest.approx(-3.0)

def test_signed_cross_track_absolute_value_matches_distance():
    result = signed_cross_track(0, 0, 10, 0, 5, 2, 5, 0)
    assert abs(result) == pytest.approx(2.0)
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `pytest tests/test_revised_analysis.py -k signed_cross -q`

Expected: FAIL，函数或字段不存在。

- [ ] **Step 3: 实现逐历元 signed residual**

使用 `cross=(B_E-A_E)*(P_N-Pmatch_N)-(B_N-A_N)*(P_E-Pmatch_E)`，并定义 `e_cross=sign(cross)*distance_m`；零叉积为 0。线段方向必须直接来自按正式里程顺序拼接后的 `track`，不得按车辆运行方向翻转。

- [ ] **Step 4: 生成可追溯产物**

每车 CSV 至少包含 `time_gp_s`、`vehicle`、原始/投影 UTM E/N、`map_segment_index`、`segment_fraction`、`official_station_m`、`distance_m`、`signed_cross_track_m`、`cross_side`、单位字段。汇总输出 N、Bias、Median、Std、P95(abs)、正/负/零比例、`distance_m` Median/RMSE/P95、5 m 超限比例。

- [ ] **Step 5: 运行测试与不变量核查**

Run: `pytest tests/test_revised_analysis.py -k signed_cross -q`

Expected: PASS，并对所有非端点投影满足 `abs(e_cross)==distance_m`（容差 `1e-6 m`）。

- [ ] **Step 6: 提交执行检查点（仅在用户授权提交时）**

```bash
git add src/rtk_project/utm_map_matching.py src/rtk_project/revised_analysis.py generate_环形道_revised_analysis.py tests/test_revised_analysis.py
git commit -m "feat: compute signed cross track residuals"
```

### Task 3: 4/5/6/8 m 异常阈值敏感性

**Files:**
- Modify: `src/rtk_project/anomaly_analysis.py:105`
- Modify: `src/rtk_project/revised_analysis.py`
- Modify: `generate_环形道_revised_analysis.py`
- Test: `tests/test_revised_analysis.py`

**Interfaces:**
- Consumes: 每车正式 matched frame、`AnomalyRules(threshold, 3.0, 10.0)`、闭环长度 8354.0688 m。
- Produces: 阈值逐历元分类、阈值段明细、汇总表、空间稳定性表与敏感性图。

- [ ] **Step 1: 写阈值边界和时间覆盖测试**

```python
def test_threshold_is_strictly_greater_than_limit():
    frame = matched_frame([4.0, 5.0, 5.0001, 8.0])
    result = summarize_threshold(frame, threshold_m=5.0)
    assert result["strict_exceedance_epochs"] == 2

def test_segment_coverage_uses_union_not_sum_of_overlaps():
    intervals = [(ts(0), ts(5)), (ts(4), ts(8))]
    assert union_duration_seconds(intervals, inclusive_epoch=False) == 8.0
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `pytest tests/test_revised_analysis.py -k threshold -q`

Expected: FAIL。

- [ ] **Step 3: 实现四阈值统计**

对 4/5/6/8 m 分别输出：有效 N、严格超限历元数与比例、合并异常段数、短时/持续段数、异常段时间并集、时间占比、异常段内实际有效历元数与比例、沿轨覆盖距离。时间占比的主口径采用异常区段在正式时段 `[START, END]` 上的连续区间并集；另保留“有效历元覆盖比例”，避免把定位缺失时间默认为正常。

- [ ] **Step 4: 定义沿轨距离与空间稳定性**

沿轨距离按异常区段内相邻有效历元的闭环最短里程步长求和；跨超过 2 s 的缺口不累计。空间稳定性分别把异常历元投影到 25/50/100 m 正式里程 bin，计算各阈值相对 5 m 核心 bin 集合的 Jaccard 和持续异常核心区是否保留。只有三种离散尺度下主要结论一致才报告鲁棒性，否则把 Jaccard 降级为辅助指标；50 m 不写成领域标准。

- [ ] **Step 5: 运行测试并核对单调性**

Run: `pytest tests/test_revised_analysis.py -k threshold -q`

Expected: PASS；阈值升高时严格超限历元数不得增加。

- [ ] **Step 6: 提交执行检查点（仅在用户授权提交时）**

```bash
git add src/rtk_project/anomaly_analysis.py src/rtk_project/revised_analysis.py generate_环形道_revised_analysis.py tests/test_revised_analysis.py
git commit -m "feat: add anomaly threshold sensitivity"
```

### Task 4: 异常窗口与正常对照窗口

**Files:**
- Modify: `src/rtk_project/anomaly_analysis.py:556`
- Modify: `src/rtk_project/revised_analysis.py`
- Modify: `generate_环形道_revised_analysis.py`
- Test: `tests/test_revised_analysis.py`

**Interfaces:**
- Consumes: 5 m 异常段、Doppler 复核后的速度阶段、RINEX epoch summary、未过滤 Q 的定位解时间轴。
- Produces: 去重异常窗口、匹配正常窗口、窗口级质量表、2×2 表、条件概率、odds ratio、Fisher p 值和抽样稳定性表。

- [ ] **Step 1: 写窗口去重和匹配约束测试**

```python
def test_buffered_anomaly_windows_are_merged_before_comparison():
    segments = [(ts(100), ts(100)), (ts(120), ts(120))]
    assert merge_buffered_windows(segments, padding_s=30) == [(ts(70), ts(150))]

def test_normal_controls_do_not_overlap_abnormal_buffer():
    controls = sample_normal_controls(abnormal=[(ts(70), ts(150))], stage=(ts(0), ts(300)), seed=20260813)
    assert all(end < ts(70) or start > ts(150) for start, end in controls)
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `pytest tests/test_revised_analysis.py -k control -q`

Expected: FAIL。

- [ ] **Step 3: 实现主对照口径**

先把每个 5 m 异常段扩展 ±30 s、裁剪到正式时段并合并重叠窗口；任何跨越 Doppler 阶段边界的合并窗口必须先在边界处切分，使每个用于匹配的异常窗口完全属于单一速度阶段。再按同车、同 Doppler 速度阶段、同窗口长度从非异常时间内匹配无重叠正常窗口。若同阶段放不下等长窗口，则该异常窗口标记 `no_eligible_control`，不缩短、不跨阶段，也不重复使用同一秒。

- [ ] **Step 4: 实现多次抽样稳定性**

使用固定随机种子序列 `20260813..20260912` 做 100 次无放回匹配；主表报告中位中断率/有效率及 P05–P95，另输出每次匹配明细。由于主站和从站2的 ±30 s 异常缓冲覆盖分别约 63% 和 67% 正式时段，必须同时报告可匹配率，不能把无法匹配窗口默默删除。

- [ ] **Step 5: 计算质量指标和 2×2 表**

窗口中任一理论历元缺失或最大间隔超过 `max(2 s, 1.5×名义间隔)` 即记为中断。比较 RINEX 中断、定位解中断、Doppler 可解率、GPS L1 可用卫星数、总卫星数；从站增加 FIX/FLOAT 比例和 ratio 分布。对中断二元指标输出 a/b/c/d、`P(gap|abnormal)`、`P(gap|normal)`、odds ratio 和 Fisher exact p 值；只表述关联，不表述因果。

- [ ] **Step 6: 运行测试**

Run: `pytest tests/test_revised_analysis.py -k control -q`

Expected: PASS；任何正常窗口均不与异常缓冲窗口重叠，且窗口长度与对应异常窗口相同。

- [ ] **Step 7: 提交执行检查点（仅在用户授权提交时）**

```bash
git add src/rtk_project/anomaly_analysis.py src/rtk_project/revised_analysis.py generate_环形道_revised_analysis.py tests/test_revised_analysis.py
git commit -m "feat: add matched abnormal normal controls"
```

### Task 5: 统一真 ENU 的 FIX/FLOAT 基线一致性与方向角残差

**Files:**
- Modify: `src/rtk_project/map_validation.py:587`
- Modify: `src/rtk_project/revised_analysis.py`
- Modify: `generate_环形道_revised_analysis.py`
- Test: `tests/test_revised_analysis.py`

**Interfaces:**
- Consumes: RTKLIB `e/n/u/Q/ns/sd*/age/ratio`、主站每历元 LLH、主从匹配点 WGS84/UTM。
- Produces: 同框架逐历元基线 CSV、FIX/FLOAT 表 D、方向角统计、状态背景时序图和旧/新坐标框架审计表。

- [ ] **Step 0: 验证 RTKLIB moving-base 的候选 `rb`**

不得直接假定主站 single LLH 就是 RTKLIB 输出 ENU 使用的 `rb`。选取覆盖首/中/末和 FIX/FLOAT 状态的若干共同历元，使用候选 base ECEF/LLH 与可独立获得的 rover ECEF/LLH 重建 rover-minus-base ENU，并与正式 `.dat` 的 e/n/u 对比。把每个候选来源、样本 N、E/N/U bias、RMSE、Max(abs)、容差和是否通过写入 `coordinate_frame_audit.csv`；只有在数值精度范围内复现后，才将该 `rb` 标记为 `locked_for_formal_analysis=true`。若没有独立 rover 坐标可完成非循环验证，则停止 true-ENU 正式汇总并在 technical review 中报告阻塞，不用“基线叠加再反算”的循环验证冒充独立证据。

- [ ] **Step 1: 写坐标旋转与角度 wrap 测试**

```python
def test_map_reference_is_expressed_in_base_local_true_enu():
    ref = map_points_to_base_enu(base_llh=(40.0, 116.5, 0.0), base_map_llh=(40.0, 116.5, 0.0), rover_map_llh=(40.0, 116.50001, 0.0))
    assert ref.e_m > 0
    assert abs(ref.n_m) < 0.01

def test_heading_error_is_wrapped_to_signed_180():
    assert wrap_degrees(181.0) == pytest.approx(-179.0)
    assert wrap_degrees(-181.0) == pytest.approx(179.0)
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `pytest tests/test_revised_analysis.py -k "base_local or heading" -q`

Expected: FAIL。

- [ ] **Step 3: 实现地图参考基线到局部真 ENU 的转换**

在 `rb` 验证通过后，把主/从二维地图匹配点从 WGS84 水平坐标转 ECEF，做 ECEF 差，再按已锁定 `rb` 的同历元主站 LLH 旋转到局部 ENU。地图是二维 DTM，没有独立高程：必须显式使用 `common_auxiliary_height_m`（两点采用相同辅助椭球高，默认 0 m）并在 CSV 标记 `height_convention=common_auxiliary_only_not_map_truth`；该高度只辅助水平坐标转换，不生成任何垂向误差或高程结论。RTKLIB `e/n` 与该 `ref_e/ref_n` 比较。保留旧 UTM 网格差结果只用于审计，并输出场地子午线收敛角；正式表 D 和方向角图一律使用同框架 ENU。

- [ ] **Step 3a: 水平坐标转换交叉验证**

将 UTM grid vector 按每个历元/位置的 meridian convergence 旋转到 true-ENU，并与 ECEF→ENU 的水平分量比较；在 `coordinate_frame_audit.csv` 输出 E/N 差的 bias、RMSE 和 Max(abs)。若二者不在预定数值容差内一致，禁止锁定 true-ENU 正式结果。

- [ ] **Step 4: 计算逐历元派生量**

输出 `delta_e_m`、`delta_n_m`、`horizontal_vector_error_m`、`signed_length_error_m`、`theta_rtk_deg`、`theta_map_deg`、`heading_error_deg`。方位角采用 GNSS 约定 `atan2(E,N)`（0°=北、顺时针为正），差值 wrap 到 `[-180,180]`；与 `atan2(det,dot)` 结果做数值等价断言。

- [ ] **Step 5: 生成 FIX/FLOAT 汇总**

每条基线、每个状态输出 N；e_vec Mean/Median/RMSE/P95；E/N signed bias、RMSE、P95(abs)；ΔL Bias/Median/RMSE/P95(abs)；Δθ Bias/Median/MAE/P95(abs)/Max(abs)；以及 ns、AR ratio（ambiguity validation ratio）、sde/sdn/sdu 的描述统计。另输出连续 FIX run 数、总时长、中位和最长时长，解释样本碎片化。AR ratio 不得称为定位置信度或 Fix 概率。

- [ ] **Step 6: 增加坐标框架回归门**

端到端测试必须显示旧 UTM 网格差和真 ENU 结果不同，并把差异写入 `coordinate_frame_audit.csv`。测试不锁死最终科学结论，但锁定单位、符号、N 和“正式汇总使用 true_enu”标记。

- [ ] **Step 7: 运行测试**

Run: `pytest tests/test_revised_analysis.py -k "baseline or heading or fix_float" -q`

Expected: PASS；两条基线正式对齐 N 分别为 1832 和 1797，FIX/FLOAT N 分别为 434/1398 和 303/1494。

- [ ] **Step 8: 提交执行检查点（仅在用户授权提交时）**

```bash
git add src/rtk_project/map_validation.py src/rtk_project/revised_analysis.py generate_环形道_revised_analysis.py tests/test_revised_analysis.py
git commit -m "fix: compare map and RTK baselines in true ENU"
```

### Task 6: Doppler 速度阶段边界复核

**Files:**
- Modify: `src/rtk_project/revised_analysis.py`
- Modify: `generate_环形道_revised_analysis.py`
- Test: `tests/test_revised_analysis.py`

**Interfaces:**
- Consumes: 三车 `doppler_speed_kmh` 和既有三车投影后速度。
- Produces: Doppler 阶段边界、投影速度边界、差值审计表、每阶段三车速度统计与复核图。

- [ ] **Step 1: 写持续越阈规则测试**

```python
def test_stage_boundary_ignores_short_spike():
    speed = series_with_values([30] * 40 + [45] * 2 + [30] * 20 + [50] * 30)
    boundary = first_sustained_crossing(speed, threshold_kmh=40, confirm_s=20, required_fraction=0.6)
    assert boundary == speed.index[62]
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `pytest tests/test_revised_analysis.py -k stage_boundary -q`

Expected: FAIL。

- [ ] **Step 3: 实现 Doppler 主口径复核**

各车先做居中 5 历元中值，三车按时间戳外连接后取可用车辆中位数，再做居中 31 s 中值。以 40 km/h 和 65 km/h 阈值、20 s 确认窗、60% 超阈比例寻找 50/80 阶段起点；同时输出每秒可用车辆数，少于 2 车的历元不用于边界判定。

- [ ] **Step 4: 生成边界对照**

同一算法分别应用于 Doppler 和投影后速度，输出两套边界、与旧边界 `07:26:17`/`07:37:51` 的秒差。只读预检得到 Doppler 候选 `07:26:18`/`07:37:50`，实施结果若变化必须以重跑 CSV 为准并记录原因。

- [ ] **Step 5: 运行测试**

Run: `pytest tests/test_revised_analysis.py -k stage_boundary -q`

Expected: PASS；图和汇总明确写“Doppler 定阶段，投影后速度交叉核查”。

- [ ] **Step 6: 提交执行检查点（仅在用户授权提交时）**

```bash
git add src/rtk_project/revised_analysis.py generate_环形道_revised_analysis.py tests/test_revised_analysis.py
git commit -m "feat: verify speed stages from Doppler"
```

### Task 7: 端到端重算、产物校验与技术审查包

**Files:**
- Modify: `generate_环形道_revised_analysis.py`
- Modify: `tests/test_revised_analysis_pipeline.py`
- Create: `outputs/环形道/revised_analysis/`（运行时生成，不纳入源代码补丁）

**Interfaces:**
- Consumes: Tasks 1–6 的函数。
- Produces: 六个专题目录、`summary_tables/`、`figures/`、`input_audit.csv`、`manifest.json`、`technical_review.md`。

- [ ] **Step 1: 写端到端输出 schema 测试**

```python
def test_pipeline_writes_required_topics_without_touching_formal_tree(tmp_path):
    run_revised_analysis(root=FIXTURE_ROOT, output_root=tmp_path / "revised_analysis")
    required = {"signed_cross_track", "threshold_sensitivity", "abnormal_vs_normal", "fix_float_split", "baseline_heading", "doppler_stage_review", "figures"}
    assert required <= {p.name for p in (tmp_path / "revised_analysis").iterdir()}
```

- [ ] **Step 2: 运行全测试套件**

Run: `pytest -q`

Expected: PASS；既有 UTM、异常、Doppler 与报告测试无回归。

- [ ] **Step 3: 运行正式重算**

Run: `python3 generate_环形道_revised_analysis.py --output outputs/环形道/revised_analysis`

Expected: 只创建/更新 `outputs/环形道/revised_analysis/`；不写 Word，不改 `utm_formal/`。

- [ ] **Step 4: 执行产物自动校验**

检查每个 CSV 的必需字段、时间排序、主键唯一性、单位列、有限值、Q 枚举、百分比范围、表格数字可由逐历元 CSV 重算；manifest 记录输入 SHA256、代码版本、运行时间、参数和输出 SHA256。

- [ ] **Step 5: 执行科学口径审查**

`technical_review.md` 必须逐项回答：新旧数字是否一致、坐标框架改变造成何种差异、reference/truth 是否混淆、异常对照是否存在样本不平衡、FIX/FLOAT 是否碎片化、阈值是否自证、Doppler 拟合残差是否被误写为速度真值误差。任何无法完成项写明缺失字段或样本限制。

- [ ] **Step 6: 核对工作区未触碰 Word 与原始结果**

Run: `git status --short && find outputs/环形道/revised_analysis -type f | sort`

Expected: 无 `.docx` 修改；正式输入文件 SHA256 与 `input_audit.csv` 一致。

- [ ] **Step 7: 提交执行检查点（仅在用户授权提交时）**

```bash
git add generate_环形道_revised_analysis.py tests/test_revised_analysis_pipeline.py
git commit -m "test: verify revised analysis outputs"
```

## Self-review Result

- Spec coverage: 六项 Phase 2 重算全部对应独立任务；字段审计、输出隔离、时间同步、空值规则、单位和比例规则已覆盖。
- Method risk coverage: 已将 UTM 网格 E/N 与 RTKLIB 真 ENU 不一致列为正式前置修正；旧结果只做审计，不直接进入新表 D。
- Sample-balance coverage: 异常窗口先去重，正常窗口同车同阶段等长匹配，并报告无法匹配率和 100 次抽样稳定性。
- Traceability coverage: 所有汇总和图件从逐历元 CSV 自动生成，manifest 保存输入/输出 SHA256 和参数。
- Scope coverage: 计划止于 Phase 3/4 计算与技术审查，不修改 Word；Word 修订待用户确认结果后另行计划与执行。
