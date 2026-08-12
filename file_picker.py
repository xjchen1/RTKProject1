"""跨环境的打开/保存文件选择辅助。

优先使用 macOS ``osascript``，失败或取消后再尝试 Tk。若两个界面均不可用，
打开操作回退到首个存在的候选；保存操作回退到调用方给出的默认路径。
"""

from pathlib import Path
from typing import Optional, Sequence, Tuple
import subprocess


def first_existing_path(*candidates: str) -> str:
    """返回首个存在的非空候选路径；全部不存在时返回空字符串。"""
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    return ""


def pick_existing_file(title: str, candidates: Sequence[str]) -> str:
    """选择已有文件；取消后使用默认候选，无候选则抛出 RuntimeError。"""
    default_path = first_existing_path(*candidates)
    selected = _pick_open_path(title, default_path)
    if selected:
        return selected
    if default_path:
        return default_path
    raise RuntimeError(f"No file selected for: {title}")


def pick_save_file(title: str, default_path: str) -> str:
    """选择保存路径；取消或无图形环境时返回默认路径。"""
    selected = _pick_save_path(title, default_path)
    return selected or default_path


def _pick_open_path(title: str, default_path: str) -> Optional[str]:
    """按 AppleScript、Tk 顺序尝试打开文件对话框。"""
    selected = _pick_open_path_osascript(title, default_path)
    if selected:
        return selected
    return _pick_open_path_tk(title, default_path)


def _pick_save_path(title: str, default_path: str) -> Optional[str]:
    """按 AppleScript、Tk 顺序尝试保存文件对话框。"""
    selected = _pick_save_path_osascript(title, default_path)
    if selected:
        return selected
    return _pick_save_path_tk(title, default_path)


def _pick_open_path_osascript(title: str, default_path: str) -> Optional[str]:
    """使用 macOS choose file，并把默认位置限制为存在的目录。"""
    initialdir, _ = _split_initial(default_path)
    default_dir = initialdir if Path(initialdir).exists() else str(Path.cwd())
    lines = [
        f"set _picked to choose file with prompt {_as_applescript_string(title)} "
        f"default location POSIX file {_as_applescript_string(_with_trailing_slash(default_dir))}",
        "POSIX path of _picked",
    ]
    return _run_osascript(lines)


def _pick_save_path_osascript(title: str, default_path: str) -> Optional[str]:
    """使用 macOS choose file name 设置默认目录和文件名。"""
    initialdir, initialfile = _split_initial(default_path)
    default_dir = initialdir if Path(initialdir).exists() else str(Path.cwd())
    default_name = initialfile or "output"
    lines = [
        f"set _picked to choose file name with prompt {_as_applescript_string(title)} "
        f"default location POSIX file {_as_applescript_string(_with_trailing_slash(default_dir))} "
        f"default name {_as_applescript_string(default_name)}",
        "POSIX path of _picked",
    ]
    return _run_osascript(lines)


def _run_osascript(lines: Sequence[str]) -> Optional[str]:
    """执行多行 AppleScript；命令缺失、取消或失败均返回 None。"""
    command = ["osascript"]
    for line in lines:
        command.extend(["-e", line])
    try:
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError:
        return None
    if completed.returncode != 0:
        return None
    selected = completed.stdout.strip()
    return selected or None


def _pick_open_path_tk(title: str, default_path: str) -> Optional[str]:
    """用 Tk 打开文件窗口；无显示环境或取消时返回 None。"""
    try:
        from tkinter import TclError, Tk, filedialog  # type: ignore

        root = Tk()
        root.withdraw()
        root.update()
        initialdir, initialfile = _split_initial(default_path)
        selected = filedialog.askopenfilename(
            title=title,
            initialdir=initialdir,
            initialfile=initialfile,
        )
        root.destroy()
        return selected or None
    except (Exception, BaseException):
        return None


def _pick_save_path_tk(title: str, default_path: str) -> Optional[str]:
    """用 Tk 打开保存窗口，并从默认路径继承扩展名。"""
    try:
        from tkinter import TclError, Tk, filedialog  # type: ignore

        root = Tk()
        root.withdraw()
        root.update()
        initialdir, initialfile = _split_initial(default_path)
        selected = filedialog.asksaveasfilename(
            title=title,
            initialdir=initialdir,
            initialfile=initialfile,
            defaultextension=Path(default_path).suffix or "",
        )
        root.destroy()
        return selected or None
    except (Exception, BaseException):
        return None


def _split_initial(path_text: str) -> Tuple[str, str]:
    """把默认路径拆成初始目录和文件名。"""
    path = Path(path_text) if path_text else Path.cwd()
    if path.is_dir():
        return str(path), ""
    return str(path.parent), path.name


def _with_trailing_slash(path_text: str) -> str:
    """确保目录文本带末尾斜杠，供 AppleScript 转 POSIX file。"""
    return path_text if path_text.endswith("/") else f"{path_text}/"


def _as_applescript_string(text: str) -> str:
    """转义反斜杠和双引号，生成 AppleScript 字符串字面量。"""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'
