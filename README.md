# MIDI Binder

Turns a **Hercules DJControl Instinct P8** into a Windows audio mixer and app
launcher. Faders control the volume of *groups* of applications, pads launch
programs and send media keys, and an on-screen overlay shows the levels while
you move them.

Runs headless in the background at login — there is no window except the
overlay, which fades in on change and is click-through.

---

## Features

- **Per-group volume.** Each fader controls a *sound class* — a named group of
  applications (Discord, Games, Music, Browser) whose volumes move together.
- **Assign apps by ear.** Focus any window, hit an assignment pad, and that
  executable joins that class. No config editing.
- **Master volume and mute** on a dedicated knob and pad.
- **App launchers and media keys** on the remaining pads.
- **Pad lighting** reflects live state — the mute pad lights when muted, and
  assignment pads light when the focused app belongs to that class.
- **Follows your output device.** Switching output (speakers → headphones)
  is picked up automatically; no restart needed.
- **Configuration profiles.** One pad press turns monitors on/off and sets the
  default audio output together (e.g. *Beamer* vs. *Desk*). The pad of the
  profile the system currently matches is lit.
- **Keeps HyperHDR on the projector.** Windows renumbers displays
  (`\\.\DISPLAY1`, `\\.\DISPLAY2`, …) after reboots, re-plugging or profile
  switches; MidiBinder re-points HyperHDR's screen grabber automatically.
- **Ambilight only when it makes sense.** HyperHDR's capture and forwarding run
  only while the projector is on *and* is the audio output.

---

## Requirements

- Windows (uses Core Audio and Win32 APIs — not portable)
- Python 3.10+
- A Hercules DJControl Instinct P8, or any MIDI controller you re-map

## Setup

```powershell
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Running

```powershell
.venv\Scripts\pythonw.exe run.pyw     # no console window
.venv\Scripts\python.exe run.pyw      # with console, for debugging
```

`pythonw.exe` swallows all output, so use `python.exe` when you want to see the
log lines.

### Start automatically at login

A shortcut in the Startup folder launches it at login:

```
%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Start Launchpad.lnk
```

It must point at the **venv's** `pythonw.exe`, not the system Python, so that
the pinned dependencies are the ones actually used:

| Field | Value |
|---|---|
| Target | `C:\Users\janne\PycharmProjects\midiTest\.venv\Scripts\pythonw.exe` |
| Arguments | `run.pyw` |
| Start in | `C:\Users\janne\PycharmProjects\midiTest` |

Open the Startup folder with <kbd>Win</kbd>+<kbd>R</kbd> → `shell:startup`.

---

## Project layout

```
run.pyw                  launcher — the autostart shortcut's target
soundClasses.json        which app belongs to which class (written at runtime)
profiles.json            configuration profiles: monitors + audio output
requirements.txt         pinned dependencies
src/midibinder/
├── app.py               wiring: MIDI input → audio, lights, overlay
├── config.py            all tunables and the controller mapping
├── audio.py             Core Audio: volume, mute, sessions, device watching
├── displays.py          monitor on/off via the CCD API (SetDisplayConfig)
├── profiles.py          load and apply configuration profiles
├── hyperhdr.py          keep HyperHDR's grabber on the right monitor
├── midi.py              port discovery, input loop, pad lighting
├── overlay.py           the on-screen volume card
├── soundclasses.py      load/save the app-to-class mapping
├── focus.py             which app is in the foreground
└── actions.py           launching programs, media keys
```

Each module has one job and `config.py` holds every note number, so re-mapping
the controller means editing one file.

### Threading

| Thread | Responsibility |
|---|---|
| Main | Qt event loop for the overlay |
| `Midi` | blocks on the input port; records intent only |
| `Refresh` | applies pending volume changes, updates pad lights (10 Hz) |
| `DeviceWatcher` | notices default-output changes (1 Hz) |
| `ProfileSwitch` | short-lived; applies one profile, then exits |
| `HyperHdrSync` | watches the projector's display number (0.5 Hz) |

All Core Audio *writes* happen on the `Refresh` thread. The MIDI and watcher
threads set a flag rather than calling into pycaw, which keeps COM interfaces
from being shared across threads.

---

## Configuration

Everything lives in [`src/midibinder/config.py`](src/midibinder/config.py).

### Sound classes

Rename or recolour groups with `CLASS_NAMES` / `CLASS_COLORS`. A class whose
name is blank or `" - "` is hidden from the overlay but still works — that is
how the two spare faders stay unused without being removed.

```python
CLASS_NAMES  = {1: "Discord", 2: "Games", 3: "Music", 4: "Browser", 6: " - ", 7: " - "}
CLASS_COLORS = {1: "gray", 2: "blue", 3: "darkgreen", 4: "yellow", ...}
```

Which apps belong to a class is **not** set here — it lives in
`soundClasses.json` and is normally edited with the assignment pads.

### Re-mapping the controller

| Setting | Meaning |
|---|---|
| `ASSIGN_NOTE_TO_CLASS` | pad → class it assigns the focused app to |
| `CC_TO_CLASS` | fader/knob → class whose volume it controls |
| `CC_MASTER_VOLUME` | knob controlling Windows master volume |
| `LAUNCH_NOTES` | pad → executable to launch |
| `MEDIA_KEY_NOTES` | pad → media key to send |
| `NOTE_TOGGLE_MUTE` | pad that toggles system mute |
| `PROFILE_NOTES` | pad → configuration profile it applies |
| `NOTE_COLORS` | pad → velocity used to light it |

To find the note numbers your controller sends, set
`DISPLAY_MIDI_INPUTS = True` and run with `python.exe` to watch the messages.

`MIDI_DEVICE_PREFIX` is matched as a *prefix*, so the trailing port number
Windows appends (`DJControl Instinct P8 0`) does not need to be hardcoded.

### Configuration profiles

Profiles are defined in `profiles.json`; `PROFILE_NOTES` in `config.py` maps
pads to them.

```json
{
  "Beamer": {
    "displays_on":  ["BenQ PJ"],
    "displays_off": ["KG271U", "MNT", "QG241Y E"],
    "audio_output": "BenQ PJ"
  }
}
```

- **Displays** are monitor names as Windows shows them (Settings → Display →
  Advanced display). Monitors a profile does not mention are left alone.
- **`audio_output`** is part of the output device's name and must match exactly
  one active device.
- Windows restores the arrangement (positions, resolution, primary) you last
  used with that exact set of monitors. To change a profile's layout, apply it
  and rearrange the monitors once in Windows settings.
- A switch takes a few seconds; presses during it and for
  `PROFILE_SWITCH_COOLDOWN` seconds after are ignored.
- A monitor's HDMI audio device only exists while the monitor is on, so the
  audio is switched *before* turning a monitor off and *after* turning one on
  (waiting up to `PROFILE_AUDIO_WAIT` seconds for the device to appear).

### HyperHDR

HyperHDR stores its capture display as a Windows display number, which changes
whenever the set of active monitors changes. `HyperHdrSync` checks the number of
`HYPERHDR_DISPLAY` every `HYPERHDR_SYNC_INTERVAL` seconds and, when it differs
from HyperHDR's setting, rewrites `systemGrabber.device` over the local JSON API
(port `HYPERHDR_PORT`). Set `HYPERHDR_DISPLAY = None` to turn this off.

The same thread gates ambilight: it is on only while `HYPERHDR_DISPLAY` is an
active display **and** the default audio output contains
`HYPERHDR_AMBILIGHT_OUTPUT` (`None` = display alone decides). Since the PC's
HyperHDR forwards its image to the Pi rather than driving LEDs itself, "off"
disables the `FORWARDER` (the Pi drops the PC's image) and the `SYSTEMGRABBER`
(no capture). These are runtime switches — HyperHDR's saved config is never
touched. The state is applied when the condition changes, so toggling ambilight
by hand in HyperHDR sticks until the next change; after a HyperHDR restart the
sync reconnects and re-applies it.

Changing HyperHDR's config needs an admin login — API tokens are not enough.
The password is read from the `HYPERHDR_PASSWORD` environment variable:

```powershell
setx HYPERHDR_PASSWORD "your-hyperhdr-password"   # then log out/in or restart MidiBinder
```

HyperHDR's `setconfig` replaces the *whole* configuration and fills missing
parts with defaults, so the sync always reads the full config, changes the one
field, and writes it all back. A rejected password disables the sync until
restart, because repeated failed logins lock HyperHDR's API.

---

## How output-device switching works

`IAudioEndpointVolume` is bound to one specific device. It has to be cached —
rebuilding it per call means a COM activation each time — but a cached
interface keeps addressing the *old* device after you switch output, so volume
and mute silently stop working.

`DeviceWatcher` polls the default device's ID once a second (~5 ms) and bumps a
generation counter when it changes. Each thread's cached endpoint records the
generation it was built at and rebuilds itself when it falls behind, so a single
counter invalidates every thread's cache without reaching into their storage.

After a switch, faders **you have moved since launch** are re-applied to the new
device, twice more after a short delay to catch applications that migrate their
audio session late. Faders you have not touched are left alone — their position
never matched the system state, so asserting it would change volumes you did not
ask to change.

---

## Troubleshooting

**Nothing happens / pads unlit.** The controller was not found. The app retries
once a second, so plugging it in mid-session is enough. Run with `python.exe` to
see which ports were detected.

**Volume changes do nothing after switching output.** This is the bug the device
watcher exists to fix. Check the log for `Default output changed ->`. If it is
missing, the watcher thread died — the message before it will say why.

**An app ignores its fader.** Volume is applied per audio *session*, matched on
executable name. Apps that play through a helper process (Chrome, Steam) need
that helper's executable in the class — which is why `steamwebhelper.exe` is
listed under Games.

**Overlay on the wrong monitor.** It targets the first non-primary screen,
falling back to the primary if there is only one. See `_resize_to` in
`overlay.py`.

---

## Notes

`soundClasses.json` is rewritten whenever you use an assignment pad, so it will
show up as a modified file in `git status` during normal use.
