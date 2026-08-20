# 有符号垂直轨道方向误差—正式累计里程图设计

## 目标

基于环形道正式运动段的逐历元正式重算结果，按正式累计里程
`official_station_m`（报告中记为 `S_match`）比较主站、从站1、从站2的
有符号垂直轨道方向误差，判断偏置是否具有空间集中性。

本分析的目标是区分：

1. 三车是否在整圈范围内均表现为同侧偏置；
2. 还是仅在上半环或某些特定正式累计里程段表现出明显同侧偏置；
3. 这种空间集中性能否为“局部并行轨道 / 另一条轨道 / 轨道结构复杂”
   提供探索性数据支持。

必须明确：

> 图形和统计只能“支持该假设”或“提示该假设”，不能解释为已经证明存在另一条轨道。

---

# 1. 数据源与符号定义

优先读取：

`outputs/环形道/revised_analysis/signed_cross_track/`

目录下三车：

`*_signed_cross_track.csv`

要求：

- 横轴使用 `official_station_m`，图中记为 `S_match`；
- 不使用 Time 作为主横轴；
- 不使用闭环展开后的累计里程 `s'` 作为主横轴；
- 纵轴使用 `signed_cross_track_m`；
- 正式定义：
  - 沿电子地图正式累计里程递增方向观察；
  - 轨迹位于轨道中心线左侧为正；
  - 位于右侧为负；
- 必须满足：

  `abs(signed_cross_track_m) == distance_m`

  允许正常浮点误差。

正式闭环长度优先从正式重算 manifest 或电子地图正式累计里程读取，
预期值约为：

`8354.0688 m`

若正式文件中存在更高精度值，以正式文件为准。

同车多圈数据不得去重。

即：

> 同一 `S_match` 位置允许来自不同圈次的多个逐历元点叠加。

这正是本图用于分析空间重复性的基础。

---

# 2. 输入数据一致性检查

在正式统计和绘图前，必须完成以下核查：

1. 三车 signed 文件与对应正式 matched 文件行数一致；
2. 时间戳顺序和对应关系一致；
3. `official_station_m` 一致；
4. `distance_m` 一致；
5. 验证：

   `abs(signed_cross_track_m) ≈ distance_m`

6. 检查 `official_station_m` 是否落在：

   `[0, L]`

   其中 `L` 为正式闭环长度。

如发现任何不一致：

- 不要静默修复；
- 输出具体文件名、行号和字段；
- 停止使用不一致数据生成正式结论。

---

# 3. 50 m 正式累计里程分箱

分箱从：

`0 m`

开始，每：

`50 m`

一个分箱。

例如：

- `[0, 50)`
- `[50, 100)`
- ...
- `[8300, 8350)`
- `[8350, L]`

最后一个分箱包含闭环终点。

除最后一箱外，均采用：

> 左闭右开

最后一箱为：

> 左闭右闭

CSV 中必须保留：

- 三辆车；
- 所有正式累计里程分箱；

即使某个分箱没有数据，也必须输出记录。

无数据分箱：

- `count = 0`
- 其他统计字段留空 / NaN

---

# 4. 每车每分箱统计字段

对于每个有数据的车辆 × 50 m 分箱，计算：

- `vehicle`
- `mileage_bin_start`
- `mileage_bin_end`
- `count`
- `median`
- `p25`
- `p75`
- `mean`
- `positive_ratio`
- `negative_ratio`
- `dominant_sign`
- `dominant_sign_ratio`

其中：

## positive_ratio

`signed_cross_track_m > 0`

的历元占该分箱有效历元的比例。

## negative_ratio

`signed_cross_track_m < 0`

的历元占该分箱有效历元的比例。

零值不计入 positive / negative。

若存在零值，需要另行正确处理，不允许简单通过：

`negative_ratio = 1 - positive_ratio`

推导。

## dominant_sign

规则：

- 若 `median > +0.05 m`，记为 `+1`
- 若 `median < -0.05 m`，记为 `-1`
- 若 `|median| <= 0.05 m`，记为 `0`

其中：

`0.05 m`

作为本分析中的“符号稳定性最小幅值”。

该值只是防止浮点误差或接近零偏置被错误解释为稳定左/右偏置，
不是新的工程异常阈值。

## dominant_sign_ratio

若 `dominant_sign = +1`：

`dominant_sign_ratio = positive_ratio`

若 `dominant_sign = -1`：

`dominant_sign_ratio = negative_ratio`

若：

`dominant_sign = 0`

则：

`dominant_sign_ratio = NaN`

---

# 5. 空间集中偏置候选区间

候选区间仅用于：

> 空间模式探索

统一称为：

> **空间集中偏置候选区间**

不要使用：

- “异常轨道区间”
- “第二轨道区间”
- “确定异常区间”

等带有确定因果意义的名称。

---

## 5.1 单个 50 m 分箱候选判据

一个分箱只有同时满足以下全部条件，才记为：

`candidate_bin = True`

### 条件1：三车样本充分

主站、从站1、从站2在该分箱内均满足：

`count >= 5`

### 条件2：三车中位数同号

三车：

`dominant_sign`

必须全部为：

`+1`

或全部为：

`-1`

不能包含：

`0`

即：

若任一车辆满足：

`|median| <= 0.05 m`

则该分箱不能进入候选区间。

### 条件3：三车同号比例均 ≥ 75%

对于上述三车共同符号：

每辆车均要求：

`dominant_sign_ratio >= 0.75`

### 条件4：跨车典型偏置幅度

定义：

`cross_vehicle_typical_bias`

为三车该分箱：

`signed d⊥ median`

绝对值的中位数：

`median(abs(median_base), abs(median_rover1), abs(median_rover2))`

### 条件5：进入高偏置幅度 Top 25%

首先定义：

> “所有有效分箱”

仅指：

> 三车均满足 `count >= 5`

的分箱。

在这些有效分箱中，计算：

`cross_vehicle_typical_bias`

的：

`75% quantile`

记为：

`Q75_bias`

候选分箱必须满足：

`cross_vehicle_typical_bias >= Q75_bias`

注意：

Q75 必须基于全部三车样本充分的有效分箱计算，
不能只在已经满足同号条件的分箱中计算，
避免循环筛选。

---

# 6. 候选区间连续性规则

只有：

> 至少连续 2 个 50 m 分箱

逐箱全部满足候选条件时，

才将其合并为一个：

> “空间集中偏置候选区间”

不允许：

- 向不满足条件的相邻分箱扩张；
- 跨越缺数分箱合并；
- 为了得到更长区间手工补齐中断分箱。

## 6.1 闭环首尾处理

由于正式累计里程对应闭合环线：

`S_match = 0`

与：

`S_match = L`

在物理空间上相邻。

因此：

若：

- 最后一个分箱 `[8350, L]`
- 与第一个分箱 `[0, 50)`

均属于同一连续候选模式，

则允许在闭环意义下合并为同一候选区间。

说明文件中必须明确标注：

> 该候选区间跨越闭环 0/L 起点。

不得因为绘图横轴断点而人为将其识别为两个独立空间区间。

---

# 7. 几何“上半环”独立定义

几何上半环必须完全独立于 signed d⊥ 数据定义。

不能因为“上半部分看起来误差大”再反向定义上半环。

方法：

1. 根据电子地图 UTM Northing；
2. 计算地图 Northing 范围中线；
3. 将位于几何上侧的轨道段映射到正式累计里程；
4. 当前数据已得到其大致正式里程范围：

   `2280–6380 m`

正式代码应优先重新从电子地图独立验证该范围。

如果重新计算得到的结果与：

`2280–6380 m`

一致，则绘图和统计固定使用该范围。

该范围只能作为：

> 几何空间背景区域

不能参与：

- `candidate_bin` 判定；
- Q75 计算；
- 候选区间筛选。

---

# 8. 上半环 vs 其余环段统计

需要独立比较：

## Region A

几何上半环：

`2280–6380 m`

## Region B

其余环段：

`[0,2280) ∪ (6380,L]`

对每辆车分别统计：

- `N`
- `signed_mean`
- `signed_median`
- `positive_ratio`
- `negative_ratio`
- `dominant_sign`
- `dominant_sign_ratio`
- `abs_gt_5m_count`
- `abs_gt_5m_ratio`
- `abs_signed_median`
- `abs_signed_p95`

至少输出：

| vehicle | region | N | signed_median | dominant_sign_ratio | abs_gt_5m_ratio |
|---|---|---:|---:|---:|---:|
| 主站 | 上半环 | | | | |
| 主站 | 其余环段 | | | | |
| 从站1 | 上半环 | | | | |
| 从站1 | 其余环段 | | | | |
| 从站2 | 上半环 | | | | |

必要时再附：

> 三车 pooled summary

但三车单独结果必须保留，不能只给总体汇总。

---

# 9. 基础图

输出：

`signed_vertical_track_error_vs_official_mileage.png`

要求：

一张图包含：

- 主站
- 从站1
- 从站2

三个上下排列子图；

共享横轴。

每个子图包含：

1. 逐历元 signed d⊥ 散点
2. 50 m 分箱 median 折线
3. P25–P75 IQR 阴影
4. `y = 0 m` 水平实线
5. `y = +5 m`
6. `y = -5 m`

两条 ±5 m 线只表示：

> 当前正文工程筛查阈值对应位置

不能解释为统计显著边界或铁路标准。

基础图包含：

> 几何上半环浅灰背景

但：

> 不包含任何自动候选区间标注。

---

# 10. 诊断图

输出：

`signed_vertical_track_error_vs_official_mileage_diagnostic.png`

与基础图必须：

- 使用同一绘图函数；
- 使用相同数据；
- 相同散点；
- 相同分箱统计；
- 相同 x/y 轴范围；
- 相同颜色和字体。

唯一新增：

> 自动识别出的“空间集中偏置候选区间”背景。

候选区间和几何上半环必须使用：

> 两种明显不同但较浅的背景编码。

不得让候选区间颜色覆盖数据主体。

---

# 11. 坐标轴尺度

横轴固定：

`0–L`

其中：

`L ≈ 8354.0688 m`

三幅子图必须使用一致纵轴范围。

纵轴必须：

> 关于 0 对称。

计算规则：

1. 计算三车全部逐历元：

   `max_abs_signed`

2. 纵轴上下限初始为：

   `±1.05 * max_abs_signed`

3. 再向外取整到：

   整米刻度

例如：

最大绝对值为：

`20.21 m`

则：

`1.05 × 20.21 ≈ 21.22`

纵轴可统一设为：

`[-22, +22] m`

基础图与诊断图必须完全相同。

---

# 12. 图形风格

要求适合直接插入中文实验报告：

- 白色背景；
- 支持中文的本地字体；
- 简洁网格；
- 图例清晰；
- 字号保证 Word / PDF 缩放后仍可读；
- 单一蓝色系用于：
  - 散点；
  - median；
  - IQR；
- 不同透明度区分数据层级；
- 几何上半环：
  - 浅灰色；
- 空间集中偏置候选区间：
  - 使用另一种浅色背景；
- 不要使用过饱和颜色。

图标题：

> 有符号垂直轨道方向误差—正式累计里程

横轴：

> 正式累计里程 `S_match / m`

纵轴：

> 有符号垂直轨道方向误差 / m

在图例或图注中说明：

> 正值：相对正式累计里程递增方向位于轨道中心线左侧<br>
> 负值：位于右侧

---

# 13. 输出 CSV

输出：

`signed_vertical_track_error_binned_50m.csv`

至少包含：

- `vehicle`
- `mileage_bin_start`
- `mileage_bin_end`
- `count`
- `median`
- `p25`
- `p75`
- `mean`
- `positive_ratio`
- `negative_ratio`
- `dominant_sign`
- `dominant_sign_ratio`

另输出：

`cross_vehicle_candidate_bins_50m.csv`

至少包含：

- `mileage_bin_start`
- `mileage_bin_end`
- `base_count`
- `rover1_count`
- `rover2_count`
- `base_median`
- `rover1_median`
- `rover2_median`
- `common_sign`
- `base_same_sign_ratio`
- `rover1_same_sign_ratio`
- `rover2_same_sign_ratio`
- `cross_vehicle_typical_bias`
- `Q75_bias`
- `candidate_bin`

另输出：

`spatial_bias_candidate_intervals.csv`

至少包含：

- `interval_id`
- `start_mileage`
- `end_mileage`
- `number_of_bins`
- `common_sign`
- `median_typical_bias`
- `max_typical_bias`
- `crosses_loop_origin`
- `overlap_upper_half_m`
- `overlap_upper_half_ratio`

另输出：

`upper_half_vs_other_summary.csv`

至少包含：

- `vehicle`
- `region`
- `N`
- `signed_mean`
- `signed_median`
- `positive_ratio`
- `negative_ratio`
- `dominant_sign`
- `dominant_sign_ratio`
- `abs_gt_5m_count`
- `abs_gt_5m_ratio`
- `abs_signed_median`
- `abs_signed_p95`

---

# 14. 说明文件

输出：

`signed_vertical_track_error_vs_official_mileage_notes.md`

必须包含：

## 14.1 数据与方法

说明：

- 输入文件；
- 正式字段；
- 三车样本量；
- 闭环长度；
- signed d⊥ 定义；
- 50 m 分箱；
- 候选区间判定规则。

## 14.2 全环同侧偏置

分别说明三车：

- 全环 signed mean；
- signed median；
- 左/右侧比例；
- 是否表现出明显同侧偏置；
- 是否存在局部反号区段。

不能简单写：

> “整圈全部偏左”

除非数据严格支持。

## 14.3 空间集中偏置候选区间

列出：

- 自动识别区间；
- 里程范围；
- 连续分箱数；
- 三车共同符号；
- 典型偏置幅度；
- 三车同号比例。

## 14.4 上半环与其余环段比较

必须按车比较：

- signed 中位数；
- dominant sign ratio；
- `|signed d⊥| > 5 m` 比例；
- 绝对偏置水平。

回答：

> 高幅同侧偏置是否更集中在几何上半环？

## 14.5 对“另一条轨道”假设的解释

结论措辞必须限制为：

可以写：

- “结果提示……”
- “结果支持进一步检查……”
- “与局部并行轨道或复杂轨道结构假设相容……”
- “值得结合卫星影像和电子地图进一步核查……”

不能写：

- “证明存在第二条轨道”
- “确定有另一条轨道”
- “异常由第二条轨道导致”

同时必须指出其他可能解释：

- 电子地图中心线代表位置；
- 车辆实际运行轨迹；
- 天线安装参考位置；
- GNSS 解算共同偏差；
- 遮挡；
- NLOS；
- 多路径；
- 局部轨道几何。

---

# 15. 统计解释限制

必须明确：

1. 同一车辆不同历元不是完全独立样本；
2. 多圈通过同一空间位置存在相关性；
3. 50 m 分箱统计主要用于空间模式探索；
4. Top 25% 是探索性筛选规则，不是统计显著性检验；
5. 75% 同号比例是探索性空间一致性标准，不是铁路标准；
6. 5 m 是当前工程筛查主口径，不是文献或铁路标准；
7. 电子地图不是独立高精度真值；
8. signed d⊥ 反映的是轨迹相对固定中心线的空间关系。

---

# 16. 最终验证

完成全部计算后必须执行：

### 数据验证

- signed / matched 行数一致；
- 时间戳一致；
- `official_station_m` 一致；
- `abs(signed) == distance_m`；
- 无异常重复或错序。

### 分箱验证

独立复算：

- count 总和；
- median；
- P25；
- P75；
- positive_ratio；
- negative_ratio。

### 候选区间验证

逐箱检查：

- `count >= 5`；
- 三车 median 同号；
- median 不处于 `±0.05 m` 符号不稳定区；
- 三车同号比例 `>= 75%`；
- `typical_bias >= Q75`；
- 至少连续2箱；
- 缺数不合并；
- 闭环首尾正确处理。

### 图形检查

打开两张 PNG，确认：

- 中文正常；
- 图例正常；
- `S_match` 范围正确；
- `y=0`、`±5 m` 正确；
- 上半环阴影正确；
- 候选区间背景正确；
- 纵轴三车一致；
- 基础图与诊断图尺度一致；
- 没有文字或图例裁切。

### 说明核对

所有：

- 里程范围；
- 样本数量；
- 比例；
- 中位数；
- 候选区间；

必须逐项与输出 CSV 对应。

---

# 17. 输出目录

全部结果统一保存到：

`outputs/环形道/revised_analysis/signed_cross_track/`

不要覆盖原始逐历元 signed 文件。

最终至少生成：

1. `signed_vertical_track_error_vs_official_mileage.png`
2. `signed_vertical_track_error_vs_official_mileage_diagnostic.png`
3. `signed_vertical_track_error_binned_50m.csv`
4. `cross_vehicle_candidate_bins_50m.csv`
5. `spatial_bias_candidate_intervals.csv`
6. `upper_half_vs_other_summary.csv`
7. `signed_vertical_track_error_vs_official_mileage_notes.md`

---

# 最终需要回答的科研问题

整个分析最后必须围绕以下问题组织，而不是单纯罗列数字：

> 三车的有符号垂直轨道方向误差，是整圈都稳定偏向同一侧，
> 还是主要集中在特定正式累计里程区段？

进一步判断：

> 高同侧偏置是否主要集中于几何上半环？

若结果确实显示：

- 上半环高同侧偏置更明显；
- 三车在相同里程段具有一致符号；
- 多圈重复出现相似空间模式；

则可以写：

> “该结果提示上半环部分区段可能存在当前单中心线电子地图未充分表达的局部轨道结构，值得进一步结合卫星影像、原始电子地图及可能的并行轨道中心线进行验证。”

不得写成：

> “已经证明上半环存在第二条轨道。”
