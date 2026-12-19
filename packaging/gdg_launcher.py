"""PyInstaller entry script for Gaday DevGuide.exe (the gdg package)."""
import sys

from gdg.main import main

if __name__ == "__main__":
    sys.exit(main())
