# Decisions and checks

Changes from SPEC.md and results of the checks listed in its Section 26. Newest last.

## 2026-12-24: tool versions

| Item | Used | Reason |
|---|---|---|
| Python | 3.15 (`>=3.12,<3.16`) | Newest version that every dependency supports. `pythonnet` and PyInstaller both stop before 3.16 |
| tenacity | 9.1.4, not 9.2.1 | `google-genai` 3.12.0 requires a version below 9.2 |
| TypeScript | 5.9, not 7.1 | `typescript-eslint` 8.77 needs a version below 6.1 and `openapi-typescript` 7.13 needs 5.x |

Every other library in Section 5.2 resolved to the listed version.

## 2026-12-24: development computer

Section 3 expects Windows 11. This part of the build was done on macOS. Windows-only
behaviour is kept behind small functions, and is untested until the Windows checks run in
GitHub Actions or on a Windows laptop.
