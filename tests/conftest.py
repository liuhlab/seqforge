"""Shared test support — the seam ``tests/`` never had.

Without a conftest every file re-implemented its own setup, so the same fact was re-proved dozens of
times and nothing could be tuned in one place. What lives here:

* :func:`_no_wiring_gate` — the autouse stub that stops ``compose`` spawning ``snakemake -n -p``
  in every test that happens to compose. One test opts back in per workflow module.
* :func:`dry_run` — the same ``snakemake -n -p``, taken inside the test worker and returning the
  PLAN TEXT rather than a four-character verdict. It lives here because the ``external`` marker is
  derived from fixture names, so a module-local planner is a snakemake run the marker cannot see.
* :func:`liulab_data` and :func:`stage_reference` — a throwaway genome **Data dir** for the session,
  and the prebuilt index a DAG build now looks up. Building a DAG resolves the genomeDir, which is
  what refuses a machine that has not built one before any job starts; the price is that planning a
  module is no longer free of the reference, and this is what pays it.
* :func:`write_fastq_gz` — the one synthetic-FASTQ writer (it was copied verbatim into 13 files).
  Its ``compresslevel`` default is **1**, not zlib's 9: the suite writes hundreds of throwaway
  fixtures whose compressed *size* nothing reads. A fixture that pins compressed bytes must pass its
  own level explicitly — see ``test_probe.py``'s ``_value_stable_fixture``, which owns its
  compressor because it owns a literal ``size_bytes``.
* :func:`registry_for` — a synthetic :class:`OnlistRegistry` backed by the generator's own pools.
* :data:`synth_10x_v3`, :data:`synth_bulk_pe`, :data:`synth_splitseq`, :data:`synth_smartseq3` —
  **session-scoped** read-only FASTQ directories and the ``(manifest, registry)`` built from each, for
  the four shapes the suite keeps rebuilding: barcoded, no-barcode, complex-geometry, and the plate
  (the one chemistry whose ``Sample`` is a cell).
* :data:`kb_probes` — every KB spec's own reads, probed once
  (``(spec id, read set) -> [WindowProbe]``).
* :data:`src_trees` — every ``.py`` under ``src/seqforge``, parsed once (``path -> ast.Module``).
* :data:`composed_plate` — one ``smartseq3`` plate, composed under the real wiring gate and planned
  once, for the three-part plate gate; it carries both the gate's verdict and the plan text, because
  the gate discards the text. :data:`composed_plate_se` is the same thing for the mate-less
  placement. Both run snakemake, so both NAMES are in :data:`_NEEDS_SNAKEMAKE` beside ``dry_run``.
* :func:`_one_command_tree` — the tree of commands behind every ``CliRunner.invoke``, built once in
  each worker rather than on every call.
* :func:`gate_that_must_not_run` — un-stub the gate for the one test that proves it is NOT reached.
  Not ``external``: it spawns nothing, and a counter makes that a mechanism rather than a promise.
* :func:`pytest_cmdline_main` — a bare ``pytest`` runs the whole suite ACROSS CORES, because
  nobody should have to remember a flag to avoid a minute of waiting. A run that names a path, a
  keyword or a marker is left exactly as it was typed.

**What may be shared is immutable products only.** The manifest, the registry and a directory
nothing writes into are safe; a *workspace* never is. ``seqforge/cache/`` makes resume implicit, so
a shared workspace would let a later test collect a cached ``Observation`` and pass for the wrong
reason. Every test still composes into its own ``tmp_path``.
"""

from __future__ import annotations

import ast
import gzip
import hashlib
import importlib
import itertools
import os
import re
import subprocess
import sys
import types
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import pytest
import typer.main
import typer.testing
import yaml

from time_limits import pytest_addoption as pytest_addoption
from time_limits import pytest_configure as pytest_configure
from time_limits import pytest_runtest_makereport as pytest_runtest_makereport

if TYPE_CHECKING:  # the count-matrix narrowing needs the names, not the import cost
    import anndata as ad
    from scipy.sparse import csr_matrix

from seqforge import __version__, kb
from seqforge.compose import core as compose_core
from seqforge.compose.core import ComposePlan
from seqforge.compose.gates import run_snakemake as _start_snakemake
from seqforge.io import OnlistRegistry
from seqforge.manifest import ExperimentInputs, ProcessingInputs, fill_manifest, fill_processing
from seqforge.manifest.hash import dataset_content_hash
from seqforge.models.dataset import DatasetManifest, FileInventoryItem, SampleGroup
from seqforge.models.evidenced import EvidencedTaxid
from seqforge.models.processing import ProcessingManifest
from seqforge.models.resolve import GateVerdict
from seqforge.pipeline import CONFIG_NAME
from seqforge.probe import probe_file
from seqforge.resolve import resolve_dataset
from seqforge.resolve.engine import Hypothesis
from seqforge.resolve.window import WindowProbe

#: ``(header, sequence, quality)`` — what a FASTQ record is, once the ``@`` and ``+`` are stripped.
Record = tuple[str, str, str]

#: Cheap by default; see the module docstring. ~5-8s across the suite, and no claim depends on it.
DEFAULT_COMPRESSLEVEL = 1

#: What :data:`kb_probes` hands back: ``(KB spec id, read set)`` -> the probes a scorer sees for that
#: technology in that sequencing configuration. The maximal set is keyed ``full``, so ``probes[id,
#: "full"]`` is what a caller asking "this spec's own reads" wants, and ``probes["bulk-rnaseq", "se"]``
#: is a genuinely single-end deposit of the same chemistry.
KbProbes = dict[tuple[str, str], list[WindowProbe]]

#: What :data:`src_trees` hands back: every ``.py`` under ``src/seqforge`` -> its parsed AST.
SrcTrees = dict[Path, ast.Module]

#: Refuses the tests that make STAR ALIGN something, on the one platform whose STAR cannot (#345).
#:
#: Two independent defects in the ``osx-64`` bioconda build, and the first hides the second. STAR does
#: not exec ``--readFilesCommand``: it writes a shebang-less script into its own ``_STARtmp`` and execs
#: THAT, which works only where libc retries a failed exec through ``/bin/sh`` — glibc does, macOS does
#: not. Passing ``--sysShell /bin/bash`` writes the ``#!`` and gets past it, and then STAR maps
#: nothing: measured by hand outside pytest, on a fresh index, from a plain uncompressed FASTQ with no
#: ``--readFilesCommand`` anywhere, ``Number of input reads | 0`` — for 10 reads and for 20,000. It
#: opens the file correctly (a missing one still FATALs) and peeks EOF on the first byte. Not a path,
#: not the fifo, not libc++ mixing (a minimal ``ifstream`` + ``peek`` against this env's libc++ reads
#: it fine), and not Rosetta (the box is a real Intel i7).
#:
#: So this is NOT the invisible skip #333 is about. That one hid a claim NOBODY checked; this one is
#: checked on ``linux-64``, the only kind of machine this project ever maps on: by CI's external lane
#: on every pull request, or, for a test marked ``slow``, by ``pixi run test-slow`` on Linux, which
#: no CI job runs. What is skipped here is a broken aligner, named, on a platform that is a
#: development environment and not a target. The other ``external`` tests — the DAG and planning
#: ones — still run on macOS, because they do not make STAR align.
NO_STAR_ALIGNMENT_ON_MACOS = pytest.mark.skipif(
    sys.platform == "darwin",
    reason="STAR's osx-64 build reads 0 input reads and cannot spawn a readFilesCommand (#345); "
    "mapping runs on Linux: CI's external lane, or `pixi run test-slow` there for a slow test",
)


# --------------------------------------------------------------------------- #
# the whole suite never runs on one core
# --------------------------------------------------------------------------- #

#: The worker cap for a full-suite run, and it is a MEASURED number — see the comment on the ``test``
#: task in ``pyproject.toml``, which carries the sweep. Uncapped ``auto`` is slower on a big box than
#: this, because each worker pays the interpreter import and rebuilds every session-scoped fixture.
FULL_SUITE_WORKERS = 12

#: Distribution mode for an injected run. It behaves like the default for unmarked tests and groups
#: only the tests carrying an ``xdist_group`` mark, so a module with an expensive session fixture can
#: opt into building it once instead of once per worker.
FULL_SUITE_DIST = "loadgroup"

#: Options that mean "this invocation is not the whole suite", by pytest's own ``dest`` names. Any
#: one of them present and the args are left exactly as typed.
_SELECTORS = (
    "keyword",  # -k: a subset by name
    "markexpr",  # -m: a subset by marker
    "lf",  # --last-failed: the handful that just broke
    "failedfirst",  # --failed-first: same handful, reordered
    "maxfail",  # -x: unreliable across workers -- the ones in flight keep going
    "usepdb",  # --pdb: an interactive session is a session of one
)


def _is_the_whole_suite(config: pytest.Config) -> bool:
    """Is this invocation the entire suite — no path argument, or a path that IS the test root?

    ``args_source`` is pytest's own answer to "did a human name a path": it is ``ARGS`` only when one
    was given, and the configured ``testpaths`` otherwise. Spelling ``pytest tests`` by hand is the
    same run as spelling nothing, so that shape counts too; a node id (it carries ``::``) never does.
    """
    if config.args_source is not pytest.Config.ArgsSource.ARGS:
        return True
    roots = {str(p).rstrip("/") for p in config.getini("testpaths")}
    return bool(roots) and {a.rstrip("/") for a in config.args} == roots


def _addopts_markexpr(config: pytest.Config) -> str | None:
    """The `-m` that `addopts` passes on every run: it leaves out the slow lane, not a subset."""
    addopts: list[str] = config.getini("addopts")
    return next((value for flag, value in itertools.pairwise(addopts) if flag == "-m"), None)


@pytest.hookimpl(tryfirst=True)
def pytest_cmdline_main(config: pytest.Config) -> None:
    """Give a full-suite run its workers, so no one has to remember to ask for them.

    The suite takes ~56s on one core and ~13s across twelve, and the whole difference used to hang on
    an agent typing the parallel verb rather than the bare one. A guard that REFUSED the serial run
    would still cost a retry, so this does not refuse anything: it fills in the flags the parallel
    verb passes explicitly, and only when the invocation is the whole suite.

    A targeted run is left alone on purpose — spinning up twelve workers to run three tests costs
    more than it saves, and the selector is what makes a targeted run targeted.

    ``pytest_load_initial_conftests`` is the hook this would ideally use (it can rewrite ``args``
    before anything parses them), but pytest does not call it for a ``conftest.py`` at all — only for
    installed plugins. This one is called, and early enough: xdist turns ``numprocesses`` into
    ``tx`` in its own ``pytest_cmdline_main``, and ``tryfirst`` in a conftest registered after it runs
    first. Returning ``None`` lets the rest of the chain run, which is what actually starts the
    session.

    The worker guard is not optional. An xdist worker re-enters this same hook with ``numprocesses``
    reset to ``None``, so without it every worker would fork twelve more.
    """
    if hasattr(config, "workerinput"):
        return
    if not _is_the_whole_suite(config):
        return
    if any(getattr(config.option, dest, None) for dest in _SELECTORS if dest != "markexpr"):
        return
    if config.option.markexpr and config.option.markexpr != _addopts_markexpr(config):
        return
    if config.option.capture == "no":  # -s: output a human is watching, and workers interleave it
        return
    if getattr(config.option, "numprocesses", None) is not None:
        return  # an explicit -n, including -n 0, is a decision -- honour it
    if config.pluginmanager.is_blocked("xdist"):
        return  # -p no:xdist is the same decision, spelled the other way
    if not config.pluginmanager.hasplugin("xdist"):
        print(
            "conftest: pytest-xdist is not installed, so this full-suite run is serial and will "
            "take about a minute instead of about ten seconds. Install it, or name a single test "
            "file to keep the loop short.",
            file=sys.stderr,
        )
        return

    config.option.numprocesses = "auto"
    config.option.maxprocesses = FULL_SUITE_WORKERS
    if config.option.dist == "no":
        config.option.dist = FULL_SUITE_DIST


# --------------------------------------------------------------------------- #
# the prebuilt index every DAG build now looks up
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="session", autouse=True)
def liulab_data(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """A throwaway liulab-genome **Data dir**, exported for this session and every subprocess of it.

    Autouse, and a temporary directory rather than the machine's own ``LIULAB_DATA``, which is the
    half that matters: the suite writes registrations and index records under whatever this names,
    and a developer's real references are not ours to write into. Nothing is built until something
    asks — see :func:`stage_reference` — so a session that plans nothing pays one ``mkdir``.

    It also wraps ``wiring_gate`` so the gate stages the reference its own config names. The gate is
    reached from inside ``compose``, where no caller can get between, and it BUILDS a DAG, which is
    now the moment the genomeDir is looked up. Wrapping here rather than in ``real_wiring_gate``
    covers the session-scoped composed-plate fixtures too, which compose under the real gate and
    are built before any function-scoped fixture applies. The autouse stub below replaces this
    wrapper wholesale for every test that did not ask to spawn, so nothing is staged for them.
    """
    from seqforge.compose import gates

    root = tmp_path_factory.mktemp("liulab-data")
    real = gates.wiring_gate

    def staged(pipeline_dir: Path, plan: ComposePlan) -> GateVerdict:
        stage_reference(pipeline_dir)
        return real(pipeline_dir, plan)

    patch = pytest.MonkeyPatch()
    patch.setenv("LIULAB_DATA", str(root))
    patch.setattr(gates, "wiring_gate", staged)
    yield root
    patch.undo()


@pytest.fixture(scope="session", autouse=True)
def _gate_plans_in_this_worker() -> Iterator[None]:
    """The product's gate plans inside the worker, for the session and every test in it.

    :func:`_snakemake_in_this_worker` stands in for the one call that starts the program. No start
    of ``snakemake`` fits a test's time limit on every machine, and the gate reads the same three
    things back either way: the exit status and both streams. Session-scoped for the reason
    :func:`liulab_data` is: the composed-plate fixtures run the real gate before any
    function-scoped fixture applies. The one test that proves the program's own command line takes
    :func:`snakemake_program`, which puts the real start back for that test alone.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("seqforge.compose.gates.run_snakemake", _snakemake_in_this_worker)
        yield


def _samtools_from_pysam(
    real: Callable[..., str],
) -> Callable[..., str]:
    """``ExternalTool.run``, with ``samtools faidx`` served by pysam and everything else untouched.

    Preparing an assembly runs three binaries — ``samtools faidx``, ``faToTwoBit``, ``twoBitInfo``.
    Two of them are ordinary dependencies of every environment here; **``samtools`` is declared in
    the ``star`` feature alone**, deliberately, so the unit lane does not have it. A fixture that
    needed it would put an external binary in the lane whose entire point is not having one, which
    is the split :func:`test_every_gate_on_an_external_binary_carries_the_marker` exists to hold.

    So the one call that needs it is answered by pysam, which IS samtools — the same htslib, linked
    into a library the unit lane already depends on — rather than stubbed. The `.fai` is real, and
    the completion record that pins it is written over a file that genuinely indexes the FASTA.

    ``ExternalTool.run`` is upstream's own seam and is documented as such: ``run_to`` goes back out
    through ``run`` rather than around it to ``_execute`` precisely so that patching this one method
    "catches every invocation this package makes, by either adapter". Patching here rather than
    passing a stand-in is not a workaround for the absence of a ``tool=`` argument on the
    registration — it is the mechanism upstream points at, and it is the same abstract seam
    :class:`~genome.external.RecordingTool` fills for the two index builds below.
    """

    def run(
        tool: Any, args: Sequence[str], *, cwd: Path | None = None, capture: bool = True
    ) -> str:
        argv = [str(arg) for arg in args]
        if tool.name == "samtools" and argv[:1] == ["faidx"]:
            import pysam

            pysam.faidx(*argv[1:])
            return ""
        return real(tool, argv, cwd=cwd, capture=capture)

    return run


@cache
def _stand_up(assembly: str, annotation: str) -> None:
    """Register ``assembly`` with ``annotation`` under the session's Data dir, both indexes built.

    Through liulab-genome's own API and never by writing its layout by hand — a fixture that laid
    out an index directory itself would be this repo reimplementing the package whose whole job that
    is, and it would go stale the moment upstream moved a record. A one-chromosome FASTA and a
    one-exon GTF, so an assembly the suite plans against costs kilobytes and no download; the
    ``RecordingTool`` stand-in is upstream's documented seam for a build that must write its
    completion record without running the aligner, which is exactly what a plan needs and all it
    needs. Both a STAR and a chromap index, unconditionally, because which one a module looks up is
    not a fact the config carries and building the unused one costs a fraction of a second.

    The registration's own three binaries are the other half, and :func:`_samtools_from_pysam` is
    where that is argued. It REFUSES rather than staging nothing if one is genuinely unavailable: a
    fixture that quietly staged no reference would surface much later as a DAG build failing to
    resolve an index, which reads like the module's bug and is this function's.
    """
    from genome import Genome
    from genome.external import ExternalTool, RecordingTool, ToolNotFoundError

    root = Path(os.environ["LIULAB_DATA"])
    fasta, gtf = root / f"{assembly}.fa", root / f"{assembly}.gtf"
    fasta.write_text(">chrI\n" + "ACGT" * 200 + "\n")
    gtf.write_text('chrI\ttest\texon\t1\t100\t.\t+\t.\tgene_id "g1"; transcript_id "t1";\n')
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(ExternalTool, "run", _samtools_from_pysam(ExternalTool.run))
            Genome(assembly, path_or_url=fasta, progressbar=False).annotations.register_path(
                gtf, name=annotation
            )
            genome = Genome(assembly, progressbar=False)
            genome.build_star_index(gtf=annotation, tool=RecordingTool("STAR", version="2.7.11b"))
            genome.build_chromap_index(tool=RecordingTool("chromap", version="0.2.6"))
    except ToolNotFoundError as absent:
        raise RuntimeError(
            f"cannot stage a reference for {assembly!r}/{annotation!r}, so no plan can be taken "
            f"against it: {absent}. Preparing an assembly needs `faToTwoBit` and `twoBitInfo`, "
            f"which are dependencies of every environment here; `samtools faidx` is answered by "
            f"pysam so that the unit lane never needs the binary."
        ) from absent


def stage_reference(pipeline_dir: Path) -> None:
    """Make the index the config in ``pipeline_dir`` names resolvable, before a DAG is built over it.

    Every mapping module looks its genomeDir up in a ``params:`` callable, which snakemake expands
    while BUILDING the DAG — that is the point of the arrangement, since a machine with no prebuilt
    index is then refused before any job starts rather than after the first mapping job has begun.
    The cost is that a dry run is no longer free of the reference: planning a module now needs the
    index its config names to exist, which it did not when the lookup sat inside a ``run:`` block.

    Derived from the composed ``config.yaml`` rather than from a list of assemblies kept here, so a
    test that plans against a new assembly needs no edit and cannot fail with a message about
    something other than its own subject. Cached on the pair, so a session pays each once.
    """
    genome = yaml.safe_load((pipeline_dir / CONFIG_NAME).read_text())["genome"]
    _stand_up(genome["assembly"], genome["annotation"])


# --------------------------------------------------------------------------- #
# the wiring gate: paid once per workflow module, not once per compose
# --------------------------------------------------------------------------- #


#: Fixture names that mean "do not stub ``wiring_gate`` for this test".
_UNSTUBS_THE_GATE = frozenset({"real_wiring_gate", "gate_that_must_not_run", "snakemake_program"})

#: Fixture names that mean "this test needs ``snakemake``" — which is what ``external`` is ABOUT.
#: The two sets are deliberately different; see :func:`pytest_collection_modifyitems`.
#:
#: Needs, not starts: only ``snakemake_program`` starts the program, in a test marked ``slow``, and
#: every other plan, the product gate's included, is taken inside the worker
#: (:func:`_snakemake_in_this_worker`). A machine without snakemake can do neither, so the set is
#: the same whichever way a fixture runs it.
#:
#: ``composed_plate`` and its single-end sibling are here for the same reason ``dry_run`` is: each is
#: a *product* of a ``snakemake -n -p``, and a fixture that takes one has to be visible to the marker
#: whether the test reading it thinks of itself as a snakemake test or not.
_NEEDS_SNAKEMAKE = frozenset(
    {"real_wiring_gate", "snakemake_program", "dry_run", "composed_plate", "composed_plate_se"}
)


@pytest.fixture(scope="session", autouse=True)
def _one_command_tree() -> Iterator[None]:
    """Build an app's command tree once in each worker.

    ``CliRunner.invoke`` builds the whole tree again on every call, about 60 ms for this app, and the
    unit lane calls it some 500 times. The tree is what the app declares at import, so every call gets
    the same one, and a callback still looks its names up when it runs.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(typer.testing, "_get_command", cache(typer.main.get_command))
        yield


@pytest.fixture(autouse=True)
def _no_wiring_gate(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub ``wiring_gate`` unless a test asks for the real one.

    ``run_wiring_gate: bool = True`` makes a 1.49s ``snakemake -n -p`` subprocess the default, so
    every test that composes anything re-proves a fact about a hand-written ``.smk`` module rather
    than about its own inputs. It was spawned ~41 times and only four of those spawns had a consumer
    — all four on ``map/starsolo``, which left ``map/star`` and ``map/chromap`` spawned dozens of
    times and asserted on never.

    Patching the module ATTRIBUTE rather than flipping the default is what reaches the CLI-driven
    callers: ``compose.core`` imports ``wiring_gate`` inside the function body, so every path — the
    ``run`` verb, the fingerprint spine — resolves it here at call time.

    **A module- or session-scoped fixture is built before this applies**, so it composes under the
    session's real gate unless it says otherwise. One that does not want the spawn builds inside
    :func:`no_wiring_gate`; the report workspace once spawned ``snakemake`` from the unit lane this
    way, and its build was the gate for most of its time.
    """
    if _UNSTUBS_THE_GATE & set(request.fixturenames):
        return
    monkeypatch.setattr("seqforge.compose.gates.wiring_gate", _skipped_gate)


def _skipped_gate(pipeline_dir: Path, plan: ComposePlan) -> GateVerdict:
    """The verdict a stubbed gate returns: planned nothing, spawned nothing."""
    return GateVerdict(
        status="skip", reason=["stubbed by `_no_wiring_gate`; this test did not ask to spawn"]
    )


@contextmanager
def no_wiring_gate() -> Iterator[None]:
    """:func:`_no_wiring_gate`'s stub, for a fixture scoped wider than one test."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("seqforge.compose.gates.wiring_gate", _skipped_gate)
        yield


@pytest.fixture(autouse=True)
def _no_labdata_store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Every test sees no labdata or labpaper store unless it installs one.

    ``fetch_records`` reads the store first, and ``labdata.open_store`` / ``labpaper.open_paper_store``
    find stores through environment variables or per-user pointer files. On a machine that has
    configured either, a test would read real stores instead of its own fixture.
    """
    import labdata
    import labpaper.paths
    from labdata.exceptions import StoreNotConfiguredError

    def unconfigured(root: object = None) -> object:
        raise StoreNotConfiguredError("store not configured (stubbed by `_no_labdata_store`)")

    monkeypatch.setattr(labdata, "open_store", unconfigured)
    monkeypatch.delenv("LABPAPER_ROOT", raising=False)
    monkeypatch.setattr(labpaper.paths, "pointer_path", lambda: tmp_path / "no-labpaper.toml")


@dataclass
class StubStore:
    """A labdata store holding records as text, one per accession, that logs each ``raw`` call.

    ``experiments`` maps a deposit to the experiments under it. An accession missing from it raises
    ``NotFound``; a text missing from ``texts`` raises ``NotMirrored`` naming it, as the real store does.
    """

    experiments: dict[str, list[str]]
    texts: dict[str, str]
    raw_calls: list[list[str]]
    #: The parsed store marker, as the real store's ``settings`` is: ``build`` names the build read.
    settings: dict[str, Any] = field(default_factory=lambda: {"build": "stub-build"})

    def experiments_for(self, accession: str, *, partial: bool = False) -> list[Any]:
        from labdata.exceptions import NotFound

        assert not partial, "a partial walk would mix stored and live records"
        if accession not in self.experiments:
            raise NotFound(f"no snapshot lists {accession}")
        return [types.SimpleNamespace(accession=a) for a in self.experiments[accession]]

    def raw(self, accessions: Sequence[str]) -> dict[str, Any]:
        from labdata.exceptions import NotMirrored

        asked = sorted(set(accessions))
        self.raw_calls.append(asked)
        missing = [a for a in asked if a not in self.texts]
        if missing:
            raise NotMirrored(f"the store does not hold {', '.join(missing)}")
        return {a: types.SimpleNamespace(text=self.texts[a], content_hash="") for a in asked}


def stub_store(deposit: str, sra: str, bioproject: str) -> StubStore:
    """A store holding ``deposit`` as the two ``efetch`` replies, split into stored records.

    The split is the store's own: one ``EXPERIMENT_PACKAGE`` per experiment, and each BioProject in
    the bulk dump's ``<Package><Project>`` shape, which holds the same children ``efetch`` puts under
    ``<DocumentSummary>``.
    """
    from xml.etree import ElementTree

    def text(element: ElementTree.Element) -> str:
        return ElementTree.tostring(element, encoding="unicode")

    texts: dict[str, str] = {}
    experiments: list[str] = []
    for package in ElementTree.fromstring(sra).iter("EXPERIMENT_PACKAGE"):
        accession = package.find("EXPERIMENT").get("accession")  # type: ignore[union-attr]
        experiments.append(str(accession))
        texts[str(accession)] = text(package)
    for summary in ElementTree.fromstring(bioproject).iter("DocumentSummary"):
        accession = summary.find(".//ArchiveID").get("accession")  # type: ignore[union-attr]
        package = ElementTree.Element("Package")
        project = ElementTree.SubElement(package, "Project")
        project.extend(list(summary))
        texts[str(accession)] = text(package)
    return StubStore(experiments={deposit: experiments}, texts=texts, raw_calls=[])


#: The pilot deposit's two ``efetch`` replies, as committed.
PILOT_XML = {
    db: (Path(__file__).parent / "fixtures" / "archive" / f"PRJNA1027859.{db}.xml").read_text()
    for db in ("sra", "bioproject")
}


@pytest.fixture
def stored_pilot(monkeypatch: pytest.MonkeyPatch) -> StubStore:
    """The pilot deposit, held by a stub store that ``labdata.open_store`` now returns."""
    import labdata

    store = stub_store("PRJNA1027859", **PILOT_XML)
    monkeypatch.setattr(labdata, "open_store", lambda root=None: store)
    return store


@pytest.fixture
def real_wiring_gate() -> None:
    """Opt back in: the product's gate runs, and plans in the worker (see
    :func:`_gate_plans_in_this_worker`)."""
    return None


@pytest.fixture
def snakemake_program(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The product's gate, starting the ``snakemake`` program as it does outside this suite.

    The one way a test starts the program, for the one test that proves the gate's command line.
    No start fits the per-test limit on every machine, so that test must be marked ``slow``, and
    this fails any test that is not.
    """
    if not request.node.get_closest_marker("slow"):
        pytest.fail(
            "a test that starts the `snakemake` program must be marked `slow`: no start of it fits "
            "the per-test time limit on every machine"
        )
    monkeypatch.setattr("seqforge.compose.gates.run_snakemake", _start_snakemake)


@pytest.fixture
def gate_that_must_not_run(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Un-stub ``wiring_gate`` for a test whose whole claim is that the gate never runs.

    Needed because ``real_wiring_gate`` used to mean two things at once — "do not stub the gate" and
    "spawn ``snakemake``" — and ``external`` is only ever about the second. A test that un-stubs the
    gate and then passes ``run_wiring_gate=False`` spawns nothing and has no business being dropped
    from ``test-fast``.

    The "and then never runs it" half is a **mechanism, not a promise**: the real gate is installed
    behind a counter, and reaching it turns the run red at teardown. Without that, this fixture would
    be a second hand-written claim about what a test does — the exact thing deriving the marker from
    fixture names exists to avoid.

    Precisely: pytest renders a teardown failure as an ERROR against the test rather than as a FAIL,
    so the test itself still reads "passed" in the dot line. The run is non-zero either way, which is
    what matters; do not go looking for a red F.
    """
    from seqforge.compose import gates

    real = gates.wiring_gate
    calls: list[Path] = []

    def counted(pipeline_dir: Path, plan: ComposePlan) -> GateVerdict:
        calls.append(pipeline_dir)
        return real(pipeline_dir, plan)

    monkeypatch.setattr("seqforge.compose.gates.wiring_gate", counted)
    yield
    assert not calls, (
        f"this test takes `gate_that_must_not_run` but reached the real gate ({calls}); it spawns "
        "`snakemake` and must take `real_wiring_gate` instead, so it is marked `external`"
    )


#: The machine width every dry run here is planned at, unless a test names its own. Passing one at
#: all is mandatory now: a module may declare a rule's threads relative to the run — the plate-wide
#: counter takes the width less one — and snakemake refuses to build a DAG that reads a core count
#: nobody supplied.
#:
#: SIXTEEN rather than the one the compose gate plans at, because snakemake CLAMPS every declared
#: figure down to the cores it is given. A narrower plan renders every rule's threads as the same
#: number, and no assertion could then tell a module's own figure from the clamp — which is exactly
#: what the tests reading a rendered `--threads` are for. Sixteen clears every figure a shipped
#: module declares and is not equal to any of them.
DRY_RUN_CORES = 16


class DryRun(Protocol):
    """What :func:`dry_run` hands back. A Protocol, because the ``plan`` argument is OPTIONAL and
    ``Callable[...]`` cannot say so — spelling it ``Callable[..., str]`` erases both parameters and
    leaves the three call sites with no signature to check at all."""

    def __call__(
        self,
        directory: Path,
        plan: ComposePlan | None = None,
        *,
        refused: bool = False,
        cores: int = DRY_RUN_CORES,
        argv: Sequence[str] = (),
        stage: bool = True,
    ) -> str: ...


def snakemake_dry_run(
    directory: Path,
    plan: ComposePlan | None = None,
    *,
    refused: bool = False,
    cores: int = DRY_RUN_CORES,
    argv: Sequence[str] = (),
    stage: bool = True,
) -> str:
    """``snakemake -n -p`` over a composed run directory, returning the PLAN TEXT.

    The one planner. It is a module-level function rather than only a fixture body because two
    fixtures want it — the per-test :func:`dry_run` and the session-scoped :func:`composed_plate` —
    and a second copy of the argv is the copy that comes to disagree about which flags a plan is
    taken under. Both fixture NAMES are in :data:`_NEEDS_SNAKEMAKE`, so the marker still follows
    the fixture and never this function.

    **The plan is taken inside the test worker**, by :func:`_snakemake_in_this_worker`, and not by
    starting the ``snakemake`` command. Starting it cost every plan a fresh interpreter and
    snakemake's import, which was about half of a test's time limit before any planning began; a
    worker now imports snakemake once. The product's gate plans the same way here, and the command
    itself is covered by the one ``slow`` test that takes :func:`snakemake_program`.

    Pass ``plan`` to run against a throwaway ``_replica`` (source inputs stood in, tree removed
    afterwards) — the gate's own arrangement. Omit it to run against ``directory`` exactly as the
    caller left it, for the tests that mutate ``units.tsv`` and stage their own inputs.

    Whichever it runs against, :func:`stage_reference` goes first: building a DAG now resolves the
    genomeDir, so a plan needs the index its config names on disk. ``stage=False`` skips it, for a
    plan whose subject is an assembly this machine has not registered.

    Pass ``refused=True`` for a directory a module is supposed to REFUSE to plan, and get the output
    back to assert the reason on. The exit code is asserted either way and in both directions: a
    module whose refusal quietly stopped firing would otherwise read as a passing test, which is the
    failure mode a "the DAG cannot be built" assertion has if it only checks that a string is
    absent. Snakemake reports an `InputFunctionException` on *stdout*, so the return value is what a
    caller must match against, not `stderr`.

    Pass ``cores`` for a plan taken at a DIFFERENT machine width — the one argument a rule declaring
    a width relative to the run is a function of — and ``argv`` for anything else the plan is to be
    taken under, which today is the thread override. Both default to what every other caller wants,
    so a test states a width only when the width is its subject.
    """
    import shutil

    from seqforge.compose.gates import _replica

    target = _replica(directory, plan) if plan is not None else directory
    if stage:
        stage_reference(target)
    try:
        proc = _snakemake_in_this_worker(
            [
                "-d",
                str(target),
                "-s",
                str(target / "Snakefile"),
                "-n",
                "-p",
                "--cores",
                str(cores),
                *argv,
            ]
        )
        if refused:
            assert proc.returncode != 0, f"this plan was supposed to be refused:\n{proc.stdout}"
            return proc.stdout + proc.stderr
        assert proc.returncode == 0, proc.stderr
        # ...and every slot the rendered commands read RESOLVED. A `shell:` naming `{params.x}` on a
        # rule that declares no `x` does not fail a dry run: snakemake substitutes the repr of an
        # `AttributeGuard`, which only raises when the job runs. So a plan is green, the argv reads
        # plausibly, and the aligner is handed `<snakemake.iocontainers.AttributeGuard object at ...>`
        # on a compute node. Asserted here rather than in a test, because it is a property of every
        # plan this suite takes and the planner is the one place they all pass through.
        assert "AttributeGuard" not in proc.stdout, (
            "a rendered command names a `params:`/`input:` slot its rule never declared:\n"
            + "\n".join(ln for ln in proc.stdout.splitlines() if "AttributeGuard" in ln)
        )
        return proc.stdout + proc.stderr
    finally:
        if plan is not None:
            shutil.rmtree(target, ignore_errors=True)


def _snakemake_in_this_worker(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """``snakemake <args>`` run inside this process, handing back what a spawn of it would have.

    ``snakemake.cli.main`` is what the ``snakemake`` command calls, and all it calls, so the
    arguments are parsed, the DAG is built and the plan is printed by the command's own code. What
    a worker no longer pays is the start: it imports snakemake once
    (:func:`pytest_collection_finish`), where every spawn imported it again.

    Three things stand in for the process a spawn had to itself. Snakemake prints a plan through a
    log handler it binds to ``sys.stdout`` as the run begins, so both streams are redirected for the
    run. ``main`` always ends in ``sys.exit``, so that exit is caught for its code — and a ``main``
    that returned instead fails here, rather than reading as a plan that passed. And ``sys.argv`` is
    the command's for the run, because snakemake prints it in the plan's header, where pytest's own
    arguments (a ``-k`` expression, say) would sit inside a text that tests search.
    :func:`_snakemake_state_put_back` is the fourth, and the one a later test depends on.
    """
    import contextlib
    import io

    from snakemake import cli  # type: ignore[import-untyped]

    command = ["snakemake", *args]
    out, err = io.StringIO(), io.StringIO()
    with (
        _snakemake_state_put_back(),
        _a_hung_plan_fails(),
        contextlib.redirect_stdout(out),
        contextlib.redirect_stderr(err),
    ):
        sys.argv = command
        with pytest.raises(SystemExit) as stopped:
            cli.main(command[1:])
    code = stopped.value.code
    # The interpreter's own reading of an exit: nothing is success, a number is itself, and a
    # message is a failure.
    returncode = code if isinstance(code, int) else int(code is not None)
    return subprocess.CompletedProcess(command, returncode, out.getvalue(), err.getvalue())


#: The most seconds one plan may take where no test's own time limit is running.
PLAN_DEADLINE = 300.0


@contextmanager
def _a_hung_plan_fails() -> Iterator[None]:
    """Fail a plan that never returns, where nothing else would.

    A spawned plan had a deadline of its own. Inside the worker, a test's time limit ends a hung
    plan, but a ``slow`` test has no limit, and its plan would hang the run. So when no timer is
    running, this sets one for the plan. When one is running, the test's limit is the nearer
    deadline and this does nothing.

    The handler is left in place afterwards and goes quiet: an alarm can arrive after its timer
    was switched off, and with no handler that alarm would end the process.
    """
    import signal

    if signal.getitimer(signal.ITIMER_REAL)[0]:
        yield
        return
    planning = True

    def overdue(signum: int, frame: types.FrameType | None) -> None:
        if planning:
            pytest.fail(f"a snakemake plan was still running after {PLAN_DEADLINE:g} s")

    signal.signal(signal.SIGALRM, overdue)
    signal.setitimer(signal.ITIMER_REAL, PLAN_DEADLINE)
    try:
        yield
    finally:
        planning = False
        signal.setitimer(signal.ITIMER_REAL, 0)


@contextmanager
def _snakemake_state_put_back() -> Iterator[None]:
    """Put back what one snakemake run inside this process changes about the process.

    A spawned ``snakemake`` took its state with it when it exited. A run in the worker leaves it
    for the next test, and every item here was measured as changed by planning a shipped module:

    * **The namespace of** ``snakemake.workflow``. Snakemake executes a Snakefile in that module's
      own globals, so each name one workflow defines is still defined when the next is read. This
      is the one that turns a red test green: a module that lost an import would go on planning
      on any worker where an earlier test's module had brought the name in.
    * ``sys.path``, which gains each Snakefile's directory.
    * The SIGTERM handler, which is left bound to the finished run's job scheduler.
    * The snakemake logger's level. Its handlers snakemake removes itself. The logger is also
      kept from propagating for the run, so a plan is the text handed back and not a second copy
      in pytest's captured log.
    * ``sys.argv`` and the working directory, which the caller and snakemake set for the run.
    * The run's source-cache directory, which snakemake never removes itself: it leaves that to
      the interpreter, and a spawn's interpreter exited. Here the workflow outlives its run, so
      the directory would go whenever the collector reached it — in some later test, with a
      ``ResourceWarning`` that this suite turns into that test's error.

    Not put back, because nothing reads them across plans: the modules snakemake imports, which
    are the point, and its value caches, which are keyed by a path or by the run's own objects.
    """
    import logging
    import signal

    # Read from `sys.modules` and not imported here. The caller's `snakemake.cli` has imported it,
    # and it cannot be the first of snakemake's modules a process imports: it and `snakemake.api`
    # import each other, and only the order the command's own entry point takes resolves.
    namespace = vars(sys.modules["snakemake.workflow"])
    logger = logging.getLogger("snakemake.logging")
    defined, path, argv, cwd = dict(namespace), list(sys.path), sys.argv, Path.cwd()
    sigterm, level, propagate = signal.getsignal(signal.SIGTERM), logger.level, logger.propagate
    logger.propagate = False
    try:
        yield
    finally:
        workflow = namespace.get("workflow")
        namespace.clear()
        namespace.update(defined)
        sys.path[:] = path
        sys.argv = argv
        os.chdir(cwd)
        if signal.getsignal(signal.SIGTERM) is not sigterm:
            signal.signal(signal.SIGTERM, sigterm)
        logger.setLevel(level)
        logger.propagate = propagate
        if workflow is not None and workflow.sourcecache.runtime_cache is not None:
            workflow.sourcecache.runtime_cache.cleanup()


@pytest.fixture
def dry_run() -> DryRun:
    """:func:`snakemake_dry_run`, as the fixture the ``external`` marker can see.

    A *fixture*, not a module-local helper, and that is the whole point. ``wiring_gate`` returns a
    four-character verdict while holding the plan text, so every test that wanted the plan re-spawned
    through a private ``_dry_run`` in the compose tests — invisible to
    :func:`pytest_collection_modifyitems`, which is how two tests that shell out to ``snakemake`` came
    to be selected by ``test-fast``. Requesting this fixture IS the snakemake run, so the marker
    follows — in the worker now, and a machine without snakemake can no more import it than start it.
    """
    return snakemake_dry_run


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """A test is ``external`` iff it RUNS a tool we do not own — a fixture it took, not a claim.

    Derived from fixture names rather than written down, for the same reason the KB collects its own
    test ids: a hand-maintained list of external tests goes stale silently, and the staleness shows up
    as ``test-fast`` quietly running snakemake where nobody meant it to.

    ``_NEEDS_SNAKEMAKE`` is deliberately not ``_UNSTUBS_THE_GATE``. Keying on "asked for the real
    gate" was close enough to be wrong in both directions: ``_dry_run`` spawned ``snakemake`` with no
    fixture at all (so ``test-fast`` hard-failed on a machine without it, which is the exact thing
    ``test-fast`` exists to avoid), while a test that un-stubs the gate only to prove it is never
    called was dropped from ``test-fast`` for a subprocess it does not run.
    """
    for item in items:
        if _NEEDS_SNAKEMAKE & set(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.external)


#: Libraries whose first import, in a fresh environment, takes a large share of one test's time
#: limit: the BAM reader, the two PDF readers and the workbook reader. The code imports each where
#: it reads a file, so whichever test a worker ran first would pay it.
_COLD_IMPORTS = ("pysam", "pymupdf", "openpyxl", "pypdf")


def pytest_collection_finish(session: pytest.Session) -> None:
    """Import the slow-to-import libraries once the selection is known, where no test's limit pays.

    A plan is taken inside the worker (:func:`_snakemake_in_this_worker`), so a worker imports
    snakemake once and not once per plan. Left to the first plan, that one import would be charged
    to whichever test a worker happened to be handed first, and it is a large share of what one
    test is allowed. Paid here it is what importing ``seqforge`` at the top of this file already
    is: a cost of starting the process, which ``suite_budget`` counts and no single test owns. The
    same holds for :data:`_COLD_IMPORTS`.

    Snakemake only when a selected test runs it, so the lanes that drop the externals never import
    it, and nothing for ``--collect-only``, which runs no test.
    """
    if session.config.option.collectonly:
        return
    for name in _COLD_IMPORTS:
        importlib.import_module(name)
    # PyArrow lazily imports pandas on its first ``Table.from_pylist`` call; pre-import it only
    # when a collected test module actually uses ``labpaper``.
    if "labpaper" in sys.modules:
        importlib.import_module("pandas")
    if any(_NEEDS_SNAKEMAKE & set(getattr(item, "fixturenames", ())) for item in session.items):
        importlib.import_module("snakemake.cli")


def write_fastq_gz(
    path: Path,
    records: Sequence[str] | Sequence[Record],
    *,
    prefix: str = "SIM",
    desc: str = "",
    compresslevel: int = DEFAULT_COMPRESSLEVEL,
) -> None:
    """Write ``records`` as gzipped FASTQ.

    ``records`` is either bare sequences — headered ``@<prefix>:<i>`` with an all-``I`` quality
    string, the shape almost every caller wants — or full ``(header, seq, qual)`` triples for the
    fixtures that care about read names or quality encodings. ``desc`` appends a space-separated
    description to a generated header (a real Illumina header has one; a slicer must preserve it).

    This is ``gzip.open`` semantics deliberately, not the reproducible writer in
    ``kb.generate``: the byte-stable one omits the filename from the gzip header, which moves the
    compressed size, and ``test_probe.py`` pins that size against a literal.
    """
    with gzip.open(path, "wt", compresslevel=compresslevel) as fh:
        for i, record in enumerate(records):
            if isinstance(record, str):
                name = f"{prefix}:{i} {desc}" if desc else f"{prefix}:{i}"
                header, seq, qual = name, record, "I" * len(record)
            else:
                header, seq, qual = record
            fh.write(f"@{header}\n{seq}\n+\n{qual}\n")


def registry_for(spec: kb.Spec, *, seed: int = 0, pool_size: int = 64) -> OnlistRegistry:
    """A synthetic registry whose registry-names are backed by the generator's barcode pools.

    Offline: the reads a test writes are drawn from these pools, so the whitelist signal fires
    without touching the shipped multi-million-barcode onlists.
    """
    pools = kb.build_pools(spec, seed=seed, pool_size=pool_size)
    reg = OnlistRegistry(offline=True)
    for alias, ref in spec.onlists.items():
        if alias in pools:
            reg.register_synthetic(ref.registry, pools[alias])
    return reg


def real_cbs(n: int, onlist: str = "3M-february-2018") -> list[str]:
    """``n`` real barcodes from a SHIPPED whitelist (default ``3M-february-2018``, the 3' v3 list),
    spread across the sorted list so early bases stay diverse.

    For the paths that drive the REAL registry rather than a synthetic one: random CBs would miss the
    shipped whitelist, and F1b would then refuse the v3 run as barcode-absent. Real CBs make it hit,
    as real data does. Naming the list is what lets a test put a library on the *right* whitelist and
    then check that every other shipped list — not just the ones a synthetic registry bothered to
    register — declines it.
    """
    from seqforge.io import DEFAULT_REGISTRY
    from seqforge.io.onlist import PackedOnlist, unpack_barcodes

    packed = DEFAULT_REGISTRY.packed(onlist)
    step = max(1, packed.codes.shape[0] // n)
    return unpack_barcodes(PackedOnlist(packed.width, packed.codes[::step][:n]))


def range_server(
    blobs: dict[str, bytes], *, status: int = 206, known_total: bool = True
) -> Callable[..., object]:
    """A fake ``requests.get`` that serves a 206 Range slice of ``blobs[url]`` with a Content-Range.

    Honors ``Range: bytes=0-N`` exactly as ENA does, so a bounded read returns a bounded prefix and the
    206's ``Content-Range: .../TOTAL`` carries the true file size. ``status=200`` simulates a host that
    ignores Range and hands back the whole file — the case ``_range_get`` must refuse.

    ``known_total=False`` answers ``bytes 0-N/*``, which a server sends when it is streaming and does
    not know the length. That is the one shape in which the total is genuinely unavailable, so it is
    the only way to reach the caller's fall back to bytes-read; a numeric total can never exercise it.

    It lives here, not in ``test_io_remote.py``, because ``test_observation_sources.py`` also needs it
    and a test file importing another test file's private helper is a seam being routed around.
    """

    def fake_get(
        url: str,
        headers: dict[str, str] | None = None,
        timeout: object = None,
        stream: object = None,
    ) -> object:
        data = blobs[url]
        match = re.search(r"bytes=0-(\d+)", (headers or {}).get("Range", ""))
        chunk = data[: int(match.group(1)) + 1] if match else data
        total = str(len(data)) if known_total else "*"
        return types.SimpleNamespace(
            status_code=status,
            content=chunk,
            headers={"Content-Range": f"bytes 0-{max(0, len(chunk) - 1)}/{total}"},
            close=lambda: None,
        )

    return fake_get


@dataclass(frozen=True)
class SynthDataset:
    """A built synthetic dataset: where its reads are, and what resolving them produced.

    Everything on it is read-only. ``dir`` is a session directory no test may write into; the
    manifest and registry are immutable products. A test that needs to vary the manifest takes a
    ``model_copy``, and a test that needs a workspace uses its own ``tmp_path``.
    """

    tech: str
    dir: Path
    paths: tuple[Path, ...]
    manifest: DatasetManifest
    registry: OnlistRegistry


def build_synth_dataset(
    directory: Path,
    tech: str,
    *,
    keys: tuple[str, ...] | None = None,
    n: int = 600,
    seed: int = 0,
    taxid: int = 559292,
) -> SynthDataset:
    """Write synthetic reads for ``tech``, resolve them, and fill a manifest — the whole front half.

    ``keys`` defaults to the spec's own read ids. Passing ``("R1", "R2")`` unconditionally silently
    pins a caller to 10x and bulk naming and makes splitseq (whose reads are ``cdna``/``bc``) raise
    ``KeyError: 'R1'`` rather than compose; deriving the default from the spec is what lets a test
    iterate the KB.

    A chemistry the KB says the BYTES cannot settle gets the mechanism the KB names for it. 10x 3' v2
    and 10x 5' v1/v2 share the 26 bp geometry AND the ``737K-august-2016`` whitelist, so synthetic
    reads for either tie and ``resolve`` correctly asks — there is no seed at which bytes alone land on
    one of them. Supplying the rung-0 claim EXERCISES ``distinguishable_by: [metadata, alignment]``
    rather than working around it, and it is derived from ``spec.decidable_by``, never a hand list, so
    a future undecidable-from-bytes entry is covered because it says it is.

    A chemistry that declares an ADMISSION FLOOR raises the depth rather than making every caller
    know its number. A fixture shallower than the floor is not a thin dataset, it is one the composer
    refuses outright — every cell dropped, nothing left to contract for — so a plate entry would be
    unbuildable here for a reason that has nothing to do with what the test is about. ``600`` is what
    every entry declaring no floor still gets, byte for byte.
    """
    spec = kb.load_spec(tech)
    reg = registry_for(spec)
    reads = kb.generate_reads(spec, n=max(n, (spec.min_input_reads or 0) + 1), seed=seed)
    paths = []
    for k in keys or tuple(r.id for r in spec.reads):
        p = directory / f"s_{k}.fastq.gz"
        write_fastq_gz(p, reads[k])
        paths.append(p)
    hypothesis = (
        Hypothesis(value=tech, id="synth-fixture", confidence=0.99)
        if "metadata" in spec.decidable_by
        else None
    )
    out = resolve_dataset(paths, registry=reg, use_cache=False, hypothesis=hypothesis)
    manifest = fill_manifest(
        result=out.result,
        spec=spec,
        observations=[probe_file(p) for p in paths],
        registry=reg,
        experiment=ExperimentInputs(
            organism=EvidencedTaxid(value=taxid, basis="user_confirmed", rung=0),
            accessions=["PRJNA1027859"],
            samples=[SampleGroup(sample_id="s1", file_uris=[p.name for p in paths])],
        ),
        seqforge_version=__version__,
    )
    return SynthDataset(
        tech=tech, dir=directory, paths=tuple(paths), manifest=manifest, registry=reg
    )


@pytest.fixture(scope="session")
def synth_10x_v3(tmp_path_factory: pytest.TempPathFactory) -> SynthDataset:
    """The suite's default shape: a resolved, filled ``10x-3p-gex-v3`` pair of reads.

    Built once per session. It replaces ~45 identical rebuilds that each cost a resolve + two probes
    to re-derive the same manifest.
    """
    return build_synth_dataset(tmp_path_factory.mktemp("synth-10x-v3"), "10x-3p-gex-v3")


@pytest.fixture(scope="session")
def synth_bulk_pe(tmp_path_factory: pytest.TempPathFactory) -> SynthDataset:
    """The no-barcode shape. Companion to :data:`synth_10x_v3`; built 3x before it existed."""
    return build_synth_dataset(tmp_path_factory.mktemp("synth-bulk-pe"), "bulk-rnaseq")


@pytest.fixture(scope="session")
def synth_bulk_se(tmp_path_factory: pytest.TempPathFactory) -> SynthDataset:
    """The same chemistry, sequenced SINGLE-END — one FASTQ, resolved and filled.

    Not a trimmed copy of :data:`synth_bulk_pe`'s manifest: it is one file handed to the resolver, so
    every claim read off it (the winning read set, the one-read layout, the file inventory) is one the
    byte resolver actually made. That is the difference between testing the composer's tolerance of a
    one-read layout and testing that a single-end deposit compiles at all.
    """
    return build_synth_dataset(
        tmp_path_factory.mktemp("synth-bulk-se"), "bulk-rnaseq", keys=("R1",)
    )


@pytest.fixture(scope="session")
def synth_splitseq(tmp_path_factory: pytest.TempPathFactory) -> SynthDataset:
    """The complex-geometry shape (``cdna``/``bc``, three whitelists). Companion to the two above."""
    return build_synth_dataset(tmp_path_factory.mktemp("synth-splitseq"), "splitseq")


@pytest.fixture(scope="session")
def synth_smartseq3(tmp_path_factory: pytest.TempPathFactory) -> SynthDataset:
    """The PLATE shape: a resolved, filled ``smartseq3`` pair — the one entry whose ``Sample`` IS a cell.

    The shipped chemistry and never a decorated copy of another one, because the cell axis is not a
    flag a fixture may add: it is legal only beside a module that counts the deposit's samples
    together, and the knowledge base refuses the pairing at load. So a test that wants a *cell*
    dropped, or the noun ``cells`` in an exclusion record, builds on this and cannot get there from
    :data:`synth_10x_v3`.

    Shared with :data:`composed_plate`, which used to build its own copy of exactly this.
    """
    return build_synth_dataset(tmp_path_factory.mktemp("synth-smartseq3"), "smartseq3")


@pytest.fixture(scope="session")
def synth_plate_se(tmp_path_factory: pytest.TempPathFactory) -> SynthDataset:
    """The plate shape sequenced SINGLE-END — one tagged FASTQ, resolved and filled.

    Stands to :data:`synth_smartseq3` exactly as :data:`synth_bulk_se` stands to
    :data:`synth_bulk_pe`, and for that fixture's reason: **one file handed to the RESOLVER**, never
    a trimmed copy of the paired manifest. Every claim read off it — the winning read set, the
    one-read layout, the mate-less placement — is then one the byte resolver actually made, which is
    the difference between testing the composer's tolerance of a one-read layout and testing that a
    single-end plate deposit compiles at all.

    **The metadata assertion :func:`build_synth_dataset` supplies here is load-bearing rather than
    decorative, and a test built on this fixture must assert the chemistry it got.** ``smartseq3``
    declares ``distinguishable_by: [metadata]`` on its ``bulk-rnaseq`` edge, so ``spec.decidable_by``
    is non-empty and a ``Hypothesis`` goes in. It has to: on a single file the two entries land inside
    the tie band — measured through this very path, ``smartseq3/se`` 1.0100 against ``bulk-rnaseq/se``
    1.0090, a margin of 0.0010 against ``_THETA`` = 0.02 — because each has exactly one firing support
    on R1, ``_score_cell`` normalizes within a read, and with one file neither pays the orphan penalty
    that decides every other row of the comparison (ADR-0035). Resolved with no hypothesis the same
    deposit poses a Question at rung 7 instead of deciding, so it is the rung-0 claim that lands this
    on the plate rather than on generic bulk — which would be a gene-count matrix for a plate library.
    """
    return build_synth_dataset(tmp_path_factory.mktemp("synth-plate-se"), "smartseq3", keys=("R1",))


# --------------------------------------------------------------------------- #
# the compile half: the shared build helpers ``test_manifest.py`` and ``test_compose.py`` both read
# --------------------------------------------------------------------------- #

#: What every build here produces: the dataset manifest and the registry its onlists came from.
Built = tuple[DatasetManifest, OnlistRegistry]


@pytest.fixture
def built_v3(synth_10x_v3: SynthDataset) -> Built:
    """The suite's default shape, built ONCE per session — see ``tests/conftest.py``.

    33 tests in this file each re-derived it (a resolve + two probes, 0.238s apiece) to get a value
    that is the same every time. It is an immutable product: a test that varies it takes a
    ``model_copy``, and every test still composes into its own ``tmp_path``.
    """
    return synth_10x_v3.manifest, synth_10x_v3.registry


@pytest.fixture
def built_plate(synth_smartseq3: SynthDataset) -> Built:
    """The plate shape, built ONCE per session: companion to :func:`built_v3` for the admission gate.

    Any chemistry may declare a read floor, and one declared beside an ordinary chemistry drops
    *samples*. Only this one makes the thing it drops a *cell*, so a test asserting that word builds
    here rather than adding the flag to a spec that cannot carry it.
    """
    return synth_smartseq3.manifest, synth_smartseq3.registry


def _build(tmp_path: Path, tech: str, keys: tuple[str, ...] | None = None) -> Built:
    """Build a manifest from synthetic reads under ``tmp_path``, for a tech ``built_v3`` is not.

    The body moved to ``conftest.build_synth_dataset`` when the session fixture needed it; this stays
    as the name the rest of the file already calls.
    """
    dataset = build_synth_dataset(tmp_path, tech, keys=keys)
    return dataset.manifest, dataset.registry


def _taxid(value: int) -> EvidencedTaxid:
    """An organism as the manifest holds it: a value that knows how we know it.

    `ExperimentInputs` takes an `EvidencedTaxid` rather than a bare int because the manifest field is
    evidenced and something has to supply the basis. It used to take the int and stamp
    `basis="asserted"` on it unconditionally -- including for a taxid a human typed on the command
    line, which is `user_confirmed` and not the same claim at all.
    """
    return EvidencedTaxid(value=value, basis="user_confirmed", rung=0)


def _manifest_from(paths: list[Path], tech: str, reg: OnlistRegistry) -> DatasetManifest:
    out = resolve_dataset(paths, registry=reg, use_cache=False)
    return fill_manifest(
        result=out.result,
        spec=kb.load_spec(tech),
        observations=[probe_file(p) for p in paths],
        registry=reg,
        experiment=ExperimentInputs(organism=_taxid(6239), accessions=["PRJNA1027859"]),
        seqforge_version=__version__,
    )


#: An assembly name SPELLED like a chimera's — two Components, in the order the name spells them.
#: Compose reads a chimera off the NAME alone and the genome resolves inside a `run:` block, so this
#: still plans a whole chimeric run with no built reference and nothing on disk.
#:
#: It names the one real Chimera, where it used to name a fabricated one so that nothing could be
#: mistaken for a claim that a test reached it. What a fabricated name cannot do is carry an INTRON
#: CAP: the policy fills that per Component from liulab-genome's shipped table, and a name the table
#: does not list reads back as no cap at all — which would pin the twin's route to the uncapped case
#: forever, and no rendered plan could then show a Chimera taking the maximum over its Components.
#: The route reads one offline table row, exactly as the plain route already does for the assembly's
#: taxid, and reaches no reference by either name.
CHIMERIC_ASSEMBLY = "ce11_ecHT115"

#: The ordinary, single-Component assembly every non-chimeric plan in this suite composes against.
#: Named so that :func:`planning_route` can hand it back without becoming a second spelling of
#: :func:`_processing`'s own default — the pair has to stay one value, or a "plain" route would stop
#: being the plain one and nothing would say so.
PLAIN_ASSEMBLY = "sacCer3"


def planning_route(module: str) -> tuple[str, str]:
    """Which chemistry plans a run on ``module``, and under which assembly. ``(spec id, assembly)``.

    Every registry-derived gate in this suite plans a real pipeline for a module, and each used to
    reach its chemistry the same way: the specs whose backend names that module, first one wins. A
    **chimera-aware twin** breaks that and is *meant* to — no spec may name a twin, and the KB
    refuses one that tries, because a twin is selected by compose swapping it in for its base when
    the recipe's assembly is spelled like a chimera's. So the list is empty and the gate dies of the
    very module it was derived to cover.

    The route for a twin is therefore its BASE's chemistry under a two-part assembly name, which is
    the same two arguments every caller already had. Detection is syntactic and the per-Component
    annotations are resolved by the counting verb at job time, so the only reference a dry run of a
    chimeric plate reaches is the genomeDir its mapping rules look up — which :func:`stage_reference`
    stands up for whatever assembly the composed config names.

    Raises rather than returning a sentinel for a module nothing can reach: a gate that quietly
    skipped would be green about nothing, which is exactly the state these gates exist to prevent.
    """
    from seqforge.workflows import MODULES

    base = next((m for m in MODULES.values() if m.chimeric_variant == module), None)
    named, assembly = (module, PLAIN_ASSEMBLY) if base is None else (base.name, CHIMERIC_ASSEMBLY)
    techs = sorted(
        t for t in kb.runnable_spec_ids() if kb.load_spec(t).require_backend().module == named
    )
    if not techs:
        raise AssertionError(
            f"{module} is registered but no spec reaches it"
            if base is None
            else f"{module} is the chimeric twin of {named}, which no spec reaches either"
        )
    return techs[0], assembly


def _processing(
    manifest: DatasetManifest,
    *,
    assembly: str = PLAIN_ASSEMBLY,
    annotation: str = "ensembl",
    processing_id: str = "default",
    pin: bool = True,
) -> ProcessingManifest:
    p, _ = fill_processing(
        spec=kb.load_spec(manifest.library.chemistry.value[0]),
        dataset=manifest,
        processing=ProcessingInputs(assembly=assembly, annotation_name=annotation),
        processing_id=processing_id,
        pin=pin,
        seqforge_version=__version__,
    )
    return p


# --------------------------------------------------------------------------- #
# a PLATE: one Sample per cell, at declared read depths, for the admission floor
# --------------------------------------------------------------------------- #

#: cell id -> run key -> the read count of each of that run's files, in read-layout order.
Plate = dict[str, dict[str, tuple[int, ...]]]


def one_run_each(depths: dict[str, int], *, files: int = 2) -> Plate:
    """The strictly 1:1 plate — one cell, one run, every file at the same depth. 170 of 190 real ones.

    ``files`` is how many FASTQs the layout carries, because :func:`plate_of` zips these depths
    against the file template STRICTLY: a single-end deposit has one file per cell and a two-value
    tuple would raise there rather than compose. It defaults to the paired shape every caller but the
    single-end plate wants, so the number is stated only where it is not two.
    """
    return {cell: {"r": (n,) * files} for cell, n in depths.items()}


def plate_of(
    base: DatasetManifest, cells: Plate, *, accession: str | dict[str, str] | None = None
) -> DatasetManifest:
    """``base`` with its one sample replaced by ``cells``, and a provenance count for every new file.
    ``accession`` is the one of every cell, or one for each cell by name.

    The files are named, never written: ``compose.plan`` joins a path and reads no byte, so a plate of
    synthetic cells costs nothing on disk. Each file is a copy of one the real resolver assigned, so
    the read layout, the chemistry and every emitted param stay exactly what it decided; only the uri,
    the checksum, the evidence that names it and the sample claiming it are new. ``dataset_hash`` is
    recomputed at the end, because a manifest whose recorded identity disagrees with its own content
    is not one anything downstream may be asked a question about.

    Here rather than beside its first caller because both the composer's tests and the CLI's read it,
    and two builders of one fixture shape do not disagree until they do.
    """
    template = list(base.library.files)
    files: list[FileInventoryItem] = []
    samples: list[SampleGroup] = []
    reads: dict[str, int] = {}
    for cell, runs in cells.items():
        uris: list[str] = []
        for run, depths in runs.items():
            for item, depth in zip(template, depths, strict=True):
                uri = f"{cell}_{run}_{item.read_id}.fastq.gz"
                sha = hashlib.sha256(uri.encode()).hexdigest()
                files.append(item.model_copy(update={"uri": uri, "basename": uri, "sha256": sha}))
                reads[sha] = depth
                uris.append(uri)
        own = accession[cell] if isinstance(accession, dict) else accession
        samples.append(SampleGroup(sample_id=cell, accession=own, file_uris=uris))
    plate = base.model_copy(
        update={
            "library": base.library.model_copy(
                update={
                    "chemistry": base.library.chemistry.model_copy(
                        update={"evidence": sorted(reads)}
                    ),
                    "files": files,
                }
            ),
            "experiment": base.experiment.model_copy(update={"samples": samples}),
            "provenance": base.provenance.model_copy(update={"estimated_reads": reads}),
        }
    )
    return plate.model_copy(
        update={
            "provenance": plate.provenance.model_copy(
                update={"dataset_hash": dataset_content_hash(plate)}
            )
        }
    )


def declare_read_floor(monkeypatch: pytest.MonkeyPatch, tech: str, floor: int | None) -> None:
    """Hand the COMPOSER ``tech``'s spec with ``min_input_reads`` set to ``floor``, and nothing else moved.

    A copy and never a mutation: ``load_spec`` is cached and hands back a SHARED ``Spec``, so setting
    the field in place would leak a floor into every other test in the session. Patched at the
    composer's own name because that is the only reader this fixture is about — resolve's half of the
    same declaration is exercised in ``tests/test_resolve.py`` against its own fixture.

    **The copy is re-validated, because ``model_copy`` runs no validator at all.** This helper used to
    declare ``identity.sample_is_cell`` here too, so whichever chemistry a caller built its plate on
    silently became a plate chemistry — and that flag beside a per-sample module is the pairing the
    knowledge base refuses at load. The admission gate was therefore proved against a ``Spec`` shape
    ``load_spec`` would never hand anybody, and the suite was green *because* of it. Round-tripping
    through ``model_validate`` is what stops a fixture inventing a chemistry the schema forbids: the
    collision goes red here rather than passing quietly.

    Whether the thing dropped is a *cell* or a *sample* is the loaded spec's business, so build the
    plate on the chemistry whose noun you mean — :data:`built_plate` for cells, :data:`built_v3` (or
    any other entry) for samples. A floor is a general admission threshold and any chemistry may
    declare one.
    """
    spec = kb.load_spec(tech)
    declared = kb.Spec.model_validate(
        spec.model_copy(update={"min_input_reads": floor}).model_dump()
    )
    monkeypatch.setattr(compose_core, "load_spec", lambda name: declared if name == tech else spec)


#: How many cells the shared composed plate declares. A plate deposit is order 10² cells, and the
#: wildcard expansion is the part of a plate pipeline that only misbehaves at scale — one cell
#: resolves under any dispatch at all. Deliberately not 1440: the plan text grows linearly and the
#: claim (`N` per-cell jobs, ONE fan-in, ONE load) is the same shape at 96.
PLATE_CELL_COUNT = 96

#: Reads per cell, comfortably over the live `smartseq3` floor so no cell is dropped. The composer's
#: admission floor has its own tests; a plate built at the floor would make every gate here also an
#: assertion about that.
PLATE_CELL_DEPTH = 1200

#: How many cells the SINGLE-END composed plate declares, and it is deliberately NOT
#: :data:`PLATE_CELL_COUNT`. The wildcard expansion is a claim about scale and is made once, by the
#: paired plate above; :data:`composed_plate_se` exists to be RUN, so it is sized to the run it
#: serves. That matters here in a way it does not there: this fixture is built even when its only
#: reader skips for want of STAR, so 96 cells of plan text would be a cost with no reader on every
#: machine that has no aligner.
PLATE_SE_CELL_COUNT = 8


@dataclass(frozen=True)
class ComposedPlate:
    """A composed ``smartseq3`` plate, its emitted config, and the plan snakemake made of it.

    Immutable, in the sense this file means it: nothing writes into ``pipeline_dir``. The plan text
    is taken over a throwaway replica that is removed before the fixture returns, so the run
    directory never gains the zero-byte stand-ins the gate needs.
    """

    manifest: DatasetManifest
    processing: ProcessingManifest
    registry: OnlistRegistry
    #: The compiled pipeline directory: the wrapper, the copied ``.smk``, ``config.yaml``, ``units.tsv``.
    pipeline_dir: Path
    config: dict[str, object]
    #: ``compose``'s OWN gate verdicts. :data:`composed_plate` takes them with the real
    #: ``wiring_gate`` — the DAG builder's answer for the ``{umi_cdna, cdna}`` placement, which is the
    #: half of ADR-0035's universal that plate is. :data:`composed_plate_se` carries ``"skip"`` here
    #: deliberately, and says why: the mate-less verdict is already asserted twice by tests of its
    #: own, and this fixture's plan below is that same DAG build with an exception in place of four
    #: characters.
    gate: dict[str, GateVerdict]
    #: ``snakemake -n -p`` over that directory — the rendered plan, shell blocks and all.
    plan_text: str
    cells: tuple[str, ...]


@pytest.fixture(scope="session")
def composed_plate(
    tmp_path_factory: pytest.TempPathFactory, synth_smartseq3: SynthDataset
) -> ComposedPlate:
    """A real ``smartseq3`` deposit, composed and planned ONCE for the whole plate gate.

    The chemistry is the shipped KB entry, not a synthetic stand-in: what this fixture is for is the
    claim that a plate compiles from the entry a user would actually resolve onto, so a hand-built
    spec would prove the composer's tolerance of a shape nothing ships.

    One ``snakemake -n -p`` serves every reader. A plan at this cell count is the most expensive
    single plan in the suite, and paying it per assertion is exactly the waste that once put ~41 of
    them in a compose test file.

    **It composes under the REAL wiring gate, and that second plan is deliberate** (both are taken
    in the worker). ``wiring_gate`` returns a four-character verdict while discarding the plan text,
    so the two cannot be one run — and the verdict is what ADR-0035's universal is stated in. Both shapes ``_role_placement`` can emit for a
    ``umi_tagged`` layout have to reach ``"pass"``: this fixture is the ``{umi_cdna, cdna}`` half, and
    :data:`synth_plate_se` composed the same way is the ``{umi_cdna}`` half. Nothing stubs the gate
    here — a session fixture is built before the function-scoped autouse stub applies, and a verdict
    of ``"skip"`` would fail its reader's assertion loudly rather than pass for the wrong reason.
    """
    import yaml

    from seqforge.compose import compose

    workdir = tmp_path_factory.mktemp("composed-plate")
    dataset = synth_smartseq3
    cells = tuple(f"cell_{i:03d}" for i in range(PLATE_CELL_COUNT))
    manifest = plate_of(
        dataset.manifest,
        one_run_each(dict.fromkeys(cells, PLATE_CELL_DEPTH)),
        accession="PRJNA1027859",
    )
    processing = _processing(manifest)
    result = compose(
        manifest,
        processing,
        registry=dataset.registry,
        workspace=workdir / "ws",
        run_wiring_gate=True,
    )
    pipeline_dir = (workdir / "ws" / result.snakefile_path).parent
    config = yaml.safe_load((workdir / "ws" / result.config_path).read_text())
    plan = compose_core.plan(manifest, processing, registry=dataset.registry)
    return ComposedPlate(
        manifest=manifest,
        processing=processing,
        registry=dataset.registry,
        pipeline_dir=pipeline_dir,
        config=config,
        gate=dict(result.gate),
        plan_text=snakemake_dry_run(pipeline_dir, plan),
        cells=cells,
    )


@pytest.fixture(scope="session")
def composed_plate_se(
    tmp_path_factory: pytest.TempPathFactory, synth_plate_se: SynthDataset
) -> ComposedPlate:
    """The same plate sequenced SINGLE-END: the ``{umi_cdna}`` placement, composed and planned once.

    Built exactly as :data:`composed_plate` is and off the same shipped chemistry, from
    :data:`synth_plate_se` instead of :data:`synth_smartseq3` — so the two fixtures differ in the
    DEPOSIT and in nothing else. One FASTQ a cell rather than two is the whole of what the mate-less
    shape is, and ``_role_placement`` emits exactly these two, so the pair of fixtures is a case
    analysis rather than two samples.

    **It composes with the wiring gate OFF, and that is not the weaker claim it looks like.**
    :func:`snakemake_dry_run` asserts its own return code, so a mate-less DAG that cannot be built
    fails this fixture rather than one of its readers: it is the same ``snakemake -n -p`` that
    ``wiring_gate`` spawns, over the same replica, and what differs in the answer is only whether
    it comes back as four characters or as an exception. The verdict itself is already taken twice on this exact placement — by
    ``test_a_single_end_plate_deposit_compiles_end_to_end`` and, in the red direction, by
    ``test_a_plate_the_dag_builder_cannot_plan_would_be_caught`` — and a third spawn for a field
    nobody reads is the waste that once put ~41 of them in one compose test file.
    """
    import yaml

    from seqforge.compose import compose

    workdir = tmp_path_factory.mktemp("composed-plate-se")
    dataset = synth_plate_se
    cells = tuple(f"cell_{i:03d}" for i in range(PLATE_SE_CELL_COUNT))
    manifest = plate_of(
        dataset.manifest,
        one_run_each(dict.fromkeys(cells, PLATE_CELL_DEPTH), files=1),
        accession="PRJNA1027859",
    )
    processing = _processing(manifest)
    result = compose(
        manifest,
        processing,
        registry=dataset.registry,
        workspace=workdir / "ws",
        run_wiring_gate=False,
    )
    pipeline_dir = (workdir / "ws" / result.snakefile_path).parent
    config = yaml.safe_load((workdir / "ws" / result.config_path).read_text())
    plan = compose_core.plan(manifest, processing, registry=dataset.registry)
    return ComposedPlate(
        manifest=manifest,
        processing=processing,
        registry=dataset.registry,
        pipeline_dir=pipeline_dir,
        config=config,
        gate=dict(result.gate),
        plan_text=snakemake_dry_run(pipeline_dir, plan),
        cells=cells,
    )


def count_matrix(adata: ad.AnnData, layer: str | None = None) -> csr_matrix:
    """One count matrix off an ``.h5ad``, narrowed to what packaging actually writes.

    ``X`` and ``layers[...]`` are declared as a union of array protocols — a dense array, a lazy
    on-disk dataset, ``None`` — so a bare ``[i, j]`` on either reads through something that may not
    be a matrix at all. Packaging writes sparse, so a dense or absent one is a regression this says
    out loud rather than an index error three lines later.

    Here rather than beside its first caller because it now has two of them, and two narrowings of
    one shape do not disagree until they do.
    """
    from scipy.sparse import csr_matrix as _csr

    matrix = adata.X if layer is None else adata.layers[layer]
    assert isinstance(matrix, _csr), f"expected a sparse count matrix, got {type(matrix)}"
    return matrix


def solo_block(config: dict[str, object]) -> dict[str, object]:
    """The emitted ``solo:`` block, narrowed once.

    ``plan(...).config`` is a ``dict[str, object]`` because it serializes to YAML, so every reader
    would otherwise narrow the same value at each use. Returns the config's OWN dict, not a copy: a
    caller that mutates it corrupts the config, which is exactly what the compose corruption cases
    rely on.
    """
    solo = config["solo"]
    assert isinstance(solo, dict), "a starsolo config must carry a solo block"
    return solo


def _src_root() -> Path:
    import seqforge

    return Path(seqforge.__file__).parent


def _rule_blocks(snakefile: Path) -> dict[str, str]:
    """`rule <name>:` -> its body text. Snakemake rules are top-level and flat, so a split suffices.

    Here rather than beside its first caller because it now has two of them — `test_compose.py` reads
    rule bodies for the container/`run:` invariants, `test_workflows.py` for the memory-escalation
    shape — and this file is where every other shared test helper lives. One splitter, so the two
    files cannot come to disagree about what a rule body is.
    """
    parts = re.split(r"^rule (\w+):$", snakefile.read_text(), flags=re.M)[1:]
    return dict(zip(parts[0::2], parts[1::2], strict=True))


def _rendered_shell(plan_text: str) -> dict[str, dict[str, str]]:
    """``rule -> wildcard value -> the shell command snakemake rendered for it``.

    `-p` is what makes this readable at all: without it a dry run never formats a `shell:` block, so
    a param the command dereferences and the config does not carry plans clean and dies on a compute
    node. A rule with no wildcards is keyed under the empty string.

    The wildcard's NAME is not assumed to be ``sample``. It was, for as long as every rule any caller
    read fanned out over cells — and then a fan-in that fans out over a chimera's Components arrived,
    printed ``wildcards: component=…``, and every one of its jobs collapsed onto the empty key, so a
    two-Component plan read as one job whose command was whichever landed last. A rule keyed by the
    VALUE is what every caller already wants; which axis produced it is the rule's business.

    Here rather than beside its first caller because it now has two of them — the composed-plate gate
    in `test_compose.py` and the shared-genome sweep in `test_workflows.py` — and two readers of one
    plan format do not disagree until they do.

    **Snakemake prints the command on the SAME line where it does not begin with a newline**, which
    is not a formatting detail: three modules open a ``r\"\"\"`` block (so the header line is bare
    ``Shell command:``) and `starsolo.smk` concatenates plain strings, so its whole STARsolo argv
    used to be invisible to a reader that matched the bare header alone. A ``run:`` rule prints
    ``Shell command: None`` and is skipped — it has no command, and recording the word would make an
    absent one readable as a present one.
    """
    jobs: dict[str, dict[str, str]] = {}
    rule = wildcard = None
    lines = plan_text.splitlines()
    for i, line in enumerate(lines):
        if match := re.match(r"^rule (\w+):$", line):
            rule, wildcard = match.group(1), ""
        elif match := re.match(r"^\s+wildcards: \w+=(\S+)$", line):
            wildcard = match.group(1)
        elif (match := re.match(r"^Shell command:(.*)$", line)) and rule is not None:
            head = match.group(1).strip()
            if head == "None":  # a `run:` rule: Python in the snakemake process, no command at all
                continue
            body: list[str] = [head] if head else []
            for following in lines[i + 1 :]:
                # A `temp()` output prints its own trailer straight after the command, with no blank
                # line in between; it belongs to the job and not to what the job would run.
                if not following.strip() or following.startswith(("Would remove", "Removing ")):
                    break
                body.append(following)
            jobs.setdefault(rule, {})[wildcard or ""] = "\n".join(body)
    return jobs


def planned_paths(plan_text: str, field: str) -> dict[str, set[str]]:
    """``rule -> every path snakemake listed under ``field`` across that rule's planned jobs``.

    ``field`` is ``input`` or ``output``. The companion to :func:`_rendered_shell` for the half of a
    plan that is not a command: a DEPENDENCY EDGE shows up nowhere in a rendered `shell:` block, so
    "the mapping job waits on the load" can only be read off the job's declared inputs.

    Snakemake wraps a long list onto continuation lines, so the value runs until the next
    ``<field>:`` line rather than to the end of the first one.
    """
    found: dict[str, set[str]] = {}
    rule = None
    lines = plan_text.splitlines()
    for i, line in enumerate(lines):
        if match := re.match(r"^rule (\w+):$", line):
            rule = match.group(1)
        elif rule is not None and (match := re.match(rf"^\s+{field}: (.*)$", line)):
            value = [match.group(1)]
            for following in lines[i + 1 :]:
                if not following.strip() or re.match(r"^\s+\w+:", following):
                    break
                value.append(following)
            found.setdefault(rule, set()).update(
                path.strip() for path in " ".join(value).split(",") if path.strip()
            )
    return found


def _shell_bodies(snakefile: Path) -> list[str]:
    """Every ``shell:`` directive body a module declares, with ``#`` comments removed.

    Bounded by INDENTATION rather than by a quote pair, and that is what makes it see all four
    modules. A `shell:` block is written two ways here: three modules open a ``r\"\"\"...\"\"\"``
    literal, and `starsolo.smk` concatenates two plain strings with a constant
    (``"STAR {params.argv} " + SORT_CAP_SHELL``) because its sort cap has to survive snakemake's
    per-attempt re-expansion. A regex over triple-quoted blocks reads three modules and silently
    skips the fourth — which is exactly how
    ``test_star_rules_clear_startmp_before_running_so_reruns_are_preemption_safe`` came to sweep
    "every module" while never once looking at droplet's.

    Comments go first for the reason :func:`~seqforge.workflows.keys_read_by` strips them: a scanner
    pointed at prose cries wolf, and then gets deleted. `star.smk`'s shell block opens with
    ``# preemption-safe: STAR aborts a rerun ...``, so a reader that kept comments would find a STAR
    invocation in a sentence about one.
    """
    bodies: list[str] = []
    lines = snakefile.read_text().splitlines()
    for i, line in enumerate(lines):
        if line.strip() != "shell:":
            continue
        indent = len(line) - len(line.lstrip())
        body: list[str] = []
        for following in lines[i + 1 :]:
            if following.strip() and len(following) - len(following.lstrip()) <= indent:
                break
            body.append(following.split("#")[0])
        bodies.append("\n".join(body))
    return bodies


def star_modules() -> list[str]:
    """The registered workflow modules whose rules INVOKE STAR — derived, never typed out.

    The selector two seams parametrize over: the shared-genome lifecycle is owed by every workflow
    that loads a STAR index, so the list of workflows that owe it has to be the list of workflows
    that invoke STAR rather than a list somebody maintains beside it. A typed tuple would be a
    mirror of the registry, and every enforcement bug this repo has found so far was one of those —
    a fourth STAR module would then be covered on the day someone remembered it rather than the day
    it shipped. ``map/chromap`` falls out because its `shell:` blocks invoke `chromap`, not because
    anything exempts it.

    ``\\bSTAR\\b`` on a comment-free `shell:` body, which is narrower than it looks: ``_STARtmp``
    carries no word boundary on either side (``_`` and ``t`` are word characters) and ``STARsolo``
    carries none on the right, so the two spellings a scan would trip over are excluded by the
    boundary rather than by a special case.
    """
    from seqforge.workflows import get_module, list_modules

    return sorted(
        name
        for name in list_modules()
        if any(re.search(r"\bSTAR\b", body) for body in _shell_bodies(get_module(name).snakefile))
    )


@pytest.fixture(scope="session")
def kb_probes(tmp_path_factory: pytest.TempPathFactory) -> KbProbes:
    """Every KB spec's own synthetic reads, probed — ``(spec id, read set) -> the probes a scorer sees``.

    Six tests across ``test_kb.py`` and ``test_resolve.py`` rebuilt this sweep from two copies of the
    same private helper, at ~19.4 ms/spec. The worst rebuilt it per ``(family, leaf)`` PAIR — 20
    rebuilds writing the same filenames over and over.

    Safe to share because it is an **immutable product**, in the sense ``tests/conftest.py`` means it:
    ``WindowProbe`` is a frozen dataclass, ``kb.load_spec`` is already cached (so the ``Read``
    identities its ``_frame_cache`` memoizes on are session-stable either way), and that cache is a
    pure memo of a deterministic function — a probe answers the same question whoever asked first.
    No ``seqforge/`` workspace is involved, and nothing writes into the directory once it is built.

    Keyed over ``kb.list_spec_ids()``, which is the same ids as ``load_all_specs()`` and
    ``load_tree().specs``, so one sweep serves callers that iterate any of the three — and now by
    ``(id, read set)``, because a spec that publishes more than one sequencing configuration has more
    than one "its own reads". The maximal set is ``full``; a declared subset's entry is the SAME probes
    narrowed to that set's reads, so ``("bulk-rnaseq", "se")`` is a single-end bulk deposit written
    from the same seed as the paired-end one. No extra FASTQ is written for a subset: sharing the file
    is what keeps the two configurations byte-comparable rather than merely similar.
    """
    workdir = tmp_path_factory.mktemp("kb-probes")
    out: KbProbes = {}
    for tech_id in kb.list_spec_ids():
        spec = kb.load_spec(tech_id)
        reads = kb.generate_reads(spec, n=400, seed=0)
        by_read: dict[str, WindowProbe] = {}
        for read_id, seqs in reads.items():
            path = workdir / f"{tech_id.replace('/', '_')}_{read_id}.fastq.gz"
            write_fastq_gz(path, seqs)
            by_read[read_id] = WindowProbe(observation=probe_file(path), seqs=seqs[:200])
        for set_name in spec.read_set_names():
            out[tech_id, set_name] = [by_read[r.id] for r in spec.reads_in(set_name)]
    return out


@pytest.fixture(scope="session")
def src_trees() -> SrcTrees:
    """Every ``.py`` under ``src/seqforge``, parsed once — ``path -> its AST``.

    Three tests each walked `rglob("*.py")` + `ast.parse` over the whole tree to ask a one-line
    question of it. The trees are read-only here (every consumer only ``ast.walk``s them), which is
    what makes one parse serve all three.
    """
    import seqforge

    root = Path(seqforge.__file__).parent
    return {py: ast.parse(py.read_text()) for py in sorted(root.rglob("*.py"))}
