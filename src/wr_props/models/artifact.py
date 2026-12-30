"""Save and load a trained model together with its column manifest and metadata."""

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import polars as pl
from sklearn.calibration import CalibratedClassifierCV

from wr_props.models.estimators import predict_over
from wr_props.models.grid import MODEL_COLUMNS, add_line_features

MODEL_FILE = "model.joblib"
MANIFEST_FILE = "feature_names.json"
METADATA_FILE = "metadata.json"


class ColumnMismatchError(ValueError):
    """The columns given to a model differ from the ones it was trained on."""


@dataclass(frozen=True)
class TrainedModel:
    """A calibrated model that refuses rows without its exact training columns."""

    estimator: CalibratedClassifierCV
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


def save_model(model: TrainedModel, directory: Path) -> None:
    """Write the model, manifest and metadata. A crash never leaves a half-written model."""
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / f"{MODEL_FILE}.tmp"
    # Columns travel inside the file as well, so a manifest from another model is caught.
    joblib.dump({"estimator": model.estimator, "columns": model.columns}, temporary)
    _write(directory / MANIFEST_FILE, json.dumps(list(model.columns), indent=2) + "\n")
    _write(directory / METADATA_FILE, json.dumps(model.metadata, indent=2) + "\n")
    os.replace(temporary, directory / MODEL_FILE)


def load_model(directory: Path) -> TrainedModel:
    """Load a saved model. Only load files you made: joblib files can run code.

    Raises ``ColumnMismatchError`` if the model, its manifest and this code disagree.
    """
    saved = joblib.load(directory / MODEL_FILE)
    manifest = tuple(json.loads((directory / MANIFEST_FILE).read_text(encoding="utf-8")))
    metadata = json.loads((directory / METADATA_FILE).read_text(encoding="utf-8"))
    if manifest != tuple(saved["columns"]):
        raise ColumnMismatchError(f"{MANIFEST_FILE} does not belong to {MODEL_FILE}")
    if manifest != MODEL_COLUMNS:
        changed = sorted(set(manifest) ^ set(MODEL_COLUMNS)) or ["column order"]
        raise ColumnMismatchError(
            f"the model was trained on other columns ({', '.join(changed)}); run `wr-props train`"
        )
    return TrainedModel(saved["estimator"], manifest, metadata)
