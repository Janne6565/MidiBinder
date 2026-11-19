"""Keeps HyperHDR's screen grabber pointed at the right monitor.

HyperHDR stores the capture display by its GDI name (``\\\\.\\DISPLAY2|<GPU>``),
not by monitor. Windows renumbers GDI names whenever the set of active monitors
changes (profile switch, reboot, re-plugging), so the grabber silently ends up
capturing a different screen. ``HyperHdrSync`` watches the configured monitor's
GDI name and rewrites HyperHDR's ``systemGrabber.device`` when it drifts.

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
import socket
import threading
import time

from . import displays
from .config import (
    HYPERHDR_DISPLAY,
    HYPERHDR_HOST,
    HYPERHDR_PASSWORD_ENV,
    HYPERHDR_PORT,
    HYPERHDR_RETRY_DELAY,
    HYPERHDR_SYNC_INTERVAL,
)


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

    def grabber_modes(self):
        """Capture devices HyperHDR's system grabber currently offers."""
        info = self.call("serverinfo")
        return (info.get("systemGrabbers") or {}).get("modes") or []


def _gdi_of(device):
    """``\\\\.\\DISPLAY2|NVIDIA ...`` -> ``\\\\.\\DISPLAY2``."""
    return (device or "").split("|", 1)[0]


def sync_grabber(gdi, password, dry_run=False):
    """Point the system grabber at ``gdi``.

    Returns the device string now configured, or None if HyperHDR does not
    list ``gdi`` yet (it enumerates displays lazily after a topology change;
    the caller retries). Raises AuthError / HyperHdrError on failure.
    """
    with HyperHdrClient() as client:
        if password:
            client.login(password)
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


class HyperHdrSync(threading.Thread):
    """Polls the monitor's GDI name and syncs HyperHDR when it changes.

    Polling is cheap (one QueryDisplayConfig call); HyperHDR is only contacted
    when the GDI name differs from the last one confirmed in HyperHDR, so a
    steady state costs no network traffic at all.
    """

    def __init__(self, display=HYPERHDR_DISPLAY):
        super().__init__(daemon=True, name="HyperHdrSync")
        self.display = display
        self.password = os.environ.get(HYPERHDR_PASSWORD_ENV) or None
        self._synced_gdi = None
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
                    return
            except Exception as e:
                print(f"[ERROR] HyperHDR sync: {e}")
                self._retry_at = time.time() + HYPERHDR_RETRY_DELAY
            self._wake.wait(HYPERHDR_SYNC_INTERVAL)
            self._wake.clear()

    def _tick(self):
        """One poll. Returns False to stop the thread for good."""
        gdi = displays.gdi_name(self.display)
        if gdi is None:
            # Monitor is off; HyperHDR has nothing correct to point at.
            self._synced_gdi = None
            return True
        if gdi == self._synced_gdi or time.time() < self._retry_at:
            return True

        try:
            device = sync_grabber(gdi, self.password)
        except AuthError as e:
            print(f"[ERROR] HyperHDR sync disabled — login rejected ({e}). "
                  f"Check {HYPERHDR_PASSWORD_ENV} and restart.")
            return False
        except (OSError, HyperHdrError) as e:
            # HyperHDR not running or mid-restart: try again later.
            print(f"[WARN] HyperHDR sync: {e}; retrying in {HYPERHDR_RETRY_DELAY:.0f}s")
            self._retry_at = time.time() + HYPERHDR_RETRY_DELAY
            return True

        if device is None:
            # HyperHDR has not enumerated the new display yet.
            self._retry_at = time.time() + HYPERHDR_SYNC_INTERVAL
        else:
            self._synced_gdi = gdi
        return True
