"""`seqforge manifest` -- the DATASET manifest (what the data IS) and the pipeline that fills it.

The pipeline is probe->resolve->partition. `_fill_manifest_pipeline` is the stage body `seqforge
run` chains.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer

from .. import __version__
from ..io import DEFAULT_REGISTRY
from ..io.taxonomy import TaxonomyUnavailable
from ..kb import list_spec_ids, load_spec
from ..manifest import (
    FillError,
    ManifestRefused,
    check_manifest,
    dataset_content_hash,
    dataset_uris,
    exit_code_for_report,
    experiment_from_metadata,
    fill_manifest,
    manifest_text,
    part_problems,
    validate_manifest,
)
from ..models.assertion import Assertion
from ..probe import DEFAULT_MAX_BYTES, DEFAULT_MAX_READS
from ..resolve import (
    OPERATOR_HYPOTHESIS_ID,
    Cache,
    Hypothesis,
    chemistry_hypothesis,
    plate_chemistries,
    reduce_dataset,
    resolve_runs,
)
from ..workspace import legacy_state_dir, state_dir
from ._common import _auto_cpus, _emit, _manifest_refusals, _resolve_organism, _StageOut
from .root import manifest_app

if TYPE_CHECKING:
    from ..models.observation import Observation
    from ..models.records import ArchiveRecordSet


@manifest_app.command("fill")
def manifest_fill(
    files: list[Path] = typer.Argument(..., help="The dataset's FASTQ .gz files."),
    organism: str | None = typer.Option(
        None,
        "--organism",
        help="NCBI taxid (6239) or scientific name ('Caenorhabditis elegans'). Optional when "
        "--accession is given: the archive record declares the organism. A flag beats the record.",
    ),
    accession: list[str] = typer.Option(
        [],
        "--accession",
        help="Accession(s) for this dataset. Each is FETCHED: the archive's run and sample records "
        "are what match each file to its sample.",
    ),
    records_path: Path | None = typer.Option(
        None,
        "--records",
        help="An already-fetched record set (`seqforge io records`), instead of fetching now.",
    ),
    assertions: Path | None = typer.Option(
        None,
        "--assertions",
        help="Span-verified assertions from `harvest extract` (seqforge/logs/assertions.json): the "
        "chemistry hint, and the check that a staged document describes these reads. Without this, "
        "prose contributes nothing.",
    ),
    assert_chemistry: str | None = typer.Option(
        None,
        "--assert-chemistry",
        help="Force a chemistry KB id (e.g. 10x-3p-gex-v3) as the score hypothesis, outranking any "
        "harvested claim. Breaks a genuine byte tie (v2/v3); still only a selector, never evidence.",
    ),
    offline: bool = typer.Option(
        False,
        "--offline",
        help="Never reach the network. --accession then reads only the lab's labdata store, and REFUSES a deposit it lacks.",
    ),
    cpus: int = typer.Option(
        0, "--cpus", help="Parallel probe workers. 0 = auto (min(8, CPUs)); 1 = sequential."
    ),
    max_reads: int = typer.Option(
        DEFAULT_MAX_READS,
        help="Bounded read budget per file (default 2000). Raise it to probe more of a full-size "
        "FASTQ — the explicit opt-in; every touch stays bounded by this AND --max-bytes.",
    ),
    max_bytes: int = typer.Option(DEFAULT_MAX_BYTES, help="Bounded decompressed-byte cap."),
    workspace: Path = typer.Option(Path(), "-C", "--workspace", help="Root for seqforge/ state."),
) -> None:
    """Probe -> resolve -> assemble the DATASET manifest: what the data IS.

    **Two resolvers, and they answer different questions.** `resolve score` reads the bytes and says
    what the library is. The metadata resolver reads the archive record and says which sample each
    file is. Both can refuse; neither is shown the other's input.

    **Multi-run by construction.** Files are grouped into runs by name and each run's roles are
    decided from its own bytes, so one sample per run falls out. Hand it all 12 files of a 6-run
    dataset and you get 6 samples, not one guess.

    **An accession is fetched, not decoration.** `--accession PRJNA1027859` pulls the project,
    sample, experiment and run records and joins them to your files, so each file lands in the sample
    the archive says it belongs to.

    **No accession is fine.** Most sequencing data never had one. You get samples grouped by run,
    exit 0, and a manifest that is just as true.

    Takes no genome. Choosing a reference is intent, not something you learn by probing bytes, so it
    lives in `seqforge processing new`. Writes manifest.yaml ONLY after a clean validate.
    """
    from ..io.remote import RemoteError
    from ..recordset import RecordSetError

    try:
        records = _load_records(accession, records_path, offline=offline)
    except RemoteError as exc:
        # Decision: no network is a refusal, not a quieter answer. You asked for this accession's
        # facts; a manifest that silently omits them is content-addressed and permanent.
        typer.echo(
            json.dumps({"error": "records_unavailable", "detail": str(exc)}, indent=2), err=True
        )
        raise typer.Exit(3) from exc
    except RecordSetError as exc:
        # A --records file that is not a record set refuses the same way an unfetchable one does:
        # the facts you named cannot be used. It carries blockers rather than a sentence, because
        # every one of them names a line to edit — and a stack trace out of a YAML parser names none.
        typer.echo(json.dumps(exc.envelope, indent=2), err=True)
        raise typer.Exit(3) from exc

    _emit(
        _fill_manifest_pipeline(
            files=files,
            organism=organism,
            records=records,
            assertions=assertions,
            offline=offline,
            workspace=workspace,
            cpus=_auto_cpus(cpus),
            chemistry_override=assert_chemistry,
            max_reads=max_reads,
            max_bytes=max_bytes,
        )
    )


def _assay_dirname(chemistry: str) -> str:
    """The subdir name for an assay: its chemistry id, made filesystem-safe. Deterministic, no hash."""
    return chemistry.replace("/", "-")


def _fill_one_assay(
    *,
    state: Path,
    result: Any,
    spec: Any,
    observations: list[Any],
    experiment: Any,
    role_of_sha: dict[str, str],
    conflicts: list[Any],
    warnings: list[Any],
    note_workspace: Path | None,
    uris: dict[str, str] | None = None,
) -> _StageOut:
    """Assemble + validate ONE assay's :class:`DatasetManifest` and write it under ``state``.

    ``state`` is the top-level ``seqforge/`` for a single-assay project (byte-identical to before) or
    ``seqforge/<assay>/`` for one of several. Each manifest is a normal single-chemistry manifest, so
    it flows through today's exact fill/validate/hash code.
    """
    try:
        manifest = fill_manifest(
            result=result,
            spec=spec,
            observations=observations,
            registry=DEFAULT_REGISTRY,
            experiment=experiment,
            seqforge_version=__version__,
            role_of_sha=role_of_sha,
            uris=uris,
        )
    except FillError as exc:
        return _StageOut(str(exc), 3, err=True)

    report = validate_manifest(
        manifest,
        conflicts=conflicts,
        warnings=warnings,
        read_lengths={o.file.sha256: o.read_length.mode for o in observations},
    )
    state.mkdir(parents=True, exist_ok=True)
    # The rules between the parts that the format check applies to the file, asked before it is one.
    problems = part_problems(manifest)
    # manifest.yaml exists only if it validated clean; otherwise it stays a draft (see _write_manifest).
    target = _write_manifest(state, manifest_text(manifest), ok=report.ok and not problems)
    out: dict[str, object] = {
        "manifest": str(target),
        "problems": problems,
        "report": report.model_dump(mode="json"),
    }
    if note_workspace is not None and (old := legacy_state_dir(note_workspace)) is not None:
        out["note"] = (
            f"{old} is from an older seqforge, which hid its state behind a dot. State now lives in "
            f"{state}/ because it is the output, not plumbing. Nothing reads the old directory; "
            f"delete it when you have what you need."
        )
    return _StageOut(out, 3 if problems else exit_code_for_report(report))


def _fill_manifest_pipeline(
    *,
    files: list[Path],
    organism: str | None,
    records: ArchiveRecordSet | None,
    assertions: Path | None,
    offline: bool,
    workspace: Path,
    cpus: int = 1,
    chemistry_override: str | None = None,
    max_reads: int = DEFAULT_MAX_READS,
    max_bytes: int = DEFAULT_MAX_BYTES,
    probed: dict[str, tuple[Observation, list[str]]] | None = None,
) -> _StageOut:
    """Probe -> resolve -> metadata -> PARTITION into assays -> assemble + validate each manifest.

    This is the body of ``manifest fill`` with the network I/O lifted to the caller: ``manifest fill``
    and ``seqforge run`` fetch the archive records differently (one refuses on a miss, one caches to
    disk first), so they hand the already-fetched set in. Every exit is a ``_StageOut`` rather than a
    ``typer.Exit`` — the standalone verb prints it and stops, ``run`` folds it into one summary and
    decides whether to continue. Two resolvers, neither shown the other's input; both can refuse.

    A project splits into **assays** — groups of samples that share one chemistry. One assay yields the
    flat top-level layout, byte-identical to before; several yield one ``seqforge/<assay>/manifest.yaml``
    each and an ``{"assays": [...]}`` summary. The "runs must agree" invariant is now per-SAMPLE (a
    sample split across chemistries blocks); across samples, differing chemistries partition.
    """
    from ..resolve import role_of_sha_for
    from ..resolve.records import resolve_metadata

    if chemistry_override is not None:
        # Canonicalize to a real KB id, CASE-INSENSITIVELY — `resolve score` matches ids
        # case-insensitively, so `manifest fill` must accept the same spellings or it would reject a
        # value scoring would have taken. A value that resolves to nothing would otherwise silently
        # no-op (the hypothesis just wouldn't match a candidate) and the operator would only find out
        # after a full compile still escalated; fail fast. (list computed once — Copilot review.)
        spec_ids = list_spec_ids()
        canonical = {s.lower(): s for s in spec_ids}.get(chemistry_override.strip().lower())
        if canonical is None:
            return _StageOut(
                {
                    "error": "unknown_chemistry",
                    "detail": f"--assert-chemistry {chemistry_override!r} is not a known KB chemistry "
                    f"id; one of: {', '.join(sorted(spec_ids))}",
                },
                2,
                err=True,
            )
        chemistry_override = canonical

    organism_taxid: int | None = None
    if organism is not None:
        # A name, or a taxid typed by hand, made a taxid by `io.taxonomy`. A harvested
        # `experiment.organism` never fills this: it only checks a staged document against the records.
        try:
            organism_taxid = _resolve_organism(organism, offline=offline)
        except TaxonomyUnavailable as exc:
            return _StageOut(str(exc), 2, err=True)

    parsed, subjects = _assertions_and_subjects(assertions)
    # An operator's --assert-chemistry outranks the harvested prose: it is a deliberate, span-checked
    # override for the one thing prose alone cannot settle — a genuine byte tie (10x v2 vs v3). It is
    # still only a SELECTOR / tie-break into `score`, never a ninth evidence test, so it can order the
    # candidates and break a tie the bytes cannot, but it can never overrule what the bytes decide.
    #
    # In the hypothesis the records reach only the prose branch, and that is the whole reason the two
    # branches are written apart: a deposit declaring a single-cell library may withhold a *hint* the
    # prose offered, and a human's override is not a hint. Nothing states that rule — this call graph
    # is it. The records still reach `resolve_runs` below on both branches, for the guard after a bulk
    # win: there they can only add a reason to ask a human, which an operator's assertion answers.
    hypothesis = (
        Hypothesis(value=chemistry_override, id=OPERATOR_HYPOTHESIS_ID, confidence=1.0)
        if chemistry_override is not None
        else chemistry_hypothesis(parsed, records=records.records if records is not None else None)
    )
    multi = resolve_runs(
        [str(f) for f in files],
        # The protocol paragraph (or the operator override), entering `score` as a SELECTOR and a
        # tie-break -- never as evidence.
        hypothesis=hypothesis,
        # The archive records, whatever the hypothesis came from: the guard after a bulk win reads the
        # ones the metadata join links to each run, and they never enter the evidence either.
        records=records,
        workspace=workspace,
        use_cache=False,
        cpus=cpus,
        # The read budget's two bounds travel together: the default is the small N=2000 slice, and a
        # caller
        # who forces a larger --max-reads to read more of the full-size FASTQs raises both here. A
        # fingerprint run ignores them — its slices were already fixed at preflight time (see _probed).
        max_reads=max_reads,
        max_bytes=max_bytes,
        # A fingerprint run hands in pinned stand-in observations for the head-slices, so the resolve
        # verdict (and the manifest hash) reproduces the full FASTQs' without their bytes present.
        _probed=probed,
    )
    # Persist each run's candidates + evidence matrix for the `seqforge report` glance layer. Resolve
    # ran with use_cache=False on purpose — a fingerprint's PINNED stand-in observations must never be
    # written to the content-addressed observation cache, or a later real probe of the same file would
    # be served slice-derived window stats. Candidates and the matrix carry no such hazard: both are
    # keyed by the real dataset_id and hold the true verdict a full-file `resolve score` would write.
    # So record just those two (never observations), and only for a fresh resolve — a resume serves
    # cached candidates and an empty matrix, and must not clobber a good sidecar. Best-effort: a write
    # failure is not a reason to fail a compile.
    _report_cache = Cache(workspace)
    for _run in multi.runs:
        if not _run.output.matrices:
            continue
        try:
            _report_cache.write_resolve(_run.output.result.dataset_id, _run.output.result)
            _report_cache.write_matrices(_run.output.result.dataset_id, _run.output.matrices)
        except OSError:
            pass
    # Surface any OPEN conflict / question as a human-editable questions.md (and clear a stale one on a
    # clean re-run) BEFORE the exit-code branch below short-circuits -- `state_dir(workspace)` is exactly
    # what the Stop hook rglobs, so a genuine cross-family disagreement is made visible and enforced.
    _sync_questions(state_dir(workspace), multi.runs)
    # The byte gate is asked twice, and only one of the two is a verdict. `reduce_dataset` owns which
    # gate refuses, with which blockers and at which exit code; this asks the cheaper question the
    # reduction cannot ask for us — is the record join worth running at all? A dataset whose bytes
    # did not decide has never paid for one, and it must not start now.
    #
    # A PLATE is the one shape where "a run asked" and "the bytes did not decide" come apart: its
    # sibling cells decided, and the cell gate cannot judge the asking one without the sample map its
    # threshold sums over. So the join is also paid when the bytes NAMED a one-sample-is-one-cell
    # chemistry — which no shipped spec declares, and which a deposit where no cell decided does not
    # name either, so the widening reaches exactly the case that needs it and nothing else.
    metadata = (
        resolve_metadata(
            # Identity only: the metadata resolver is handed no probe signal and cannot read one.
            files=[o.file for o in multi.observations],
            records=records,
        )
        if multi.exit_code() == 0 or plate_chemistries(multi)
        else None
    )
    # The five refusal gates, in one place, asked by the same function the eval harness asks
    # (#196) — only their rendering below is the CLI's. What each gate means is on `reduce_dataset`.
    dataset = reduce_dataset(multi, metadata)
    if dataset.abstained:
        # A cell that inherited its plate's chemistry no longer asks anything, so its question must
        # not survive in questions.md. The Stop hook rglobs that file and refuses to end a turn while
        # any non-empty one exists — a channel the reduction has no say in, so a row left there
        # refuses the plate a second time over a cell the reduction already admitted. Re-synced
        # rather than deferred, so the write above stays where it is: it has to happen before the
        # exit-code branch, and what abstained is not knowable until after the reduction.
        _sync_questions(
            state_dir(workspace), [r for r in multi.runs if r.run_id not in dataset.abstained]
        )
    if dataset.refused_at == "run":
        return _StageOut(
            {
                "runs": {r.run_id: r.output.result.model_dump(mode="json") for r in multi.runs},
                "blockers": [b.model_dump(mode="json") for b in dataset.blockers],
            },
            dataset.exit_code,
        )
    if dataset.refused_at in ("cell", "metadata", "sample"):
        return _StageOut(
            {"blockers": [b.model_dump(mode="json") for b in dataset.blockers]}, dataset.exit_code
        )
    if dataset.refused_at == "assay":
        return _StageOut({"error": "no run resolved to a chemistry"}, dataset.exit_code)

    assert metadata is not None  # gate 1 passed, so the join above ran
    groups = dataset.assays
    chem_of = multi.chemistry_of_sha()

    # --- wrong-PDF guard: does a staged document describe a DIFFERENT study than the bytes? (#51) ---
    # Sits beside the byte `observed↔asserted` conflicts (which decide chemistry): this decides whole-
    # document provenance. A Blocker for the strongest case (nothing matches AND the assay contradicts
    # the reads) refuses; a lesser mismatch surfaces an open Conflict for a human, exactly like a
    # byte conflict — it never auto-picks.
    from ..kb.loader import load_all_specs
    from ..resolve.provenance import check_provenance

    prov_conflicts, prov_blockers = check_provenance(
        assertions=parsed,
        subjects=subjects,
        records=records,
        winning_techs=set(groups),
        specs=load_all_specs(),
        document_texts=_dataset_document_texts(workspace, subjects),
    )
    if prov_blockers:
        return _StageOut({"blockers": [b.model_dump(mode="json") for b in prov_blockers]}, 3)
    if prov_conflicts:
        _sync_questions(
            state_dir(workspace),
            multi.runs,
            extra_conflicts=[("document", c) for c in prov_conflicts],
        )

    multi_assay = len(groups) > 1
    # ONE dataset-wide URI map, computed over EVERY file's common root, shared by every assay. A
    # per-assay fill otherwise re-derives the root from only its own (deeper) subset, so a sample in
    # an `SRX.../` subdir gets a URI missing that segment while `--fastq-dir` is the dataset root --
    # the units path then does not exist and the wiring gate fails. Single-assay is unaffected: its
    # obs already IS `multi.observations`, so this is the identical map and the manifest hash is
    # byte-for-byte unchanged.
    file_uris = dataset_uris(multi.observations)

    def _build(tech: str, runs: list[Any], state: Path, note_ws: Path | None) -> _StageOut:
        if multi_assay:
            obs = [o for o in multi.observations if chem_of.get(o.file.sha256) == tech]
            samples = [
                s for s in metadata.samples if s.file_shas and chem_of.get(s.file_shas[0]) == tech
            ]
            resolution = metadata.model_copy(update={"samples": samples})
        else:
            obs, resolution = multi.observations, metadata
        # Only the BYTE resolver's conflicts block; a metadata disagreement rides in as a warning.
        # A dataset-level provenance conflict (#51) rides in on every assay — it is about the whole
        # document, not one chemistry — so a wrong PDF blocks the manifest via validate's exit 4.
        #
        # A cell that ABSTAINED contributes `dataset.conflicts` in place of its own: its bytes were
        # not admitted as evidence, so a disagreement they raised must not block the fourteen hundred
        # cells around it, and the resolved row the reduction wrote in its stead is what says it was
        # admitted unconfirmed. The lists are identical wherever no plate is in play.
        conflicts = (
            [
                c
                for run in runs
                if run.run_id not in dataset.abstained
                for c in run.output.result.conflicts
            ]
            + dataset.conflicts
            + prov_conflicts
        )
        try:
            experiment = experiment_from_metadata(
                resolution, obs, organism_taxid=organism_taxid, uris=file_uris
            )
        except FillError as exc:
            return _StageOut(str(exc), 3, err=True)
        return _fill_one_assay(
            state=state,
            result=runs[0].output.result,  # every run of the assay agreed; any one is the assay's
            spec=load_spec(tech),
            observations=obs,
            experiment=experiment,
            role_of_sha=role_of_sha_for(runs),
            conflicts=conflicts,
            warnings=metadata.warnings,
            note_workspace=note_ws,
            uris=file_uris,
        )

    if not multi_assay:
        tech, runs = next(iter(groups.items()))
        return _build(tech, runs, state_dir(workspace), workspace)

    assays: list[dict[str, object]] = []
    worst = 0
    for tech, runs in groups.items():
        n_samples = sum(
            1 for s in metadata.samples if s.file_shas and chem_of.get(s.file_shas[0]) == tech
        )
        out = _build(tech, runs, state_dir(workspace, _assay_dirname(tech)), None)
        worst = max(worst, out.code)
        entry: dict[str, object] = {
            "chemistry": tech,
            "assay_dir": _assay_dirname(tech),
            "n_samples": n_samples,
        }
        entry.update(out.payload if isinstance(out.payload, dict) else {"error": out.payload})
        assays.append(entry)
    return _StageOut({"assays": assays, "n_assays": len(assays)}, worst)


def _write_manifest(state: Path, payload: str, *, ok: bool) -> Path:
    """Write manifest.yaml OR manifest.draft.yaml, and remove the other.

    The removal is the fix. `fill` wrote one name or the other and never unlinked its sibling, so a
    run that failed and was then fixed left `manifest.draft.yaml` sitting next to a good
    `manifest.yaml` forever -- and, far worse, a manifest that USED to validate and now does not left
    the stale clean `manifest.yaml` in place while reporting a draft. Every downstream verb reads
    `manifest.yaml` by name. It would have compiled the old one and said nothing.

    Exactly one of the two exists when this returns. That is the whole contract, and it is what
    "manifest.yaml exists only if it validated clean" was always supposed to mean.
    """
    target = state / ("manifest.yaml" if ok else "manifest.draft.yaml")
    other = state / ("manifest.draft.yaml" if ok else "manifest.yaml")
    target.write_text(payload)
    other.unlink(missing_ok=True)
    return target


def _render_questions(conflicts: list[tuple[str, Any]], questions: list[tuple[str, Any]]) -> str:
    """A human-editable Markdown surfacing of the open conflicts / questions blocking this dataset."""
    lines = [
        "# Open questions for this dataset",
        "",
        "seqforge stopped because the metadata and the FASTQ bytes disagree in a way code will not",
        "settle on its own — this can mean a methods-writing slip or a wrong data-vs-paper pairing, and",
        "either way a human should look. Resolve each item below, then re-run: this file clears itself",
        "once nothing is open.",
        "",
    ]
    for run_id, c in conflicts:
        by = {p.basis: p.value for p in c.positions}
        lines += [
            f"## Conflict `{c.id}` — {c.field}  (run {run_id})",
            f"- **asserted** (from the paper / metadata): `{by.get('asserted', '?')}`",
            f"- **observed** (from the reads): `{by.get('observed', '?')}`",
            f"- decidable by: {', '.join(c.decidable_by)}",
            "",
            "If the paper is right and you have confirmed it, re-run with "
            "`--assert-chemistry=<observed id>` after judging. If the FASTQs do not match this "
            "accession, the data-vs-paper pairing may be wrong — investigate before compiling.",
            "",
        ]
    for run_id, q in questions:
        opts = ", ".join(f"`{o}`" for o in q.options)
        lines += [
            f"## Question `{q.id}` — {q.field}  (run {run_id})",
            f"{q.prompt}",
            f"- options: {opts}",
            f"- decidable by: {', '.join(q.decidable_by)}",
            "",
        ]
    return "\n".join(lines)


def _sync_questions(
    state: Path, runs: list[Any], *, extra_conflicts: list[tuple[str, Any]] | None = None
) -> None:
    """Write ``state/questions.md`` for open conflicts / questions across runs; clear it when none.

    The Stop hook refuses to end a turn while any non-empty ``questions.md`` exists under ``seqforge/``,
    so a genuine (cross-family) conflict becomes a visible, enforced artifact. Writing AND clearing here
    — before the pipeline's exit-code branch — keeps the two symmetric: a re-run that resolves the
    disagreement removes the file, so the hook cannot wedge on a stale question. A within-family
    difference is recorded as a ``resolved`` conflict, so it is not ``open`` and never writes here.

    ``extra_conflicts`` carries dataset-level open conflicts that do not belong to any single run — the
    wrong-PDF provenance gate (#51) is the current source — so they too surface as a visible question.
    """
    open_conflicts = [
        (r.run_id, c) for r in runs for c in r.output.result.conflicts if c.status == "open"
    ]
    open_conflicts.extend(extra_conflicts or [])
    open_questions = [(r.run_id, q) for r in runs for q in r.output.result.questions]
    path = state / "questions.md"
    if not open_conflicts and not open_questions:
        path.unlink(missing_ok=True)
        return
    state.mkdir(parents=True, exist_ok=True)
    path.write_text(_render_questions(open_conflicts, open_questions))


def _load_records(
    accessions: list[str], records_path: Path | None, *, offline: bool
) -> ArchiveRecordSet | None:
    """The archive records for this dataset, or ``None`` if nobody named one.

    ``None`` is the common case and is not a degradation: a plate sequenced last week has no
    accession. But an accession that was *given* and cannot be fetched is a refusal — you asked for
    those facts, and a manifest is content-addressed and never rewritten, so quietly omitting them
    would bake the omission in.
    """
    from ..io import IO_VERSION
    from ..io.archive import SOURCE, fetch_records, stored_records
    from ..models.records import ArchiveRecordSet
    from ..recordset import load_record_set

    if records_path is not None:
        # One loader for a machine's cache and a hand-written set alike — which it is, is what
        # `source` says and not what the extension says. Whatever stamp this file was written with,
        # it keeps: re-stamping a set this process did not fetch would forge the signature the
        # staleness check reads, and a set predating submitted files is exactly what it exists to
        # spot. A hand-written set carries no stamp because it was never fetched.
        return load_record_set(records_path)
    if not accessions:
        return None
    merged: list[Any] = []
    # Offline, the lab's store is the only source: a deposit it lacks is refused, never fetched.
    fetch = stored_records if offline else fetch_records
    for acc in accessions:
        merged.extend(fetch(acc).records)
    # Re-assembling several fetches into one set drops the stamp `fetch_records` put on each of them,
    # and an unstamped set means "written before submitted files existed" — so without this the
    # freshest possible fetch reads as the stalest possible cache. Same carry as `cli/run.py`'s merge.
    return ArchiveRecordSet(
        source=SOURCE,
        query=", ".join(accessions),
        records=merged,
        io_version=IO_VERSION,
    )


def _dataset_document_texts(workspace: Path, subjects: list[Any]) -> dict[str, str]:
    """The canonical text of each dataset-scoped document, keyed by ``doc_sha256``.

    Only dataset-scoped documents (papers/READMEs a human staged) are wrong-PDF risks — a document
    rendered from an archive record is self-consistent with the records by construction. `harvest
    extract` persisted each as ``<stem>-<sha12>.txt`` under ``records/documents/``, so the 12-char
    hash suffix recovers it. A run with no staged prose (records-only) yields an empty map and the
    provenance gate simply finds nothing to check.
    """
    from ..workspace import documents_dir

    docdir = documents_dir(workspace)
    texts: dict[str, str] = {}
    if not docdir.is_dir():
        return texts
    for s in subjects:
        if getattr(s, "scope", None) != "dataset":
            continue
        for p in docdir.glob(f"*-{s.doc_sha256[:12]}.txt"):
            texts[s.doc_sha256] = p.read_text()
            break
    return texts


def _assertions_and_subjects(path: Path | None) -> tuple[list[Assertion], list[Any]]:
    """Read `harvest extract`'s artifact: the claims, and which record each document came from.

    ``document_subjects`` is the same trick as ``instruction_docs`` beside it — a code-owned mapping
    from document to what code knows about it, written down so a later process can reconstruct it.
    Without it, an assertion's ``doc_sha256`` is an opaque hash and the wrong-paper guard cannot tell
    a paper a human staged from an archive record's own text.
    """
    from ..resolve.records import DocumentSubject

    if path is None:
        return [], []
    payload = json.loads(path.read_text())
    if isinstance(payload, list):
        raise ValueError(
            "this looks like a pre-2026.7 assertions.json (a bare list). It cannot say which "
            "document each claim came from, so re-run `seqforge harvest extract`."
        )
    parsed = [Assertion.model_validate(a) for a in payload.get("assertions", ())]
    subjects = [
        DocumentSubject(doc_sha256=str(d["doc_sha256"]), scope=str(d["scope"]))
        for d in payload.get("document_subjects", ())
    ]
    return parsed, subjects


@manifest_app.command("validate")
def manifest_validate(
    manifest_path: Path = typer.Argument(..., help="Path to a manifest.yaml."),
) -> None:
    """Check one manifest file against the current format.

    Prints one JSON object: the file, the format number the check accepts, whether the file is
    valid, and its problems, each naming a field, the reason and the `manifest fill` that corrects
    it. For a file of the right shape the object also holds its blockers and its warnings. Exit 0
    for a valid file, with or without warnings; 3 for a rejected one; 2 for a file that cannot be
    read.
    """
    with _manifest_refusals():
        check = check_manifest(manifest_path)
    _emit(_StageOut(check.verdict(), 0 if check.valid else 3))


@manifest_app.command("hash")
def manifest_hash_cmd(
    manifest_path: Path = typer.Argument(..., help="Path to a manifest.yaml."),
) -> None:
    """Print the dataset manifest's content hash and whether it matches the recorded one.

    Prints both hashes for a file that `manifest validate` rejects too, as long as its shape is
    right. Without the right shape there is nothing to hash: exit 3, with the check's answer.
    """
    with _manifest_refusals():
        check = check_manifest(manifest_path)
        if check.manifest is None:
            raise ManifestRefused(check.verdict(), 3)
    manifest = check.manifest
    content = dataset_content_hash(manifest)
    typer.echo(
        json.dumps(
            {
                "dataset_hash": content,
                "recorded_hash": manifest.provenance.dataset_hash,
                "matches": content == manifest.provenance.dataset_hash,
            },
            indent=2,
        )
    )
