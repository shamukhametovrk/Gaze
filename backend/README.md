# Gaze backend

FastAPI service implementing the API in [`openapi.yaml`](openapi.yaml). It stores the owner account and sessions in SQLite and activity intervals in ClickHouse. `/api/health` returns `status: "ok"` and integer `api_version: 1`; this is the API contract version, separate from the Gaze release version. Legacy `/api/v1` routes remain available for existing clients.

## Run with Docker Compose

This is the local development setup. The remote-server installer and management command are described in [deploy/README.md](../deploy/README.md). Compose binds the web/API port to `127.0.0.1` and uses named volumes by default. The Linux installer configures durable host directories for managed backups.

Copy `.env.example` to `.env`, set `INITIAL_PASSWORD`, then start the services:

```sh
docker compose up --build
```

By default, the web interface and API are available at `http://localhost:8000`. If you change `API_PORT` in `.env`, use that port in the URL instead. The health endpoint is `/api/health` and interactive API docs are at `/api/docs`. Compose persists SQLite and ClickHouse data in named volumes. The bootstrap password initializes the account only when the SQLite account table is empty; changing the environment value later does not change the stored password.

For deployment, serve the API through HTTPS and set `COOKIE_SECURE=true`. The example sets it to `false` for local HTTP use. Set `API_PORT` in `.env` if port 8000 is occupied.

## Run locally

Install the project from the repository root with `python -m pip install -e .`. Create `.env` in the repository root and set `INITIAL_PASSWORD`, `CLICKHOUSE_URL`, and `DATABASE_URL`. Run from the repository root so the backend reads that `.env`:

```sh
uvicorn app.main:app --reload
```

Local runs need a reachable ClickHouse server; set `CLICKHOUSE_URL` accordingly. Set `DATABASE_URL` to a SQLite filename such as `gaze.sqlite3` for a local database file.

To run the web interface with hot reload, use `npm ci --prefix web` and `npm run dev --prefix web` from the repository root. Vite proxies `/api` to `http://127.0.0.1:8000`; set `GAZE_API_PROXY` if the API uses another port.

## Verify

From the repository root, run `uv run --python 3.12 --extra test python -m pytest -q`, `npm test --prefix web`, and `npm run build --prefix web`. CI also starts Compose and exercises login, duplicate interval delivery, Windows collector upload, history reading, and logout through HTTP.
