from contextlib import closing
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from psycopg_pool import PoolTimeout

import main
from auth import authenticated
from operations import Operations


def test_queued_pantry_insert_survives_worker_restart(
    tmp_path, clean_database, monkeypatch
):
    path = tmp_path / "operations.sqlite3"
    queue = Operations(path)
    monkeypatch.setattr(main, "operations", queue)
    pantry = MagicMock()
    pantry.create_item.side_effect = PoolTimeout("database is waking")
    monkeypatch.setattr(main, "pantry_store", pantry)
    with monkeypatch.context() as auth:
        auth.setitem(
            main.app.dependency_overrides, authenticated, lambda: {"sub": "owner"}
        )
        client = TestClient(main.app)
        headers = {"Idempotency-Key": str(uuid4())}
        body = {
            "name": "Salt",
            "category": "spices",
            "storage_location": "pantry",
            "quantity": 1,
            "unit": "bottle",
        }
        response = client.post("/api/pantry", json=body, headers=headers)
        assert response.status_code == 202
        operation = response.json()
        status_path = response.headers["Location"]
        assert status_path == operation["url"]
        assert client.get(status_path).json() == {"status": "pending"}
        assert (
            client.post("/api/pantry", json=body, headers=headers).headers["Location"]
            == status_path
        )
        assert (
            client.post(
                "/api/pantry", json={**body, "name": "Pepper"}, headers=headers
            ).status_code
            == 409
        )
        assert queue.pending_count() == 1
        pantry.create_item.assert_not_called()
        auth.setitem(
            main.app.dependency_overrides, authenticated, lambda: {"sub": "other"}
        )
        assert client.get(status_path).status_code == 404

    worker = Operations(path)
    with closing(worker.connect()) as conn:
        payload = conn.execute(
            "SELECT payload FROM operations WHERE id=?", (operation["id"],)
        ).fetchone()["payload"]
    assert worker.process_next(clean_database, main.dispatch_operation)
    saved = worker.status("user:owner", UUID(operation["id"]))
    assert saved["status_code"] == 201
    # Emulate a crash after Postgres commits but before the local result is written.
    with closing(worker.connect()) as conn, conn:
        conn.execute(
            "UPDATE operations SET status=NULL, result=NULL, payload=?, finished_at=NULL WHERE id=?",
            (payload, operation["id"]),
        )
    assert Operations(path).process_next(clean_database, main.dispatch_operation)
    assert worker.status("user:owner", UUID(operation["id"])) == saved
    with monkeypatch.context() as auth:
        auth.setitem(
            main.app.dependency_overrides, authenticated, lambda: {"sub": "owner"}
        )
        item_path = f"/api/pantry/{saved['result']['id']}"
        for name in ("First edit", "Second edit"):
            assert client.patch(item_path, json={"name": name}).status_code == 202
        pantry.update_item.assert_not_called()
    assert worker.process_next(clean_database, main.dispatch_operation)
    assert worker.process_next(clean_database, main.dispatch_operation)
    with clean_database.connection() as conn:
        assert (
            conn.execute("SELECT count(*) AS count FROM pantry_items").fetchone()[
                "count"
            ]
            == 1
        )
        assert (
            conn.execute(
                "SELECT count(*) AS count FROM pantry_items WHERE name='Second edit'"
            ).fetchone()["count"]
            == 1
        )


def test_invalid_data_does_not_block_later_writes(tmp_path, clean_database):
    queue = Operations(tmp_path / "operations.sqlite3")
    payload = {
        "category": "spices",
        "storage_location": "pantry",
        "quantity": 1,
        "unit": "bottle",
    }
    invalid = queue.enqueue(
        "user:owner", "pantry.create", {**payload, "name": "Invalid\x00name"}
    )
    valid = queue.enqueue("user:owner", "pantry.create", {**payload, "name": "Pepper"})

    assert queue.process_next(clean_database, main.dispatch_operation)
    assert queue.process_next(clean_database, main.dispatch_operation)
    assert queue.status("user:owner", UUID(invalid["id"]))["status_code"] == 422
    assert queue.status("user:owner", UUID(valid["id"]))["status_code"] == 201
    assert queue.pending_count() == 0


def test_failed_write_is_not_queued_if_sql_may_have_run(tmp_path):
    from psycopg import OperationalError

    from operations import defer_write

    queue = Operations(tmp_path / "operations.sqlite3")

    def commit_lost():
        raise OperationalError("unknown commit outcome")

    with pytest.raises(OperationalError):
        defer_write(queue, "user:owner", "pantry.create", {}, commit_lost)
    with closing(queue.connect()) as conn:
        assert conn.execute("SELECT count(*) FROM operations").fetchone()[0] == 0


@pytest.mark.asyncio
async def test_shutdown_logs_pending_writes_without_payloads(
    tmp_path, caplog, monkeypatch
):
    queue = Operations(tmp_path / "operations.sqlite3")
    queue.enqueue("user:owner", "pantry.create", {"name": "private-note"})
    monkeypatch.setattr(main.logger, "disabled", False)
    await main.report_pending_operations(queue)
    assert "shutting down with 1 pending writes" in caplog.text
    assert "lost if the instance is removed" in caplog.text
    assert "private-note" not in caplog.text
