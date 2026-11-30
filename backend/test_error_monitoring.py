import logging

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


def test_real_sdk_envelope_has_source_and_redacted_cause_without_locals(monkeypatch):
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
