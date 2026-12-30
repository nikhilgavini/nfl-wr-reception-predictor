"""Raw Parquet snapshots of every download, for audit and replay."""

from datetime import datetime
from pathlib import Path

import polars as pl


def save_snapshot(
    raw_dir: Path, dataset: str, season: int | None, data: pl.DataFrame, run_timestamp: datetime
) -> Path:
    """Save ``data`` and return its path, reusing the latest snapshot if nothing changed."""
    folder = raw_dir / dataset / ("all" if season is None else str(season))
    folder.mkdir(parents=True, exist_ok=True)
    existing = sorted(folder.glob("*.parquet"))
    if existing and pl.read_parquet(existing[-1]).equals(data):
        return existing[-1]
    path = folder / f"{run_timestamp:%Y%m%dT%H%M%S%fZ}.parquet"
    # Rename only once complete, so an interrupted run never leaves a broken snapshot.
    partial = path.with_suffix(".tmp")
    data.write_parquet(partial)
    partial.replace(path)
    return path
