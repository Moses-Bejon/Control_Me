"""Framework-independent application workflows and background task execution."""

from __future__ import annotations

import json
import os
import tempfile
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from threading import Lock

from control_me.application.chat_context import ChatContextBuilder
from control_me.application.errors import DescriptionGenerationError
from control_me.application.ports import (
    ActivityHistoryPort,
    LanguageModelPort,
    ScreenCapturePort,
)
from control_me.application.settings import Settings
from control_me.prompts.templates import (
    CAPTURE_PROMPT,
    FEEDBACK_NOTIFICATION_PROMPT,
    HOURLY_SUMMARY_PROMPT,
)


@dataclass(frozen=True)
class CaptureResult:
    description: str
    observed_at: datetime
    used_flashing_fallback: bool


@dataclass(frozen=True)
class ChatResult:
    messages: list[dict[str, str]]
    reply: str


@dataclass(frozen=True)
class FeedbackNotification:
    message: str
    critical: bool


@dataclass(frozen=True)
class FeedbackResult:
    messages: list[dict[str, str]]
    raw_response: str
    notification: FeedbackNotification | None


class ApplicationCoordinator:
    def __init__(
        self,
        activity_history: ActivityHistoryPort,
        screen_capture: ScreenCapturePort,
        language_model: LanguageModelPort,
        executor: ThreadPoolExecutor | None = None,
    ) -> None:
        self._activity_history = activity_history
        self._screen_capture = screen_capture
        self._language_model = language_model
        self._executor = executor or ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="control-me"
        )
        self._summary_executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="control-me-summary"
        )
        self._owns_executor = executor is None
        self._queued_summary_hours: set[datetime] = set()
        self._summary_lock = Lock()

    def build_chat_context(
        self, active_hour: datetime, conversation: list[dict[str, str]]
    ) -> list[dict[str, str]]:
        return ChatContextBuilder.build(
            self._activity_history, active_hour, conversation
        )

    def submit_capture(
        self, settings: Settings, use_flashing_fallback: bool = False
    ) -> Future[CaptureResult]:
        return self._executor.submit(
            self._capture_and_describe, settings, use_flashing_fallback
        )

    def _capture_and_describe(
        self, settings: Settings, use_flashing_fallback: bool
    ) -> CaptureResult:
        image = self._screen_capture(use_flashing_fallback)
        image.thumbnail((1000, 700))

        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as image_file:
                temporary_path = image_file.name
            image.save(temporary_path, "PNG")
            try:
                description = self._language_model.describe_image(
                    temporary_path,
                    settings.api_key,
                    settings.model_id,
                    CAPTURE_PROMPT,
                    settings.use_local_model,
                )
            except Exception as exc:
                raise DescriptionGenerationError(str(exc)) from exc
        finally:
            if temporary_path is not None:
                os.remove(temporary_path)

        observed_at = datetime.now()
        cleaned_description = " ".join(description.split())
        self._activity_history.append_observation(observed_at, cleaned_description)
        return CaptureResult(
            cleaned_description, observed_at, use_flashing_fallback
        )

    def submit_chat(
        self,
        active_hour: datetime,
        conversation: list[dict[str, str]],
        settings: Settings,
    ) -> Future[ChatResult]:
        return self._executor.submit(
            self._generate_chat_reply,
            active_hour,
            [turn.copy() for turn in conversation],
            settings,
        )

    def _generate_chat_reply(
        self,
        active_hour: datetime,
        conversation: list[dict[str, str]],
        settings: Settings,
    ) -> ChatResult:
        messages = self.build_chat_context(active_hour, conversation)
        reply = self._language_model.generate_text(
            messages,
            settings.api_key,
            settings.model_id,
            settings.use_local_model,
        )
        return ChatResult(messages, reply)

    def submit_feedback_notification(
        self,
        active_hour: datetime,
        conversation: list[dict[str, str]],
        settings: Settings,
    ) -> Future[FeedbackResult]:
        return self._executor.submit(
            self._evaluate_feedback,
            active_hour,
            [turn.copy() for turn in conversation],
            settings,
        )

    def _evaluate_feedback(
        self,
        active_hour: datetime,
        conversation: list[dict[str, str]],
        settings: Settings,
    ) -> FeedbackResult:
        messages = self.build_chat_context(active_hour, conversation)
        messages.append({"role": "system", "content": FEEDBACK_NOTIFICATION_PROMPT})
        response = self._language_model.generate_text(
            messages,
            settings.api_key,
            settings.model_id,
            settings.use_local_model,
        )
        try:
            decision = json.loads(response.strip())
        except (json.JSONDecodeError, TypeError) as exc:
            raise ValueError("Model returned malformed feedback JSON.") from exc

        if not isinstance(decision, dict):
            raise ValueError("Model feedback response must be a JSON object.")

        notify = decision.get("notify")
        critical = decision.get("critical")
        message = decision.get("message")
        if (
            not isinstance(notify, bool)
            or not isinstance(critical, bool)
            or not isinstance(message, str)
        ):
            raise ValueError("Model feedback response has an invalid schema.")

        notification = None
        if notify and message.strip():
            notification = FeedbackNotification(message.strip(), critical)
        return FeedbackResult(messages, response, notification)

    def submit_missing_hourly_summaries(
        self, active_hour: datetime, settings: Settings
    ) -> list[tuple[datetime, Future[str | None]]]:
        jobs = []
        for hour in self._activity_history.completed_unsummarized_hours(active_hour):
            hour = hour.replace(minute=0, second=0, microsecond=0)
            with self._summary_lock:
                if (
                    hour in self._queued_summary_hours
                    or self._activity_history.has_summary(hour)
                ):
                    continue
                self._queued_summary_hours.add(hour)

            future = self._summary_executor.submit(self._summarize_hour, hour, settings)
            future.add_done_callback(
                lambda _future, summary_hour=hour: self._forget_summary(summary_hour)
            )
            jobs.append((hour, future))
        return jobs

    def _summarize_hour(self, hour: datetime, settings: Settings) -> str | None:
        observations = self._activity_history.read_hour(hour)
        if not observations:
            return None

        summary = self._language_model.summarize_text(
            observations,
            settings.api_key,
            settings.model_id,
            settings.use_local_model,
            HOURLY_SUMMARY_PROMPT,
        )
        self._activity_history.save_summary(
            hour, summary, observations, settings.capture_interval_seconds
        )
        return summary

    def _forget_summary(self, hour: datetime) -> None:
        with self._summary_lock:
            self._queued_summary_hours.discard(hour)

    def shutdown(self, wait: bool = False) -> None:
        self._summary_executor.shutdown(wait=wait, cancel_futures=True)
        if self._owns_executor:
            self._executor.shutdown(wait=wait, cancel_futures=True)
