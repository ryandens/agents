import logging
import os
import re

import sentry_sdk
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.integrations.starlette import StarletteIntegration
from sentry_sdk.types import Event, Hint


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

    # Exception messages can include submitted URLs, chat text, or upstream responses.
    for exception in exceptions:
        exception.pop("value", None)

    for field in ("request", "user", "extra", "logentry", "message", "server_name"):
        event.pop(field, None)
    return event


def configure_error_monitoring() -> None:
    if not (dsn := os.environ.get("SENTRY_DSN", "").strip()):
        return

    sentry_sdk.init(
        dsn=dsn,
        environment=os.environ.get("SENTRY_ENVIRONMENT") or "development",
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
            "frame_context_lines": 0,
        },
        max_breadcrumbs=0,
        auto_session_tracking=False,
        before_send=scrub_event,
    )
