"""Launcher for MIDI Binder (.pyw = no console window on Windows).

Kept at the project root so the autostart shortcut has a stable target that
does not depend on the working directory it is launched from.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from midibinder.app import main  # noqa: E402  (import needs the path above)

if __name__ == "__main__":
    sys.exit(main())
