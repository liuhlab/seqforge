"""Tests for ``seqforge.manifest`` — filling, validating and hashing the two artifacts.

The immutable dataset (relative URIs, byte-derived roles, a content hash that must not move across a
processing sweep) and the plural recipe (the precedence ladder policy -> instruction -> flag). Shared
build helpers (``built_v3``, ``_build``, ``_manifest_from``, ``_processing`` …) live in
``tests/conftest.py``.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from conftest import (
    Built,
    SynthDataset,
    _build,
    _manifest_from,
    _processing,
    _taxid,
    one_run_each,
    plate_of,
    registry_for,
    solo_block,
    write_fastq_gz,
)
from seqforge import __version__, kb
from seqforge.cli import app
from seqforge.compose import ComposeError, plan
from seqforge.io import OnlistRegistry
from seqforge.manifest import (
    ExperimentInputs,
    FillError,
    Instruction,
    dataset_content_hash,
    exit_code_for_report,
    fill_manifest,
    manifest_text,
    processing_content_hash,
    run_id,
    validate_manifest,
    validate_processing,
)
from seqforge.manifest.hash import spec_content_hash
from seqforge.models.assertion import Assertion, ExtractorProvenance, SourceSpan
from seqforge.models.blocker import Blocker, BlockerCode, BlockerSubject
from seqforge.models.dataset import (
    INDEX_ROLE,
    MANIFEST_FORMAT,
    ArchiveProject,
    DatasetManifest,
    SampleGroup,
)
from seqforge.models.resolve import ResolveResult
from seqforge.workflows import WORKFLOW_VERSION

runner = CliRunner()


def test_a_manifest_uri_keeps_the_path_relative_to_the_dataset_root(tmp_path: Path) -> None:
    """A URI is RELATIVE, not FLAT — the manifest forbids an absolute path, not structure.

    Found by running the pilot dataset, which `fasterq-dump` had written one directory per accession.
    Bare basenames made `compose --fastq-dir <root>` resolve to a path that does not exist, inside a
    units.tsv that looks entirely reasonable. Two runs in sibling directories, which is the shape
    that has structure to lose; a dataset whose files all sit in ONE directory has that directory as
    its root, so its URIs are basenames and always were — the same rule, not an exception.
    """
    spec = kb.load_spec("10x-3p-gex-v3")
    reg = registry_for(spec)
    paths = []
    for run, seed in (("SRX999", 0), ("SRX998", 1)):
        reads = kb.generate_reads(spec, n=600, seed=seed)
        for k in ("R1", "R2"):
            p = tmp_path / run / f"{run}_{k}.fastq.gz"
            p.parent.mkdir(parents=True, exist_ok=True)
            write_fastq_gz(p, reads[k])
            paths.append(p)

    manifest = _manifest_from(paths, "10x-3p-gex-v3", reg)
    uris = sorted(f.uri for f in manifest.library.files)
    assert uris == [
        "SRX998/SRX998_R1.fastq.gz",
        "SRX998/SRX998_R2.fastq.gz",
        "SRX999/SRX999_R1.fastq.gz",
        "SRX999/SRX999_R2.fastq.gz",
    ], f"the subdirectory was dropped: {uris}"
    # ...and the whole point: joined to the root, each URI is the file that was actually probed.
    for f in manifest.library.files:
        assert (tmp_path / f.uri).is_file()


def test_two_runs_with_the_same_basename_do_not_collapse_to_one_uri(tmp_path: Path) -> None:
    """The silent half of the same bug, and why this is a correctness fix and not ergonomics.

    A basename is not unique across a dataset. Two runs each carrying `reads_1.fastq.gz` in their own
    directory produce the same URI — and `compose._units` looks files up BY URI, so one run's reads
    quietly become the other's: matrices that are plausible and wrong, with no symptom.
    """
    spec = kb.load_spec("10x-3p-gex-v3")
    reg = registry_for(spec)
    paths = []
    for run, seed in (("runA", 0), ("runB", 1)):
        reads = kb.generate_reads(spec, n=600, seed=seed)
        for k in ("R1", "R2"):
            p = tmp_path / run / f"reads_{k}.fastq.gz"  # IDENTICAL basenames across the two runs
            p.parent.mkdir(parents=True, exist_ok=True)
            write_fastq_gz(p, reads[k])
            paths.append(p)

    manifest = _manifest_from(paths, "10x-3p-gex-v3", reg)
    uris = [f.uri for f in manifest.library.files]
    assert len(set(uris)) == len(paths) == 4, f"URIs collided across runs: {uris}"
    assert len({f.sha256 for f in manifest.library.files}) == 4


def test_fill_records_the_equivalence_class_and_byte_derived_roles(built_v3: Built) -> None:
    manifest, _ = built_v3
    # benign twins recorded together, basis observed
    assert manifest.library.chemistry.value == ["10x-3p-gex-v3", "10x-3p-gex-v3.1"]
    assert manifest.library.chemistry.basis == "observed"
    # One label per member of the class, and the twin keeps its OWN curie. `assay` used to be a
    # single EvidencedAssay, so v3.1's EFO:0022980 was silently dropped and the manifest read as if
    # `assay` and `chemistry` disagreed.
    assert [a.chemistry for a in manifest.library.assay] == ["10x-3p-gex-v3", "10x-3p-gex-v3.1"]
    assert [a.curie for a in manifest.library.assay] == ["EFO:0009922", "EFO:0022980"]
    roles = {f.basename: (f.read_id if f.read_id else None) for f in manifest.library.files}
    assert roles == {"s_R1.fastq.gz": "R1", "s_R2.fastq.gz": "R2"}
    # Never the probe's absolute local path. One directory IS the root, so a flat dataset's URIs are
    # bare basenames — the same relative-URI rule the nested fixture above proves, not an exception.
    assert sorted(f.uri for f in manifest.library.files) == ["s_R1.fastq.gz", "s_R2.fastq.gz"]


def test_the_dataset_manifest_carries_no_intent(built_v3: Built) -> None:
    """A dataset does not know how it will be processed, because it will be processed many ways."""
    manifest, _ = built_v3
    assert set(DatasetManifest.model_fields) == {"format", "library", "experiment", "provenance"}
    # ...and its provenance carries no workflow_version: the assay happened before we had an opinion
    # about which rules would one day run over it.
    assert "workflow_version" not in type(manifest.provenance).model_fields


def test_processing_carries_the_derived_intent(built_v3: Built) -> None:
    manifest, _ = built_v3
    p = _processing(manifest)
    assert p.processing.aligner.value == "starsolo"
    assert p.processing.environment.value == "align-rna"
    assert p.processing.genome.value.assembly == "sacCer3"
    # basis records WHO DECIDED; policy defaults are `inferred` + an evidence ref naming the rule,
    # which is why no `policy_default` basis is needed.
    assert p.processing.quantification.basis == "inferred"
    assert p.processing.quantification.evidence == ["policy:default-solo-features"]
    assert p.provenance.workflow_version == WORKFLOW_VERSION


def test_fill_uses_observed_geometry_not_just_declared(built_v3: Built) -> None:
    manifest, _ = built_v3
    reads = {r.read_id: r for r in manifest.library.read_layout.reads}
    assert (reads["R1"].min_len, reads["R1"].max_len) == (28, 28)  # fixed barcode read
    assert reads["R2"].min_len < reads["R2"].max_len  # open-ended cDNA is variable
    cb = next(e for e in reads["R1"].elements if e.role == "CB")
    assert (cb.start, cb.length) == (0, 16)


def test_manifest_file_order_is_deterministic_regardless_of_probe_order(tmp_path: Path) -> None:
    """`library.files` — and the dataset content hash over it — must not depend on the order probe
    returned observations. A forked pool assembles them in completion order, so `_build_files` sorts
    by content hash. GSE208154 hashed differently at --cpus 1 vs 4 before that.
    """
    spec = kb.load_spec("10x-3p-gex-v3")
    reg = registry_for(spec)
    reads = kb.generate_reads(spec, n=600, seed=0)
    paths = []
    for k in ("R1", "R2"):
        p = tmp_path / f"s_{k}.fastq.gz"
        write_fastq_gz(p, reads[k])
        paths.append(p)
    forward = _manifest_from(paths, "10x-3p-gex-v3", reg)
    reverse = _manifest_from(list(reversed(paths)), "10x-3p-gex-v3", reg)
    assert [f.sha256 for f in forward.library.files] == [f.sha256 for f in reverse.library.files]
    assert dataset_content_hash(forward) == dataset_content_hash(reverse)


def test_dataset_hash_is_invariant_across_a_processing_sweep(built_v3: Built) -> None:
    """THE test for the whole split: change the intent, and what the data IS must not move.

    Aligning one dataset three ways is three processing manifests against one unchanged dataset hash,
    never three forks of the truth. If this ever goes red, the split has leaked.
    """
    manifest, _ = built_v3
    before = manifest.provenance.dataset_hash
    sweep = [
        _processing(manifest, processing_id="default"),
        _processing(manifest, assembly="ce11", annotation="WS298", processing_id="worm"),
        _processing(manifest, processing_id="template", pin=False),
    ]
    assert len({p.provenance.processing_hash for p in sweep}) == 3, "three recipes, three hashes"
    assert manifest.provenance.dataset_hash == before == dataset_content_hash(manifest)
    assert manifest.provenance.kb_version == kb.KB_VERSION

    # The processing hash matches its provenance AND ignores it: mutating ONLY the provenance section
    # must not move the content hash, because provenance STORES the hash and is never hashed.
    p = sweep[0]
    assert processing_content_hash(p) == p.provenance.processing_hash
    mutated = p.model_copy(
        update={"provenance": p.provenance.model_copy(update={"processing_hash": "0" * 64})}
    )
    assert processing_content_hash(mutated) == processing_content_hash(p), (
        "the content hash must exclude provenance -- it is what provenance carries"
    )


def _spec_hash(manifest: DatasetManifest) -> str:
    """The knowledge-base component of a run id, computed the way compose computes it (#361).

    Held CONSTANT across both sweeps below, because a second recipe and a stripped read count are
    exactly the things that do not touch the chemistry. It used to be spelled
    `manifest.provenance.kb_version`, which worked only as an opaque distinct string: the parameter is
    a content hash of one spec now, and a CalVer stamp read back out of provenance would misdescribe
    it at the call site.
    """
    return spec_content_hash(kb.load_spec(manifest.library.chemistry.value[0]))


def test_run_id_differs_per_processing_manifest(built_v3: Built) -> None:
    """One dataset x N processing manifests = N runs.

    `provenance_id(manifest_hash, kb, workflow)` could not express this: with intent folded into the
    manifest hash, two recipes over one dataset produced an IDENTICAL id, and the composer's fixed
    output path meant the second silently overwrote the first.
    """
    manifest, _ = built_v3
    a = _processing(manifest, processing_id="gene")
    b = _processing(manifest, assembly="ce11", annotation="WS298", processing_id="worm")
    ids = [
        run_id(
            dataset_hash=manifest.provenance.dataset_hash,
            processing_hash=p.provenance.processing_hash,
            spec_hash=_spec_hash(manifest),
            workflow_version=p.provenance.workflow_version,
        )
        for p in (a, b)
    ]
    assert ids[0] != ids[1]


def test_provenance_counts_the_reads_of_every_file_in_the_inventory(built_v3: Built) -> None:
    """Every file, every manifest — the counts compose cannot otherwise have.

    No read count exists anywhere else a composer can reach, and the field is populated
    unconditionally: gating it on the loaded KB declaring a threshold would make two manifests of the
    same bytes differ by the date they were written. 600 exactly is a statement about the FIXTURE —
    at n=600 the probe head reaches EOF, so the estimate is an exact count rather than the
    bytes-per-read extrapolation a budget-exhausting file gets.
    """
    manifest, _ = built_v3
    counts = manifest.provenance.estimated_reads
    assert set(counts) == {f.sha256 for f in manifest.library.files}
    assert set(counts.values()) == {600}


def test_the_read_counts_move_neither_the_dataset_hash_nor_the_run_id(built_v3: Built) -> None:
    """The counts are budget-dependent, so this is what keeps `--max-reads` out of the identity.

    Two mutations, because they fail differently. STRIPPED proves the field is not folded in at all;
    DOUBLED proves it is the *values* that are excluded and not merely an empty dict serializing
    away. Asserted against the fixture's own recorded hash, not only across the pair, so every
    manifest that existed before the field did still hashes to what it hashed to.
    """
    manifest, _ = built_v3
    prov = manifest.provenance
    assert prov.estimated_reads, "the fixture carries no counts, so this proves nothing"

    # Stripped by dropping the KEY, not by blanking the value: the hash is the same whether the field
    # is there or not.
    stripped = DatasetManifest.model_validate(
        {
            **manifest.model_dump(mode="json"),
            "provenance": {
                k: v for k, v in prov.model_dump(mode="json").items() if k != "estimated_reads"
            },
        }
    )
    assert stripped.provenance.estimated_reads == {}
    doubled = manifest.model_copy(
        update={
            "provenance": prov.model_copy(
                update={"estimated_reads": {k: v * 2 for k, v in prov.estimated_reads.items()}}
            )
        }
    )
    assert (
        dataset_content_hash(manifest)
        == dataset_content_hash(stripped)
        == dataset_content_hash(doubled)
        == prov.dataset_hash
    )

    p = _processing(manifest)
    ids = {
        run_id(
            dataset_hash=m.provenance.dataset_hash,
            processing_hash=p.provenance.processing_hash,
            spec_hash=_spec_hash(m),
            workflow_version=p.provenance.workflow_version,
        )
        for m in (manifest, stripped, doubled)
    }
    assert len(ids) == 1, "the read counts reached run_id"


@pytest.mark.parametrize(
    ("counts", "expected"),
    [
        pytest.param({0: 600, 1: 600}, 600, id="healthy-mates-agree"),
        pytest.param({0: 599, 1: 600}, 599, id="the-minimum-never-the-sum"),
        pytest.param({}, None, id="measured-nothing-is-not-zero"),
        pytest.param({0: 600}, None, id="one-of-two-is-not-a-measured-run"),
    ],
)
def test_a_runs_read_count_is_the_minimum_and_silence_is_not_zero(
    built_v3: Built, counts: dict[int, int], expected: int | None
) -> None:
    """Not the sum: R1 and R2 are two views of the same fragments, so adding them doubles the depth.

    Healthy mates are equal by construction and an unequal pair was refused upstream as truncated, so
    the minimum is free rather than pessimistic. An unmeasured file gates as `None`, never as `0`: a
    gate reading silence as zero would drop every sample in a pre-field manifest at exit 0.
    """
    manifest, _ = built_v3
    shas = [f.sha256 for f in manifest.library.files]
    assert len(shas) == 2, "the fixture must be a pair or these rows mean nothing"
    prov = manifest.provenance.model_copy(
        update={"estimated_reads": {shas[i]: n for i, n in counts.items()}}
    )
    assert prov.reads_in_run(shas) == expected


def test_a_template_is_portable_but_a_bound_one_refuses_a_foreign_dataset(tmp_path: Path) -> None:
    """Both forms are legitimate and they are for different jobs.

    A template is how you drive a corpus — a mandatory pin would mean 10^4 near-identical files that
    nobody reads. A bound manifest is how you publish a run, and it must never auto-repin.
    """
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a, reg = _build(tmp_path / "a", "10x-3p-gex-v3", ("R1", "R2"))
    b, _ = _build(tmp_path / "b", "10x-3p-gex-v2", ("R1", "R2"))
    assert a.provenance.dataset_hash != b.provenance.dataset_hash

    template = _processing(a, pin=False)
    assert template.dataset is None
    plan(a, template, registry=reg)  # portable: composes against a dataset it was not built for

    bound = _processing(b)  # pinned to b...
    with pytest.raises(ComposeError, match="pinned to dataset"):
        plan(a, bound, registry=reg)  # ...so composing it against a is a refusal, not a repin

    report = validate_processing(bound, dataset=a)
    assert not report.ok
    assert [blk.code for blk in report.blockers] == ["DATASET_PIN_MISMATCH"]
    assert exit_code_for_report(report) == 3


@pytest.mark.parametrize(
    ("assembly", "annotation", "taxid", "cap", "codes"),
    [
        pytest.param("sacCer3", "ensembl", 559292, None, [], id="the-datasets-own-organism"),
        pytest.param(
            "ce11", "WS298", 6239, 50000, ["GENOME_ORGANISM_MISMATCH"], id="a-worm-genome"
        ),
        pytest.param(
            "BDGP6", "flybase_r6_69", 7227, None, ["GENOME_ORGANISM_MISMATCH"], id="a-fly-genome"
        ),
        pytest.param(
            "ce11_ecHT115", "WS298", None, 50000, [], id="a-chimera-is-more-than-one-organism"
        ),
        pytest.param(
            "no_such_assembly", "ensembl", None, None, [], id="the-table-does-not-list-it"
        ),
    ],
)
def test_validate_processing_blocks_a_genome_organism_mismatch(
    built_v3: Built,
    assembly: str,
    annotation: str,
    taxid: int | None,
    cap: int | None,
    codes: list[str],
) -> None:
    """A wrong-but-VALID assembly is the worst failure this system can produce: STAR aligns, exits 0,
    and emits a plausible matrix in the wrong coordinate space. Every other check catches something
    that would look broken; this one catches something that looks fine.

    Every row here is a recipe the POLICY wrote — the fixture is what `seqforge processing new
    --assembly <name>` produces — and never a hand-edited genome value. That is the whole point: the
    recorded taxid used to be copied off the dataset's own organism, so the two sides of the
    comparison were one value and the check could not fire on anything seqforge itself emitted. It
    fired only for a `processing.yaml` someone had edited by hand, which is not the failure it was
    written for. Proving it through `model_copy` is exactly what hid that for as long as it did.

    The two silent `None` rows are silent for two DIFFERENT reasons, and neither is an exemption: a
    chimera is more than one organism, so no single taxid is the answer, and an assembly the upstream
    table does not list is legal and simply unidentified. The check stays deliberately narrow rather
    than growing a refusal for either.

    **The intron cap rides these rows because it has the same source and the same author** — a fact
    about the assembly, off the same shipped table, written by the policy into the same recipe field
    so that it rides into `run_id` rather than being looked up while a pipeline runs. Sharing the
    rows is what makes the ONE case they disagree on legible instead of implicit: on the chimera the
    taxid is `None` and the cap is a number, because a taxid is an IDENTITY and a chimera is more
    than one organism, while a cap is a BOUND and a bound over a union is the maximum of its
    components' — here the worm's 50,000 against the bacterium's 1. The unlisted row is where they
    agree, and for the same reason: neither is knowable, and neither is guessed.
    """
    manifest, _ = built_v3  # organism = 559292 (yeast)
    p = _processing(manifest, assembly=assembly, annotation=annotation)
    assert p.processing.genome.value.ncbi_taxid == taxid, (
        "the taxid is the ASSEMBLY's, not the dataset's"
    )
    assert p.processing.genome.value.intron_length_cap == cap, (
        "the cap is the ASSEMBLY's, and a chimera's is the maximum over its Components"
    )

    report = validate_processing(p, dataset=manifest)
    assert report.ok == (not codes)
    assert [blk.code for blk in report.blockers] == codes
    assert exit_code_for_report(report) == (3 if codes else 0)
    # Both exits, because a species-vs-strain block is unanswerable if only the first is named.
    for blk in report.blockers:
        # every refusal is actionable
        assert blk.remedy
        assert "--organism" in blk.remedy


@pytest.mark.parametrize(
    ("organism", "codes"),
    [
        pytest.param(4932, [], id="the-species-that-records-name"),
        pytest.param(559292, [], id="the-strain-it-was-built-from"),
        pytest.param(10090, ["GENOME_ORGANISM_MISMATCH"], id="a-mouse-dataset"),
    ],
)
def test_saccer3_passes_for_the_species_the_support_list_names_it_for(
    built_v3: Built, organism: int, codes: list[str]
) -> None:
    """Records say *Saccharomyces cerevisiae* and `liulab-genome` gives sacCer3 the taxid of its
    strain. A person wrote the pair down in the support list, so it passes. The assembly being on
    the list is not enough: for a dataset of another species it still stops."""
    manifest, _ = built_v3
    experiment = manifest.experiment.model_copy(update={"organism": _taxid(organism)})
    dataset = manifest.model_copy(update={"experiment": experiment})

    recipe = _processing(manifest, assembly="sacCer3", annotation="ensembl")
    report = validate_processing(recipe, dataset=dataset)

    assert [blk.code for blk in report.blockers] == codes


def test_validate_catches_referential_integrity_break(built_v3: Built) -> None:
    manifest, _ = built_v3
    broken = manifest.model_copy(
        update={
            "experiment": manifest.experiment.model_copy(
                update={"samples": [SampleGroup(sample_id="s1", file_uris=["ghost.fastq.gz"])]}
            )
        }
    )
    report = validate_manifest(broken)
    assert not report.ok
    assert exit_code_for_report(report) == 3
    assert any("ghost.fastq.gz" in b.message for b in report.blockers)
    assert all(b.remedy for b in report.blockers)  # every refusal is actionable


def test_fill_refuses_over_a_blocker(tmp_path: Path) -> None:
    spec = kb.load_spec("10x-3p-gex-v3")
    blocked = ResolveResult(
        dataset_id="x",
        kb_version=kb.KB_VERSION,
        rung_reached=2,
        candidates=[],
        conflicts=[],
        questions=[],
        blockers=[
            Blocker(
                id="b",
                code=BlockerCode.TRUNCATED_GZIP,
                message="m",
                remedy="r",
                subject=BlockerSubject(kind="file", ref="f"),
            )
        ],
    )
    with pytest.raises(FillError):
        fill_manifest(
            result=blocked,
            spec=spec,
            observations=[],
            registry=OnlistRegistry(offline=True),
            experiment=ExperimentInputs(organism=_taxid(559292)),
            seqforge_version=__version__,
        )


def test_quantification_is_no_longer_decorative(built_v3: Built) -> None:
    """It used to be written to the manifest and then IGNORED by compose, which read the KB instead.

    Two sources of truth for one decision, unable to disagree only because one was never consulted.
    Change the manifest's intent, and the emitted config must follow it.
    """
    from seqforge.models.processing import SoloQuant

    manifest, reg = built_v3
    p = _processing(manifest)
    default = plan(manifest, p, registry=reg).config
    assert (
        solo_block(default)["soloFeatures"]
        == "Gene GeneFull GeneFull_ExonOverIntron GeneFull_Ex50pAS Velocyto"
    )
    assert default["primary_feature"] == "Gene"

    q = p.processing.quantification
    genefull = p.model_copy(
        update={
            "processing": p.processing.model_copy(
                update={
                    "quantification": q.model_copy(
                        update={"value": SoloQuant(features=["GeneFull", "Gene"])}
                    )
                }
            )
        }
    )
    config = plan(manifest, genefull, registry=reg).config
    assert solo_block(config)["soloFeatures"] == "GeneFull Gene"
    # ...and "which matrix is THE matrix" is emitted as a VALUE, not left as a positional convention:
    # STARsolo does not care about order, so the list order has no aligner-side referent.
    assert config["primary_feature"] == "GeneFull"


def test_bulk_never_gets_solo_features(synth_bulk_pe: SynthDataset) -> None:
    """Counting is MODULE-scoped: soloFeatures is meaningless to plain STAR, which is why
    Quantification is a discriminated union rather than a list."""
    manifest, reg = synth_bulk_pe.manifest, synth_bulk_pe.registry
    config = plan(manifest, _processing(manifest), registry=reg).config
    assert config["bulk"] == {"quantMode": "GeneCounts"}
    assert "solo" not in config
    assert "primary_feature" not in config  # bulk has no Solo.out/<Feature>/ split


def _ins(field: str, value: str) -> Instruction:
    return Instruction(field=field, value=value, basis="user_confirmed", evidence=["assert-x-0"])


# Spelled out rather than read off DEFAULT_SOLO_FEATURES: these rows are what pins the shipped five
# and their order, so deriving them from the constant would make every row pass by construction.
_FIVE = ["Gene", "GeneFull", "GeneFull_ExonOverIntron", "GeneFull_Ex50pAS", "Velocyto"]
_GENEFULL_FIRST = ["GeneFull", "Gene", "GeneFull_ExonOverIntron", "GeneFull_Ex50pAS", "Velocyto"]
_VELOCYTO_FIRST = ["Velocyto", "Gene", "GeneFull", "GeneFull_ExonOverIntron", "GeneFull_Ex50pAS"]
_QUANT = "processing.quantification"


@pytest.mark.parametrize(
    ("call", "features", "basis", "evidence", "warned"),
    [
        pytest.param({}, _FIVE, "inferred", ["policy:default-solo-features"], [], id="policy"),
        pytest.param(
            {"instructions": [_ins(_QUANT, "GeneFull")]},
            _GENEFULL_FIRST,
            "user_confirmed",
            ["assert-x-0"],
            [],
            id="prose-promotes-never-narrows",
        ),
        pytest.param(
            {"override": ("Gene", "GeneFull")},
            ["Gene", "GeneFull"],
            "user_confirmed",
            ["cli:--quantify"],
            ["FEATURES_NARROWED"],
            id="a-flag-replaces-exactly",
        ),
        pytest.param(
            {"instructions": [_ins(_QUANT, "Velocyto")], "override": ("Gene", "GeneFull")},
            ["Gene", "GeneFull"],
            "user_confirmed",
            ["cli:--quantify"],
            ["FEATURES_NARROWED"],
            id="a-flag-beats-an-instruction",
        ),
        pytest.param(
            {"prep_type": "single-nucleus"},
            _GENEFULL_FIRST,
            "inferred",
            ["policy:genefull-primary-for-single-nucleus"],
            [],
            id="nuclei-reorder-only",
        ),
        pytest.param(
            {"prep_type": "single-cell"},
            _FIVE,
            "inferred",
            ["policy:default-solo-features"],
            [],
            id="cells-take-no-reorder",
        ),
        pytest.param(
            {"override": ("Gene",), "prep_type": "single-nucleus"},
            ["Gene"],
            "user_confirmed",
            ["cli:--quantify"],
            ["FEATURES_NARROWED"],
            id="a-flag-beats-a-nuclei-prep",
        ),
        pytest.param(
            {"instructions": [_ins(_QUANT, "Velocyto")], "prep_type": "single-nucleus"},
            _VELOCYTO_FIRST,
            "user_confirmed",
            ["assert-x-0"],
            [],
            id="an-instruction-beats-a-nuclei-prep",
        ),
    ],
)
def test_the_counting_ladder_is_policy_then_prep_then_instruction_then_flag(
    call: dict[str, Any],
    features: list[str],
    basis: str,
    evidence: list[str],
    warned: list[str],
) -> None:
    """Only a flag narrows. Prose ("...aligned in GeneFull mode") and a verified nuclei prep PROMOTE
    to primary and drop nothing, which is why a model may source this at all: a hallucination can
    mislabel which matrix is `adata.X`, never destroy signal. Gene stays behind GeneFull so
    Velocyto's "requires Gene" holds by construction. Basis records who decided, and a policy default
    is `inferred` naming its rule — which is why no `policy_default` basis was ever needed.
    """
    from seqforge.manifest import resolve_features

    got, got_basis, got_evidence, warnings = resolve_features(**call)
    assert got == features
    assert got_basis == basis
    assert got_evidence == evidence
    assert [w.code for w in warnings] == warned
    # every narrowing cites the measured loss that justifies counting everything by default
    assert all("40.7%" in w.message for w in warnings)


_PREP = "library.prep_type"


def _assertion(
    field: str, value: str, *, doc: str = "0", aid: str = "assert-0", ok: bool = True
) -> Assertion:
    return Assertion(
        id=aid,
        field=field,
        value=value,
        span=SourceSpan(doc_sha256=doc * 64, quote=value),
        span_verified=ok,
        entailment_ok=ok,
        llm_confidence=0.9,
        extractor=ExtractorProvenance(model_id="m", prompt_version="p"),
    )


def test_prep_type_from_assertions_normalizes_the_biology_words() -> None:
    """The value steers which matrix is primary, so it matches WHOLE WORDS: a bare "nucle"/"cell"
    substring must not classify, and a phrase naming both or neither is `None` rather than a guess."""
    from seqforge.manifest import prep_type_from_assertions

    for phrase in ("single nuclei", "single-nucleus RNA-seq", "isolated nuclei", "snRNA-seq"):
        assert prep_type_from_assertions([_assertion(_PREP, phrase)]) == "single-nucleus", phrase
    for phrase in ("single-cell", "scRNA-seq", "whole cells", "single cell suspension"):
        assert prep_type_from_assertions([_assertion(_PREP, phrase)]) == "single-cell", phrase
    for none_phrase in (
        "total nucleic acid extraction",  # not "nuclei"
        "aligned with Cell Ranger",  # not "single-cell"
        "nucleotide",
        "single-nucleus and single-cell were compared",  # both -> None, never a guess
    ):
        assert prep_type_from_assertions([_assertion(_PREP, none_phrase)]) is None, none_phrase


def test_prep_type_from_assertions_ignores_unverified_and_refuses_a_disagreement() -> None:
    from seqforge.manifest import prep_type_from_assertions

    # an unverified claim never counts
    assert prep_type_from_assertions([_assertion(_PREP, "single nuclei", ok=False)]) is None
    # two verified claims that disagree -> None, never a guess between them
    disagree = [_assertion(_PREP, "single nuclei"), _assertion(_PREP, "single-cell")]
    assert prep_type_from_assertions(disagree) is None
    assert prep_type_from_assertions([]) is None  # nothing to say


def test_prep_type_read_off_harvests_artifact(tmp_path: Path) -> None:
    """The only path by which a paper's biology reaches `resolve_features`: both `processing new` and
    `run` read the prep out of `assertions.json` through here, so the reader is the seam, not the
    normalizer above. A pre-2026.7 bare list stays silent — the instruction read refuses that file by
    name, and one refusal is what the user should see.
    """
    from seqforge.manifest import prep_type_from_assertions_file

    path = tmp_path / "assertions.json"
    path.write_text(
        json.dumps(
            {
                "instruction_docs": [],
                "assertions": [_assertion(_PREP, "single nuclei").model_dump(mode="json")],
            }
        )
    )
    assert prep_type_from_assertions_file(path) == "single-nucleus"
    assert prep_type_from_assertions_file(None) is None, "no --assertions is not an error"

    legacy = tmp_path / "legacy.json"
    legacy.write_text(json.dumps([_assertion(_PREP, "single nuclei").model_dump(mode="json")]))
    assert prep_type_from_assertions_file(legacy) is None


def test_two_instructions_disagreeing_is_a_conflict() -> None:
    """Same precedence, no tiebreak: a disagreement is surfaced for intent exactly as for truth."""
    from seqforge.manifest import instructions_from_assertions

    field = "processing.genome.assembly"
    _, conflicts = instructions_from_assertions(
        [
            _assertion(field, v, doc="d", aid=f"assert-aa-{i}")
            for i, v in enumerate(("ce11", "hg38"))
        ],
        instruction_docs=frozenset({"d" * 64}),
    )
    assert len(conflicts) == 1
    assert conflicts[0].field == field
    assert conflicts[0].kind == "asserted_vs_asserted"
    assert conflicts[0].decidable_by == ["user"]  # the first real use of that vocabulary member
    assert {p.value for p in conflicts[0].positions} == {"ce11", "hg38"}


def test_an_instruction_from_a_reference_doc_never_becomes_an_instruction() -> None:
    from seqforge.manifest import instructions_from_assertions

    a = _assertion(_QUANT, "GeneFull", doc="e", aid="assert-bb-0")
    # not among the --instruction docs => dropped, not downgraded
    assert instructions_from_assertions([a], instruction_docs=frozenset()) == ([], [])
    ins, _ = instructions_from_assertions([a], instruction_docs=frozenset({"e" * 64}))
    assert [i.field for i in ins] == [_QUANT]


def test_every_genome_fact_but_the_assembly_is_derived_rather_than_instructable() -> None:
    """The recipe's genome reference is one field a user may state and the rest read off a table.

    `assembly` is the claim a paper actually makes ("aligned to ce11"), and it is the only one. The
    others are facts about that assembly, looked up once by the policy and written down: the
    annotation is a liulab-genome REGISTRY name, a vocabulary no paper writes in, and the taxid and
    the intron cap come off the shipped table beside it. Asking a model for any of them would only
    invite a guess at a value that is already known, and an instructed one would let a document
    override what the table says about a reference it did not choose.

    So the closed instructable surface is unchanged **by construction** rather than by anyone
    remembering: the claim here is derived from the model, and a genome fact added tomorrow is
    covered the day its field lands rather than the day someone adds a row. What goes red is a
    widening — a new dotted key on the whitelist, which is a decision and belongs in a record, not a
    line in a dict.
    """
    from seqforge.manifest import INSTRUCTABLE_FIELDS
    from seqforge.models.processing import GenomeRef

    derived = {f"processing.genome.{name}" for name in GenomeRef.model_fields} - {
        "processing.genome.assembly"
    }
    assert "processing.genome.intron_length_cap" in derived, (
        "the genome reference lost the intron cap, so this test now proves nothing about it"
    )
    assert not derived & INSTRUCTABLE_FIELDS, (
        f"{sorted(derived & INSTRUCTABLE_FIELDS)} is derived from the shipped assembly table and is "
        f"now instructable, so a document can contradict what the table says about a reference it "
        f"did not choose"
    )


def _with_file(
    manifest: DatasetManifest, basename: str, *, read_id: str | None = None, sha: str = "f"
) -> DatasetManifest:
    """``manifest`` plus one more file, named ``basename`` and carrying ``read_id`` (default: none)."""
    files = list(manifest.library.files)
    files.append(
        files[0].model_copy(
            update={
                "read_id": read_id,
                "basename": basename,
                "uri": basename,
                "sha256": sha * 64,
            }
        )
    )
    return manifest.model_copy(
        update={"library": manifest.library.model_copy(update={"files": files})}
    )


def _unassigned_blocker(manifest: DatasetManifest) -> Blocker:
    report = validate_manifest(manifest)
    assert not report.ok
    return next(b for b in report.blockers if b.id.startswith("blk-unassigned-"))


def test_validate_refuses_a_manifest_with_a_file_nobody_will_read(built_v3: Built) -> None:
    """A file with no role is a file the pipeline drops in silence. That must be a Blocker.

    The check whose absence let a 6-run dataset validate clean while 5/6 of it evaporated: ten of
    twelve files came back with `read_id=None`, `compose._units` skipped them without a word, and the
    manifest was content-addressed and blessed. The inverse check ("is every declared role filled?")
    passed throughout, because it only ever needed ONE file per role. Both directions are needed.
    """
    manifest, _ = built_v3
    clean = validate_manifest(manifest)
    assert clean.ok, "the fixture must start clean or this proves nothing"
    assert exit_code_for_report(clean) == 0

    orphaned = _with_file(manifest, "orphan.fastq.gz")
    blocker = _unassigned_blocker(orphaned)
    assert "orphan.fastq.gz" in blocker.message
    assert blocker.remedy, "a Blocker with no way forward is a wall"
    assert exit_code_for_report(validate_manifest(orphaned)) == 3


def test_the_unassigned_remedy_is_unchanged_for_a_file_that_is_nobody_s_lane(
    built_v3: Built,
) -> None:
    """No layout role shares its designation => the lane-sibling diagnosis must NOT fire.

    Three ways to be nobody's lane: no designation at all; a designation no seated read shares; and —
    the one that decides where the INDEX_ROLE files go — a designation shared only with an
    index-tagged read. An index file is not a representative a lane was ever compared against, and a
    roleless file designated `I1` is by construction longer than the gate that would have tagged it.
    """
    manifest, _ = built_v3
    seated = _with_file(manifest, "s_L001_I1_001.fastq.gz", read_id=INDEX_ROLE, sha="e")

    for basename in ("sample_barcodes.fastq.gz", "s_L002_I2_001.fastq.gz"):
        remedy = _unassigned_blocker(_with_file(manifest, basename)).remedy
        assert "several runs" in remedy, basename
        assert "seqforge manifest fill" in remedy, basename

    stray = _unassigned_blocker(_with_file(seated, "s_L002_I1_001.fastq.gz"))
    assert "several runs" in stray.remedy, "an index read is nobody's representative"
    assert stray.subject.ref == "s_L002_I1_001.fastq.gz"


# --------------------------------------------------------------------------- #
# the format check of a manifest file, through ``manifest validate``
# --------------------------------------------------------------------------- #

#: The base of every broken copy below: the file as `manifest fill` writes it, loaded.
Content = dict[str, Any]
#: One way to break it. It changes the content in place, or returns the text of the file instead.
Break = Callable[[Content], str | None]


@pytest.fixture
def two_samples(built_v3: Built) -> DatasetManifest:
    """Two samples of two files each, with a project. Its names are ones YAML reads as other types
    when they lose their quotes, or as its own marks."""
    manifest, _ = built_v3
    project = ArchiveProject(accession="PRJNA1027859", title="a: b, [c] #d \"e\" 'f' \u00e9", released="2023-10-14")  # fmt: skip
    files = sorted(manifest.library.files, key=lambda f: f.basename)
    base = manifest.model_copy(
        update={
            "library": manifest.library.model_copy(update={"files": files}),
            "experiment": manifest.experiment.model_copy(update={"project": project}),
        }
    )
    return plate_of(base, one_run_each({"0123": 900, "1e3": 800}), accession="SAMN37778886")


def _validate(tmp_path: Path, text: str | bytes) -> tuple[int, dict[str, Any], str]:
    """What the verb says of one file: its exit, its JSON, and what it wrote on stderr."""
    path = tmp_path / "manifest.yaml"
    path.write_bytes(text.encode() if isinstance(text, str) else text)
    result = runner.invoke(app, ["manifest", "validate", str(path)])
    assert result.exception is None or isinstance(result.exception, SystemExit), result.exception
    return result.exit_code, json.loads(result.stdout or "{}"), result.stderr


def test_a_manifest_in_the_current_format_is_accepted_in_either_layout(
    two_samples: DatasetManifest, tmp_path: Path
) -> None:
    """The file `manifest fill` writes, and one from before the format had a number, which needs the
    number's line and nothing else: the dataset hash that such a file records leaves the number out."""
    written = manifest_text(two_samples)
    parts = two_samples.model_dump(mode="json", exclude={"format"})
    older = "format: 1\n" + yaml.safe_dump(parts, sort_keys=True)

    assert written.splitlines()[0] == "format: 1"
    assert len(written.splitlines()) < len(older.splitlines()) / 2
    for text in (written, older):
        code, said, _ = _validate(tmp_path, text)
        assert (code, said["valid"], said["problems"], said["blockers"]) == (0, True, [], [])


def _set(value: Any, *path: str | int) -> Break:
    def change(content: Content) -> None:
        at: Any = content
        for step in path[:-1]:
            at = at[step]
        at[path[-1]] = value

    return change


def _drop(*path: str | int, renamed: str | None = None) -> Break:
    """Without the field at ``path``, or with it under another name."""

    def change(content: Content) -> None:
        at: Any = content
        for step in path[:-1]:
            at = at[step]
        value = at.pop(path[-1])
        if renamed is not None:
            at[renamed] = value

    return change


def _text(text: str) -> Break:
    return lambda _: text


def _twice(line: str, again: str) -> Break:
    """The file's text with ``again`` written before ``line``, a key that a dict cannot hold twice."""

    def change(content: Content) -> str:
        text = yaml.safe_dump(content)
        assert text.count(line) == 1, text
        return text.replace(line, again + line)

    return change


def _no_files(content: Content) -> None:
    content["library"]["files"] = []
    content["experiment"]["samples"] = []


def _file_entry_twice(content: Content) -> None:
    content["library"]["files"].append(copy.deepcopy(content["library"]["files"][0]))


def _two_files_of_one_sha256(content: Content) -> None:
    first, second, *_ = content["library"]["files"]
    second["sha256"] = first["sha256"]


def _one_file_in_two_samples(content: Content) -> None:
    first, second = content["experiment"]["samples"]
    second["file_uris"].append(first["file_uris"][0])


def _files_of_two_samples_swapped(content: Content) -> None:
    first, second = content["experiment"]["samples"]
    first["file_uris"], second["file_uris"] = second["file_uris"], first["file_uris"]


def _no_read_count(content: Content) -> None:
    content["provenance"]["estimated_reads"].popitem()


_LIB, _EXP, _PROV = "library", "experiment", "provenance"
_ORGANISM = (_EXP, "organism", "value")
_FIRST_FILE = (_LIB, "files", 0)
_FIRST_SAMPLE = (_EXP, "samples", 0)
_FIRST_NAME = "0123_r_R1.fastq.gz"
_HASH = f"{_PROV}.dataset_hash"
_UNKNOWN = "not a field of the format"
_CHANGED = "changed after `manifest fill` wrote them"


@pytest.mark.parametrize(
    ("change", "field", "reason"),
    [
        # the format's number
        pytest.param(_drop("format"), "format", "the file is old", id="no format number"),
        pytest.param(_set(2, "format"), "format", "expected 1, found 2", id="another number"),
        # the shape
        pytest.param(_set("x", "note"), "note", _UNKNOWN, id="unknown field at the top"),
        pytest.param(_set("x", _LIB, "note"), "library.note", _UNKNOWN, id="unknown in library"),
        pytest.param(
            _set("x", *_FIRST_FILE, "note"), "library.files[0].note", _UNKNOWN, id="unknown in a file"
        ),
        pytest.param(
            _drop(*_FIRST_SAMPLE, "accession", renamed="acession"),
            "experiment.samples[0].acession",
            _UNKNOWN,
            id="optional field of a sample misspelled",
        ),
        pytest.param(
            _drop(_PROV, "estimated_reads", renamed="estimated_read"),
            "provenance.estimated_read",
            _UNKNOWN,
            id="optional field of provenance misspelled",
        ),
        pytest.param(
            _drop(_EXP, "project", renamed="projet"),
            "experiment.projet",
            _UNKNOWN,
            id="optional field of experiment misspelled",
        ),
        pytest.param(
            _drop(_EXP, "organism", "confidence"),
            "experiment.organism.confidence",
            "missing",
            id="optional field left out",
        ),
        pytest.param(_drop(_LIB), "library", "missing", id="no library"),
        pytest.param(
            _drop(*_FIRST_FILE, "sha256"), "library.files[0].sha256", "missing", id="no sha256"
        ),
        pytest.param(_text("- a\n- b\n"), "(file)", "not a mapping", id="a list"),
        pytest.param(_text(""), "(file)", "not a mapping", id="an empty file"),
        pytest.param(_text("library: [1, 2\nexperiment: }"), "(file)", "not YAML", id="not YAML"),
        pytest.param(_text("format: 1\n\0"), "(file)", "not YAML", id="a NUL byte"),
        pytest.param(
            _text("format: 1\nreleased: 2026-13-45"), "(file)", "not YAML", id="an impossible date"
        ),
        pytest.param(
            _twice("  onlists:", "  onlists: []\n"),
            "library.onlists",
            "written twice",
            id="a list written twice",
        ),
        pytest.param(
            _twice("    value: 559292\n", "    value: 10090\n"),
            "experiment.organism.value",
            "written twice",
            id="organism written twice",
        ),
        pytest.param(
            _set("559292", *_ORGANISM), "experiment.organism.value", "integer", id="number in quotes"
        ),
        pytest.param(
            _set(True, _LIB, "chemistry", "rung"),
            "library.chemistry.rung",
            "integer",
            id="true where a number belongs",
        ),
        # the content and its own hash
        pytest.param(_files_of_two_samples_swapped, _HASH, _CHANGED, id="two samples swapped"),
        # one part and another
        pytest.param(
            _drop(*_FIRST_SAMPLE), "experiment.samples", "no sample lists", id="a file in no sample"
        ),
        pytest.param(
            _set([], *_FIRST_SAMPLE, "file_uris"),
            "experiment.samples[0].file_uris",
            "at least one data file",
            id="a sample with no file",
        ),
        pytest.param(
            _one_file_in_two_samples, "experiment.samples", "2 times", id="one file in two samples"
        ),
        pytest.param(
            _set("1e3", *_FIRST_SAMPLE, "sample_id"),
            "experiment.samples[1].sample_id",
            "the same sample_id as experiment.samples[0]",
            id="two samples of one name",
        ),
        pytest.param(
            _file_entry_twice,
            "library.files[4].uri",
            "the same uri as library.files[0]",
            id="a file entry written twice",
        ),
        pytest.param(
            _two_files_of_one_sha256,
            "library.files[1].sha256",
            "the same sha256 as library.files[0]",
            id="two files of one sha256",
        ),
        pytest.param(
            _set("R9", *_FIRST_FILE, "read_id"),
            _FIRST_NAME,
            "assigned role 'R9'",
            id="a read role the layout does not have",
        ),
        pytest.param(
            _set([], _EXP, "samples"), "experiment.samples", "no sample", id="no samples at all"
        ),
        pytest.param(_no_files, "library.files", "no data file", id="no files at all"),
        pytest.param(
            _set(["10x-3p-gex-v33"], _LIB, "chemistry", "value"),
            "library.chemistry.value[0]",
            "not in the knowledge base",
            id="a chemistry nobody knows",
        ),
        pytest.param(
            _set("bulk-rnaseq", _LIB, "assay", 0, "chemistry"),
            "library.assay",
            "expected chemistries of",
            id="assay names another chemistry",
        ),
        pytest.param(
            _set(999, _LIB, "read_layout", "reads", 0, "min_len"),
            "library.read_layout.reads[0].min_len",
            "above the max_len",
            id="min_len above max_len",
        ),
        pytest.param(
            _no_read_count, "provenance.estimated_reads", "nothing for", id="a read count missing"
        ),
        pytest.param(
            _set(5, _PROV, "estimated_reads", "0" * 64),
            "provenance.estimated_reads",
            "the sha256 of no data file",
            id="a read count for no file",
        ),
        pytest.param(
            _set("/data/x.fastq.gz", *_FIRST_FILE, "uri"),
            "library.files[0].uri",
            "absolute/local path",
            id="an absolute path",
        ),
        pytest.param(
            _set(["0" * 64], _LIB, "chemistry", "evidence"),
            "library.chemistry.evidence",
            "the sha256 of no data file",
            id="evidence names no file",
        ),
    ],
)  # fmt: skip
def test_a_broken_manifest_is_rejected_with_the_field_and_the_way_out(
    change: Break, field: str, reason: str, two_samples: DatasetManifest, tmp_path: Path
) -> None:
    """Each copy is broken in one way. The verb names the field, exits 3, and says to run `manifest
    fill` again: a manifest is content-addressed, so nobody corrects one by hand."""
    content = two_samples.model_dump(mode="json")
    text = change(content)

    code, said, _ = _validate(tmp_path, yaml.safe_dump(content) if text is None else text)

    assert (code, said["format"], said["valid"]) == (3, 1, False)
    found = [(p["field"], p["reason"]) for p in said["problems"]]
    assert all("`seqforge manifest fill` again" in why for _, why in found)
    found += [(b["subject"]["ref"], b["message"]) for b in said.get("blockers", [])]
    assert any(where == field and reason in why for where, why in found), found


def test_a_manifest_file_that_is_not_text_cannot_be_read(tmp_path: Path) -> None:
    code, said, err = _validate(tmp_path, b"\xff\xfe\x00library")

    assert (code, said) == (2, {})
    assert "cannot read manifest" in err


def _fill(files: list[Path], workspace: Path) -> tuple[int, dict[str, Any], list[str]]:
    """What a fast `manifest fill` of bulk files says: its exit, its JSON, and the manifests it wrote."""
    # A read budget this small ties bulk with a plate chemistry, so the fast fill names the answer.
    fast = ["--max-reads", "100", "--cpus", "1", "--assert-chemistry", "bulk-rnaseq"]
    given = [*map(str, files), "--organism", "559292", *fast, "-C", str(workspace)]
    result = runner.invoke(app, ["manifest", "fill", *given])
    written = [path.name for path in (workspace / "seqforge").glob("manifest*")]
    return result.exit_code, json.loads(result.stdout), written


def test_fill_writes_a_draft_when_the_parts_of_the_manifest_disagree(
    synth_bulk_pe: SynthDataset, tmp_path: Path
) -> None:
    """One FASTQ of a pair, handed over twice: each read role has its file, so no blocker stops it,
    and only a rule between the parts does. `manifest fill` applies those rules before a
    `manifest.yaml` exists for any other verb to read."""
    r1, r2 = synth_bulk_pe.paths

    code, said, written = _fill([r1, r2, r2], tmp_path)

    assert (code, said["report"]["ok"], written) == (3, True, ["manifest.draft.yaml"])
    assert any("the same uri as" in p["reason"] for p in said["problems"]), said["problems"]


@pytest.mark.parametrize(
    ("folder", "uris"),
    [
        pytest.param("work", ["SRR1_1.fastq.gz", "SRR1_2.fastq.gz"], id="files beside the links"),
        pytest.param(
            "store", ["treated_R1.fastq.gz", "treated_R2.fastq.gz"], id="files in another folder"
        ),
    ],
)
def test_fill_takes_links_whose_names_are_not_their_files_names(
    synth_bulk_pe: SynthDataset, tmp_path: Path, folder: str, uris: list[str]
) -> None:
    """A person renames files by linking to them, and the sample takes the links' name. The manifest
    then holds both names of a file, `uri` and `basename`, and no rule may ask them to agree. A file
    outside the links' folder has no path below it, so its `uri` names the link."""
    work = tmp_path / "work"
    links = []
    for mate, path in enumerate(synth_bulk_pe.paths, start=1):
        file = tmp_path / folder / f"SRR1_{mate}.fastq.gz"
        file.parent.mkdir(exist_ok=True)
        file.write_bytes(path.read_bytes())
        links.append(work / f"treated_R{mate}.fastq.gz")
        links[-1].parent.mkdir(exist_ok=True)
        links[-1].symlink_to(file)

    code, said, written = _fill(links, tmp_path)

    assert (code, said["problems"], written) == (0, [], ["manifest.yaml"]), said
    manifest = yaml.safe_load((tmp_path / "seqforge" / "manifest.yaml").read_text())
    assert sorted(file["uri"] for file in manifest["library"]["files"]) == uris
    assert all((work / uri).is_file() for uri in uris)


def _changed_after_fill(manifest: DatasetManifest, workspace: Path) -> Path:
    """A compiled workspace whose manifest had another organism when its hash was taken."""
    content = manifest.model_dump(mode="json")
    content["experiment"]["organism"]["value"] = 9606
    path = workspace / "seqforge" / "manifest.yaml"
    path.parent.mkdir()
    path.write_text(yaml.safe_dump(content))
    return path


_GENOME = ("--assembly", "hg38", "--annotation", "v44")


@pytest.mark.parametrize(
    "command",
    [
        pytest.param(["compose", "MANIFEST", *_GENOME, "-C", "WORKSPACE"], id="compose"),
        pytest.param(["processing", "new", "MANIFEST", *_GENOME], id="processing new"),
        pytest.param(
            ["processing", "validate", "RECIPE", "--dataset", "MANIFEST"], id="processing validate"
        ),
        pytest.param(["project", "metadata", "-C", "WORKSPACE"], id="project metadata"),
        pytest.param(["report", "-C", "WORKSPACE"], id="report"),
        pytest.param(["io", "compare-runs", "WORKSPACE", "WORKSPACE"], id="io compare-runs"),
        pytest.param(["hook", "post-tool-use"], id="the post-edit hook"),
    ],
)
def test_a_command_refuses_a_manifest_that_changed_after_fill(
    two_samples: DatasetManifest, tmp_path: Path, command: list[str]
) -> None:
    """An edit leaves no trace of who changed what, so no command works from an edited manifest: each
    says what is wrong and that `manifest fill` writes the file again. The hook answers in its JSON
    and exits 0, as each hook does."""
    path = _changed_after_fill(two_samples, tmp_path)
    recipe = tmp_path / "processing.yaml"
    recipe.write_text(yaml.safe_dump(_processing(two_samples).model_dump(mode="json")))
    named = {"MANIFEST": str(path), "RECIPE": str(recipe), "WORKSPACE": str(tmp_path)}
    edited = json.dumps({"tool_name": "Edit", "tool_input": {"file_path": str(path)}})

    result = runner.invoke(app, [named.get(word, word) for word in command], input=edited)

    if command[0] == "hook":
        answer = json.loads(result.stdout)
        assert (result.exit_code, answer["decision"]) == (0, "block"), result.output
        said = answer["reason"]
    else:
        assert (result.exit_code, result.stdout) == (3, ""), result.output
        said = result.stderr
    assert "provenance.dataset_hash" in said
    assert "Run `seqforge manifest fill` again" in said


def test_manifest_hash_prints_both_hashes_of_a_manifest_that_changed_after_fill(
    two_samples: DatasetManifest, tmp_path: Path
) -> None:
    """It is the verb that shows how an edited manifest differs, so the check does not stop it."""
    path = _changed_after_fill(two_samples, tmp_path)

    result = runner.invoke(app, ["manifest", "hash", str(path)])

    assert result.exit_code == 0, result.output
    said = json.loads(result.stdout)
    assert said["recorded_hash"] == two_samples.provenance.dataset_hash
    assert said["matches"] is False


def _fields(schema: dict[str, Any], defs: dict[str, Any], at: str = "") -> dict[str, str]:
    """The names of the fields at each place of a file, from the JSON schema of its model."""
    schema = defs.get(schema.get("$ref", "").rpartition("/")[2], schema)
    found: dict[str, str] = {}
    for part in schema.get("anyOf", []):
        found |= _fields(part, defs, at)
    if "items" in schema:
        found |= _fields(schema["items"], defs, f"{at}[]")
    if "properties" in schema:
        found[at] = " ".join(sorted(schema["properties"]))
        for name, field in schema["properties"].items():
            found |= _fields(field, defs, f"{at}.{name}".lstrip("."))
    return found


_EVIDENCED = "basis confidence evidence rung value"
_ELEMENT = "library.read_layout.reads[].elements[]"

#: Every field of the file, by the format's number and the place in the file.
_FIELDS = {
    1: {
        "": "experiment format library provenance",
        "experiment": "accessions organism project samples",
        "experiment.accessions": _EVIDENCED,
        "experiment.organism": _EVIDENCED,
        "experiment.project": "accession center data_type released title",
        "experiment.samples[]": "accession file_uris sample_id",
        "library": "assay chemistry files onlists read_layout",
        "library.assay[]": "chemistry curie",
        "library.chemistry": _EVIDENCED,
        "library.files[]": "basename read_id sha256 size_bytes uri",
        "library.onlists[]": "length n_entries name orientation_hint sha256 uri",
        "library.read_layout": "modality reads",
        "library.read_layout.reads[]": "elements max_len min_len read_id strand",
        _ELEMENT: "anchor length max_len min_len onlist_ref region_type role sequence start",
        f"{_ELEMENT}.anchor": "max_mismatch motif offset ref_element ref_side relative_to",
        "provenance": "dataset_hash estimated_reads kb_version seqforge_version",
    }
}


def test_a_field_added_to_the_file_raises_the_format_number() -> None:
    """The check asks for every field, an optional one too, so it rejects a manifest written before a
    new field. The number is what tells the reader of such a file that it is old, and not damaged."""
    schema = DatasetManifest.model_json_schema()

    assert _fields(schema, schema["$defs"]) == _FIELDS.get(MANIFEST_FORMAT), (
        "the fields of the manifest changed: raise MANIFEST_FORMAT, add a row here for the new "
        "number, and write the example of docs/formats/manifest.md again. Never edit the row of a "
        "number that files already carry"
    )
