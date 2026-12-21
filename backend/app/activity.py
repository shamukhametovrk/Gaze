"""Activity ingestion and history endpoints backed by ClickHouse."""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
import threading
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import urlparse
from uuid import UUID

from clickhouse_connect.driver.binding import DT64Param
from clickhouse_connect.driver.exceptions import DatabaseError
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
from .auth_models import sqlite_path

router = APIRouter(tags=["Активность"])

_FIELDS = (
    "interval_id", "collector_id", "source", "target_type", "target_id",
    "measurement_basis", "started_at", "ended_at", "end_reason", "received_at", "revision",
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
    received_at DateTime64(6, 'UTC'),
    revision UInt64 DEFAULT 0,
    PROJECTION by_end (SELECT * ORDER BY (ended_at, started_at, interval_id, revision))
) ENGINE = ReplacingMergeTree(received_at)
ORDER BY (interval_id, revision)
SETTINGS deduplicate_merge_projection_mode = 'rebuild'
"""

_stripes = tuple(threading.Lock() for _ in range(16))


@contextmanager
def _activity_lock(settings, items=None):
    """Lock overlapping batches in a stable order. Migration takes all stripes."""
    path = sqlite_path(getattr(settings, "database_url", None))
    stripes = (range(len(_stripes)) if items is None else
               sorted({item.interval_id.int % len(_stripes) for item in items}))
    with ExitStack() as stack:
        for index in stripes:
            stack.enter_context(_stripes[index])
            if path == ":memory:":
                continue
            suffix = f".activity-lock-{index}"
            db = sqlite3.connect(path + suffix, timeout=120)
            stack.callback(db.close)
            db.execute("BEGIN IMMEDIATE")
        yield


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
        with _activity_lock(settings):
            client.command(_CREATE_TABLE)
            ddl = client.command("SHOW CREATE TABLE activity_intervals")
            if "revision" not in ddl:
                # Atomic databases support an exchange without a missing-table window.
                client.command("DROP TABLE IF EXISTS activity_intervals_migration SYNC")
                client.command(_CREATE_TABLE.replace("activity_intervals (", "activity_intervals_migration (", 1))
                columns = ", ".join(_FIELDS[:-1])
                client.command(f"INSERT INTO activity_intervals_migration ({columns}, revision) "
                               f"SELECT {columns}, 0 FROM activity_intervals FINAL")
                old_count = int(client.command("SELECT count() FROM activity_intervals FINAL"))
                new_count = int(client.command("SELECT count() FROM activity_intervals_migration FINAL"))
                if old_count != new_count:
                    raise RuntimeError("Activity migration row count mismatch")
                client.command("EXCHANGE TABLES activity_intervals AND activity_intervals_migration")
                client.command("DROP TABLE activity_intervals_migration SYNC")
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
        elif item.revision == 0 and seconds > 60:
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

    errors = await run_in_threadpool(_save_versions, request.app.state.activity_client,
                                     getattr(request.app.state, "settings", None), parsed)
    if errors:
        return _json_error(400, "invalid_event", "One or more activity versions conflict", errors)
    return Response(status_code=204)


_IMMUTABLE = ("collector_id", "source", "target_type", "target_id", "measurement_basis", "started_at")


def _normalize_record(record):
    for field in ("started_at", "ended_at", "received_at"):
        if field in record:
            value = record[field]
            record[field] = (value.replace(tzinfo=timezone.utc) if value.tzinfo is None
                             else value.astimezone(timezone.utc))
    return record


def _save_versions(client, settings, items):
    try:
        return _save_versions_once(client, settings, items)
    except DatabaseError as exc:
        # A connection reset can make the driver replay a spent INSERT stream.
        # Re-read durable versions before rebuilding the batch, even if the
        # first request committed but its response was lost.
        if "Code: 62. DB::Exception: Empty query." not in str(exc):
            raise
        return _save_versions_once(client, settings, items)


def _save_versions_once(client, settings, items):
    """Validate all versions against durable history and each other before writing."""
    with _activity_lock(settings, items):
        ids = list(dict.fromkeys(str(item.interval_id) for item in items))
        result = client.query(
            f"SELECT {', '.join(_FIELDS)} FROM activity_intervals FINAL "
            "WHERE interval_id IN {ids:Array(UUID)}", parameters={"ids": ids})
        versions = {}
        for row in result.result_rows:
            record = _normalize_record(dict(zip(_FIELDS, row)))
            versions.setdefault(str(record["interval_id"]), {})[record["revision"]] = record
        errors = {}
        incoming = {}
        for index, item in enumerate(items):
            key = str(item.interval_id)
            record = item.model_dump()
            group = versions.setdefault(key, {})
            previous = group.get(item.revision)
            if previous is not None:
                if any(previous[field] != record[field] for field in record):
                    errors[index] = "Conflicting content for the same interval revision"
            else:
                group[item.revision] = record
                incoming[(key, item.revision)] = index
        for key in {str(item.interval_id) for item in items}:
            group = versions[key]
            ordered = sorted(group)
            for older, newer in zip(ordered, ordered[1:]):
                left, right = group[older], group[newer]
                reason = None
                if older == 0:
                    reason = "Legacy intervals cannot have revisions"
                elif any(left[field] != right[field] for field in _IMMUTABLE):
                    reason = "Immutable interval fields changed"
                elif left["end_reason"] != "periodic_flush":
                    reason = "A finalized interval cannot be extended"
                elif right["ended_at"] < left["ended_at"]:
                    reason = "Interval end cannot decrease"
                if reason:
                    for revision in (older, newer):
                        index = incoming.get((key, revision))
                        if index is not None:
                            errors[index] = reason
        if errors:
            return [_event_error(index, "invalid_event", message) for index, message in sorted(errors.items())]
        now = datetime.now(timezone.utc)
        rows = []
        for (key, revision), index in incoming.items():
            record = items[index].model_dump()
            record["received_at"] = now
            rows.append([record[field] for field in _FIELDS])
        if rows:
            client.insert("activity_intervals", rows, column_names=list(_FIELDS))
        return []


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
    order: Literal["asc", "desc"] = "asc",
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
    if order == "desc":
        filters["order"] = order  # Preserve existing ascending cursors.
    direction, comparison = ("DESC", "<") if order == "desc" else ("ASC", ">")
    fingerprint = hashlib.sha256(json.dumps(filters, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    params: dict[str, Any] = {"from": DT64Param(from_), "to": DT64Param(to), "limit": limit + 1}
    # Start and identity fields are immutable. End times only increase, so a
    # matching older revision always has a matching latest revision as well.
    # End times never decrease, so an older version outside the lower
    # boundary cannot hide a newer overlapping version.
    conditions = ["started_at < {to:DateTime64(6, 'UTC')}", "ended_at > {from:DateTime64(6, 'UTC')}"]
    for name in ("collector_id", "source", "target_type", "target_id", "end_reason"):
        value = filters[name]
        if value is not None and name != "end_reason":
            conditions.append(f"{name} = {{{name}:String}}")
            params[name] = value
    if cursor:
        last_started, last_id = _cursor_decode(cursor, fingerprint)
        conditions.append(f"(started_at, interval_id) {comparison} ("
                          "{last_started:DateTime64(6, 'UTC')}, {last_id:UUID})")
        params["last_started"] = DT64Param(last_started)
        params["last_id"] = str(last_id)
    # Resolve the latest revision before filtering mutable fields.
    selected = ", ".join(_FIELDS)
    outer = []
    if end_reason is not None:
        outer.append("end_reason = {end_reason:String}")
        params["end_reason"] = end_reason
    outer_filter = f"WHERE {' AND '.join(outer)} " if outer else ""
    sql = (
        f"SELECT {selected} FROM (SELECT {selected} FROM activity_intervals "
        f"WHERE {' AND '.join(conditions)} "
        "ORDER BY revision DESC LIMIT 1 BY interval_id) AS latest "
        f"{outer_filter}ORDER BY started_at {direction}, interval_id {direction} LIMIT {{limit:UInt32}}"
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
