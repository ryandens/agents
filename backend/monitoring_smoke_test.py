"""Explicit Sentry delivery check: run `python -m monitoring_smoke_test`."""

import os

import sentry_sdk

from error_monitoring import configure_error_monitoring


def main() -> None:
    if not os.environ.get("SENTRY_DSN", "").strip():
        raise SystemExit("SENTRY_DSN must be configured for the delivery check")
    # Set before SDK initialization, even when invoked in the production image.
    os.environ["SENTRY_ENVIRONMENT"] = "ci"
    configure_error_monitoring()
    with sentry_sdk.isolation_scope() as scope:
        scope.set_tag("monitoring_smoke_test", "true")
        try:
            raise RuntimeError("Intentional Sentry delivery check")
        except RuntimeError:
            event_id = sentry_sdk.capture_exception()
        sentry_sdk.flush(timeout=10)
    print(f"Submitted synthetic event {event_id} in ci; verify delivery in Sentry.")


if __name__ == "__main__":
    main()
