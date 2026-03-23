import threading
import subprocess
import ctypes
from ctypes import wintypes
import pyautogui
import pyperclip
import json
import mido
import time
from audio2 import AudioController
import windowOverlay

SOUND_CLASSES_FILE = "soundClasses.json"

messageInputCooldown = 0.031
displayMidiInputs = False

# Initialize audio controller
audio = AudioController()
audio.set_app_classes(json.load(open(SOUND_CLASSES_FILE)))

outport = None
lastCalledNote = {}
lastChangedLoudness = time.time()
howLongDisplay = 1

noteColors = {
    33: 127, 34: 127, 35: 127, 81: 127, 82: 127, 83: 127,
    57: 126, 58: 1, 59: 127, 60: 1, 73: 1, 74: 127, 75: 126, 76: 126
}

classToAssignNote = {1: 33, 2: 34, 3: 35, 4: 81, 6: 82, 7: 83}

keyChecker = {
    "audio": {
        73: audio.is_muted,
        74: lambda: True,
        75: lambda: True,
        76: lambda: True,
    },
    "apps": {
        57: lambda: True,
        58: lambda: True,
        59: lambda: True,
        60: lambda: True,
    }
}

classColors = {
    1: "gray", 2: "blue", 3: "darkgreen",
    4: "yellow", 6: "yellow", 7: "yellow"
}

classNames = {
    1: "Discord", 2: "Games", 3: "Music",
    4: "Browser", 6: " - ", 7: " - "
}

noteForClass = {68: 1, 70: 2, 72: 3, 80: 4, 82: 6, 84: 7}
loudnessForClass = {key: 1 for key in classColors}
changedClass = {key: False for key in classColors}
globalVolumes = {0: 0}
globalsChanged = {0: False}

potentiometerListener = {
    66: lambda level: setGlobalVolume(0, level),
}


def setGlobalVolume(index, level):
    globalVolumes[index] = level
    globalsChanged[index] = True
    windowOverlay.notifyChanged()


def get_focused_app():
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not handle:
            return None
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = wintypes.DWORD(512)
            ctypes.windll.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
            return buf.value.split('\\')[-1] if buf.value else None
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        return None


def toggleAppInClass(classId):
    app = get_focused_app()
    if not app:
        return
    classKey = str(classId)
    try:
        with open(SOUND_CLASSES_FILE, 'r') as f:
            classes = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        classes = {}

    if classKey in classes and app in classes[classKey]:
        classes[classKey].remove(app)
        print(f"Removed {app} from class {classKey}")
    else:
        for key in classes:
            if app in classes[key]:
                classes[key].remove(app)
        if classKey not in classes:
            classes[classKey] = []
        classes[classKey].append(app)
        print(f"Assigned {app} to class {classKey}")

    with open(SOUND_CLASSES_FILE, 'w') as f:
        json.dump(classes, f, indent=2)
    audio.set_app_classes(classes)


def chainMethods(*calls):
    for call in calls:
        call()


def setLight(note, color):
    if outport:
        outport.send(mido.Message('note_on', note=note, velocity=color))


def changeLight(note, onOff):
    if outport:
        try:
            velocity = noteColors.get(note, 0) if onOff else 0
            outport.send(mido.Message('note_on', note=note, velocity=velocity))
        except Exception as e:
            print(f"Error sending MIDI message: {e}")


def checkSoundClasses():
    for key, changed in list(changedClass.items()):
        if changed:
            changedClass[key] = False
            audio.change_volume_for_class(key, loudnessForClass[key])


def checkAudioDisplay():
    if lastChangedLoudness + howLongDisplay > time.time():
        pass


def checkNotesToCheckFor():
    for group in ["audio", "apps"]:
        for note, func in keyChecker[group].items():
            checkKey(note, func)


def checkKey(note, func):
    try:
        changeLight(note, func())
    except Exception:
        changeLight(note, False)


def checkAssignmentLights():
    app = get_focused_app()
    for classId, note in classToAssignNote.items():
        isInClass = app is not None and app in audio.app_classes.get(str(classId), [])
        changeLight(note, isInClass)


def checkGlobalVolumes():
    if globalsChanged[0]:
        globalsChanged[0] = False
        audio.set_global_volume(globalVolumes[0])


def handleMidiStuff():
    global lastCalledNote, lastChangedLoudness, changedClass, loudnessForClass, outport

    print(mido.get_input_names())
    print(mido.get_output_names())

    inport_name = next((n for n in mido.get_input_names() if n.startswith("DJControl Instinct P8")), None)
    outport_name = next((n for n in mido.get_output_names() if n.startswith("DJControl Instinct P8")), None)
    if not inport_name or not outport_name:
        raise RuntimeError(f"DJControl Instinct P8 not found. Inputs: {mido.get_input_names()}, Outputs: {mido.get_output_names()}")

    with mido.open_input(inport_name) as inport:
        with mido.open_output(outport_name) as outport:
            for msg in inport:
                if displayMidiInputs:
                    print(msg)
                if msg.type == 'note_on':
                    if lastCalledNote.get(msg.note, 0) + messageInputCooldown < time.time():
                        lastCalledNote[msg.note] = time.time()
                        if msg.velocity == 127 and msg.note in keyListener:
                            keyListener[msg.note]()

                elif msg.type == 'control_change':
                    if msg.control in noteForClass:
                        classId = noteForClass[msg.control]
                        loudnessForClass[classId] = msg.value / 127
                        changedClass[classId] = True
                        lastChangedLoudness = time.time()
                        windowOverlay.notifyChanged()
                    if msg.control in potentiometerListener:
                        potentiometerListener[msg.control](msg.value / 127)


def safeHandleMidiStuff():
    while True:
        try:
            handleMidiStuff()
        except Exception as e:
            print(f"[ERROR] MIDI loop crashed: {e}")
            time.sleep(1)  # avoid tight restart loop
        print("[INFO] MIDI loop ended, restarting in 1s...")
        time.sleep(1)


def startProgram(program):
    threading.Thread(target=lambda: subprocess.call(program)).start()


def pressKey(key):
    pyautogui.press(key)


def generateRandomString(length):
    import random
    import string
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=length))


def enterRandomString():
    pyautogui.write(generateRandomString(20))


def copy(string):
    pyperclip.copy(string)


keyListener = {
    33: lambda: toggleAppInClass(1),
    34: lambda: toggleAppInClass(2),
    35: lambda: toggleAppInClass(3),
    81: lambda: toggleAppInClass(4),
    82: lambda: toggleAppInClass(6),
    83: lambda: toggleAppInClass(7),
    57: lambda: startProgram("C:\\Program Files\\BraveSoftware\\Brave-Browser\\Application\\brave.exe"),
    58: lambda: startProgram("C:\\Users\\janne\\AppData\\Local\\Discord\\app-1.0.9012\\Discord.exe"),
    59: lambda: startProgram("C:\\Users\\janne\\AppData\\Roaming\\Spotify\\Spotify.exe"),
    60: lambda: startProgram("C:\\Program Files (x86)\\Steam\\steam.exe"),
    73: audio.toggle_global_mute,
    74: lambda: pressKey("playpause"),
    75: lambda: pressKey("prevtrack"),
    76: lambda: pressKey("nexttrack"),
}


def checkEverything():
    while True:
        try:
            checkSoundClasses()
            checkNotesToCheckFor()
            checkAssignmentLights()
            checkGlobalVolumes()
            checkAudioDisplay()
        except Exception as e:
            print(f"[ERROR] checkEverything crashed: {e}")
        time.sleep(0.1)


def buildAudioLevels():
    tabs = [{'title': 'Master', 'percentage': globalVolumes[0], 'color': 'white'}]
    tabs += [
        {'title': classNames[classId], 'percentage': loudnessForClass[classId], 'color': classColors[classId]}
        for classId in classColors
        if classNames[classId].strip()
    ]
    return {'tabs': tabs}


def onOverlayUpdate():
    windowOverlay.setInformation(buildAudioLevels())


threading.Thread(target=checkEverything, daemon=True).start()
threading.Thread(target=safeHandleMidiStuff, daemon=True).start()
windowOverlay.instantiateEverything(callOnUpdate=onOverlayUpdate)
