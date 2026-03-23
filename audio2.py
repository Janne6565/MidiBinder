import threading
from pycaw.pycaw import AudioUtilities, ISimpleAudioVolume, IAudioEndpointVolume
from comtypes import CLSCTX_ALL, CoInitialize, POINTER, cast

_com_local = threading.local()


def _ensure_com():
    if not getattr(_com_local, 'initialized', False):
        CoInitialize()
        _com_local.initialized = True


class AudioController:
    def __init__(self):
        self.app_classes = {}
        self.last_mute_state = None

    def set_app_volume(self, process_name: str, volume: float) -> bool:
        _ensure_com()
        found = False
        try:
            sessions = AudioUtilities.GetAllSessions()
            for session in sessions:
                if session.Process and session.Process.name().lower() == process_name.lower():
                    volume_interface = session._ctl.QueryInterface(ISimpleAudioVolume)
                    volume_interface.SetMasterVolume(volume, None)
                    found = True
        except Exception as e:
            print(f"[ERROR] Setting volume for {process_name}: {e}")
        return found

    def set_multiple_app_volumes(self, process_names, volume: float):
        for name in process_names:
            self.set_app_volume(name, volume)

    def get_all_audio_apps(self):
        _ensure_com()
        app_list = []
        try:
            sessions = AudioUtilities.GetAllSessions()
            for session in sessions:
                if session.Process:
                    app_list.append({"name": session.Process.name()})
        except Exception as e:
            print(f"[ERROR] Getting audio apps: {e}")
        return app_list

    def set_app_classes(self, app_class_dict: dict):
        self.app_classes = app_class_dict

    def change_volume_for_class(self, class_id, volume: float):
        class_id = str(class_id)
        if class_id in self.app_classes:
            self.set_multiple_app_volumes(self.app_classes[class_id], volume)

    def _get_endpoint_volume(self):
        _ensure_com()
        cached = getattr(_com_local, 'endpoint_vol', None)
        if cached is not None:
            return cached
        device = AudioUtilities.GetSpeakers()
        dev = getattr(device, '_dev', device)
        interface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        vol = cast(interface, POINTER(IAudioEndpointVolume))
        _com_local.endpoint_vol = vol
        _com_local._keep_alive = (device, interface)
        return vol

    def _clear_endpoint_cache(self):
        _com_local.endpoint_vol = None
        _com_local._keep_alive = None

    def set_global_volume(self, volume: float):
        try:
            self._get_endpoint_volume().SetMasterVolumeLevelScalar(volume, None)
        except Exception as e:
            self._clear_endpoint_cache()
            print(f"[ERROR] Setting global volume: {e}")

    def toggle_global_mute(self):
        try:
            volume_interface = self._get_endpoint_volume()
            current_mute = volume_interface.GetMute()
            volume_interface.SetMute(0 if current_mute else 1, None)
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


# Example usage
if __name__ == "__main__":
    controller = AudioController()

    # controller.set_app_volume("chrome.exe", 0.1)
    # controller.set_global_volume(0.5)
    # controller.toggle_global_mute()
    # print(controller.is_muted())
    # print(controller.get_all_audio_apps())
