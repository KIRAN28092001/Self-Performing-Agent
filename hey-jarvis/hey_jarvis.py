"""Hey Jarvis - offline wake word launcher for OpenJarvis on Windows.

Listens to the microphone for "Hey Jarvis" (openWakeWord, runs fully
offline) and then:
  1. plays a short chime,
  2. starts `jarvis gui` in the background if it is not running yet,
  3. brings the OpenJarvis window to the front, or opens it.

Usage:
  python hey_jarvis.py              listen (console shows detections)
  python hey_jarvis.py --download   fetch the wake word model files once
  python hey_jarvis.py --list-mics  show input devices
  pythonw hey_jarvis.py             listen silently (used at startup)

Options:
  --threshold 0.5    detection confidence 0-1 (raise if it triggers by itself,
                     lower if it misses you)
  --mic N            input device number from --list-mics
  --wakeword NAME    a built-in wake word (hey_jarvis, alexa, hey_mycroft,
                     hey_rhasspy) or the path to your own trained .onnx file
"""

from __future__ import annotations

import argparse
import ctypes
import logging
import os
import shutil
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

GUI_URL = "http://127.0.0.1:5173"
GUI_PORT = 5173
WINDOW_TITLE = "OpenJarvis"
SAMPLE_RATE = 16000
CHUNK = 1280  # 80 ms, what openWakeWord expects
COOLDOWN_S = 4.0
HERE = Path(__file__).resolve().parent
LOG_FILE = HERE / "hey_jarvis.log"

log = logging.getLogger("hey_jarvis")


# --------------------------------------------------------------------------
# Window handling (Windows only, via ctypes; no extra packages)
# --------------------------------------------------------------------------

def _find_window(title_prefix: str) -> int | None:
    user32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if buf.value.startswith(title_prefix):
                found.append(hwnd)
                return False
        return True

    user32.EnumWindows(_cb, 0)
    return found[0] if found else None


def _focus_window(hwnd: int) -> None:
    user32 = ctypes.windll.user32
    SW_RESTORE = 9
    # Windows refuses SetForegroundWindow from background processes unless
    # a key event happened; a synthetic Alt tap is the standard workaround.
    VK_MENU, KEYUP = 0x12, 0x0002
    user32.keybd_event(VK_MENU, 0, 0, 0)
    user32.keybd_event(VK_MENU, 0, KEYUP, 0)
    user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)


def _browser_app_exe() -> str | None:
    """Chrome or Edge, so the GUI opens as a clean app-style window."""
    candidates = [
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def _open_gui_window() -> None:
    hwnd = _find_window(WINDOW_TITLE)
    if hwnd:
        log.info("Bringing existing OpenJarvis window to front")
        _focus_window(hwnd)
        return
    exe = _browser_app_exe()
    if exe:
        log.info("Opening OpenJarvis app window")
        subprocess.Popen([exe, f"--app={GUI_URL}"])
    else:
        webbrowser.open(GUI_URL)


# --------------------------------------------------------------------------
# Starting OpenJarvis
# --------------------------------------------------------------------------

def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def _jarvis_exe() -> str | None:
    exe = shutil.which("jarvis")
    if exe:
        return exe
    fallback = Path(os.path.expandvars(
        r"%LOCALAPPDATA%\OpenJarvis\src\.venv\Scripts\jarvis.exe"))
    return str(fallback) if fallback.is_file() else None


def _ensure_gui_running() -> bool:
    if _port_open(GUI_PORT):
        return True
    exe = _jarvis_exe()
    if not exe:
        log.error("Could not find the 'jarvis' command; start 'jarvis gui' yourself.")
        return False
    log.info("Starting 'jarvis gui' in a minimized window...")
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 7  # SW_SHOWMINNOACTIVE
    subprocess.Popen(
        [exe, "gui", "--no-browser"],
        creationflags=subprocess.CREATE_NEW_CONSOLE,
        startupinfo=si,
    )
    for _ in range(180):  # up to 3 minutes on a slow first start
        if _port_open(GUI_PORT):
            return True
        time.sleep(1)
    log.error("OpenJarvis did not start within 3 minutes.")
    return False


def _chime(ok: bool = True) -> None:
    try:
        import winsound
        if ok:
            winsound.Beep(880, 120)
            winsound.Beep(1320, 160)
        else:
            winsound.Beep(300, 300)
    except Exception:
        pass


def on_wake() -> None:
    _chime()
    if _ensure_gui_running():
        _open_gui_window()
    else:
        _chime(ok=False)


# --------------------------------------------------------------------------
# Listening loop
# --------------------------------------------------------------------------

def listen(threshold: float, mic: int | None, wakeword: str) -> None:
    import numpy as np
    import sounddevice as sd
    from openwakeword.model import Model

    model = Model(wakeword_models=[wakeword], inference_framework="onnx")
    name = next(iter(model.models))
    log.info("Listening for '%s' (threshold %.2f). Ctrl+C to quit.", name, threshold)

    last_fire = 0.0
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                        blocksize=CHUNK, device=mic) as stream:
        while True:
            audio, _overflow = stream.read(CHUNK)
            scores = model.predict(np.squeeze(audio))
            score = scores.get(name, 0.0)
            now = time.monotonic()
            if score >= threshold and now - last_fire > COOLDOWN_S:
                last_fire = now
                log.info("Wake word detected (score %.2f)", score)
                model.reset()
                try:
                    on_wake()
                except Exception:
                    log.exception("Failed to open OpenJarvis")


def main() -> None:
    parser = argparse.ArgumentParser(description="Hey Jarvis wake word launcher")
    parser.add_argument("--threshold", type=float, default=0.5)
    parser.add_argument("--mic", type=int, default=None)
    parser.add_argument("--wakeword", default="hey_jarvis",
                        help="built-in name or path to a custom .onnx model")
    parser.add_argument("--download", action="store_true",
                        help="download the wake word model files and exit")
    parser.add_argument("--list-mics", action="store_true")
    args = parser.parse_args()

    handlers: list[logging.Handler] = [logging.FileHandler(LOG_FILE, encoding="utf-8")]
    if sys.stdout is not None:  # pythonw has no console
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")

    if args.download:
        from openwakeword.utils import download_models
        download_models(model_names=["hey_jarvis", "alexa", "hey_mycroft", "hey_rhasspy"])
        log.info("Wake word models downloaded.")
        return
    if args.list_mics:
        import sounddevice as sd
        print(sd.query_devices())
        return

    try:
        listen(args.threshold, args.mic, args.wakeword)
    except KeyboardInterrupt:
        log.info("Stopped.")
    except Exception:
        log.exception("Hey Jarvis crashed")
        raise


if __name__ == "__main__":
    main()
