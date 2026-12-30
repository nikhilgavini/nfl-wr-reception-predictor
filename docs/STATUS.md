# Project Status

_Last updated: 2026-12-30. Update at the end of every session that changes the repo. Keep the top sections current; add new log entries at the top of the log._

## Now
- **Current phase:** 0, Scaffold (not started)
- **Next action:** create `pyproject.toml`, the `src/wr_props/` packages and the `wr-props` CLI stub, and fill in the empty `.gitignore`

## Phases
See [PLAN.md](PLAN.md) for scope and completion criteria.

- [ ] 0. Scaffold
- [ ] 1. Ingest + DB
- [ ] 2. Features
- [ ] 3. Models
- [ ] 4. Score + schedule
- [ ] 5. Dashboard
- [ ] 6. Hardening

## Open questions and known issues
- `AGENTS.md` describes the scheduler as "Thursday–Sunday" in the repository layout, but the rest of the docs say Thursday-Monday. The plan follows Thursday-Monday.
- `nflreadpy` column names, season coverage and zero-stat WR games still need checking against real data (Phase 1).

## Session log

### 2026-12-30: Planning
- Added `docs/PLAN.md` and `docs/STATUS.md`; linked both from the `AGENTS.md` workflow.
- Decided: synthetic threshold grid for training lines, manual + CSV live lines, local runtime for v1.
- Checks: none to run; no application code exists yet.
