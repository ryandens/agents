import json
import logging
import re

import anthropic
import httpx2
import pytest
import sentry_sdk
from sentry_sdk.transport import Transport

from error_monitoring import (
    configure_error_monitoring,
    monitoring_environment,
    redact_message,
    scrub_event,
)


def test_scrub_event_preserves_stack_without_private_data():
    stacktrace = {"frames": [{"function": "upload", "lineno": 12}]}
    event = {
        "exception": {
            "values": [
                {
                    "type": "ValueError",
                    "value": "upload failed for https://private.example/history?token=secret",
                    "stacktrace": stacktrace,
                }
            ]
        },
        "request": {"data": ["sensitive URL"]},
        "user": {"email": "person@example.com"},
        "extra": {"body": "sensitive text"},
        "logentry": {"message": "sensitive text"},
        "server_name": "private host",
    }

    assert scrub_event(event, {}) == {
        "exception": {
            "values": [
                {
                    "type": "ValueError",
                    "value": "upload failed for [url]",
                    "stacktrace": stacktrace,
                }
            ]
        },
        "tags": {"component": "backend"},
    }


def test_scrub_event_drops_logs_without_exceptions():
    assert scrub_event({"logentry": {"message": "sensitive text"}}, {}) is None


@pytest.mark.parametrize("ci", ["true", "1", "TRUE"])
def test_ci_overrides_inherited_production_environment(monkeypatch, ci):
    monkeypatch.setenv("CI", ci)
    monkeypatch.setenv("SENTRY_ENVIRONMENT", "production")
    assert monitoring_environment() == "ci"


def test_environment_defaults_and_explicit_environment(monkeypatch):
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("SENTRY_ENVIRONMENT", raising=False)
    assert monitoring_environment() == "development"
    monkeypatch.setenv("SENTRY_ENVIRONMENT", "production")
    assert monitoring_environment() == "production"


@pytest.mark.parametrize("tag", ["deployment_smoke_test", "monitoring_smoke_test"])
def test_smoke_test_cannot_pollute_production(tag):
    event = {
        "exception": {
            "values": [{"type": "RuntimeError", "value": "Sentry delivery check"}]
        },
        "environment": "production",
        "tags": {tag: "0.13.0"},
    }
    result = scrub_event(event, {})
    assert result["environment"] == "ci"
    assert result["fingerprint"] == ["agents-monitoring-smoke-test"]


def test_messages_keep_diagnostics_without_common_secrets():
    assert (
        redact_message(
            'connection refused https://user:pass@db.example:5432/db person@example.com token=secret password="two words" access_token=private Bearer abc'
        )
        == "connection refused [url] [email] token=[redacted] password=[redacted] access_token=[redacted] Bearer [redacted]"
    )


@pytest.mark.parametrize(
    "message",
    ["x" * 64000, 'password="{}'.format("s" * 64000), "token='{}".format("s" * 64000)],
)
def test_redaction_bounds_work_and_handles_secrets_cut_by_limit(monkeypatch, message):
    original_sub = re.sub

    def bounded_sub(pattern, replacement, text, *args, **kwargs):
        assert len(text) <= 2000
        return original_sub(pattern, replacement, text, *args, **kwargs)

    monkeypatch.setattr(re, "sub", bounded_sub)
    result = redact_message(message)
    assert len(result) <= 2000
    assert result.endswith(" [truncated]")
    if message.startswith(("password", "token")):
        assert result.split("=", 1)[1] == "[redacted] [truncated]"


def test_logging_context_and_route_survive_without_request_payload():
    record = logging.LogRecord(
        "main", logging.ERROR, __file__, 1, "chat stream failed", (), None
    )
    event = {
        "exception": {
            "values": [{"type": "TimeoutError", "value": "upstream timed out"}]
        },
        "transaction": "/api/chat",
        "request": {
            "method": "POST",
            "url": "https://private/path",
            "headers": {"Cookie": "secret"},
            "data": "private chat",
        },
    }
    result = scrub_event(event, {"log_record": record})
    assert result["logentry"] == {"message": "chat stream failed"}
    assert result["request"] == {"method": "POST"}
    assert result["transaction"] == "/api/chat"


@pytest.fixture
def sentry_capture(monkeypatch):
    options = {}
    events = []

    class MemoryTransport(Transport):
        def capture_envelope(self, envelope):
            for item in envelope.items:
                if event := item.get_event():
                    events.append(event)

    monkeypatch.setenv(
        "SENTRY_DSN", "https://0123456789abcdef0123456789abcdef@o1.ingest.sentry.io/42"
    )
    monkeypatch.setenv("SENTRY_ENVIRONMENT", "production")
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(sentry_sdk, "init", lambda **kwargs: options.update(kwargs))
    configure_error_monitoring()
    with (
        sentry_sdk.Client(**options, transport=MemoryTransport()) as client,
        sentry_sdk.new_scope() as scope,
    ):
        scope.set_client(client)
        yield scope, events


def test_real_sdk_envelope_has_source_and_redacted_cause_without_locals(sentry_capture):
    scope, events = sentry_capture
    scope.set_tag("deployment_smoke_test", "test")
    try:
        raise ValueError("connection refused token=secret")
    except ValueError as error:
        scope.capture_exception(error)

    assert len(events) == 1
    event = events[0]
    assert event["environment"] == "ci"
    assert event["fingerprint"] == ["agents-monitoring-smoke-test"]
    exception = event["exception"]["values"][0]
    assert exception["value"] == "connection refused token=[redacted]"
    frame = exception["stacktrace"]["frames"][-1]
    assert "raise ValueError" in frame["context_line"]
    assert frame["pre_context"]
    assert "vars" not in frame
    assert "request" not in event
    assert "user" not in event


@pytest.mark.parametrize("mode", ["plain", "wrapped", "group"])
def test_anthropic_envelope_keeps_diagnostics_without_upstream_body(
    sentry_capture, mode
):
    scope, events = sentry_capture
    private_note = f"private_workout_{mode}"
    response = httpx2.Response(
        400,
        request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"),
        headers={"request-id": "req_synthetic123"},
        json={
            "error": {
                "type": "invalid_request_error",
                "message": private_note,
            }
        },
    )
    with anthropic.Anthropic(api_key="synthetic-key") as client:
        upstream = client._make_status_error_from_response(response)
    try:
        try:
            raise upstream
        except anthropic.APIError as error:
            if mode == "group":
                raise ExceptionGroup("upstream batch failed", [error]) from None
            if mode == "wrapped":
                raise RuntimeError("chat stream failed") from error
            raise
    except (anthropic.APIError, RuntimeError, ExceptionGroup) as error:
        scope.capture_exception(error)

    assert len(events) == 1
    event = events[0]
    exceptions = event["exception"]["values"]
    upstream_event = next(
        value for value in exceptions if value["type"] == "BadRequestError"
    )
    assert (
        upstream_event["value"]
        == "Anthropic HTTP 400 (invalid_request_error); request_id=req_synthetic123"
    )
    assert upstream_event["stacktrace"]["frames"]
    assert private_note not in json.dumps(event)
    if mode == "wrapped":
        assert exceptions[-1]["value"] == "chat stream failed"
