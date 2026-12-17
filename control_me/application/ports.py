"""Interfaces for application services and infrastructure adapters."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Protocol


class ActivityHistoryPort(Protocol):
    def append_observation(self, observed_at: datetime, description: str) -> None: ...

    def read_hour(self, hour: datetime) -> str: ...

    def summaries_for_date(
        self, on_date: date, exclude_hour: datetime | None = None
    ) -> list[tuple[str, str, str]]: ...

    def completed_unsummarized_hours(
        self, now: datetime | None = None
    ) -> list[datetime]: ...

    def has_summary(self, hour: datetime) -> bool: ...

    def save_summary(
        self,
        hour: datetime,
        summary: str,
        observations: str,
        capture_interval_seconds: int,
    ) -> None: ...


class LanguageModelPort(Protocol):
    def describe_image(
        self,
        image_path: str,
        api_key: str | None,
        model_id: str,
        prompt: str,
        use_local_model: bool,
    ) -> str: ...

    def generate_text(
        self,
        messages: list[dict[str, Any]],
        api_key: str | None,
        model_id: str,
        use_local_model: bool,
    ) -> str: ...

    def summarize_text(
        self,
        observations: str,
        api_key: str | None,
        model_id: str,
        use_local_model: bool,
        prompt: str,
    ) -> str: ...


class CapturedImagePort(Protocol):
    def thumbnail(self, size: tuple[int, int]) -> None: ...

    def save(self, path: str, format: str) -> Any: ...


class ScreenCapturePort(Protocol):
    def __call__(
        self, use_flashing_fallback: bool = False
    ) -> CapturedImagePort: ...
