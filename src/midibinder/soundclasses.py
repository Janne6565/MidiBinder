"""Persistence for the app-to-sound-class mapping.

The mapping lives in soundClasses.json as ``{"<class id>": ["app.exe", ...]}``.
Class ids are strings on disk (JSON object keys) but ints everywhere in the
config, so conversion happens here rather than at every call site.
"""

import json

from .config import SOUND_CLASSES_FILE


def load():
    """Load the mapping, returning {} if it is missing or corrupt."""
    try:
        with open(SOUND_CLASSES_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError) as e:
        print(f"[WARN] Could not read {SOUND_CLASSES_FILE} ({e}); starting empty")
        return {}


def save(classes: dict):
    with open(SOUND_CLASSES_FILE, "w", encoding="utf-8") as f:
        json.dump(classes, f, indent=2)


def toggle_app(classes: dict, app: str, class_id) -> dict:
    """Add ``app`` to ``class_id``, or remove it if already there.

    An app belongs to at most one class, so adding it elsewhere first strips it
    from any class it currently sits in. Returns the updated mapping.
    """
    key = str(class_id)

    if app in classes.get(key, []):
        classes[key].remove(app)
        print(f"Removed {app} from class {key}")
        return classes

    for apps in classes.values():
        if app in apps:
            apps.remove(app)
    classes.setdefault(key, []).append(app)
    print(f"Assigned {app} to class {key}")
    return classes
