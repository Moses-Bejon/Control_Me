import os
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from control_me.application.chat_context import ChatContextBuilder
from control_me.application.coordinator import ApplicationCoordinator
from control_me.application.settings import Settings
from control_me.storage.activity_memory import ActivityMemory


class FakeActivityHistory:
    def read_hour(self, hour):
        return "10:15:00 Observation"

    def summaries_for_date(self, on_date, exclude_hour=None):
        return [("09:00:00", "10:00:00", "Earlier summary")]


class FakeImage:
    def thumbnail(self, size):
        self.thumbnail_size = size

    def save(self, path, format):
        Path(path).write_bytes(b"image")


class FakeLanguageModel:
    generate_response = '{"notify": true, "critical": false, "message": "Time to refocus."}'

    def describe_image(self, image_path, api_key, model_id, prompt, use_local_model):
        self.image_path = image_path
        return "  Productive work\n and focus  "

    def generate_text(self, messages, api_key, model_id, use_local_model):
        return self.generate_response

    def summarize_text(self, observations, api_key, model_id, use_local_model, prompt):
        return "A productive hour."


class FakeWorkflowHistory(FakeActivityHistory):
    def __init__(self):
        self.observations = []
        self.saved_summaries = []

    def append_observation(self, observed_at, description):
        self.observations.append((observed_at, description))

    def completed_unsummarized_hours(self, now=None):
        return [datetime(2026, 12, 17, 9)]

    def has_summary(self, hour):
        return any(saved[0] == hour for saved in self.saved_summaries)

    def read_hour(self, hour):
        return "09:30:00 Worked on project"

    def save_summary(self, hour, summary, observations, capture_interval_seconds):
        self.saved_summaries.append((hour, summary, observations, capture_interval_seconds))


class ApplicationPolicyTests(unittest.TestCase):
    def test_chat_context_is_chronological_and_keeps_system_prompt_first(self):
        messages = ChatContextBuilder.build(
            FakeActivityHistory(),
            datetime(2026, 12, 17, 10),
            [
                {
                    "role": "user",
                    "content": "Question",
                    "ts": "2026-12-17 10:20:00",
                },
                {
                    "role": "assistant",
                    "content": "Answer",
                    "ts": "2026-12-17 10:21:00",
                },
            ],
        )

        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual(
            [message["content"] for message in messages[1:]],
            [
                "[2026-12-17 10:00:00] Earlier summary",
                "[2026-12-17 10:15:00] Observation",
                "[2026-12-17 10:20:00] Question",
                "Answer",
            ],
        )

    def test_capture_interval_uses_default_and_enforces_minimum(self):
        self.assertEqual(Settings.parse_capture_interval(None), 120)
        self.assertEqual(Settings.parse_capture_interval("invalid"), 120)
        self.assertEqual(Settings.parse_capture_interval("1"), 5)
        self.assertEqual(Settings.parse_capture_interval("30"), 30)

    def test_settings_round_trip(self):
        settings = Settings(
            api_key="test-key",
            model_id="test-model",
            capture_interval_seconds=45,
            use_local_model=True,
            dark_mode=True,
            icon_scheme="basic",
            activity_data_directory="/tmp/control-me-test",
        )
        with TemporaryDirectory() as directory:
            env_file = str(Path(directory) / ".env")
            settings.save(env_file)
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(Settings.load(env_file), settings)

    def test_summary_reconciliation_only_checks_the_previous_24_hours(self):
        now = datetime(2026, 12, 17, 12)
        with TemporaryDirectory() as directory:
            history = ActivityMemory(directory)
            older_hour = now - timedelta(hours=25)
            cutoff_hour = now - timedelta(hours=24)
            recent_hour = now - timedelta(hours=1)
            for hour in (older_hour, cutoff_hour, recent_hour):
                history.append_observation(hour, "Recorded activity")

            with patch.object(
                history, "has_summary", wraps=history.has_summary
            ) as has_summary:
                pending = history.completed_unsummarized_hours(now)

            self.assertEqual(pending, [cutoff_hour, recent_hour])
            self.assertEqual(
                [call.args[0] for call in has_summary.call_args_list],
                [cutoff_hour, recent_hour],
            )
            self.assertTrue(history.hourly_file_path(older_hour).exists())

    def test_capture_workflow_runs_off_ui_and_persists_observation(self):
        history = FakeWorkflowHistory()
        model = FakeLanguageModel()
        captured_fallback_choices = []

        application = ApplicationCoordinator(
            history,
            lambda use_flashing_fallback: (
                captured_fallback_choices.append(use_flashing_fallback) or FakeImage()
            ),
            model,
        )
        try:
            result = application.submit_capture(Settings()).result(timeout=2)
        finally:
            application.shutdown()

        self.assertEqual(result.description, "Productive work and focus")
        self.assertEqual(captured_fallback_choices, [False])
        self.assertEqual(history.observations[0][1], result.description)
        self.assertFalse(Path(model.image_path).exists())

    def test_application_owns_hourly_summary_generation_and_persistence(self):
        history = FakeWorkflowHistory()
        application = ApplicationCoordinator(
            history, lambda _fallback: FakeImage(), FakeLanguageModel()
        )
        try:
            jobs = application.submit_missing_hourly_summaries(
                datetime(2026, 12, 17, 10), Settings()
            )
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0][1].result(timeout=2), "A productive hour.")
        finally:
            application.shutdown()

        self.assertEqual(history.saved_summaries[0][1], "A productive hour.")

    def test_feedback_workflow_assembles_prompt_and_returns_a_decision(self):
        application = ApplicationCoordinator(
            FakeWorkflowHistory(), lambda _fallback: FakeImage(), FakeLanguageModel()
        )
        try:
            future = application.submit_feedback_notification(
                datetime(2026, 12, 17, 10), [], Settings()
            )
            result = future.result(timeout=2)
        finally:
            application.shutdown()

        self.assertIn("currently happening", result.messages[-1]["content"])
        self.assertEqual(result.notification.message, "Time to refocus.")
        self.assertFalse(result.notification.critical)

    def test_chat_workflow_assembles_context_and_generates_reply(self):
        model = FakeLanguageModel()
        model.generate_response = "generated reply"
        application = ApplicationCoordinator(
            FakeWorkflowHistory(), lambda _fallback: FakeImage(), model
        )
        try:
            result = application.submit_chat(
                datetime(2026, 12, 17, 10),
                [{"role": "user", "content": "Question", "ts": "2026-12-17 10:20:00"}],
                Settings(),
            ).result(timeout=2)
        finally:
            application.shutdown()

        self.assertEqual(result.reply, "generated reply")
        self.assertEqual(result.messages[-1]["content"], "[2026-12-17 10:20:00] Question")


if __name__ == "__main__":
    unittest.main()
