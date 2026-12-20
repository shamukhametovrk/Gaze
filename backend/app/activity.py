"""Activity ingestion and history endpoints backed by ClickHouse."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

from clickhouse_connect.driver.binding import DT64Param
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from .activity_models import (
    ActivityInterval,
    ActivityIntervalInput,
    ActivityIntervalsPage,
    ActivitySource,
    EndReason,
    TargetType,
)
from .auth import get_current_session

router = APIRouter(tags=["Активность"])

_FIELDS = (
    "interval_id", "collector_id", "source", "target_type", "target_id",
    "measurement_basis", "started_at", "ended_at", "end_reason", "received_at",
)
_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS activity_intervals (
    interval_id UUID,
    collector_id UUID,
    source LowCardinality(String),
    target_type LowCardinality(String),
    target_id String,
    measurement_basis LowCardinality(String),
    started_at DateTime64(6, 'UTC'),
    ended_at DateTime64(6, 'UTC'),
    end_reason LowCardinality(String),
    received_at DateTime64(6, 'UTC')
) ENGINE = ReplacingMergeTree(received_at)
ORDER BY interval_id
"""


def _client(settings: Any):
    import clickhouse_connect

    endpoint = urlparse(settings.clickhouse_url)
    if endpoint.scheme not in {"http", "https"} or not endpoint.hostname:
        raise ValueError("clickhouse_url must be an HTTP(S) URL")
    return clickhouse_connect.get_client(
        # Each concurrent request must have independent ClickHouse session state.
        autogenerate_session_id=False,
        host=endpoint.hostname,
        port=endpoint.port or (8443 if endpoint.scheme == "https" else 8123),
        interface=endpoint.scheme,
        username=settings.clickhouse_user,
        password=(settings.clickhouse_password.get_secret_value()
                  if hasattr(settings.clickhouse_password, "get_secret_value")
                  else settings.clickhouse_password),
        database=settings.clickhouse_db,
    )


def init_activity_db(settings: Any):
    """Open one sessionless client per worker and index existing history once."""
    client = _client(settings)
    try:
        client.command(_CREATE_TABLE)
        ddl = client.command("SHOW CREATE TABLE activity_intervals")
        if "PROJECTION by_start" not in ddl:
            # ReplacingMergeTree must rebuild projections when merging duplicates.
            client.command("ALTER TABLE activity_intervals MODIFY SETTING "
                           "deduplicate_merge_projection_mode = 'rebuild'")
            client.command("ALTER TABLE activity_intervals ADD PROJECTION IF NOT EXISTS "
                           "by_start (SELECT * ORDER BY (started_at, interval_id))")
            # Existing parts remain readable while ClickHouse builds the index.
            client.command("ALTER TABLE activity_intervals MATERIALIZE PROJECTION by_start")
        return client
    except Exception:
        client.close()
        raise


def _json_error(status: int, code: str, message: str, event_errors: list[dict] | None = None):
    body: dict[str, Any] = {"code": code, "message": message[:1024]}
    if event_errors is not None:
        body["event_errors"] = [{**item, "message": item["message"][:1024]} if isinstance(item.get("message"), str) else item
                                for item in event_errors]
    return JSONResponse(status_code=status, content=body)


def _event_error(index: int, code: str, message: str) -> dict[str, Any]:
    return {"index": index, "code": code, "message": message[:1024]}


@router.post("/activity-intervals/batch", status_code=204)
async def ingest_activity_intervals(
    request: Request,
    session: dict = Depends(get_current_session),
) -> Response:
    authorization = request.headers.get("authorization", "")
    if not authorization.lower().startswith("bearer ") or session.get("client_type") not in {
        "android", "browser_extension", "windows_agent"
    }:
        return _json_error(401, "session_invalid", "A collector bearer session is required")
    try:
        body = await request.json()
    except Exception:
        return _json_error(422, "validation_error", "Invalid JSON request", [])
    if not isinstance(body, dict) or set(body) != {"events"}:
        return _json_error(422, "validation_error", "Request must contain only events", [])
    events = body.get("events")
    if not isinstance(events, list) or not 1 <= len(events) <= 500:
        return _json_error(422, "validation_error", "events must contain between 1 and 500 items", [])

    parsed: list[ActivityIntervalInput] = []
    schema_errors: list[dict[str, Any]] = []
    session_collector = session.get("collector_id")
    for index, value in enumerate(events):
        try:
            item = ActivityIntervalInput.model_validate(value)
            parsed.append(item)
        except ValidationError as exc:
            messages = "; ".join(str(item.get("msg", "invalid value")) for item in exc.errors())
            schema_errors.append(_event_error(index, "validation_error", messages))
        except Exception as exc:
            schema_errors.append(_event_error(index, "validation_error", str(exc)))
    if schema_errors:
        return _json_error(422, "validation_error", "One or more events do not match the schema", schema_errors)

    event_errors: list[dict[str, Any]] = []
    expected = {
        "android": ("application", "android_app_foreground"),
        "browser_extension": ("website", "active_tab_in_focused_window"),
        "windows_agent": ("application", "windows_foreground_process"),
    }
    for index, item in enumerate(parsed):
        reason = None
        seconds = (item.ended_at - item.started_at).total_seconds()
        if (item.target_type, item.measurement_basis) != expected[item.source]:
            reason = "source, target_type and measurement_basis do not match"
        elif item.source != session.get("client_type"):
            reason = "source does not match the authenticated collector type"
        elif seconds <= 0:
            reason = "started_at must be earlier than ended_at"
        elif seconds > 60:
            reason = "interval duration must not exceed 60 seconds"
        elif item.target_id != item.target_id.lower():
            reason = "target_id must be lowercase"
        else:
            try:
                if session_collector is None or UUID(str(session_collector)) != item.collector_id:
                    reason = "collector_id does not match the authenticated session"
            except (TypeError, ValueError):
                reason = "collector_id does not match the authenticated session"
        if reason:
            event_errors.append(_event_error(index, "invalid_event", reason))
    if event_errors:
        return _json_error(400, "invalid_event", "One or more activity events are invalid", event_errors)

    now = datetime.now(timezone.utc)
    rows = []
    for item in parsed:
        record = item.model_dump()
        record["received_at"] = now
        rows.append([record[field] for field in _FIELDS])
    # Wait for the acknowledgement without blocking unrelated HTTP requests.
    await run_in_threadpool(request.app.state.activity_client.insert,
                            "activity_intervals", rows, column_names=list(_FIELDS))
    return Response(status_code=204)


def _cursor_encode(fingerprint: str, started_at: datetime, interval_id: UUID) -> str:
    raw = json.dumps(
        {"f": fingerprint, "s": started_at.isoformat(), "i": str(interval_id)},
        separators=(",", ":"),
    ).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _cursor_decode(value: str, fingerprint: str) -> tuple[datetime, UUID]:
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        data = json.loads(raw)
        started = datetime.fromisoformat(data["s"])
        if started.tzinfo is None or data["f"] != fingerprint:
            raise ValueError("cursor filters mismatch")
        return started.astimezone(timezone.utc), UUID(data["i"])
    except Exception as exc:
        raise HTTPException(status_code=400, detail={"code": "invalid_cursor", "message": "Invalid cursor"}) from exc


@router.get("/activity-intervals", response_model=ActivityIntervalsPage)
def list_activity_intervals(
    request: Request,
    from_: datetime = Query(..., alias="from"),
    to: datetime = Query(...),
    collector_id: UUID | None = None,
    source: ActivitySource | None = None,
    target_type: TargetType | None = None,
    target_id: str | None = None,
    end_reason: EndReason | None = None,
    limit: int = Query(100, ge=1, le=500),
    cursor: str | None = None,
    session: dict = Depends(get_current_session),
) -> ActivityIntervalsPage:
    if from_.tzinfo is None or to.tzinfo is None:
        raise HTTPException(422, detail={"code": "validation_error", "message": "timestamps must include timezone"})
    from_ = from_.astimezone(timezone.utc)
    to = to.astimezone(timezone.utc)
    if from_ >= to:
        raise HTTPException(422, detail={"code": "validation_error", "message": "from must be earlier than to"})
    filters: dict[str, Any] = {
        "from": from_.isoformat(), "to": to.isoformat(),
        "collector_id": str(collector_id) if collector_id else None,
        "source": source, "target_type": target_type, "target_id": target_id, "end_reason": end_reason,
    }
    fingerprint = hashlib.sha256(json.dumps(filters, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    params: dict[str, Any] = {"from": DT64Param(from_), "to": DT64Param(to), "limit": limit + 1}
    # Intervals last at most 60 s. Bound both ends of the projection scan,
    # including intervals that overlap the lower edge of the requested range.
    conditions = ["started_at > {from:DateTime64(6, 'UTC')} - INTERVAL 60 SECOND",
                  "started_at < {to:DateTime64(6, 'UTC')}", "ended_at > {from:DateTime64(6, 'UTC')}"]
    for name in ("collector_id", "source", "target_type", "target_id", "end_reason"):
        value = filters[name]
        if value is not None:
            conditions.append(f"{name} = {{{name}:String}}")
            params[name] = value
    if cursor:
        last_started, last_id = _cursor_decode(cursor, fingerprint)
        conditions.append("(started_at, interval_id) > ({last_started:DateTime64(6, 'UTC')}, {last_id:UUID})")
        params["last_started"] = DT64Param(last_started)
        params["last_id"] = str(last_id)
    # Resolve retries as complete rows before applying the page limit.
    # This avoids a separate aggregate state for every field of every UUID.
    selected = ", ".join(_FIELDS)
    sql = (
        f"SELECT {selected} FROM (SELECT {selected} FROM activity_intervals "
        f"WHERE {' AND '.join(conditions)} "
        "ORDER BY received_at DESC LIMIT 1 BY interval_id) AS latest "
        "ORDER BY started_at ASC, interval_id ASC LIMIT {limit:UInt32}"
    )
    result = request.app.state.activity_client.query(sql, parameters=params)
    rows = [dict(zip(_FIELDS, row)) for row in result.result_rows]
    has_more = len(rows) > limit
    rows = rows[:limit]
    for row in rows:
        for field in ("started_at", "ended_at", "received_at"):
            value = row[field]
            if value.tzinfo is None:
                row[field] = value.replace(tzinfo=timezone.utc)
    items = [ActivityInterval.model_validate(row) for row in rows]
    next_cursor = _cursor_encode(fingerprint, items[-1].started_at, items[-1].interval_id) if has_more and items else None
    return ActivityIntervalsPage(items=items, next_cursor=next_cursor)
