"""The support list: what `kb lint` says about a broken one, and the page that shows it."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from seqforge.cli import app
from seqforge.kb import support

_REPO = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("change", "says"),
    [
        pytest.param(
            lambda data: data["lines"][0].update(colour="red"),
            "colour",
            id="a-field-it-does-not-know",
        ),
        pytest.param(
            lambda data: data["lines"][0]["entries"].append("10x-3p-gex-v9"),
            "names the entry '10x-3p-gex-v9', which does not exist",
            id="an-entry-that-does-not-exist",
        ),
        pytest.param(
            lambda data: data["lines"][0]["entries"].remove("10x-gemx-3p-v4"),
            "'10x-gemx-3p-v4' has a pipeline, and no line",
            id="an-entry-with-a-pipeline-on-no-line",
        ),
        pytest.param(
            lambda data: data["lines"][0]["entries"].append("smartseq3"),
            "'smartseq3' is on 2 lines",
            id="an-entry-on-two-lines",
        ),
        pytest.param(
            lambda data: data["species"][0]["assemblies"].append("hg99"),
            "'hg99', which liulab-genome does not list",
            id="an-assembly-that-is-not-pinned",
        ),
        pytest.param(
            lambda data: data["species"][0]["assemblies"].append("mm39"),
            "'mm39', which liulab-genome lists for Mus musculus",
            id="the-assembly-of-another-species",
        ),
        pytest.param(
            lambda data: data["general_names"][0]["spellings"].append("SMART Seq"),
            "'SMART Seq' has two homes",
            id="a-spelling-on-the-list-twice",
        ),
    ],
)
def test_kb_lint_says_what_is_wrong_with_a_broken_list(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    change: Callable[[Any], object],
    says: str,
) -> None:
    """A broken list exits 3, as a broken entry does."""
    data = yaml.safe_load(support.SUPPORT_LIST.read_text(encoding="utf-8"))
    change(data)
    broken = tmp_path / "broken.yaml"
    broken.write_text(yaml.safe_dump(data), encoding="utf-8")
    monkeypatch.setattr(support, "SUPPORT_LIST", broken)

    result = CliRunner().invoke(app, ["kb", "lint"])

    assert result.exit_code == 3
    report = json.loads(result.stdout)["support_list"]
    assert report["ok"] is False
    assert any(says in problem for problem in report["problems"]), report["problems"]


@pytest.mark.repo
def test_the_support_page_shows_the_list() -> None:
    page = (_REPO / "docs/kb/index.md").read_text(encoding="utf-8")
    stale = [
        name
        for name, table in support.support_tables().items()
        if f"<!-- table: {name} -->\n\n{table}\n\n<!-- end of table -->" not in page
    ]
    assert not stale, (
        f"docs/kb/index.md differs from the support list in {stale}. "
        "Run `pixi run -e test python scripts/write_support_page.py`"
    )
