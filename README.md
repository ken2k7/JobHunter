# Job Helper

Job Helper finds real, open jobs, tailors a resume to each one and keeps track of
applications. It is a private family project made of two Windows programs:

| Program | Runs on | Purpose |
|---|---|---|
| `jobhelper` | Dad's laptop | Interface, database, Word and Excel files, chat |
| `jobhelper-worker` | Helper's laptop | Researches jobs and returns results |

The two laptops exchange files through a private synced folder. There is no server.

- [Everything on Dad's laptop](docs/setup-one-laptop.md): one installer, no shared folder
- [Setup for the Helper](docs/setup-helper.md): the shared folder, the AI account and the worker
- [Setup on Dad's laptop](docs/setup-dad.md): Windows 10 and Windows 11
- [If something does not work](docs/troubleshooting.md)
- [SPEC.md](SPEC.md) is the source of truth for the whole build.
  [docs/decisions.md](docs/decisions.md) lists the changes from it.

## Status

Everything in SPEC.md Section 22 up to step 40 is built and tested with fictional sample data. The
live tests with real accounts (Section 23) come next, and then version 1.0.0.

## Try it with sample data

This needs [uv](https://docs.astral.sh/uv/) and Node.js 22, but no account and no internet later on:

```bash
uv sync --all-extras
npm --prefix ui ci
npm --prefix ui run build
```

| Command | What it shows |
|---|---|
| `uv run jobhelper --look-around` | Eight finished sample jobs |
| `uv run jobhelper --mode standalone --engine mock` | The whole way, from the setup to a search |
| `uv run jobhelper-worker` | The window of the worker |
| `uv run jobhelper doctor` | What is set up, and how to fix what is missing |

## Checks

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest
npm --prefix ui run lint && npm --prefix ui run typecheck && npm --prefix ui run test
```

GitHub Actions runs them on Windows for every push. The *Installers* workflow builds both installers,
then installs, uses and removes them.

## Private data

This repository is public. Never commit a real resume, contact details, keys or results.
Development uses the fictional person in `fixtures/sample_person` only.
