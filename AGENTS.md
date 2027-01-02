# AGENTS.MD

## Project Overview
This repository builds **WR Reception O/U Predictor**, an NFL analytics pipeline and dashboard that ingests nflverse data daily during the NFL season, engineers WR matchup and usage features, trains scikit-learn models to predict Over/Under receptions against a line, and lets users select a Wide Receiver (WR) to inspect data and predictions.

## Package & Data Grounding Rules
- Use `nflreadpy` to load nflverse datasets (it returns Polars DataFrames inside the ingestion/adapter layer).
- Do not fabricate sportsbook lines, injury statuses, or game results. If a live reception line is missing for a WR, mark the prediction as `unpriced` or fall back to a user-supplied line in the UI.
- Keep statistical outputs framed as analytical estimates, not financial or betting advice.

## Repository Layout
- `src/wr_props/ingest/` — `nflreadpy` loaders, caching, raw snapshots.
- `src/wr_props/features/` — Leak-free rolling WR targets, snap/route proxies, QB/team pace, opponent pass-defense features.
- `src/wr_props/models/` — Time-aware splits, scikit-learn pipelines, calibration, model serialization (`joblib`).
- `src/wr_props/scheduler/` — Daily in-season ingestion & scoring runner + GitHub Actions / cron definitions.
- `src/wr_props/db/` — SQLite/DuckDB storage for games, lines, features, predictions, and graded outcomes.
- `app/` — Frontend dashboard (Streamlit default, or FastAPI + React if expanded).
- `tests/` — Unit tests for leakage prevention, schema checks, and the season schedule.

## Coding Standards & Guardrails
- **Python 3.11+**, type hints on public functions, `ruff` for formatting/linting, `pytest` for tests.
- **No data leakage:** Every rolling feature (`L3`, `L5`, `season_to_date`) MUST shift by at least 1 game (`groupby(...).shift(1)`) or filter strictly to `game_dt < target_game_dt`. Never join post-game box score stats into pre-game feature tables.
- **Idempotent ingestion:** Scheduled runs must upsert by `(season, week, game_id, player_id)` and record `run_timestamp` + source metadata so retries do not duplicate rows.
- **Deterministic artifacts:** Save trained pipelines with feature-column manifests (`feature_names.json`) and fail fast if inference columns mismatch.

## Agent Workflow
1. Start each session by reading `docs/STATUS.md`, then the current phase in `docs/PLAN_V2.md`. Read `docs/SPEC.md` and `docs/TECH_STACK.md` before editing pipelines or schemas.
2. Make small, vertical changes; run `pytest` and `ruff check .` after edits.
3. When changing feature formulas, re-run backtest evaluation and report any metric regression before merging.
4. Before ending a session that changed the repo, update `docs/STATUS.md`: current phase, next action, open issues, and a dated log entry. Record only checks that were actually run.
