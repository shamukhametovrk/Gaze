"""Local API load test. Requires httpx and INITIAL_PASSWORD.

Run: python tests/perf/load.py --url http://127.0.0.1:19800/api/v1 --rounds 30
Creates up to ten collector sessions and writes one interval per collector per round.
Sessions are revoked on exit; inserted intervals remain in the test database.
"""

import argparse
import asyncio
import json
import math
import os
import statistics
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
from uuid import UUID, uuid4

import httpx


def timestamp(value):
    return value.isoformat().replace("+00:00", "Z")


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * fraction) - 1)]


async def run(url, rounds, password, days, min_seconds, output, expiry, collector_count):
    midnight = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    week = {"from": timestamp(midnight - timedelta(days=7)), "to": timestamp(midnight), "limit": 500}
    day = {"from": timestamp(midnight - timedelta(days=1)), "to": timestamp(midnight), "limit": 500}
    collectors = [str(UUID(int=i)) for i in range(1, collector_count + 1)]
    timings = defaultdict(list)
    errors = defaultdict(list)
    sessions = {}
    start = asyncio.Event()

    async with httpx.AsyncClient(base_url=url.rstrip("/") + "/", timeout=120, trust_env=False,
                                 limits=httpx.Limits(max_connections=40, keepalive_expiry=expiry)) as client:
        async def request(method, path, **kwargs):
            response = await client.request(method, path, **kwargs)
            response.raise_for_status()
            return response

        async def login(collector):
            try:
                response = await request("POST", "auth/sessions", json={
                    "password": password, "client_type": "android", "collector_id": collector})
                sessions[collector] = response.json()["session_token"]
            except Exception as exc:
                errors["login"].append(repr(exc))

        # The API permits ten login attempts per IP per minute.
        for collector in collectors:
            await login(collector)

        async def measure(name, operation):
            began = time.perf_counter()
            try:
                await operation()
            except Exception as exc:
                errors[name].append(repr(exc))
            else:
                timings[name].append((time.perf_counter() - began) * 1000)

        def stages(response, prefix):
            for entry in response.headers.get("X-Bench-Ms", "").split(","):
                if entry:
                    key, value = entry.split("=")
                    timings[prefix + "_" + key].append(float(value))

        async def collector_worker(collector):
            if collector not in sessions:
                return
            headers = {"Authorization": "Bearer " + sessions[collector]}
            await start.wait()
            began = time.monotonic()
            iteration = 0
            last_end = datetime.now(timezone.utc) - timedelta(seconds=5)
            while iteration < max(rounds, math.ceil(min_seconds / 5) + 1):
                async def submit_and_verify():
                    nonlocal last_end
                    now = datetime.now(timezone.utc)
                    event = {
                        "interval_id": str(uuid4()), "collector_id": collector,
                        "source": "android", "target_type": "application",
                        "target_id": "com.example.load", "measurement_basis": "android_app_foreground",
                        "started_at": timestamp(last_end),
                        "ended_at": timestamp(now), "end_reason": "periodic_flush",
                    }
                    last_end = now
                    sent = time.perf_counter()
                    try:
                        response = await request("POST", "activity-intervals/batch",
                                      headers=headers, json={"events": [event]})
                    except Exception as exc:
                        errors["post"].append(
                            f"{event['interval_id']} {event['ended_at']} {exc!r} cause={exc.__cause__!r}")
                        raise
                    timings["post"].append((time.perf_counter() - sent) * 1000)
                    stages(response, "post")
                    params = {"from": event["started_at"], "to": event["ended_at"],
                              "collector_id": collector, "limit": 500}
                    cursor = None
                    matches = 0
                    cursors = set()
                    while True:
                        response = await request("GET", "activity-intervals", headers=headers,
                                                 params={**params, **({"cursor": cursor} if cursor else {})})
                        stages(response, "verify")
                        page = response.json()
                        matches += sum(item["interval_id"] == event["interval_id"] for item in page["items"])
                        cursor = page["next_cursor"]
                        if not cursor:
                            break
                        if cursor in cursors:
                            raise RuntimeError("Repeated verification cursor")
                        cursors.add(cursor)
                    if matches != 1:
                        raise RuntimeError(f"Expected one submitted interval, got {matches}")
                    age = datetime.now(timezone.utc) - datetime.fromisoformat(event["started_at"])
                    timings["age_at_read"].append(age.total_seconds() * 1000)
                await measure("submit_and_verify", submit_and_verify)
                iteration += 1
                deadline = began + iteration * 5
                if iteration < rounds or deadline - began < min_seconds:
                    await asyncio.sleep(max(0, deadline - time.monotonic()))

        async def read_worker(name):
            await start.wait()
            headers = {"Authorization": "Bearer " + next(iter(sessions.values()))}
            for _ in range(days if name == "day_all_pages" else rounds):
                async def read():
                    params = dict(day if name == "day_all_pages" else week)
                    if name == "collector_filter":
                        params["collector_id"] = collectors[0]
                    seen = set()
                    ids = set()
                    while True:
                        page = (await request("GET", "activity-intervals", headers=headers, params=params)).json()
                        for item in page["items"]:
                            if item["interval_id"] in ids:
                                raise RuntimeError("Duplicate interval")
                            ids.add(item["interval_id"])
                        cursor = page["next_cursor"]
                        if name == "day_all_pages" and not cursor and len(ids) != 14290:
                            raise RuntimeError(f"Unexpected day count: {len(ids)}")
                        if name != "day_all_pages" or not cursor:
                            return
                        if cursor in seen:
                            raise RuntimeError("Repeated pagination cursor")
                        seen.add(cursor)
                        params["cursor"] = cursor
                await measure(name, read)

        try:
            if sessions:
                tasks = [asyncio.create_task(collector_worker(c)) for c in collectors]
                tasks += [asyncio.create_task(read_worker(name)) for name in
                          ("week_first_page", "day_all_pages", "collector_filter")]
                start.set()
                await asyncio.gather(*tasks)
        finally:
            async def revoke(token):
                try:
                    await request("DELETE", "auth/sessions/current",
                                  headers={"Authorization": "Bearer " + token})
                except Exception as exc:
                    errors["revoke"].append(repr(exc))
            await asyncio.gather(*(revoke(token) for token in sessions.values()))

    report = {}
    for name in sorted(set(timings) | set(errors)):
        values = timings[name]
        report[name] = {"n": len(values), "errors": len(errors[name]),
                        "messages": sorted(set(errors[name]))[:3]}
        if values:
            report[name].update(p50_ms=statistics.median(values), p95_ms=percentile(values, .95),
                                p99_ms=percentile(values, .99), max_ms=max(values))
            print(f"{name}: n={len(values)} p50={statistics.median(values):.1f}ms "
                  f"p95={percentile(values, .95):.1f}ms p99={percentile(values, .99):.1f}ms max={max(values):.1f}ms "
                  f"errors={len(errors[name])}")
        else:
            print(f"{name}: errors={len(errors[name])}")
        for message in sorted(set(errors[name]))[:3]:
            print(f"  {message}")
    if output:
        Path(output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 1 if any(errors.values()) else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:19800/api/v1")
    # Do not check out an idle connection just as Uvicorn closes it (5 s).
    parser.add_argument("--expiry", type=float, default=2.0,
                        help="Idle lifetime of pooled HTTP connections in seconds")
    parser.add_argument("--collectors", type=int, choices=range(1, 11), default=10)
    parser.add_argument("--rounds", type=int, default=30)
    parser.add_argument("--days", type=int, default=3, help="Number of full previous-day scans")
    parser.add_argument("--min-seconds", type=float, default=0,
                        help="Minimum duration of collector submissions, at five-second intervals")
    parser.add_argument("--output", type=Path, help="Write summary metrics to a JSON file")
    args = parser.parse_args()
    parsed = urlparse(args.url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        parser.error("--url must be a localhost HTTP URL")
    if not math.isfinite(args.expiry) or args.expiry < 0:
        parser.error("--expiry must be finite and nonnegative")
    if args.rounds < 1 or args.days < 1 or not math.isfinite(args.min_seconds) or args.min_seconds < 0:
        parser.error("--rounds and --days must be positive and --min-seconds nonnegative")
    password = os.environ.get("INITIAL_PASSWORD")
    if not password:
        parser.error("INITIAL_PASSWORD must be set")
    return asyncio.run(run(args.url, args.rounds, password, args.days, args.min_seconds, args.output, args.expiry, args.collectors))


if __name__ == "__main__":
    raise SystemExit(main())
