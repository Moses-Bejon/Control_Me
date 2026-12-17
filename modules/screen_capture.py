import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Mapping

from PIL import Image


_FRAME_HEADER = struct.Struct("!III")
_CAPTURE_TIMEOUT_SECONDS = 40


class FlashFreeCaptureUnavailable(RuntimeError):
    """Mutter ScreenCast could not capture a frame without a screen flash."""


def capture_screen(use_flashing_fallback: bool = False) -> Image.Image:
    if not uses_mutter_screencast():
        return capture_regular_screen()
    if use_flashing_fallback:
        return capture_regular_screen()

    try:
        return capture_mutter_screencast()
    except Exception as exc:
        raise FlashFreeCaptureUnavailable(str(exc)) from exc


def capture_regular_screen() -> Image.Image:
    import pyscreenshot

    return pyscreenshot.grab()


def uses_mutter_screencast(env: Mapping[str, str] | None = None) -> bool:
    """Use Mutter's flash-free capture only in a GNOME Wayland session."""
    env = os.environ if env is None else env
    session_type = env.get("XDG_SESSION_TYPE", "").strip().lower()
    wayland_display = bool(env.get("WAYLAND_DISPLAY"))
    desktop = " ".join(
        env.get(name, "")
        for name in ("XDG_CURRENT_DESKTOP", "DESKTOP_SESSION", "GNOME_DESKTOP_SESSION_ID")
    ).lower()
    is_wayland = session_type == "wayland" or (not session_type and wayland_display)
    return is_wayland and "gnome" in desktop


def capture_mutter_screencast() -> Image.Image:
    helper = Path(__file__).with_name("wayland_capture.py")
    system_python = Path("/usr/bin/python3")
    if system_python.is_file():
        interpreter = str(system_python)
    else:
        interpreter = sys.executable or shutil.which("python3")
    if not interpreter:
        raise RuntimeError("Could not find Python 3 for GNOME Wayland screen capture.")

    try:
        result = subprocess.run(
            [interpreter, str(helper)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=_CAPTURE_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("GNOME Wayland screen capture timed out.") from exc
    except OSError as exc:
        raise RuntimeError(f"Could not start GNOME Wayland screen capture: {exc}") from exc

    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        if "Traceback (most recent call last):" in detail:
            detail = detail.rsplit("\n", 1)[-1]
        raise RuntimeError(detail or "GNOME Wayland screen capture failed.")
    if len(result.stdout) < _FRAME_HEADER.size:
        raise RuntimeError("GNOME Wayland screen capture returned an incomplete frame.")

    width, height, stride = _FRAME_HEADER.unpack_from(result.stdout)
    pixels = result.stdout[_FRAME_HEADER.size:]
    if width <= 0 or height <= 0 or stride < width * 3:
        raise RuntimeError("GNOME Wayland screen capture returned invalid frame dimensions.")
    if len(pixels) < stride * (height - 1) + width * 3:
        raise RuntimeError("GNOME Wayland screen capture returned a truncated frame.")

    return Image.frombytes("RGB", (width, height), pixels, "raw", "RGB", stride, 1)
