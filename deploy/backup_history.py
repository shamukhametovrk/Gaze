"""Portable history schema used by backup format 2."""

from __future__ import annotations

from pathlib import Path
import importlib.util
import subprocess
import sys

from .backup import BackupError

HISTORY_VERSION = 2
FIELDS = ("interval_id", "collector_id", "source", "target_type", "target_id",
          "measurement_basis", "started_at", "ended_at", "end_reason", "received_at")
LEGACY_COLUMNS = ", ".join(FIELDS)
VERSIONED_FIELDS = FIELDS + ("revision",)
COLUMNS = ", ".join(VERSIONED_FIELDS)
TABLE_DEFINITION = """(
    interval_id UUID, collector_id UUID, source LowCardinality(String),
    target_type LowCardinality(String), target_id String, measurement_basis LowCardinality(String),
    started_at DateTime64(6, 'UTC'), ended_at DateTime64(6, 'UTC'),
    end_reason LowCardinality(String), received_at DateTime64(6, 'UTC'), revision UInt64 DEFAULT 0,
    PROJECTION by_end (SELECT * ORDER BY (ended_at, started_at, interval_id, revision))
) ENGINE = ReplacingMergeTree(received_at) ORDER BY (interval_id, revision)
SETTINGS deduplicate_merge_projection_mode = 'rebuild'"""


def ensure_parquet_support() -> None:
    if importlib.util.find_spec("pyarrow") is not None:
        return
    try:
        subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", "install",
                        "--only-binary=pyarrow", "pyarrow>=14,<24"], check=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as exc:
        raise BackupError("Cannot install Parquet support; rerun the Gaze installer") from exc


def validate_history(path: Path, version: object) -> int:
    if type(version) is not int or version not in (1, HISTORY_VERSION):
        raise BackupError(f"Unsupported history schema version: {version}")
    try:
        import pyarrow as pa
        import pyarrow.compute as pc
        import pyarrow.parquet as parquet
        with parquet.ParquetFile(path) as source:
            if tuple(source.schema_arrow.names) != (FIELDS if version == 1 else VERSIONED_FIELDS):
                raise BackupError("History columns do not match the schema")
            for field in source.schema_arrow:
                expected = pa.timestamp("us", tz="UTC") if field.name.endswith("_at") else pa.string()
                if field.name == "revision":
                    expected = pa.uint64()
                if field.type != expected:
                    raise BackupError(f"Invalid history type for {field.name}")
            count = 0
            for batch in source.iter_batches(batch_size=65536):
                if any(column.null_count for column in batch.columns):
                    raise BackupError("History contains null values")
                for column in batch.columns[:2]:
                    if not pc.all(pc.match_substring_regex(
                            column, r"^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")).as_py():
                        raise BackupError("Invalid history UUID")
                if pc.any(pc.greater_equal(batch.column("started_at"), batch.column("ended_at"))).as_py():
                    raise BackupError("Invalid history interval")
                count += batch.num_rows
            if count != source.metadata.num_rows:
                raise BackupError("History row count does not match the Parquet metadata")
            return count
    except BackupError:
        raise
    except ImportError as exc:
        raise BackupError("Parquet support is missing; reinstall the Gaze management dependencies") from exc
    except Exception as exc:
        raise BackupError(f"History Parquet is unreadable: {exc}") from exc
