"""星图看图 — a calm, local, ad-free image viewer for Windows."""

from __future__ import annotations

import sys
from pathlib import Path

__version__ = "0.4.1"


def _bootstrap_local_deps() -> None:
    """Make the development-only ``.deps`` folder importable.

    Frozen builds bundle everything inside the executable, so this is a no-op
    there. During development the dependencies live in ``<project>/.deps``.
    """

    if getattr(sys, "frozen", False):
        return
    deps = Path(__file__).resolve().parent.parent / ".deps"
    if deps.is_dir() and str(deps) not in sys.path:
        sys.path.insert(0, str(deps))


_bootstrap_local_deps()
