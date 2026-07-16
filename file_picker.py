from pathlib import Path
from typing import Optional, Sequence, Tuple
import subprocess


def first_existing_path(*candidates: str) -> str:
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    return ""


def pick_existing_file(title: str, candidates: Sequence[str]) -> str:
    default_path = first_existing_path(*candidates)
    selected = _pick_open_path(title, default_path)
    if selected:
        return selected
    if default_path:
        return default_path
    raise RuntimeError(f"No file selected for: {title}")


def pick_save_file(title: str, default_path: str) -> str:
    selected = _pick_save_path(title, default_path)
    return selected or default_path


def _pick_open_path(title: str, default_path: str) -> Optional[str]:
    selected = _pick_open_path_osascript(title, default_path)
    if selected:
        return selected
    return _pick_open_path_tk(title, default_path)


def _pick_save_path(title: str, default_path: str) -> Optional[str]:
    selected = _pick_save_path_osascript(title, default_path)
    if selected:
        return selected
    return _pick_save_path_tk(title, default_path)


def _pick_open_path_osascript(title: str, default_path: str) -> Optional[str]:
    initialdir, _ = _split_initial(default_path)
    default_dir = initialdir if Path(initialdir).exists() else str(Path.cwd())
    lines = [
        f"set _picked to choose file with prompt {_as_applescript_string(title)} "
        f"default location POSIX file {_as_applescript_string(_with_trailing_slash(default_dir))}",
        "POSIX path of _picked",
    ]
    return _run_osascript(lines)


def _pick_save_path_osascript(title: str, default_path: str) -> Optional[str]:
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
    path = Path(path_text) if path_text else Path.cwd()
    if path.is_dir():
        return str(path), ""
    return str(path.parent), path.name


def _with_trailing_slash(path_text: str) -> str:
    return path_text if path_text.endswith("/") else f"{path_text}/"


def _as_applescript_string(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'
