from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg_pool import PoolTimeout

import main
from main import app, authenticated


def make_stream_mock(text_chunks: list[str]):
    """Build a mock that mimics anthropic AsyncMessageStream."""
    mock_stream = MagicMock()
    mock_stream.__aenter__ = AsyncMock(return_value=mock_stream)
    mock_stream.__aexit__ = AsyncMock(return_value=False)

    async def text_stream():
        for chunk in text_chunks:
            yield chunk

    mock_stream.text_stream = text_stream()

    final = MagicMock()
    final.usage.input_tokens = 10
    final.usage.output_tokens = 5
    mock_stream.get_final_message = AsyncMock(return_value=final)
    return mock_stream


@pytest.fixture
def client():
    app.dependency_overrides[authenticated] = lambda: {"sub": "test-user"}
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_pantry_pool_timeout_leaves_session_endpoint_available(client, monkeypatch):
    pantry = MagicMock()
    pantry.list_items.side_effect = PoolTimeout("test pool timeout")
    pantry.create_item.side_effect = PoolTimeout("test pool timeout")
    monkeypatch.setattr(main, "pantry_store", pantry)

    read = client.get("/api/pantry")
    write = client.post(
        "/api/pantry",
        json={
            "name": "Olive oil",
            "category": "condiments",
            "storage_location": "pantry",
            "quantity": 1,
            "unit": "bottle",
        },
    )

    assert read.status_code == write.status_code == 503
    assert (
        read.json()
        == write.json()
        == {"detail": "The database is temporarily unavailable. Please try again."}
    )
    pantry.create_item.assert_called_once()
    assert client.get("/api/auth/me").status_code == 401


def test_version_requires_authentication():
    response = TestClient(app).get("/api/version")
    assert response.status_code == 401
    assert "version" not in response.json()


def test_browser_monitoring_requires_authentication():
    assert TestClient(app).get("/api/browser-monitoring").status_code == 401


@pytest.mark.parametrize(
    ("dsn", "is_public"),
    [
        ("", False),
        (
            "https://0123456789abcdef0123456789abcdef:secret@o1.ingest.sentry.io/42",
            False,
        ),
        (
            "https://0123456789abcdef0123456789abcdef@o1.ingest.sentry.io/42?token=secret",
            False,
        ),
        ("https://0123456789abcdef0123456789abcdef@o1.ingest.sentry.io/42", True),
    ],
)
def test_browser_monitoring_only_serves_public_dsn(client, monkeypatch, dsn, is_public):
    monkeypatch.setenv("SENTRY_DSN", dsn)
    monkeypatch.setenv("SENTRY_ENVIRONMENT", "test")
    monkeypatch.setenv("SENTRY_RELEASE", "test-release")
    response = client.get("/api/browser-monitoring")
    assert response.json() == {
        "dsn": dsn if is_public else None,
        "environment": "test",
        "release": "test-release",
    }
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("release", ["0.7.0-rc.1", "0.7.0"])
def test_version_reports_runtime_release(client, monkeypatch, release):
    # Promotion changes the runtime label while keeping the exact same image digest.
    monkeypatch.setenv("APP_VERSION", f"{release}@sha256:{'a' * 64}")
    response = client.get("/api/version")
    assert response.status_code == 200
    assert response.json() == {"version": release}
    assert response.headers["cache-control"] == "no-store"


def test_version_defaults_to_dev(client, monkeypatch):
    monkeypatch.delenv("APP_VERSION", raising=False)
    assert client.get("/api/version").json() == {"version": "dev"}


def test_frontend_html_revalidates_but_build_assets_are_immutable(tmp_path: Path):
    (tmp_path / "index.html").write_text("<html>current build</html>")
    asset = tmp_path / "_next" / "static" / "chunks" / "app-hash.js"
    asset.parent.mkdir(parents=True)
    asset.write_text("current bundle")

    static_app = FastAPI()
    static_app.middleware("http")(main.frontend_cache_headers)
    static_app.frontend("/", directory=tmp_path, fallback=None)
    with TestClient(static_app) as client:
        html = client.get("/")
        js = client.get("/_next/static/chunks/app-hash.js")

    assert html.headers["cache-control"] == "no-cache"
    assert js.headers["cache-control"] == "public, max-age=31536000, immutable"


def test_chat_streams_sse(client):
    import json

    chunks = ["Hello", ", ", "world", "!"]
    mock_stream = make_stream_mock(chunks)

    with patch("main.client.messages.stream", return_value=mock_stream):
        resp = client.post(
            "/api/chat",
            json={
                "id": "test-chat",
                "messages": [
                    {
                        "id": "msg-1",
                        "role": "user",
                        "content": "",
                        "parts": [{"type": "text", "text": "Say hello"}],
                    }
                ],
            },
        )

    assert resp.status_code == 200
    assert "text/event-stream" in resp.headers["content-type"]

    lines = [line for line in resp.text.splitlines() if line]
    data_lines = [
        line.removeprefix("data: ") for line in lines if line.startswith("data: ")
    ]

    # Every data line must be valid JSON — the AI SDK v6 DefaultChatTransport
    # parses each SSE line with JSON.parse and a strict schema. Non-JSON
    # sentinels like "[DONE]" cause a parse error that cancels the stream,
    # which over HTTP/2 (production) sends RST_STREAM and Firefox surfaces
    # as NS_ERROR_NET_PARTIAL_TRANSFER.
    events = []
    for raw in data_lines:
        events.append(json.loads(raw))

    types = [e["type"] for e in events]
    assert types[0] == "start"
    assert types[1] == "text-start"
    assert types[-2] == "text-end"
    assert types[-1] == "finish"

    deltas = [e for e in events if e["type"] == "text-delta"]
    assert len(deltas) == len(chunks)
    assert "".join(d["delta"] for d in deltas) == "Hello, world!"


def test_chat_ignores_extra_fields(client):
    mock_stream = make_stream_mock(["Hi"])

    with patch("main.client.messages.stream", return_value=mock_stream):
        resp = client.post(
            "/api/chat",
            json={
                "id": "chat-id",
                "trigger": "user-message",
                "messageId": "m1",
                "messages": [
                    {
                        "id": "m1",
                        "role": "user",
                        "content": "",
                        "parts": [{"type": "text", "text": "Hi"}],
                        "createdAt": "2024-01-01T00:00:00Z",
                    }
                ],
            },
        )

    assert resp.status_code == 200


def test_chat_skips_empty_messages(client):
    mock_stream = make_stream_mock(["ok"])

    with patch("main.client.messages.stream", return_value=mock_stream) as mock_call:
        client.post(
            "/api/chat",
            json={
                "messages": [
                    {"role": "user", "content": "", "parts": []},
                    {
                        "role": "user",
                        "content": "",
                        "parts": [{"type": "text", "text": "keep"}],
                    },
                ]
            },
        )

    called_messages = mock_call.call_args.kwargs["messages"]
    assert len(called_messages) == 1
    assert called_messages[0]["content"] == "keep"


# --- Health ---


def test_health_is_ok_without_a_database(monkeypatch):
    monkeypatch.setattr(main, "pool", None)
    resp = TestClient(app).get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_health_never_acquires_a_database_connection(monkeypatch):
    pool = MagicMock()
    pool.connection.side_effect = OSError("database paused or unreachable")
    monkeypatch.setattr(main, "pool", pool)

    # Anonymous monitoring can poll repeatedly without waking Aurora or extending its
    # idle timer. A failed connection attempt must not be swallowed by the handler.
    client = TestClient(app)
    for _ in range(3):
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}
    pool.connection.assert_not_called()


def test_lifespan_serves_health_against_a_migrated_database(
    migrated_database, monkeypatch
):
    """The startup path opens a pool and serves process liveness."""
    monkeypatch.setenv("DATABASE_URL", migrated_database)

    with TestClient(app) as started:
        assert main.pool is not None
        resp = started.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}

    # Shut down cleanly, so a later test cannot pick up a closed pool.
    assert main.pool is None


def test_lifespan_does_not_create_the_schema(unmigrated_database, monkeypatch):
    """Starting the app against an empty database must not migrate it.

    This is the invariant the whole migration split rests on: schema ownership belongs
    to Alembic, run by a separate DDL role in its own deploy step. If startup created
    tables again, the runtime role would need CREATE back and the migration history
    would stop being the only source of truth for what the schema is.
    """
    monkeypatch.setenv("DATABASE_URL", unmigrated_database)

    with TestClient(app) as started:
        assert main.pool is not None
        # The process is up; /health makes no claim about the database.
        assert started.get("/health").status_code == 200

        with main.pool.connection() as conn:
            for table in ("pantry_items", "alembic_version"):
                row = conn.execute("SELECT to_regclass(%s) AS t", (table,)).fetchone()
                assert row["t"] is None, f"the app created {table}; migrations own it"
