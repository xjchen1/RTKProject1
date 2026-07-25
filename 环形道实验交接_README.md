# 环形道实验交接 README

本文件用于新聊天快速接手当前项目。新聊天仍在本仓库内，代码、数据和输出文件都已经存在。

## 当前任务目标

当前工作围绕“环形道实验电子地图匹配报告”展开，目标是用环形道电子地图作为水平参考，验证三辆车的解算轨迹、moving base RTK 基线以及沿固定中心线的累计里程差。

最终报告文件：

- `outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告.docx`
- `outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告.md`

## 最新统一口径

必须使用最新口径，不要恢复旧口径。

1. 实验名称统一为“环形道”，不要再使用旧实验编号。
2. 正式运动段从 `2026-04-16 07:11:31` 开始，到 `2026-04-16 07:45:00` 结束。
3. `2026-04-16 07:10:21` 至 `2026-04-16 07:11:21` 是共同静止准备段，仅用于判断正式起跑时刻，不纳入正式误差统计。
4. 第 1 圈开始和累计里程零点定义为 `2026-04-16 07:11:31`。
5. 正式地图匹配、基线参考点、累计里程差、投影后速度都统一使用“固定轨道中心线”。
6. 不再使用全部电子地图片参与正式统计。
7. 不再写旧的车道切换、多地图对象匹配等口径内容。
8. 累计里程差用于描述编组场景下车辆沿线相对位置，不使用均值作为结论指标。
9. 累计里程差只保留初始值、最终值、P95、Max，以及中心线有效历元口径。
10. 不再做“RTK 直线基线长度换算弧长”，只做固定中心线累计里程差。

## 固定轨道中心线来源

固定轨道中心线由 `generate_环形道_single_base_report.py` 中的 `build_main_loop()` 构造。

当前构造方式：

- 使用 `1zT3合并总(无属性版)_pos_Pieces.txt`
- 拼接 `new_2Z-T1-合并终(无属性版)_pos2_Pieces.txt`
- 构成闭合固定中心线
- 当前固定中心线长度约为 `8352.674871 m`

注意：`generate_环形道_single_base_report.py` 里有大量旧报告逻辑和旧表述，最终报告不要直接使用它生成。当前只复用里面的 `build_main_loop()` 和 `project_to_loop()`。

## 关键脚本

### `generate_环形道_formal_motion_report.py`

这是当前最终报告主脚本。

它会重新生成：

- 正式运动段固定中心线地图匹配 CSV
- 正式运动段地图匹配图
- 原始速度图
- 固定中心线投影后速度图
- 圈次开始时刻
- moving base RTK 基线验证 CSV 和图
- 固定中心线累计里程差 CSV
- Markdown 报告
- Word 报告

这个脚本内部已经统一使用固定轨道中心线。

### `export_环形道_formal_motion_kml.py`

用于导出正式运动段 KML。

当前也已经改为固定轨道中心线口径。KML 中包含：

- 三车实际解算轨迹
- 三车投影到固定轨道中心线后的轨迹
- 累计里程零点标记

### `src/rtk_project/map_validation.py`

核心地图匹配和基线验证函数在这里。

重要函数：

- `match_trajectory_to_map()`：轨迹点投影到给定地图线段，当前正式脚本传入的是固定中心线，不是全部地图片。
- `plot_map_validation()`：生成地图匹配图。
- `validate_horizontal_baseline_against_map()`：用主从投影点构造参考水平基线，并与 moving base RTK 输出的 E/N 分量比较。
- `llh_to_ecef()`、`llh_to_enu_delta()`：基线参考向量计算时使用。
- `build_projection()`、`lonlat_to_xy()`：经纬度到局部东-北坐标转换。

## 坐标与计算公式

地图匹配前，经纬度先转局部东-北水平坐标：

```text
M = a(1 - e^2) / (1 - e^2 sin^2(lat0))^(3/2)
N = a / sqrt(1 - e^2 sin^2(lat0))
E = radians(lon - lon0) * N * cos(lat0)
N_local = radians(lat - lat0) * M
```

点到固定中心线最近线段投影：

```text
t = clip(((P - A) · (B - A)) / |B - A|^2, 0, 1)
P' = A + t(B - A)
distance = sqrt((Px - P'x)^2 + (Py - P'y)^2)
```

RTK 解算水平基线长度：

```text
L_rtk = sqrt(E_rtk^2 + N_rtk^2)
```

固定中心线参考水平基线：

```text
L_map = sqrt(E_map^2 + N_map^2)
diff = L_rtk - L_map
```

累计里程差：

```text
s_i(t) = unwrap(S_i(t) - S_base(t0))
Delta_s_rover(t) = s_rover(t) - s_base(t)
```

其中 `S_i(t)` 是车辆投影到固定中心线后的里程坐标，`t0` 是 `2026-04-16 07:11:31`。

## 重跑顺序

推荐按下面顺序重跑：

```bash
python3 -m py_compile generate_环形道_formal_motion_report.py export_环形道_formal_motion_kml.py
python3 generate_环形道_formal_motion_report.py
python3 export_环形道_formal_motion_kml.py
python3 generate_环形道_formal_motion_report.py
python3 -m unittest discover -s tests
```

最后一次运行 `generate_环形道_formal_motion_report.py` 是为了保证 Word 报告和最终 CSV、图保持一致。

## 重要输出文件

最终报告：

- `outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告.docx`
- `outputs/环形道/reports/环形道正式运动段电子地图匹配实验报告.md`

正式地图匹配：

- `outputs/环形道/reports/formal_motion_map_validation/主站_正式运动段_matched_points.csv`
- `outputs/环形道/reports/formal_motion_map_validation/从站1_正式运动段_matched_points.csv`
- `outputs/环形道/reports/formal_motion_map_validation/从站2_正式运动段_matched_points.csv`
- `outputs/环形道/reports/formal_motion_map_validation/环形道_正式运动段_map_validation_summary.csv`

基线验证：

- `outputs/环形道/reports/formal_motion_baseline_validation/主站_从站1_正式运动段基线地图误差.csv`
- `outputs/环形道/reports/formal_motion_baseline_validation/主站_从站2_正式运动段基线地图误差.csv`
- `outputs/环形道/reports/formal_motion_baseline_validation/环形道_正式运动段_baseline_map_validation_summary.csv`

累计里程差：

- `outputs/环形道/reports/formal_motion_baseline_validation/从站1_正式运动段_cumulative_mileage_diff.csv`
- `outputs/环形道/reports/formal_motion_baseline_validation/从站2_正式运动段_cumulative_mileage_diff.csv`
- `outputs/环形道/reports/formal_motion_baseline_validation/环形道_正式运动段_cumulative_mileage_diff_summary.csv`

速度与圈次：

- `outputs/环形道/reports/map_validation/环形道_三车速度统计.csv`
- `outputs/环形道/reports/map_validation/环形道_三车电子地图投影后速度统计.csv`
- `outputs/环形道/reports/map_validation/环形道_三车每圈开始时刻_准备段结束起算.csv`

KML：

- `outputs/环形道/kml/formal_motion/环形道_正式运动段_三车轨迹_含累计里程零点.kml`
- `outputs/环形道/kml/formal_motion/主站_正式运动段轨迹_含累计里程零点.kml`
- `outputs/环形道/kml/formal_motion/从站1_正式运动段轨迹_含累计里程零点.kml`
- `outputs/环形道/kml/formal_motion/从站2_正式运动段轨迹_含累计里程零点.kml`

## 当前关键结果

固定中心线正式地图匹配结果：

| 对象 | 历元数 | RMSE(m) | P95(m) | Max(m) |
| --- | ---: | ---: | ---: | ---: |
| 主站 | 1932 | 3.070305 | 6.550387 | 15.505741 |
| 从站1 | 1832 | 2.449304 | 4.469115 | 12.353796 |
| 从站2 | 1797 | 3.423675 | 5.836211 | 20.219925 |

moving base RTK 基线验证结果：

| 对象 | 历元数 | 水平向量RMSE(m) | 水平向量P95(m) | 长度误差RMSE(m) | 长度误差P95(m) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 主站-从站1 | 1832 | 2.629194 | 5.030928 | 1.981981 | 4.107059 |
| 主站-从站2 | 1797 | 3.183185 | 6.166457 | 2.562035 | 4.884159 |

固定中心线累计里程差结果：

| 对象 | 历元数 | 初始有符号里程差(m) | 最终有符号里程差(m) | 绝对里程差P95(m) | 绝对里程差Max(m) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 主站-从站1 | 1832 | -895.039388 | -1534.992469 | 1196.080744 | 1534.992469 |
| 主站-从站2 | 1797 | 1062.026523 | 1825.089785 | 2040.900581 | 2310.111725 |

中心线有效历元口径：

| 对象 | 有效历元数 | 保留比例 | 有效绝对里程差P95(m) | 有效绝对里程差Max(m) |
| --- | ---: | ---: | ---: | ---: |
| 主站-从站1 | 1662 | 90.720524% | 1199.303140 | 1403.104196 |
| 主站-从站2 | 1595 | 88.759043% | 2018.570752 | 2310.111725 |

## 最后一次核查状态

已经完成的检查：

1. `formal_motion_map_validation/*_matched_points.csv` 中三辆车的 `map_piece` 都只有 `固定轨道中心线`。
2. Word 报告内部文本中没有旧口径残留，当前表述已经统一为固定中心线口径。
3. `python3 -m unittest discover -s tests` 通过，15 个测试全部 OK。

## 接手时最容易出错的点

1. 不要直接运行 `generate_环形道_single_base_report.py` 作为最终报告生成器，它包含旧的报告逻辑。
2. 不要把正式地图匹配恢复成 `match_trajectory_to_map(trajectory, pieces)`，这里的 `pieces` 是全部电子地图文件。正式报告应传入固定中心线。
3. 不要把累计里程差解释成基线长度，也不要把累计里程差均值作为编组场景结论。
4. 速度图保留准备阶段是为了说明正式起点如何确定，不代表正式误差统计从 07:00:00 起算。
5. 如果先运行了 `export_环形道_formal_motion_kml.py`，建议再运行一次 `generate_环形道_formal_motion_report.py`，确保 Word 报告嵌入最新图表。
