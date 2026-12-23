"""Frozen-app entry point (also handy for ``python run_xingtu.py``)."""

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
for _extra in (_ROOT, _ROOT / ".deps"):
    if _extra.is_dir() and str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))

from xingtu.app import main

if __name__ == "__main__":
    raise SystemExit(main())
