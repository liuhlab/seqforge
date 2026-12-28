#!/usr/bin/env python
"""Write the tables of ``docs/kb/index.md`` from the support list.

    pixi run -e test python scripts/write_support_page.py

Each table stands between ``<!-- table: NAME -->`` and ``<!-- end of table -->``. The script changes
nothing else on the page, so the text around a table is written by hand. A test in
``tests/test_kb_support.py`` fails when the page and ``src/seqforge/kb/support_list.yaml`` differ.
"""

from __future__ import annotations

from pathlib import Path

from seqforge.kb.support import page_with_tables

PAGE = Path(__file__).resolve().parents[1] / "docs" / "kb" / "index.md"


def main() -> None:
    """Write every table on the page again."""
    PAGE.write_text(page_with_tables(PAGE.read_text(encoding="utf-8")), encoding="utf-8")


if __name__ == "__main__":
    main()
