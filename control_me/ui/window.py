import os
from concurrent.futures import Future
from datetime import datetime, timedelta
import traceback

import markdown
from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QCloseEvent, QColor, QPalette, QResizeEvent
from PyQt6.QtWidgets import QMainWindow, QMessageBox, QFrame, QLabel, QVBoxLayout

from control_me.application.coordinator import (
    ApplicationCoordinator,
    CaptureResult,
    ChatResult,
    FeedbackResult,
)
from control_me.application.errors import (
    DescriptionGenerationError,
    FlashFreeCaptureUnavailable,
)
from control_me.application.settings import (
    DEFAULT_MODEL_ID,
    Settings,
)
from control_me.ui.interface import UiMainWindow
from control_me.ui.future_bridge import CompletionHandler, FutureBridge

SCRLLM_ENV_FILE = os.getenv("SCRLLM_ENV_FILE", ".env")
PAUSE_REMINDER_INTERVAL_MILLISECONDS = 120_000
COMPACT_WINDOW_WIDTH = 360
COMPACT_WINDOW_HEIGHT = 170

class ChatMessageWidget(QFrame):
    def __init__(self, message: str, is_user: bool) -> None:
        super().__init__()
        self.is_user = is_user
        
        # Create layout and label
        layout = QVBoxLayout()
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(0)
        
        # Convert markdown to HTML
        html_content = markdown.markdown(message, extensions=['nl2br', 'extra'])
        
        label = QLabel(html_content)
        label.setWordWrap(True)
        
        # Set alignment based on message type
        if is_user:
            label.setAlignment(Qt.AlignmentFlag.AlignRight)
        else:
            label.setAlignment(Qt.AlignmentFlag.AlignLeft)
        
        layout.addWidget(label)
        self.setLayout(layout)
        
        # Apply palette-based coloring (respects app theme)
        self._apply_palette(is_user)
    
    def _apply_palette(self, is_user: bool) -> None:
        palette = self.palette()
        if is_user:
            palette.setColor(QPalette.ColorRole.Window, QColor("#E3F2FD"))
        else:
            palette.setColor(QPalette.ColorRole.Window, QColor("#F5F5F5"))
        self.setPalette(palette)
        self.setAutoFillBackground(True)


class ScreenshotAnalyzer(QMainWindow, UiMainWindow):
    def __init__(self, application: ApplicationCoordinator) -> None:
        super().__init__()
        self.setup_ui(self)

        self.application = application
        self.compact_mode = False
        self.capture_in_progress = False
        self.capture_paused = False
        self.use_flashing_capture = False
        self.chat_future = None
        self.feedback_future = None
        self.conversation = []
        self.summary_futures = {}
        self.active_hour = self.current_hour()
        self.future_bridge = FutureBridge(self)
        self.future_bridge.completed.connect(self._handle_future_completion)
        
        self.load_config()
        venvpath = os.getenv("VENVPATH", os.path.expanduser("~/.control_me/"))
        self.prompts_log_path = os.path.join(venvpath, "prompts.log")
        
        # Clear prompts.log at the start of a new session
        try:
            with open(self.prompts_log_path, "w") as log_file:
                pass  # Opening in write mode clears the file
        except Exception as e:
            print(f"Failed to clear prompts.log: {e}")
        
        # Replace QTextEdit with scrollable message container
        self._setup_chat_container()
        
        self.apply_config_to_controls()
        self.setup_runtime_ui()
        self.setup_tray_icon()
        self.setup_capture_timer()
        self.setup_pause_reminder_timer()
        self.setup_hourly_summary_timer()
        self.reconcile_completed_hours()

        QTimer.singleShot(250, self.capture_and_describe)
    
    def _setup_chat_container(self) -> None:
        from PyQt6.QtWidgets import QScrollArea
        
        # Find and remove the old conversation_text widget
        layout = self.tab1_layout
        layout.removeWidget(self.conversation_text)
        self.conversation_text.deleteLater()
        
        # Create scroll area
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setStyleSheet("QScrollArea { border: none; }")
        
        # Create container widget and layout for messages
        container = QFrame()
        container_layout = QVBoxLayout()
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(10)
        container_layout.addStretch()
        container.setLayout(container_layout)
        
        scroll_area.setWidget(container)
        layout.addWidget(scroll_area, stretch=1)
        
        # Store references
        self.conversation_text = scroll_area
        self.chat_messages_container = container
        self.chat_messages_layout = container_layout

    def notify(self, message: str, critical: bool = False) -> None:
        """Show a brief desktop notification.

        Uses the system tray if available; otherwise falls back to updating the status label.
        """
        try:
            from PyQt6.QtWidgets import QSystemTrayIcon

            if QSystemTrayIcon.isSystemTrayAvailable() and getattr(self, "tray_icon", None):
                # Use the tray icon to display a transient notification
                self.tray_icon.showMessage(
                    "ControlMe",
                    message,
                    QSystemTrayIcon.MessageIcon.Critical if critical else QSystemTrayIcon.MessageIcon.Warning,
                    3000,
                )
                return
        except Exception:
            traceback.print_exc()

        # Fallback when no system tray is available, or tray notifications fail.
        try:
            self.status_label.setText(message)
        except Exception:
            traceback.print_exc()

    def setup_tray_icon(self) -> None:
        """Create and show a system tray icon if the platform supports it.

        This enables non-modal notifications using QSystemTrayIcon.showMessage.
        Adds a context menu with an Exit action so the user can quit from the tray.
        """
        try:
            from PyQt6.QtWidgets import QSystemTrayIcon, QMenu, QApplication
            from PyQt6.QtGui import QIcon, QAction

            if QSystemTrayIcon.isSystemTrayAvailable():
                self.tray_icon = QSystemTrayIcon(self)
                # Use the window icon if available; otherwise an empty QIcon
                icon = self.windowIcon() or QIcon(self)
                self.tray_icon.setIcon(icon)
                self.tray_icon.setToolTip("Control Me")

                # Build a simple context menu with an Exit
                tray_menu = QMenu(self)
                exit_action = QAction("Exit", self)
                exit_action.triggered.connect(lambda: QApplication.instance().quit())
                tray_menu.addAction(exit_action)

                # Attach the menu to the tray icon
                try:
                    self.tray_icon.setContextMenu(tray_menu)
                except Exception:
                    # Some platforms may require a different API; ignore if it fails
                    traceback.print_exc()

                # Ensure the tray icon is visible so showMessage will work on many platforms
                self.tray_icon.show()
            else:
                self.tray_icon = None
        except Exception:
            # If creating a tray icon fails for any reason, keep going without it
            self.tray_icon = None
            traceback.print_exc()

    def load_config(self) -> None:
        settings = Settings.load(SCRLLM_ENV_FILE)
        self.settings = settings
        self.LLM_API_MODEL = settings.api_key
        self.LLM_MODEL_ID = settings.model_id
        self.CAPTURE_INTERVAL_SECONDS = settings.capture_interval_seconds
        self.OLLAMA = str(int(settings.use_local_model))
        self.DARK_MODE = str(int(settings.dark_mode))
        self.ICON_SCHEME = settings.icon_scheme
        self.ACTIVITY_DATA_DIRECTORY = settings.activity_data_directory

    def watch_future(
        self,
        future: Future,
        handler: CompletionHandler,
    ) -> None:
        self.future_bridge.watch(future, handler)

    def _handle_future_completion(
        self, handler: CompletionHandler, future: Future
    ) -> None:
        try:
            result = future.result()
        except Exception as error:
            handler(None, error)
        else:
            handler(result, None)

    def log_prompt_response(
        self, speaker: str, message: str | list[dict[str, str]]
    ) -> None:
        try:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with open(self.prompts_log_path, "a") as log_file:
                if speaker == "User":
                    # Add separator before user messages
                    log_file.write("\n" + "=" * 80 + "\n")
                log_file.write(f"[{timestamp}] {speaker}:\n{message}\n")
        except Exception as e:
            print(f"Failed to log prompt/response: {e}")

    def parse_capture_interval(self, value: str | None) -> int:
        return Settings.parse_capture_interval(value)

    def apply_config_to_controls(self) -> None:
        self.api_key_input.setText(self.LLM_API_MODEL)
        self.model_id_input.setText(self.LLM_MODEL_ID)
        self.capture_interval_input.setText(str(self.CAPTURE_INTERVAL_SECONDS))
        self.icon_scheme_combobox.setCurrentText(self.ICON_SCHEME)
        self.ollama_checkbox.setChecked(self.OLLAMA == "1")
        self.dark_mode_checkbox.setChecked(self.DARK_MODE == "1")

    def setup_runtime_ui(self) -> None:
        self.latest_description = ""
        self.saved_config_values = self.config_control_values()
        self.has_unsaved_config_changes = False
        self.setup_unsaved_changes_warning()
        self.status_label.setText(f"Capturing every {self.CAPTURE_INTERVAL_SECONDS} seconds.")
        self.setWindowTitle("ControlMe")
        self.pause_button.clicked.connect(self.toggle_capture_loop)
        self.send_button.clicked.connect(self.send_chat_message)
        self.message_input.returnPressed.connect(self.send_chat_message)
        self.save_button.clicked.connect(self.save_config)
        self.reset_config.clicked.connect(self.reset_configurations)
        self.capture_interval_input.returnPressed.connect(self.save_config)
        self.api_key_input.textChanged.connect(self.update_unsaved_changes_warning)
        self.model_id_input.textChanged.connect(self.update_unsaved_changes_warning)
        self.capture_interval_input.textChanged.connect(self.update_unsaved_changes_warning)
        self.icon_scheme_combobox.currentTextChanged.connect(self.update_unsaved_changes_warning)
        self.ollama_checkbox.toggled.connect(self.update_unsaved_changes_warning)
        self.dark_mode_checkbox.toggled.connect(self.update_unsaved_changes_warning)
        self.update_compact_label()
        self.update_compact_mode()

    def setup_unsaved_changes_warning(self) -> None:
        """Add a persistent warning for settings changed but not saved to disk."""
        self.unsaved_changes_label = QLabel(
            "Unsaved changes — press Save to apply them.", self.tab2_content
        )
        self.unsaved_changes_label.setWordWrap(True)
        self.unsaved_changes_label.setStyleSheet(
            "QLabel { color: #8A4B00; background: #FFF3CD; "
            "border: 1px solid #FFDA6A; border-radius: 4px; padding: 8px; }"
        )
        self.unsaved_changes_label.setVisible(False)
        self.tab2_layout.insertWidget(
            self.tab2_layout.indexOf(self.pause_button), self.unsaved_changes_label
        )

    def config_control_values(self) -> tuple[str, str, str, str, bool, bool]:
        """Return the editable configuration as it is currently displayed."""
        return (
            self.api_key_input.text(),
            self.model_id_input.text(),
            self.capture_interval_input.text(),
            self.icon_scheme_combobox.currentText(),
            self.ollama_checkbox.isChecked(),
            self.dark_mode_checkbox.isChecked(),
        )

    def update_unsaved_changes_warning(self, *_args: object) -> None:
        self.has_unsaved_config_changes = (
            self.config_control_values() != self.saved_config_values
        )
        self.unsaved_changes_label.setVisible(self.has_unsaved_config_changes)

    def mark_config_saved(self) -> None:
        self.saved_config_values = self.config_control_values()
        self.has_unsaved_config_changes = False
        self.unsaved_changes_label.setVisible(False)

    def send_chat_message(self) -> None:
        message = self.message_input.text().strip()
        if not message or self.chat_future is not None:
            return

        self.message_input.clear()
        # Timestamp the outgoing user message for chronological interleaving
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.conversation.append({"role": "user", "content": message, "ts": ts})
        self.append_chat_message("You", message)

        self.load_config()

        self.chat_future = self.application.submit_chat(
            self.active_hour, self.conversation, self.settings
        )
        self.message_input.setEnabled(False)
        self.send_button.setEnabled(False)
        self.watch_future(self.chat_future, self.handle_chat_completion)

    def handle_chat_completion(
        self, result: object | None, error: Exception | None
    ) -> None:
        if error is not None:
            self.handle_chat_error(str(error))
        elif isinstance(result, ChatResult):
            self.log_prompt_response("System", result.messages)
            self.handle_chat_finished(result.reply)
        else:
            self.handle_chat_error("The chat workflow returned an invalid result.")

    def handle_chat_finished(self, reply: str) -> None:
        reply = reply.strip()
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        # Timestamp assistant reply for chronological interleaving but do NOT expose timestamp in content
        self.conversation.append({"role": "assistant", "content": reply, "ts": ts})
        self.append_chat_message("ControlMe", reply)
        self.log_prompt_response("ControlMe", reply)
        self.finish_chat()

    def handle_chat_error(self, error: str) -> None:
        reply = f"I couldn't generate a reply: {error}"
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.conversation.append({"role": "assistant", "content": reply, "ts": ts})
        self.append_chat_message("ControlMe", reply)
        self.log_prompt_response("ControlMe", reply)
        self.finish_chat()

    def finish_chat(self) -> None:
        self.chat_future = None
        self.message_input.setEnabled(True)
        self.send_button.setEnabled(True)
        self.message_input.setFocus()

    def append_chat_message(self, speaker: str, message: str) -> None:
        is_user = speaker == "You"
        msg_widget = ChatMessageWidget(message, is_user)
        
        # Insert before the stretch at the end
        self.chat_messages_layout.insertWidget(
            self.chat_messages_layout.count() - 1,
            msg_widget
        )
        
        # Scroll to bottom
        scrollbar = self.conversation_text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def setup_capture_timer(self) -> None:
        self.capture_timer = QTimer(self)
        self.capture_timer.setInterval(self.CAPTURE_INTERVAL_SECONDS * 1000)
        self.capture_timer.timeout.connect(self.capture_and_describe)
        self.capture_timer.start()
        self.capture_paused = False
        self.pause_button.setText("⏸ Pause")
        self.update_compact_label()

    def setup_pause_reminder_timer(self) -> None:
        """Remind the user until they resume a paused capture loop."""
        self.pause_reminder_timer = QTimer(self)
        self.pause_reminder_timer.setInterval(PAUSE_REMINDER_INTERVAL_MILLISECONDS)
        self.pause_reminder_timer.timeout.connect(self.send_pause_reminder)

    def send_pause_reminder(self) -> None:
        if self.capture_paused:
            self.notify(
                "ControlMe is still paused. Select Resume to restart activity capture.",
                critical=True,
            )

    def setup_hourly_summary_timer(self) -> None:
        self.hourly_summary_timer = QTimer(self)
        self.hourly_summary_timer.setSingleShot(True)
        self.hourly_summary_timer.timeout.connect(self.rollover_hour)
        self.schedule_next_hour_rollover()

    @staticmethod
    def current_hour(now: datetime | None = None) -> datetime:
        return (now or datetime.now()).replace(minute=0, second=0, microsecond=0)

    def schedule_next_hour_rollover(self) -> None:
        now = datetime.now()
        next_hour = (now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
        milliseconds = max(1, int((next_hour - now).total_seconds() * 1000))
        self.hourly_summary_timer.start(milliseconds)

    def rollover_hour(self) -> None:
        self.active_hour = self.current_hour()
        self.reconcile_completed_hours()
        self.schedule_next_hour_rollover()

    def reconcile_completed_hours(self) -> None:
        self.load_config()
        for completed_hour, future in self.application.submit_missing_hourly_summaries(
            self.active_hour, self.settings
        ):
            self.summary_futures[completed_hour] = future
            self.watch_future(
                future,
                lambda result, error, hour=completed_hour: self.handle_summary_completion(
                    hour, result, error
                ),
            )

    def handle_summary_completion(
        self, hour: datetime, result: object | None, error: Exception | None
    ) -> None:
        self.summary_futures.pop(hour, None)
        if error is not None:
            print(f"Unable to summarise {hour:%Y-%m-%d %H:00}: {error}")

    def set_capture_loop_paused(
        self,
        paused: bool,
        message: str | None = None,
        notify_immediately: bool = False,
    ) -> None:
        self.capture_paused = paused
        if paused:
            self.capture_timer.stop()
            self.pause_button.setText("▶ Resume")
            if message:
                self.status_label.setText(message)
            if not self.pause_reminder_timer.isActive():
                self.pause_reminder_timer.start()
            if notify_immediately:
                self.notify(message or "ControlMe paused activity capture.", critical=True)
        else:
            self.pause_button.setText("⏸ Pause")
            self.status_label.setText(message or f"Capturing every {self.CAPTURE_INTERVAL_SECONDS} seconds.")
            self.capture_timer.start()
            self.pause_reminder_timer.stop()
        self.update_compact_label()

    def toggle_capture_loop(self) -> None:
        if self.capture_paused:
            self.set_capture_loop_paused(False, f"Capturing every {self.CAPTURE_INTERVAL_SECONDS} seconds.")
            QTimer.singleShot(250, self.capture_and_describe)
        else:
            self.set_capture_loop_paused(True, "Capture loop paused.")

    def save_config(self) -> None:
        llm_api_model = self.api_key_input.text()
        llm_model_id = self.model_id_input.text() or DEFAULT_MODEL_ID
        capture_interval_seconds = self.parse_capture_interval(self.capture_interval_input.text())
        icon_scheme = self.icon_scheme_combobox.currentText()

        Settings(
            api_key=llm_api_model,
            model_id=llm_model_id,
            capture_interval_seconds=capture_interval_seconds,
            use_local_model=self.ollama_checkbox.isChecked(),
            dark_mode=self.dark_mode_checkbox.isChecked(),
            icon_scheme=icon_scheme,
            activity_data_directory=self.ACTIVITY_DATA_DIRECTORY,
        ).save(SCRLLM_ENV_FILE)

        self.load_config()
        self.apply_config_to_controls()
        self.mark_config_saved()
        self.restart_capture_timer()
        self.status_label.setText(f"Capturing every {self.CAPTURE_INTERVAL_SECONDS} seconds.")
        self.show_message("Configuration saved successfully!")

    def reset_configurations(self) -> None:
        Settings().save(SCRLLM_ENV_FILE)

        self.load_config()
        self.apply_config_to_controls()
        self.mark_config_saved()
        self.restart_capture_timer()
        self.status_label.setText(f"Capturing every {self.CAPTURE_INTERVAL_SECONDS} seconds.")
        self.latest_description = ""
        self.update_compact_label()
        self.show_message("Configuration reset successfully!")

    def possibly_give_feedback_notification(self) -> None:
        """Ask the coach whether the latest activity warrants a notification.

        This runs separately from user-initiated chat so a slow notification decision never
        blocks sending a message.  At most one decision can be in flight at a time.
        """
        if self.feedback_future is not None:
            return

        self.load_config()
        future = self.application.submit_feedback_notification(
            self.active_hour, self.conversation, self.settings
        )
        self.feedback_future = future
        self.watch_future(future, self.handle_feedback_notification_completion)

    def handle_feedback_notification_completion(
        self, result: object | None, error: Exception | None
    ) -> None:
        self.feedback_future = None
        if error is not None:
            print(f"Unable to generate feedback notification: {error}")
            return

        feedback = result
        if not isinstance(feedback, FeedbackResult):
            print("Feedback workflow returned an invalid result.")
            return

        self.log_prompt_response("System", feedback.messages)
        self.log_prompt_response("ControlMe", feedback.raw_response)
        if feedback.notification is None:
            return

        message = feedback.notification.message
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.conversation.append({"role": "assistant", "content": message, "ts": ts})
        self.append_chat_message("ControlMe", message)
        self.notify(message, critical=feedback.notification.critical)

    def restart_capture_timer(self) -> None:
        self.capture_timer.stop()
        self.capture_timer.setInterval(self.CAPTURE_INTERVAL_SECONDS * 1000)
        if not self.capture_paused:
            self.capture_timer.start()

    def capture_and_describe(self) -> None:
        if self.capture_in_progress or self.capture_paused:
            return

        self.capture_in_progress = True
        self.status_label.setText("Capturing screenshot...")
        self.update_compact_label()
        QTimer.singleShot(150, self.perform_capture)

    def perform_capture(self) -> None:
        self.load_config()
        model_id = self.settings.model_id.strip()
        if not model_id:
            self.set_capture_loop_paused(
                True,
                "Capture loop paused because the model ID is missing.",
                notify_immediately=True,
            )
            self.capture_in_progress = False
            self.show_error_message("Model ID is required.")
            return

        self.status_label.setText("Capturing screenshot and generating description...")
        self.update_compact_label()
        future = self.application.submit_capture(
            self.settings, use_flashing_fallback=self.use_flashing_capture
        )
        self.watch_future(future, self.handle_capture_completion)

    def handle_capture_completion(
        self, result: object | None, error: Exception | None
    ) -> None:
        if error is not None:
            if isinstance(error, FlashFreeCaptureUnavailable):
                if self.confirm_flashing_capture(error):
                    self.use_flashing_capture = True
                    self.perform_capture()
                else:
                    self.capture_in_progress = False
                    self.set_capture_loop_paused(
                        True,
                        "Capture paused. Install the GNOME Wayland capture dependencies for flash-free screenshots.",
                    )
                return

            if isinstance(error, ImportError):
                self.set_capture_loop_paused(
                    True,
                    "Capture loop paused because pyscreenshot is missing.",
                    notify_immediately=True,
                )
                self.capture_in_progress = False
                self.show_error_message(str(error))
                return

            if isinstance(error, DescriptionGenerationError):
                self.set_capture_loop_paused(
                    True,
                    "Capture loop paused because description generation failed.",
                    notify_immediately=True,
                )
                self.show_error_message(str(error))
                self.finish_capture_cycle()
                return

            self.handle_screen_capture_error(error)
            return

        if not isinstance(result, CaptureResult):
            self.handle_screen_capture_error(
                RuntimeError("Capture workflow returned an invalid result.")
            )
            return

        self.handle_description_finished(result)

    def confirm_flashing_capture(self, error: Exception) -> bool:
        message_box = QMessageBox(self)
        message_box.setIcon(QMessageBox.Icon.Warning)
        message_box.setWindowTitle("Flash-free capture unavailable")
        message_box.setText(
            "Control Me could not take a flash-free screenshot in this GNOME Wayland session."
        )
        message_box.setInformativeText(
            f"{error}\n\n"
            "If the ScreenCast dependencies are missing, install them to restore flash-free "
            "screenshots:\n"
            "sudo apt install python3-gi gir1.2-gstreamer-1.0 "
            "gir1.2-gst-plugins-base-1.0 gstreamer1.0-pipewire "
            "gstreamer1.0-plugins-base\n\n"
            "Continue with regular screenshots instead? They may flash the screen. "
            "This choice applies until Control Me is restarted."
        )
        continue_button = message_box.addButton(
            "Continue (screenshots may flash)", QMessageBox.ButtonRole.AcceptRole
        )
        pause_button = message_box.addButton(
            "Pause capture", QMessageBox.ButtonRole.RejectRole
        )
        message_box.setDefaultButton(pause_button)
        message_box.exec()
        return message_box.clickedButton() is continue_button

    def handle_screen_capture_error(self, error: Exception) -> None:
        self.set_capture_loop_paused(
            True, f"Capture loop paused because screen capture failed: {error}",
            notify_immediately=True,
        )
        self.capture_in_progress = False
        print(f"Screen capture failed: {error}")
        self.show_error_message(str(error))

    def handle_description_finished(self, result: CaptureResult) -> None:
        self.latest_description = result.description
        try:
            self.possibly_give_feedback_notification()
        except Exception:
            # Don't allow notification failures to interrupt the capture flow.
            traceback.print_exc()
        self.status_label.setText(
            f"Last updated {result.observed_at.strftime('%H:%M:%S')} | every "
            f"{self.CAPTURE_INTERVAL_SECONDS} seconds"
            f"{' | regular screenshots may flash' if result.used_flashing_fallback else ''}"
        )
        self.update_compact_label()
        self.finish_capture_cycle()

    def finish_capture_cycle(self) -> None:
        self.capture_in_progress = False

        if not self.capture_paused and not self.capture_timer.isActive():
            self.capture_timer.start()
        self.update_compact_label()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.update_compact_mode()

    def update_compact_mode(self) -> None:
        if not hasattr(self, "tab_widget") or not hasattr(self, "compact_label"):
            return

        compact = self.width() <= COMPACT_WINDOW_WIDTH or self.height() <= COMPACT_WINDOW_HEIGHT
        if compact == getattr(self, "compact_mode", False):
            return

        self.compact_mode = compact
        self.tab_widget.setVisible(not compact)
        self.compact_label.setVisible(compact)

        if compact:
            self.verticalLayout.setContentsMargins(6, 6, 6, 6)
            self.verticalLayout.setSpacing(0)
        else:
            self.verticalLayout.setContentsMargins(20, 20, 20, 20)
            self.verticalLayout.setSpacing(20)

        self.update_compact_label()

    def update_compact_label(self) -> None:
        if not hasattr(self, "compact_label"):
            return

        self.compact_label.setText("Open chat to ask about your activity.")

    def show_message(self, message: str) -> None:
        message_box = QMessageBox(self)
        message_box.setWindowTitle("Message")
        message_box.setIcon(QMessageBox.Icon.NoIcon)
        message_box.setText(message)
        message_box.exec()

    def show_error_message(self, error: str) -> None:
        error_message = QMessageBox(self)
        error_message.setIcon(QMessageBox.Icon.Critical)
        error_message.setWindowTitle("Error")
        error_message.setText(f"Error occurred. Please try again. Error: {error}")
        error_message.exec()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.future_bridge.shutdown()
        self.application.shutdown()
        event.accept()
