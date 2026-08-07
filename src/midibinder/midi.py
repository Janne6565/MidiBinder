"""MIDI transport: port discovery, the input loop, and pad lighting.

Knows nothing about audio or applications — it turns MIDI messages into
callbacks and turns light requests into MIDI messages.
"""

import time

import mido

from .config import MESSAGE_INPUT_COOLDOWN, MIDI_DEVICE_PREFIX, NOTE_COLORS


class DeviceNotFound(RuntimeError):
    pass


class MidiController:
    """Owns the connection to the controller.

    ``on_note`` is called with a note number when a pad is pressed;
    ``on_control`` with (control, value) where value is normalised to 0.0-1.0.
    """

    def __init__(self, on_note, on_control, device_prefix=MIDI_DEVICE_PREFIX,
                 display_inputs=False):
        self.on_note = on_note
        self.on_control = on_control
        self.device_prefix = device_prefix
        self.display_inputs = display_inputs
        self._outport = None
        self._last_note_time = {}

    # --- output ---------------------------------------------------------

    def set_light(self, note, on: bool):
        """Light or unlight a pad. Silently ignored while disconnected."""
        outport = self._outport
        if outport is None:
            return
        try:
            velocity = NOTE_COLORS.get(note, 0) if on else 0
            outport.send(mido.Message("note_on", note=note, velocity=velocity))
        except Exception as e:
            print(f"[ERROR] Sending MIDI message: {e}")

    # --- input ----------------------------------------------------------

    def _find_ports(self):
        inputs, outputs = mido.get_input_names(), mido.get_output_names()
        inport = next((n for n in inputs if n.startswith(self.device_prefix)), None)
        outport = next((n for n in outputs if n.startswith(self.device_prefix)), None)
        if not inport or not outport:
            raise DeviceNotFound(
                f"{self.device_prefix} not found. Inputs: {inputs}, Outputs: {outputs}"
            )
        return inport, outport

    def _handle(self, msg):
        if self.display_inputs:
            print(msg)

        if msg.type == "note_on":
            # The controller repeats note_on while a pad is held; debounce so a
            # single press does not fire the binding many times.
            if self._last_note_time.get(msg.note, 0) + MESSAGE_INPUT_COOLDOWN >= time.time():
                return
            self._last_note_time[msg.note] = time.time()
            if msg.velocity == 127:
                self.on_note(msg.note)

        elif msg.type == "control_change":
            self.on_control(msg.control, msg.value / 127)

    def _run_once(self):
        inport_name, outport_name = self._find_ports()
        print(f"[INFO] Connected to {inport_name}")
        with mido.open_input(inport_name) as inport, \
                mido.open_output(outport_name) as outport:
            self._outport = outport
            try:
                for msg in inport:
                    self._handle(msg)
            finally:
                self._outport = None

    def run_forever(self, retry_delay=1.0):
        """Run the input loop, reconnecting if the controller is unplugged."""
        while True:
            try:
                self._run_once()
                print(f"[INFO] MIDI loop ended, reconnecting in {retry_delay}s...")
            except DeviceNotFound as e:
                print(f"[WARN] {e}")
            except Exception as e:
                print(f"[ERROR] MIDI loop crashed: {e}")
            time.sleep(retry_delay)
