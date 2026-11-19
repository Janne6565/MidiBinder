"""Turning monitors on and off via the Windows CCD API (QueryDisplayConfig /
SetDisplayConfig), through ctypes.

Displays are identified by their EDID friendly name ("KG271U", "BenQ PJ") —
the same name Windows shows under Settings > Display > Advanced display.

How a layout is applied
-----------------------
Only the *topology* (which monitors are on) is handed to Windows, with
``SDC_TOPOLOGY_SUPPLIED``. Windows then looks that topology up in its own
persistence database and restores the positions, resolutions, refresh rates and
primary monitor you last used with exactly that set of monitors — the same
mechanism Win+P uses. So arranging a layout once by hand is enough; there is no
capture step and no coordinates in our config.

If Windows has never seen the topology, the lookup fails and we fall back to
``SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES``: monitors that stay on
keep their current modes, newly enabled ones get modes Windows picks, and the
result is saved to the database so the next switch hits the fast path.

Adapter LUIDs change on every reboot, so nothing here is persisted — paths are
always re-queried and matched by monitor name at the time of the switch.
"""

import ctypes
from ctypes import wintypes

_user32 = ctypes.WinDLL("user32")

ERROR_SUCCESS = 0
ERROR_INSUFFICIENT_BUFFER = 122

QDC_ALL_PATHS = 0x1
QDC_ONLY_ACTIVE_PATHS = 0x2

SDC_TOPOLOGY_SUPPLIED = 0x10
SDC_USE_SUPPLIED_DISPLAY_CONFIG = 0x20
SDC_VALIDATE = 0x40
SDC_APPLY = 0x80
SDC_SAVE_TO_DATABASE = 0x200
SDC_ALLOW_CHANGES = 0x400

DISPLAYCONFIG_PATH_ACTIVE = 0x1
DISPLAYCONFIG_PATH_MODE_IDX_INVALID = 0xFFFFFFFF

_GET_SOURCE_NAME = 1
_GET_TARGET_NAME = 2


class DisplayError(RuntimeError):
    pass


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _RATIONAL(ctypes.Structure):
    _fields_ = [("Numerator", ctypes.c_uint32), ("Denominator", ctypes.c_uint32)]


class _PATH_SOURCE_INFO(ctypes.Structure):
    _fields_ = [("adapterId", _LUID), ("id", ctypes.c_uint32),
                ("modeInfoIdx", ctypes.c_uint32), ("statusFlags", ctypes.c_uint32)]


class _PATH_TARGET_INFO(ctypes.Structure):
    _fields_ = [("adapterId", _LUID), ("id", ctypes.c_uint32),
                ("modeInfoIdx", ctypes.c_uint32), ("outputTechnology", ctypes.c_uint32),
                ("rotation", ctypes.c_uint32), ("scaling", ctypes.c_uint32),
                ("refreshRate", _RATIONAL), ("scanLineOrdering", ctypes.c_uint32),
                ("targetAvailable", wintypes.BOOL), ("statusFlags", ctypes.c_uint32)]


class _PATH_INFO(ctypes.Structure):
    _fields_ = [("sourceInfo", _PATH_SOURCE_INFO), ("targetInfo", _PATH_TARGET_INFO),
                ("flags", ctypes.c_uint32)]


class _MODE_INFO(ctypes.Structure):
    # The 48-byte payload is a union (target/source/desktop-image mode); it is
    # only ever copied through, never interpreted.
    _fields_ = [("infoType", ctypes.c_uint32), ("id", ctypes.c_uint32),
                ("adapterId", _LUID), ("data", ctypes.c_byte * 48)]


class _DEVICE_INFO_HEADER(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("size", ctypes.c_uint32),
                ("adapterId", _LUID), ("id", ctypes.c_uint32)]


class _TARGET_DEVICE_NAME(ctypes.Structure):
    _fields_ = [("header", _DEVICE_INFO_HEADER), ("flags", ctypes.c_uint32),
                ("outputTechnology", ctypes.c_uint32),
                ("edidManufactureId", ctypes.c_uint16),
                ("edidProductCodeId", ctypes.c_uint16),
                ("connectorInstance", ctypes.c_uint32),
                ("monitorFriendlyDeviceName", ctypes.c_wchar * 64),
                ("monitorDevicePath", ctypes.c_wchar * 128)]


class _SOURCE_DEVICE_NAME(ctypes.Structure):
    _fields_ = [("header", _DEVICE_INFO_HEADER),
                ("viewGdiDeviceName", ctypes.c_wchar * 32)]


def _query(flags):
    """Return (paths, modes) as Python lists of struct copies."""
    for _ in range(5):  # buffer sizes can change between the two calls
        n_paths, n_modes = ctypes.c_uint32(), ctypes.c_uint32()
        rc = _user32.GetDisplayConfigBufferSizes(
            flags, ctypes.byref(n_paths), ctypes.byref(n_modes))
        if rc != ERROR_SUCCESS:
            raise DisplayError(f"GetDisplayConfigBufferSizes failed ({rc})")
        paths = (_PATH_INFO * n_paths.value)()
        modes = (_MODE_INFO * n_modes.value)()
        rc = _user32.QueryDisplayConfig(flags, ctypes.byref(n_paths), paths,
                                        ctypes.byref(n_modes), modes, None)
        if rc == ERROR_INSUFFICIENT_BUFFER:
            continue
        if rc != ERROR_SUCCESS:
            raise DisplayError(f"QueryDisplayConfig failed ({rc})")
        return list(paths[: n_paths.value]), list(modes[: n_modes.value])
    raise DisplayError("QueryDisplayConfig kept reporting a too-small buffer")


def _target_key(info):
    """Hashable identity of a path's target (or source) within this boot."""
    return (info.adapterId.LowPart, info.adapterId.HighPart, info.id)


def _target_name(target):
    req = _TARGET_DEVICE_NAME()
    req.header.type = _GET_TARGET_NAME
    req.header.size = ctypes.sizeof(_TARGET_DEVICE_NAME)
    req.header.adapterId = target.adapterId
    req.header.id = target.id
    if _user32.DisplayConfigGetDeviceInfo(ctypes.byref(req)) != ERROR_SUCCESS:
        return None
    return req.monitorFriendlyDeviceName or None


def _is_active(path):
    return bool(path.flags & DISPLAYCONFIG_PATH_ACTIVE)


def _named_targets(paths):
    """Map target key -> friendly name for every connected monitor."""
    names = {}
    for path in paths:
        target = path.targetInfo
        key = _target_key(target)
        if target.targetAvailable and key not in names:
            name = _target_name(target)
            if name:
                names[key] = name
    return names


def connected_displays():
    """{friendly name: is_active} for every connected monitor."""
    paths, _ = _query(QDC_ALL_PATHS)
    names = _named_targets(paths)
    active = {_target_key(p.targetInfo) for p in paths if _is_active(p)}
    return {name: key in active for key, name in names.items()}


def active_display_names():
    """Friendly names of the monitors that are currently on."""
    paths, _ = _query(QDC_ONLY_ACTIVE_PATHS)
    return {name for name in (_target_name(p.targetInfo) for p in paths) if name}


def gdi_name(friendly_name):
    """GDI device name (e.g. ``\\\\.\\DISPLAY2``) of an active monitor, or None.

    This is the name screen-capture tools like HyperHDR store, and Windows
    reassigns it whenever the set of active monitors changes.
    """
    paths, _ = _query(QDC_ONLY_ACTIVE_PATHS)
    for path in paths:
        name = _target_name(path.targetInfo)
        if name and name.lower() == friendly_name.lower():
            req = _SOURCE_DEVICE_NAME()
            req.header.type = _GET_SOURCE_NAME
            req.header.size = ctypes.sizeof(_SOURCE_DEVICE_NAME)
            req.header.adapterId = path.sourceInfo.adapterId
            req.header.id = path.sourceInfo.id
            if _user32.DisplayConfigGetDeviceInfo(ctypes.byref(req)) == ERROR_SUCCESS:
                return req.viewGdiDeviceName or None
    return None


def _resolve(names_by_key, wanted):
    """Turn friendly names into target keys; unknown names raise."""
    by_name = {name.lower(): key for key, name in names_by_key.items()}
    missing = [n for n in wanted if n.lower() not in by_name]
    if missing:
        raise DisplayError(
            f"Display(s) not connected: {missing}. "
            f"Connected: {sorted(names_by_key.values())}")
    return {by_name[n.lower()] for n in wanted}


def _plan(turn_on, turn_off):
    """Pick the path set for the requested layout.

    Returns (paths, modes, chosen) where ``chosen`` is the list of path
    structs (from ``paths``) that should be active afterwards.
    """
    paths, modes = _query(QDC_ALL_PATHS)
    names = _named_targets(paths)
    on_keys = _resolve(names, turn_on)
    off_keys = _resolve(names, turn_off)
    if on_keys & off_keys:
        raise DisplayError("A display cannot be both turned on and off")

    active = [p for p in paths if _is_active(p)]
    chosen = [p for p in active if _target_key(p.targetInfo) not in off_keys]
    used_targets = {_target_key(p.targetInfo) for p in chosen}
    used_sources = {_target_key(p.sourceInfo) for p in chosen}

    # QDC_ALL_PATHS lists candidate paths in the driver's preference order, so
    # the first free source for a target is the one Windows itself would use.
    for path in paths:
        target_key = _target_key(path.targetInfo)
        source_key = _target_key(path.sourceInfo)
        if (target_key in on_keys and target_key not in used_targets
                and path.targetInfo.targetAvailable and source_key not in used_sources):
            chosen.append(path)
            used_targets.add(target_key)
            used_sources.add(source_key)

    unreachable = on_keys - used_targets
    if unreachable:
        raise DisplayError(
            f"No free output for: {sorted(names[k] for k in unreachable)}")
    if not chosen:
        raise DisplayError("Refusing to turn every display off")
    return paths, modes, chosen


def _apply_topology(chosen, flags):
    arr = (_PATH_INFO * len(chosen))()
    for i, path in enumerate(chosen):
        arr[i] = path
        arr[i].flags = DISPLAYCONFIG_PATH_ACTIVE
        arr[i].sourceInfo.modeInfoIdx = DISPLAYCONFIG_PATH_MODE_IDX_INVALID
        arr[i].targetInfo.modeInfoIdx = DISPLAYCONFIG_PATH_MODE_IDX_INVALID
    return _user32.SetDisplayConfig(len(chosen), arr, 0, None,
                                    SDC_TOPOLOGY_SUPPLIED | flags)


def _apply_supplied(chosen, modes, flags):
    """Fallback: keep existing modes, let Windows fill in the new monitors."""
    arr = (_PATH_INFO * len(chosen))()
    new_modes = []
    remap = {}

    def keep(idx):
        if idx == DISPLAYCONFIG_PATH_MODE_IDX_INVALID or idx >= len(modes):
            return DISPLAYCONFIG_PATH_MODE_IDX_INVALID
        if idx not in remap:
            remap[idx] = len(new_modes)
            new_modes.append(modes[idx])
        return remap[idx]

    for i, path in enumerate(chosen):
        was_active = _is_active(path)
        arr[i] = path
        arr[i].flags = DISPLAYCONFIG_PATH_ACTIVE
        if was_active:
            arr[i].sourceInfo.modeInfoIdx = keep(path.sourceInfo.modeInfoIdx)
            arr[i].targetInfo.modeInfoIdx = keep(path.targetInfo.modeInfoIdx)
        else:
            arr[i].sourceInfo.modeInfoIdx = DISPLAYCONFIG_PATH_MODE_IDX_INVALID
            arr[i].targetInfo.modeInfoIdx = DISPLAYCONFIG_PATH_MODE_IDX_INVALID

    mode_arr = (_MODE_INFO * max(len(new_modes), 1))(*new_modes)
    return _user32.SetDisplayConfig(
        len(chosen), arr, len(new_modes), mode_arr if new_modes else None,
        SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES | flags)


def set_displays(turn_on=(), turn_off=(), validate_only=False):
    """Turn the named monitors on/off; monitors not mentioned are left as-is.

    With ``validate_only`` the layout is checked by Windows but not applied.
    Returns which strategy succeeded ("topology" or "supplied").
    """
    _, modes, chosen = _plan(turn_on, turn_off)

    action = SDC_VALIDATE if validate_only else SDC_APPLY
    rc = _apply_topology(chosen, action)
    if rc == ERROR_SUCCESS:
        return "topology"

    save = 0 if validate_only else SDC_SAVE_TO_DATABASE
    rc2 = _apply_supplied(chosen, modes, action | save)
    if rc2 == ERROR_SUCCESS:
        return "supplied"
    raise DisplayError(
        f"SetDisplayConfig rejected the layout (topology: {rc}, supplied: {rc2})")
