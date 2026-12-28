"""The format check of the verdict file, through ``seqforge verdicts validate``.

The file here is written by hand. No command writes one yet.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from seqforge.cli import app
from seqforge.verdicts.check import REASONS

runner = CliRunner()

_DOCS = Path(__file__).resolve().parents[1] / "docs"

#: Two expression libraries, each with the library that holds its tags, a technology that is not on
#: the support list, an ordinary bulk library, a question that nothing quoted backs, two libraries
#: whose one passage names no library, a run's record and a person's words, and an expression
#: library whose tag library has no sample in the study.
FILE = """
format: 1
study: GSE1
reading_hash: 417f28f1e99f7d81ad7eb0fea8166b5dc8337e56fb4f43369498d83ce9bea5fd
support_list_hash: 9b1dee3c0a5f4c0fd1f6c2f0c7a3f7a0c1b2d3e4f5061728394a5b6c7d8e9f00
kb_version: 2026.8.8
resolve_version: 2026.12.6
seqforge_version: 2026.7.2
passages:
  1: {record: [GSM1, GSM3], field: Sample_title, quote: 'cells of two genotypes, lane 1'}
  2: {record: [GSM2, GSM4], field: Sample_title, quote: 'cells of two genotypes, lane 2'}
  3: {record: [GSM3, GSM4], field: Sample_description, quote: Read 2 file contains CMO reads.}
  4: {record: GSM5, field: Sample_title, quote: GEM-X Flex}
  5: {record: each_sample, field: Sample_library_strategy, quote: RNA-Seq}
  6: {record: SRR8, field: RUN/SRAFiles/SRAFile@semantic_name, quote: 10X Genomics bam file}
  7: {person: who made the libraries, date: 2026-12-27, quote: one mouse per library}
libraries:
  GSM1:
    biosample_accession: SAMN1
    verdict: refuse
    reasons: {mark_in_second_library: {library: GSM3, quoted: [1, 3]}}
    reads: {10x-3p-gex-v3: 0.84, 10x-3p-gex-v3.1: 0.84}
  GSM2:
    verdict: refuse
    reasons: {mark_in_second_library: {library: GSM4, quoted: [2]}}
  GSM3:
    verdict: refuse
    reasons: {tags_only: {quoted: [3], p: 0.9}}
  GSM4:
    verdict: refuse
    reasons: {tags_only: {quoted: [3]}}
  GSM5:
    verdict: refuse
    reasons: {technology_not_on_list: {technology: 10x Flex, quoted: [4]}}
  GSM6: {verdict: process, quoted: [5], reads: {bulk-rnaseq: 0.98}}
  GSM7:
    verdict: ask
    reasons: {species_unclear: {question: 'Which species is it?'}}
  GSM8:
    verdict: refuse
    reasons: {barcodes_only_in_bam: {quoted: [6]}}
  GSM9: {verdict: process, quoted: [7], reads: {bulk-rnaseq: 0.98}}
  GSM10:
    verdict: refuse
    reasons: {mark_in_second_library: {library: null, quoted: [5]}}
"""

#: Stands for a field that a copy leaves out.
GONE = object()
#: A rejection whose reason is the type checker's own wording is held by its field alone.
ITS_TYPE = ""


def _validate(tmp_path: Path, text: str) -> tuple[int, dict[str, Any]]:
    """What the check says of one file with this text."""
    path = tmp_path / "library_verdicts.yaml"
    path.write_text(text)
    result = runner.invoke(app, ["verdicts", "validate", str(path)])
    return result.exit_code, json.loads(result.stdout)


def _changed(changes: dict[str, Any]) -> str:
    """The file with each dotted path set to its value, or left out."""
    content = yaml.safe_load(FILE)
    for path, value in changes.items():
        *way, last = [int(part) if part.isdigit() else part for part in path.split(".")]
        at = content
        for step in way:
            at = at[step]
        if value is GONE:
            del at[last]
        else:
            at[last] = value
    return yaml.safe_dump(content, sort_keys=False)


@pytest.mark.parametrize(
    ("changes", "field", "reason"),
    [
        # Accepted, although it is wrong: GSM1 has its tags in GSM3, of the same lane. GSM4 is a tag
        # library too, so only a person who reads the quotes can see that it is the wrong one.
        pytest.param(
            {"libraries.GSM1.reasons.mark_in_second_library.library": "GSM4"},
            None,
            "",
            id="the tag library of the other lane",
        ),
        pytest.param({"format": 2}, "format", "expected 1", id="another format number"),
        pytest.param(
            {"libraries.GSM1.verdit": "refuse"},
            "libraries.GSM1.verdit",
            "not a field",
            id="a misspelled field",
        ),
        pytest.param(
            {"libraries.GSM1.verdict": "skip"},
            "libraries.GSM1.verdict",
            ITS_TYPE,
            id="a verdict that is not one of the three",
        ),
        pytest.param(
            {"libraries.GSM6.reads": GONE},
            "libraries.GSM6.reads",
            "reads that fit an entry",
            id="process without the reads",
        ),
        pytest.param(
            {"libraries.GSM6.quoted": []},
            "libraries.GSM6.quoted",
            "at least one passage",
            id="process without a quote",
        ),
        pytest.param(
            {"libraries.GSM6.reads": {}},
            "libraries.GSM6.reads",
            "reads that fit an entry",
            id="process although the reads fit nothing",
        ),
        pytest.param(
            {"libraries.GSM6.reads": {"bulk-rnaseq": 98}},
            "libraries.GSM6.reads.bulk-rnaseq",
            ITS_TYPE,
            id="a score above one",
        ),
        pytest.param(
            {"libraries.GSM6.reasons": {"tags_only": {"quoted": [5]}}},
            "libraries.GSM6.reasons",
            "carries no reason",
            id="process with a reason",
        ),
        pytest.param(
            {"libraries.GSM5.reasons": {}},
            "libraries.GSM5.reasons",
            "at least one reason",
            id="refuse without a reason",
        ),
        pytest.param(
            {"libraries.GSM5.reasons": {"samples_unclear": {"question": "Which?", "quoted": [4]}}},
            "libraries.GSM5.reasons.samples_unclear",
            "not a reason to refuse",
            id="refuse with the reason of a question",
        ),
        pytest.param(
            {"libraries.GSM3.reasons.tags_only.quoted": GONE},
            "libraries.GSM3.reasons.tags_only.quoted",
            "missing",
            id="a reason without a quote",
        ),
        pytest.param(
            {"libraries.GSM5.reasons.too_small": {"quoted": [4]}},
            "libraries.GSM5.reasons.too_small",
            "not a reason to refuse",
            id="a reason that is on no list",
        ),
        pytest.param(
            {"libraries.GSM5.reasons.technology_not_on_list.technology": GONE},
            "libraries.GSM5.reasons.technology_not_on_list.technology",
            "missing",
            id="no name of the technology",
        ),
        pytest.param(
            {"libraries.GSM1.reasons.mark_in_second_library.library": GONE},
            "libraries.GSM1.reasons.mark_in_second_library.library",
            "missing",
            id="no word on which library holds the tags",
        ),
        pytest.param(
            {"libraries.GSM1.reasons.mark_in_second_library.library": "GSM1"},
            "libraries.GSM1.reasons.mark_in_second_library.library",
            "the library itself",
            id="the library with the tags is itself",
        ),
        pytest.param(
            {"libraries.GSM1.reasons.mark_in_second_library.library": "GSM2"},
            "libraries.GSM1.reasons.mark_in_second_library.library",
            "tags_only",
            id="the library with the tags is an expression library",
        ),
        pytest.param(
            {"libraries.GSM3.reasons.tags_only.quoted": [99]},
            "libraries.GSM3.reasons.tags_only.quoted",
            "passage 99 does not exist",
            id="a passage number that does not exist",
        ),
        pytest.param(
            {"passages.4.field": GONE},
            "passages[4]",
            "a record and its field",
            id="a passage with a record and no field",
        ),
        pytest.param(
            {"libraries.GSM1.biosample_accession": "SAM1"},
            "libraries.GSM1.biosample_accession",
            ITS_TYPE,
            id="a BioSample accession with a typo",
        ),
        pytest.param(
            {"no_verdict": {"GSM3": {"blocker": "CORRUPT_FASTQ", "step": "manifest"}}},
            "no_verdict.GSM3",
            "listed once",
            id="one library with and without a verdict",
        ),
        pytest.param(
            {"no_verdict": {"GSM11": {"blocker": "OOPS", "step": "manifest"}}},
            "no_verdict.GSM11.blocker",
            ITS_TYPE,
            id="an unknown blocker code",
        ),
        pytest.param({"libraries": {}}, "libraries", "no library", id="a file with no library"),
        pytest.param(
            {"support_list_hash": GONE},
            "support_list_hash",
            "missing",
            id="no hash of the support list",
        ),
        pytest.param({"study": GONE}, "study", "missing", id="a reading_hash without its study"),
        pytest.param(
            {"reading_hash": "417f28f1"},
            "reading_hash",
            ITS_TYPE,
            id="a reading_hash that lost characters",
        ),
        pytest.param(
            {"libraries.GSM3.reasons.tags_only.p": 90},
            "libraries.GSM3.reasons.tags_only.p",
            ITS_TYPE,
            id="a p above one",
        ),
        # Beyond the copies that the format was drawn with.
        pytest.param(
            {"resolve_version": GONE},
            "resolve_version",
            "missing",
            id="no version of the code that judges the reads",
        ),
        pytest.param(
            {"study": GONE, "reading_hash": GONE},
            "libraries.GSM3.reasons.tags_only.p",
            "no reading",
            id="a p in a file without a reading",
        ),
        pytest.param(
            {"libraries.GSM1.reasons.mark_in_second_library.quoted": [2, 3]},
            "libraries.GSM1.reasons.mark_in_second_library.quoted",
            "covers GSM1",
            id="every quote is from the records of other libraries",
        ),
        pytest.param(
            {"libraries.GSM3.reasons.tags_only.technology": "cell hashing"},
            "libraries.GSM3.reasons.tags_only.technology",
            "not a field of tags_only",
            id="a field that belongs to another reason",
        ),
        pytest.param(
            {"libraries.GSM5.quoted": [4]},
            "libraries.GSM5.quoted",
            "under a reason",
            id="a refusal with a quote beside its reasons",
        ),
        pytest.param(
            {"libraries.GSM5.reasons": {"two_species": {"species": "Mus musculus", "quoted": [4]}}},
            "libraries.GSM5.reasons.two_species.species",
            "each of the two species",
            id="two species of which one is named",
        ),
        pytest.param(
            {"libraries.GSM7.reasons.species_unclear.question": " "},
            "libraries.GSM7.reasons.species_unclear.question",
            "blank",
            id="a question that asks nothing",
        ),
        pytest.param(
            {"passages.7.date": GONE},
            "passages[7]",
            "a person and the date",
            id="a person's words without their date",
        ),
    ],
)
def test_a_file_broken_in_one_way_is_rejected_with_the_field_and_the_reason(
    tmp_path: Path, changes: dict[str, Any], field: str | None, reason: str
) -> None:
    """Each verdict carries what backs it, on a reason from its own list, over a passage that covers
    its library: a copy that breaks one rule exits as a refusal, and only that rule speaks."""
    code, said = _validate(tmp_path, _changed(changes))

    assert (code, said["format"], said["valid"]) == (
        (0, 1, True) if field is None else (3, 1, False)
    )
    assert {p["field"] for p in said["problems"]} == ({field} if field else set()), said
    assert all(reason in p["reason"] for p in said["problems"]), said


def test_a_file_that_cannot_be_read_gets_no_answer_on_its_format(tmp_path: Path) -> None:
    """Bytes that are not UTF-8 are no verdict file in any format: the command says that it cannot
    read the file, where a rejection would name a field."""
    path = tmp_path / "library_verdicts.yaml"
    path.write_bytes(b"format: 1\nstudy: \xff\xfe\n")

    result = runner.invoke(app, ["verdicts", "validate", str(path)])

    assert result.exit_code == 2
    assert "cannot read" in result.output


@pytest.mark.repo
def test_the_complete_example_on_the_format_page_passes_the_check(tmp_path: Path) -> None:
    """A person copies the page's example to start a file of their own, so it follows the format in
    every part, among them a question, a person's words and a library without a verdict."""
    page = (_DOCS / "formats" / "library-verdicts.md").read_text()
    example = page.split("\n## A complete example\n")[1].split("```yaml\n")[1].split("```")[0]

    code, said = _validate(tmp_path, example)

    assert (code, said["problems"]) == (0, [])


@pytest.mark.repo
def test_the_rule_page_lists_the_reasons_that_the_check_takes() -> None:
    """The list of reasons is closed, and a person reads it on the rule page while code reads its
    own: a reason added to one of the two is a reason that the other calls wrong."""
    page = (_DOCS / "how-it-works" / "refusal.md").read_text()
    tables = {"refuse": "## Reasons for a refusal", "ask": "## When seqforge asks"}

    listed = {
        verdict: re.findall(
            r"^\| `([a-z_]+)`", page.split(f"\n{heading}\n")[1].split("\n## ")[0], re.MULTILINE
        )
        for verdict, heading in tables.items()
    }

    assert listed == {verdict: list(words) for verdict, words in REASONS.items()}
