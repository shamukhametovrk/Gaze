"""Run exclusively with the disposable benchmark database on loopback."""
import gc
import os
import tempfile
from pathlib import Path
import uvicorn

if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(DATABASE_URL=str(Path(tmp)/"test.sqlite3"), COOKIE_SECURE="false",
                          CLICKHOUSE_URL="http://127.0.0.1:19823", CLICKHOUSE_USER="default",
                          CLICKHOUSE_DB="gaze", CLICKHOUSE_PASSWORD="")
        assert os.environ["INITIAL_PASSWORD"]
        from app import auth
        # All devices and web sessions share a single source IP in this test.
        auth._LIMIT_MAX = 100
        from app.main import app
        from bench_timing import instrument_app
        instrument_app(app)
        uvicorn.run(app, host="127.0.0.1", port=19800, access_log=False)
        gc.collect()  # Release SQLite references before Windows removes the file.
