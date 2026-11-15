"""Configuration profiles: one pad press sets monitors and audio output together.

Profiles live in profiles.json as::

    {
      "Beamer": {
        "displays_on":  ["BenQ PJ"],
        "displays_off": ["KG271U", "MNT", "QG241Y E"],
        "audio_output": "BenQ PJ"
      }
    }

Display entries are monitor friendly names (exact, case-insensitive); displays a
profile does not mention are left alone. ``audio_output`` is a case-insensitive
fragment of the output device's name and must match exactly one device. Which
pad selects which profile is controller mapping, so it lives in config.py.

Ordering
--------
A monitor's HDMI/DP audio device only exists while that monitor is on. So the
switch sets the audio output *first* if the target device exists right now
(switching away from a monitor that is about to turn off), and otherwise
changes the displays first and waits for the device to appear (switching to a
monitor that is only just turning on).
"""

import json
import threading
import time
from dataclasses import dataclass

from . import audio, displays
from .config import PROFILE_AUDIO_WAIT, PROFILE_SWITCH_COOLDOWN, PROFILES_FILE


class ProfileError(ValueError):
    pass


@dataclass(frozen=True)
class Profile:
    name: str
    displays_on: tuple = ()
    displays_off: tuple = ()
    audio_output: str | None = None


def load():
    """Load {name: Profile}; returns {} (with a warning) if the file is unusable."""
    try:
        with open(PROFILES_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        return {name: _parse(name, spec) for name, spec in raw.items()}
    except FileNotFoundError:
        return {}
    except (json.JSONDecodeError, ProfileError, AttributeError, TypeError) as e:
        print(f"[WARN] Could not read {PROFILES_FILE} ({e}); profiles disabled")
        return {}


def _parse(name, spec):
    unknown = set(spec) - {"displays_on", "displays_off", "audio_output"}
    if unknown:
        raise ProfileError(f"profile '{name}': unknown keys {sorted(unknown)}")
    on = tuple(spec.get("displays_on", ()))
    off = tuple(spec.get("displays_off", ()))
    if {d.lower() for d in on} & {d.lower() for d in off}:
        raise ProfileError(f"profile '{name}': display listed as both on and off")
    return Profile(name, on, off, spec.get("audio_output"))


def is_active(profile: Profile, active_displays: set, default_output: str | None):
    """Whether the system currently matches ``profile``."""
    active = {d.lower() for d in active_displays}
    if any(d.lower() not in active for d in profile.displays_on):
        return False
    if any(d.lower() in active for d in profile.displays_off):
        return False
    if profile.audio_output:
        return bool(default_output) and profile.audio_output.lower() in default_output.lower()
    return True


class ProfileSwitcher:
    """Applies profiles on a worker thread, one at a time.

    A switch takes a few seconds (monitors re-sync, audio endpoints appear), so
    presses while one is running — and for ``PROFILE_SWITCH_COOLDOWN`` seconds
    after it finishes — are ignored rather than queued.
    """

    def __init__(self, on_finished=None):
        self.on_finished = on_finished
        self._lock = threading.Lock()
        self._ready_at = 0.0

    @property
    def busy(self):
        return self._lock.locked() or time.time() < self._ready_at

    def switch(self, profile: Profile):
        if time.time() < self._ready_at or not self._lock.acquire(blocking=False):
            print(f"[INFO] Ignoring '{profile.name}': a profile switch is in progress")
            return False
        threading.Thread(target=self._run, args=(profile,), daemon=True,
                         name="ProfileSwitch").start()
        return True

    def _run(self, profile):
        try:
            print(f"[INFO] Switching to profile '{profile.name}'")
            _apply(profile)
            print(f"[INFO] Profile '{profile.name}' applied")
        except Exception as e:
            print(f"[ERROR] Applying profile '{profile.name}': {e}")
        finally:
            self._ready_at = time.time() + PROFILE_SWITCH_COOLDOWN
            self._lock.release()
            if self.on_finished:
                try:
                    self.on_finished()
                except Exception as e:
                    print(f"[ERROR] After profile switch: {e}")


def _apply(profile):
    audio_done = False
    if profile.audio_output:
        audio_done = _try_set_audio(profile.audio_output)

    if profile.displays_on or profile.displays_off:
        strategy = displays.set_displays(profile.displays_on, profile.displays_off)
        print(f"[INFO] Displays applied ({strategy})")

    if profile.audio_output and not audio_done:
        deadline = time.time() + PROFILE_AUDIO_WAIT
        while not _try_set_audio(profile.audio_output):
            if time.time() >= deadline:
                raise ProfileError(
                    f"audio output '{profile.audio_output}' did not appear "
                    f"within {PROFILE_AUDIO_WAIT:.0f}s")
            time.sleep(0.5)


def _try_set_audio(name_fragment):
    """Set the default output if the device exists; False if it does not (yet)."""
    found = audio.find_output_device(name_fragment)
    if found is None:
        return False
    device_id, name = found
    audio.set_default_output(device_id)
    print(f"[INFO] Default output -> {name}")
    return True
