"""Static configuration: paths, device name, and the controller's note/CC maps.

Everything here is data, not behaviour. Re-map your controller by editing this
file — no other module hardcodes a note number.
"""

from pathlib import Path

# Project root, resolved from this file so the app does not depend on the
# working directory it was launched from.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
SOUND_CLASSES_FILE = PROJECT_ROOT / "soundClasses.json"
PROFILES_FILE = PROJECT_ROOT / "profiles.json"

# Prefix-matched against mido's port list, so the trailing port index that
# Windows appends ("... 0", "... 1") does not need to be known up front.
MIDI_DEVICE_PREFIX = "DJControl Instinct P8"

# Ignore repeated presses of the same note within this many seconds.
MESSAGE_INPUT_COOLDOWN = 0.031

# How often the light/state refresh loop runs.
POLL_INTERVAL = 0.1

# How often to check whether Windows' default output device changed.
DEVICE_POLL_INTERVAL = 1.0

# Print every incoming MIDI message — useful when mapping a new controller.
DISPLAY_MIDI_INPUTS = False

# --- Sound classes -----------------------------------------------------------
# A "class" is a group of applications whose volume moves together on one fader.

CLASS_NAMES = {
    1: "Discord",
    2: "Games",
    3: "Music",
    4: "Browser",
    6: " - ",
    7: " - ",
}

CLASS_COLORS = {
    1: "gray",
    2: "blue",
    3: "darkgreen",
    4: "yellow",
    6: "yellow",
    7: "yellow",
}

# --- Controller mapping ------------------------------------------------------

# Velocity used to light each pad. 127 = bright, 126/1 = alternate colours.
NOTE_COLORS = {
    33: 127, 34: 127, 35: 127, 81: 127, 82: 127, 83: 127,
    57: 126, 58: 1, 59: 127, 60: 1, 73: 1, 74: 127, 75: 126, 76: 126,
    25: 127, 26: 127,
}

# Pad that assigns the focused app to a class -> class id.
ASSIGN_NOTE_TO_CLASS = {33: 1, 34: 2, 35: 3, 81: 4, 82: 6, 83: 7}

# Fader/knob CC -> class id it controls.
CC_TO_CLASS = {68: 1, 70: 2, 72: 3, 80: 4, 82: 6, 84: 7}

# Knob CC controlling the Windows master volume.
CC_MASTER_VOLUME = 66

# Pads that launch an application.
LAUNCH_NOTES = {
    57: r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
    58: r"C:\Users\janne\AppData\Local\Discord\app-1.0.9012\Discord.exe",
    59: r"C:\Users\janne\AppData\Roaming\Spotify\Spotify.exe",
    60: r"C:\Program Files (x86)\Steam\steam.exe",
}

# Pads that send a media key.
MEDIA_KEY_NOTES = {74: "playpause", 75: "prevtrack", 76: "nexttrack"}

# Pad that toggles the system mute.
NOTE_TOGGLE_MUTE = 73

# --- Configuration profiles --------------------------------------------------
# Pad -> profile name in profiles.json. The pad is lit while the system matches
# that profile.
PROFILE_NOTES = {25: "Beamer", 26: "Desk"}

# Presses within this many seconds after a switch finishes are ignored.
PROFILE_SWITCH_COOLDOWN = 3.0

# How long to wait for a monitor's audio device to appear after turning it on.
PROFILE_AUDIO_WAIT = 10.0

# How often the profile pad lights re-check the real display/audio state.
PROFILE_STATE_INTERVAL = 1.0

# --- HyperHDR ----------------------------------------------------------------
# Keep HyperHDR's screen grabber on this monitor even when Windows renumbers
# displays. None disables the sync.
HYPERHDR_DISPLAY = "BenQ PJ"
# Ambilight only runs while HYPERHDR_DISPLAY is on AND the default audio output
# contains this text. None = only require the display to be on.
HYPERHDR_AMBILIGHT_OUTPUT = "BenQ PJ"
HYPERHDR_HOST = "127.0.0.1"
HYPERHDR_PORT = 19444          # JSON API (TCP)
# Admin password is read from this environment variable, never from the repo.
HYPERHDR_PASSWORD_ENV = "HYPERHDR_PASSWORD"
HYPERHDR_SYNC_INTERVAL = 2.0   # how often to check the monitor's display number
HYPERHDR_RETRY_DELAY = 30.0    # back-off after HyperHDR was unreachable

# --- Overlay -----------------------------------------------------------------

OVERLAY_SHOW_DURATION = 2.0
OVERLAY_FADE_DURATION = 0.5
OVERLAY_WIDTH = 260
OVERLAY_ROW_HEIGHT = 52
OVERLAY_SIDE_PADDING = 16
OVERLAY_TOP_PADDING = 14
OVERLAY_BAR_HEIGHT = 6
