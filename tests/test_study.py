"""The format checks of a study's files and the relations of a reading, through ``seqforge study``.

Every file here is written by hand in the test. The repo's own 50 bounds files are checked where the
standard set is listed, in ``test_study_folder.py``.
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from seqforge.cli import app
from study_kit import READING, VALID, gap, material, quoted

runner = CliRunner()

#: A rejection whose reason is the type checker's own wording is held by its field alone.
ITS_TYPE = ""


def _check(
    tmp_path: Path, content: dict[str, Any] | str, verb: str = "check-bounds"
) -> tuple[int, dict[str, Any]]:
    """What ``verb`` says of one file, whose content is given, or its text as it is written."""
    path = tmp_path / "study-file.yaml"
    text = content if isinstance(content, str) else yaml.safe_dump(content, sort_keys=False)
    path.write_text(text)
    result = runner.invoke(app, ["study", verb, str(path)])
    return result.exit_code, json.loads(result.stdout)


def _a_key_twice(content: dict[str, Any]) -> str:
    """The file's text with its ``study`` line written a second time, which a dict cannot hold."""
    return yaml.safe_dump(content, sort_keys=False) + "study: GSE1\n"


def _without(*path: str | int) -> Any:
    def change(bounds: dict[str, Any]) -> None:
        *way, last = path
        at: Any = bounds
        for step in way:
            at = at[step]
        del at[last]

    return change


def _with(value: Any, *path: str | int) -> Any:
    def change(bounds: dict[str, Any]) -> None:
        *way, last = path
        at: Any = bounds
        for step in way:
            at = at[step]
        at[last] = value

    return change


def test_a_bounds_file_in_the_current_format_is_accepted(tmp_path: Path) -> None:
    """A claim of each backing, a passage from a record and one from a paper, a null probability,
    and both PMID and lowercase DOI paper ids."""
    bounds = copy.deepcopy(VALID)
    bounds["papers"].append("doi:10.1101/2024.01.15.575678")
    code, said = _check(tmp_path, bounds)

    assert (code, said["valid"], said["problems"]) == (0, True, [])


@pytest.mark.parametrize(
    ("change", "field", "reason"),
    [
        pytest.param(_with(2, "format"), "format", "expected 1", id="another format number"),
        pytest.param(_without("format"), "format", "expected 1", id="no format number"),
        pytest.param(
            _with({}, "split_samples"), "split_samples", "not a field", id="a sample split"
        ),
        pytest.param(
            _with("no label applies", "left_out", 0, "na"),
            "left_out[0].na",
            "not a field",
            id="a mark the bounds do not have",
        ),
        pytest.param(
            _without("series", 0, "quoted"), "series[0]", "this one has none", id="no backing mark"
        ),
        pytest.param(
            _with("Worked out.", "series", 0, "inferred"),
            "series[0]",
            "this one has quoted and inferred",
            id="two backing marks",
        ),
        pytest.param(
            _with([1, 7], "series", 0, "quoted"),
            "series[0].quoted",
            "passage 7 does not exist",
            id="a quoted claim points to a passage that is not there",
        ),
        pytest.param(
            _with([], "series", 0, "quoted"),
            "series[0].quoted",
            "at least one passage",
            id="a quoted claim points to no passage",
        ),
        pytest.param(
            _with([7], "series", 1, "see"),
            "series[1].see",
            "passage 7 does not exist",
            id="an inferred claim rests on a passage that is not there",
        ),
        pytest.param(
            _with(" ", "series", 1, "inferred"),
            "series[1].inferred",
            "says how",
            id="inferred without saying how",
        ),
        pytest.param(
            _with(1.5, "left_out", 0, "p"),
            "left_out[0].p",
            ITS_TYPE,
            id="a probability above one",
        ),
        pytest.param(
            _with("0.5", "series", 0, "p"), "series[0].p", ITS_TYPE, id="a probability in quotes"
        ),
        pytest.param(
            _with(True, "series", 0, "p"), "series[0].p", ITS_TYPE, id="a probability of true"
        ),
        pytest.param(
            _with(["1"], "series", 0, "quoted"),
            "series[0].quoted[0]",
            ITS_TYPE,
            id="a passage number in quotes",
        ),
        pytest.param(
            _with("GSM3618670", "series", 0, "id"),
            "series[0].id",
            "GSE<number>",
            id="a sample kept as a Series",
        ),
        pytest.param(
            _with(["GSE5"], "papers"), "papers[0]", "pmid:<number>", id="a Series among the papers"
        ),
        pytest.param(
            _with(["doi:10.1101/UPPER"], "papers"),
            "papers[0]",
            "doi:<doi>",
            id="an uppercase DOI among the papers",
        ),
        pytest.param(_with(" ", "reason"), "reason", "blank", id="a blank reason"),
        pytest.param(
            _with(" ", "left_out", 0, "id"), "left_out[0].id", "blank", id="a left-out blank id"
        ),
        pytest.param(
            _with(" ", "left_out", 0, "unknown"),
            "left_out[0].unknown",
            "blank",
            id="a left-out record with a blank note",
        ),
        pytest.param(_a_key_twice, "study", "written twice", id="a key written twice"),
        pytest.param(
            _with(None, "models", "probabilities"),
            "series[0].p",
            "models.probabilities",
            id="a probability no model is named for",
        ),
        pytest.param(
            _with("GSE2", "left_out", 0, "id"),
            "left_out[0].id",
            "already placed at series[1].id",
            id="a record both kept and left out",
        ),
        pytest.param(
            _with({"GSE9": "A Series"}, "titles"),
            "titles.GSE9",
            "not a record these bounds place",
            id="a title for a record the bounds do not place",
        ),
        pytest.param(
            _without("passages", 1, "field"),
            "passages[1]",
            "a record and its field",
            id="a passage that does not say where it was read",
        ),
        pytest.param(
            _with(
                {"person": "an author", "date": "2026-12-27", "quote": "one mouse"}, "passages", 1
            ),
            "passages[1].person",
            "not a field",
            id="a person's words, which only a verdict file takes",
        ),
    ],
)
def test_a_broken_bounds_file_is_rejected_with_the_field_and_the_reason(
    tmp_path: Path, change: Any, field: str, reason: str
) -> None:
    """One format at a time, no sample split, and no claim without its backing: a file that breaks
    the written format exits as a refusal, and each problem names where it is and why."""
    bounds = copy.deepcopy(VALID)

    code, said = _check(tmp_path, change(bounds) or bounds)

    assert (code, said["valid"]) == (3, False)
    assert any(p["field"] == field and reason in p["reason"] for p in said["problems"]), said


def _a_factor_one_row_writes(reading: dict[str, Any]) -> None:
    reading["factors"]["batch"] = {**reading["factors"]["genotype"], "levels": ["a", "b"]}
    reading["factors"]["batch"]["baseline"] = None
    reading["samples"]["GSM1"]["batch"] = quoted("first", level="a")


def _marked(where: str, **claim: Any) -> Any:
    """Tags in another library: ``where`` says so with ``claim``, and GSM2 holds only tags."""

    def change(reading: dict[str, Any]) -> None:
        reading["samples"]["GSM2"]["rna_type"] = {"term": "tags", "quoted": [1], "p": 0.9}
        row = reading["shared"] if where == "shared" else reading["samples"][where]
        row["sample_mark"] = {"term": "second_library", "quoted": [1], "p": 0.9, **claim}

    return change


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda reading: None, id="nine libraries of a pull-down study"),
        pytest.param(
            _marked("GSM1", term=["second_library", "genotype"], library="GSM2"),
            id="two marks, one of them in the tag library that the claim names",
        ),
        pytest.param(
            _marked("GSM1", library=None), id="a tag library that the study has no sample for"
        ),
    ],
)
def test_a_reading_in_the_current_format_is_accepted(tmp_path: Path, change: Any) -> None:
    """Each of the four backings, a passage of each source, a label of the study's own, a range, a
    row that replaces a shared claim, a gap that names the passages it rests on, a claim that names
    a passage against it, a treatment of two compounds, a dose and a duration with no number, a
    number on the study's own label, and the id for healthy as a disease term. A sample is covered by
    the BioSample record it links. One sample's record can stand against a factor, which is about the
    study, and can be what an inferred claim on another sample rests on."""
    reading = copy.deepcopy(READING)
    change(reading)

    code, said = _check(tmp_path, reading, "check-reading")

    assert (code, said["valid"], said["problems"]) == (0, True, [])


@pytest.mark.parametrize(
    ("change", "field", "reason"),
    [
        pytest.param(
            _with(2, "format"), "format", "expected 3, found 2", id="an older format number"
        ),
        pytest.param(
            _with(["records", "full text"], "read"),
            "read[1]",
            ITS_TYPE,
            id="something read that the format does not name",
        ),
        pytest.param(_with([], "factors"), "factors", "not a mapping", id="factors as a list"),
        pytest.param(
            _with("No pull-down.", "shared", "target", "na"),
            "shared.target",
            "this one has quoted and na",
            id="a claim both quoted and marked as not applying",
        ),
        pytest.param(
            _with([1], "shared", "assay", "see"),
            "shared.assay.see",
            "no see beside it",
            id="a quoted claim that also rests on passages",
        ),
        pytest.param(
            _with([9], "factors", "age", "quoted"),
            "factors.age.quoted",
            "passage 9 does not exist",
            id="a factor backed by a passage that is not there",
        ),
        pytest.param(
            _with([9], "shared", "assay", "against"),
            "shared.assay.against",
            "passage 9 does not exist",
            id="a claim that names a passage against it that is not there",
        ),
        pytest.param(
            _with([3], "samples", "GSM3", "age", "quoted"),
            "samples.GSM3.age.quoted",
            "no passage here covers GSM3",
            id="a claim that quotes only another sample's record",
        ),
        pytest.param(
            _with([3], "shared", "age", "quoted"),
            "shared.age.quoted",
            "no passage here covers GSM1, GSM2, GSM6 or GSM7",
            id="a shared claim whose passage covers only one of the samples it stands for",
        ),
        pytest.param(
            _with([4, 3], "samples", "GSM4", "age", "against"),
            "samples.GSM4.age.against",
            "passage 3 does not cover GSM4",
            id="another sample's record against a claim",
        ),
        pytest.param(
            _with(["UBERON:0002107", "UBERON:0001114"], "shared", "tissue", "term"),
            "shared.tissue.term",
            "a list is for sample_mark, other_species or treatment",
            id="a list of terms on a label that takes one",
        ),
        pytest.param(
            _without("ontology_snapshot"),
            "ontology_snapshot",
            "missing",
            id="ontology ids with no snapshot named",
        ),
        *(
            pytest.param(
                _with(
                    {"levels": ["a"], "baseline": None, "ordered": False, "quoted": [1], "p": 1},
                    "factors",
                    label,
                ),
                f"factors.{label}",
                "never a factor",
                id=f"{label} made a factor",
            )
            for label in ("target", "sample_mark")
        ),
        pytest.param(
            _without("shared", "strain"),
            "samples.GSM1.strain",
            "missing",
            id="a label no row and no shared claim writes",
        ),
        pytest.param(
            _with(gap("unknown"), "shared", "species"),
            "shared.species",
            "never unknown or na",
            id="a species that is not known",
        ),
        pytest.param(
            _without("samples", "GSM1", "biosample", "id"),
            "samples.GSM1.biosample.id",
            "missing",
            id="a biosample with no id",
        ),
        pytest.param(
            _with("Perhaps an inbred line.", "shared", "strain", "text"),
            "shared.strain.text",
            "gives no value",
            id="a gap that still says something",
        ),
        pytest.param(
            _with({"na": "Not aged.", "level": "old", "p": 0.5}, "samples", "GSM4", "age"),
            "samples.GSM4.age.level",
            "gives no value",
            id="a gap that still names a level",
        ),
        pytest.param(
            _with(" ", "shared", "donor", "na"), "shared.donor.na", "blank", id="a blank reason"
        ),
        pytest.param(
            _with({"quoted": [1], "p": 0.9}, "shared", "assay"),
            "shared.assay",
            "says something",
            id="a quoted claim that says nothing",
        ),
        pytest.param(
            _with("2", "shared", "age", "value"),
            "shared.age.value",
            "a number, or a range",
            id="a value in quotes",
        ),
        pytest.param(
            _with(["young", "middle", "old", "ancient"], "factors", "age", "levels"),
            "factors.age.levels",
            "no sample is at the level ancient",
            id="a level no sample is at",
        ),
        pytest.param(
            _without("samples", "GSM3", "age", "level"),
            "samples.GSM3.age.level",
            "the shared claim this one replaces names a level",
            id="a row that replaces a shared level and names none",
        ),
        pytest.param(_a_key_twice, "study", "written twice", id="a key written twice"),
        pytest.param(
            _with("ancient", "samples", "GSM4", "age", "level"),
            "samples.GSM4.age.level",
            "ancient is not a level of the factor age",
            id="a level the factor does not have",
        ),
        pytest.param(
            _with("liver", "shared", "tissue", "level"),
            "shared.tissue.level",
            "tissue is not a factor",
            id="a level on a label the study did not vary",
        ),
        pytest.param(
            _with("newborn", "factors", "age", "baseline"),
            "factors.age.baseline",
            "newborn is not one of the factor's levels",
            id="a baseline that is not a level",
        ),
        pytest.param(
            _with(["young", "middle", "old", "old"], "factors", "age", "levels"),
            "factors.age.levels",
            "named twice",
            id="a level named twice",
        ),
        pytest.param(
            _with([2, 12, 22], "factors", "age", "levels"),
            "factors.age.levels[0]",
            ITS_TYPE,
            id="a level name that is a number",
        ),
        pytest.param(
            _with(
                {"levels": ["a"], "baseline": "a", "ordered": False, "quoted": [1], "p": 1},
                "factors",
                "batch",
            ),
            "factors.batch",
            "no sample has this label",
            id="a factor on a label no sample has",
        ),
        pytest.param(
            _a_factor_one_row_writes,
            "samples.GSM2.batch",
            "missing",
            id="a factor on a label some samples lack",
        ),
        pytest.param(
            _with({"text": "F", "term": "F", "quoted": [1], "p": 0.9}, "shared", "sex"),
            "shared.sex.term",
            "one of female, male, hermaphrodite or mixed",
            id="a sex term that is not one of the four words",
        ),
        pytest.param(
            _with(quoted("nuclear RNA"), "shared", "rna_type"),
            "shared.rna_type.term",
            "missing",
            id="a kind of RNA in the source's words alone",
        ),
        pytest.param(
            _with(
                {"term": ["genotype", "hashtag"], "quoted": [1], "p": 1}, "shared", "sample_mark"
            ),
            "shared.sample_mark.term",
            "one of second_library, cell_barcode, genotype or sample_barcode",
            id="a second mark that is not one of the four words",
        ),
        pytest.param(
            _marked("GSM1"),
            "samples.GSM1.sample_mark.library",
            "missing",
            id="tags in another library that the claim does not name",
        ),
        pytest.param(
            _marked("GSM1", term="genotype", library=None),
            "samples.GSM1.sample_mark.library",
            "only a second_library claim",
            id="a library named beside another mark",
        ),
        pytest.param(
            _marked("GSM1", library="GSM99"),
            "samples.GSM1.sample_mark.library",
            "GSM99 is not a sample of this reading",
            id="a tag library that the study does not have",
        ),
        pytest.param(
            _marked("GSM1", library="GSM3"),
            "samples.GSM1.sample_mark.library",
            "the rna_type of GSM3 is not tags",
            id="a tag library that holds something else",
        ),
        pytest.param(
            _marked("shared", library="GSM2"),
            "shared.sample_mark.library",
            "GSM2 itself",
            id="a shared claim that stands for the tag library too",
        ),
        pytest.param(
            _with({"term": "together", "quoted": [1], "p": 1}, "shared", "parental_copies"),
            "shared.parental_copies.term",
            "a parental_copies term is apart",
            id="another word on a label that has one",
        ),
        pytest.param(
            _with(
                quoted("human and liver", term=["NCBITaxon:9606", "UBERON:0002107"]),
                "shared",
                "other_species",
            ),
            "shared.other_species.term",
            "comes from ncbitaxon",
            id="a second species that is no species",
        ),
        pytest.param(
            _with("WBbt:0005772", "shared", "tissue", "term"),
            "shared.tissue.term",
            "comes from uberon",
            id="a term from another species' vocabulary",
        ),
        pytest.param(
            _with(3, "shared", "tissue", "value"),
            "shared.tissue.value",
            "tissue takes no number",
            id="a number on a label that takes none",
        ),
    ],
)
def test_a_broken_reading_is_rejected_with_the_field_and_the_reason(
    tmp_path: Path, change: Any, field: str, reason: str
) -> None:
    """A reading that breaks the written format exits as a refusal, and each problem names where it
    is and why."""
    reading = copy.deepcopy(READING)
    broken = change(reading) or reading

    code, said = _check(tmp_path, broken, "check-reading")

    assert (code, said["valid"]) == (3, False)
    assert any(p["field"] == field and reason in p["reason"] for p in said["problems"]), said


def test_a_broken_reading_has_no_relations(tmp_path: Path) -> None:
    """The relations of a broken reading are refused for the problems that its check names, and none
    is printed."""
    broken = {**READING, "format": 2}

    code, said = _check(tmp_path, broken, "check-reading")

    assert (code, said["valid"]) == (3, False)
    assert _check(tmp_path, broken, "relations") == (3, said)


def test_the_relations_of_a_reading_are_worked_out_from_its_claims(tmp_path: Path) -> None:
    """All five kinds from one reading, in the file's order: the replicate pair, each contrast
    against a baseline with the other factor held, the runs along the ordered factor, the
    libraries that share material, and each pull-down's control.

    A control library is one whose control type is said. So the pull-down whose control type is
    unknown is a signal and no control, and it is no replicate of the two whose control type is
    na. The input run and the IgG library never share a series. An assay goes by the standard name
    of its technology.
    """
    code, said = _check(tmp_path, READING, "relations")

    chip = {"assay": "ChIP-seq", "rna_type": None, "target": "H3K4me3"}
    assert (code, said["valid"]) == (0, True)
    assert said["relations"] == {
        "replicates": [
            {
                **chip,
                "control_type": None,
                "levels": {"age": "young", "genotype": "wt"},
                "samples": ["GSM1", "GSM2"],
            }
        ],
        "contrasts": [
            {
                "factor": "age",
                "baseline": "young",
                "levels": ["young", "middle"],
                "samples": {"young": ["GSM1", "GSM2"], "middle": ["GSM3"]},
                **chip,
                "fixed": {"genotype": "wt"},
            },
            {
                "factor": "age",
                "baseline": "young",
                "levels": ["young", "old"],
                "samples": {"young": ["GSM1", "GSM2"], "old": ["GSM4"]},
                **chip,
                "fixed": {"genotype": "wt"},
            },
            {
                "factor": "genotype",
                "baseline": "wt",
                "levels": ["wt", "ko"],
                "samples": {"wt": ["GSM1", "GSM2"], "ko": ["GSM6"]},
                **chip,
                "fixed": {"age": "young"},
            },
        ],
        "series": [
            {
                "factor": "age",
                **chip,
                "control_type": None,
                "fixed": {"genotype": "wt"},
                "steps": [
                    {"level": "young", "samples": ["GSM1", "GSM2"]},
                    {"level": "middle", "samples": ["GSM3"]},
                    {"level": "old", "samples": ["GSM4"]},
                ],
            },
            {
                "factor": "age",
                "assay": "ChIP-seq",
                "rna_type": None,
                "target": None,
                "control_type": "input",
                "fixed": {"genotype": "wt"},
                "steps": [
                    {"level": "young", "samples": ["GSM5"]},
                    {"level": "middle", "samples": ["GSM8"]},
                ],
            },
        ],
        "shared_biosample": [
            {"biosample": "B1", "samples": ["GSM1", "GSM5", "GSM7"]},
            {"biosample": "B3", "samples": ["GSM3", "GSM8"]},
            {"biosample": "B4", "samples": ["GSM4", "GSM9"]},
        ],
        "signal_to_control": [
            {"biosample": "B1", "signal": "GSM1", "control": "GSM5"},
            {"biosample": "B1", "signal": "GSM7", "control": "GSM5"},
            {"biosample": "B3", "signal": "GSM3", "control": "GSM8"},
            {"biosample": "B4", "signal": "GSM4", "control": "GSM9"},
        ],
    }


def test_samples_are_compared_only_within_one_technology_and_one_kind_of_rna(
    tmp_path: Path,
) -> None:
    """Two versions of one technology are one assay, so 10x 3' v2 and v3 stay replicates. Samples
    whose ``rna_type`` differs are no replicates, and no contrast sets them side by side. The word
    decides that, whatever the source calls it, but ``other`` covers many kinds of RNA, and there
    only the text says which one it is."""
    libraries = [
        ("GSM1", "10x 3' v2", {"term": "whole_cell"}, "wt"),
        ("GSM2", "10x 3' v3", {"term": "whole_cell"}, "wt"),
        ("GSM3", "10x 3' v3", {"term": "nuclear"}, "wt"),
        ("GSM4", "10x 3' v3", {"term": "nuclear"}, "ko"),
        ("GSM5", "RNA-Seq", {"term": "ribosome_bound", "text": "EGFP-L10a pulldown"}, "wt"),
        ("GSM6", "RNA-Seq", {"term": "ribosome_bound", "text": "TRAP"}, "wt"),
        ("GSM7", "RNA-Seq", {"term": "other", "text": "small RNA"}, "wt"),
        ("GSM8", "RNA-Seq", {"term": "other", "text": "chromatin-associated RNA"}, "wt"),
    ]
    reading = copy.deepcopy(READING)
    reading["samples"] = {
        gsm: material(
            f"B{gsm}",
            assay=quoted(assay),
            rna_type={**rna, "quoted": [1], "p": 0.9},
            genotype=quoted(genotype, level=genotype),
        )
        for gsm, assay, rna, genotype in libraries
    }
    reading["factors"]["age"]["levels"] = ["young"]

    code, said = _check(tmp_path, reading, "relations")

    assert (code, said["problems"]) == (0, [])
    found = said["relations"]
    assert [(r["assay"], r["rna_type"], r["samples"]) for r in found["replicates"]] == [
        ("10x Chromium 3' gene expression", "whole_cell", ["GSM1", "GSM2"]),
        ("RNA-seq", "ribosome_bound", ["GSM5", "GSM6"]),
    ]
    assert [(c["rna_type"], c["samples"]) for c in found["contrasts"]] == [
        ("nuclear", {"wt": ["GSM3"], "ko": ["GSM4"]})
    ]


def test_a_study_that_varies_the_kind_of_rna_contrasts_its_levels(tmp_path: Path) -> None:
    """The two sides of a contrast have the same ``rna_type``, except along ``rna_type`` itself. A
    study that compares cells with nuclei would otherwise have no contrast, also when its sources
    name nothing more exact than scRNA-seq and snRNA-seq."""
    reading = copy.deepcopy(READING)
    reading["samples"]["GSM1"]["assay"] = quoted("scRNA-seq")
    reading["samples"]["GSM2"]["assay"] = quoted("snRNA-seq")
    levels = {"levels": ["cells", "nuclei"], "baseline": "cells"}
    reading["factors"]["rna_type"] = {**reading["factors"]["genotype"], **levels}
    cells = {"term": "whole_cell", "level": "cells", "quoted": [1], "p": 0.9}
    reading["shared"]["rna_type"] = cells
    reading["samples"]["GSM2"]["rna_type"] = {**cells, "term": "nuclear", "level": "nuclei"}

    _, said = _check(tmp_path, reading, "relations")

    by_rna = [c for c in said["relations"]["contrasts"] if c["factor"] == "rna_type"]
    assert [(c["rna_type"], c["samples"]) for c in by_rna] == [
        (None, {"cells": ["GSM1"], "nuclei": ["GSM2"]})
    ]


def test_a_factor_with_no_baseline_contrasts_each_pair_of_its_levels_once(tmp_path: Path) -> None:
    """A study that compares its levels with each other names no reference level, so no side of a
    contrast is the baseline and every pair is one contrast, in the order the levels are written."""
    reading = copy.deepcopy(READING)
    reading["factors"]["age"]["baseline"] = None

    _, said = _check(tmp_path, reading, "relations")

    by_age = [c for c in said["relations"]["contrasts"] if c["factor"] == "age"]
    assert [(c["baseline"], c["levels"]) for c in by_age] == [
        (None, ["young", "middle"]),
        (None, ["young", "old"]),
        (None, ["middle", "old"]),
    ]


@pytest.mark.parametrize(
    "verb",
    [
        pytest.param(["study", "check-reading", "GSE1/reading.yaml"], id="study check-reading"),
        pytest.param(["standard-set", "list", "--dir", "."], id="standard-set list"),
    ],
)
def test_a_reading_check_without_liulab_data_refuses_to_run_and_names_the_remedy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, verb: list[str]
) -> None:
    """liulab-data holds each vocabulary's id prefixes, and an installed copy of seqforge can lack
    it. The check then cannot judge an id: it refuses the run as a setup it cannot use, and names
    the remedy, rather than reject a file that is valid. Listing a set whose study holds a reading
    runs the same check, and refuses the same way."""
    monkeypatch.setitem(sys.modules, "labdata.ontology.vocabularies", None)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "GSE1").mkdir()
    (tmp_path / "pick.yaml").write_text(yaml.safe_dump({"studies": [{"id": "GSE1"}]}))
    for name, content in (("bounds.yaml", VALID), ("reading.yaml", READING)):
        (tmp_path / "GSE1" / name).write_text(yaml.safe_dump(content, sort_keys=False))

    result = runner.invoke(app, verb)

    assert result.exit_code == 2
    assert "liulab-runtime" in result.output


@pytest.mark.parametrize("verb", [("study", "check-reading"), ("verdicts", "validate")])
def test_a_file_that_is_not_text_cannot_be_read(verb: tuple[str, str], tmp_path: Path) -> None:
    """Bytes that are not UTF-8 are no file of any format: the command says it cannot read the
    file and exits as it does for a missing one, where a rejection would name a field."""
    path = tmp_path / "file.yaml"
    path.write_bytes(b"format: 1\nstudy: \xff\xfe\n")

    result = runner.invoke(app, [*verb, str(path)])

    assert result.exit_code == 2
    assert "cannot read" in result.output
