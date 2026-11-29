"""Local, restart-safe queue for writes deferred before SQL could run."""

import hashlib
import json
import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from time import time
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from psycopg import DataError, IntegrityError, OperationalError
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool, PoolTimeout

from db import write_checkout_timeout

RETENTION_SECONDS = 7 * 24 * 60 * 60
MAX_PENDING = 128
logger = logging.getLogger(__name__)


class TransactionPool:
    """Share the worker's transaction with the existing store methods."""

    def __init__(self, conn):
        self.conn = conn

    @contextmanager
    def connection(self) -> Iterator:
        yield self.conn


class Operations:
    def __init__(self, path: Path):
        self.path = path
        with closing(self.connect()) as conn, conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS operations (
                    id TEXT PRIMARY KEY,
                    actor TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    payload TEXT,
                    status INTEGER,
                    result TEXT,
                    finished_at REAL
                )
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS operation_keys (
                    operation_id TEXT PRIMARY KEY REFERENCES operations(id) ON DELETE CASCADE,
                    fingerprint TEXT NOT NULL
                )
            """)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.row_factory = sqlite3.Row
        return conn

    def pending_count(self) -> int:
        with closing(self.connect()) as conn:
            return conn.execute(
                "SELECT count(*) FROM operations WHERE status IS NULL"
            ).fetchone()[0]

    def enqueue(
        self, actor: str, kind: str, payload: dict, key: UUID | None = None
    ) -> dict:
        operation_id = str(
            uuid5(NAMESPACE_URL, f"agents-write:{actor}:{key}") if key else uuid4()
        )
        encoded_payload = json.dumps(payload, sort_keys=True)
        fingerprint = request_fingerprint(kind, encoded_payload)
        operation = {
            "id": operation_id,
            "status": "pending",
            "url": f"/api/operations/{operation_id}",
        }
        with closing(self.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if key is not None:
                prior = conn.execute(
                    "SELECT fingerprint FROM operation_keys WHERE operation_id = ?",
                    (operation_id,),
                ).fetchone()
                if prior is not None:
                    if prior["fingerprint"] != fingerprint:
                        raise HTTPException(
                            409,
                            "Idempotency key was already used for a different write.",
                        )
                    return operation
            if (
                conn.execute(
                    "SELECT count(*) FROM operations WHERE status IS NULL"
                ).fetchone()[0]
                >= MAX_PENDING
            ):
                raise HTTPException(503, "The write queue is full. Please try again.")
            conn.execute(
                "INSERT INTO operations (id, actor, kind, payload) VALUES (?, ?, ?, ?)",
                (operation_id, actor, kind, encoded_payload),
            )
            if key is not None:
                conn.execute(
                    "INSERT INTO operation_keys (operation_id, fingerprint) VALUES (?, ?)",
                    (operation_id, fingerprint),
                )
        return operation

    def status(self, actor: str, operation_id: UUID) -> dict:
        with closing(self.connect()) as conn:
            row = conn.execute(
                "SELECT status, result FROM operations WHERE id = ? AND actor = ?",
                (str(operation_id), actor),
            ).fetchone()
        if row is None:
            raise HTTPException(404, "Operation not found")
        if row["status"] is None:
            return {"status": "pending"}
        return {
            "status": "succeeded" if row["status"] < 400 else "failed",
            "status_code": row["status"],
            "result": json.loads(row["result"]),
        }

    def process_next(self, pool: ConnectionPool, dispatch: Callable) -> bool:
        with closing(self.connect()) as local, local:
            local.execute(
                "DELETE FROM operations WHERE finished_at < ?",
                (time() - RETENTION_SECONDS,),
            )
            row = local.execute(
                "SELECT * FROM operations WHERE status IS NULL ORDER BY rowid LIMIT 1"
            ).fetchone()
        if row is None:
            return False

        try:
            fingerprint = request_fingerprint(row["kind"], row["payload"])
            with pool.connection(timeout=5) as conn:
                # A worker may die after commit and before updating SQLite. The
                # receipt and mutation commit together, so replay returns the result.
                conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    ("operation:" + row["id"],),
                )
                receipt = conn.execute(
                    "SELECT status, result, fingerprint FROM write_operation_receipts WHERE id = %s",
                    (row["id"],),
                ).fetchone()
                if receipt is None:
                    status, result = dispatch(
                        row["kind"],
                        json.loads(row["payload"]),
                        row["actor"],
                        TransactionPool(conn),
                    )
                    result = jsonable_encoder(result)
                    conn.execute(
                        "INSERT INTO write_operation_receipts (id, status, result, fingerprint) VALUES (%s, %s, %s, %s)",
                        (row["id"], status, Jsonb(result), fingerprint),
                    )
                elif receipt["fingerprint"] != fingerprint:
                    status, result = (
                        409,
                        {
                            "detail": "Idempotency key was already used for a different write."
                        },
                    )
                else:
                    status, result = receipt["status"], receipt["result"]
        except PoolTimeout, OperationalError:
            return False
        except DataError:
            status, result = 422, {"detail": "The write contains invalid data."}
        except IntegrityError:
            status, result = 409, {"detail": "The write conflicts with existing data."}
        except HTTPException as exc:
            if exc.status_code >= 500:
                return False
            status, result = exc.status_code, {"detail": exc.detail}

        with closing(self.connect()) as local, local:
            local.execute(
                "UPDATE operations SET status = ?, result = ?, payload = NULL, "
                "finished_at = ? WHERE id = ?",
                (status, json.dumps(result), time(), row["id"]),
            )
        if status >= 400:
            logger.warning("queued write %s failed with HTTP %d", row["id"], status)
        return True


def request_fingerprint(kind: str, payload: str) -> str:
    canonical = json.dumps(json.loads(payload), sort_keys=True)
    return hashlib.sha256(f"{kind}:{canonical}".encode()).hexdigest()


def accept_write(
    queue: Operations, actor: str, kind: str, payload: dict, key: UUID | None = None
):
    try:
        operation = queue.enqueue(actor, kind, payload, key)
    except sqlite3.Error as exc:
        raise HTTPException(
            503, "The write queue is unavailable. Please try again."
        ) from exc
    return JSONResponse(
        status_code=202,
        content=operation,
        headers={"Location": operation["url"], "Cache-Control": "no-store"},
    )


def defer_write(
    queue: Operations | None, actor: str, kind: str, payload: dict, action: Callable
):
    timeout = write_checkout_timeout.set(2.0 if queue is not None else None)
    try:
        return action()
    except PoolTimeout:
        if queue is None:
            raise
        return accept_write(queue, actor, kind, payload)
    finally:
        write_checkout_timeout.reset(timeout)
