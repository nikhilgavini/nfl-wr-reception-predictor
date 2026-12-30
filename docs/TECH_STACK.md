# TECH_STACK.MD

## Core Stack
- **Language:** Python 3.11+
- **Package / Env Manager:** `uv` (or `venv` + `pyproject.toml`)
- **NFL Data Ingestion:** `nflreadpy` (Polars-backed nflverse loader)
- **Data Manipulation:** `polars` (at ingestion boundary); you can use `pandas` if we need compatibility with scikit-learn only at model training
- **ML & Evaluation:** `scikit-learn` (`Pipeline`, `ColumnTransformer`, `LogisticRegression`, `HistGradientBoostingClassifier`, `CalibratedClassifierCV`, `metrics`)
- **Storage:** `duckdb` (recommended for analytical queries & Parquet/SQLite interoperability) or `sqlite3` for lightweight local state
- **Model Artifacts:** `joblib` + JSON metadata sidecars

## Frontend Options
- **Recommended v1 (Fastest):** **Streamlit** + `plotly` (or `altair`) — keeps WR selection, line overrides, and game-log charts in one Python codebase.
- **Upgrade Path (v2):** **FastAPI** backend serving scored WR payloads + **React / Vite / Tailwind** frontend if you want custom layouts, URL routing, or multi-user auth.

## Scheduling & Automation (Thu–Mon)
- **Local / Self-Hosted:** `cron` or `systemd` timer invoking a CLI command (`wr-props run --window thu-mon`).
- **Cloud / CI:** GitHub Actions scheduled workflow with cron expressions covering Thursday–Monday UTC windows, writing updated DuckDB/Parquet artifacts or committing snapshots.

## Quality & Tooling
- **Linting & Formatting:** `ruff`
- **Type Checking:** `mypy` (or `pyright`)
- **Testing:** `pytest`