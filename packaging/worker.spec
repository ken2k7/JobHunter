# PyInstaller: Job Helper Worker for the Helper's laptop. Run it from the project folder:
#   uv run pyinstaller --noconfirm packaging/worker.spec
# ruff: noqa: F821 - PyInstaller gives the names Analysis, PYZ, EXE and COLLECT.
import sys

sys.path.insert(0, SPECPATH)
from parts import NOT_USED, folder, icon, of_package, python_parts, version_file

TITLE, PROGRAM = "Job Helper Worker", "JobHelperWorker"

from PyInstaller.utils.hooks import collect_data_files

code = Analysis(
    ["start_worker.py"],
    binaries=python_parts(),
    datas=[
        *folder("config", "*.toml"),  # The Gemini prices are in the file of Dad's app.
        *folder("fixtures"),  # Sample data, to try everything without an AI account.
        *of_package("jobhelper/shared/engines/prompts", "*.md"),
        *of_package("jobhelper/worker/window", "*.html", "*.css", "*.js"),
        *collect_data_files("trafilatura"),
        *collect_data_files("extruct"),
        *collect_data_files("pyRdfa"),
        *collect_data_files("mf2py"),
        *collect_data_files("jobspy"),
    ],
    hiddenimports=["jobspy", "pystray"],
    excludes=[*NOT_USED, "jobhelper.app"],
)
program = EXE(
    PYZ(code.pure),
    code.scripts,
    exclude_binaries=True,
    name=PROGRAM,
    icon=icon(PROGRAM),
    version=version_file(TITLE, PROGRAM),
    console=False,
    upx=False,  # Packed programs look suspicious to antivirus programs.
)
COLLECT(program, code.binaries, code.datas, name=PROGRAM, upx=False)
