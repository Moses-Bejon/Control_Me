import os
import sys

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication

from control_me.application.settings import Settings
from control_me.bootstrap import ApplicationFactory
from control_me.ui.window import ScreenshotAnalyzer


class ApplicationLauncher:
    @staticmethod
    def run() -> None:
        app = QApplication(sys.argv)
        app.setApplicationName("Control Me")
        app.setDesktopFileName("Control_Me")
        app.setWindowIcon(QIcon("icon.ico"))

        env_file = os.getenv("SCRLLM_ENV_FILE", ".env")
        application = ApplicationFactory.create(Settings.load(env_file))
        window = ScreenshotAnalyzer(application)
        window.show()

        sys.exit(app.exec())


if __name__ == "__main__":
    ApplicationLauncher.run()
