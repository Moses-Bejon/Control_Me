"""Composition root for the desktop application."""

from control_me.application.coordinator import ApplicationCoordinator
from control_me.application.settings import Settings
from control_me.integrations.language_model import LanguageModel
from control_me.integrations.screen_capture import ScreenCaptureAdapter
from control_me.storage.activity_memory import ActivityMemory


class ApplicationFactory:
    @staticmethod
    def create(settings: Settings) -> ApplicationCoordinator:
        return ApplicationCoordinator(
            activity_history=ActivityMemory(settings.activity_data_directory),
            screen_capture=ScreenCaptureAdapter(),
            language_model=LanguageModel(),
        )
