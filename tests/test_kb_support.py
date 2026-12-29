"""The support list and the table of names: one name for each wording, and one page for people.

The wordings in ``fixtures/technology_wordings.tsv`` were written by hand from the rule, before the
lookup ran.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from seqforge import kb
from seqforge.cli import app
from seqforge.kb import support

_REPO = Path(__file__).resolve().parents[1]
_WORDINGS = [
    tuple(row.split("\t"))
    for row in (_REPO / "tests/fixtures/technology_wordings.tsv")
    .read_text(encoding="utf-8")
    .splitlines()
    if not row.startswith("#")
]
_TENX = {
    "10x Chromium 3' gene expression",
    "10x Chromium 5' gene expression",
    "10x Multiome, gene expression",
    "10x Multiome, ATAC",
}
_ONE_CELL = {
    *(_TENX - {"10x Multiome, ATAC"}),
    "BD Rhapsody whole transcriptome",
    "SPLiT-seq, as published in 2018",
    "Smart-seq3",
}
#: The lines that each name fits, when it is not itself the name of one line.
_FITS = {
    "10x Multiome": {"10x Multiome, gene expression", "10x Multiome, ATAC"},
    "10x Genomics": _TENX,
    "single-nucleus RNA-seq": _ONE_CELL,
    "single-cell RNA-seq": _ONE_CELL,
    "RNA-seq": {*_ONE_CELL, "Bulk RNA-seq"},
}
_BULK_KITS = {
    *("SMARTer", "SMART-Seq", "Smart-seq2", "Ovation", "NEBNext Single Cell/Low Input"),
    *("QuantSeq", "TagSeq", "TRAP-seq", "RiboTag", "polysome RNA-seq"),
}


@pytest.mark.parametrize(("wording", "place", "name"), _WORDINGS)
def test_a_wording_gets_one_name_and_the_lines_it_fits(wording: str, place: str, name: str) -> None:
    """A row of the table of names stops a technology, so its name comes with no line at all."""
    found = kb.lookup_technology(wording)

    assert (found.found_in or "-", found.name) == (place, wording if name == "-" else name)
    fits = {line.technology for line in found.lines}
    if place in ("technology_names", "-"):
        assert fits == set()
    else:
        assert fits == _FITS.get(name, {"Bulk RNA-seq"} if name in _BULK_KITS else {name})


def test_every_spelling_finds_its_own_home() -> None:
    """Each spelling has one home, so asking for it leads back there and nowhere else.

    `kb lint` finds two homes that write the same spelling. This also finds a spelling that another
    place takes first, as a row "single cell" would take the alias "single cell 3-prime v3". An
    entry's descriptive aliases are left out: they are as true of other technologies.
    """
    listed = kb.support_list()
    line_of = {entry: line.technology for line in listed.lines for entry in line.entries}
    homes = [
        *(
            (
                line_of[tech_id],
                [tech_id, *spec.identity.aliases],
            )
            for tech_id, spec in kb.load_all_specs().items()
        ),
        *((line.technology, [line.technology]) for line in listed.lines),
        *(
            (name, [name, *spellings])
            for line in listed.lines
            for take in line.takes
            for name, spellings in take.names.items()
        ),
        *((general.name, [general.name, *general.spellings]) for general in listed.general_names),
        *((row.name, [row.name, *row.spellings]) for row in support.technology_names()),
    ]
    astray = {
        spelling: found
        for home, spellings in homes
        for spelling in spellings
        if (found := kb.lookup_technology(spelling).name) != home
    }
    assert astray == {}


def test_a_name_that_reads_as_an_entry_is_found_in_a_sentence() -> None:
    """A row can stop a library and never lets one through, also when its name reads as an entry.

    The KB reads "Smart-seq3xpress" as Smart-seq3, so a claim of it passed as that entry. A row added
    later whose name holds an alias has to be found too. A sentence can also mention the technology of
    another library, and its words can hold a name by chance, so no other row is searched there.
    """
    misread = {
        wording: row.name
        for row in support.technology_names()
        for wording in (row.name, *row.spellings)
        if kb.resolve_chemistry_id(wording) is not None
    }
    assert misread["Smart-seq3xpress"] == "Smart-seq3xpress"
    found = {w: kb.misread_technology(f"Libraries were made with {w}, as before.") for w in misread}
    assert found == misread
    both = "single-cell combinatorial indexing RNA-seq (SPLiT-seq)"
    assert kb.misread_technology(both) == "sci-RNA-seq", "an extra question beats a missed library"
    assert kb.misread_technology("10x 5' v2, with V(D)J libraries of the same cells") is None
    assert kb.misread_technology("Smart-seq3 libraries, pooled on one Flex lane") is None


@pytest.mark.parametrize(
    ("path", "change", "says"),
    [
        pytest.param(
            "SUPPORT_LIST",
            lambda data: data["lines"][0].update(colour="red"),
            "colour",
            id="a-field-it-does-not-know",
        ),
        pytest.param(
            "SUPPORT_LIST",
            lambda data: data["lines"][0]["entries"].append("10x-3p-gex-v9"),
            "names the entry '10x-3p-gex-v9', which does not exist",
            id="an-entry-that-does-not-exist",
        ),
        pytest.param(
            "SUPPORT_LIST",
            lambda data: data["lines"][0]["entries"].remove("10x-gemx-3p-v4"),
            "'10x-gemx-3p-v4' has a pipeline, and no line",
            id="an-entry-with-a-pipeline-on-no-line",
        ),
        pytest.param(
            "SUPPORT_LIST",
            lambda data: data["lines"][0]["entries"].append("smartseq3"),
            "'smartseq3' is on 2 lines",
            id="an-entry-on-two-lines",
        ),
        pytest.param(
            "SUPPORT_LIST",
            lambda data: data["species"][0]["assemblies"].append("hg99"),
            "'hg99', which liulab-genome does not list",
            id="an-assembly-that-is-not-pinned",
        ),
        pytest.param(
            "SUPPORT_LIST",
            lambda data: data["species"][0]["assemblies"].append("mm39"),
            "'mm39', which liulab-genome lists for Mus musculus",
            id="the-assembly-of-another-species",
        ),
        pytest.param(
            "SUPPORT_LIST",
            lambda data: data["species"][1].update(taxid=10116),
            "Mus musculus has the taxid 10116, and 10090 is right",
            id="the-taxid-of-another-species",
        ),
        pytest.param(
            "SUPPORT_LIST",
            lambda data: data["species"][3].update(taxid=10090),
            "Saccharomyces cerevisiae has the taxid 10090, and 4932 is right",
            id="a-wrong-taxid-where-the-assembly-is-of-a-strain",
        ),
        pytest.param(
            "SUPPORT_LIST",
            lambda data: data["general_names"][0]["spellings"].append("SMART Seq"),
            "'SMART Seq' has two homes",
            id="a-spelling-on-the-list-twice",
        ),
        pytest.param(
            "TECHNOLOGY_NAMES",
            lambda data: data[0]["spellings"].append("SC3P-v2"),
            "'SC3P-v2' has two homes",
            id="an-alias-of-an-entry-in-the-table",
        ),
        pytest.param(
            "TECHNOLOGY_NAMES",
            lambda data: data[0].update(pattern="tag-?seq"),
            "'TagSeq'",
            id="a-pattern-that-finds-a-kit-of-the-list",
        ),
        pytest.param(
            "TECHNOLOGY_NAMES",
            lambda data: data[0].update(entries=["bulk-rnaseq"]),
            "entries",
            id="a-row-that-names-an-entry",
        ),
    ],
)
def test_kb_lint_says_what_is_wrong_with_a_broken_list(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    path: str,
    change: Callable[[Any], object],
    says: str,
) -> None:
    """A broken list exits 3, as a broken entry does. The last row is why a row stops and never lets
    through: it has no field that could name a line."""
    data = yaml.safe_load(getattr(support, path).read_text(encoding="utf-8"))
    change(data)
    broken = tmp_path / "broken.yaml"
    broken.write_text(yaml.safe_dump(data), encoding="utf-8")
    monkeypatch.setattr(support, path, broken)

    result = CliRunner().invoke(app, ["kb", "lint"])

    assert result.exit_code == 3
    report = json.loads(result.stdout)["support_list"]
    assert report["ok"] is False
    assert any(says in problem for problem in report["problems"]), report["problems"]


@pytest.mark.repo
def test_the_support_page_shows_the_list() -> None:
    page = (_REPO / "docs/kb/index.md").read_text(encoding="utf-8")
    assert support.page_with_tables(page) == page, (
        "docs/kb/index.md differs from the support list. "
        "Run `pixi run -e test python scripts/write_support_page.py`"
    )


@pytest.mark.repo
def test_a_table_that_never_ends_stops_the_writer_of_the_support_page() -> None:
    """The text after the last table is written by hand. Without that table's closing mark, all of it
    would count as part of the table and be gone from the page."""
    before, _, after = (_REPO / "docs/kb/index.md").read_text("utf-8").rpartition(support.END)
    assert after.strip()

    with pytest.raises(ValueError, match="combined references"):
        support.page_with_tables(before + after)
