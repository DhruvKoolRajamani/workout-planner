"""What the planner remembers about each athlete: one row each in data/athletes.parquet.

Written with pyarrow, read with DuckDB. Parquet is efficient as few large files, so there is only ever one, rewritten whole and
compacted (one zstd row group up to ROW_GROUP rows). It is replaced in one step, so a crash leaves the old or the new version.
"""
import fcntl
import os
import time
from contextlib import contextmanager
from datetime import date
from types import NoneType, UnionType
from typing import Annotated, Literal, Union, get_args, get_origin

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from .config import ATHLETES, DATA
from .models import State

ROW_GROUP = 122_880                # the block size DuckDB reads in parallel
PLAIN = {date: pa.date32(), str: pa.string(), int: pa.int32(), float: pa.float64(), bool: pa.bool_()}


def arrow(kind):
    """The Parquet type that holds a field of a model, so the models are the only place that says what is stored."""
    origin, args = get_origin(kind), get_args(kind)
    if origin is Annotated:
        return arrow(args[0])
    if origin in (Union, UnionType):
        return arrow(next(a for a in args if a is not NoneType))
    if origin is Literal:
        return pa.string()
    if origin is list:
        return pa.list_(arrow(args[0]))
    if origin is dict:
        return pa.map_(pa.string(), arrow(args[1]))
    return PLAIN[kind] if kind in PLAIN else pa.struct(columns(kind))


def columns(model):
    return {name: arrow(field.annotation) for name, field in model.model_fields.items()}


SCHEMA = pa.schema({"athlete": pa.string(), **columns(State)})


def query(sql, *values):
    """Rows as dictionaries; the table is called athletes."""
    if not ATHLETES.exists():
        return []
    with duckdb.connect() as db:
        db.read_parquet(str(ATHLETES)).create_view("athletes")
        return db.sql(sql, params=values).to_arrow_table().to_pylist()


def athletes():
    return [r["athlete"] for r in query("SELECT athlete FROM athletes ORDER BY athlete")]


def _state(row):
    return State(**{k: v for k, v in row.items() if k != "athlete"})


def _row(athlete, state):
    return {"athlete": athlete, **state.model_dump()}


def load(athlete):
    rows = query("SELECT * FROM athletes WHERE athlete = ?", athlete)
    return _state(rows[0]) if rows else State()


def save(athlete, state):
    _rewrite(athlete, [_row(athlete, state)])


def remove(athlete):
    _rewrite(athlete, [])


def _rewrite(athlete, new):
    """The whole file again, with `new` in place of the athlete's row. Rows go through the model, as an older file lacks newer fields."""
    with _lock("athletes", 60):          # the file is shared, so nobody else may rewrite it meanwhile
        rows = [_row(r["athlete"], _state(r)) for r in query("SELECT * FROM athletes") if r["athlete"] != athlete] + new
        table = pa.Table.from_pylist(sorted(rows, key=lambda r: r["athlete"]), SCHEMA)
        tmp = ATHLETES.with_suffix(".tmp")
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            pq.write_table(table, f, compression="zstd", row_group_size=ROW_GROUP, write_statistics=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, ATHLETES)


_seen = {}


def current(athlete):
    """The athlete's row for reading only, fetched again when the file has changed."""
    mark = ATHLETES.stat().st_mtime_ns if ATHLETES.exists() else 0
    if _seen.get(athlete, (None,))[0] != mark:
        _seen[athlete] = mark, load(athlete)
    return _seen[athlete][1]


@contextmanager
def _lock(name, wait):
    DATA.mkdir(exist_ok=True)
    with open(DATA / f"{name}.lock", "w") as f:
        end = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > end:
                    raise RuntimeError("Another change is still running. Try again in a minute.")
                time.sleep(0.1)
        yield


def locked(athlete, wait=60):
    """One change at a time for each athlete, across the CLI and the web service."""
    return _lock(athlete, wait)
