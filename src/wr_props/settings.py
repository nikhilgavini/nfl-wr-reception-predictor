"""Folders and the sign-in secret. Environment variables set the defaults; CLI flags win."""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

DATA_DIR_VARIABLE = "WR_PROPS_DATA_DIR"
MODEL_DIR_VARIABLE = "WR_PROPS_MODEL_DIR"
PASSWORD_HASH_VARIABLE = "WR_PROPS_PASSWORD_HASH"


@dataclass(frozen=True)
class Settings:
    """The settings of one installation. Only the API needs ``password_hash``."""

    data_dir: Path = Path("data")
    model_dir: Path = Path("models")
    password_hash: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "Settings":
        """Read the settings from ``env``. An unset or empty variable keeps the default."""
        return cls(
            data_dir=Path(env.get(DATA_DIR_VARIABLE) or cls.data_dir),
            model_dir=Path(env.get(MODEL_DIR_VARIABLE) or cls.model_dir),
            password_hash=env.get(PASSWORD_HASH_VARIABLE) or None,
        )
