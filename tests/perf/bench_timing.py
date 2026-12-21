"""Per-request timing for the isolated load test only. No credentials or bodies."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from time import perf_counter

current = ContextVar("perf", default=None)


def instrument(cls, method, name):
    original = getattr(cls, method)

    @wraps(original)
    def measured(*args, **kwargs):
        started = perf_counter()
        try:
            return original(*args, **kwargs)
        finally:
            sample = current.get()
            if sample is not None:
                sample[name] = (perf_counter() - started) * 1000

    setattr(cls, method, measured)


def instrument_app(app):
    from app import activity
    from app.auth_models import AuthStore
    from clickhouse_connect.driver.httpclient import HttpClient

    instrument(AuthStore, "authenticate", "auth")
    instrument(HttpClient, "query", "query")
    instrument(HttpClient, "insert", "insert")

    original_lock = activity._activity_lock

    @contextmanager
    def measured_lock(*args, **kwargs):
        start = perf_counter()
        with original_lock(*args, **kwargs):
            sample = current.get()
            if sample is not None:
                sample["lock"] = (perf_counter() - start) * 1000
            yield

    activity._activity_lock = measured_lock

    @app.middleware("http")
    async def clock(request, call_next):
        sample = {}
        token = current.set(sample)
        start = perf_counter()
        try:
            response = await call_next(request)
            sample["total"] = (perf_counter() - start) * 1000
            response.headers["X-Bench-Ms"] = ",".join(f"{k}={v:.3f}" for k, v in sample.items())
            return response
        finally:
            current.reset(token)
