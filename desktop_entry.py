import os
import sys
# PyInstaller --windowed has no attached console. Some GUI and ASGI
# libraries expect a file-like stdout/stderr rather than None.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")
from app.desktop import main

if __name__ == "__main__":
    raise SystemExit(main())