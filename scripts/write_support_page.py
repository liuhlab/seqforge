#!/usr/bin/env python
"""Write the tables of ``docs/kb/index.md`` from the support list.

    pixi run -e test python scripts/write_support_page.py

Each table stands between ``<!-- table: NAME -->`` and ``<!-- end of table -->``. The script changes
nothing else on the page, so the text around a table is written by hand. A test in
``tests/test_support_list.py`` fails when the page and ``src/seqforge/kb/support_list.yaml`` differ.
"""

from __future__ import annotations

from pathlib import Path

from seqforge.kb.support import support_tables

PAGE = Path(__file__).resolve().parents[1] / "docs" / "kb" / "index.md"


def main() -> None:
    """Replace every table on the page, and stop when the page has no place for one."""
    page = PAGE.read_text(encoding="utf-8")
    end = "<!-- end of table -->"
    for name, table in support_tables().items():
        start = f"<!-- table: {name} -->"
        if page.count(start) != 1:
            raise SystemExit(f"{PAGE.name} needs one place for the table {name!r}: {start}")
        before, rest = page.split(start)
        _, _, after = rest.partition(end)
        page = f"{before}{start}\n\n{table}\n\n{end}{after}"
    PAGE.write_text(page, encoding="utf-8")


if __name__ == "__main__":
    main()
