"""Fixtures shared by the scheduler and dashboard tests."""

from pathlib import Path

import numpy as np
import polars as pl
import pytest

from test_ingest import FakeNflverse
from wr_props.features.pipeline import run_features
from wr_props.ingest.pipeline import run_ingest


class StubModel:
    """P(over) = 0.9 at a line of 0.5, falling by 0.1 for each catch."""

    metadata = {"model": "stub", "trained_at": "2024-08-01T00:00:00Z", "target_season": 2024}

    def predict(self, rows: pl.DataFrame) -> np.ndarray:
        return np.asarray(0.95 - rows["line"].to_numpy() / 10)


@pytest.fixture
def source(monkeypatch: pytest.MonkeyPatch) -> FakeNflverse:
    monkeypatch.setattr("wr_props.models.scoring.load_model", lambda _: StubModel())
    return FakeNflverse()


@pytest.fixture
def data(source: FakeNflverse, tmp_path: Path) -> Path:
    """A database with features for star and blank, who both play in FUTURE."""
    run_ingest([2024], tmp_path, source)
    run_features(tmp_path)
    return tmp_path
