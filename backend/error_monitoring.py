import logging
import os
import re

import sentry_sdk
from anthropic import APIStatusError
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
    # Bound work before scanning; consume unterminated quoted secrets at the cut.
    bounded = message[:2000]
    redacted = re.sub(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s<>\"']+", "[url]", bounded)
    redacted = re.sub(
        r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}", "[email]", redacted
    )
    redacted = re.sub(r"(?i)\bbearer\s+\S+", "Bearer [redacted]", redacted)
    redacted = re.sub(
        r"(?i)\b(password|passwd|(?:access[_-]?|refresh[_-]?)?token|"
        r"(?:client[_-]?)?secret|api[_-]?key|authorization)\b"
        r"([\"']?\s*[:=]\s*)(?:\"[^\"]*(?:\"|$)|'[^']*(?:'|$)|[^\s,;\"'}]+)",
        r"\1\2[redacted]",
        redacted,
    )
    if len(message) > 2000:
        return redacted[:1988] + " [truncated]"
    return redacted[:2000]


def upstream_details(hint: Hint) -> dict[str, str]:
    """Extract safe HTTP diagnostics, including from wrapped/grouped errors."""
    exc_info = hint.get("exc_info")
    pending = [exc_info[1]] if exc_info else []
    seen: set[int] = set()
    details: dict[str, str] = {}
    while pending and len(seen) < 100:
        error = pending.pop()
        if not isinstance(error, BaseException) or id(error) in seen:
            continue
        seen.add(id(error))
        if isinstance(error, APIStatusError):
            key = type(error).__name__
            summary = f"Anthropic HTTP {error.status_code}"
            # These fields identify the failure without copying error.message/body.
            if isinstance(error.type, str) and error.type in {
                "invalid_request_error",
                "authentication_error",
                "permission_error",
                "not_found_error",
                "request_too_large",
                "rate_limit_error",
                "api_error",
                "overloaded_error",
            }:
                summary += f" ({error.type})"
            if error.request_id and re.fullmatch(
                r"req_[a-zA-Z0-9_-]{1,100}", error.request_id
            ):
                summary += f"; request_id={error.request_id}"
            # Repeated classes in a group cannot be matched unambiguously by name.
            details[key] = "Anthropic request failed" if key in details else summary
        pending.extend([error.__cause__, error.__context__])
        if isinstance(error, BaseExceptionGroup):
            pending.extend(error.exceptions)
    return details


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

    details = upstream_details(_hint)
    for exception in exceptions:
        if (exception.get("module") or "").split(".")[0] == "anthropic":
            # SDK exception messages include response bodies; never regex-scrub them.
            exception["value"] = details.get(
                exception.get("type"), "Anthropic request failed"
            )
        elif isinstance(exception.get("value"), str):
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
