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
- `nflreadpy` column names, season coverage and zero-stat WR games still need checking against real data (Phase 1).

## Session log

### 2026-12-30: Planning
- Added `docs/PLAN.md` and `docs/STATUS.md`; linked both from the `AGENTS.md` workflow.
- Decided: synthetic threshold grid for training lines, manual + CSV live lines, local runtime for v1.
- Moved `SPEC.md` and `TECH_STACK.md` into `docs/` and fixed their links in `PLAN.md`.
- Rewrote `README.md` for human readers.
- Checks: relative links in `README.md` and `PLAN.md` resolve. No application code exists yet, so no tests were run.
