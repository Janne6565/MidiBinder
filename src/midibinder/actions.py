"""Side-effecting actions a pad can trigger."""

import subprocess
import threading

import pyautogui


def launch(program: str):
    """Start a program without blocking the MIDI loop."""

    def run():
        try:
            subprocess.Popen(program)
        except OSError as e:
            print(f"[ERROR] Launching {program}: {e}")

    threading.Thread(target=run, daemon=True).start()


def press_key(key: str):
    pyautogui.press(key)
