from error_monitoring import scrub_event


def test_scrub_event_preserves_stack_without_private_data():
    stacktrace = {"frames": [{"function": "upload", "lineno": 12}]}
    event = {
        "exception": {
            "values": [
                {
                    "type": "ValueError",
                    "value": "sensitive URL",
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
        "exception": {"values": [{"type": "ValueError", "stacktrace": stacktrace}]}
    }


def test_scrub_event_drops_logs_without_exceptions():
    assert scrub_event({"logentry": {"message": "sensitive text"}}, {}) is None
