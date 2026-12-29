"""Check the 50 job readings in format 3 against values that were read off the GEO records.

    python scripts/research/reading_format_3/expected.py AFTER [STUDY ...]

Every row was read off the records before the pass ran. The spec promised most of them, and the rest
are what a trial run got wrong. The script prints each row, with the samples that differ, and exits 1
when one does. With studies named, it checks only their rows.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from compare import load, rows, said

from seqforge.kb.support import lookup_technology
from seqforge.study.reading import read_reading
from seqforge.study.relations import relations

Claims = dict[str, Any]


def says(label: str, term: str | None, text: str = "", **more: Any) -> Callable[[Claims], bool]:
    """The claim has this term, a text that holds these words, and these other fields."""

    def check(row: Claims) -> bool:
        claim = row[label]
        found = re.search(text, claim.get("text") or "", re.IGNORECASE)
        return claim.get("term") == term and bool(found) and more.items() <= claim.items()

    return check


def gap(label: str, mark: str) -> Callable[[Claims], bool]:
    """The claim is a gap of this kind."""
    return lambda row: mark in row[label]


def named(name: str) -> Callable[[Claims], bool]:
    """The lookup gives the technology this name."""
    return lambda row: lookup_technology(row["assay"].get("text", "")).name == name


def against(words: str) -> Callable[[Claims], bool]:
    """A passage against the technology says these words."""
    return lambda row: any(words in quote for quote in row["assay"]["against"])


def on_the_bulk_line(row: Claims) -> bool:
    """The technology has a name that fits the bulk line of the support list."""
    lines = lookup_technology(row["assay"].get("text", "")).lines
    return any(line.technology == "Bulk RNA-seq" for line in lines)


def _range(first: int, last: int) -> list[str]:
    return [f"GSM{n}" for n in range(first, last + 1)]


def _all_of(*checks: Callable[[Claims], bool]) -> Callable[[Claims], bool]:
    return lambda row: all(check(row) for check in checks)


#: Each row: the study, its samples or ``None`` for all of them, the labels to show, and the check.
ROWS: list[tuple[str, Iterable[str] | None, tuple[str, ...], Callable[[Claims], bool]]] = [
    (
        "GSE97461",
        _range(2565655, 2565670),
        ("rna_type", "assay"),
        _all_of(says("rna_type", "ribosome_bound"), named("TRAP-seq")),
    ),
    (
        "GSE97461",
        _range(3475596, 3475598),
        ("rna_type", "assay"),
        _all_of(says("rna_type", "other"), named("Ribo-seq")),
    ),
    ("GSE140511", ["GSM4160643"], ("rna_type",), says("rna_type", "nuclear")),
    (
        "GSE329430",
        ["GSM9703838"],
        ("sample_mark",),
        says("sample_mark", "second_library", library="GSM9703840"),
    ),
    (
        "GSE329430",
        ["GSM9703840"],
        ("rna_type", "sample_mark"),
        _all_of(says("rna_type", "tags"), gap("sample_mark", "na")),
    ),
    (
        "GSE329430",
        ["GSM9703846"],
        ("assay", "sample_mark"),
        _all_of(named("10x Flex"), says("sample_mark", "sample_barcode")),
    ),
    ("GSE329430", _range(9703851, 9703857), ("assay",), on_the_bulk_line),
    ("GSE335500", None, ("other_species",), says("other_species", "NCBITaxon:9606")),
    ("GSE274290", ["GSM8446960"], ("sample_mark",), gap("sample_mark", "unknown")),
    (
        "GSE274290",
        _range(8446961, 8446966),
        ("rna_type",),
        says("rna_type", "other", "small|mi(cro)?RNA|ncRNA"),
    ),
    ("GSE146013", None, ("rna_type",), says("rna_type", "other", "small|mi(cro)?RNA")),
    ("GSE153881", None, ("rna_type",), says("rna_type", "other", r"vesicle|exosom|\bEVs?\b")),
    (
        "GSE131269",
        _range(3768288, 3768299),
        ("rna_type", "assay"),
        _all_of(says("rna_type", "other"), named("Ribo-seq")),
    ),
    ("GSE222631", None, ("assay",), on_the_bulk_line),
    ("GSE241718", None, ("rna_type",), says("rna_type", "nuclear")),
    ("GSE256266", None, ("rna_type",), says("rna_type", "nuclear")),
    ("GSE288106", None, ("rna_type",), says("rna_type", "nuclear")),
    (
        "GSE241718",
        None,
        ("assay",),
        _all_of(named("Singleron GEXSCOPE"), against("10x Genomics")),
    ),
    ("GSE126954", ["GSM4318946"], ("assay",), named("sci-RNA-seq")),
    (
        "GSE126954",
        _range(3618670, 3618676),
        ("assay",),
        lambda row: lookup_technology(row["assay"].get("text", "")).name.startswith("10x"),
    ),
    ("GSE335500", None, ("assay",), named("SMARTer")),
    *(
        (
            "GSE329430",
            [cells],
            ("sample_mark",),
            says("sample_mark", "second_library", library=tags),
        )
        for cells, tags in (
            ("GSM9703839", "GSM9703841"),
            ("GSM9703842", "GSM9703844"),
            ("GSM9703843", "GSM9703845"),
        )
    ),
    (
        "GSE329430",
        ["GSM9703841", "GSM9703844", "GSM9703845", "GSM9703849", "GSM9703850"],
        ("rna_type", "sample_mark"),
        _all_of(says("rna_type", "tags"), gap("sample_mark", "na")),
    ),
    *(
        (
            "GSE329430",
            libraries,
            ("rna_type", "assay"),
            _all_of(says("rna_type", "tags", words), named("10x Chromium 3' gene expression")),
        )
        for libraries, words in (
            (["GSM9703840", "GSM9703841"], r"^(?!.*(HTO|hashtag|ADT|antibody))"),
            (["GSM9703844", "GSM9703845"], r"^(?!.*(CMO|CellPlex))"),
            (["GSM9703849", "GSM9703850"], r"^(?!.*(CMO|CellPlex|HTO|hashtag))"),
        )
    ),
    (
        "GSE329430",
        ["GSM9703847", "GSM9703848"],
        ("assay", "sample_mark"),
        _all_of(
            lambda row: "v4" in row["assay"].get("text", ""), says("sample_mark", "cell_barcode")
        ),
    ),
    (
        "GSE329430",
        _range(9703851, 9703857),
        ("rna_type", "sample_mark"),
        _all_of(says("rna_type", "whole_cell"), gap("sample_mark", "na")),
    ),
    ("GSE97461", None, ("sample_mark",), gap("sample_mark", "na")),
]
#: The samples of GSE165978 that stay replicates. The other five are each a group of their own.
PAIRS = [["GSM5059685", "GSM5059692"], ["GSM5059689", "GSM5059693"]]


def main(after: Path, studies: list[str]) -> int:
    """Print each row that was asked about, and count the ones that differ."""
    wrong = 0
    for study, samples, labels, check in ROWS:
        if studies and study not in studies:
            continue
        file = load(after, study)
        claims = rows(file)
        for row in claims.values():
            quotes = [file["passages"][n]["quote"] for n in row["assay"].get("against", [])]
            row["assay"] = {**row["assay"], "against": quotes}
        differ = [g for g in samples or claims if not check(claims[g])]
        wrong += bool(differ)
        print("DIFFERS" if differ else "ok", study, ", ".join(labels), sep="\t")
        for g in differ:
            print("", g, *(said(claims[g][label]) for label in labels), sep="\t")
    if not studies or "GSE165978" in studies:
        reading, _ = read_reading(load(after, "GSE165978"))
        pairs = [r["samples"] for r in relations(reading)["replicates"]] if reading else None
        wrong += pairs != PAIRS
        print("ok" if pairs == PAIRS else "DIFFERS", "GSE165978", "replicates", pairs, sep="\t")
    return int(wrong > 0)


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), sys.argv[2:]))
