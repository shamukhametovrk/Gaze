"""FastAPI entry point for Gaze."""

from contextlib import asynccontextmanager
import os
from pathlib import Path
from typing import AsyncIterator, Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import get_settings


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    application.state.settings = settings
    # Imports are deferred so that the package remains importable while modules
    # are being developed independently.
    from .activity import init_activity_db
    from .auth import init_auth_db

    init_auth_db(settings)
    application.state.activity_client = init_activity_db(settings)
    try:
        yield
    finally:
        application.state.activity_client.close()


class HealthResponse(BaseModel):
    status: Literal["ok"]
    api_version: Literal[1]
    interval_revisions: Literal[True] = True


app = FastAPI(
    title="Gaze API",
    version="0.6.10",
    description="API for authentication, sessions, and activity intervals.",
    openapi_url="/api/openapi.json",
    docs_url="/api/docs",
    redoc_url=None,
    lifespan=lifespan,
)


MAINTENANCE_FILE = Path("/data/.maintenance")


@app.middleware("http")
async def maintenance_gate(request: Request, call_next):
    # Even reads can renew sessions. Only public health and static web files
    # are needed for the deployment check.
    if request.url.path.startswith("/api/") and request.url.path not in {"/api/health", "/api/v1/health"} and MAINTENANCE_FILE.exists():
        return JSONResponse(status_code=503, content={"code": "maintenance", "message": "Service is under maintenance"})
    return await call_next(request)


@app.get("/api/v1/health", include_in_schema=False, response_model=HealthResponse)
@app.get(
    "/api/health",
    tags=["Сервис"],
    summary="Проверить доступность API",
    response_model=HealthResponse,
)
async def health() -> HealthResponse:
    return HealthResponse(status="ok", api_version=1)


@app.exception_handler(Exception)
async def unhandled_exception_handler(_, exc: Exception) -> JSONResponse:
    # Keep internal exception details out of API responses.
    return JSONResponse(status_code=500, content={"code": "internal_error", "message": "Internal server error"})


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    detail = exc.detail
    body = detail if isinstance(detail, dict) and "code" in detail else {
        "code": "validation_error" if exc.status_code == 422 else "internal_error",
        "message": str(detail),
    }
    return JSONResponse(status_code=exc.status_code, content=_bounded_error(body), headers=exc.headers)


def _bounded_error(body: dict) -> dict:
    """Limit human-readable messages while preserving machine codes."""
    result = dict(body)
    if isinstance(result.get("message"), str):
        result["message"] = result["message"][:1024]
    if isinstance(result.get("event_errors"), list):
        result["event_errors"] = [_bounded_error(item) if isinstance(item, dict) else item
                                  for item in result["event_errors"]]
    return result


@app.exception_handler(RequestValidationError)
async def request_validation_handler(_: Request, __: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={"code": "validation_error", "message": "Request validation failed"},
    )


def _include_routers() -> None:
    from .activity import router as activity_router
    from .auth import AuthError, auth_error_handler, router as auth_router
    from .backup_status import router as backup_router

    app.add_exception_handler(AuthError, auth_error_handler)
    for router in (auth_router, activity_router, backup_router):
        app.include_router(router, prefix="/api")
        app.include_router(router, prefix="/api/v1", include_in_schema=False)


_include_routers()


web_dist = Path(os.environ.get("GAZE_WEB_DIST", Path(__file__).resolve().parents[2] / "web" / "dist"))
if (web_dist / "index.html").is_file():
    app.mount("/", StaticFiles(directory=web_dist, html=True), name="web")
