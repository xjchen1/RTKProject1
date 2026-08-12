# RTKProject1 维护型中文代码注释实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为核心 Python 包和根目录运行脚本补齐维护型中文注释，让使用者能快速找到常改参数、理解数据流和关键算法，同时保持当前程序行为不变。

**Architecture:** 按依赖关系和文件风险分组注释：先处理基础模块，再处理坐标/轨迹/地图算法，随后处理通用入口、环形道专项脚本和两个大型报告脚本。每组修改前后都比较“去除文档字符串后的 AST 指纹”，从机制上限制改动只能落在注释和文档字符串；语法检查和相关测试在每组结束时执行，最后运行全量回归。

**Tech Stack:** Python 3.9+、标准库 `ast`/`compileall`、pytest、NumPy、Pandas、Matplotlib、pyproj、python-docx、RTKLIB `rnx2rtkp`。

## Global Constraints

- 仅修改 `src/rtk_project/*.py` 和项目根目录 20 个 Python 脚本中的注释、模块文档字符串、类文档字符串和函数文档字符串。
- 不修改计算逻辑、常量值、函数签名、默认参数、路径、输出格式、导入关系或代码排版。
- 注释以简体中文为主；API 名称、字段名、坐标系缩写和 GNSS 标准术语保留英文。
- 文件说明必须覆盖用途、输入、输出、主要流程、推荐入口及历史/试验状态。
- 常用调整区必须说明参数格式或单位、修改影响，以及锁定口径是否允许调整。
- 关键算法必须解释变量、单位、坐标约定、时间对齐和边界处理，不逐行翻译 Python 语法。
- 以任务开始时的工作区内容作为行为基准，不以 `HEAD` 作为基准；必须保留用户在 `export_环形道_formal_motion_kml.py` 中的修改和未跟踪的 `estimate_环形道_joint_track_position.py`。
- 不修改或提交 `.codex/`、`.workbuddy-ai/`、`.workbuddy/`、`projects/` 以及其他用户文件。
- 如发现实际代码缺陷，只在最终交接中记录，不在本计划中顺带修复。

---

## 通用行为指纹方法

每个任务都使用下面的脚本保存目标文件的“去文档字符串 AST”。Python 解析时本来就会忽略 `#` 注释；脚本再递归去除模块、类和函数的首个字符串表达式，因此修改前后指纹一致即可证明可执行语法树没有变化。

将任务中的 `FILES` 替换为该任务列出的精确文件，然后分别输出到对应的 `/tmp/rtk-comments-task-N-before.json` 和 `/tmp/rtk-comments-task-N-after.json`：

```bash
FILES='src/rtk_project/config.py src/rtk_project/io_utils.py'
FILES="$FILES" python3 - <<'PY' > /tmp/rtk-comments-task-N-before.json
import ast
import json
import os
from pathlib import Path

class StripDocstrings(ast.NodeTransformer):
    def _strip(self, node):
        self.generic_visit(node)
        if node.body and isinstance(node.body[0], ast.Expr):
            value = node.body[0].value
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                node.body.pop(0)
        return node

    visit_Module = _strip
    visit_ClassDef = _strip
    visit_FunctionDef = _strip
    visit_AsyncFunctionDef = _strip

result = {}
for name in os.environ["FILES"].split():
    source = Path(name).read_text(encoding="utf-8")
    tree = StripDocstrings().visit(ast.parse(source, filename=name))
    result[name] = ast.dump(tree, annotate_fields=True, include_attributes=False)
print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
PY
```

修改后运行同一脚本写入 `after` 文件，再检查：

```bash
diff -u /tmp/rtk-comments-task-N-before.json /tmp/rtk-comments-task-N-after.json
```

预期：无输出，退出码为 0。若有差异，先恢复本任务误改的可执行代码，再继续；不得回退任务开始前已经存在的用户修改。

---

### Task 1: 基础配置、文件检查、日志、求解器和结果统计

**Files:**

- Modify: `src/rtk_project/__init__.py`
- Modify: `src/rtk_project/__main__.py`
- Modify: `src/rtk_project/config.py`
- Modify: `src/rtk_project/io_utils.py`
- Modify: `src/rtk_project/logging_utils.py`
- Modify: `src/rtk_project/solver.py`
- Modify: `src/rtk_project/report.py`
- Modify: `src/rtk_project/validation.py`
- Test: `tests/test_report_validation.py`
- Test: `tests/test_project_dependencies.py`

**Interfaces:**

- Consumes: 当前工作区中上述文件的函数签名、默认配置和 RTKLIB 输出格式。
- Produces: 仅增加中文维护说明；`load_config()`、`NavigationSolver`、`generate_report()`、`run_validation()` 等接口和返回值保持不变。

- [ ] **Step 1: 保存行为指纹和工作区状态**

使用通用行为指纹脚本，设置：

```bash
FILES='src/rtk_project/__init__.py src/rtk_project/__main__.py src/rtk_project/config.py src/rtk_project/io_utils.py src/rtk_project/logging_utils.py src/rtk_project/solver.py src/rtk_project/report.py src/rtk_project/validation.py'
```

输出到 `/tmp/rtk-comments-task-1-before.json`，并运行 `git status --short` 保存当前用户修改清单。

- [ ] **Step 2: 补充包入口和基础设施说明**

使用 `apply_patch` 完成以下明确内容：

- `__init__.py`：说明包版本导出的目的；
- `__main__.py`：说明 `python -m rtk_project` 如何转交给 CLI；
- `config.py`：在 `DEFAULT_CONFIG` 前标出常用调整区，解释 `engine_bin`、solver 选项和输出目录；说明深拷贝默认配置及递归覆盖规则；
- `io_utils.py`：说明缺失文件检查和 RINEX 清洗会创建临时副本；
- `logging_utils.py`：说明日志级别、控制台/文件处理器和重复配置行为；
- `solver.py`：说明 `compile_instruction_set()` 如何生成 RTKLIB 配置、`run()` 如何调用子进程，以及 `.pos/.dat` 输出和状态读取；
- `report.py`：说明状态码、输入列、统计 CSV 和图表副作用；
- `validation.py`：说明时间索引对齐、参考列选择、误差统计和图表输出。

函数说明按需采用以下风格，不机械复制模板：

```python
def load_config(config_path: Optional[str]) -> dict:
    """加载项目配置，并用用户 JSON 递归覆盖默认值。

    ``config_path`` 为空时返回默认配置的独立副本；调用方修改返回值
    不会污染模块级 ``DEFAULT_CONFIG``。用户配置中未出现的嵌套键会保留。
    """
```

- [ ] **Step 3: 比较行为指纹并检查语法**

生成 `/tmp/rtk-comments-task-1-after.json`，运行：

```bash
diff -u /tmp/rtk-comments-task-1-before.json /tmp/rtk-comments-task-1-after.json
python3 -m compileall -q src/rtk_project
```

预期：AST 无差异；语法检查退出码为 0。

- [ ] **Step 4: 运行相关测试**

```bash
python3 -m pytest -q tests/test_report_validation.py tests/test_project_dependencies.py
```

预期：全部通过。

- [ ] **Step 5: 审查并提交本组注释**

```bash
git diff --check -- src/rtk_project
git diff --stat -- src/rtk_project
git add -- src/rtk_project/__init__.py src/rtk_project/__main__.py src/rtk_project/config.py src/rtk_project/io_utils.py src/rtk_project/logging_utils.py src/rtk_project/solver.py src/rtk_project/report.py src/rtk_project/validation.py
git commit -m "docs: explain RTK project infrastructure"
```

提交前确认暂存区不包含其他路径。

---

### Task 2: 轨迹生成、坐标转换和 KML 核心模块

**Files:**

- Modify: `src/rtk_project/trajectory.py`
- Modify: `src/rtk_project/kml_export.py`
- Test: `tests/test_trajectory.py`

**Interfaces:**

- Consumes: `TrajectoryPoint`、`EcefTrackRow`、RTKLIB ECEF/LLH 文件以及 KML 坐标约定。
- Produces: 解释轨迹插值、闭环处理、ENU/ECEF/LLH 转换和 KML 分段；所有函数签名与数值计算不变。

- [ ] **Step 1: 保存 Task 2 行为指纹**

```bash
FILES='src/rtk_project/trajectory.py src/rtk_project/kml_export.py'
```

输出到 `/tmp/rtk-comments-task-2-before.json`。

- [ ] **Step 2: 注释轨迹数据流和距离插值**

在 `trajectory.py` 中说明：

- 两种输入格式及 `TrajectoryPoint`/`EcefTrackRow` 字段单位；
- `baseline` 表示沿已走路径的前后距离，不是两点直线距离；
- 闭环轨迹采用取模，开放轨迹采用端点截断；
- `_build_path_lengths*()`、`_normalize_path_position()`、`_locate_segment()` 的配合关系；
- 经纬度局部平面近似的适用范围和地球半径常量。

- [ ] **Step 3: 注释 KML 解析、坐标转换和状态分段**

在 `kml_export.py` 中说明：

- 自动识别 RTKLIB baseline E/N/U、ECEF XYZ 和 LLH 三种数据；
- `Q` 状态码到 FIX/FLOAT/SINGLE 的映射和 KML 样式；
- 时间断点和状态变化如何拆成多段；
- `geodetic_to_ecef()`、`ecef_to_geodetic()`、`enu_to_ecef()` 的输入单位与轴方向；
- 写 KML 时坐标顺序固定为 `lon,lat,alt`，与 DataFrame 常见 `lat,lon` 顺序不同；
- 文件写入函数会创建父目录并覆盖同名输出。

- [ ] **Step 4: 验证和提交**

```bash
diff -u /tmp/rtk-comments-task-2-before.json /tmp/rtk-comments-task-2-after.json
python3 -m py_compile src/rtk_project/trajectory.py src/rtk_project/kml_export.py
python3 -m pytest -q tests/test_trajectory.py
git diff --check -- src/rtk_project/trajectory.py src/rtk_project/kml_export.py
git add -- src/rtk_project/trajectory.py src/rtk_project/kml_export.py
git commit -m "docs: explain trajectory and KML processing"
```

生成 `after` 指纹后再运行首条比较命令；预期全部通过。

---

### Task 3: 地图匹配、UTM 正式口径和异常分析核心模块

**Files:**

- Modify: `src/rtk_project/map_validation.py`
- Modify: `src/rtk_project/utm_map_matching.py`
- Modify: `src/rtk_project/utm_formal.py`
- Modify: `src/rtk_project/utm_trial.py`
- Modify: `src/rtk_project/anomaly_analysis.py`
- Test: `tests/test_map_validation.py`
- Test: `tests/test_utm_map_matching.py`
- Test: `tests/test_utm_formal.py`
- Test: `tests/test_utm_trial.py`
- Test: `tests/test_anomaly_analysis.py`

**Interfaces:**

- Consumes: LLH/ENU 轨迹、电子地图片段、EPSG:32650 UTM 轨道、RINEX 历元摘要和异常规则。
- Produces: 完整解释地图最近点投影、固定中心线里程、时间对齐与异常连续性；不改变正式统计口径。

- [ ] **Step 1: 保存 Task 3 行为指纹**

```bash
FILES='src/rtk_project/map_validation.py src/rtk_project/utm_map_matching.py src/rtk_project/utm_formal.py src/rtk_project/utm_trial.py src/rtk_project/anomaly_analysis.py'
```

输出到 `/tmp/rtk-comments-task-3-before.json`。

- [ ] **Step 2: 完善地图匹配和坐标类型说明**

在 `map_validation.py` 中为 `MapPiece`、`LocalProjection`、`MapSegment` 补充字段单位；为尚无说明的加载、过滤、汇总和绘图函数补充副作用说明。重点解释：

```text
t = clip(((P - A) · (B - A)) / |B - A|², 0, 1)
P' = A + t(B - A)
distance = ||P - P'||
```

同时注明 WGS84 LLH/ECEF/ENU 轴方向、基线正方向、最近时间匹配容差、无效线段和空结果的处理方式。

- [ ] **Step 3: 完善 UTM、里程展开和正式统计说明**

在三个 UTM 模块中说明：

- `UtmTrack` 的点数组、累计里程和闭环长度；
- `build_fixed_utm_track()` 只拼接指定固定中心线片段；
- `match_trajectory_to_utm_track()` 的 `station_m`、横向误差和最近线段索引；
- `unwrap_closed_station()` 如何用半圈阈值识别跨零点，避免里程从末端跳回 0；
- `compute_official_projected_speed()` 使用展开里程差除以时间差；
- 正式圈次和累计里程明细的零点、方向和输出字段；
- 试验对比模块只生成候选方法对照，不代表正式口径。

- [ ] **Step 4: 完善异常规则、空间走廊和 RINEX 质量说明**

在 `anomaly_analysis.py` 中补充模块说明、`AnomalyRules` 字段单位，以及：

- 异常掩码与连续区间合并规则；
- `MAX_VISIT_GAP_S` 对同一次通过的划分作用；
- 经纬度局部投影、走廊宽度、端点容差和方向判断；
- 持续异常在多车辆间取重叠区间的逻辑；
- 连续性指标、诊断结论和 RINEX 重复历元合并；
- 卫星交集指标的分母和缺失值含义。

- [ ] **Step 5: 验证并提交**

```bash
diff -u /tmp/rtk-comments-task-3-before.json /tmp/rtk-comments-task-3-after.json
python3 -m py_compile src/rtk_project/map_validation.py src/rtk_project/utm_map_matching.py src/rtk_project/utm_formal.py src/rtk_project/utm_trial.py src/rtk_project/anomaly_analysis.py
python3 -m pytest -q tests/test_map_validation.py tests/test_utm_map_matching.py tests/test_utm_formal.py tests/test_utm_trial.py tests/test_anomaly_analysis.py
git diff --check -- src/rtk_project/map_validation.py src/rtk_project/utm_map_matching.py src/rtk_project/utm_formal.py src/rtk_project/utm_trial.py src/rtk_project/anomaly_analysis.py
git add -- src/rtk_project/map_validation.py src/rtk_project/utm_map_matching.py src/rtk_project/utm_formal.py src/rtk_project/utm_trial.py src/rtk_project/anomaly_analysis.py
git commit -m "docs: explain map matching and anomaly analysis"
```

生成 `after` 指纹后比较；预期 AST 一致且相关测试全部通过。

---

### Task 4: 命令行总入口和通用根目录脚本

**Files:**

- Modify: `src/rtk_project/cli.py`
- Modify: `main.py`
- Modify: `comparepos.py`
- Modify: `generate_track.py`
- Modify: `txt_to_kml.py`
- Modify: `file_picker.py`
- Modify: `solve_stations.py`
- Modify: `solve_rtk_trajectory.py`
- Test: `tests/test_solve_stations_cli.py`

**Interfaces:**

- Consumes: 核心包 API、交互式文件选择、RTKLIB 输入和命令行参数。
- Produces: 能从入口注释判断推荐命令、回退策略、输出路径和自动选优逻辑；CLI 行为不变。

- [ ] **Step 1: 保存 Task 4 行为指纹**

```bash
FILES='src/rtk_project/cli.py main.py comparepos.py generate_track.py txt_to_kml.py file_picker.py solve_stations.py solve_rtk_trajectory.py'
```

输出到 `/tmp/rtk-comments-task-4-before.json`。

- [ ] **Step 2: 注释统一 CLI 的命令分发和自动回退**

在 `cli.py` 中说明 `solve`、`report`、`validate`、`make-track` 四个子命令；解释导航文件候选顺序、rover/base 名称互换、solver variants、质量评分和卫星裁剪回退。明确哪些步骤会调用 `rnx2rtkp`、写入配置/日志/结果或生成图表。

- [ ] **Step 3: 注释兼容入口和文件选择辅助**

在 `main.py`、`comparepos.py`、`generate_track.py`、`txt_to_kml.py` 顶部标明它们是兼容或便捷入口，并给出首选的 `rtk-project` 等价命令。说明：

- 未传路径时何时打开文件选择器；
- 默认输出名如何派生；
- KML 中 RTK 基线需要原点坐标的原因；
- `file_picker.py` 在 macOS AppleScript 和 Tk 之间的回退顺序与取消操作的返回值。

- [ ] **Step 4: 注释单站解算和 RTK 绝对轨迹融合**

在 `solve_stations.py` 和 `solve_rtk_trajectory.py` 顶部增加常用调整导航，说明输入观测/导航文件、定位模式、时间窗、输出路径和宽松高度角回退。重点解释：

- moving-base 和单点/动态 LLH 配置差异；
- 候选结果如何按 FIX/FLOAT 比例及历元数选优；
- 主站 LLH 与 ENU 基线按时间合并；
- ENU 经 ECEF 旋转得到从站 LLH；
- 缺失历元用 SPP 回填的条件和结果状态含义。

- [ ] **Step 5: 验证并提交**

```bash
diff -u /tmp/rtk-comments-task-4-before.json /tmp/rtk-comments-task-4-after.json
python3 -m py_compile src/rtk_project/cli.py main.py comparepos.py generate_track.py txt_to_kml.py file_picker.py solve_stations.py solve_rtk_trajectory.py
python3 -m pytest -q tests/test_solve_stations_cli.py tests/test_project_dependencies.py
git diff --check -- src/rtk_project/cli.py main.py comparepos.py generate_track.py txt_to_kml.py file_picker.py solve_stations.py solve_rtk_trajectory.py
git add -- src/rtk_project/cli.py main.py comparepos.py generate_track.py txt_to_kml.py file_picker.py solve_stations.py solve_rtk_trajectory.py
git commit -m "docs: explain command line and trajectory workflows"
```

预期：AST 无差异，语法与测试通过。

---

### Task 5: 环形道解算、地图验证和 UTM 试验入口

**Files:**

- Modify: `solve_环形道_movingbase_full.py`
- Modify: `solve_环形道_rtk_absolute.py`
- Modify: `validate_环形道_map.py`
- Modify: `validate_环形道_baseline_map.py`
- Modify: `trial_环形道_utm_map_matching.py`
- Modify: `compare_enhanced_map_matching.py`
- Test: `tests/test_map_validation.py`
- Test: `tests/test_utm_trial.py`

**Interfaces:**

- Consumes: 环形道固定目录结构、正式时间窗、电子地图、主从站解算结果。
- Produces: 清晰区分“解算”“验证”“试验比较”三类入口；不把试验方法写成正式统计口径。

- [ ] **Step 1: 保存 Task 5 行为指纹**

```bash
FILES='solve_环形道_movingbase_full.py solve_环形道_rtk_absolute.py validate_环形道_map.py validate_环形道_baseline_map.py trial_环形道_utm_map_matching.py compare_enhanced_map_matching.py'
```

输出到 `/tmp/rtk-comments-task-5-before.json`。

- [ ] **Step 2: 标出环形道解算脚本的常用调整区**

说明 `ENGINE_BIN`、数据目录、观测/导航文件、开始结束时间、站点组合及输出目录。为配置构造和单次解算函数注明：

- 时间格式；
- rover/base 相对向量方向；
- 每个输出文件对应的车辆组合；
- 已存在输出是否会覆盖；
- `rnx2rtkp` 失败时异常如何传播。

- [ ] **Step 3: 注释两类地图验证入口**

在 `validate_环形道_map.py` 中解释单车轨迹点到地图的水平距离；在 `validate_环形道_baseline_map.py` 中解释主从投影点构造参考基线，再与 RTK E/N 分量对比。注明默认路径、阶段时间窗、状态过滤、CSV/PNG 输出和命令行覆盖方式。

- [ ] **Step 4: 标明 UTM 与增强匹配脚本的试验性质**

在 `trial_环形道_utm_map_matching.py` 和 `compare_enhanced_map_matching.py` 顶部醒目标明：用于方法对比和诊断，不是正式报告入口。解释候选点、车道组、图最短路、航向差、连续性惩罚、累计里程与异常对照，但不得声称其输出取代固定中心线正式口径。

- [ ] **Step 5: 验证并提交**

```bash
diff -u /tmp/rtk-comments-task-5-before.json /tmp/rtk-comments-task-5-after.json
python3 -m py_compile solve_环形道_movingbase_full.py solve_环形道_rtk_absolute.py validate_环形道_map.py validate_环形道_baseline_map.py trial_环形道_utm_map_matching.py compare_enhanced_map_matching.py
python3 -m pytest -q tests/test_map_validation.py tests/test_utm_trial.py
git diff --check -- solve_环形道_movingbase_full.py solve_环形道_rtk_absolute.py validate_环形道_map.py validate_环形道_baseline_map.py trial_环形道_utm_map_matching.py compare_enhanced_map_matching.py
git add -- solve_环形道_movingbase_full.py solve_环形道_rtk_absolute.py validate_环形道_map.py validate_环形道_baseline_map.py trial_环形道_utm_map_matching.py compare_enhanced_map_matching.py
git commit -m "docs: explain ring-road solve and validation scripts"
```

预期：AST 无差异，语法与测试通过。

---

### Task 6: 多普勒速度、联合位置估计、KML 和报告修订脚本

**Files:**

- Modify: `compute_环形道_doppler_velocity.py`
- Modify: `estimate_环形道_joint_track_position.py`
- Modify: `export_环形道_formal_motion_kml.py`
- Modify: `update_环形道_speed_metric_figures.py`
- Modify: `finalize_环形道_doppler_report.py`
- Test: `tests/test_doppler_report_revision.py`

**Interfaces:**

- Consumes: 当前工作区中的未跟踪联合估计脚本和已修改 KML 脚本、RINEX 多普勒观测、广播星历、固定中心线、Word 模板。
- Produces: 只在当前工作区版本上增加说明；绝不恢复或覆盖用户已有算法和 KML 修改。

- [ ] **Step 1: 保存用户工作与 Task 6 行为指纹**

先运行并保存：

```bash
git status --short
git diff -- export_环形道_formal_motion_kml.py
```

再使用：

```bash
FILES='compute_环形道_doppler_velocity.py estimate_环形道_joint_track_position.py export_环形道_formal_motion_kml.py update_环形道_speed_metric_figures.py finalize_环形道_doppler_report.py'
```

输出到 `/tmp/rtk-comments-task-6-before.json`。`estimate_环形道_joint_track_position.py` 没有 `HEAD` 基线，必须依赖此 AST 文件保护其当前内容。

- [ ] **Step 2: 注释多普勒速度解算链**

在 `compute_环形道_doppler_velocity.py` 中解释：

- `MU`、地球自转角速度、光速、L1 频率和波长的单位；
- GPS 周内秒换算和周跳回绕；
- 广播星历选择、Kepler 方程迭代和卫星 ECEF 位置/速度；
- 由多普勒观测建立最小二乘速度方程；
- 卫星钟漂、地球自转和接收机钟漂的处理；
- ECEF 速度转 ENU、仰角过滤和速度阶段边界；
- 输出 CSV/图表及失败历元的过滤方式。

- [ ] **Step 3: 注释联合轨道位置估计**

在 `estimate_环形道_joint_track_position.py` 顶部标出常用调整区，说明搜索步长、先验窗口、先验标准差、连续性权重和零杆臂假设。解释：

- 基站单点轨迹如何给出沿线先验；
- 三车共享安装关系和 moving-base 约束如何进入目标函数；
- station 闭环取模、局部切向/法向、杆臂和跨圈展开；
- LAC/MB/JMM 各输出缩写、残差方向和评价图含义。

- [ ] **Step 4: 注释 KML、图表修订和 Word 定稿副作用**

在 `export_环形道_formal_motion_kml.py` 上以当前工作区代码为准补充常用调整区和函数说明，特别保留 `build_main_loop()` 调用、固定轨道中心线命名及 `map_pieces` 清单修改。说明实际轨迹、投影轨迹、累计里程零点和 KML 样式。

在 `update_环形道_speed_metric_figures.py` 中解释它读取既有结果并重画指定图，不重新解算；说明全时段/正式时段、持续异常阴影、多普勒序列和输出目录。

在 `finalize_环形道_doppler_report.py` 中说明它直接修改 DOCX ZIP/XML 条目，依赖精确段落匹配和关系 ID；输出为新文件而非原地覆盖源模板。

- [ ] **Step 5: 验证并提交干净基线文件，单独保留用户工作文件**

```bash
diff -u /tmp/rtk-comments-task-6-before.json /tmp/rtk-comments-task-6-after.json
python3 -m py_compile compute_环形道_doppler_velocity.py estimate_环形道_joint_track_position.py export_环形道_formal_motion_kml.py update_环形道_speed_metric_figures.py finalize_环形道_doppler_report.py
python3 -m pytest -q tests/test_doppler_report_revision.py
git diff --check -- compute_环形道_doppler_velocity.py export_环形道_formal_motion_kml.py update_环形道_speed_metric_figures.py finalize_环形道_doppler_report.py
```

`estimate_环形道_joint_track_position.py` 在计划制定时是用户未跟踪文件，因此不把它纳入提交。`export_环形道_formal_motion_kml.py` 在计划制定时已经包含用户未提交的逻辑修改；新增注释后继续让整个文件保持未暂存，不通过整文件或交互式暂存冒险混入用户工作。

只提交本任务中原本干净且已跟踪的三个脚本：

```bash
git add -- compute_环形道_doppler_velocity.py update_环形道_speed_metric_figures.py finalize_环形道_doppler_report.py
git diff --cached --name-only
git commit -m "docs: explain ring-road diagnostic workflows"
```

预期暂存文件清单只有上述三个文件。联合估计脚本保留为带完整注释的未跟踪用户文件，KML 脚本保留为含用户逻辑修改和新增注释的已修改文件，并在交接中明确说明。即使用户在执行前改变了这两份文件的 Git 状态，也先重新核对基线并默认不提交，除非用户另行明确授权。

---

### Task 7: 历史单基站报告脚本

**Files:**

- Modify: `generate_环形道_single_base_report.py`

**Interfaces:**

- Consumes: 旧报告数据流；当前正式脚本仍复用其中的 `build_main_loop()` 和 `project_to_loop()`。
- Produces: 明确历史入口风险并解释仍被复用的中心线函数；旧报告生成行为不变。

- [ ] **Step 1: 保存 Task 7 行为指纹**

```bash
FILES='generate_环形道_single_base_report.py'
```

输出到 `/tmp/rtk-comments-task-7-before.json`。

- [ ] **Step 2: 添加历史入口警告和常用调整说明**

模块顶部必须明确写明：

```python
"""生成早期单基站环形道报告的历史脚本。

维护提示：不要用本文件生成当前最终正式报告。当前正式入口是
``generate_环形道_formal_motion_report.py``；正式流程只复用本文件的
``build_main_loop()`` 和 ``project_to_loop()``。直接运行本文件会按旧口径
重新生成其报告目录中的 Markdown、Word、CSV 和图片。
"""
```

在常量区说明旧时间窗、地图分组、阶段和输出目录均属于历史报告口径，不建议为当前正式报告修改。

- [ ] **Step 3: 注释仍在使用的中心线算法和旧报告构建链**

详细说明 `build_main_loop()` 如何按 `MAIN_LOOP_PIECES` 顺序拼接并闭环，`project_to_loop()` 如何返回投影里程和距离。其余函数按职责说明车道汇总、阶段统计、示意图、Markdown 和 DOCX 副作用；对旧车道切换逻辑明确标注“仅供历史结果复现”。

- [ ] **Step 4: 验证并提交**

```bash
diff -u /tmp/rtk-comments-task-7-before.json /tmp/rtk-comments-task-7-after.json
python3 -m py_compile generate_环形道_single_base_report.py
git diff --check -- generate_环形道_single_base_report.py
git add -- generate_环形道_single_base_report.py
git commit -m "docs: mark legacy ring-road report workflow"
```

预期：AST 无差异，语法通过，警告没有改变旧逻辑。

---

### Task 8: 最终正式报告主脚本

**Files:**

- Modify: `generate_环形道_formal_motion_report.py`
- Test: `tests/test_final_anomaly_report.py`
- Test: `tests/test_anomaly_report_integration.py`
- Test: `tests/test_doppler_report_revision.py`

**Interfaces:**

- Consumes: 核心地图/UTM/异常模块、正式时间窗、固定轨道中心线、RINEX/RTK 结果、用户 Word 模板和各类中间 CSV/图片。
- Produces: 一份可从文件内导航的正式报告生成器说明；所有表格契约、模板哈希、输出路径和统计公式保持不变。

- [ ] **Step 1: 保存 Task 8 行为指纹**

```bash
FILES='generate_环形道_formal_motion_report.py'
```

输出到 `/tmp/rtk-comments-task-8-before.json`。

- [ ] **Step 2: 建立文件顶部维护导航**

扩展现有算法索引，按以下顺序解释完整数据流：

```text
原始 LLH/基线/RINEX/模板
  -> 三车轨迹与固定中心线 UTM 匹配
  -> 异常、连续性、速度、圈次、基线和累计里程统计
  -> CSV 与 PNG 中间产物
  -> Markdown 报告
  -> 基于用户模板的 DOCX
  -> 最终工件完整性校验
```

在常量区分成“正式口径锁定项”“输入路径”“输出路径”“展示配置”。说明 `START/END`、准备段、模板路径/哈希、固定地图片段、颜色、速度档和表格列契约；明确哪些值可随数据位置调整，哪些值修改后会改变实验口径。

- [ ] **Step 3: 注释主流程和异常/连续性子流程**

为 `main()` 增加阶段列表和文件副作用说明；完善模板图片提取、多普勒产物准备、异常图、RINEX 诊断、连续性窗口、坐标段复现、样本角色和敏感性分析函数。重点解释“发现样本”和“重复验证样本”、持续/短时异常、KML 坐标段空间复现及严格布尔列校验。

- [ ] **Step 4: 注释速度、圈次、基线和累计里程子流程**

说明：

- 原始水平速度与 UTM 中心线投影速度的区别；
- 速度档使用三车共同中值识别持续越阈时刻；
- 圈次起点与累计里程零点均为正式起点；
- RTK 基线向量误差和长度误差是不同指标；
- 累计里程差描述沿线相对位置，不等同于直线基线长度；
- 跨闭环零点如何展开，中心线有效历元如何筛选；
- RMSE、P95、Max 的输入集合和单位。

- [ ] **Step 5: 注释报告渲染和工件校验**

说明 `REPORT_FRAME_CONTRACTS` 是报告表格输入契约；Markdown 表格转义、模板正文清理、图片哈希校验、DOCX 写入和最终文件存在性/列校验的失败方式。对会覆盖目标 Markdown/DOCX 的函数明确写出副作用。

- [ ] **Step 6: 验证并提交**

```bash
diff -u /tmp/rtk-comments-task-8-before.json /tmp/rtk-comments-task-8-after.json
python3 -m py_compile generate_环形道_formal_motion_report.py
python3 -m pytest -q tests/test_final_anomaly_report.py tests/test_anomaly_report_integration.py tests/test_doppler_report_revision.py
git diff --check -- generate_环形道_formal_motion_report.py
git add -- generate_环形道_formal_motion_report.py
git commit -m "docs: explain formal ring-road report pipeline"
```

预期：AST 无差异，语法和相关测试通过。

---

### Task 9: 全范围一致性审查和最终验证

**Files:**

- Verify: `src/rtk_project/*.py`
- Verify: 项目根目录 20 个 Python 脚本
- Verify: `tests/`

**Interfaces:**

- Consumes: Tasks 1–8 的全部注释结果和当前用户工作区状态。
- Produces: 36 个文件审阅清单、全量语法/测试证据和未提交用户文件说明；不产生运行报告或覆盖业务输出。

- [ ] **Step 1: 核对 36 个目标文件全部经过审阅**

```bash
find src/rtk_project -maxdepth 1 -type f -name '*.py' | sort
find . -maxdepth 1 -type f -name '*.py' | sort
```

预期：分别列出 16 个和 20 个文件。逐一确认有业务职责的文件存在模块文档字符串；短包入口可以采用简短说明。

- [ ] **Step 2: 检查注释质量和正式口径**

```bash
rg -n '常用调整区|维护提示|正式口径|历史脚本|试验' src/rtk_project *.py
rg -n 'TBD|TODO|待补充|以后再写|不再使用全部电子地图片|累计里程差.*基线长度' src/rtk_project *.py
```

第一条用于抽查维护导航是否落在相关文件；第二条不得发现临时占位注释，也不得出现把旧全部地图片或累计里程差误写成当前基线长度口径的新增说明。已有代码标记如确属原项目内容，需在交接中单独说明来源。

- [ ] **Step 3: 运行完整语法检查**

```bash
python3 -m compileall -q src
find . -maxdepth 1 -type f -name '*.py' -print0 | xargs -0 python3 -m py_compile
```

预期：两个命令退出码均为 0。

- [ ] **Step 4: 运行完整自动化测试**

```bash
python3 -m pytest -q
```

预期：全部测试通过；记录实际测试数量和耗时。如因本地数据或依赖缺失失败，保留完整错误证据并区分环境问题与代码回归。

- [ ] **Step 5: 审查 Git 差异和用户文件保护情况**

```bash
git diff --check
git status --short
git log --oneline -10
```

确认没有暂存 `.codex/`、`.workbuddy-ai/`、`.workbuddy/`、`projects/`；确认未跟踪联合估计脚本仍按用户原状态处理；确认 KML 文件在注释提交中仍包含任务开始前的用户修改。

- [ ] **Step 6: 按完成标准交接**

最终说明应包含：

- 注释覆盖的 16 个核心包文件和 20 个根目录脚本；
- “常用调整区”、函数说明、算法说明和历史入口警告的落点；
- 语法检查及 pytest 的实际结果；
- 用户原有未提交/未跟踪文件的最终状态；
- 发现但没有越权修复的代码问题（如有）。

若最终审查只需要修正注释措辞，可用一个独立提交，但必须显式排除 Task 6 中受保护的两份用户工作文件：

```bash
git add -- src/rtk_project/*.py main.py comparepos.py generate_track.py txt_to_kml.py file_picker.py solve_stations.py solve_rtk_trajectory.py solve_环形道_movingbase_full.py solve_环形道_rtk_absolute.py validate_环形道_map.py validate_环形道_baseline_map.py trial_环形道_utm_map_matching.py compare_enhanced_map_matching.py compute_环形道_doppler_velocity.py update_环形道_speed_metric_figures.py finalize_环形道_doppler_report.py generate_环形道_single_base_report.py generate_环形道_formal_motion_report.py
git diff --cached --name-only
git commit -m "docs: align RTK maintenance comments"
```

执行前必须再次检查暂存文件清单，尤其不要误纳入 `estimate_环形道_joint_track_position.py`、`export_环形道_formal_motion_kml.py` 或非目标目录。
