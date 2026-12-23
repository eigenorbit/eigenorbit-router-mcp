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


VALID_SECONDS = 10 * 60
# A retry may start VALID_SECONDS after the amount was reserved, and create the job some
# minutes later. That job must count for a full day too.
_COUNTED_SECONDS = 24 * 3600 + 2 * VALID_SECONDS

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    confirmation TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL,
    device TEXT NOT NULL,
    shots INTEGER NOT NULL,
    price INTEGER NOT NULL,   -- micro-USD, as the person saw it
    body TEXT,                -- the exact request; NULL once the job exists
    created REAL NOT NULL,
    reserved REAL,            -- when the amount was reserved; NULL before the first submit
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
                db.execute("PRAGMA secure_delete = ON")  # a dropped circuit is gone
                db.execute("BEGIN IMMEDIATE")
                db.execute(_SCHEMA)
                yield db
                db.execute("COMMIT")
        except (sqlite3.Error, OSError) as error:
            raise RecordError(f"{self.path}: {error}") from error

    def add(self, *, device: str, shots: int, price: int, body: dict[str, Any]) -> str:
        """Store a priced request and return its confirmation.

        Runs that may have a job are kept for good: forgetting one would let a late
        retry pay for a second job.
        """
        confirmation, now = secrets.token_urlsafe(16), time.time()
        with self._transaction() as db:
            db.execute(
                "DELETE FROM runs WHERE reserved IS NULL AND created < ?",
                [now - VALID_SECONDS],
            )
            # Too late to submit them again, so their circuits are not needed.
            db.execute(
                "UPDATE runs SET body = NULL WHERE reserved < ?", [now - VALID_SECONDS]
            )
            db.execute(
                "INSERT INTO runs (confirmation, idempotency_key, device, shots, price,"
                " body, created) VALUES (?, ?, ?, ?, ?, ?, ?)",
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
            return self._find(db, confirmation)

    @staticmethod
    def _find(db: sqlite3.Connection, confirmation: str) -> sqlite3.Row | None:
        return db.execute(
            "SELECT * FROM runs WHERE confirmation = ?", [confirmation]
        ).fetchone()

    def void(self, confirmation: str) -> None:
        """Forget a confirmation, unless a job may exist under its key."""
        with self._transaction() as db:
            db.execute(
                "DELETE FROM runs WHERE confirmation = ? AND reserved IS NULL",
                [confirmation],
            )

    def spent(self) -> int:
        """What counts towards the daily limit now."""
        with self._transaction() as db:
            return self._spent(db)

    @staticmethod
    def _spent(db: sqlite3.Connection) -> int:
        return db.execute(
            "SELECT coalesce(sum(charge), 0) FROM runs WHERE reserved >= ?",
            [time.time() - _COUNTED_SECONDS],
        ).fetchone()[0]

    def reserve(self, confirmation: str, max_per_day: int) -> sqlite3.Row | None:
        """Count the run towards the daily limit and return it, or None when it is gone.

        A run that is reserved already is counted already, and stays as it is.
        """
        with self._transaction() as db:
            run = self._find(db, confirmation)
            if run is None or run["reserved"] is not None:
                return run
            if self._spent(db) + run["price"] > max_per_day:
                raise OverDailyLimit
            db.execute(
                "UPDATE runs SET reserved = ?, charge = price WHERE confirmation = ?",
                [time.time(), confirmation],
            )
            return self._find(db, confirmation)

    def release(self, confirmation: str) -> None:
        """Forget a reserved run. Only when it is certain that no job exists."""
        with self._transaction() as db:
            db.execute(
                "DELETE FROM runs WHERE confirmation = ? AND job_id IS NULL",
                [confirmation],
            )

    def keep(self, run: sqlite3.Row) -> None:
        """Make sure that a run without a clear answer is still in the record.

        A parallel call with the same confirmation may have been refused, and then it
        has released the run.
        """
        with self._transaction() as db:
            db.execute(
                "INSERT OR IGNORE INTO runs (confirmation, idempotency_key, device, shots,"
                " price, body, created, reserved, charge)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    run["confirmation"],
                    run["idempotency_key"],
                    run["device"],
                    run["shots"],
                    run["price"],
                    run["body"],
                    run["created"],
                    run["reserved"],
                    run["charge"],
                ],
            )

    def submitted(self, run: sqlite3.Row, job_id: str, charge: int) -> None:
        """Record the job of a run, even if a parallel call has just forgotten the run."""
        with self._transaction() as db:
            db.execute(
                "INSERT INTO runs (confirmation, idempotency_key, device, shots, price,"
                " created, reserved, charge, job_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (confirmation) DO UPDATE SET job_id = excluded.job_id,"
                " charge = excluded.charge, body = NULL",
                [
                    run["confirmation"],
                    run["idempotency_key"],
                    run["device"],
                    run["shots"],
                    run["price"],
                    run["created"],
                    run["reserved"],
                    charge,
                    job_id,
                ],
            )

    def settled(self, job_id: str, charge: int) -> None:
        """Count what the job really cost."""
        with self._transaction() as db:
            db.execute("UPDATE runs SET charge = ? WHERE job_id = ?", [charge, job_id])
