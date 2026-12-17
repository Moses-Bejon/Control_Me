import os
import unittest
from unittest.mock import patch

from control_me.application.errors import FlashFreeCaptureUnavailable
from control_me.integrations import screen_capture
from control_me.integrations.screen_capture import ScreenCaptureAdapter


class ScreenCaptureEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.capture = ScreenCaptureAdapter()

    def test_selects_mutter_for_gnome_wayland(self):
        self.assertTrue(
            self.capture.uses_mutter_screencast(
                {"XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}
            )
        )

    def test_does_not_select_mutter_for_gnome_x11(self):
        self.assertFalse(
            self.capture.uses_mutter_screencast(
                {"XDG_SESSION_TYPE": "x11", "XDG_CURRENT_DESKTOP": "GNOME"}
            )
        )

    def test_does_not_select_mutter_for_other_wayland_desktops(self):
        self.assertFalse(
            self.capture.uses_mutter_screencast(
                {"XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "KDE"}
            )
        )

    def test_detects_wayland_when_session_type_is_missing(self):
        self.assertTrue(
            self.capture.uses_mutter_screencast(
                {"WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "GNOME"}
            )
        )

    def test_gnome_wayland_uses_mutter_capture(self):
        with patch.dict(
            os.environ,
            {"XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "GNOME"},
            clear=True,
        ), patch.object(
            self.capture, "capture_mutter_screencast", return_value="captured"
        ) as capture:
            self.assertEqual(self.capture.capture_screen(), "captured")
        capture.assert_called_once_with()

    def test_gnome_wayland_does_not_fall_back_to_flashing_capture(self):
        with patch.dict(
            os.environ,
            {"XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "GNOME"},
            clear=True,
        ), patch.object(
            self.capture, "capture_mutter_screencast", side_effect=RuntimeError("unavailable")
        ):
            with self.assertRaisesRegex(
                FlashFreeCaptureUnavailable, "unavailable"
            ):
                self.capture.capture_screen()

    def test_explicit_fallback_uses_pyscreenshot_on_gnome_wayland(self):
        with patch.dict(
            os.environ,
            {"XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": "GNOME"},
            clear=True,
        ), patch.object(
            screen_capture.pyscreenshot, "grab", return_value="flashing capture"
        ), patch.object(
            self.capture, "capture_mutter_screencast"
        ) as capture:
            self.assertEqual(
                self.capture.capture_screen(use_flashing_fallback=True),
                "flashing capture",
            )
        capture.assert_not_called()

    def test_other_environments_keep_pyscreenshot(self):
        with patch.dict(
            os.environ,
            {"XDG_SESSION_TYPE": "x11", "XDG_CURRENT_DESKTOP": "GNOME"},
            clear=True,
        ), patch.object(
            screen_capture.pyscreenshot, "grab", return_value="legacy capture"
        ):
            self.assertEqual(self.capture.capture_screen(), "legacy capture")


if __name__ == "__main__":
    unittest.main()
