"""Optional redacted records: no prompts, auth headers, source text or completions."""

import logging
import os
from functools import lru_cache


@lru_cache
def client():
    from langfuse import get_client

    return get_client()


def record(result):
    if os.getenv("TRACE_ENABLED") != "1":
        return
    try:
        if os.getenv("TRACE_TRANSPORT") == "ingestion":
            from .observations import client as http_client
            from .observations import send, trace_events

            with http_client() as http:
                send(http, trace_events(result))
            return
        with client().start_as_current_span(
            name="notebook-task",
            metadata={
                "run": result.run_id,
                "policy": result.policy,
                "status": result.status,
                "elapsed_ms": result.duration_ms,
                **result.usage,
            },
        ) as root:
            for step in result.steps:
                with root.start_as_current_span(
                    name=step.tool, metadata={"hits": step.hits}
                ):
                    pass
    except Exception:  # noqa: BLE001 - telemetry must not break notebook operations
        logging.getLogger(__name__).warning("Telemetry unavailable")
