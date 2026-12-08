"""Every unit test imports backend modules by name, run alone or with the rest."""
import sys
from pathlib import Path

BACKEND = str(Path(__file__).resolve().parents[2] / 'backend')
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)
