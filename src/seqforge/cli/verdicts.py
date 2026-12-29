"""`seqforge verdicts`: the verdict file of a dataset, checked against its written format.

``validate`` says whether one file is in the current format, and what is wrong with it when it is
not. It reads the one file and nothing else, and writes none.
"""

from __future__ import annotations

from pathlib import Path

import typer

from ..verdicts import check
from ._common import _print_check, _yaml_content
from .root import verdicts_app


@verdicts_app.command("validate")
def verdicts_validate(
    file: Path = typer.Argument(..., help="A dataset's verdict file, library_verdicts.yaml."),
) -> None:
    """Check one verdict file against the current format.

    Prints the same JSON object as study check-bounds, with the same exit codes: 0 for a valid file;
    3 for a rejected one; 2 for a file that cannot be read. The check reads the file alone, so it
    does not look for a quote in the record it names. No command writes this file yet.
    """
    data, problems = _yaml_content(file)
    _print_check(file, check.FORMAT, problems or check.check_verdicts(data))
