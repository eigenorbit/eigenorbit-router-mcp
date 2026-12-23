"""The record of paid runs: confirmations, idempotency keys and the 24-hour spending.

It is a file, not memory, because a restart must not reset the daily limit or lose the key of a
submit whose answer never came, and because several assistants may run this server at once.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any


DAY = 24 * 3600
VALID_SECONDS = 10 * 60

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    confirmation TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL,
    device TEXT NOT NULL,
    shots INTEGER NOT NULL,
    price INTEGER NOT NULL,   -- micro-USD, as the person saw it
    body TEXT,                -- the exact request; NULL once the job exists
    created REAL NOT NULL,
    reserved REAL,            -- when the amount was last reserved; NULL before the first submit
    charge INTEGER,           -- what counts towards the daily limit
    job_id TEXT
)"""


class RecordError(Exception):
    """The record cannot be read or written, so nothing may be spent."""


class OverDailyLimit(Exception):
    pass


class Runs:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """One transaction that holds the write lock from its start."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.path.touch(mode=0o600)
            with closing(
                sqlite3.connect(self.path, timeout=10, isolation_level=None)
            ) as db:
                db.row_factory = sqlite3.Row
                db.execute("BEGIN IMMEDIATE")
                db.execute(_SCHEMA)
                yield db
                db.execute("COMMIT")
        except (sqlite3.Error, OSError) as error:
            raise RecordError(f"{self.path}: {error}") from error

    def add(self, *, device: str, shots: int, price: int, body: dict[str, Any]) -> str:
        """Store a priced request and return its confirmation."""
        confirmation, now = secrets.token_urlsafe(16), time.time()
        with self._transaction() as db:
            db.execute(
                "DELETE FROM runs WHERE coalesce(reserved, created) < ?", [now - DAY]
            )
            db.execute(
                "INSERT INTO runs (confirmation, idempotency_key, device, shots, price, body,"
                " created) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    confirmation,
                    str(uuid.uuid4()),
                    device,
                    shots,
                    price,
                    json.dumps(body),
                    now,
                ],
            )
        return confirmation

    def find(self, confirmation: str) -> sqlite3.Row | None:
        with self._transaction() as db:
            return db.execute(
                "SELECT * FROM runs WHERE confirmation = ? AND coalesce(reserved, created) >= ?",
                [confirmation, time.time() - DAY],
            ).fetchone()

    def void(self, confirmation: str) -> None:
        """Forget a confirmation, unless a job may exist under its key."""
        with self._transaction() as db:
            db.execute(
                "DELETE FROM runs WHERE confirmation = ? AND reserved IS NULL",
                [confirmation],
            )

    def spent(self) -> int:
        with self._transaction() as db:
            return self._spent(db)

    @staticmethod
    def _spent(db: sqlite3.Connection) -> int:
        return db.execute(
            "SELECT coalesce(sum(charge), 0) FROM runs WHERE reserved >= ?",
            [time.time() - DAY],
        ).fetchone()[0]

    def reserve(self, confirmation: str, max_per_day: int) -> sqlite3.Row | None:
        """Count the run towards the daily limit and return it, or None when it is gone.

        A run that is reserved already is counted already, so a retry is never refused here.
        """
        with self._transaction() as db:
            query = "SELECT * FROM runs WHERE confirmation = ?"
            run = db.execute(query, [confirmation]).fetchone()
            if run is None or run["job_id"]:
                return run
            if run["reserved"] is None and self._spent(db) + run["price"] > max_per_day:
                raise OverDailyLimit
            db.execute(
                "UPDATE runs SET reserved = ?, charge = price WHERE confirmation = ?",
                [time.time(), confirmation],
            )
            return db.execute(query, [confirmation]).fetchone()

    def release(self, confirmation: str) -> None:
        """Undo a reservation. Only when it is certain that no job exists."""
        with self._transaction() as db:
            db.execute(
                "UPDATE runs SET reserved = NULL, charge = NULL"
                " WHERE confirmation = ? AND job_id IS NULL",
                [confirmation],
            )

    def submitted(self, confirmation: str, job_id: str) -> None:
        with self._transaction() as db:
            db.execute(
                "UPDATE runs SET job_id = ?, body = NULL, charge = price,"
                " reserved = coalesce(reserved, ?) WHERE confirmation = ?",
                [job_id, time.time(), confirmation],
            )

    def settled(self, job_id: str, charge: int) -> None:
        with self._transaction() as db:
            db.execute("UPDATE runs SET charge = ? WHERE job_id = ?", [charge, job_id])
