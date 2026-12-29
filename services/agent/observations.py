"""Langfuse public ingestion API adapter for local standalone instances."""

import os
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx


def client():
    url = os.environ["LANGFUSE_BASE_URL"].rstrip("/")
    parsed = urlsplit(url)
    if (
        not parsed.hostname
        or parsed.username
        or parsed.password
        or not (
            parsed.scheme == "https"
            or (
                parsed.scheme == "http"
                and parsed.hostname in ("127.0.0.1", "localhost")
            )
        )
    ):
        raise ValueError("Use HTTPS or loopback for Langfuse")
    return httpx.Client(
        base_url=url + "/api/public/",
        timeout=10,
        trust_env=False,
        auth=(os.environ["LANGFUSE_PUBLIC_KEY"], os.environ["LANGFUSE_SECRET_KEY"]),
    )


def stamp(d):
    return d.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def event(kind, body):
    return {
        "type": kind,
        "id": str(uuid.uuid4()),
        "timestamp": stamp(datetime.now(UTC)),
        "body": body,
    }


def trace_events(result, case=None, passed=None):
    stop = datetime.now(UTC)
    start = stop - timedelta(milliseconds=result.duration_ms)
    trace = result.run_id
    meta = {
        "policy": result.policy,
        "duration_ms": result.duration_ms,
        "status": result.status,
        "citations": len(result.citations),
        **result.usage,
    }
    if case:
        meta["case"] = case
    events = [
        event(
            "trace-create",
            {
                "id": trace,
                "timestamp": stamp(start),
                "name": "studyagent-" + result.policy,
                "metadata": meta,
                "tags": ["eval" if case else "app", result.status],
                "public": False,
            },
        )
    ]
    events.append(
        event(
            "span-create",
            {
                "traceId": trace,
                "id": str(uuid.uuid4()),
                "name": "task",
                "startTime": stamp(start),
                "endTime": stamp(stop),
                "metadata": {"steps": [s.model_dump() for s in result.steps]},
            },
        )
    )
    # Each span covers the interval since the previous event, not a provider-only latency.
    if any(s.elapsed_ms for s in result.steps):
        parent = events[1]["body"]["id"]
        cursor = start
        for step in result.steps:
            boundary = min(
                stop, max(cursor, start + timedelta(milliseconds=step.elapsed_ms))
            )
            events.append(
                event(
                    "span-create",
                    {
                        "traceId": trace,
                        "id": str(uuid.uuid4()),
                        "parentObservationId": parent,
                        "name": step.tool,
                        "startTime": stamp(cursor),
                        "endTime": stamp(boundary),
                        "metadata": {
                            "hits": step.hits,
                            "interval": "since_previous_event",
                        },
                    },
                )
            )
            cursor = boundary
    if passed is not None:
        events.append(
            event(
                "score-create",
                {
                    "traceId": trace,
                    "id": str(uuid.uuid4()),
                    "name": "fixture-pass",
                    "value": int(passed),
                },
            )
        )
    return events


def send(http, events):
    response = http.post("ingestion", json={"batch": events})
    response.raise_for_status()
    if response.json().get("errors"):
        raise RuntimeError("Langfuse rejected an event")
