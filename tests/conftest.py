"""Unit tests of the TESSERA-AEI code. Portable: they need no local data, models or experiments.

Run from the repository root:  python -m pytest tests
(the package is imported from src/ when it is not installed).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
