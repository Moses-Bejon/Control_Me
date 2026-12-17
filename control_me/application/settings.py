"""Application settings and their environment-file persistence."""

from __future__ import annotations

import os
from dataclasses import dataclass

import dotenv


DEFAULT_MODEL_ID = "gemini/gemini-3.1-flash-lite"
DEFAULT_CAPTURE_INTERVAL_SECONDS = 120
DEFAULT_ACTIVITY_DATA_DIRECTORY = "~/.control_me/activity"


@dataclass(frozen=True)
class Settings:
    api_key: str = ""
    model_id: str = DEFAULT_MODEL_ID
    capture_interval_seconds: int = DEFAULT_CAPTURE_INTERVAL_SECONDS
    use_local_model: bool = False
    dark_mode: bool = False
    icon_scheme: str = "default"
    activity_data_directory: str = DEFAULT_ACTIVITY_DATA_DIRECTORY

    @staticmethod
    def parse_capture_interval(value: str | None) -> int:
        try:
            interval = int(value) if value else DEFAULT_CAPTURE_INTERVAL_SECONDS
        except ValueError:
            interval = DEFAULT_CAPTURE_INTERVAL_SECONDS
        return max(5, interval)

    @classmethod
    def load(cls, env_file: str) -> "Settings":
        dotenv.load_dotenv(env_file, override=True)
        return cls(
            api_key=os.getenv("LLM_API_KEY") or "",
            model_id=os.getenv("LLM_MODEL_ID") or DEFAULT_MODEL_ID,
            capture_interval_seconds=cls.parse_capture_interval(
                os.getenv("CAPTURE_INTERVAL_SECONDS")
            ),
            use_local_model=(os.getenv("OLLAMA") or "0") == "1",
            dark_mode=(os.getenv("DARK_MODE") or "0") == "1",
            icon_scheme=os.getenv("ICON_SCHEME") or "default",
            activity_data_directory=(
                os.getenv("ACTIVITY_DATA_DIRECTORY")
                or DEFAULT_ACTIVITY_DATA_DIRECTORY
            ),
        )

    def save(self, env_file: str) -> None:
        with open(env_file, "w", encoding="utf-8") as file:
            file.write(f"LLM_API_KEY={self.api_key}\n")
            file.write(f"LLM_MODEL_ID={self.model_id}\n")
            file.write(
                f"CAPTURE_INTERVAL_SECONDS={self.capture_interval_seconds}\n"
            )
            file.write(f"OLLAMA={int(self.use_local_model)}\n")
            file.write(f"DARK_MODE={int(self.dark_mode)}\n")
            file.write(f"ICON_SCHEME={self.icon_scheme}\n")
            file.write(
                f"ACTIVITY_DATA_DIRECTORY={self.activity_data_directory}\n"
            )
