# RTKProject1

这是一个基于 RTKLIB `rnx2rtkp` 的移动基线 GNSS 处理项目，主要用于处理主站、从站观测数据，生成 moving-base/RTK 解算结果、轨迹、基线图、电子地图匹配验证和实验报告素材。

这个 GitHub 仓库放代码、配置、测试、环形道电子地图和 macOS ARM64 版本的 `rnx2rtkp`。原始观测数据和运行输出不放进仓库，另一台电脑需要把数据单独拷贝到约定目录后再运行。

## 项目在做什么

- 调用 `rnx2rtkp` 解算 rover/base/nav 观测文件。
- 支持 moving-base 基线解算、基站/移动站轨迹解算、RTK 绝对轨迹融合。
- 生成 `.dat`、`.pos`、`.kml`、`.png`、`.csv`、`.json`、`.docx/.md` 等结果。
- 支持环形道实验数据的专项处理、电子地图匹配验证和报告生成。
- 提供 Python 包入口 `rtk-project`，同时保留若干旧脚本入口，方便直接运行。

## 代码结构

```text
.
├── src/rtk_project/          # 核心 Python 包
│   ├── cli.py                # 命令行入口
│   ├── config.py             # 配置加载与默认配置
│   ├── solver.py             # rnx2rtkp 调用封装
│   ├── report.py             # 解算结果统计与图表
│   ├── validation.py         # 结果与参考文件对比
│   ├── trajectory.py         # 前后车轨迹生成
│   ├── map_validation.py     # 电子地图匹配验证
│   └── kml_export.py         # KML 导出
├── tests/                    # 自动化测试
├── main.py                   # 兼容旧入口：解算
├── comparepos.py             # 兼容旧入口：结果对比
├── generate_track.py         # 轨迹生成入口
├── solve_stations.py         # 分别解算主站/从站轨迹
├── solve_rtk_trajectory.py   # RTK 绝对轨迹融合
├── solve_环形道_*.py          # 环形道专项解算
├── validate_环形道_*.py       # 环形道专项验证
├── rtk_config.json           # 默认配置
└── pyproject.toml            # Python 包配置
```

## 仓库已包含的内容

- 代码、配置、测试和交接说明。
- `data/环形道/环形道电子地图/`：环形道电子地图线段数据。
- `rnx2rtkp`：macOS ARM64 版本的 RTKLIB 解算程序。

## 不随仓库上传的内容

以下内容不在 GitHub 仓库里，需要在目标电脑上另行准备：

- `data/rinex/`：常规 RINEX、NMEA、参考 `.pos` 等实验数据。
- `data/tracks/`：原始轨迹文本或 KML。
- `data/环形道/` 下除 `环形道电子地图/` 以外的原始观测、导航和日志数据。
- `outputs/`：运行后生成的结果、图表、日志、汇总文件。
- `result/`：旧版报告输出目录。
- `.venv/`：本地 Python 虚拟环境。
- `_cleanup_review_*/`：本地待删除归档目录。

## 目标电脑快速启动

1. 克隆代码：

```bash
git clone https://github.com/xjchen1/RTKProject1.git
cd RTKProject1
```

2. 创建 Python 环境：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -U pip
python -m pip install -e .
```

3. 准备 `rnx2rtkp`：

```bash
# 仓库已包含 macOS ARM64 版本。首次使用时确认可执行权限：
chmod +x ./rnx2rtkp

# 如果目标电脑不是 macOS ARM64，通常需要替换为对应平台版本。
# 如果 rnx2rtkp 在其他位置，编辑 rtk_config.json：
# "engine_bin": "/path/to/rnx2rtkp"
```

4. 放置数据：

推荐保持下面的目录结构。目录不存在时手动创建即可。

```text
data/
├── rinex/        # 常规 RINEX/NMEA/参考 pos 文件
├── tracks/       # 原始轨迹文本或 KML
└── 环形道/        # 环形道实验原始数据；电子地图目录已随仓库提供
    └── 环形道电子地图/
```

常规测试数据示例路径：

```text
data/rinex/rover.17O
data/rinex/rover.17P
data/rinex/base.17O
data/rinex/base.17P
data/rinex/SEPT2550.25O
data/rinex/SEPT2550.25P
data/rinex/SEPT2550.pos
```

环形道专项脚本默认会读取：

```text
data/环形道/
outputs/环形道/
```

其中 `outputs/环形道/` 是运行后自动生成或由脚本写入的结果目录。

## 常用命令

查看主命令：

```bash
rtk-project --help
```

不安装包时也可以这样运行：

```bash
PYTHONPATH=src python3 -m rtk_project --help
```

执行 moving-base 解算：

```bash
rtk-project --config rtk_config.json solve \
  --rover data/rinex/SEPT2550.25O \
  --base data/rinex/base2550.25O \
  --nav data/rinex/base2550.25P
```

从已有结果生成图表：

```bash
rtk-project --config rtk_config.json report \
  --input outputs/results/nav_analysis_report.dat
```

结果对比：

```bash
rtk-project --config rtk_config.json validate \
  --result outputs/results/nav_analysis_report.dat \
  --ref data/rinex/SEPT2550.pos
```

分别解算主站和从站轨迹：

```bash
python3 solve_stations.py \
  --rover-obs data/rinex/rover.17O \
  --rover-nav data/rinex/rover.17P \
  --base-obs data/rinex/base.17O \
  --base-nav data/rinex/base.17P \
  --pos-mode kinematic
```

生成前后车轨迹：

```bash
python3 generate_track.py
```

或使用非交互命令：

```bash
PYTHONPATH=src python3 -m rtk_project --config rtk_config.json make-track \
  --input data/tracks/mapdata_track2.txt \
  --output data/tracks/generated/mapdata_track2_behind_200m.txt \
  --baseline 200 \
  --relation behind \
  --loop-mode auto
```

## 输出目录

默认输出统一写到 `outputs/`：

```text
outputs/
├── results/      # .dat/.pos/.kml 等解算结果
├── figures/      # 图表
├── logs/         # 运行日志和 solver 配置
└── reports/      # csv/json/docx/md 汇总报告
```

这些文件都可以重新生成，不建议提交到 Git。

## 环形道专项流程

环形道相关脚本保留在项目根目录，常用顺序是：

```bash
python3 solve_环形道_movingbase_full.py
python3 solve_环形道_rtk_absolute.py
python3 validate_环形道_map.py
python3 validate_环形道_baseline_map.py
python3 generate_环形道_single_base_report.py
```

这些脚本默认使用 `data/环形道/` 作为输入，使用 `outputs/环形道/` 作为输出。如果目标电脑的数据路径不同，优先通过脚本参数覆盖，或在脚本开头的默认路径常量里调整。

## 测试

安装测试工具后运行：

```bash
python -m pip install pytest
python -m pytest
```

如果只想做语法检查：

```bash
python3 -m compileall src *.py
```

## 交接注意事项

- 这个仓库不包含实验数据；代码跑不起来时先检查 `data/` 路径是否和 README 约定一致。
- `rnx2rtkp` 必须能执行，且 `rtk_config.json` 的 `engine_bin` 要指向正确位置；非 macOS ARM64 电脑需要替换对应平台版本。
- 默认输出目录是 `outputs/`，不用提前提交或手工创建，脚本会按需生成。
- 如果换 Windows 或 Intel Mac，原来的 `rnx2rtkp` 可执行文件可能不能用，需要换成对应平台版本。
