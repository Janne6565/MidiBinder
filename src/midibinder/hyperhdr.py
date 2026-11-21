"""Keeps HyperHDR in step with the projector.

Two jobs, one thread (``HyperHdrSync``):

1. **Grabber device.** HyperHDR stores the capture display by its GDI name
   (``\\\\.\\DISPLAY2|<GPU>``), not by monitor. Windows renumbers GDI names
   whenever the set of active monitors changes (profile switch, reboot,
   re-plugging), so the grabber silently ends up on a different screen. The
   sync rewrites ``systemGrabber.device`` when the projector's GDI name drifts.

2. **Ambilight gating.** Ambilight should only run while the projector is an
   active display *and* the default audio output. The PC's HyperHDR does not
   drive LEDs itself — it captures the screen and forwards it to the Pi — so
   "off" means disabling the FORWARDER (the Pi drops the PC's image when the
   connection closes) and the SYSTEMGRABBER (no pointless capture). Both are
   runtime component states, so nothing is written to HyperHDR's config.

   The state is applied when the condition *changes*, so toggling ambilight by
   hand in HyperHDR sticks until the next change. A HyperHDR restart resets
   components to their configured state; the sync holds a persistent
   connection, notices it drop, and re-applies on reconnect.

API notes (HyperHDR v22, JSON over TCP)
---------------------------------------
* Changing config needs *admin* rights. API tokens do not grant them; a
  password login does. The password is read from the environment, never from
  the repo.
* ``setconfig`` validates the *whole* settings object and fills anything
  missing with defaults, so a partial update would reset every other setting.
  We therefore read the full config, change one field and write it all back —
  the same thing HyperHDR's web UI does. Only records that actually changed are
  persisted.
* Repeated failed logins lock the API until HyperHDR restarts, so a rejected
  password disables syncing instead of retrying.
"""

import json
import os
import select
import socket
import threading
import time

from . import audio, displays
from .config import (
    HYPERHDR_AMBILIGHT_OUTPUT,
    HYPERHDR_DISPLAY,
    HYPERHDR_HOST,
    HYPERHDR_PASSWORD_ENV,
    HYPERHDR_PORT,
    HYPERHDR_RETRY_DELAY,
    HYPERHDR_SYNC_INTERVAL,
)

# Order matters: on the way down, cut the Pi off first; on the way up, have
# frames ready before the Pi starts receiving.
AMBILIGHT_OFF_ORDER = ("FORWARDER", "SYSTEMGRABBER")
AMBILIGHT_ON_ORDER = ("SYSTEMGRABBER", "FORWARDER")


class HyperHdrError(RuntimeError):
    pass


class AuthError(HyperHdrError):
    pass


class HyperHdrClient:
    """Minimal newline-delimited JSON client for HyperHDR's TCP API."""

    def __init__(self, host=HYPERHDR_HOST, port=HYPERHDR_PORT, timeout=5.0):
        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._file = self._sock.makefile("rwb")
        self._tan = 0

    def close(self):
        try:
            self._file.close()
        finally:
            self._sock.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def is_alive(self):
        """False once HyperHDR has closed the connection (e.g. it restarted)."""
        try:
            readable, _, _ = select.select([self._sock], [], [], 0)
            if not readable:
                return True
            return self._sock.recv(1, socket.MSG_PEEK) != b""
        except OSError:
            return False

    def call(self, command, subcommand=None, **fields):
        self._tan += 1
        msg = {"command": command, "tan": self._tan, **fields}
        if subcommand:
            msg["subcommand"] = subcommand
        self._file.write((json.dumps(msg) + "\n").encode("utf-8"))
        self._file.flush()
        # Skip anything that is not the reply to this request.
        while True:
            line = self._file.readline()
            if not line:
                raise HyperHdrError("connection closed by HyperHDR")
            reply = json.loads(line)
            if reply.get("tan") == self._tan:
                break
        if not reply.get("success"):
            error = reply.get("error") or "unknown error"
            if error == "No Authorization":
                raise AuthError(f"{command} {subcommand or ''}: {error}".strip())
            raise HyperHdrError(f"{command} {subcommand or ''}: {error}".strip())
        return reply.get("info")

    def login(self, password):
        self.call("authorize", "login", password=password)

    def get_config(self):
        return self.call("config", "getconfig")

    def set_config(self, config):
        self.call("config", "setconfig", config=config)

    def server_info(self):
        return self.call("serverinfo")

    def grabber_modes(self):
        """Capture devices HyperHDR's system grabber currently offers."""
        return (self.server_info().get("systemGrabbers") or {}).get("modes") or []

    def component_states(self):
        return {c["name"]: c["enabled"] for c in self.server_info().get("components", [])}

    def set_component(self, name, enabled):
        self.call("componentstate", componentstate={"component": name, "state": enabled})


def _gdi_of(device):
    """``\\\\.\\DISPLAY2|NVIDIA ...`` -> ``\\\\.\\DISPLAY2``."""
    return (device or "").split("|", 1)[0]


def sync_grabber(client, gdi, dry_run=False):
    """Point the system grabber at ``gdi``.

    Returns the device string now configured, or None if HyperHDR does not
    list ``gdi`` yet (it enumerates displays lazily after a topology change;
    the caller retries). Raises AuthError / HyperHdrError on failure.
    """
    config = client.get_config()
    grabber = config.get("systemGrabber")
    if not isinstance(grabber, dict):
        raise HyperHdrError("config has no systemGrabber section")

    current = grabber.get("device", "")
    if _gdi_of(current).lower() == gdi.lower():
        return current

    candidates = [m for m in client.grabber_modes()
                  if _gdi_of(m).lower() == gdi.lower()]
    if not candidates:
        return None
    new_device = candidates[0]

    if dry_run:
        print(f"[INFO] HyperHDR (dry run): would change grabber "
              f"{current!r} -> {new_device!r}")
        return current

    updated = json.loads(json.dumps(config))  # deep copy
    updated["systemGrabber"]["device"] = new_device
    client.set_config(updated)

    written = client.get_config().get("systemGrabber", {}).get("device")
    if written != new_device:
        raise HyperHdrError(f"setconfig did not stick (device is {written!r})")
    print(f"[INFO] HyperHDR grabber {current!r} -> {new_device!r}")
    return new_device


def set_ambilight(client, enabled):
    """Enable/disable the grabber and forwarder; skips ones already right."""
    states = client.component_states()
    for name in (AMBILIGHT_ON_ORDER if enabled else AMBILIGHT_OFF_ORDER):
        if states.get(name) != enabled:
            client.set_component(name, enabled)
    print(f"[INFO] HyperHDR ambilight {'on' if enabled else 'off'}")


def ambilight_wanted(gdi, default_output):
    """Projector is an active display and (if configured) the audio output."""
    if gdi is None:
        return False
    if HYPERHDR_AMBILIGHT_OUTPUT is None:
        return True
    return bool(default_output) and \
        HYPERHDR_AMBILIGHT_OUTPUT.lower() in default_output.lower()


class HyperHdrSync(threading.Thread):
    """Polls display/audio state and keeps HyperHDR in step with it.

    Polling is local and cheap (one QueryDisplayConfig call, one default-device
    read). HyperHDR is only contacted when something needs changing, over a
    connection that is kept open so a HyperHDR restart is noticed.
    """

    def __init__(self, display=HYPERHDR_DISPLAY):
        super().__init__(daemon=True, name="HyperHdrSync")
        self.display = display
        self.password = os.environ.get(HYPERHDR_PASSWORD_ENV) or None
        self._client = None
        self._synced_gdi = None
        self._applied_ambilight = None
        self._retry_at = 0.0
        self._wake = threading.Event()

    def poke(self):
        """Check now instead of waiting for the next poll (e.g. after a switch)."""
        self._wake.set()

    def run(self):
        if not self.password:
            print(f"[WARN] HyperHDR sync: {HYPERHDR_PASSWORD_ENV} is not set; "
                  f"trying without login")
        while True:
            try:
                if not self._tick():
                    self._disconnect()
                    return
            except Exception as e:
                print(f"[ERROR] HyperHDR sync: {e}")
                self._disconnect()
                self._retry_at = time.time() + HYPERHDR_RETRY_DELAY
            self._wake.wait(HYPERHDR_SYNC_INTERVAL)
            self._wake.clear()

    # --- connection ------------------------------------------------------

    def _connect(self):
        client = HyperHdrClient()
        try:
            if self.password:
                client.login(self.password)
        except Exception:
            client.close()
            raise
        self._client = client
        # Fresh connection: HyperHDR may have restarted and reset components.
        self._applied_ambilight = None

    def _disconnect(self):
        if self._client is not None:
            try:
                self._client.close()
            except OSError:
                pass
            self._client = None

    # --- polling ---------------------------------------------------------

    def _tick(self):
        """One poll. Returns False to stop the thread for good."""
        if self._client is not None and not self._client.is_alive():
            print("[INFO] HyperHDR connection lost; will re-apply on reconnect")
            self._disconnect()
            self._applied_ambilight = None

        gdi = displays.gdi_name(self.display)
        want_ambilight = ambilight_wanted(gdi, audio.get_default_device_name())

        grabber_stale = gdi is not None and gdi != self._synced_gdi
        ambilight_stale = want_ambilight != self._applied_ambilight
        if not (grabber_stale or ambilight_stale) or time.time() < self._retry_at:
            return True

        try:
            if self._client is None:
                self._connect()

            if grabber_stale:
                device = sync_grabber(self._client, gdi)
                if device is None:
                    # HyperHDR has not enumerated the new display yet; keep
                    # ambilight off until it captures the right screen.
                    self._retry_at = time.time() + HYPERHDR_SYNC_INTERVAL
                    want_ambilight = False
                else:
                    self._synced_gdi = gdi

            if want_ambilight != self._applied_ambilight:
                set_ambilight(self._client, want_ambilight)
                self._applied_ambilight = want_ambilight
        except AuthError as e:
            print(f"[ERROR] HyperHDR sync disabled — login rejected ({e}). "
                  f"Check {HYPERHDR_PASSWORD_ENV} and restart.")
            return False
        except (OSError, HyperHdrError) as e:
            # HyperHDR not running or mid-restart: try again later.
            print(f"[WARN] HyperHDR sync: {e}; retrying in {HYPERHDR_RETRY_DELAY:.0f}s")
            self._disconnect()
            self._retry_at = time.time() + HYPERHDR_RETRY_DELAY
        return True
