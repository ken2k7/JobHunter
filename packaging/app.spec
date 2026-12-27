# PyInstaller: Job Helper for Dad's laptop. Run it from the project folder:
#   uv run pyinstaller --noconfirm packaging/app.spec
# ruff: noqa: F821 - PyInstaller gives the names Analysis, PYZ, EXE and COLLECT.
import sys

sys.path.insert(0, SPECPATH)
from parts import NOT_USED, folder, icon, of_package, version_file

TITLE, PROGRAM = "Job Helper", "JobHelper"

code = Analysis(
    ["start_app.py"],
    datas=[
        *folder("ui/dist"),
        *folder("config", "app.default.toml"),
        *folder("templates"),
        *folder("fixtures/sample_jobs"),
        *folder("fixtures/sample_person", "*.json"),
        # The chat of the sample jobs, and the changes that it makes.
        *folder("fixtures/engine", "chat.json", "verify_resume.json"),
        *of_package("jobhelper/app/db/migrations", "*.sql"),
        *of_package("jobhelper/shared/engines/prompts", "*.md"),
    ],
    # Section 4.2: Dad's program has no searching and no Codex.
    excludes=[
        *NOT_USED,
        "jobhelper.worker",
        "jobhelper.shared.engines.codex",
        "jobspy",
        "pandas",
        "numpy",
        "playwright",
    ],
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
