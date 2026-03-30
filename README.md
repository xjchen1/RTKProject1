# RTK Project

RTK Project is a small moving-baseline GNSS processing toolkit built around `rnx2rtkp`. It packages solution generation, report rendering, and reference comparison into a single CLI.

## Features

- Run moving-baseline solutions from rover/base/nav files
- Generate baseline stability reports from existing solution files
- Compare solution output against a reference `.pos` file
- Write structured outputs to `outputs/results`, `outputs/figures`, `outputs/logs`, and `outputs/reports`
- Configure runtime behavior with a JSON config file

## Requirements

- Python 3.9+
- `rnx2rtkp` binary available in the project directory or configured in `rtk_config.json`
- Python dependencies:
  - `pandas`
  - `numpy`
  - `matplotlib`

## Installation

Install in editable mode from the project root:

```bash
python3 -m pip install -e .
```

After installation, the CLI is available as:

```bash
rtk-project --help
```

If you do not want to install it yet, you can still run it with:

```bash
PYTHONPATH=src python3 -m rtk_project --help
```

## Quick Start

Run a moving-baseline solution:

```bash
rtk-project --config rtk_config.json solve \
  --rover SEPT2550.25O \
  --base base2550.25O \
  --nav base2550.25P
```

Generate a report from an existing solution file:

```bash
rtk-project --config rtk_config.json report \
  --input outputs/results/nav_analysis_report.dat
```

Compare the generated result against a reference `.pos` file:

```bash
rtk-project --config rtk_config.json validate \
  --result outputs/results/nav_analysis_report.dat \
  --ref SEPT2550.pos
```

Write a fresh default config file:

```bash
rtk-project init-config --output rtk_config.json
```

## Legacy Entrypoints

The original script names are still available:

```bash
python3 main.py
python3 comparepos.py
```

They now call the packaged CLI internally and use the standard output layout.

## Project Layout

```text
.
├── src/rtk_project/
│   ├── cli.py
│   ├── config.py
│   ├── io_utils.py
│   ├── logging_utils.py
│   ├── report.py
│   ├── solver.py
│   └── validation.py
├── tests/
├── outputs/
│   ├── figures/
│   ├── logs/
│   ├── reports/
│   └── results/
├── pyproject.toml
├── rtk_config.json
├── main.py
└── comparepos.py
```

## Output Files

Typical outputs include:

- `outputs/results/nav_analysis_report.dat`
- `outputs/figures/dynamic_analytics_report.png`
- `outputs/figures/advanced_precision_analytics.png`
- `outputs/logs/rtk_tool.log`
- `outputs/logs/solver_runtime.log`
- `outputs/reports/solve_summary.json`
- `outputs/reports/validation_summary.json`

These files are runtime artifacts and are ignored by the repository rules in `.gitignore`.

## Configuration

The default runtime configuration lives in `rtk_config.json`. Example:

```json
{
  "engine_bin": "./rnx2rtkp",
  "solver": {
    "pos_mode": "movingbase",
    "frequency": "l1+l2",
    "solution_type": "forward",
    "elevation_mask": "15",
    "dynamics": "off",
    "navsys": "63",
    "ambiguity_resolution": "fix-and-hold",
    "ratio_threshold": "3.0",
    "glonass_ar": "on",
    "bds_ar": "on"
  },
  "outputs": {
    "root": "outputs",
    "results_dir": "results",
    "reports_dir": "reports",
    "figures_dir": "figures",
    "logs_dir": "logs"
  },
  "plot": {
    "show": false,
    "style": "ggplot"
  }
}
```

## Testing

Run the test suite with:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## Repository Hygiene

- `.gitignore` excludes virtual environments, IDE files, generated figures, logs, and runtime outputs.
- Raw GNSS sample files can stay in the project root for local runs, but generated files should go under `outputs/`.
- The project is licensed under the MIT License. See `LICENSE`.

## Notes

- Temporary sanitized RINEX files are created in a temporary working directory and cleaned automatically.
- Solver success is validated using both the process exit code and the generated output file.
- Non-interactive environments are supported because plots are saved to disk even when `plot.show` is `false`.
