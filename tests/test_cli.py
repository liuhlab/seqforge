"""Smoke tests for the ``seqforge`` CLI (schema export is the first live verb)."""

from __future__ import annotations

import json
import random
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
import yaml

# The two ways liulab-genome says an annotation cannot answer which of its genes are ribosomal. At
# module scope because they are parametrize rows below, and constructed rather than named because
# what `io umi-count` must catch is the class — a stand-in raised in their place proves nothing.
from genome import GeneCategoryNotDeclaredError, NoGeneCategoriesError
from typer.testing import CliRunner, Result

import gateway_kit
import harvest_kit
from conftest import (
    SrcTrees,
    StubStore,
    SynthDataset,
    declare_read_floor,
    one_run_each,
    plate_of,
    real_cbs,
    write_fastq_gz,
)
from seqforge import __version__, kb
from seqforge.cli import app
from seqforge.models.records import ArchiveRecordSet
from seqforge.workflows.umite.count import N_UMIS_RRNA, RRNA_FRACTION

runner = CliRunner()


#: ``(argv, exit_code, substrings that must appear in stdout)``.
#:
#: One one-liner function per case, each invoking a verb and pinning its exit code. The CLI is the
#: API, so what is under test is the SURFACE — and a surface reads as a table. A verb that starts
#: refusing, or stops naming what it lists, goes red as a named case.
#:
#: The verbs whose claim is structural rather than textual (``schema export --all`` covering every
#: model, ``kb lint``/``kb roundtrip`` returning ``ok``/``passed``) keep their own functions below:
#: a substring is not that claim.
CLI_SURFACE = [
    pytest.param(["version"], 0, (__version__,), id="version-prints-the-version"),
    pytest.param(["schema", "export", "NopeModel"], 2, (), id="schema-export-unknown-model-exits-2"),
    pytest.param(
        ["schema", "list"], 0, ("DatasetManifest", "ProcessingManifest"),
        id="schema-list-lists-both-manifests",
    ),
    pytest.param(["kb", "list"], 0, ("10x-3p-gex-v3",), id="kb-list-shows-10x"),
    pytest.param(["kb", "show", "nope-tech"], 2, (), id="kb-show-unknown-exits-2"),
    pytest.param(
        ["io", "onlist", "list"], 0, ("3M-february-2018",), id="io-onlist-list-shows-known-lists"
    ),
    pytest.param(
        ["io", "peek", "s3://bucket/reads.fastq.gz"], 1, (), id="io-peek-not-implemented-exits-1"
    ),
    # STAR now writes the BAM already coordinate-sorted (the only output it will put CB/UB in), so
    # `io cram` runs no sort and has no memory budget to split across threads. A caller still passing
    # the old knob — a stale rule, a script somebody kept — must be REFUSED at the gate: a sort budget
    # silently accepted and ignored reads as a tuned pipeline and is a lie about what ran.
    pytest.param(
        ["io", "cram", "--bam", "in.bam", "--assembly", "hg38", "--out", "out.cram",
         "--sort-mem-mb", "8000"], 2, (), id="io-cram-has-no-sort-memory-knob",
    ),
    # Which records the archive is OF is a closed set of names, not a filter the caller spells: a
    # misspelling is refused at the gate rather than silently cutting a different archive. Argv alone
    # decides it, before the assembly reaches a genome store this box may not have.
    pytest.param(
        ["io", "cram", "--bam", "in.bam", "--assembly", "hg38", "--out", "out.cram",
         "--selection", "uniqe"], 2, (), id="io-cram-refuses-a-selection-it-does-not-define",
    ),
    # ONE verb builds all three QC bundles, and which one is decided by the arguments: a droplet
    # sample's `Solo.out` and feature list, a plate cell's summaries, or NEITHER, which is the bulk
    # shape. Mixing them is a caller who believes two things about what this sample is, and half of
    # either pair is a caller who has said neither — both refused at the gate, because the
    # alternative is a bundle whose shape nobody chose. Argv alone decides all three, before any file
    # is opened. Giving neither pair is not refused: absence is what SELECTS bulk.
    pytest.param(
        ["io", "qc-bundle", "--run-dir", "S1", "--sample", "S1", "--out", "S1.qc.json.gz",
         "--solo-dir", "S1/Solo.out", "--extract", "S1.umi-extract.json"], 2, (),
        id="io-qc-bundle-refuses-a-droplet-and-a-plate-argument-together",
    ),
    pytest.param(
        ["io", "qc-bundle", "--run-dir", "S1", "--sample", "S1", "--out", "S1.qc.json.gz",
         "--solo-dir", "S1/Solo.out"], 2, (),
        id="io-qc-bundle-refuses-half-a-droplet-pair",
    ),
    pytest.param(
        ["io", "qc-bundle", "--run-dir", "S1", "--sample", "S1", "--out", "S1.qc.json.gz",
         "--split", "S1.split.json"], 2, (),
        id="io-qc-bundle-refuses-a-split-summary-with-no-extraction-summary",
    ),
    # Each cell's BAM arrives with the sample id that names its h5ad row, so a bare path is a bad
    # invocation — refused before the assembly is looked up, since a typo should not first cost a
    # genome resolution that may not be possible on this host at all.
    pytest.param(
        ["io", "umi-count", "/x/cell.bam", "--assembly", "mm10", "--annotation", "gencode_vM23",
         "--out", "plate.h5ad"], 2, (), id="io-umi-count-refuses-a-bam-with-no-sample-id",
    ),
    # Which annotation the plate is counted against has exactly one answer, and the command line
    # says it once: both flags is a caller who believes two different things about which annotation
    # this is, neither is a caller who has said nothing. Argv alone decides each, before anything
    # reaches a genome store, so each lands here with the malformed cell argument rather than with
    # what the environment refuses. The row that would go red is `--component` quietly winning over
    # `--annotation`, which was rejected: a rendered command line saying two contradictory things
    # about which GTF was used, in a repo whose wiring gate reads rendered commands.
    pytest.param(
        ["io", "umi-count", "cell_a=/x/cell.bam", "--assembly", "tinyCe_tinyEcDub",
         "--annotation", "wormbase_ws298", "--component", "tinyCe", "--out", "plate.h5ad"],
        2, (), id="io-umi-count-refuses-an-annotation-and-a-component-together",
    ),
    pytest.param(
        ["io", "umi-count", "cell_a=/x/cell.bam", "--assembly", "tinyCe_tinyEcDub",
         "--out", "plate.h5ad"], 2, (),
        id="io-umi-count-refuses-neither-an-annotation-nor-a-component",
    ),
]  # fmt: skip


@pytest.mark.parametrize(("argv", "exit_code", "contains"), CLI_SURFACE)
def test_the_cli_surface_exits_and_answers_as_documented(
    argv: list[str], exit_code: int, contains: tuple[str, ...]
) -> None:
    result = runner.invoke(app, argv)
    assert result.exit_code == exit_code, result.stdout
    for needle in contains:
        assert needle in result.stdout


@pytest.mark.parametrize(
    ("answer", "ribosomal"),
    [
        pytest.param(["GENE_A"], True, id="the-genomes-ribosomal-ids-reach-the-counter"),
        # Two different absences, and the verb owes both the same answer. Neither is a defect: no
        # curated list ships for most annotations, and one that ships may simply not name ribosomes.
        # The real exceptions rather than stand-ins for them, so what is caught is the class.
        pytest.param(
            NoGeneCategoriesError("synthetic", "mm10", ()),
            False,
            id="an-annotation-nothing-is-curated-for-costs-the-column",
        ),
        pytest.param(
            GeneCategoryNotDeclaredError("synthetic", "mm10", "rRNA", ("protein_coding",)),
            False,
            id="an-annotation-declaring-no-ribosomes-costs-the-column",
        ),
    ],
)
def test_io_umi_count_finds_the_annotation_database_beside_the_gtf_liulab_genome_registered(
    answer: list[str] | Exception,
    ribosomal: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The verb's whole job: marshal arguments, resolve the annotation, and answer on stdout.

    liulab-genome registers an annotation as `<name>.gtf` with the gffutils `<name>.db` it builds
    from it in the same directory, and exposes only the first — so the verb derives the second, and
    this is the test that goes red if that layout ever moves. `Genome` is stubbed because resolving
    a real assembly needs a genome store this box may not have; what is under test is the
    derivation and the wiring, not liulab-genome.

    **`--threads` is the other thing it marshals.** The counting rule asks the scheduler for threads
    and renders them into this command; a verb that accepted the option and dropped it would leave
    the plate on one core at exit 0, which is exactly the state this claim was added to catch. So the
    number is caught on its way into the counter rather than inferred from how fast one cell counted.

    **The ribosomal gene ids are the third**, and they are the parameter above. Handed over, they
    put both `obs` columns on the written object — that the ids travel the whole way rather than
    only as far as the seam. What those columns then HOLD is arithmetic against a known annotation
    and is proved once, in the counter's own tests. Where the annotation cannot answer, the verb
    hands over nothing and the object carries NEITHER column: the rows are the two ways
    liulab-genome says so, and a `0.0` share would be a measurement claim about a plate nobody
    measured. An annotation that is not registered at all is deliberately not a row here — it raises
    through the same base class as these two and must stay the refusal it is, which is why the verb
    catches these by name.
    """
    import anndata as ad
    import genome as liulab_genome
    import gffutils
    import pysam

    from seqforge.workflows.umite import count as counter

    gtf = tmp_path / "synthetic.gtf"
    gtf.write_text(
        'chr1\tsynthetic\tgene\t1\t1000\t.\t+\t.\tgene_id "GENE_A";\n'
        'chr1\tsynthetic\texon\t101\t200\t.\t+\t.\tgene_id "GENE_A"; transcript_id "GENE_A.1";\n'
    )
    built = gffutils.create_db(
        str(gtf),
        str(gtf.with_suffix(".db")),
        keep_order=True,
        merge_strategy="create_unique",
        sort_attribute_values=True,
        disable_infer_genes=True,
        disable_infer_transcripts=True,
    )
    built.conn.close()

    header = pysam.AlignmentHeader.from_dict(
        {"HD": {"VN": "1.6", "SO": "coordinate"}, "SQ": [{"SN": "chr1", "LN": 10000}]}
    )
    record = pysam.AlignedSegment(header)
    record.query_name = "one_read"
    record.query_sequence = "A" * 20
    record.query_qualities = pysam.qualitystring_to_array("I" * 20)
    record.reference_id = 0
    record.reference_start = 120  # inside the exon, 0-based
    record.mapping_quality = 255
    record.cigarstring = "20M"
    record.set_tags([("NH", 1, "i"), ("UB", "AAAAAAAA", "Z")])
    bam = tmp_path / "cell.bam"
    with pysam.AlignmentFile(str(bam), "wb", header=header) as out:
        out.write(record)

    class _StubRegistry:
        def path(self, name: str) -> Path:
            return gtf

    class _StubGenome:
        def __init__(self, assembly: str) -> None:
            self.assembly = assembly
            self.annotations = _StubRegistry()

        def gene_list(self, category: str, annotation: str | None = None) -> Any:
            assert category == "rRNA", "the ribosomal category is what this metric is of"
            if isinstance(answer, Exception):
                raise answer
            return SimpleNamespace(gene_ids=list(answer))

    monkeypatch.setattr(liulab_genome, "Genome", _StubGenome)

    marshalled: list[tuple[int, Any]] = []
    write_counts = counter.write_umi_counts

    def note_what_was_handed_over(
        cells: Any, db: Path, out: Path, workers: int = 1, rrna_gene_ids: Any = None
    ) -> Path:
        marshalled.append((workers, rrna_gene_ids))
        return write_counts(cells, db, out, workers, rrna_gene_ids)

    monkeypatch.setattr(counter, "write_umi_counts", note_what_was_handed_over)

    written = tmp_path / "plate.h5ad"
    result = runner.invoke(
        app,
        ["io", "umi-count", f"cell_a={bam}", "--assembly", "mm10",
         "--annotation", "synthetic", "--out", str(written), "--threads", "3"],
    )  # fmt: skip

    assert result.exit_code == 0, result.stdout
    assert marshalled == [(3, ["GENE_A"] if ribosomal else None)], (
        "the verb marshals the thread count and the ids the genome answered with, and hands over "
        "no ids at all where it could not answer"
    )
    assert json.loads(result.stdout)["written"] == str(written)
    adata = ad.read_h5ad(written)
    assert list(adata.obs_names) == ["cell_a"]
    # `X` is declared as a union that includes a lazy on-disk dataset; on an object just read back
    # it is the sparse matrix that was written, and only the cast says so to the checker.
    counts = cast("Any", adata.X)
    assert int(counts[0, adata.var_names.get_loc("GENE_A")]) == 1
    columns = {N_UMIS_RRNA, RRNA_FRACTION}
    if ribosomal:
        assert columns <= set(adata.obs), "the ids the genome answered with reached the object"
    else:
        assert not columns & set(adata.obs), (
            "an annotation that cannot say which genes are ribosomal costs the column, and a plate "
            "reading 0.0% ribosomal is the one answer nobody may act on"
        )


def test_io_umi_count_reads_a_components_annotation_off_the_chimeras_completion_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--component` counts one Component against what it contributed to the merge.

    A Chimera's merged annotation deliberately does not record which Components fed it, so the
    per-Component registered name is not offline-recoverable: nobody can type it on a command line
    and compose cannot put it in a config. The verb reads it off the completion record at run time,
    and that is the derivation under test — together with the assembly it then resolves the GTF
    under, which is the **Component's** own, because that is where a Component's GTF is registered.

    The stub's `default_gtf` raises, and that is the point of it: reading a Component's default
    *now* is the rejected shortcut, and it is not the same fact as what went into this merge. A
    Component that contributed nothing is named rather than counted against nothing — `tinyEcDub`
    ships no GTF, and neither would a spike-in or a plasmid.

    **Which genes are ribosomal is asked of that same rewritten pair**, and that is the second claim
    here. Asked one line earlier it would go to the Chimera, whose answer concatenates every
    Component's ids — a share of worm molecules over a set holding bacterial genes too, reported as
    this Component's. Nothing about the number would look wrong, which is why the recipient of the
    question is pinned rather than left to the counter to notice.

    `Genome` is stubbed because a real Chimera needs a built genome store this box may not have, and
    the counter is stubbed out too: what a `.db` beside its `.gtf` actually counts is the
    neighbouring test's claim, proved there against a synthetic annotation. This one is about which.
    """
    import genome as liulab_genome

    from seqforge.workflows.umite import count as counter

    chimera = "tinyCe_tinyEcDub"
    record: dict[str, str | None] = {"tinyCe": "wormbase_ws298", "tinyEcDub": None}
    resolved: list[tuple[str, str]] = []
    asked_which_genes: list[tuple[str, str, str | None]] = []

    class _StubRegistry:
        def __init__(self, assembly: str) -> None:
            self.assembly = assembly

        def path(self, name: str) -> Path:
            resolved.append((self.assembly, name))
            return tmp_path / f"{name}.gtf"

    class _StubGenome:
        def __init__(self, assembly: str) -> None:
            self.assembly = assembly
            self.annotations = _StubRegistry(assembly)

        @property
        def component_annotations(self) -> dict[str, str | None] | None:
            return dict(record) if self.assembly == chimera else None

        @property
        def default_gtf(self) -> str:
            raise AssertionError(
                "a Component's default annotation now is not necessarily what went into the merge"
            )

        def gene_list(self, category: str, annotation: str | None = None) -> Any:
            asked_which_genes.append((self.assembly, category, annotation))
            return SimpleNamespace(gene_ids=["WBGene00000001"])

    monkeypatch.setattr(liulab_genome, "Genome", _StubGenome)
    monkeypatch.setattr(
        counter, "write_umi_counts", lambda cells, db, out, workers=1, rrna_gene_ids=None: out
    )

    written = tmp_path / "combined.tinyCe.h5ad"
    result = runner.invoke(
        app,
        ["io", "umi-count", f"cell_a={tmp_path / 'cell.bam'}", "--assembly", chimera,
         "--component", "tinyCe", "--out", str(written)],
    )  # fmt: skip

    assert result.exit_code == 0, result.stdout + result.stderr
    assert resolved == [("tinyCe", "wormbase_ws298")], (
        "the registered name comes off the Chimera's record and the GTF off the Component itself"
    )
    assert asked_which_genes == [("tinyCe", "rRNA", "wormbase_ws298")], (
        "the ribosomal ids are asked of the Component's own genome and its own annotation — the "
        "Chimera would answer with two organisms' genes, and the share would be of neither"
    )

    refused = runner.invoke(
        app,
        ["io", "umi-count", f"cell_a={tmp_path / 'cell.bam'}", "--assembly", chimera,
         "--component", "tinyEcDub", "--out", str(written)],
    )  # fmt: skip

    assert refused.exit_code == 3, refused.stdout + refused.stderr
    # A Chimera is named after its Components, so `in` would be satisfied by the Chimera alone: what
    # this pins is that the refusal's subject is the Component nothing can be counted against.
    assert json.loads(refused.stderr)["error"].startswith("tinyEcDub "), (
        "an uncountable Component is named, not just the Chimera it is part of"
    )


def test_schema_export_is_valid_json_per_model_and_over_all() -> None:
    """`schema export` is valid JSON per model AND under `--all`: one surface, one test.

    Per model, each manifest exports a document titled by its own name and carrying `$defs`; `--all`
    emits every model in one document (a split that exported only one would silently lose coverage).
    """
    for model in ("DatasetManifest", "ProcessingManifest"):
        result = runner.invoke(app, ["schema", "export", model])
        assert result.exit_code == 0
        doc = json.loads(result.stdout)
        assert doc["title"] == model
        assert "$defs" in doc

    allresult = runner.invoke(app, ["schema", "export", "--all"])
    assert allresult.exit_code == 0
    alldoc = json.loads(allresult.stdout)
    assert {"DatasetManifest", "ProcessingManifest", "Observation"} <= set(alldoc)


def test_kb_lint_is_clean() -> None:
    result = runner.invoke(app, ["kb", "lint"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["ok"] is True


def _shipped_spec_raw(tech: str) -> dict[str, Any]:
    """A shipped `spec.yaml` as plain data, ready to be mutated into an entry that cannot ship."""
    from seqforge.kb.loader import SPECS_DIR

    return cast("dict[str, Any]", yaml.safe_load((SPECS_DIR / tech / "spec.yaml").read_text()))


def _lint_error_for(monkeypatch: pytest.MonkeyPatch, raw: dict[str, Any]) -> str:
    """Point `kb lint` at ONE off-disk spec and return the error it reported for it.

    Every caller below needs an entry that cannot ship, and each of their clauses fires at LOAD — so
    no file under `kb/specs/` can be made to violate one without failing every other test in the suite
    at import time. The verb is therefore pointed at a mutated copy of a real spec instead.
    `Spec.model_validate` is the real validator throughout; what is stubbed is only which files the
    verb walks. Exit 3, `ok: false` and the named entry are asserted here because they are the same
    claim every caller makes — what differs is only the message, which is what comes back.
    """
    from seqforge.cli import kb as kb_cli
    from seqforge.kb.schema import Spec

    monkeypatch.setattr(kb_cli, "list_spec_ids", lambda: ["impossible"])
    monkeypatch.setattr(kb_cli, "load_spec", lambda tech: Spec.model_validate(raw))

    result = runner.invoke(app, ["kb", "lint"])

    assert result.exit_code == 3
    report = json.loads(result.stdout)
    assert report["ok"] is False
    assert report["specs"][0]["tech"] == "impossible"
    return str(report["specs"][0]["error"])


def test_kb_lint_fires_on_a_spec_whose_cell_axis_and_module_disagree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The verb, not just the validator: a violating entry makes `kb lint` exit 3 and say which.

    `test_kb_lint_is_clean` proves the shipped KB passes, which a lint that checked nothing would
    also prove. This is the other direction: a real shipped spec with one field flipped, claiming that
    one Sample is one cell beside a module that is per-sample end to end. That compiles a 1440-well
    plate to 1440 separate objects at exit 0, which is the answer the pairing exists to make unsayable.
    """
    raw = _shipped_spec_raw("10x-3p-gex-v3")
    raw["identity"] = {**raw["identity"], "sample_is_cell": True}

    assert "is per-sample end to end" in _lint_error_for(monkeypatch, raw)


def test_kb_lint_reports_a_width_that_lies_rather_than_tracebacking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The verb, not just the validator: an element wider than its own window exits 3 and says so.

    `Element._addressable` raises a bare `ValueError`, which pydantic wraps into the `ValidationError`
    `kb lint` already catches — so this is a claim about the wrapping, not about the clause. Without
    it a mis-declared width would leave the verb by the uncaught path: a traceback on stderr and exit
    1, which reads as a broken tool rather than a spec that needs one number changed.
    """
    raw = _shipped_spec_raw("splitseq")
    linker = next(
        e for r in raw["reads"] if r["id"] == "bc" for e in r["elements"] if e["name"] == "linker1"
    )
    linker["end"] += 1

    error = _lint_error_for(monkeypatch, raw)
    assert "'linker1'" in error
    assert "30 bp" in error
    assert "31 bp" in error


def test_kb_roundtrip_passes() -> None:
    result = runner.invoke(app, ["kb", "roundtrip", "10x-3p-gex-v3"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["passed"] is True


def test_manifest_fill_validate_hash_compose_spine(tmp_path: Path) -> None:
    """The whole deterministic spine, driven through the real CLI: probe->resolve->manifest->compose.

    Uses the no-barcode bulk branch so it needs no onlist: the default registry deliberately
    materializes no real whitelist (they are license-restricted), which is exactly why the 10x path
    refuses to compose until one is registered.

    It is also where `--mem-gb` is proved, because the claim is a JOURNEY rather than a field: a
    memory figure a recipe author types has to survive `processing new` -> `processing.yaml` ->
    `compose` -> the emitted config a mapping rule reads its request off. sacCer3 is the right place
    to prove it -- a small genome is the whole reason the option exists, since 48 GB against an index
    of a gigabyte or so is a figure nothing about residency argues for.
    """
    spec = kb.load_spec("bulk-rnaseq")
    reads = kb.generate_reads(spec, n=600, seed=0)
    f1 = tmp_path / "s_R1.fastq.gz"
    f2 = tmp_path / "s_R2.fastq.gz"
    write_fastq_gz(f1, reads["R1"])
    write_fastq_gz(f2, reads["R2"])

    filled = runner.invoke(
        app,
        [
            "manifest",
            "fill",
            str(f1),
            str(f2),
            "--organism",
            "559292",
            "-C",
            str(tmp_path),
        ],
    )
    assert filled.exit_code == 0, filled.stdout
    assert json.loads(filled.stdout)["report"]["ok"] is True
    # manifest.yaml exists only because validate came back clean
    manifest_path = tmp_path / "seqforge" / "manifest.yaml"
    assert manifest_path.is_file()
    assert not (tmp_path / "seqforge" / "manifest.draft.yaml").exists()

    validated = runner.invoke(app, ["manifest", "validate", str(manifest_path)])
    assert validated.exit_code == 0
    assert json.loads(validated.stdout)["valid"] is True

    hashed = runner.invoke(app, ["manifest", "hash", str(manifest_path)])
    assert hashed.exit_code == 0
    assert json.loads(hashed.stdout)["matches"] is True

    # a genome has no safe default, and compose must refuse rather than guess one
    naked = runner.invoke(app, ["compose", str(manifest_path), "-C", str(tmp_path)])
    assert naked.exit_code == 2
    assert "559292" in naked.stdout + naked.stderr, "the refusal must be actionable"

    proc_path = tmp_path / "processing.yaml"
    authored = runner.invoke(
        app,
        [
            "processing",
            "new",
            str(manifest_path),
            "--assembly",
            "sacCer3",
            "--annotation",
            "ensembl",
            "--mem-gb",
            "8",
            "-o",
            str(proc_path),
        ],
    )
    assert authored.exit_code == 0, authored.stdout
    assert proc_path.is_file()
    assert yaml.safe_load(proc_path.read_text())["processing"]["resources"]["mem_gb"] == 8, (
        "--mem-gb never reached the recipe, so the only way to size a small-genome run is still to "
        "hand-edit the generated file"
    )
    assert (
        runner.invoke(
            app, ["processing", "validate", str(proc_path), "--dataset", str(manifest_path)]
        ).exit_code
        == 0
    )
    p_hashed = runner.invoke(app, ["processing", "hash", str(proc_path)])
    assert p_hashed.exit_code == 0
    assert json.loads(p_hashed.stdout)["matches"] is True

    composed = runner.invoke(
        app, ["compose", str(manifest_path), "--processing", str(proc_path), "-C", str(tmp_path)]
    )
    assert composed.exit_code == 0, composed.stdout
    doc = json.loads(composed.stdout)
    assert doc["modules"][0]["name"] == "map/star"
    assert doc["gate"]["params"]["status"] == "pass"
    assert (
        doc["gate"]["e2e"]["status"] == "skip"
    )  # honest: the count-matrix run needs STAR + liulab-genome
    assert (tmp_path / doc["config_path"]).is_file()
    assert (tmp_path / doc["units_path"]).is_file()
    # whatever decided the run is recoverable from disk, bound to this dataset
    assert ((tmp_path / doc["config_path"]).parent / "processing.lock.yaml").is_file()

    # ...and the stated figure is what the pipeline's rules read their request off. `config["mem_mb"]`
    # is the one place a rule can see it, so this is the far end of the journey the option exists for.
    config = yaml.safe_load((tmp_path / doc["config_path"]).read_text())
    assert config["mem_mb"] == 8 * 1024

    # Omitting the flag leaves the SCHEMA's default, compared against the model rather than against
    # the literal 48: a recipe that says nothing must be byte-identical to what shipped before the
    # option existed, and the way that breaks is the CLI acquiring a default of its own.
    from seqforge.models.processing import ResourceHints

    bare_path = tmp_path / "processing.bare.yaml"
    bare = runner.invoke(
        app,
        [
            "processing", "new", str(manifest_path),
            "--assembly", "sacCer3", "--annotation", "ensembl", "-o", str(bare_path),
        ],
    )  # fmt: skip
    assert bare.exit_code == 0, bare.stdout
    resources = yaml.safe_load(bare_path.read_text())["processing"]["resources"]
    assert resources["mem_gb"] == ResourceHints().mem_gb
    assert resources["threads"] == ResourceHints().threads


def test_run_compiles_the_whole_spine_in_one_pass(tmp_path: Path) -> None:
    """`seqforge run` chains probe->resolve->manifest->processing->compose and emits one summary.

    The same deterministic spine as `test_manifest_fill_validate_hash_compose_spine`, but driven
    through the single verb an agent (or `claude -p`) actually calls. `--no-llm` keeps it network- and
    provider-free, which is the branch CI can run; the bulk path needs no onlist. It proves the one
    thing a chain of separately-green stages does not: that the composition itself produces every
    artifact.
    """
    spec = kb.load_spec("bulk-rnaseq")
    reads = kb.generate_reads(spec, n=600, seed=0)
    f1 = tmp_path / "s_R1.fastq.gz"
    f2 = tmp_path / "s_R2.fastq.gz"
    write_fastq_gz(f1, reads["R1"])
    write_fastq_gz(f2, reads["R2"])

    result = runner.invoke(
        app,
        [
            "run",
            str(f1),
            str(f2),
            "--organism",
            "559292",
            "--assembly",
            "sacCer3",
            "--annotation",
            "ensembl",
            "--no-llm",
            "--fastq-dir",
            str(tmp_path),
            "-C",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 0, result.stdout
    summary = json.loads(result.stdout)
    assert summary["ok"] is True
    # one summary, keyed by stage — records was skipped (no accession), harvest skipped (--no-llm);
    # `project` is the manifest-derived sample table + assay index, always written; `report` is the
    # best-effort HTML glance layer, emitted after compose and never able to fail the compile.
    assert set(summary["stages"]) == {"manifest", "processing", "compose", "project", "report"}
    assert summary["stages"]["compose"]["gate"]["params"]["status"] == "pass"

    manifest_path = tmp_path / "seqforge" / "manifest.yaml"
    assert manifest_path.is_file()
    assert summary["manifest"] == str(manifest_path)
    assert (tmp_path / "seqforge" / "processing.yaml").is_file()
    assert (tmp_path / "seqforge" / "sample_metadata.tsv").is_file()  # the one-study view
    # the deliverable, and it is where the summary says it is
    assert (tmp_path / summary["snakefile"]).is_file()
    # the recipe file did not perturb the dataset — validate still comes back clean by name
    assert runner.invoke(app, ["manifest", "validate", str(manifest_path)]).exit_code == 0


def test_common_fastq_root_mirrors_dataset_uris(tmp_path: Path) -> None:
    from seqforge.cli.run import _common_fastq_root

    sub = tmp_path / "SRX1"
    sub.mkdir()
    (sub / "a_1.fastq.gz").write_bytes(b"")
    (sub / "a_2.fastq.gz").write_bytes(b"")
    # all reads in one accession subdir -> that subdir IS the common root (URIs become basenames)
    assert _common_fastq_root([sub / "a_1.fastq.gz", sub / "a_2.fastq.gz"]) == sub.resolve()
    # reads split across two subdirs -> the parent is the root (URIs keep the SRX prefix)
    sub2 = tmp_path / "SRX2"
    sub2.mkdir()
    (sub2 / "b_1.fastq.gz").write_bytes(b"")
    assert _common_fastq_root([sub / "a_1.fastq.gz", sub2 / "b_1.fastq.gz"]) == tmp_path.resolve()


def test_run_defaults_fastq_dir_to_the_common_root_for_a_subdir_layout(tmp_path: Path) -> None:
    """A dataset whose reads sit in one accession subdir must compile without the caller knowing the
    `--fastq-dir`-is-the-common-root contract: `run` defaults it to the computed root, so units.tsv
    points at the real files instead of the dataset dir (the GSE274290 wiring-gate failure)."""
    spec = kb.load_spec("bulk-rnaseq")
    reads = kb.generate_reads(spec, n=600, seed=0)
    sub = tmp_path / "SRX9"
    sub.mkdir()
    f1, f2 = sub / "s_R1.fastq.gz", sub / "s_R2.fastq.gz"
    write_fastq_gz(f1, reads["R1"])
    write_fastq_gz(f2, reads["R2"])

    result = runner.invoke(
        app,
        ["run", str(f1), str(f2), "--organism", "559292", "--assembly", "sacCer3",
         "--annotation", "ensembl", "--no-llm", "-C", str(tmp_path)],
    )  # fmt: skip
    assert result.exit_code == 0, result.stdout
    units = next(iter(tmp_path.rglob("units.tsv")))
    rows = [ln for ln in units.read_text().splitlines()[1:] if ln.strip()]
    assert rows, "units.tsv has a row per read"
    for ln in rows:
        path = Path(ln.split("\t")[-1])
        assert path.parent == sub.resolve(), f"units path lost the subdir: {path}"
        assert path.is_file(), f"units path does not exist: {path}"


def test_a_second_run_over_one_workspace_reuses_the_pipeline_it_already_composed(
    tmp_path: Path,
) -> None:
    """A composed pipeline directory is `compose`'s cache entry, and `run` resumes from it (#447).

    `compose` refuses to write into an occupied pipeline directory, always — that is the silent
    overwrite closed. But `run` re-runs: it is how the report is re-rendered once the pipeline has
    been submitted, and the pipeline's outputs live UNDER the directory the refusal names, so passing
    the refusal through would make "delete it" the price of a re-rendered page.

    The second summary must say it reused rather than composed, because a `run` that quietly
    recomposed and a `run` that quietly reused are indistinguishable from an exit code.
    """
    spec = kb.load_spec("bulk-rnaseq")
    reads = kb.generate_reads(spec, n=600, seed=0)
    f1, f2 = tmp_path / "s_R1.fastq.gz", tmp_path / "s_R2.fastq.gz"
    write_fastq_gz(f1, reads["R1"])
    write_fastq_gz(f2, reads["R2"])
    argv = ["run", str(f1), str(f2), "--organism", "559292", "--assembly", "sacCer3",
            "--annotation", "ensembl", "--no-llm", "-C", str(tmp_path)]  # fmt: skip

    first = runner.invoke(app, argv)
    assert first.exit_code == 0, first.stdout
    second = runner.invoke(app, argv)
    assert second.exit_code == 0, second.stdout

    composed = json.loads(first.stdout)["stages"]["compose"]
    reused = json.loads(second.stdout)["stages"]["compose"]
    assert "reused" in reused
    assert "reused" not in composed
    assert reused["snakefile_path"] == composed["snakefile_path"], (
        "the pairing names the directory, so a reuse that landed anywhere but where the first "
        "compile wrote would be resuming from somebody else's pipeline"
    )


def test_run_refuses_without_a_genome(tmp_path: Path) -> None:
    """The one real decision has no safe default: no --assembly, no instruction -> exit 2, not a guess.

    And the manifest is still written — the IR is what the data IS, independent of what you do with
    it — so the refusal is precisely at the `processing` stage, with an actionable message.
    """
    spec = kb.load_spec("bulk-rnaseq")
    reads = kb.generate_reads(spec, n=600, seed=0)
    f1 = tmp_path / "s_R1.fastq.gz"
    f2 = tmp_path / "s_R2.fastq.gz"
    write_fastq_gz(f1, reads["R1"])
    write_fastq_gz(f2, reads["R2"])

    result = runner.invoke(
        app, ["run", str(f1), str(f2), "--organism", "559292", "--no-llm", "-C", str(tmp_path)]
    )
    assert result.exit_code == 2, result.stdout
    summary = json.loads(result.stdout)
    assert summary["ok"] is False
    # Stopped at the genome (no Snakefile), but the manifest-derived sample table still lands: it is
    # what the data IS, independent of the genome, which is a choice. The HTML report lands too — it
    # renders the honest ir-ready state (a manifest, no pipeline), which is exactly what happened.
    assert set(summary["stages"]) == {"manifest", "processing", "project", "report"}
    assert "559292" in summary["stages"]["processing"]["error"], "the refusal must be actionable"
    assert (tmp_path / "seqforge" / "manifest.yaml").is_file()  # the IR still landed
    assert (tmp_path / "seqforge" / "sample_metadata.tsv").is_file()


def test_run_steps_past_a_rejected_reference_claim_but_halts_on_a_conflict() -> None:
    """`run` must complete one-pass on a real paper whose prose the span-checker cannot fully entail.

    A rejected reference claim (the pilot's "Single Cell 3' v3.1" prose the entailment could not tie to
    a KB id) never enters the manifest and the bytes decide chemistry, so it is surfaced, not fatal. A
    conflict (instructions disagreeing) and an unusable reply still stop the pass.
    """
    from seqforge.cli.run import _harvest_halts_run

    assert _harvest_halts_run({"n_accepted": 9}, 0) is False  # clean
    assert (
        _harvest_halts_run({"rejected": [{"field": "library.chemistry"}], "conflicts": []}, 4)
        is False
    )
    assert _harvest_halts_run({"conflicts": [{"field": "processing.genome.assembly"}]}, 4) is True
    assert _harvest_halts_run({"error": "llm_unavailable"}, 1) is True  # the stage could not finish
    assert _harvest_halts_run("some string payload", 4) is True  # not a dict -> cannot clear it


def test_parallel_probe_does_not_change_the_dataset_hash(tmp_path: Path) -> None:
    """`--cpus` is a speed knob, never a truth knob: cores are not a budget any more than the

    wall clock is. Probing the files across a process pool must produce the byte-identical manifest a
    sequential probe does — so the content hash is the same whether you used 1 core or 4.

    The FASTQs are written ONCE and reused across both runs: ``gzip`` stamps the current mtime into its
    header, so regenerating a "logically identical" file yields different bytes and a different (and
    correct) content hash. Same input bytes in, same hash out is precisely the property under test.
    """
    spec = kb.load_spec("bulk-rnaseq")
    reads = kb.generate_reads(spec, n=600, seed=0)
    data = tmp_path / "data"
    data.mkdir()
    f1 = data / "s_R1.fastq.gz"
    f2 = data / "s_R2.fastq.gz"
    write_fastq_gz(f1, reads["R1"])
    write_fastq_gz(f2, reads["R2"])

    def hash_with(cpus: int, ws: Path) -> str:
        ws.mkdir()
        # `manifest fill` is the stage that probes; the recipe stages (processing/compose/project/
        # report) add no probe and cannot perturb `dataset_hash` -- that invariance is owned by
        # `test_manifest.py`. So `fill` with a matched `--cpus` is the whole of what this asserts.
        result = runner.invoke(
            app,
            [
                "manifest",
                "fill",
                str(f1),
                str(f2),
                "--organism",
                "559292",
                "--cpus",
                str(cpus),
                "-C",
                str(ws),
            ],
        )
        assert result.exit_code == 0, result.stdout
        import yaml as _yaml

        manifest = _yaml.safe_load((ws / "seqforge" / "manifest.yaml").read_text())
        dataset_hash = manifest["provenance"]["dataset_hash"]
        assert isinstance(dataset_hash, str), f"dataset_hash is not a string: {dataset_hash!r}"
        return dataset_hash

    assert hash_with(1, tmp_path / "seq") == hash_with(4, tmp_path / "par")


def test_harvest_normalize_and_verify_cli(tmp_path: Path) -> None:
    doc = tmp_path / "methods.txt"
    doc.write_text("Libraries were prepared with the Chromium Single Cell 3' v3 kit.")
    norm = runner.invoke(app, ["harvest", "normalize", str(doc), "-C", str(tmp_path)])
    assert norm.exit_code == 0
    row = json.loads(norm.stdout)["normalized"][0]
    assert row["source"] == "methods.txt"
    assert row["n_chars"] > 0
    # A readable name, not a bare 64-hex one. The hash stays -- it is the identity, and two documents
    # can share a name -- but `seqforge/records/documents/` used to be a directory in which nothing
    # said which file was the paper. It lives under records/ because that is what a document is
    # rendered from.
    written = (
        tmp_path / "seqforge" / "records" / "documents" / f"methods-{row['doc_sha256'][:12]}.txt"
    )
    assert written.is_file()
    assert row["path"] == str(written.relative_to(tmp_path))
    # ...and a human-supplied document is about the whole dataset. It is the only honest reading of
    # "here is the paper", and it is what stops its sample claims being recorded as declarations.
    assert row["scope"] == "dataset"
    assert row["subject"] is None

    # one truthful draft + one with a real quote pinned to a wrong value
    drafts = tmp_path / "drafts.json"
    drafts.write_text(
        json.dumps(
            [
                {
                    "field": "library.chemistry",
                    "value": "10x-3p-gex-v3",
                    "span": {
                        "doc_sha256": row["doc_sha256"],
                        "quote": "Chromium Single Cell 3' v3",
                    },
                    "llm_confidence": 0.9,
                },
                {
                    "field": "experiment.organism",
                    "value": "Caenorhabditis elegans",
                    "span": {"doc_sha256": row["doc_sha256"], "quote": "Libraries were prepared"},
                    "llm_confidence": 0.9,
                },
            ]
        )
    )
    ver = runner.invoke(app, ["harvest", "verify", str(drafts), "--doc", str(doc)])
    assert ver.exit_code == 4  # a rejected claim needs a human, not a silent drop
    doc_out = json.loads(ver.stdout)
    assert doc_out["n_accepted"] == 1
    assert doc_out["n_rejected"] == 1
    assert doc_out["rejected"][0]["reason"] == "not_entailed"
    assert doc_out["assertions"][0]["span_verified"] is True


def test_compose_refuses_invalid_manifest(tmp_path: Path) -> None:
    bad = tmp_path / "nope.yaml"
    bad.write_text("library: {}\n")
    result = runner.invoke(app, ["compose", str(bad), "-C", str(tmp_path)])
    # `manifest validate` rejects it, and compose runs that check first.
    assert result.exit_code == 3


def test_compose_says_on_the_human_stream_that_it_dropped_cells(
    synth_smartseq3: SynthDataset, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pipeline shorter than the manifest it was compiled from must SAY so where a person looks.

    The counts and the record path are on stdout with everything else, which is the machine surface —
    but a compile that quietly produces 1200 of 1440 samples is precisely the shape nobody goes
    looking for. One line on stderr, and it names the record rather than restating it.

    Driven through the real verb rather than the composer, because what is under test is the seam
    between them: `compose` decides and the CLI reports, and the failure this catches is the report
    going missing while the decision keeps working.

    On the plate chemistry, because the line asserted below says *cells* and that is the one entry
    whose Sample is one.
    """
    plate = plate_of(synth_smartseq3.manifest, one_run_each({"cell1": 4000, "cell2": 400}))
    manifest_path = tmp_path / "manifest.yaml"
    manifest_path.write_text(yaml.safe_dump(plate.model_dump(mode="json"), sort_keys=True))
    declare_read_floor(monkeypatch, plate.library.chemistry.value[0], 1000)

    result = runner.invoke(
        app,
        [
            "compose",
            str(manifest_path),
            "--assembly",
            "sacCer3",
            "--annotation",
            "ensembl",
            "-C",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 0, result.stdout + result.stderr
    admission = json.loads(result.stdout)["admission"]
    assert admission["excluded"] == {"cell2": 400}
    assert admission["declared"] == 2
    assert "1 of 2 cells dropped" in result.stderr
    assert admission["record_path"] in result.stderr
    assert (tmp_path / admission["record_path"]).is_file()


def test_compose_says_on_the_human_stream_which_knowledge_base_it_compiled_under(
    synth_smartseq3: SynthDataset, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A manifest whose chemistry was decided under an older KB must SAY so — ADR-0037.

    An old manifest under a new KB exits 0, and — since `run_id` folds a hash of the deciding spec
    and no longer this version string — a bump that left this chemistry alone lands it in the SAME
    directory as before, which is the reuse that narrowing bought. What neither the key nor the
    directory can carry is that the chemistry was *decided* under the older KB: which spec a dataset
    resolves to is a whole-knowledge-base question, a signature edited anywhere can change the
    answer, and nothing on the machine surface says the two versions differ. So the disclosure is a
    line on the human stream, beside the admission line and for the same reason — not a gate, because
    there is no failure here to gate on.

    `KB_VERSION` is patched where `compose.core` binds it rather than on `kb` or on this CLI, because
    that is the one place the value still enters: `compose` records both versions on its result and
    every verb renders from those. It is patched *forward*, to a version the manifest cannot have
    been filled under: every manifest this suite builds is filled under the live KB, which is exactly
    why no fixture produced this divergence and exactly why the defect ADR-0037 fixes survived a
    suite that composes constantly.
    """
    manifest_path = tmp_path / "manifest.yaml"
    manifest_path.write_text(
        yaml.safe_dump(synth_smartseq3.manifest.model_dump(mode="json"), sort_keys=True)
    )
    recorded = synth_smartseq3.manifest.provenance.kb_version
    monkeypatch.setattr("seqforge.compose.core.KB_VERSION", "2099.1.1")

    result = runner.invoke(
        app,
        ["compose", str(manifest_path), "--assembly", "sacCer3", "--annotation", "ensembl",
         "-C", str(tmp_path)],
    )  # fmt: skip

    assert result.exit_code == 0, result.stdout + result.stderr
    assert "2099.1.1" in result.stderr, (
        f"the KB actually compiled under must be named, or the reader cannot tell which of the two "
        f"produced the params: {result.stderr}"
    )
    assert recorded in result.stderr, (
        f"naming only the live KB says a version changed without saying from what: {result.stderr}"
    )
    assert "manifest fill" in result.stderr, (
        f"a disclosure the reader cannot act on is half a disclosure — say what closes the gap: "
        f"{result.stderr}"
    )


def test_compose_is_silent_about_the_knowledge_base_when_it_has_not_moved(
    synth_smartseq3: SynthDataset, tmp_path: Path
) -> None:
    """...and says nothing in the ordinary case, which is what makes the line above worth reading.

    The other half of the disclosure, and the half that decays first: a line printed on every compile
    is a line nobody sees. Every manifest the suite builds is filled under the live knowledge base, so
    this is the path every other test takes and the stream must stay clean on it.
    """
    manifest_path = tmp_path / "manifest.yaml"
    manifest_path.write_text(
        yaml.safe_dump(synth_smartseq3.manifest.model_dump(mode="json"), sort_keys=True)
    )

    result = runner.invoke(
        app,
        ["compose", str(manifest_path), "--assembly", "sacCer3", "--annotation", "ensembl",
         "-C", str(tmp_path)],
    )  # fmt: skip

    assert result.exit_code == 0, result.stdout + result.stderr
    assert "knowledge base" not in result.stderr, (
        f"the manifest was filled under the live KB, so there is no divergence to disclose and the "
        f"human stream must stay quiet: {result.stderr}"
    )


def test_run_carries_the_knowledge_base_divergence_on_its_machine_surface(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The headless path discloses it too — and discloses it where a machine is looking.

    `run` chains the same `compose` call across ~10⁴ datasets, so it is the one path where this can
    matter at scale, and it was the one path that said nothing: the disclosure lived as a comparison
    inside `compose`'s CLI, which `run` does not go through. Copying that comparison into `run.py`
    would have been a second spelling of one fact; instead `compose` records both versions on its
    result, and `run` already dumps that result whole.

    So this asserts the *summary*, not the stream. `run`'s stdout contract is one JSON object and its
    stderr is all but unused — a warning printed once per dataset in a sweep of ten thousand is a
    warning nobody reads, while a field is one a filter can find. The two versions are what the JSON
    carries, and both are in `schema export`; `ComposeResult.kb_moved` is the same comparison for
    Python callers and is deliberately not serialised, so the machine surface holds no key the
    exported schema does not describe.

    Patching `compose.core.KB_VERSION` forward is what manufactures the divergence, and it works here
    for a reason worth naming: `run` fills the manifest in the same pass, and `manifest.fill` binds
    `KB_VERSION` from `kb` independently of the composer. So fill stamps the real version and the
    compile reads the patched one — which is the real-world shape (a manifest filled months ago,
    compiled today) reproduced without a stale fixture.
    """
    spec = kb.load_spec("bulk-rnaseq")
    reads = kb.generate_reads(spec, n=600, seed=0)
    f1 = tmp_path / "s_R1.fastq.gz"
    f2 = tmp_path / "s_R2.fastq.gz"
    write_fastq_gz(f1, reads["R1"])
    write_fastq_gz(f2, reads["R2"])
    monkeypatch.setattr("seqforge.compose.core.KB_VERSION", "2099.1.1")

    result = runner.invoke(
        app,
        ["run", str(f1), str(f2), "--organism", "559292", "--assembly", "sacCer3",
         "--annotation", "ensembl", "--no-llm", "--fastq-dir", str(tmp_path), "-C", str(tmp_path)],
    )  # fmt: skip

    assert result.exit_code == 0, result.stdout + result.stderr
    compose_stage = json.loads(result.stdout)["stages"]["compose"]
    assert compose_stage["kb_version"] != compose_stage["manifest_kb_version"], (
        f"the headless path compiled under a knowledge base that never saw this chemistry decided "
        f"and its summary does not say so -- which is the whole defect: {compose_stage}"
    )
    assert compose_stage["kb_version"] == "2099.1.1", (
        f"the KB the params actually came from must be named: {compose_stage}"
    )
    assert compose_stage["manifest_kb_version"] == kb.KB_VERSION, (
        f"the KB that decided the chemistry is the one fill stamped, and naming only the live one "
        f"says a version changed without saying from what: {compose_stage}"
    )


def test_run_says_the_knowledge_base_agrees_when_it_does(tmp_path: Path) -> None:
    """...and reports agreement on the ordinary path, which is what makes the field readable.

    The mirror of the test above, and the one that keeps the disclosure honest: two versions that
    differ whenever anyone looks carry no information. Every manifest this suite builds is filled
    under the live knowledge base, so this is the path every other `run` takes.
    """
    spec = kb.load_spec("bulk-rnaseq")
    reads = kb.generate_reads(spec, n=600, seed=0)
    f1 = tmp_path / "s_R1.fastq.gz"
    f2 = tmp_path / "s_R2.fastq.gz"
    write_fastq_gz(f1, reads["R1"])
    write_fastq_gz(f2, reads["R2"])

    result = runner.invoke(
        app,
        ["run", str(f1), str(f2), "--organism", "559292", "--assembly", "sacCer3",
         "--annotation", "ensembl", "--no-llm", "--fastq-dir", str(tmp_path), "-C", str(tmp_path)],
    )  # fmt: skip

    assert result.exit_code == 0, result.stdout + result.stderr
    compose_stage = json.loads(result.stdout)["stages"]["compose"]
    assert compose_stage["kb_version"] == compose_stage["manifest_kb_version"] == kb.KB_VERSION


def test_resolve_score_cli_decides_v3(tmp_path: Path) -> None:
    spec = kb.load_spec("10x-3p-gex-v3")
    reads = kb.generate_reads(spec, n=800, seed=0)
    # Give R1 REAL 3M-february-2018 barcodes: the CLI drives the shipped whitelist, and F1b now refuses
    # a barcoded winner whose read hits no whitelist -- random synthetic CBs would (correctly) trip it.
    real = real_cbs(128)
    rng = random.Random(0)
    reads["R1"] = [rng.choice(real) + r[16:] for r in reads["R1"]]
    f1 = tmp_path / "R1.fastq.gz"
    f2 = tmp_path / "R2.fastq.gz"
    write_fastq_gz(f1, reads["R1"])
    write_fastq_gz(f2, reads["R2"])
    result = runner.invoke(
        app, ["resolve", "score", str(f1), str(f2), "-C", str(tmp_path), "--no-cache"]
    )
    assert result.exit_code == 0
    doc = json.loads(result.stdout)
    assert doc["candidates"][0]["technology"] == "10x-3p-gex-v3"
    # Rung 3: the real `3M-february-2018` SHIPS, the onlist check runs, and (with real barcodes) it
    # POSITIVELY matches -- so v3 composes at exit 0 rather than tripping F1b's barcode-absent refusal.
    assert doc["rung_reached"] == 3


@pytest.mark.parametrize(
    "typed",
    [
        pytest.param("10x-3p-gex-v3", id="canonical"),
        pytest.param("10X-3P-GEX-V3", id="upper"),  # operator typed upper-case
    ],
)
def test_assert_chemistry_threads_an_operator_hypothesis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, typed: str
) -> None:
    """`--assert-chemistry` must reach `resolve_runs` as an OPERATOR hypothesis that outranks prose.

    The tie-selection itself is proven elsewhere (a `Hypothesis` picks v3 over v2 on ambiguous
    barcodes); the new code is the wiring, so capture the hypothesis the fill pipeline hands the
    scorer and check its identity — id `operator`, confidence 1.0 — is what breaks the tie.

    `resolve score` matches chemistry ids case-insensitively, so `fill` must too: whatever casing the
    operator types, the hypothesis carries the CANONICAL id downstream, not the operator's casing.
    """
    from seqforge.cli import manifest as m
    from seqforge.resolve.engine import Hypothesis

    captured: dict[str, object] = {}

    def _capture(paths: object, *, hypothesis: object = None, **_: object) -> object:
        captured["hypothesis"] = hypothesis
        raise RuntimeError("stop after capturing the hypothesis")

    monkeypatch.setattr(m, "resolve_runs", _capture)
    with pytest.raises(RuntimeError, match="stop after capturing"):
        m._fill_manifest_pipeline(
            files=[tmp_path / "x_1.fastq.gz"],
            organism=None,
            records=None,
            assertions=None,
            offline=True,
            workspace=tmp_path,
            chemistry_override=typed,
        )
    hypo = captured["hypothesis"]
    assert isinstance(hypo, Hypothesis), f"the fill pipeline handed the scorer {hypo!r}"
    assert hypo.value == "10x-3p-gex-v3"  # canonicalized regardless of casing
    assert hypo.id == "operator"
    assert hypo.confidence == 1.0


def test_assert_chemistry_rejects_an_unknown_id(tmp_path: Path) -> None:
    """A typo'd chemistry would silently no-op (the hypothesis never matches a candidate) and the
    operator would only learn after a full compile still escalated. Fail fast with exit 2."""
    from seqforge.cli import manifest as m

    out = m._fill_manifest_pipeline(
        files=[tmp_path / "x_1.fastq.gz"],
        organism=None,
        records=None,
        assertions=None,
        offline=True,
        workspace=tmp_path,
        chemistry_override="10x-v3-typo",
    )
    assert out.code == 2
    assert isinstance(out.payload, dict)
    assert out.payload["error"] == "unknown_chemistry"


# --------------------------------------------------------------------------------------------
# `kb e2e-fit` -- the collector for a job-array cost sweep. The depths are independent, so they
# run as separate array tasks; this merges them. Its refusals are the interesting part, because
# a silent merge of incomparable runs would fit a clean line through meaningless points.
# --------------------------------------------------------------------------------------------

_FIVE = ["Gene", "GeneFull", "GeneFull_ExonOverIntron", "GeneFull_Ex50pAS", "Velocyto"]


def _cost_run(tmp_path: Path, name: str, depth: int, gb: float, **over: object) -> Path:
    run = {
        "assembly": "hg38",
        "annotation": "gencode_v50",
        "soloFeatures": _FIVE,
        "threads": 16,
        "n_cells": 5000,
        "points": [{"n_reads": depth, "star_peak_rss_gb": gb}],
        **over,
    }
    p = tmp_path / name
    p.write_text(json.dumps(run))
    return p


def test_e2e_fit_merges_array_tasks_into_one_line(tmp_path: Path) -> None:
    a = _cost_run(tmp_path, "a.json", 10_000_000, 34.57)
    b = _cost_run(tmp_path, "b.json", 40_000_000, 34.60)
    c = _cost_run(tmp_path, "c.json", 100_000_000, 34.66)
    result = runner.invoke(app, ["kb", "e2e-fit", str(a), str(b), str(c)])
    assert result.exit_code == 0, result.output
    out = json.loads(result.output)
    assert out["n_runs_merged"] == 3
    assert [p["n_reads"] for p in out["points"]] == [10_000_000, 40_000_000, 100_000_000]
    assert out["fit"]["ok"]
    # These three points are fixture inputs, not measurements — hg38's real curve is flat. What is
    # pinned is that the fit recovers a small positive slope from whatever points it is handed.
    assert 0 < out["fit"]["bytes_per_read"] < 5


@pytest.mark.parametrize(
    ("gb", "over"),
    [
        pytest.param(31.10, {"soloFeatures": ["Gene"]}, id="soloFeatures"),
        pytest.param(36.90, {"threads": 48}, id="threads"),
    ],
)
def test_e2e_fit_refuses_runs_that_are_not_comparable(
    tmp_path: Path, gb: float, over: dict[str, object]
) -> None:
    """Peak RSS depends on soloFeatures, assembly, threads and cells -- so a merge across them lies.

    This is the same class as the resume guard's features check: the number is only meaningful
    alongside the configuration that produced it, and a line fitted through two configurations is a
    plausible-looking artefact of nothing. The axis of incomparability -- a different soloFeatures set
    or a different thread count -- is the same refusal with the same exit code and message.
    """
    a = _cost_run(tmp_path, "a.json", 10_000_000, 34.57)
    b = _cost_run(tmp_path, "b.json", 40_000_000, gb, **over)
    result = runner.invoke(app, ["kb", "e2e-fit", str(a), str(b)])
    assert result.exit_code == 3
    assert "incomparable" in result.output or "incomparable" in str(result.exception)


def test_e2e_fit_refuses_duplicate_depths(tmp_path: Path) -> None:
    """Two array tasks that measured the same depth is a bug in the array, not a second data point."""
    a = _cost_run(tmp_path, "a.json", 10_000_000, 34.57)
    b = _cost_run(tmp_path, "b.json", 10_000_000, 34.58)
    assert runner.invoke(app, ["kb", "e2e-fit", str(a), str(b)]).exit_code == 3


def test_e2e_fit_skips_a_failed_point(tmp_path: Path) -> None:
    """An OOM-ed top point must not enter the fit as a zero."""
    a = _cost_run(tmp_path, "a.json", 10_000_000, 34.57)
    b = tmp_path / "b.json"
    b.write_text(
        json.dumps(
            {
                "assembly": "hg38",
                "annotation": "gencode_v50",
                "soloFeatures": _FIVE,
                "threads": 16,
                "n_cells": 5000,
                "points": [
                    {"n_reads": 40_000_000, "star_peak_rss_gb": 34.60},
                    {"n_reads": 250_000_000, "failed": True, "error": "killed"},
                ],
            }
        )
    )
    result = runner.invoke(app, ["kb", "e2e-fit", str(a), str(b)])
    assert result.exit_code == 0, result.output
    assert [p["n_reads"] for p in json.loads(result.output)["points"]] == [10_000_000, 40_000_000]


def test_a_verbs_stdout_is_json_and_its_progress_goes_to_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The CLI emits JSON on stdout. Progress narration is not a result and must not go there.

    The incident: `kb e2e-cost` runs for tens of minutes, so it narrates -- via `print()`, which put
    `[cost] ...` lines straight through the middle of its own JSON. The first real run produced
    `cost-hg38-2681399.json` that `json.load` rejects at line 1 column 2, and `kb e2e-fit` (which
    reads exactly those files) would have choked on every one. Only `cost_sweep.partial.json`, written
    separately because disk is state, made the three measured points recoverable.

    Pinned on the primitive rather than the verb because the verb needs STAR and a 30 GB index; the
    property under test is one line of plumbing and does not.
    """
    import sys as _sys

    from seqforge.e2e import _progress

    _progress("hello")
    captured = _sys.stdout, _sys.stderr  # noqa: F841  (capsys owns the streams)
    out = capsys.readouterr()
    assert out.out == "", "progress on stdout would corrupt the JSON result"
    assert "[cost] hello" in out.err


@pytest.mark.xdist_group("src-trees")
def test_no_module_under_src_prints_to_stdout(src_trees: SrcTrees) -> None:
    """A bare print() in a library module lands in whatever a verb is emitting. Derive, don't declare.

    This is the general form of the bug above, and the reason it is a scan rather than a note in a
    docstring: the next `print()` someone adds for debugging is silent and corrupts a result the same
    way. `typer.echo` is how a verb speaks; everything else goes to stderr.
    """
    import ast

    offenders = []
    for py, tree in src_trees.items():
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "print"):
                continue
            keywords = {k.arg for k in node.keywords}
            if "file" not in keywords:
                offenders.append(f"{py.name}:{node.lineno}")
    assert not offenders, (
        f"print() to stdout in a library module: {offenders}. stdout carries the JSON result; "
        f"send narration to stderr with file=sys.stderr."
    )


def test_manifest_fill_on_a_three_run_dataset_keeps_every_file(tmp_path: Path) -> None:
    """A multi-run dataset through the real CLI: 6 files, 3 runs, 3 samples, 0 files dropped.

    This is the pilot's shape in miniature -- three runs exercise every claim the six did; the extra
    three were narrative fidelity to the pilot, not coverage.

    Before this, `manifest fill` handed every file to one `resolve_dataset` call, which does one
    global role assignment: one run's two files got roles, every other file got `read_id=None`,
    `compose._units` skipped them in silence, and `validate` said ok. A clean, content-addressed
    manifest recording a wrong answer, exit 0 -- on a dataset that is many runs, as the pilot's is.

    Bulk paired-end so no onlist is needed; the multi-run machinery is chemistry-blind.

    **The files are one directory per accession, because that is the pilot's ACTUAL shape** -- it is
    how `fasterq-dump` wrote them. An earlier version laid them out flat while claiming the pilot's
    shape, and the gap was not cosmetic: a flat directory is its own dataset root, so every URI is a
    basename and the one code path that has to agree about URIs was never exercised. On the real
    dataset `manifest fill` refused its own manifest with referential-integrity Blockers, because
    `cli.py` built `SampleGroup.file_uris` from basenames while `fill_manifest` built relative paths.
    Every fixture in this repo was flat; that is why nothing saw it.
    """
    spec = kb.load_spec("bulk-rnaseq")
    accessions = [f"SRR2871655{i}" for i in range(3, 6)]
    paths: list[str] = []
    for i, acc in enumerate(accessions):
        reads = kb.generate_reads(spec, n=600, seed=i)
        run_dir = tmp_path / "data" / f"SRX2428313{i}"
        run_dir.mkdir(parents=True)
        for mate, role in (("1", "R1"), ("2", "R2")):
            p = run_dir / f"{acc}_{mate}.fastq.gz"
            write_fastq_gz(p, reads[role])
            paths.append(str(p))

    filled = runner.invoke(
        app, ["manifest", "fill", *paths, "--organism", "6239", "-C", str(tmp_path)]
    )
    assert filled.exit_code == 0, filled.stdout
    assert json.loads(filled.stdout)["report"]["ok"] is True

    import yaml

    manifest = yaml.safe_load((tmp_path / "seqforge" / "manifest.yaml").read_text())
    files = manifest["library"]["files"]
    assert len(files) == 6, "every input file is in the inventory"
    assert all(f["read_id"] is not None for f in files), "and every one of them has a role"

    samples = manifest["experiment"]["samples"]
    assert [s["sample_id"] for s in samples] == sorted(accessions), "one sample per RUN"
    assert sum(len(s["file_uris"]) for s in samples) == 6

    # Every sample URI is an inventory URI. `validate`'s referential-integrity check says this too,
    # and said it on arc -- but only once the layout had subdirectories for the two builders to
    # disagree about. Asserted here so the disagreement is a unit-test failure, not a cluster one.
    assert {u for s in samples for u in s["file_uris"]} == {f["uri"] for f in files}
    # ...and the URIs kept the directory, which is what makes `compose --fastq-dir <root>` resolve
    assert all(f["uri"].startswith("SRX2428313") for f in files), (
        f"the per-accession directory was dropped: {sorted(f['uri'] for f in files)[:2]}"
    )

    # the roles came from BYTES: _1/_2 is fasterq-dump's dump order and means nothing
    roles = {f["basename"]: f["read_id"] for f in files}
    assert set(roles.values()) == {"R1", "R2"}
    # ...and each file states its role once, as a string. It used to carry a full Evidenced envelope
    # holding a copy of the chemistry's confidence -- twelve copies of one number, because the role
    # assignment and the chemistry are two halves of ONE joint optimization. That number lives on
    # `library.chemistry`, which is the decision it is about.
    assert manifest["library"]["chemistry"]["confidence"] is not None
    assert all(isinstance(f["read_id"], str) for f in files)

    # No accession was given, so nothing was fetched and no sample carries one. That is not a
    # degraded mode -- most sequencing data never had an accession -- and it must not be a refusal.
    assert all(s["accession"] is None for s in samples)
    assert manifest["experiment"]["project"] is None


def test_manifest_fill_carries_the_assay_id_the_spec_declares_and_opens_no_ontology_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Smart-seq3's assay is its spec's first ontology id, written with no store to ask.

    The name of a term is the ontology store's to give, and the report asks it. `manifest fill`
    used to take the name from a table seqforge shipped, and it dropped every chemistry the table
    had no name for, so a Smart-seq3 manifest carried no assay at all. The store's variable names a
    folder that is no store here, so a fill that opened it would fail.
    """
    monkeypatch.setenv("LABDATA_ONTOLOGIES", str(tmp_path / "no-store"))
    spec = kb.load_spec("smartseq3")
    reads = kb.generate_reads(spec, n=(spec.min_input_reads or 0) + 1, seed=0)
    paths = []
    for read in spec.reads:
        path = tmp_path / f"s_{read.id}.fastq.gz"
        write_fastq_gz(path, reads[read.id])
        paths.append(str(path))

    filled = runner.invoke(
        app,
        ["manifest", "fill", *paths, "--assert-chemistry", "smartseq3", "--organism", "6239",
         "-C", str(tmp_path)],
    )  # fmt: skip
    assert filled.exit_code == 0, filled.stdout

    manifest = yaml.safe_load((tmp_path / "seqforge" / "manifest.yaml").read_text())
    assert manifest["library"]["assay"] == [{"chemistry": "smartseq3", "curie": "EFO:0022488"}]


def test_processing_new_takes_an_assembly_from_a_verified_instruction(
    tmp_path: Path, synth_10x_v3: SynthDataset
) -> None:
    """The last mile of a join that already existed and was unreachable.

    `resolve_processing` has always implemented flag > instruction > policy, and its PolicyError even
    says "Pass --assembly/--annotation, **or name an assembly in an --instruction document**". That
    branch could not be reached: `--assembly` was a REQUIRED option, and no production caller ever
    passed `instructions=`. So the instructable surface was real in the API and absent from the CLI.

    Note where the model is and is not. It FOUND `processing.genome.assembly: sacCer3` in a document
    the user handed us with `--instruction`, and code verified the quote greps back and entails the
    value. Applying precedence is code, here. No new LLM authority -- which is the whole reason the
    instructable path is allowed to exist.

    `processing new` needs A valid manifest on disk, not a freshly-CLI-filled one -- the manifest is
    setup this test never inspects -- so dump the shared `synth_10x_v3` fixture instead of paying a
    probe+resolve+fill to re-derive one. sacCer3 is named in the span because that fixture's organism
    is S. cerevisiae (taxid 559292), so `validate_processing`'s organism/genome check still passes.
    """
    import yaml as _yaml

    from seqforge.cli._common import _resolve_organism
    from seqforge.models.assertion import Assertion, ExtractorProvenance, SourceSpan

    manifest_path = tmp_path / "manifest.yaml"
    manifest_path.write_text(
        _yaml.safe_dump(synth_10x_v3.manifest.model_dump(mode="json"), sort_keys=True)
    )

    # the `--organism`->taxid claim, proven directly: a NAME is resolved to a taxid by CODE, not
    # retyped by a human. This is the join `manifest fill` performs; it needs no filled manifest here.
    assert _resolve_organism("Caenorhabditis elegans", offline=True) == 6239

    doc_sha = "a" * 64
    span = SourceSpan(
        doc_sha256=doc_sha, quote="align this dataset against sacCer3", char_start=0, char_end=34
    )
    assertions = {
        "instruction_docs": [doc_sha],
        "assertions": [
            Assertion(
                id="a1",
                field="processing.genome.assembly",
                value="sacCer3",
                span=span,
                span_verified=True,
                entailment_ok=True,
                llm_confidence=0.9,
                extractor=ExtractorProvenance(model_id="test/fixture", prompt_version="v1"),
            ).model_dump(mode="json")
        ],
    }
    apath = tmp_path / "assertions.json"
    apath.write_text(json.dumps(assertions))

    out = tmp_path / "processing.yaml"
    made = runner.invoke(
        app,
        [
            "processing",
            "new",
            str(manifest_path),
            "--annotation",
            "ensembl",
            "--assertions",
            str(apath),
            "-o",
            str(out),
        ],
    )
    assert made.exit_code == 0, made.stdout
    doc = _yaml.safe_load(out.read_text())
    genome = doc["processing"]["genome"]
    assert genome["value"]["assembly"] == "sacCer3", "the instruction never reached the manifest"
    # basis records WHO DECIDED: a document the user authored for seqforge is the user talking
    assert genome["basis"] == "user_confirmed"


def test_processing_new_refuses_a_pre_2026_7_assertions_file(
    tmp_path: Path, synth_10x_v3: SynthDataset
) -> None:
    """A bare list cannot say which documents were --instruction, and only those may set processing.*.

    Silently treating every assertion as instructable would turn a downloaded GEO description into a
    path to --soloStrand: prompt injection from a database field into an aligner. Refuse.

    `processing new` needs A valid manifest on disk, so dump the shared fixture rather than fill one:
    the refusal is on the assertions FORMAT, reached before any genome check, so no fill is warranted.
    """
    import yaml as _yaml

    manifest_path = tmp_path / "manifest.yaml"
    manifest_path.write_text(
        _yaml.safe_dump(synth_10x_v3.manifest.model_dump(mode="json"), sort_keys=True)
    )
    old = tmp_path / "old.json"
    old.write_text(json.dumps([{"field": "processing.genome.assembly", "value": "ce11"}]))
    res = runner.invoke(
        app,
        [
            "processing",
            "new",
            str(manifest_path),
            "--annotation",
            "ensembl",
            "--assertions",
            str(old),
        ],
    )
    assert res.exit_code == 2
    assert "harvest extract" in res.stdout + str(res.stderr or "")


# ---------------------------------------------------------------------------------------------
# _sync_questions — the questions.md writer (cli/manifest.py). Moved here from test_hooks.py (#113):
# an agent editing the writer follows the module->file table to test_cli.py. The tests assert THROUGH
# the Stop hook's `questions_outstanding` reader, pinning the writer<->hook contract.
# ---------------------------------------------------------------------------------------------


def test_sync_questions_writes_a_stop_hook_visible_file_and_clears_it(tmp_path: Path) -> None:
    """The `questions.md` writer feeds the Stop hook: an OPEN conflict blocks turn-end, resolving clears.

    This is the human-in-the-loop half of the family-level change — a genuine cross-family disagreement
    lands a visible, editable artifact, and a re-run that settles it removes the file so the hook stops
    wedging. A within-family difference is recorded `resolved`, so it is never `open` and never writes.
    """
    from types import SimpleNamespace

    from seqforge.cli.manifest import _sync_questions
    from seqforge.hooks import questions_outstanding
    from seqforge.models.conflict import Conflict, ConflictPosition
    from seqforge.workspace import state_dir

    def _run(conflicts: list[Conflict]) -> SimpleNamespace:
        result = SimpleNamespace(conflicts=conflicts, questions=[])
        return SimpleNamespace(run_id="run-1", output=SimpleNamespace(result=result))

    open_c = Conflict(
        id="conflict-single-cell-collapsed-to-bulk",
        field="library.chemistry",
        kind="observed_vs_asserted",
        positions=[
            ConflictPosition(value="10x-3p-gex-v2", basis="asserted", confidence=0.9),
            ConflictPosition(value="bulk-rnaseq", basis="observed", confidence=0.99),
        ],
        decidable_by=["reads", "user"],
        status="open",
    )
    state = state_dir(tmp_path)
    _sync_questions(state, [_run([open_c])])
    qmd = state / "questions.md"
    assert questions_outstanding(tmp_path) == [qmd]
    body = qmd.read_text()
    assert "10x-3p-gex-v2" in body
    assert "bulk-rnaseq" in body

    # a resolved (non-open) conflict is not surfaced -> file cleared, the hook stops blocking
    _sync_questions(state, [_run([open_c.model_copy(update={"status": "resolved"})])])
    assert not qmd.exists()
    assert questions_outstanding(tmp_path) == []


def test_sync_questions_unlinks_a_stale_file_on_a_clean_run(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from seqforge.cli.manifest import _sync_questions
    from seqforge.workspace import state_dir

    state = state_dir(tmp_path)
    state.mkdir(parents=True)
    (state / "questions.md").write_text("- a stale question from a prior run\n")
    clean = SimpleNamespace(
        run_id="r", output=SimpleNamespace(result=SimpleNamespace(conflicts=[], questions=[]))
    )
    _sync_questions(state, [clean])
    assert not (state / "questions.md").exists()


def test_io_publish_package_answers_on_stdout_and_uploads_nothing_on_a_dry_run(
    tmp_path: Path,
) -> None:
    """`seqforge io publish-package` is the producer half `preflight` never had.

    Three things are the contract, and each has a failure mode that is silent without it. It emits
    the **public URL** an eval recipe's `hf:` key must equal, because a package uploaded under a name
    no recipe points at is a 404 nobody discovers until the benchmark next runs. `--dry-run` needs no
    credential and touches no network, so the question is answerable before spending a commit. And a
    tarball that is not a fingerprint package is refused with exit 2 rather than uploaded — a corrupt
    package in the public corpus is worse than an absent one, since an absent one skips with a reason.
    """
    from seqforge.fingerprint.build import build_fingerprint

    src = tmp_path / "src"
    src.mkdir()
    rng = random.Random(3)
    for read in ("R1", "R2"):
        write_fastq_gz(
            src / f"s_{read}.fastq.gz",
            ["".join(rng.choice("ACGT") for _ in range(60)) for _ in range(40)],
        )
    built = build_fingerprint(
        sorted(src.glob("*.fastq.gz")), workspace=tmp_path, reads=20, name="GSE110823"
    ).package

    result = runner.invoke(app, ["io", "publish-package", str(built), "--dry-run"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["dry_run"] is True
    assert payload["commit_url"] is None
    assert payload["rel_path"] == "packages/GSE110823.fingerprint.tar.gz"
    assert payload["url"].endswith("/resolve/main/packages/GSE110823.fingerprint.tar.gz")
    assert payload["repo"] == "liuhlab/seqforge-benchmark"
    assert payload["n_files"] == 2, "the pin was read, so the summary says what is IN the package"

    missing = runner.invoke(app, ["io", "publish-package", str(tmp_path / "nope.tar.gz")])
    assert missing.exit_code == 2, missing.output


def test_io_publish_package_refuses_rather_than_guessing_when_no_token_is_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real upload with no credential refuses up front, the way provider selection does.

    Letting it through would mean the archive answers 401 halfway into a multi-megabyte POST, which
    reads as a network problem. `--dry-run` is named in the refusal because it is the thing the
    caller probably wanted.
    """
    import huggingface_hub

    monkeypatch.setattr(huggingface_hub, "get_token", lambda: None)
    package = tmp_path / "x.fingerprint.tar.gz"
    package.write_bytes(b"")

    result = runner.invoke(app, ["io", "publish-package", str(package)])
    assert result.exit_code == 2
    assert "no_hf_token" in result.stderr
    assert "--dry-run" in result.stderr


# ---------- the model seam: harvest's calls through one liulab-llms meter ----------
def _prose_docs(tmp_path: Path, n: int) -> list[str]:
    """N one-line documents, which all receive the same ask and therefore travel in ONE request."""
    paths = []
    for i in range(n):
        doc = tmp_path / f"methods-{i}.txt"
        doc.write_text(f"Libraries were prepared with the Chromium Single Cell 3' v{i} kit.")
        paths.append(str(doc))
    return paths


def _prose_docs_apart(tmp_path: Path, n: int) -> list[str]:
    """N documents that cannot share a request, for the tests that are about a COUNT of requests.

    Same-ask documents batch, and one-line prose all receives the same ask — so a test about
    exchanges, or about a stop partway through a fan-out, would otherwise be a test of a single
    request and its counts would all read 1. Past half the character budget no two documents fit
    together, which restores one request per document without any test having to say so.
    """
    from seqforge.harvest.plan import MAX_BATCH_CHARS

    filler = "Cells were fixed and washed. " * (MAX_BATCH_CHARS // 58 + 4)
    paths = []
    for i in range(n):
        doc = tmp_path / f"methods-{i}.txt"
        doc.write_text(
            f"Libraries were prepared with the Chromium Single Cell 3' v{i} kit. {filler}"
        )
        paths.append(str(doc))
    return paths


def _no_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make building a gateway client fail the test: the command under test must not need one."""
    gateway_kit.forbidden(monkeypatch)


def _paired_reads(tmp_path: Path) -> list[str]:
    """A small bulk pair for a `run` that stops at harvest, before a read is probed.

    Deep enough that a `run` without the LLM, which goes on past harvest, gets a head the bulk
    guard can score.
    """
    spec = kb.load_spec("bulk-rnaseq")
    reads = kb.generate_reads(spec, n=600, seed=0)
    f1, f2 = tmp_path / "s_R1.fastq.gz", tmp_path / "s_R2.fastq.gz"
    write_fastq_gz(f1, reads["R1"])
    write_fastq_gz(f2, reads["R2"])
    return [str(f1), str(f2)]


def test_harvest_ledger_is_in_dollars_and_joins_each_call_to_its_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One meter per harvest, labelled by the dataset (here the workspace's folder, as no record set
    names it), under a one-dollar ceiling by default; each call tagged with the document its cost is
    booked against; the Ledger in dollars from the meter's counters and each reply's cost. A second
    harvest over the same documents is answered from the gateway's cache and costs nothing.
    """
    fake = harvest_kit.install(monkeypatch)
    argv = ["harvest", "extract", *_prose_docs_apart(tmp_path, 3), "-C", str(tmp_path)]

    result = runner.invoke(app, argv)
    assert result.exit_code == 0, result.stdout
    paid = [e for e in fake.record if not e.cached]
    assert len(paid) == 3
    assert len({e.meter for e in paid}) == 1, "one meter per invocation"
    assert {(e.label, e.ceiling_usd) for e in paid} == {(tmp_path.name, 1.0)}

    ledger = json.loads((tmp_path / "seqforge" / "logs" / "usage.json").read_text())
    totals = ledger["totals"]
    assert totals["spent_usd"] == pytest.approx(sum(e.cost_usd for e in paid))
    assert totals["spent_usd"] > 0
    assert (totals["n_calls"], totals["n_documents"], totals["cache_hits"]) == (3, 3, 0)
    by_document = {r["document"]["doc_sha256"]: r["cost_usd"] for r in ledger["calls"]}
    assert by_document == {e.tag: pytest.approx(e.cost_usd) for e in paid}

    again = runner.invoke(app, argv)
    assert again.exit_code == 0, again.stdout
    replayed = json.loads(again.stdout)["usage"]
    assert (replayed["spent_usd"], replayed["cache_hits"]) == (0.0, 3)


#: Each way harvest's calls can end early, as (the provider's behaviour, the option, the reason).
_STOPS = {
    "ceiling": (None, ["--ceiling-usd", "0.01"], "ceiling_reached"),
    "balance": ("exhausted", [], "provider_exhausted"),
    "provider down": ("unavailable", [], "provider_unavailable"),
    "no gateway": ("refuse", [], "gateway_unreachable"),
}


@pytest.mark.parametrize("stop", [*_STOPS, "rejected"])
def test_a_stop_ends_harvest_and_run_with_exit_3_and_a_rejection_ends_them_and_eval_run_with_2(
    stop: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The four stops end `harvest extract` and `run` with exit 3, the reason and a Blocker; a request
    the provider rejects as malformed or unauthorized is a setup to fix, and exits 2 there and in
    `eval run`, as in `pass start`."""
    from labllm import ProviderExhausted, ProviderUnavailable, Rejected

    behaviour, options, reason = _STOPS.get(stop, ("rejected", [], "rejected"))

    def provider(form: dict[str, Any]) -> str:
        if behaviour == "exhausted":
            raise ProviderExhausted("the prepaid balance is used up")
        if behaviour == "unavailable":
            raise ProviderUnavailable("503 from the provider", status=503)
        if behaviour == "rejected":
            raise Rejected("401: the key is not authorized")
        return harvest_kit.NOTHING

    docs = _prose_docs(tmp_path, 2)
    commands = [
        ["harvest", "extract", *docs, *options, "-C", str(tmp_path / "h")],
        ["run", *_paired_reads(tmp_path), "--doc", docs[0], "--organism", "559292", "--offline",
         *options, "-C", str(tmp_path / "r")],
    ]  # fmt: skip
    if stop == "rejected":
        commands.append(
            ["eval", "run", "--llm", "--case", "chemistry-unstated-trap", "-C", str(tmp_path / "e")]
        )
    for argv in commands:
        fake = harvest_kit.install(monkeypatch, provider)
        if behaviour == "refuse":
            fake.refuse_connections()
        result = runner.invoke(app, argv)
        if stop == "rejected":
            assert result.exit_code == 2, result.output
            assert "401: the key is not authorized" in result.output
            continue
        assert result.exit_code == 3, result.output
        payload = json.loads(result.stdout)
        harvested = payload if argv[0] == "harvest" else payload["stages"]["harvest"]
        assert harvested["reason"] == reason
        assert harvested["blockers"][0]["code"] == "MODEL_CALLS_STOPPED"
        assert f"reason={reason}" in harvested["blockers"][0]["evidence"]


def test_requests_in_flight_wait_for_room_under_the_ceiling_rather_than_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gateway holds back each request's largest possible cost while it is in flight. A ceiling
    with room for one such hold and not two must slow harvest's fan-out, not stop it: a run stops
    only when a request would cross the ceiling with nothing else in flight."""
    import time

    from labllm.testing import Price

    from seqforge.harvest import DEEPSEEK_DEFAULT_MODEL
    from seqforge.harvest.fields import fields_for
    from seqforge.harvest.plan import batch_max_tokens

    # Output dominates the hold and costs almost nothing once answered, so what each request holds
    # back is its output allowance, and what three cost together stays far under one hold.
    per_token = 1e-5
    hold = batch_max_tokens(fields_for("dataset", "reference"), 1) * per_token

    def provider(form: dict[str, Any]) -> str:
        time.sleep(0.05)  # in flight long enough for the others to be refused beside it
        return harvest_kit.NOTHING

    fake = harvest_kit.install(
        monkeypatch, provider, prices={DEEPSEEK_DEFAULT_MODEL: Price(0.0, per_token)}
    )
    argv = ["harvest", "extract", *_prose_docs_apart(tmp_path, 3), "--ceiling-usd", str(1.5 * hold)]
    result = runner.invoke(app, [*argv, "-C", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert len(fake.record) == 3, "each document asked once, one at a time"


def test_harvest_writes_its_ledger_and_transcript_on_a_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run that stopped mid-way is the one whose exchanges are most worth reading, and what it
    spent up to the stop was really spent."""
    from labllm import ProviderExhausted

    from seqforge.harvest import read_transcript

    answered: list[int] = []

    def provider(form: dict[str, Any]) -> str:
        if answered:
            raise ProviderExhausted("the prepaid balance is used up")
        answered.append(1)
        return harvest_kit.NOTHING

    fake = harvest_kit.install(monkeypatch, provider)
    result = runner.invoke(
        app, ["harvest", "extract", *_prose_docs_apart(tmp_path, 4), "-C", str(tmp_path)]
    )
    assert result.exit_code == 3, result.output
    payload = json.loads(result.stdout)
    transcript = read_transcript(Path(payload["transcript_path"]))
    assert transcript.n_exchanges == payload["usage"]["n_calls"]
    assert [e.ok for e in transcript.exchanges].count(True) == 1
    assert any((e.error or "").startswith("provider_exhausted") for e in transcript.exchanges)
    ledger = json.loads(Path(payload["usage_path"]).read_text())["totals"]
    assert ledger["spent_usd"] == pytest.approx(sum(e.cost_usd for e in fake.record))
    assert ledger["spent_usd"] > 0


@pytest.mark.parametrize("command", ["harvest --dry-run", "run --no-llm"])
def test_a_dry_run_and_a_run_without_the_llm_reach_no_gateway(
    command: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neither spends a cent, so neither may need the gateway: they work with it down."""
    _no_gateway(monkeypatch)
    docs = _prose_docs(tmp_path, 2)
    argv = (
        ["harvest", "extract", *docs, "--dry-run", "-C", str(tmp_path)]
        if command.startswith("harvest")
        else ["run", *_paired_reads(tmp_path), "--doc", docs[0], "--organism", "559292",
              "--offline", "--no-llm", "-C", str(tmp_path)]
    )  # fmt: skip
    result = runner.invoke(app, argv)
    # `run` stops at the genome it was not given, after harvest was skipped.
    assert result.exit_code == (0 if command.startswith("harvest") else 2), result.output


def test_harvest_usage_counts_requests_not_documents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`n_calls` is the requests harvest sent, with the document count kept beside it.

    These three documents receive the same ask and travel in ONE request, which is what makes this
    the case worth pinning: the two numbers differ in the ordinary run, so a reader who confuses
    them is wrong about the bill by the batching factor.
    """
    fake = harvest_kit.install(monkeypatch)

    result = runner.invoke(
        app, ["harvest", "extract", *_prose_docs(tmp_path, 3), "-C", str(tmp_path)]
    )
    assert result.exit_code == 0, result.stdout
    usage = json.loads(result.stdout)["usage"]
    assert usage["n_calls"] == 1 == len(fake.record)
    assert usage["n_documents"] == 3
    assert usage["spent_usd"] == pytest.approx(fake.record[0].cost_usd), "one request's worth"


def test_harvest_extract_writes_its_transcript_beside_the_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The transcript is a PATH on stdout and a file on disk — a thousand exchanges cannot ride on
    a stream that is the result object."""
    from seqforge.harvest import read_transcript

    harvest_kit.install(monkeypatch)

    result = runner.invoke(
        app, ["harvest", "extract", *_prose_docs_apart(tmp_path, 3), "-C", str(tmp_path)]
    )
    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)

    path = Path(payload["transcript_path"])
    assert path == tmp_path / "seqforge" / "logs" / "transcript.jsonl", "beside usage.json"
    assert Path(payload["usage_path"]).parent == path.parent

    transcript = read_transcript(path)
    assert transcript.n_exchanges == 3 == payload["usage"]["n_calls"]
    # the paths, not the contents: neither the system prompt nor a raw response is on stdout
    assert next(iter(transcript.prompts.values())) not in result.stdout
    assert transcript.exchanges[0].user not in result.stdout
    assert len(transcript.prompts) == 1, "the stable prefix is stored once, not once per exchange"
    assert [len(e.text) > 0 for e in transcript.exchanges] == [True] * 3
    # the three documents' own text is the volatile half, and each exchange holds its own
    assert len({e.user for e in transcript.exchanges}) == 3


def test_harvest_extract_dry_run_prices_requests_not_documents(tmp_path: Path) -> None:
    """ "What will this dataset cost" must be answerable before it is paid."""
    result = runner.invoke(
        app, ["harvest", "extract", *_prose_docs(tmp_path, 3), "--dry-run", "-C", str(tmp_path)]
    )
    assert result.exit_code == 0, result.stdout
    plan = json.loads(result.stdout)
    assert plan["n_documents"] == 3
    # ...and what it will COST is a count of requests, not of documents: these three receive the
    # same ask, so the stable prefix is paid once. A plan charging it per document would overstate a
    # real run by twice the prefix, and a dry run that disagrees with the run it prices is worse
    # than none.
    assert plan["n_requests"] == 1
    assert plan["estimated_input_tokens"] > plan["system_prompt_chars"] // 4
    assert plan["estimated_input_tokens"] < 2 * plan["system_prompt_chars"] // 4
    assert [d["scope"] for d in plan["documents"]] == ["dataset"] * 3
    assert not (tmp_path / "seqforge").exists(), "a dry run writes nothing either"


def test_harvest_extract_pays_once_for_a_document_handed_to_it_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reassembly bug, from the outside.

    Outcomes were collected into a dict keyed by `doc_sha256`, so two documents that render
    identically each cost a call, one result survived, and the loop then read that one outcome once
    per collider — reporting twice its drafts, twice its rejections and twice its usage. One ask is
    one document now, and the results come back positionally.
    """
    draft = {
        "field": "experiment.organism",
        "value": "Caenorhabditis elegans",
        "span": {"doc_sha256": "0" * 64, "quote": "Caenorhabditis elegans"},
        "llm_confidence": 0.9,
    }
    fake = harvest_kit.install(monkeypatch, harvest_kit.answering(json.dumps({"drafts": [draft]})))

    doc = tmp_path / "methods.txt"
    doc.write_text("Worms are Caenorhabditis elegans, maintained at 20 C.")
    result = runner.invoke(
        app, ["harvest", "extract", str(doc), str(doc), str(doc), "-C", str(tmp_path)]
    )

    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)
    assert len(fake.record) == 1, "three copies of one document are one question"
    assert payload["usage"]["n_calls"] == 1
    assert payload["usage"]["n_documents"] == 1
    assert payload["usage"]["spent_usd"] == pytest.approx(fake.record[0].cost_usd), "counted once"
    assert payload["n_drafts"] == 1
    assert payload["n_accepted"] == 1


def test_harvest_extract_sends_the_experiment_record_and_no_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The send list, end to end through the verb.

    Every archive record with prose used to be its own call. Now only a record that can answer
    anything is sent: the experiment's protocol paragraph, asked for the chemistry. Six run aliases
    and a project abstract cost nothing.
    """
    from seqforge.models.records import ArchiveRecord, ArchiveRecordSet, FreeText

    harvest_kit.install(monkeypatch)

    records = ArchiveRecordSet(
        source="test",
        query="PRJNA9",
        records=[
            ArchiveRecord(
                level="project",
                accession="PRJNA9",
                free_text=[FreeText(label="abstract", text="Wild-type and daf-2 mutants.")],
            ),
            ArchiveRecord(level="sample", accession="SAMN1"),  # no prose: nothing to read
            ArchiveRecord(
                level="experiment",
                accession="SRX1",
                parent="SAMN1",
                free_text=[FreeText(label="design", text="Chromium Single Cell 3' v3 libraries.")],
            ),
            *(
                ArchiveRecord(
                    level="run",
                    accession=f"SRR{i}",
                    parent="SRX1",
                    free_text=[FreeText(label="run_alias", text=f"N2_wild_type_r{i}")],
                )
                for i in range(6)
            ),
        ],
    )
    records_path = tmp_path / "records.json"
    records_path.write_text(records.model_dump_json())

    result = runner.invoke(
        app,
        [
            "harvest",
            "extract",
            *_prose_docs(tmp_path, 1),
            "--records",
            str(records_path),
            "-C",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 0, result.stdout
    usage = json.loads(result.stdout)["usage"]
    assert usage["n_documents"] == 2, "the paper, and the experiment's protocol paragraph"
    assert usage["n_calls"] == 2
    # the project and the runs are asked nothing at all, and a record with no prose has nothing to read
    subjects = json.loads((tmp_path / "seqforge" / "logs" / "assertions.json").read_text())
    placed = {(d["scope"], d["subject"]) for d in subjects["document_subjects"]}
    assert placed == {("dataset", None), ("experiment", "SRX1")}
    # the bytes a citation greps into are on disk under a name a human can read
    documents = tmp_path / "seqforge" / "records" / "documents"
    assert any(p.name.startswith("experiment-SRX1-") for p in documents.iterdir())


# ---- io umi-extract: the per-cell half of the plate-assay counting engine -------------------------


def _plate_geometry() -> str:
    """The rendered read structure compose derives for a tagged-molecule layout, from its ELEMENTS.

    11 bp tag, 8 bp UMI, `GGG`, cDNA from 22 — written as a read the model validates and then
    derived, never as the string itself. The verb takes one derived value and has no way to be
    handed a number, so what a test must not do is type the answer it is checking.
    """
    from seqforge.models.dataset import ReadDef, ReadElement
    from seqforge.workflows.umite.extract import geometry_for_read

    tagged = ReadDef(
        read_id="R1",
        strand="pos",
        min_len=40,
        max_len=150,
        elements=[
            ReadElement(
                role="linker",
                region_type="custom_primer",
                start=0,
                length=11,
                sequence="ATTGCGCAATG",
            ),
            ReadElement(role="UMI", region_type="umi", start=11, length=8),
            ReadElement(role="linker", region_type="linker", start=19, length=3, sequence="GGG"),
            ReadElement(role="cDNA", region_type="cdna", start=22),
        ],
    )
    return geometry_for_read(tagged).render()


def _plate_fastqs(tmp_path: Path) -> tuple[Path, Path]:
    """One cell: two tagged reads (one of them at offset 13) and one internal read."""
    tag, cdna = "ATTGCGCAATG", "GATCACAGGTCTATCACCCTATTAACCACTCACGGGAGCTCTCCATGCATTTGG"
    r1 = [tag + "ACGTACGT" + "GGG" + cdna, "CTGTCTCTTATA" + tag + "TTTTGGCC" + "GGG" + cdna, cdna]
    r1_path, r2_path = tmp_path / "cell_R1.fastq.gz", tmp_path / "cell_R2.fastq.gz"
    write_fastq_gz(r1_path, r1, prefix="cell")
    write_fastq_gz(r2_path, [cdna] * 3, prefix="cell")
    return r1_path, r2_path


def test_umi_extract_takes_one_derived_geometry_and_offers_no_way_to_declare_a_number(
    tmp_path: Path,
) -> None:
    """The verb marshals arguments and decides nothing: the anchor, the UMI's offset and length, the
    trailing motif and the cDNA start all arrive as ONE value the composer read off the elements.

    The second half of the assertion is the part that keeps it true. A `--anchor` flag would let a
    caller hand the extractor a geometry assembled by hand, piece by piece, that disagrees with what
    the bytes were decided to be — so the absence of one is checked against the live app rather than
    left to review. `--geometry` is not that flag and is the reason there is no room for one: it is
    the composer's derivation, in the composer's derived key set, which a KB may not declare.
    """
    r1, r2 = _plate_fastqs(tmp_path)

    summary = tmp_path / "cell_42.umi-extract.json"
    result = runner.invoke(
        app,
        ["io", "umi-extract", "--r1", str(r1), "--r2", str(r2), "--geometry", _plate_geometry(),
         "--sample", "cell_42", "--out", str(tmp_path / "cell_42.bam"),
         "--summary", str(summary)],
    )  # fmt: skip

    assert result.exit_code == 0, result.stdout
    written = json.loads(result.stdout)
    assert written["read_id"] == "R1"
    assert (written["fragments"], written["tagged"], written["untagged"]) == (3, 2, 1)
    # The offset histogram is how a run reports whether the unanchored search still earns its keep.
    assert written["offsets"] == {"0": 1, "12": 1}
    assert (tmp_path / "cell_42.bam").exists()
    # Stdout is an ADDITION's peer here, not its replacement: the same payload lands on disk, where
    # it outlives the `temp()` uBAM, and stdout says where it went. A verb that printed and wrote
    # two different things would be two accounts of one extraction.
    assert written["summary"] == str(summary)
    assert json.loads(summary.read_text()) == {
        k: v for k, v in written.items() if k not in ("written", "summary", "read_id")
    }

    from typer.main import get_command

    verb = get_command(app).commands["io"].commands["umi-extract"]  # type: ignore[attr-defined]
    flags = {opt for param in verb.params for opt in param.opts}
    assert flags & {"--geometry", "--read-id"}
    assert not flags & {"--anchor", "--umi-offset", "--umi-length", "--trailing", "--window"}


def test_umi_extract_refuses_the_mate_rather_than_extracting_nothing_from_it(
    tmp_path: Path,
) -> None:
    """Handed the read the layout says is NOT tagged, it exits 3 instead of finding no tags.

    A composer that pairs the mates the wrong way round is the failure this catches, and it is not
    hypothetical — a units ordering that silently paired one lane's barcodes with another lane's
    cDNA is why `units.tsv` grew a lane column. Extracting from the wrong mate produces a uBAM with
    no `UB` anywhere, an empty count matrix, and exit 0 all the way down.
    """
    r1, r2 = _plate_fastqs(tmp_path)

    result = runner.invoke(
        app,
        ["io", "umi-extract", "--r1", str(r2), "--r2", str(r1), "--geometry", _plate_geometry(),
         "--read-id", "R2", "--sample", "cell_42", "--out", str(tmp_path / "cell_42.bam")],
    )  # fmt: skip

    assert result.exit_code == 3
    assert "this layout's UMI is on R1" in result.stderr


# ---- io umi-extract: the cell whose files the TABLE states (ADR-0036) ----------------------------
#
# These run the verb's OWN argument parsing, which is the layer `wiring_gate` structurally cannot
# reach: `snakemake -n -p` FORMATS every `shell:` block while planning and never runs one, so every
# arity, quoting and ordering fact in a rendered command plans clean and dies at job execution on a
# compute node, past handover. That is the layer that broke, and this is where it is held.


def _units_table(
    tmp_path: Path, rows: list[tuple[str, str, str, str]], name: str = "units.tsv"
) -> Path:
    """A units.tsv from `(run, lane, read_id, path)` rows for one cell. The columns compose writes."""
    lines = ["\t".join(("sample_id", "run", "lane", "read_id", "path"))]
    lines += ["\t".join(("cell_42", run, lane, read_id, path)) for run, lane, read_id, path in rows]
    table = tmp_path / name
    table.write_text("\n".join(lines) + "\n")
    return table


#: Three bases that say which run a read came from, written into every read's cDNA. What a uBAM
#: record was PAIRED with is then readable off the bases rather than inferred from a count — which is
#: the whole point, since two runs with equal totals and unequal per-file counts pair wrongly at exit
#: 0 under a concatenation and no count-based assertion can see it.
_RUN_MARK = {"runa": "AAA", "runb": "CCC"}


def _run_fastqs(tmp_path: Path, run: str, *, tagged: int, mate: int | None) -> None:
    """One run's files for `cell_42`: `tagged` tagged reads, and `mate` mate reads if there are any."""
    tag = "ATTGCGCAATG"
    body = "GATCACAGGTCTATCACCCTATTAACCACTCACGGGAGCTCTCCATGCATT" + _RUN_MARK[run]
    write_fastq_gz(
        tmp_path / f"{run}_R1.fastq.gz",
        [tag + "ACGTACGT" + "GGG" + body] * tagged,
        prefix=f"{run}:cell",
    )
    if mate is not None:
        write_fastq_gz(tmp_path / f"{run}_R2.fastq.gz", [body] * mate, prefix=f"{run}:cell")


def _extract(argv: list[str]) -> Result:
    """Invoke the verb with the shipped plate geometry and the standard cell/out arguments."""
    return runner.invoke(app, ["io", "umi-extract", *argv, "--geometry", _plate_geometry(),
                               "--sample", "cell_42"])  # fmt: skip


def test_umi_extract_reads_a_cell_spanning_two_runs_off_the_table_and_pairs_within_each_run(
    tmp_path: Path,
) -> None:
    """The defect this closes, at the boundary it broke on — and the pairing it is really about.

    Two runs top up one cell, which is the ordinary form of the 20 of 190 well-labelled plate
    deposits that are not strictly 1:1. Rendered as paths that expanded after a one-value option it
    was `exit 2, Got unexpected extra argument(s)`; handed the table it is one argument whatever the
    file count.

    The assertion is on CONTENT and not on counts, because counts cannot see the failure that
    matters. Each run's reads carry that run's own name in their bases, so a record paired against
    the other run's mate is visible — and it is exactly what a concatenate-then-zip implementation
    produces, silently, at a plausible size.
    """
    _run_fastqs(tmp_path, "runa", tagged=3, mate=3)
    _run_fastqs(tmp_path, "runb", tagged=2, mate=2)
    table = _units_table(tmp_path, [
        ("runb", "", "R1", str(tmp_path / "runb_R1.fastq.gz")),
        ("runa", "", "R2", str(tmp_path / "runa_R2.fastq.gz")),
        ("runa", "", "R1", str(tmp_path / "runa_R1.fastq.gz")),
        ("runb", "", "R2", str(tmp_path / "runb_R2.fastq.gz")),
    ])  # fmt: skip
    out = tmp_path / "cell_42.bam"

    result = _extract(["--units", str(table), "--out", str(out)])

    assert result.exit_code == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["fragments"] == 5  # every fragment of BOTH files

    import pysam

    with pysam.AlignmentFile(str(out), "rb", check_sq=False) as ubam:
        records = list(ubam.fetch(until_eof=True))
    assert [r.is_read1 for r in records] == [True, False] * 5  # interleaved, tagged read first
    for tagged, mate in zip(records[::2], records[1::2], strict=True):
        assert str(tagged.query_sequence)[-3:] == str(mate.query_sequence)[-3:], (
            "a tagged read was paired with a mate from the OTHER run — which is what pairing two "
            "concatenated streams by record index does, at equal totals and exit 0"
        )
    # In the table's order (run a, then run b), which is `ordered_fastqs`' order, not the row order.
    assert [str(r.query_sequence)[-3:] for r in records[::2]] == (
        [_RUN_MARK["runa"]] * 3 + [_RUN_MARK["runb"]] * 2
    )


def test_umi_extract_refuses_two_runs_whose_totals_agree_and_whose_files_do_not(
    tmp_path: Path,
) -> None:
    """ADR-0036's worked example, and the ONLY shape that tells the two implementations apart.

    Over a well-formed cell, concatenating the two roles and zipping the streams gives exactly the
    pairing that pairing per run gives — every run holds as many mates as tagged reads, so the two
    agree file for file. They part company here:

        R1 = [runa (5 records), runb (2 records)]
        R2 = [runa (2 records), runb (5 records)]

    The totals agree at 7, so `zip_longest` yields no `None` and **no refusal fires**; every record
    past the second pairs run a's cDNA against run b's molecules. Exit 0, plausible size, wrong cell.
    Placing the files first turns it into an unequal PAIR, which the extractor already refuses — and
    the message it refuses with is the one it has always had.
    """
    _run_fastqs(tmp_path, "runa", tagged=5, mate=2)
    _run_fastqs(tmp_path, "runb", tagged=2, mate=5)
    table = _units_table(tmp_path, [
        ("runa", "", "R1", str(tmp_path / "runa_R1.fastq.gz")),
        ("runa", "", "R2", str(tmp_path / "runa_R2.fastq.gz")),
        ("runb", "", "R1", str(tmp_path / "runb_R1.fastq.gz")),
        ("runb", "", "R2", str(tmp_path / "runb_R2.fastq.gz")),
    ])  # fmt: skip

    result = _extract(["--units", str(table), "--out", str(tmp_path / "cell_42.bam")])

    assert result.exit_code == 3
    assert "runa_R2.fastq.gz" in result.stderr
    assert "paired by position" in result.stderr  # the existing refusal, applied within one pair


@pytest.mark.parametrize("shape", ["plate", "bulk"])
def test_qc_bundle_picks_its_shape_from_the_arguments_it_was_given(
    tmp_path: Path, shape: str
) -> None:
    """One verb, three shapes, and ABSENCE is what selects the two that are not droplet.

    No module's rule renders `--solo-dir` or `--features` except the droplet one, so their absence
    has to reach the right builder — and this is the only place that wiring is legible. The rendered
    plan proves the command each rule writes and `tests/test_workflows.py` proves each bundle's key
    space; between them sits the branch, and a verb that fell through to the droplet builder would
    exit 3 over a `Solo.out` that is not there, which reads as a missing file rather than as the
    wrong shape.

    Two rows because absence alone no longer decides: `--extract` is a plate cell's, and giving
    nothing at all is bulk. A branch that read one as the other is exactly the fall-through this test
    exists for, and it is silent — the bulk builder is a strict subset of the plate one's key space,
    so a plate cell built as bulk writes a readable file that has quietly lost its extraction column.

    Read back through the reader that the report uses, because a written file nobody can resolve a
    column out of is the failure a `written` line on stdout cannot see.
    """
    from seqforge.workflows.h5ad import STAR_FINAL_LOG, STAR_JUNCTIONS, STAR_PROGRESS_LOGS
    from seqforge.workflows.qc import QC_SUFFIX, read_bulk_metrics, read_plate_metrics
    from seqforge.workflows.umite.extract import EXTRACT_SUFFIX

    cell = tmp_path / "cell_42"
    cell.mkdir()
    extract = cell / f"cell_42{EXTRACT_SUFFIX}"
    extract.write_text(json.dumps({"sample": "cell_42", "fragments": 40, "tagged": 10}))
    (cell / STAR_FINAL_LOG).write_text(
        "  Number of input reads |\t40\n  Uniquely mapped reads % |\t88.42%\n"
    )
    for name in STAR_PROGRESS_LOGS:
        (cell / name).write_text("STAR version 2.7.11b\n")
    (cell / STAR_JUNCTIONS).write_text("chrI\t100\t200\t1\t1\t1\t10\t2\t30\n")
    out = tmp_path / f"cell_42{QC_SUFFIX}"
    argv = ["io", "qc-bundle", "--run-dir", str(cell), "--sample", "cell_42", "--out", str(out)]

    result = runner.invoke(app, argv + (["--extract", str(extract)] if shape == "plate" else []))

    assert result.exit_code == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["written"] == str(out)
    read = read_plate_metrics if shape == "plate" else read_bulk_metrics
    got = {m.key: m.value for m in read(out, "cell_42").metrics}
    assert got["uniquely_mapped"] == pytest.approx(0.8842)  # the absorbed alignment log, in both
    # ...and the extraction summary only where one was named. A bulk sample tags nothing, so a
    # column here would be a measurement of something that did not happen.
    assert ("extract_fragments" in got) == (shape == "plate")
    assert shape != "plate" or got["extract_fragments"] == 40


def test_umi_extract_refuses_a_run_whose_mate_the_table_does_not_carry(tmp_path: Path) -> None:
    """A tagged row with no mate row at its place: exit 3, naming the file, and no BAM behind it.

    The refusal fires while resolving the inputs, before the writer opens — so the failure leaves
    nothing for a downstream rule to consume. Pairing it with the OTHER run's mate instead is the
    silent alternative, and it is only ever caught by a record-count disagreement that a plate is
    under no obligation to produce.
    """
    _run_fastqs(tmp_path, "runa", tagged=3, mate=3)
    _run_fastqs(tmp_path, "runb", tagged=2, mate=None)
    table = _units_table(tmp_path, [
        ("runa", "", "R1", str(tmp_path / "runa_R1.fastq.gz")),
        ("runa", "", "R2", str(tmp_path / "runa_R2.fastq.gz")),
        ("runb", "", "R1", str(tmp_path / "runb_R1.fastq.gz")),
    ])  # fmt: skip
    out = tmp_path / "cell_42.bam"

    result = _extract(["--units", str(table), "--out", str(out)])

    assert result.exit_code == 3
    assert "runb_R1.fastq.gz" in result.stderr
    assert "'runb'" in result.stderr
    assert not out.exists(), "a refused extraction left a uBAM for the aligner to read"


def test_umi_extract_runs_a_single_end_cell_off_a_table_that_carries_no_mate_row(
    tmp_path: Path,
) -> None:
    """No row carrying a second role IS the statement (ADR-0035): one unpaired record per fragment."""
    _run_fastqs(tmp_path, "runa", tagged=3, mate=None)
    table = _units_table(tmp_path, [("runa", "", "R1", str(tmp_path / "runa_R1.fastq.gz"))])
    out = tmp_path / "cell_42.bam"

    result = _extract(["--units", str(table), "--out", str(out)])

    assert result.exit_code == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["fragments"] == 3

    import pysam

    with pysam.AlignmentFile(str(out), "rb", check_sq=False) as ubam:
        records = list(ubam.fetch(until_eof=True))
    assert len(records) == 3
    assert not any(r.is_paired for r in records)


def test_umi_extract_takes_the_table_or_the_paths_and_refuses_both_and_neither(
    tmp_path: Path,
) -> None:
    """The two forms are mutually exclusive, and each refusal is a Blocker rather than a usage error.

    Both is a caller holding two different beliefs about which files this cell is — the table states
    where each was sequenced and the paths state only an order, so there is nothing to reconcile.
    Neither is a caller who has said nothing. The repeated direct form still works, which is what
    keeps a hand invocation and a unit test possible without a table.
    """
    r1, r2 = _plate_fastqs(tmp_path)
    table = _units_table(tmp_path, [("runa", "", "R1", str(r1)), ("runa", "", "R2", str(r2))])

    both = _extract(["--units", str(table), "--r1", str(r1), "--out", str(tmp_path / "b.bam")])
    assert both.exit_code == 3
    assert "both name this cell's files" in both.stderr

    neither = _extract(["--out", str(tmp_path / "n.bam")])
    assert neither.exit_code == 3
    assert "no input files" in neither.stderr

    # The direct form, repeated, and it pairs in the order given rather than refusing an arity.
    direct = _extract(["--r1", str(r1), "--r1", str(r1), "--r2", str(r2), "--r2", str(r2),
                       "--out", str(tmp_path / "d.bam")])  # fmt: skip
    assert direct.exit_code == 0, direct.stdout + direct.stderr
    assert json.loads(direct.stdout)["fragments"] == 6  # both files, read in sequence

    lopsided = _extract(["--r1", str(r1), "--r1", str(r1), "--r2", str(r2),
                         "--out", str(tmp_path / "l.bam")])  # fmt: skip
    assert lopsided.exit_code == 3
    assert "2 --r1 files against 1 --r2 files" in lopsided.stderr


# ---------- records-only harvest, and what a collapsed member leaves on disk ----------


def _twin_records(n: int, *, prose: str = "Chromium Single Cell 3' v3, day3") -> object:
    """N experiment records whose documents differ only in their accessions, plus their samples and
    runs."""
    from seqforge.models.records import ArchiveRecord, ArchiveRecordSet, FreeText, SubmittedFile

    records = [ArchiveRecord(level="project", accession="PRJNA9")]
    for i in range(1, n + 1):
        accession = f"SAMN{str(i) * i}"
        records += [
            ArchiveRecord(level="sample", accession=accession, parent="PRJNA9"),
            ArchiveRecord(
                level="experiment",
                accession=f"SRX{i}",
                parent=accession,
                free_text=[FreeText(label="design", text=prose)],
            ),
            ArchiveRecord(
                level="run",
                accession=f"SRR{i}",
                parent=f"SRX{i}",
                submitted_files=[SubmittedFile(filename=f"{accession}_1.fastq.gz")],
            ),
        ]
    return ArchiveRecordSet(source="test", query="PRJNA9", records=records)


def test_a_records_only_extraction_is_a_legal_invocation(tmp_path: Path) -> None:
    """The guard was written when a document was the only input harvest had.

    `--records` became a second one without it noticing, so `harvest extract --records dump.json
    --dry-run` exited 2 before the planner was ever called — on a dataset that is nothing but
    records, which is the shape of eleven of the eighteen benchmark packages. `plan_extraction` has
    accepted `documents=()` with records all along, and `evals/plan.py` calls it that way.
    """
    records_path = tmp_path / "records.json"
    records_path.write_text(_twin_records(3).model_dump_json())  # type: ignore[attr-defined]

    result = runner.invoke(
        app,
        ["harvest", "extract", "--records", str(records_path), "--dry-run", "-C", str(tmp_path)],
    )

    assert result.exit_code == 0, result.stdout
    plan = json.loads(result.stdout)
    assert plan["n_records_read"] == 3
    assert plan["n_documents"] == 1
    assert plan["documents"][0]["members"] == ["SRX1", "SRX2", "SRX3"]


def test_harvest_extract_still_refuses_when_there_is_nothing_at_all_to_read(tmp_path: Path) -> None:
    """The refusal moved from "no document" to "no input", and the message names the third flag."""
    result = runner.invoke(app, ["harvest", "extract", "-C", str(tmp_path)])

    assert result.exit_code == 2
    assert "--records" in result.output
    assert "--instruction" in result.output


def test_a_collapsed_members_bytes_and_subject_both_reach_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A collapsed member's rendering is written even though it was never sent.

    Its bytes exist nowhere else — we made them — so the record a fanned claim reached can be read
    back only while they survive, and `document_subjects` names its scope beside the documents that
    were paid for. Both are written, and the ask still costs one request (ADR-0031).
    """
    fake = harvest_kit.install(monkeypatch)
    records_path = tmp_path / "records.json"
    records_path.write_text(_twin_records(3).model_dump_json())  # type: ignore[attr-defined]

    result = runner.invoke(
        app, ["harvest", "extract", "--records", str(records_path), "-C", str(tmp_path)]
    )

    assert result.exit_code == 0, result.stdout
    assert len(fake.record) == 1, "three records, one ask"
    stored = json.loads((tmp_path / "seqforge" / "logs" / "assertions.json").read_text())
    placed = {(d["scope"], d["subject"]) for d in stored["document_subjects"]}
    assert placed == {("experiment", "SRX1"), ("experiment", "SRX2"), ("experiment", "SRX3")}
    written = {
        p.name.split("-")[1] for p in (tmp_path / "seqforge" / "records" / "documents").iterdir()
    }
    assert written == {"SRX1", "SRX2", "SRX3"}


def test_a_records_only_compile_still_reaches_the_harvest_stage(tmp_path: Path) -> None:
    """`seqforge run` entered harvest only when a DOCUMENT was passed — the same defect `_roled`
    carried, one file over. A deposit whose whole metadata is its archive record silently skipped the
    one stage that could read it, and its manifest was then short every fact an experiment record
    states in prose, with nothing in the summary saying so.

    Driven under `--no-llm`, so what is under test is the GUARD and not a model: the stage has to
    appear, announcing it was skipped by the flag, where before it was absent altogether.
    """
    spec = kb.load_spec("bulk-rnaseq")
    reads = kb.generate_reads(spec, n=600, seed=0)
    f1, f2 = tmp_path / "s_R1.fastq.gz", tmp_path / "s_R2.fastq.gz"
    write_fastq_gz(f1, reads["R1"])
    write_fastq_gz(f2, reads["R2"])
    from seqforge.models.records import ArchiveRecord, ArchiveRecordSet, FreeText, SubmittedFile

    records_path = tmp_path / "records.json"
    records_path.write_text(
        ArchiveRecordSet(
            source="test",
            query="PRJNA9",
            records=[
                ArchiveRecord(
                    level="sample",
                    accession="SAMN1",
                    free_text=[FreeText(label="sample_alias", text="whole worm, day3")],
                ),
                ArchiveRecord(
                    level="run",
                    accession="SRR1",
                    parent="SAMN1",
                    submitted_files=[SubmittedFile(filename=n) for n in (f1.name, f2.name)],
                ),
            ],
        ).model_dump_json()
    )

    argv = ["run", str(f1), str(f2), "--organism", "559292", "--assembly", "sacCer3",
            "--annotation", "ensembl", "--no-llm", "--fastq-dir", str(tmp_path),
            "-C", str(tmp_path)]  # fmt: skip
    without = runner.invoke(app, argv)
    with_records = runner.invoke(app, [*argv, "--records", str(records_path)])

    assert without.exit_code == 0, without.stdout
    assert with_records.exit_code == 0, with_records.stdout
    assert "harvest" not in json.loads(without.stdout)["stages"], "no prose, no stage"
    assert json.loads(with_records.stdout)["stages"]["harvest"] == {
        "skipped": "--no-llm: documents were not read"
    }, "records ARE prose, so the stage exists and says why it did not run"


@pytest.mark.parametrize("dialect", ["user", "archive"])
def test_a_record_set_with_no_prose_is_an_empty_extraction_and_not_a_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dialect: str
) -> None:
    """The shape a record set is FOR, and it used to end in a bare `AssertionError`.

    A `source: user` set declares which files compile together and never a fact, so it carries no
    free text: the plan comes back with no documents, the loop that builds the extractor never runs,
    and the verify step then asserted on the `None` it was left holding — a traceback out of a
    compiler whose whole contract is that a refusal is an exit code with a remedy. Nor is it new to
    the hand-written dialect, which is why this runs over both: an archive transcript whose records
    happen to carry no prose has always reached the identical state.

    Nothing was asked, so nothing failed: exit 0, and the same EMPTY artifact a real extraction
    writes. The artifact is the load-bearing half — `manifest fill --assertions` and `processing new`
    open that path rather than ask whether harvest had anything to say, so "no claims" and "no file"
    have to be the same thing on disk.

    **Decided before a gateway client is built**, which is what the tripwire asserts: a records-only
    compile on a machine that cannot reach the gateway must not fail on a gateway it never needed,
    and a stage that connected first would exit 3 with `gateway_unreachable` instead of 0.
    """
    from seqforge.models.records import ArchiveRecord, ArchiveRecordSet, SubmittedFile

    _no_gateway(monkeypatch)

    if dialect == "user":
        records_path = tmp_path / "records.yaml"
        records_path.write_text(
            yaml.safe_dump(
                {
                    "source": "user",
                    "query": "plateA",
                    "records": [
                        {"level": "sample", "id": "lib01"},
                        {
                            "level": "run",
                            "id": "plateA_S1",
                            "parent": "lib01",
                            "filenames": ["plateA_S1_L001_R1_001.fastq.gz"],
                        },
                    ],
                }
            )
        )
    else:
        records_path = tmp_path / "records.json"
        records_path.write_text(
            ArchiveRecordSet(
                source="test",
                query="PRJNA9",
                records=[
                    ArchiveRecord(level="sample", accession="SAMN1"),  # no free text anywhere
                    ArchiveRecord(
                        level="run",
                        accession="SRR1",
                        parent="SAMN1",
                        submitted_files=[SubmittedFile(filename="SRR1_1.fastq.gz")],
                    ),
                ],
            ).model_dump_json()
        )

    result = runner.invoke(
        app, ["harvest", "extract", "--records", str(records_path), "-C", str(tmp_path)]
    )

    assert result.exit_code == 0, result.stdout + str(result.stderr or "")
    payload = json.loads(result.stdout)
    assert payload["n_drafts"] == payload["n_accepted"] == 0
    assert payload["assertions"] == payload["conflicts"] == payload["rejected"] == []
    assert "no_documents" in payload, "a row of zeros does not say WHY there was nothing to read"
    stored = json.loads((tmp_path / "seqforge" / "logs" / "assertions.json").read_text())
    assert stored == {"instruction_docs": [], "document_subjects": [], "assertions": []}, (
        "the same artifact a real run writes, empty — the next stage opens a path, not a payload"
    )


def test_a_structure_only_records_compile_reaches_the_manifest_with_no_credential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The feature's primary use case, end to end, and without the caller knowing to pass a flag.

    An in-house dataset has no accession and no paper: its whole metadata is the grouping a human
    typed, which is exactly what a `source: user` record set is. `run` counts `--records` as prose
    and enters the LLM stage for it — correctly, since an archive transcript IS prose — but a
    hand-written set has none, so that stage found nothing to ask and used to take the whole compile
    down with it. The dataset the record set exists for could not be compiled unless its author
    happened to know to add `--no-llm`.

    So this is driven WITHOUT `--no-llm`, with no gateway reachable, and it must still reach
    `manifest fill` and everything after it. And the fuse has to land: two runs the filenames kept
    apart compile into one `lib01`, with the warning that says the grouping was declared.
    """
    _no_gateway(monkeypatch)

    spec = kb.load_spec("bulk-rnaseq")
    # A seed per batch: two runs of one library are two different sets of reads, and identical bytes
    # would be one content-addressed file claimed by two runs rather than the fuse under test.
    for batch, seed in (("S1", 0), ("S3", 1)):
        reads = kb.generate_reads(spec, n=600, seed=seed)
        for mate in ("R1", "R2"):
            write_fastq_gz(tmp_path / f"lib_{batch}_{mate}.fastq.gz", reads[mate])
    records_path = tmp_path / "records.yaml"
    records_path.write_text(
        yaml.safe_dump(
            {
                "source": "user",
                "query": "lib01",
                "records": [
                    {"level": "sample", "id": "lib01"},
                    *(
                        {
                            "level": "run",
                            "id": f"lib_{batch}",
                            "parent": "lib01",
                            "filenames": [f"lib_{batch}_R1.fastq.gz", f"lib_{batch}_R2.fastq.gz"],
                        }
                        for batch in ("S1", "S3")
                    ),
                ],
            }
        )
    )

    result = runner.invoke(
        app,
        ["run", *sorted(str(p) for p in tmp_path.glob("*.fastq.gz")),
         "--organism", "559292", "--assembly", "sacCer3", "--annotation", "ensembl",
         "--records", str(records_path), "--fastq-dir", str(tmp_path), "-C", str(tmp_path)],
    )  # fmt: skip

    assert result.exit_code == 0, result.stdout
    summary = json.loads(result.stdout)
    assert summary["ok"] is True
    stages = summary["stages"]
    assert "manifest" in stages, "the compile got past harvest, which is the whole point"
    assert set(stages) == {"records", "harvest", "manifest", "processing", "compose", "project",
                           "report"}  # fmt: skip
    assert stages["harvest"]["n_accepted"] == 0, "structure only: there was nothing to harvest"
    assert "no_documents" in stages["harvest"], "and the summary says so rather than implying it"
    assert (tmp_path / "seqforge" / "manifest.yaml").is_file()
    assert (tmp_path / summary["snakefile"]).is_file()

    units = ((tmp_path / summary["snakefile"]).parent / "units.tsv").read_text().splitlines()
    assert {line.split("\t")[0] for line in units[1:] if line.strip()} == {"lib01"}, (
        "the declared fuse is what compiles: four files, one matrix"
    )
    assert len([line for line in units[1:] if line.strip()]) == 4


@pytest.mark.parametrize(
    "asserted", [pytest.param(False, id="stops"), pytest.param(True, id="operator-answers")]
)
def test_run_stops_a_bulk_deposit_whose_records_name_a_pooled_method_and_an_operator_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, asserted: bool
) -> None:
    """The records `run` holds reach the bulk guard, with no model and with an operator's assertion.

    A deposit of plain bulk FASTQ whose experiment record names DRUG-seq: the bytes hold nothing
    bulk cannot explain, so only the record can stop it, and it does under `--no-llm`, at exit 4.
    The same run with `--assert-chemistry bulk-rnaseq` compiles, and what the assertion overruled
    stays on disk as a resolved Conflict beside a manifest whose chemistry a human decided.
    """
    from seqforge.models.records import ArchiveRecord, FreeText

    _no_gateway(monkeypatch)
    reads = kb.generate_reads(kb.load_spec("bulk-rnaseq"), n=600, seed=0)
    for mate, read in (("1", "R1"), ("2", "R2")):
        write_fastq_gz(tmp_path / f"SRR000001_{mate}.fastq.gz", reads[read])
    records = ArchiveRecordSet(
        source="test",
        query="PRJNA000001",
        records=[
            ArchiveRecord(level="project", accession="PRJNA000001"),
            ArchiveRecord(level="sample", accession="SAMN000001", parent="PRJNA000001"),
            ArchiveRecord(
                level="experiment",
                accession="SRX000001",
                parent="SAMN000001",
                free_text=[FreeText(label="experiment_title", text="DRUG-seq of a compound plate")],
            ),
            ArchiveRecord(level="run", accession="SRR000001", parent="SRX000001"),
        ],
    )
    records_path = tmp_path / "records.json"
    records_path.write_text(records.model_dump_json())
    argv = ["run", *sorted(str(p) for p in tmp_path.glob("*.fastq.gz")),
            "--organism", "559292", "--assembly", "sacCer3", "--annotation", "ensembl",
            "--records", str(records_path), "--no-llm", "--fastq-dir", str(tmp_path),
            "-C", str(tmp_path)]  # fmt: skip

    result = runner.invoke(
        app, [*argv, *(["--assert-chemistry", "bulk-rnaseq"] if asserted else [])]
    )

    if not asserted:
        assert result.exit_code == 4, result.stdout
        assert "SRX000001 experiment_title names DRUG-seq" in result.stdout
        return
    assert result.exit_code == 0, result.stdout
    manifest = yaml.safe_load((tmp_path / "seqforge" / "manifest.yaml").read_text())
    assert manifest["library"]["chemistry"]["basis"] == "asserted"
    [candidates] = (tmp_path / "seqforge" / "cache" / "candidates").glob("*.json")
    kept = {c["id"]: c["status"] for c in json.loads(candidates.read_text())["conflicts"]}
    assert kept.get("conflict-method-name-asserted-bulk-rnaseq") == "resolved"


# ---------------------------------------------------------------------------------------------
# The submitted-file transcript where a HUMAN meets it (ADR-0033). Four remedies now point at
# `io records`, so what that verb prints is a contract: if the `sra-pub-src-*` URI does not come
# out here, every one of those pointers dead-ends.
# ---------------------------------------------------------------------------------------------


def _one_submitted_run() -> object:
    """A record set of one run declaring one submitted file, with all four fields populated.

    The values are ADR-0033's own worked example, so a reader can put the printed JSON next to the
    `<SRAFile>` element it came from.
    """
    from seqforge.io.archive import SOURCE
    from seqforge.models.records import ArchiveRecord, ArchiveRecordSet, SubmittedFile

    return ArchiveRecordSet(
        source=SOURCE,
        query="SRR19886090",
        records=[
            ArchiveRecord(
                level="run",
                accession="SRR19886090",
                submitted_files=[
                    SubmittedFile(
                        filename="NasalProx1_270_2.fastq.gz",
                        md5="993e02dd8079b30a23285828a8ee9982",
                        size_bytes=28543057,
                        uri="s3://sra-pub-src-15/SRR19886090/NasalProx1_270_2.fastq.gz.1",
                    )
                ],
            )
        ],
    )


def test_io_records_prints_each_submitted_files_md5_size_and_uri(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one surface where the concrete bucket URI reaches a person.

    The blockers that send people here cannot carry it — they are byte-side, and a record set does
    not enter `score` (ADR-0033) — so this verb is the whole of that pointer's payoff. Printing the
    filename alone would leave a reader exactly where the old "may exist via the SDL API" left them.
    """
    import seqforge.io.archive as archive

    monkeypatch.setattr(archive, "fetch_records", lambda _acc: _one_submitted_run())

    result = runner.invoke(app, ["io", "records", "SRR19886090", "-C", str(tmp_path)])

    assert result.exit_code == 0, result.stdout
    out = json.loads(result.stdout)
    assert out["submitted_files"] == [
        {
            "run": "SRR19886090",
            "filename": "NasalProx1_270_2.fastq.gz",
            "md5": "993e02dd8079b30a23285828a8ee9982",
            "size_bytes": 28543057,
            "uri": "s3://sra-pub-src-15/SRR19886090/NasalProx1_270_2.fastq.gz.1",
        }
    ]


@pytest.mark.parametrize("lacks", ["an SRA package", "the whole store"])
@pytest.mark.parametrize("verb", ["run", "manifest fill"])
def test_offline_an_accession_reads_the_labs_store_and_refuses_one_it_lacks(
    stored_pilot: StubStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    verb: str,
    lacks: str,
) -> None:
    """`--offline` forbids the network, not the records: a deposit the lab's store holds compiles
    with its sample facts. One the store lacks is refused, naming what it lacks, rather than compiled
    without them into a manifest that is never rewritten."""
    from seqforge.cli import manifest as m
    from seqforge.cli import run as r
    from seqforge.io.remote import RemoteError

    def load(accession: str) -> ArchiveRecordSet | None:
        if verb == "run":
            return r._run_records_stage([accession], None, workspace=tmp_path, offline=True)[0]
        return m._load_records([accession], None, offline=True)

    record_set = load("PRJNA1027859")
    assert record_set is not None
    assert record_set.at("sample")

    if lacks == "the whole store":
        import labdata
        from labdata.exceptions import StoreNotConfiguredError

        def unconfigured(root: object = None) -> object:
            raise StoreNotConfiguredError("store not configured")

        monkeypatch.setattr(labdata, "open_store", unconfigured)
        lacking = "no labdata store is configured"
    else:
        lacking = next(a for a in stored_pilot.texts if a.startswith("SRX"))
        del stored_pilot.texts[lacking]
    with pytest.raises(RemoteError, match=lacking):
        load("PRJNA1027859")


def test_a_freshly_fetched_record_set_is_stamped_and_one_off_disk_keeps_what_it_had(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`manifest fill --accession` merges fresh records into a set of its own, and it wrote no stamp.

    An unstamped set means "written before submitted files existed", which is why a run declaring
    none can still be trusted to publish none (ADR-0033) — so a set assembled around records fetched
    a second ago must say so, or the freshest possible fetch reads as the stalest possible cache.
    `--records`, by contrast, hands back what is on disk: re-stamping a file this process did not
    fetch would forge the signature the staleness check reads.
    """
    import seqforge.io.archive as archive
    from seqforge.cli import manifest as m
    from seqforge.io import IO_VERSION

    monkeypatch.setattr(archive, "fetch_records", lambda _acc: _one_submitted_run())

    fetched = m._load_records(["SRR19886090"], None, offline=False)
    assert fetched is not None
    assert fetched.io_version == IO_VERSION

    stale = tmp_path / "records.json"
    stale.write_text(_one_submitted_run().model_dump_json())  # type: ignore[attr-defined]
    loaded = m._load_records([], stale, offline=False)
    assert loaded is not None
    assert loaded.io_version is None


# ---------------------------------------------------------------------------------------------
# `seqforge records` — the record set as a CLI surface. Top-level and never under `io`: both verbs
# read a local directory and a local file, and `io` is the one group where a reader is entitled to
# assume a network call. `io records <accession>` fetches a transcript and stays exactly where it is.
#
# What is under test here is the SURFACE and its refusals; the loader's own dialect rules are
# `tests/test_recordset.py`'s. The one property that spans both is the draft's no-op guarantee, and
# it is asserted here because that is where the file the verb writes actually lands on disk.
# ---------------------------------------------------------------------------------------------


def _fastq_dir(tmp_path: Path, *stems: str) -> Path:
    """A directory of paired FASTQ named `<stem>_R1_001.fastq.gz` / `<stem>_R2_001.fastq.gz`.

    Real gzip rather than touched files: nothing in `records new` reads a byte today, and a fixture
    that would stop being a FASTQ the moment something did is one that quietly bounds what this block
    can grow into.
    """
    directory = tmp_path / "fastq"
    directory.mkdir(exist_ok=True)
    for stem in stems:
        for mate in ("R1", "R2"):
            write_fastq_gz(directory / f"{stem}_{mate}_001.fastq.gz", ["ACGTACGTAC"])
    return directory


def test_records_new_drafts_a_set_the_loader_and_validate_both_accept(tmp_path: Path) -> None:
    """The draft's first obligation: what it prints must load, and must name the open decision.

    `lib_S1` and `lib_S3` are two libraries on one flowcell or one library resequenced for depth, and
    the filenames cannot tell those apart — so the draft has to put both keys in front of a human
    rather than pick. The scan running and finding nothing looks identical to no scan at all, which is
    why the comment being present is asserted rather than assumed.
    """
    from seqforge.recordset import load_record_set

    directory = _fastq_dir(tmp_path, "lib_S1", "lib_S3")
    drafted = runner.invoke(app, ["records", "new", str(directory)])
    assert drafted.exit_code == 0, drafted.stdout

    flagged = [line for line in drafted.stdout.splitlines() if line.lstrip().startswith("#")]
    assert all(any(run in line for line in flagged) for run in ("lib_S1", "lib_S3")), (
        "the _S<n> pair is the decision a filename cannot take; the draft must name both runs"
    )

    path = tmp_path / "records.yaml"
    path.write_text(drafted.stdout)
    loaded = load_record_set(path)
    assert loaded.source == "user"
    assert [r.accession for r in loaded.at("run")] == ["lib_S1", "lib_S3"]

    validated = runner.invoke(app, ["records", "validate", str(path)])
    assert validated.exit_code == 0, validated.stdout
    summary = json.loads(validated.stdout)["summary"]
    assert summary["n"] == {"project": 0, "sample": 0, "experiment": 0, "run": 2}
    assert summary["n_filenames"] == 4, "every file in the directory is claimed by exactly one run"
    assert summary["fused"] == {}, "a draft declares no sample, so it fuses nothing"


def test_the_draft_applied_unedited_produces_the_samples_the_filenames_already_did(
    tmp_path: Path,
) -> None:
    """The property that makes it safe to write this file into somebody's dataset directory.

    A draft that could move a sample identity would be a guess wearing a file's clothes — and sample
    identity is inside `dataset_hash`, which is never rewritten. So the drafted set is run through the
    real metadata resolver and its samples compared against the same files resolved with no record set
    at all. Equal ids AND equal file membership, because a grouping that agrees on names while moving
    a file between them is the failure this is about.
    """
    from seqforge.models.observation import FileIdentity
    from seqforge.recordset import load_record_set
    from seqforge.resolve.records import resolve_metadata

    directory = _fastq_dir(tmp_path, "lib_S1", "lib_S3")
    out = tmp_path / "records.yaml"
    written = runner.invoke(app, ["records", "new", str(directory), "-o", str(out)])
    assert written.exit_code == 0, written.stdout

    files = [
        FileIdentity(sha256=f"{i:064x}", size_bytes=path.stat().st_size, basename=path.name)
        for i, path in enumerate(sorted(directory.iterdir()))
    ]
    by_filename = resolve_metadata(files=files)
    by_draft = resolve_metadata(files=files, records=load_record_set(out))

    assert [(s.sample_id, s.file_shas) for s in by_draft.samples] == [
        (s.sample_id, s.file_shas) for s in by_filename.samples
    ]
    assert not by_draft.blockers, "the draft claims every file the directory holds"
    assert not by_draft.warnings, "it fuses nothing, so there is nothing for it to report fusing"


def test_records_validate_refuses_a_typed_attribute_and_names_the_key(tmp_path: Path) -> None:
    """A hand-written set declares structure, never a fact — and the refusal has to say which key.

    An attribute typed here carries no quote, no span and nothing that greps back, and the manifest
    has no place for it. So this is a Blocker at exit 3 rather
    than a dropped key, and the stdout object names the offending field: a refusal a caller cannot act
    on is a refusal that gets routed around.
    """
    path = tmp_path / "records.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "source": "user",
                "records": [
                    {
                        "level": "run",
                        "id": "lib",
                        "filenames": ["lib_R1_001.fastq.gz"],
                        "attributes": [{"name": "strain", "value": "CQ758"}],
                    }
                ],
            }
        )
    )

    result = runner.invoke(app, ["records", "validate", str(path)])

    assert result.exit_code == 3, result.stdout
    out = json.loads(result.stdout)
    assert out["records"] == str(path)
    assert out["report"]["ok"] is False
    assert out["summary"] is None, "there is nothing truthful to say about a file that was refused"
    blockers = out["report"]["blockers"]
    assert any(b["subject"]["ref"] == "records[0].attributes" for b in blockers), blockers
    assert any("attributes" in b["evidence"] for b in blockers), blockers
    assert any("study reading" in b["remedy"] for b in blockers), (
        "it must name where what a sample was now lives"
    )


def test_records_new_refuses_a_directory_with_no_fastq_and_prints_no_traceback(
    tmp_path: Path,
) -> None:
    """A directory with nothing to declare is a refusal, not a stack trace out of a drafter.

    stdout stays empty because on this branch there is no result object: the YAML never existed. The
    exit code is the refusal channel, and the human stream carries the remedy.
    """
    empty = tmp_path / "empty"
    empty.mkdir()

    result = runner.invoke(app, ["records", "new", str(empty)])

    assert result.exit_code == 3, result.stdout
    assert result.stdout == "", "stdout carries the drafted YAML or nothing at all"
    assert "Traceback" not in result.stderr
    assert "blk-record-set-no-fastq" in result.stderr
    assert "remedy:" in result.stderr, "a message with no remedy leaves a caller with nowhere to go"


def test_records_new_refuses_to_clobber_its_out_file_and_takes_force_to_replace_it(
    tmp_path: Path,
) -> None:
    """`records new` writes into a directory the caller chose, so it must not silently replace.

    The file this verb drafts is the one file in the compiler a human then EDITS, and the second run
    of the same command is exactly how somebody would lose that edit. Refused as a bad invocation —
    nothing about the data is wrong — and `--force` is the same escape hatch `hook install` already
    uses for the same shape of clobber.
    """
    directory = _fastq_dir(tmp_path, "lib_S1")
    out = tmp_path / "records.yaml"
    out.write_text("# the grouping somebody decided\n")

    refused = runner.invoke(app, ["records", "new", str(directory), "-o", str(out)])

    assert refused.exit_code == 2, refused.stdout
    assert out.read_text() == "# the grouping somebody decided\n", "the edit survives the refusal"
    assert "--force" in refused.stderr, "a refusal must name the flag that clears it"

    forced = runner.invoke(app, ["records", "new", str(directory), "-o", str(out), "--force"])

    assert forced.exit_code == 0, forced.stdout
    assert json.loads(forced.stdout)["records"] == str(out)
    assert "source: user" in out.read_text()


def test_records_is_a_top_level_group_and_io_records_is_left_where_it_was() -> None:
    """The group's placement is the decision, so it is pinned against the live app rather than prose.

    Two verbs at the top level because neither touches the network, and `io records` untouched because
    fetching a transcript from an archive is exactly what `io` is for. Introspected, never listed: a
    hand-written surface is the shape this repo keeps finding rotted.
    """
    from typer.main import get_command

    top = cast(dict[str, Any], getattr(get_command(app), "commands", {}))

    assert set(getattr(top["records"], "commands", {})) == {"new", "validate"}
    assert "records" in getattr(top["io"], "commands", {}), "io records is a fetch and stays there"
