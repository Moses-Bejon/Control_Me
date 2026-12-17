"""Business rules for assembling chronological model context."""

from __future__ import annotations

from datetime import datetime

from control_me.application.ports import ActivityHistoryPort
from control_me.prompts.templates import CHAT_SYSTEM_PROMPT


class ChatContextBuilder:
    @staticmethod
    def build(
        activity_history: ActivityHistoryPort,
        active_hour: datetime,
        conversation: list[dict[str, str]],
    ) -> list[dict[str, str]]:
        current_observations = activity_history.read_hour(active_hour) or ""
        summaries = activity_history.summaries_for_date(
            active_hour.date(), exclude_hour=active_hour
        )
        events: list[tuple[datetime, dict[str, str]]] = []

        for _hour_start, hour_end, summary in summaries:
            try:
                end_time = datetime.strptime(hour_end, "%H:%M:%S").time()
                occurred_at = active_hour.replace(
                    hour=end_time.hour,
                    minute=end_time.minute,
                    second=end_time.second,
                    microsecond=0,
                )
            except (TypeError, ValueError):
                occurred_at = datetime.now()
            content = f"[{occurred_at:%Y-%m-%d %H:%M:%S}] {summary}"
            events.append((occurred_at, {"role": "user", "content": content}))

        for line in current_observations.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                recorded_time = datetime.strptime(line[:8], "%H:%M:%S").time()
                occurred_at = active_hour.replace(
                    hour=recorded_time.hour,
                    minute=recorded_time.minute,
                    second=recorded_time.second,
                    microsecond=0,
                )
                description = line[8:].strip()
            except (TypeError, ValueError):
                occurred_at = active_hour.replace(minute=0, second=0, microsecond=0)
                description = line
            content = f"[{occurred_at:%Y-%m-%d %H:%M:%S}] {description}"
            events.append((occurred_at, {"role": "user", "content": content}))

        for turn in conversation:
            timestamp = turn.get("ts")
            try:
                occurred_at = (
                    datetime.strptime(timestamp, "%Y-%m-%d %H:%M:%S")
                    if timestamp
                    else datetime.now()
                )
            except (TypeError, ValueError):
                occurred_at = datetime.now()

            content = turn.get("content", "")
            if turn.get("role") == "user":
                content = f"[{occurred_at:%Y-%m-%d %H:%M:%S}] {content}"
            role = "user" if turn.get("role") == "user" else "assistant"
            events.append((occurred_at, {"role": role, "content": content}))

        events.sort(key=lambda event: event[0])
        return [{"role": "system", "content": CHAT_SYSTEM_PROMPT}] + [
            message for _occurred_at, message in events
        ]
