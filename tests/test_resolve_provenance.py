"""Tests for ``resolve/provenance.py`` — the wrong-PDF guard (#51).

Split out of test_resolve_records.py (#113): the provenance gate is a different module from the metadata
resolver and had no mirror file of its own. The gate decides whether a staged document describes THIS
dataset at all — the natural neighbour of the resolver it guards, but a distinct rung-1 target.

The gate is a pure function over span-verified assertions + the deterministic records + the observed
winner, so most of it is tested here directly, without a workspace. A dataset-level mismatch surfaces
an open Conflict (a human decides); the strongest case — nothing matches AND the assay contradicts the
reads — refuses with a Blocker. The final test drives the whole `_fill_manifest_pipeline`, proving the
gate's wiring (records -> gate -> validate) end to end.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import write_fastq_gz
from seqforge import kb
from seqforge.cli.manifest import _dataset_document_texts, _fill_manifest_pipeline
from seqforge.io import archive
from seqforge.kb.loader import load_all_specs
from seqforge.models.assertion import Assertion, ExtractorProvenance, SourceSpan
from seqforge.models.records import (
    ArchiveRecord,
    ArchiveRecordSet,
    FreeText,
    RecordAttribute,
    SubmittedFile,
)
from seqforge.resolve.provenance import check_provenance
from seqforge.resolve.records import DocumentSubject

_SPECS = load_all_specs()
_EXTRACTOR = ExtractorProvenance(model_id="test", prompt_version="1")
_PAPER = "d" * 64  # the staged dataset-scoped document's sha256
_ARCHIVE_FIXTURES = Path(__file__).parent / "fixtures" / "archive"


def _assert(field: str, value: str, *, doc: str = _PAPER) -> Assertion:
    return Assertion(
        id=f"a-{field}-{value}",
        field=field,
        value=value,
        span=SourceSpan(doc_sha256=doc, quote=value),
        span_verified=True,
        entailment_ok=True,
        llm_confidence=0.9,
        extractor=_EXTRACTOR,
    )


def _records(*, taxid: str = "6239", query: str = "PRJNA111111") -> ArchiveRecordSet:
    sample = ArchiveRecord(
        level="sample",
        accession="SRS1",
        parent=query,
        attributes=[RecordAttribute(name="taxonomy_id", value=taxid)],
        free_text=[FreeText(label="sample_alias", text="the-worm-atlas")],
    )
    project = ArchiveRecord(level="project", accession=query)
    return ArchiveRecordSet(source="test", query=query, records=[project, sample])


_DATASET_SUBJECT = [DocumentSubject(doc_sha256=_PAPER, scope="dataset")]


def test_a_matching_paper_raises_nothing() -> None:
    # Right organism, and the paper names our own project accession.
    conflicts, blockers = check_provenance(
        assertions=[_assert("experiment.organism", "Caenorhabditis elegans")],
        subjects=_DATASET_SUBJECT,
        records=_records(),
        winning_techs={"10x-3p-gex-v3"},
        specs=_SPECS,
        document_texts={_PAPER: "We deposited the data under PRJNA111111. Reads are 10x 3' v3."},
    )
    assert conflicts == []
    assert blockers == []


@pytest.mark.parametrize("foreign", ["GSE999999", "gse999999"])
def test_the_wrong_pdf_same_organism_same_assay_surfaces_an_open_conflict(foreign: str) -> None:
    # D2: a daf-2 paper staged over a whole-body (N2) worm dataset. Same organism, same 10x assay, but
    # the paper names a foreign study accession -> a human should look.
    conflicts, blockers = check_provenance(
        assertions=[
            _assert("experiment.organism", "Caenorhabditis elegans"),
            _assert("library.chemistry", "10x-3p-gex-v3"),  # agrees with the bytes
        ],
        subjects=_DATASET_SUBJECT,
        records=_records(),
        winning_techs={"10x-3p-gex-v3"},
        specs=_SPECS,
        document_texts={_PAPER: f"This snRNA-seq study of daf-2 mutants is archived as {foreign}."},
    )
    assert blockers == []
    assert len(conflicts) == 1
    c = conflicts[0]
    assert c.status == "open"
    assert c.field == "document.provenance"
    assert c.kind == "other"
    assert c.decidable_by == ["user"]


def test_the_strongest_case_no_signal_matches_and_assay_contradicts_blocks() -> None:
    # A wholly different study: wrong organism, foreign accession, AND the paper describes bulk
    # RNA-seq while the reads are 10x single-cell. That is not a nuance; refuse.
    conflicts, blockers = check_provenance(
        assertions=[
            _assert("experiment.organism", "Homo sapiens"),
            _assert("library.chemistry", "bulk-rnaseq"),
        ],
        subjects=_DATASET_SUBJECT,
        records=_records(taxid="6239"),
        winning_techs={"10x-3p-gex-v3"},
        specs=_SPECS,
        document_texts={
            _PAPER: "A human bulk RNA-seq study, deposited as GSE999999 / PRJNA999999."
        },
    )
    assert conflicts == []
    assert len(blockers) == 1
    b = blockers[0]
    assert b.code.value == "PROVENANCE_MISMATCH"
    assert b.subject.kind == "dataset"


def test_a_paper_that_cites_related_work_is_not_a_mismatch() -> None:
    # The paper names our accession AND a foreign one it cites; the organism matches. No mismatch.
    conflicts, blockers = check_provenance(
        assertions=[_assert("experiment.organism", "Caenorhabditis elegans")],
        subjects=_DATASET_SUBJECT,
        records=_records(),
        winning_techs={"10x-3p-gex-v3"},
        specs=_SPECS,
        document_texts={
            _PAPER: "Our data (PRJNA111111) extends the earlier atlas GSE888888 of Smith et al."
        },
    )
    assert conflicts == []
    assert blockers == []


def test_a_paper_naming_the_geo_series_matches_records_fetched_by_bioproject() -> None:
    """The archive's own GEO cross-reference counts as the dataset's accession.

    The packages are a real `efetch db=sra` reply for GSE207085 / PRJNA853582.
    """
    packages = archive.parse_sra_package_set((_ARCHIVE_FIXTURES / "SRP383998.sra.xml").read_text())
    records = ArchiveRecordSet(source="test", query="PRJNA853582", records=packages)

    conflicts, blockers = check_provenance(
        assertions=[],
        subjects=_DATASET_SUBJECT,
        records=records,
        winning_techs=set(),
        specs=_SPECS,
        document_texts={_PAPER: "The data are deposited in GEO under accession GSE207085."},
    )

    assert conflicts == []
    assert blockers == []


_NAMES_US = "The data are deposited in GEO under GSE200001."


@pytest.mark.parametrize(
    ("query", "record", "text"),
    [
        pytest.param("GSE200001, GSE200002", {}, _NAMES_US, id="first-of-the-query"),
        pytest.param("GSE200002, GSE200001", {}, _NAMES_US, id="last-of-the-query"),
        pytest.param("gse200001", {}, _NAMES_US, id="lowercase-query"),
        pytest.param(
            "my-plate", {"accession": "gse200001"}, _NAMES_US, id="lowercase-hand-written-id"
        ),
        # GEO and most depositors follow the accession in a file name with an underscore.
        pytest.param(
            "my-plate",
            {"submitted_files": [SubmittedFile(filename="GSE200001_R1.fastq.gz")]},
            _NAMES_US,
            id="file-name-with-an-underscore",
        ),
        pytest.param(
            "GSE200001", {}, "Our data are gse200001; compare GSE888888.", id="lowercase-document"
        ),
    ],
)
def test_the_datasets_own_accession_matches_however_it_is_written(
    query: str, record: dict[str, Any], text: str
) -> None:
    """The gate knows the dataset's accession in any spelling, on either side of the comparison.

    A query names each accession a merged record set came from, and no record need repeat one: a
    SuperSeries' runs carry an SRA study that names only the SubSeries.
    """
    project = ArchiveRecord(**{"level": "project", "accession": "PRJNA111111", **record})

    conflicts, blockers = check_provenance(
        assertions=[],
        subjects=_DATASET_SUBJECT,
        records=ArchiveRecordSet(source="test", query=query, records=[project]),
        winning_techs=set(),
        specs=_SPECS,
        document_texts={_PAPER: text},
    )

    assert conflicts == []
    assert blockers == []


def test_no_records_means_nothing_to_contradict() -> None:
    conflicts, blockers = check_provenance(
        assertions=[_assert("experiment.organism", "Homo sapiens")],
        subjects=_DATASET_SUBJECT,
        records=None,
        winning_techs={"10x-3p-gex-v3"},
        specs=_SPECS,
        document_texts={_PAPER: "A human study, GSE999999."},
    )
    assert conflicts == []
    assert blockers == []


def test_a_record_rendered_document_is_never_a_wrong_pdf_risk() -> None:
    # A record-rendered document is self-consistent with the records by construction, so even a
    # "foreign" accession and a contradicting assay in its text are not checked.
    conflicts, blockers = check_provenance(
        assertions=[_assert("library.chemistry", "bulk-rnaseq", doc="e" * 64)],
        subjects=[DocumentSubject(doc_sha256="e" * 64, scope="experiment")],
        records=_records(),
        winning_techs={"10x-3p-gex-v3"},
        specs=_SPECS,
        document_texts={"e" * 64: "GSE999999"},
    )
    assert conflicts == []
    assert blockers == []


def test_dataset_document_texts_reads_only_dataset_scoped_docs_by_hash_suffix(
    tmp_path: Path,
) -> None:
    from seqforge.workspace import documents_dir

    docdir = documents_dir(tmp_path)
    docdir.mkdir(parents=True)
    (docdir / f"ghaddar-paper-{_PAPER[:12]}.txt").write_text("the paper body")
    other = "f" * 64
    (docdir / f"sample-SRS1-{other[:12]}.txt").write_text("a record-rendered doc")

    subjects = [
        DocumentSubject(doc_sha256=_PAPER, scope="dataset"),
        DocumentSubject(doc_sha256=other, scope="sample"),
    ]
    texts = _dataset_document_texts(tmp_path, subjects)
    assert texts == {_PAPER: "the paper body"}  # the sample-scoped doc is not returned


def test_a_quiet_paper_naming_no_accession_and_no_conflicting_claim_is_fine() -> None:
    # Organism matches, no accession printed -> no signal mismatches -> nothing.
    conflicts, blockers = check_provenance(
        assertions=[_assert("experiment.organism", "Caenorhabditis elegans")],
        subjects=_DATASET_SUBJECT,
        records=_records(),
        winning_techs={"10x-3p-gex-v3"},
        specs=_SPECS,
        document_texts={_PAPER: "A study of the worm nervous system. No accessions here."},
    )
    assert conflicts == []
    assert blockers == []


def test_a_wrong_pdf_over_real_bytes_makes_the_whole_pipeline_refuse(tmp_path: Path) -> None:
    """End-to-end: one dataset's FASTQs + another study's paper -> the fill pipeline stops at exit 4.

    This drives the SHIPPING path (`_fill_manifest_pipeline`: probe -> resolve -> metadata -> the
    provenance gate -> validate), so it proves the wiring the unit tests above cannot: the persisted
    document is read from the workspace by its hash, the gate's Conflict rides into `validate`, and
    `questions.md` is written for the Stop hook. Everything lives under pytest's tmp dir.

    The bytes are a clean bulk-rnaseq library (geometry-only, no onlist, so it resolves against the
    real registry with no whitelist step). The staged "paper" describes a *different* study — human,
    a foreign accession — with no chemistry claim, so it does not trip the byte cross-family
    conflict first; the provenance gate is what catches it.
    """
    from seqforge.workspace import documents_dir, state_dir

    spec = kb.load_spec("bulk-rnaseq")
    # n=600 clears `RECURRENCE_MIN_TESTED`, the reads the bulk guard's scan needs to score a window;
    # fewer would stop the compile at resolve instead. Past that floor the read count changes
    # nothing: a larger one returns the identical code=4 and the identical single
    # `document.provenance` conflict (#111).
    reads = kb.generate_reads(spec, n=600, seed=0)
    fastqs = []
    for rid, seqs in reads.items():
        p = tmp_path / f"SRRfake_{rid}.fastq.gz"
        write_fastq_gz(p, seqs)
        fastqs.append(p)

    # The dataset's own records: worm, PRJNA111111 — nothing the wrong paper names.
    records = _records()

    # The wrong PDF, persisted where `harvest extract` would have put it (<stem>-<sha12>.txt).
    docdir = documents_dir(tmp_path)
    docdir.mkdir(parents=True, exist_ok=True)
    (docdir / f"wrong-paper-{_PAPER[:12]}.txt").write_text(
        "A Homo sapiens HeLa study of bulk expression, archived as GSE999999 / PRJNA999999."
    )

    # The assertions `harvest extract` would have written from that paper (dataset-scoped).
    assertions_path = tmp_path / "assertions.json"
    assertions_path.write_text(
        json.dumps(
            {
                "assertions": [
                    _assert("experiment.organism", "Homo sapiens").model_dump(mode="json"),
                ],
                "document_subjects": [{"doc_sha256": _PAPER, "scope": "dataset", "subject": None}],
            }
        )
    )

    out = _fill_manifest_pipeline(
        files=fastqs,
        organism=None,
        records=records,
        assertions=assertions_path,
        offline=True,
        workspace=tmp_path,
        cpus=1,
    )

    assert out.code == 4, out.payload  # an open provenance conflict -> NEEDS_HUMAN
    report = out.payload["report"] if isinstance(out.payload, dict) else {}
    assert isinstance(report, dict), f"the refusal carried no report object: {report!r}"
    conflicts = report.get("conflicts", [])
    assert isinstance(conflicts, list), f"`conflicts` is not a list: {conflicts!r}"
    fields = [c["field"] for c in conflicts]
    assert "document.provenance" in fields
    # the conflict is surfaced for the Stop hook, not just returned
    assert (state_dir(tmp_path) / "questions.md").exists()
