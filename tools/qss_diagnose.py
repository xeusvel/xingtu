"""Find QSS blocks that Qt's stylesheet parser rejects."""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
for extra in (ROOT, ROOT / ".deps"):
    if extra.is_dir() and str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from PySide6.QtCore import qInstallMessageHandler  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from xingtu.ui import theme  # noqa: E402

app = QApplication([])
qss = theme.build_stylesheet()
messages: list[str] = []


def handler(mode, context, message):  # noqa: ANN001
    messages.append(message)


qInstallMessageHandler(handler)

# strip comments, then split into top-level blocks while respecting strings
import re  # noqa: E402

clean = re.sub(r"/\*.*?\*/", "", qss, flags=re.S)
blocks: list[str] = []
depth = 0
start = 0
in_string = False
quote = ""
for i, ch in enumerate(clean):
    if in_string:
        if ch == quote and clean[i - 1] != "\\":
            in_string = False
        continue
    if ch in "\"'":
        in_string = True
        quote = ch
    elif ch == "{":
        depth += 1
    elif ch == "}":
        depth -= 1
        if depth == 0:
            blocks.append(clean[start : i + 1].strip())
            start = i + 1

print("blocks:", len(blocks))
for i, block in enumerate(blocks):
    messages.clear()
    app.setStyleSheet(block)
    app.processEvents()
    if any("parse" in m.lower() for m in messages):
        selector = block.split("{", 1)[0].strip()
        print(f"BAD #{i}: {selector}")
        print("   ", messages)
    elif any("Unknown property" in m or "Could not" in m for m in messages):
        print(f"WARN #{i}: {block.split('{',1)[0].strip()} -> {messages}")
print("done")
