"""What both programs need besides their code. Used by the two PyInstaller files."""

from __future__ import annotations

import sys
from pathlib import Path

from jobhelper import __version__
from jobhelper.worker.window.tray import draw_icon

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
WINDOWS = sys.platform == "win32"

# Big libraries that come along with others and are never used.
NOT_USED = ["tkinter", "matplotlib", "IPython", "pytest", "mypy", "setuptools", "pip", "PyQt6"]


def folder(name: str, *patterns: str) -> list[tuple[str, str]]:
    """Files of the project at the same place as in the project."""
    found = [path for pattern in patterns or ("**/*",) for path in (ROOT / name).glob(pattern)]
    files = [path for path in found if path.is_file() and "__pycache__" not in path.parts]
    if not files:
        raise SystemExit(f"Nothing was found in {name}. Was the interface built?")
    return [(str(path), path.parent.relative_to(ROOT).as_posix()) for path in files]


def of_package(name: str, *patterns: str) -> list[tuple[str, str]]:
    """Files beside the code, such as the prompts."""
    items = folder(f"src/{name}", *patterns)
    return [(path, target.removeprefix("src/")) for path, target in items]


def python_parts() -> list[tuple[str, str]]:
    """Libraries for the stable interface of Python 3.15 need this file. PyInstaller misses it."""
    if not WINDOWS or sys.version_info < (3, 15):
        return []
    base = Path(sys.base_prefix)
    found = [
        path for path in (base / "python3t.dll", base / "DLLs" / "python3t.dll") if path.is_file()
    ]
    if not found:
        raise SystemExit(f"python3t.dll was not found in {base}.")
    return [(str(found[0]), ".")]


def icon(name: str) -> str | None:
    if not WINDOWS:
        return None
    BUILD.mkdir(exist_ok=True)
    path = BUILD / f"{name}.ico"
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    draw_icon(256).save(path, sizes=[(size, size) for size in sizes])
    return str(path)


def version_file(title: str, program: str) -> str | None:
    """The details that Windows shows for the program file."""
    if not WINDOWS:
        return None
    from PyInstaller.utils.win32 import versioninfo as info

    numbers = (*(int(part) for part in __version__.split(".")), 0)
    texts = {
        "ProductName": title,
        "FileDescription": title,
        "ProductVersion": __version__,
        "FileVersion": __version__,
        "OriginalFilename": f"{program}.exe",
    }
    strings = [info.StringStruct(name, text) for name, text in texts.items()]
    details = info.VSVersionInfo(
        ffi=info.FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[
            info.StringFileInfo([info.StringTable("040904B0", strings)]),
            info.VarFileInfo([info.VarStruct("Translation", [1033, 1200])]),
        ],
    )
    BUILD.mkdir(exist_ok=True)
    path = BUILD / f"{program}-version.txt"
    path.write_text(str(details), encoding="utf-8")
    return str(path)
