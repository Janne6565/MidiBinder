"""Windows audio control via the Core Audio APIs (pycaw/comtypes).

Handles two levels of volume:

* the *endpoint* (the Windows master volume and mute for the default output), and
* individual *sessions* (per-application volume), grouped into sound classes.

Default-device switching
------------------------
``IAudioEndpointVolume`` is bound to one specific device. Caching it is
necessary — rebuilding it on every call costs a COM activation — but a cached
interface keeps pointing at the *old* device after the user switches output, so
volume and mute silently stop working until restart.

The cache is therefore tagged with a generation counter. ``DeviceWatcher`` polls
the default device's ID (~5ms) and bumps the counter on change, which
invalidates every thread's cache at once without needing to reach into other
threads' storage.
"""

import threading
import time
import warnings

from comtypes import CLSCTX_ALL, CoInitialize, POINTER, cast
from pycaw.constants import DEVICE_STATE, EDataFlow, ERole
from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume, ISimpleAudioVolume

from .config import DEVICE_POLL_INTERVAL

# COM must be initialised per thread; the endpoint interface must not be shared
# across threads, so both live in thread-local storage.
_com_local = threading.local()

# Bumped whenever the default output device changes. A thread's cached endpoint
# is stale if it was built at an older generation.
_device_generation = 0
_generation_lock = threading.Lock()


def _ensure_com():
    if not getattr(_com_local, "initialized", False):
        CoInitialize()
        _com_local.initialized = True


def _current_generation():
    with _generation_lock:
        return _device_generation


def _invalidate_endpoints():
    """Mark every thread's cached endpoint interface as stale."""
    global _device_generation
    with _generation_lock:
        _device_generation += 1


def _device_id(device):
    """Device ID, across pycaw versions.

    Newer pycaw wraps IMMDevice in an AudioDevice exposing an ``id`` property;
    older versions hand back the raw COM pointer, which needs GetId().
    """
    if hasattr(device, "id"):
        return device.id
    return device.GetId()


def _device_name(device):
    """Human-readable device name, or None on older pycaw versions."""
    try:
        return device.FriendlyName
    except Exception:
        return None


def get_default_device():
    """Current default output device, or None if it cannot be read."""
    _ensure_com()
    try:
        return AudioUtilities.GetSpeakers()
    except Exception as e:
        print(f"[ERROR] Reading default audio device: {e}")
        return None


def get_default_device_id():
    """ID of the current default output device, or None if it cannot be read."""
    device = get_default_device()
    if device is None:
        return None
    try:
        return _device_id(device)
    except Exception as e:
        print(f"[ERROR] Reading default audio device id: {e}")
        return None


def get_default_device_name():
    """Friendly name of the current default output, or None."""
    device = get_default_device()
    return _device_name(device) if device is not None else None


def find_output_device(name_fragment: str):
    """(id, friendly name) of the one active output whose name contains
    ``name_fragment`` (case-insensitive), or None if no device matches.

    Raises ValueError if the fragment is ambiguous, so a vague profile entry
    fails loudly instead of picking an arbitrary device.
    """
    _ensure_com()
    fragment = name_fragment.lower()
    # GetAllDevices reads every property of every device and warns about the
    # ones some drivers refuse to expose; that noise is harmless here.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        devices = AudioUtilities.GetAllDevices(
            EDataFlow.eRender.value, DEVICE_STATE.ACTIVE.value)
    matches = [(d.id, d.FriendlyName) for d in devices
               if d.FriendlyName and fragment in d.FriendlyName.lower()]
    if len(matches) > 1:
        raise ValueError(f"'{name_fragment}' matches several outputs: "
                         f"{[name for _, name in matches]}")
    return matches[0] if matches else None


def set_default_output(device_id: str):
    """Make ``device_id`` the default output for every role.

    Windows keeps separate defaults for console, multimedia and communications;
    setting only one leaves e.g. Discord on the old device.
    """
    _ensure_com()
    AudioUtilities.SetDefaultDevice(
        device_id, roles=[ERole.eConsole, ERole.eMultimedia, ERole.eCommunications])


class AudioController:
    def __init__(self):
        self.app_classes = {}
        self.last_mute_state = None

    # --- endpoint (master) ---------------------------------------------------

    def _get_endpoint_volume(self):
        """Return the endpoint volume interface, rebuilding it if the device changed."""
        _ensure_com()
        generation = _current_generation()
        cached = getattr(_com_local, "endpoint_vol", None)
        if cached is not None and getattr(_com_local, "endpoint_gen", None) == generation:
            return cached

        device = AudioUtilities.GetSpeakers()
        dev = getattr(device, "_dev", device)
        interface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        vol = cast(interface, POINTER(IAudioEndpointVolume))
        _com_local.endpoint_vol = vol
        _com_local.endpoint_gen = generation
        # comtypes does not keep these alive on our behalf; dropping them would
        # release the underlying COM objects out from under `vol`.
        _com_local._keep_alive = (device, interface)
        return vol

    def _clear_endpoint_cache(self):
        _com_local.endpoint_vol = None
        _com_local.endpoint_gen = None
        _com_local._keep_alive = None

    def set_global_volume(self, volume: float):
        try:
            self._get_endpoint_volume().SetMasterVolumeLevelScalar(volume, None)
        except Exception as e:
            self._clear_endpoint_cache()
            print(f"[ERROR] Setting global volume: {e}")

    def get_global_volume(self):
        """Current master volume as 0.0-1.0, or None if it cannot be read."""
        try:
            return self._get_endpoint_volume().GetMasterVolumeLevelScalar()
        except Exception as e:
            self._clear_endpoint_cache()
            print(f"[ERROR] Getting global volume: {e}")
            return None

    def toggle_global_mute(self):
        try:
            endpoint = self._get_endpoint_volume()
            endpoint.SetMute(0 if endpoint.GetMute() else 1, None)
        except Exception as e:
            self._clear_endpoint_cache()
            print(f"[ERROR] Toggling mute: {e}")

    def is_muted(self):
        try:
            self.last_mute_state = bool(self._get_endpoint_volume().GetMute())
        except Exception as e:
            self._clear_endpoint_cache()
            print(f"[ERROR] Getting mute state: {e}")
        return self.last_mute_state

    # --- per-application sessions -------------------------------------------

    def set_app_volume(self, process_name: str, volume: float) -> bool:
        _ensure_com()
        found = False
        try:
            for session in AudioUtilities.GetAllSessions():
                if session.Process and session.Process.name().lower() == process_name.lower():
                    session._ctl.QueryInterface(ISimpleAudioVolume).SetMasterVolume(volume, None)
                    found = True
        except Exception as e:
            print(f"[ERROR] Setting volume for {process_name}: {e}")
        return found

    def set_multiple_app_volumes(self, process_names, volume: float):
        for name in process_names:
            self.set_app_volume(name, volume)

    def get_all_audio_apps(self):
        _ensure_com()
        try:
            return [
                {"name": s.Process.name()}
                for s in AudioUtilities.GetAllSessions()
                if s.Process
            ]
        except Exception as e:
            print(f"[ERROR] Getting audio apps: {e}")
            return []

    def set_app_classes(self, app_class_dict: dict):
        self.app_classes = app_class_dict

    def change_volume_for_class(self, class_id, volume: float):
        class_id = str(class_id)
        if class_id in self.app_classes:
            self.set_multiple_app_volumes(self.app_classes[class_id], volume)


class DeviceWatcher(threading.Thread):
    """Watches the default output device and fires a callback when it changes.

    Applications do not all migrate their audio sessions to the new endpoint at
    the same instant, so ``on_change`` is invoked once immediately and again
    after a short settle delay to catch the stragglers.
    """

    SETTLE_DELAYS = (0.0, 0.75, 2.0)

    def __init__(self, on_change):
        super().__init__(daemon=True, name="DeviceWatcher")
        self.on_change = on_change
        self._last_device_id = None

    def run(self):
        _ensure_com()
        self._last_device_id = get_default_device_id()

        while True:
            try:
                device = get_default_device()
                device_id = _device_id(device) if device is not None else None
                if device_id is not None and device_id != self._last_device_id:
                    print(f"[INFO] Default output changed -> "
                          f"{_device_name(device) or device_id}")
                    self._last_device_id = device_id
                    _invalidate_endpoints()
                    self._reapply()
            except Exception as e:
                print(f"[ERROR] Device watcher: {e}")
            time.sleep(DEVICE_POLL_INTERVAL)

    def _reapply(self):
        for delay in self.SETTLE_DELAYS:
            if delay:
                time.sleep(delay)
            try:
                self.on_change()
            except Exception as e:
                print(f"[ERROR] Re-applying volumes after device change: {e}")
