"""Application wiring: connects MIDI input to audio control, lights and overlay.

Threading model
---------------
* MIDI thread     — blocks on the input port, only records intent (sets a
                    pending value + dirty flag).
* Refresh thread  — applies pending volume changes and updates the pad lights.
* Device watcher  — notices default-output changes and asks for a re-apply.
* Profile switch  — short-lived, one at a time; changes the display topology
                    and default output. It touches no cached volume interface,
                    and the device watcher picks up the output change from there.
* HyperHDR sync   — polls the projector's GDI display name and rewrites
                    HyperHDR's grabber device when Windows renumbers it.
* Main thread     — owns the Qt event loop for the overlay.

All Core Audio writes happen on the refresh thread. Keeping COM work on one
thread avoids cross-thread interface sharing, which is why the MIDI and watcher
threads set flags instead of calling into pycaw directly.
"""

import threading
import time

from . import actions, displays, hyperhdr, overlay, profiles, soundclasses
from .audio import AudioController, DeviceWatcher, get_default_device_name
from .config import (
    ASSIGN_NOTE_TO_CLASS,
    CC_MASTER_VOLUME,
    CC_TO_CLASS,
    CLASS_COLORS,
    CLASS_NAMES,
    DISPLAY_MIDI_INPUTS,
    HYPERHDR_DISPLAY,
    LAUNCH_NOTES,
    MEDIA_KEY_NOTES,
    NOTE_TOGGLE_MUTE,
    POLL_INTERVAL,
    PROFILE_NOTES,
    PROFILE_STATE_INTERVAL,
)
from .focus import get_focused_app
from .midi import MidiController

# Pads that are always lit while the controller is connected.
ALWAYS_LIT_NOTES = set(LAUNCH_NOTES) | set(MEDIA_KEY_NOTES)


class App:
    def __init__(self):
        self.audio = AudioController()
        self.classes = soundclasses.load()
        self.audio.set_app_classes(self.classes)

        self.class_volumes = {class_id: 1.0 for class_id in CLASS_COLORS}
        self.dirty_classes = set()
        # Seed from the system so the overlay shows the real level before the
        # knob is touched for the first time.
        self.master_volume = self.audio.get_global_volume() or 0.0
        self.master_dirty = False

        # Faders the user has actually moved. Only these are re-asserted after
        # an output switch — a fader left untouched has never matched the
        # system state, so pushing its position onto the new device would
        # change volumes the user never asked to change.
        self.touched_classes = set()
        self.master_touched = False

        self.profiles = profiles.load()
        for note, name in PROFILE_NOTES.items():
            if name not in self.profiles:
                print(f"[WARN] Pad {note} maps to unknown profile '{name}'")
        self.hyperhdr_sync = hyperhdr.HyperHdrSync() if HYPERHDR_DISPLAY else None
        self.profile_switcher = profiles.ProfileSwitcher(
            on_finished=self._after_profile_switch)
        # Names of profiles the system currently matches; drives the pad lights.
        self.active_profiles = set()
        self._profile_state_checked = 0.0

        self.midi = MidiController(
            on_note=self.on_note,
            on_control=self.on_control,
            display_inputs=DISPLAY_MIDI_INPUTS,
        )

    # --- MIDI input ------------------------------------------------------

    def on_note(self, note):
        if note in ASSIGN_NOTE_TO_CLASS:
            self.assign_focused_app(ASSIGN_NOTE_TO_CLASS[note])
        elif note in LAUNCH_NOTES:
            actions.launch(LAUNCH_NOTES[note])
        elif note in MEDIA_KEY_NOTES:
            actions.press_key(MEDIA_KEY_NOTES[note])
        elif note == NOTE_TOGGLE_MUTE:
            self.audio.toggle_global_mute()
        elif note in PROFILE_NOTES:
            self.switch_profile(PROFILE_NOTES[note])

    def switch_profile(self, name):
        profile = self.profiles.get(name)
        if profile is None:
            print(f"[WARN] No profile named '{name}' in profiles.json")
            return
        self.profile_switcher.switch(profile)

    def on_control(self, control, value):
        if control in CC_TO_CLASS:
            class_id = CC_TO_CLASS[control]
            self.class_volumes[class_id] = value
            self.dirty_classes.add(class_id)
            self.touched_classes.add(class_id)
            overlay.notify_changed()

        if control == CC_MASTER_VOLUME:
            self.master_volume = value
            self.master_dirty = True
            self.master_touched = True
            overlay.notify_changed()

    def assign_focused_app(self, class_id):
        app = get_focused_app()
        if not app:
            return
        # Re-read from disk so an edit made outside the app is not clobbered.
        self.classes = soundclasses.toggle_app(soundclasses.load(), app, class_id)
        soundclasses.save(self.classes)
        self.audio.set_app_classes(self.classes)

    # --- output device changes -------------------------------------------

    def on_device_changed(self):
        """Re-assert user-set levels onto the newly selected output device."""
        self.dirty_classes.update(self.touched_classes)
        if self.master_touched:
            self.master_dirty = True
        else:
            # Nothing to assert, but the new device has its own level — read it
            # so the overlay does not keep showing the old device's volume.
            current = self.audio.get_global_volume()
            if current is not None:
                self.master_volume = current
        overlay.notify_changed()

    # --- periodic work ---------------------------------------------------

    def apply_pending_volumes(self):
        while self.dirty_classes:
            class_id = self.dirty_classes.pop()
            self.audio.change_volume_for_class(class_id, self.class_volumes[class_id])

        if self.master_dirty:
            self.master_dirty = False
            self.audio.set_global_volume(self.master_volume)

    def update_lights(self):
        for note in ALWAYS_LIT_NOTES:
            self.midi.set_light(note, True)

        self.midi.set_light(NOTE_TOGGLE_MUTE, bool(self.audio.is_muted()))

        app = get_focused_app()
        for note, class_id in ASSIGN_NOTE_TO_CLASS.items():
            in_class = app is not None and app in self.classes.get(str(class_id), [])
            self.midi.set_light(note, in_class)

        # Reading the display topology and default device is cheap but not
        # free, so it runs on its own slower cadence. Skipped mid-switch, when
        # the state is in flux; the switcher refreshes it when done.
        if (not self.profile_switcher.busy
                and time.time() - self._profile_state_checked >= PROFILE_STATE_INTERVAL):
            self._refresh_profile_state()
        for note, name in PROFILE_NOTES.items():
            self.midi.set_light(note, name in self.active_profiles)

    def _after_profile_switch(self):
        self._refresh_profile_state()
        if self.hyperhdr_sync:
            self.hyperhdr_sync.poke()

    def _refresh_profile_state(self):
        self._profile_state_checked = time.time()
        try:
            active = displays.active_display_names()
            default_output = get_default_device_name()
        except Exception as e:
            print(f"[ERROR] Reading profile state: {e}")
            return
        self.active_profiles = {
            name for name, profile in self.profiles.items()
            if profiles.is_active(profile, active, default_output)
        }

    def refresh_loop(self):
        while True:
            try:
                self.apply_pending_volumes()
                self.update_lights()
            except Exception as e:
                print(f"[ERROR] Refresh loop: {e}")
            time.sleep(POLL_INTERVAL)

    # --- overlay ---------------------------------------------------------

    def get_levels(self):
        levels = [
            {"title": "Master", "percentage": self.master_volume, "color": "white"}
        ]
        levels += [
            {
                "title": CLASS_NAMES[class_id],
                "percentage": self.class_volumes[class_id],
                "color": CLASS_COLORS[class_id],
            }
            for class_id in CLASS_COLORS
            if CLASS_NAMES[class_id].strip()
        ]
        return levels

    # --- lifecycle -------------------------------------------------------

    def run(self):
        threading.Thread(target=self.refresh_loop, daemon=True,
                         name="Refresh").start()
        threading.Thread(target=self.midi.run_forever, daemon=True,
                         name="Midi").start()
        DeviceWatcher(on_change=self.on_device_changed).start()
        if self.hyperhdr_sync:
            self.hyperhdr_sync.start()

        # Blocks on the Qt event loop until the overlay closes.
        return overlay.run(self.get_levels)


def main():
    return App().run()
