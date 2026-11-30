import logging
import os
import re

import sentry_sdk
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.integrations.starlette import StarletteIntegration
from sentry_sdk.types import Event, Hint


def monitoring_environment() -> str:
    if os.environ.get("CI", "").lower() in {"1", "true"}:
        return "ci"
    return os.environ.get("SENTRY_ENVIRONMENT") or "development"


def redact_message(message: str) -> str:
    """Keep diagnostic text, removing common credentials and personal identifiers.

    This is defense in depth, not a license to put user payloads in exceptions.
    """
    redacted = re.sub(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s<>\"']+", "[url]", message)
    redacted = re.sub(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}", "[email]", redacted)
    redacted = re.sub(r"(?i)\bbearer\s+\S+", "Bearer [redacted]", redacted)
    redacted = re.sub(
        r"(?i)\b(password|passwd|(?:access[_-]?|refresh[_-]?)?token|"
        r"(?:client[_-]?)?secret|api[_-]?key|authorization)\b"
        r"([\"']?\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;\"'}]+)",
        r"\1\2[redacted]",
        redacted,
    )
    return redacted[:2000]


def browser_dsn() -> str | None:
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    # Only disclose a public HTTPS DSN. Legacy DSNs can also contain a secret key.
    if re.fullmatch(r"https://[a-fA-F0-9]{32}@[a-zA-Z0-9.-]+/[0-9]+", dsn):
        return dsn
    return None


def scrub_event(event: Event, _hint: Hint) -> Event | None:
    exceptions = event.get("exception", {}).get("values", [])
    if not exceptions:
        return None

    for exception in exceptions:
        if isinstance(exception.get("value"), str):
            exception["value"] = redact_message(exception["value"])

    # An inline deployment check must not inherit the service's production env.
    tags = event.setdefault("tags", {})
    tags["component"] = "backend"
    if "deployment_smoke_test" in tags or "monitoring_smoke_test" in tags:
        event["environment"] = "ci"
        event["fingerprint"] = ["agents-monitoring-smoke-test"]

    # Keep the static logging template, never interpolation arguments or extras.
    record = _hint.get("log_record")
    if record and isinstance(record.msg, str) and not record.args:
        event["logentry"] = {"message": redact_message(record.msg)}
    else:
        event.pop("logentry", None)

    request = event.pop("request", {})
    if request.get("method"):
        event["request"] = {"method": request["method"]}
    for field in ("user", "extra", "message", "server_name", "breadcrumbs"):
        event.pop(field, None)
    return event


def configure_error_monitoring() -> None:
    if not (dsn := os.environ.get("SENTRY_DSN", "").strip()):
        return

    sentry_sdk.init(
        dsn=dsn,
        environment=monitoring_environment(),
        release=os.environ.get("SENTRY_RELEASE") or os.environ.get("APP_VERSION"),
        auto_enabling_integrations=False,
        integrations=[
            StarletteIntegration(),
            FastApiIntegration(),
            LoggingIntegration(
                level=None, event_level=logging.ERROR, breadcrumb_level=None
            ),
        ],
        data_collection={
            "user_info": False,
            "http_bodies": [],
            "stack_frame_variables": False,
            "frame_context_lines": 5,
        },
        max_breadcrumbs=0,
        auto_session_tracking=False,
        before_send=scrub_event,
    )
