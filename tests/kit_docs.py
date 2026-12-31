"""User docs as one text: the README plus the pages that hold its details."""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES = ("README.md", "docs/checks.md", "docs/safety.md", "docs/lab.md", "docs/compare.md",
         "docs/windows.md")


def kit_docs():
    parts = []
    for page in PAGES:
        with open(os.path.join(ROOT, page), encoding="utf-8") as f:
            parts.append(f.read())
    return "\n".join(parts)
