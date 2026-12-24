# Job Helper

Job Helper finds real, open jobs, tailors a resume to each one and keeps track of
applications. It is a private family project made of two Windows programs:

| Program | Runs on | Purpose |
|---|---|---|
| `jobhelper` | Dad's laptop | Interface, database, Word and Excel files, chat |
| `jobhelper-worker` | Helper's laptop | Researches jobs and returns results |

The two laptops exchange files through a private synced folder. There is no server.

- [SPEC.md](SPEC.md) is the source of truth for the whole build.

## Status

Under construction, following SPEC.md Section 22. Everything runs on a mock AI engine
with fictional sample data until the final stage.

## Private data

This repository must stay private. Never commit a real resume, contact details, keys or
results. Development uses the fictional person in `fixtures/sample_person` only.
