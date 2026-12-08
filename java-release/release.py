#!/usr/bin/env python3
"""Einstieg der Release-Komponente für Java-Projekte. Befehle: python3 java-release/release.py --help"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from factory_release.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
