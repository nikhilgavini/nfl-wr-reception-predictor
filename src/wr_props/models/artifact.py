"""Save and load a trained model together with its column manifest and metadata.

Each model has its own folder in ``versions``, and ``current.json`` names the one in use::

    models/current.json                  {"current": "20270102T...Z", "previous": "20261231T...Z"}
    models/versions/20270102T...Z/       model.joblib, feature_names.json, metadata.json, ...

To go back to the previous model, swap the two names. v1 kept its files directly in ``models``,
which still works as long as there is no ``current.json``.
"""

import json
import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import polars as pl

from wr_props.db.store import utc_now
from wr_props.models.estimators import Fitted, predict_over
from wr_props.models.grid import MODEL_COLUMNS, add_line_features

MODEL_FILE = "model.joblib"
MANIFEST_FILE = "feature_names.json"
METADATA_FILE = "metadata.json"
POINTER_FILE = "current.json"
VERSIONS_DIR = "versions"


class ColumnMismatchError(ValueError):
    """The columns given to a model differ from the ones it was trained on."""


@dataclass(frozen=True)
class TrainedModel:
    """A calibrated model that refuses rows without its exact training columns."""

    estimator: Fitted
    columns: tuple[str, ...]
    metadata: dict[str, Any]

    def predict(self, rows: pl.DataFrame) -> np.ndarray:
        """Return P(over) for rows of the ``features`` table that also have a ``line``."""
        if "line" not in rows.columns:
            raise ColumnMismatchError("rows have no line, so they cannot be priced")
        # Check first: a missing average would otherwise fail inside the line features.
        derived = {"line_gap", "line_log_ratio"}
        missing = [c for c in self.columns if c not in rows.columns and c not in derived]
        if missing:
            raise ColumnMismatchError(f"rows lack model columns: {', '.join(missing)}")
        if rows["line"].null_count():
            raise ValueError("some rows have no line; leave them out as unpriced")
        return predict_over(self.estimator, add_line_features(rows), self.columns)


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def save_model(
    model: TrainedModel, directory: Path, reports: Mapping[str, str] | None = None
) -> Path:
    """Save the model and its ``reports`` in a new folder, then switch to it in one step.

    A crash leaves the old model in use. Only the model it replaces is kept. Returns the folder.
    """
    versions = directory / VERSIONS_DIR
    name = f"{utc_now():%Y%m%dT%H%M%S%fZ}"
    folder = versions / name
    folder.mkdir(parents=True)
    # Columns travel inside the file as well, so a manifest from another model is caught.
    joblib.dump({"estimator": model.estimator, "columns": model.columns}, folder / MODEL_FILE)
    _write(folder / MANIFEST_FILE, json.dumps(list(model.columns), indent=2) + "\n")
    _write(folder / METADATA_FILE, json.dumps(model.metadata, indent=2) + "\n")
    for filename, text in (reports or {}).items():
        _write(folder / filename, text)

    previous = _current_version(directory)
    temporary = directory / f"{POINTER_FILE}.tmp"
    _write(temporary, json.dumps({"current": name, "previous": previous}, indent=2) + "\n")
    os.replace(temporary, directory / POINTER_FILE)
    for old in versions.iterdir():
        if old.name not in (name, previous):
            shutil.rmtree(old, ignore_errors=True)
    return folder


def _current_version(directory: Path) -> str | None:
    """Return the name of the version in use, or None if there is no pointer file."""
    try:
        pointer = json.loads((directory / POINTER_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    return str(pointer["current"])


def model_folder(directory: Path) -> Path:
    """Return the folder of the model in use, or raise ``FileNotFoundError`` without one."""
    version = _current_version(directory)
    folder = directory if version is None else directory / VERSIONS_DIR / version
    if not (folder / MODEL_FILE).exists():
        raise FileNotFoundError(f"no trained model in {folder}; run `wr-props train`")
    return folder


def load_model(directory: Path) -> TrainedModel:
    """Load the model in use. Only load files you made: joblib files can run code.

    Raises ``ColumnMismatchError`` if the model, its manifest and this code disagree.
    """
    folder = model_folder(directory)
    saved = joblib.load(folder / MODEL_FILE)
    manifest = tuple(json.loads((folder / MANIFEST_FILE).read_text(encoding="utf-8")))
    metadata = json.loads((folder / METADATA_FILE).read_text(encoding="utf-8"))
    if manifest != tuple(saved["columns"]):
        raise ColumnMismatchError(f"{MANIFEST_FILE} does not belong to {MODEL_FILE}")
    if manifest != MODEL_COLUMNS:
        changed = sorted(set(manifest) ^ set(MODEL_COLUMNS)) or ["column order"]
        raise ColumnMismatchError(
            f"the model was trained on other columns ({', '.join(changed)}); run `wr-props train`"
        )
    return TrainedModel(saved["estimator"], manifest, metadata)
