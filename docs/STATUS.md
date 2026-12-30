# Project Status

_Last updated: 2026-12-30. Update at the end of every session that changes the repo. Keep the top sections current; add new log entries at the top of the log._

## Now
- **Current phase:** 1, Ingest + DB (not started)
- **Next action:** check real `nflreadpy` columns and season coverage (see "To verify in Phase 1" in PLAN.md), then build the loaders and DuckDB schema

## Phases
See [PLAN.md](PLAN.md) for scope and completion criteria.

- [x] 0. Scaffold
- [ ] 1. Ingest + DB
- [ ] 2. Features
- [ ] 3. Models
- [ ] 4. Score + schedule
- [ ] 5. Dashboard
- [ ] 6. Hardening

## Open questions and known issues
- `nflreadpy` column names, season coverage and zero-stat WR games still need checking against real data (Phase 1).
- On the dev PC, Norton scans HTTPS and Anaconda sets `SSL_CERT_FILE` to a bundle without Norton's root, so `uv` downloads fail unless that variable is unset and `--system-certs` is passed. `nflreadpy` downloads may hit the same problem; not tested yet. Run this in PowerShell before any `uv` command that downloads (add `--system-certs` to `uv add` and `uv lock` too):

  ```powershell
  Remove-Item Env:SSL_CERT_FILE, Env:SSL_CERT_DIR -ErrorAction SilentlyContinue
  uv sync --system-certs
  ```

## Session log

### 2026-12-30: Phase 0, Scaffold
- Added `pyproject.toml`, `uv.lock`, `.python-version` (3.12), `.gitignore`, the `src/wr_props/` packages and CLI tests.
- `wr-props ingest` and `wr-props run` are stubs that exit 1, so a scheduled job cannot mistake them for success.
- `app/` is not created yet; it arrives in Phase 5.
- Checks: `uv sync --locked` into a new environment, `wr-props --help`, `pytest` (3 passed), `ruff check .`, `ruff format --check .` and `mypy` all pass on Python 3.12. Python 3.11 was not tested.

### 2026-12-30: Planning
- Added `docs/PLAN.md` and `docs/STATUS.md`; linked both from the `AGENTS.md` workflow.
- Decided: synthetic threshold grid for training lines, manual + CSV live lines, local runtime for v1.
- Moved `SPEC.md` and `TECH_STACK.md` into `docs/` and fixed their links in `PLAN.md`.
- Rewrote `README.md` for human readers.
- Checks: relative links in `README.md` and `PLAN.md` resolve. No application code exists yet, so no tests were run.
