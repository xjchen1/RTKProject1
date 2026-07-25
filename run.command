#!/bin/zsh

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

print_header() {
  echo "=============================================="
  echo " RTK Project Launcher"
  echo " 当前目录: $SCRIPT_DIR"
  echo "=============================================="
  echo
}

check_python() {
  if ! command -v python3 >/dev/null 2>&1; then
    echo "未检测到 python3，请先安装 Python 3.9 或更高版本。"
    exit 1
  fi
}

check_engine() {
  if [ ! -f "$SCRIPT_DIR/rnx2rtkp" ]; then
    echo "未找到 rnx2rtkp，可执行文件应位于项目根目录。"
    exit 1
  fi
}

pause_and_exit() {
  echo
  read "unused?按回车键退出..."
  exit 0
}

run_solve() {
  echo "开始执行解算..."
  python3 main.py
  echo
  echo "解算完成。默认输出基线结果位于 outputs/results/nav_analysis_report.dat。"
}

run_validate() {
  echo "开始执行结果对比..."
  python3 comparepos.py
  echo
  echo "对比完成。图表和摘要位于 outputs/figures/ 与 outputs/reports/。"
}

run_track() {
  echo "开始生成前后车轨迹..."
  python3 generate_track.py
  echo
  echo "轨迹生成完成。默认输出目录位于 data/tracks/generated/。"
}

run_both() {
  run_solve
  echo
  run_validate
}

show_menu() {
  echo "请选择操作："
  echo "1. 执行解算"
  echo "2. 执行结果对比"
  echo "3. 先解算再对比"
  echo "4. 生成前后车轨迹"
  echo "5. 退出"
  echo
  read "choice?输入序号并按回车: "
}

check_python
check_engine
print_header
show_menu

case "$choice" in
  1)
    run_solve
    ;;
  2)
    run_validate
    ;;
  3)
    run_both
    ;;
  4)
    run_track
    ;;
  5)
    echo "已退出。"
    ;;
  *)
    echo "无效输入：$choice"
    ;;
esac

pause_and_exit
