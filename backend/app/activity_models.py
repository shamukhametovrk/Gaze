"""Validation and response models for activity intervals."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

ActivitySource = Literal["android", "browser_extension", "windows_agent"]
TargetType = Literal["application", "website"]
EndReason = Literal[
    "day_boundary", "periodic_flush", "target_changed", "target_closed", "browser_closed",
    "focus_lost", "screen_off", "device_locked", "system_sleep", "session_ended",
    "collector_stopped", "permission_revoked", "unknown",
]
MeasurementBasis = Literal[
    "android_app_foreground", "active_tab_in_focused_window", "windows_foreground_process"
]


class ActivityIntervalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interval_id: UUID
    revision: int = Field(default=0, ge=0, le=18446744073709551615, strict=True)
    collector_id: UUID
    source: ActivitySource
    target_type: TargetType
    target_id: str = Field(min_length=1, max_length=255)
    measurement_basis: MeasurementBasis
    started_at: datetime
    ended_at: datetime
    end_reason: EndReason

    @field_validator("started_at", "ended_at")
    @classmethod
    def require_timezone_and_normalize(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp must include a timezone")
        return value.astimezone(timezone.utc)

class ActivityInterval(ActivityIntervalInput):
    received_at: datetime


class ActivityIntervalsPage(BaseModel):
    items: list[ActivityInterval]
    next_cursor: str | None
