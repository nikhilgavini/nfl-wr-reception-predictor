"""What the app reads, computes and changes, without any user-interface code.

Each function takes the folders it works on, and returns typed results in naive UTC. ``text``
turns them into words.
"""

from pathlib import Path
from typing import Any

import polars as pl

from wr_props.db import store


def read_frame(data_dir: Path, sql: str, params: Any = None) -> pl.DataFrame:
    """Run one query on the database in ``data_dir``."""
    with store.database(data_dir / store.DB_FILENAME).read() as con:
        rows: pl.DataFrame = con.sql(sql, params=params).pl()
    return rows
