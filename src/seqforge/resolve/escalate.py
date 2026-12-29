"""Escalation: ranked evaluations -> ``{Decision | Conflict | Question | Blocker}``.

Deterministic code owns the decision; the hypothesis only changes *which* candidates are computed and
can break a genuinely-non-decisive divergent tie (recorded ``basis: asserted``, surfaced). The three
terminal shapes:

- **Decision** — a clear winner (``margin > θ``, no divergent tie). Declared ``processing_equivalent``
  twins are recorded together into the chemistry equivalence class with **0** questions (benign).
- **Conflict** — an observed value contradicts an asserted one. Detected unconditionally, in parallel;
  the library always takes the observed value. A CROSS-family contradiction (single-cell asserted, bulk
  observed) is surfaced ``open`` — exit 4, a human decides. A WITHIN-family geometry difference
  (asserted v2 26 bp, observed v3 28 bp) is recorded ``resolved`` — the bytes decide the leaf and the
  paper's family-level claim still holds — so it is auditable but does not block (exit 0).
- **Question / Blocker** — a processing-*divergent* tie that metadata/onlist can't settle routes to a
  human (exit 4); a structural dead end (missing technical read, truncated gzip, unsupported tech)
  is a ``Blocker`` (exit 3).

Every guard here that reads the hypothesis first asks :func:`~seqforge.kb.match.resolve_chemistry_id`
what the asserted string NAMES, and that matcher is one-directional: a curated alias must sit inside
the value, never the value inside an alias. What that removes is a whole class of manufactured claim —
`library_strategy: RNA-Seq` used to name ``bulk-rnaseq``, so an archive's filing vocabulary became a
bulk assertion and every guard below then read a single-cell winner as a cross-family contradiction. A
string naming no node asserts nothing, and a term naming an ANCESTOR of the winner narrows to it rather
than disagreeing with it (``narrows_to``, ADR-0020).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from ..kb.match import resolve_chemistry_id
from ..kb.schema import FULL_READ_SET, Read, SegmentLength, Spec
from ..kb.support import sample_pooled_methods
from ..models.blocker import (
    MISSING_TECHNICAL_READ_REMEDY,
    SUBMITTED_FILES_REMEDY,
    Blocker,
    BlockerCode,
    BlockerSubject,
)
from ..models.conflict import Conflict, ConflictPosition, Resolution
from ..models.observation import Observation, ReadNameTagShares
from ..models.records import ArchiveRecord
from ..models.resolve import Candidate, Question, RoleAssignment
from ..probe.signals import (
    CONSTANT_BLOCK_MIN_COLUMNS,
    CONSTANT_BLOCK_SHARE,
    RECURRENCE_CONSTANT_SHARE,
    RECURRENCE_MIN_TESTED,
    RecurrenceScan,
    WindowRecurrence,
    constant_block,
    prepare_spots,
    recurrence_scan,
)
from .confuse import (
    is_processing_equivalent,
    narrows_to,
    same_family,
    # The runtime half of the orphan rule, imported from where the CI guard also reads it. It lives in
    # `confuse` rather than here because the under-declaration guard's question — "would the resolver
    # pick one and never ask?" — is answered by this predicate, and a second copy of it is the copy
    # that drifts from the behaviour it claims to model.
    seats_a_file_the_fallback_dropped,
    sibling_decided_by,
)
from .scoring import TechEvaluation

_THETA = 0.02  # tie threshold: candidates within θ of the top are a "tie set"

#: Floor on the share of a fixed-cycle read's reads that must sit at its modal length before
#: `_pretrimmed_blockers` accepts that the library is where the chemistry says it is.
#:
#: This is `evaluators._CONSTANT_CARRIER_MIN`'s bar, and it is here for that bar's reason (2026.7.15):
#: "this file was pre-trimmed" is a claim about a POPULATION of reads, and its honest form is a
#: proportion — a majority is what "the reads are this length" means. The gate this replaced asked
#: `n_distinct == 1`, which is the same failure `has_segment kind: constant` had one layer over: a
#: statistic that cannot tell "every read carries this" from "most do and the rest of the head is
#: junk". There it forbade real SPLiT-seq; here it refused a whole dataset at exit 3, with no appeal,
#: for one read of two thousand that came back a base short (#190).
#:
#: What does NOT transfer is how much slack the number enjoys. A window with no fixed sequence in it
#: measures ~0, so that bar sits in a wide dead zone; read lengths have no such gap — a partly trimmed
#: file lands anywhere in (0, 1) — so this one is load-bearing at its value, and a majority is where
#: the argument already made in this repo puts it. Erring towards accepting is also the cheaper
#: mistake: a trimmed read's barcode misses the whitelist and its cell drops, so a minority costs
#: yield, while refusing costs the dataset.
_MODE_SHARE_MIN = 0.5

#: A read at or below this many bases is a technical sample index (10x I1/I2 are 8-10 bp), well under
#: any CB+UMI read (>= 26 bp). The gate is a SAFETY, not decoration: a longer leftover — a stray
#: cDNA-length file — stays unassigned so ``validate`` still blocks it loudly.
INDEX_MAX_LEN = 20

#: The majority bar on a sample index's distinct ratio. A sample index is one oligo, or a handful,
#: per sample, so most of its reads repeat a value another read carries. Measured on the first 2,000
#: reads: GSE229022's real 10x I1 and I2 sit at 0.0025 and 0.0040, and GSE176150's 20 bp well
#: barcode followed by a UMI sits at 0.98. The ratio falls with depth for an index and stays near 1
#: for a read carrying a UMI, so a shallow head errs towards refusing rather than setting aside.
_INDEX_DISTINCT_RATIO_MAX = 0.5

#: The share of the head's reads a ``random`` segment must rest on before its distinct ratio can
#: veto a sample index. A segment only a trace of longer reads reaches speaks for those reads, not
#: for the file: two 10 bp reads beside 598 of one 8 bp oligo are two distinct values, a ratio of 1.
#: It abstains only while another span speaks for the file; a short read trimmed until few reads
#: reach the end of its one random segment is still heard, so it is not waved through as an index.
_INDEX_VETO_MIN_SHARE = 0.05

#: The shortest opening ``constant`` segment that makes a short read a sample index carrying a UMI.
#: A unique-dual-index adapter with a UMI is read as an i7 of 8 bp of index and 9 bp of UMI, so the
#: random bases after its oligo do not repeat, by design. A plate barcode cannot open with one oligo
#: (it is a pool of 96 or more), so a short read that does is an index whatever follows it. Sample
#: index oligos are 6 to 10 bp; a shorter constant opener is a fixed base or two, not an index.
_INDEX_OLIGO_MIN_LEN = 6


#: The strength at which **Unexplained recurrence** in a window a bulk winner declares cDNA asks a
#: human, on the default 2,000-read head. ADR-0058 records the measurement that set it; a move of
#: the read budget re-measures this bar.
UNEXPLAINED_RECURRENCE_BAR = 0.8

#: The winners :data:`UNEXPLAINED_RECURRENCE_BAR` was measured on. A KB entry with no barcode role
#: added later is not scanned until the bar is measured on its own runs: a small-RNA or amplicon-like
#: library repeats far more than bulk cDNA does, and would inherit a bar that was never set for it.
RECURRENCE_BAR_MEASURED_ON = frozenset({"bulk-rnaseq"})


def is_sample_index(obs: Observation) -> bool | None:
    """Is this leftover a technical sample index: index-sized, with reads that repeat?

    ``None`` when the file is longer than :data:`INDEX_MAX_LEN`, so the question does not arise;
    ``False`` when it is index-sized and its reads do not repeat. Every ``random`` segment must sit
    under :data:`_INDEX_DISTINCT_RATIO_MAX`; a ``constant`` one passes by construction. A random
    segment with no measured ratio has not shown that it repeats, and one resting on fewer than
    :data:`_INDEX_VETO_MIN_SHARE` of the head's reads cannot veto while another segment speaks. A
    read that opens with one oligo of at least :data:`_INDEX_OLIGO_MIN_LEN` bases is an index
    carrying a UMI, so the random bases after that oligo do not veto.

    **One predicate, two readers.** ``engine.index_tagged_roles`` sets a leftover aside only when
    this is ``True``, and :func:`_short_leftover_blockers` refuses a winner with no barcode role when
    it is ``False``, so among index-sized files the one the tagging declines is exactly the one the
    refusal names.
    """
    if obs.read_length.mode > INDEX_MAX_LEN:
        return None
    first = obs.segments[0] if obs.segments else None
    if (
        first is not None
        and first.kind == "constant"
        and first.start == 0
        and first.end - first.start >= _INDEX_OLIGO_MIN_LEN
    ):
        return True
    windows = {(w.start, w.end): w for w in obs.distinct_value_windows}
    floor = _INDEX_VETO_MIN_SHARE * obs.probe.n_reads_sampled
    voters = [windows.get((s.start, s.end)) for s in obs.segments if s.kind == "random"]
    heard = [w for w in voters if w is None or w.n_sampled >= floor]
    if heard or len(voters) < len(obs.segments):  # a trace abstains only beside another speaker
        voters = heard
    return all(w is not None and w.distinct_ratio < _INDEX_DISTINCT_RATIO_MAX for w in voters)


@dataclass(frozen=True)
class Escalation:
    """The escalation verdict: ranked candidates plus any conflicts / questions / blockers."""

    candidates: list[Candidate]
    conflicts: list[Conflict] = field(default_factory=list)
    questions: list[Question] = field(default_factory=list)
    blockers: list[Blocker] = field(default_factory=list)
    rung_reached: int = 0
    winner: str | None = None


def escalate(
    evaluations: list[TechEvaluation],
    observations: list[Observation],
    specs: dict[str, Spec],
    hypothesis_value: str | None,
    hypothesis_id: str | None,
    hypothesis_confidence: float,
    *,
    breaks_ties: bool = True,
) -> Escalation:
    """Turn scored technologies into a single terminal verdict.

    ``breaks_ties`` is off when the text names a technology off the support list. The hypothesis
    then still raises its Blockers and Conflicts, and a tie stays a question.
    """
    integrity = _integrity_blockers(observations)
    if integrity:
        return Escalation(candidates=[], blockers=integrity, rung_reached=2)

    # `tech` is the LAST key and it is here for determinism, not for judgement: two candidates can tie
    # on (value, rung) exactly — benign twins do it BY CONSTRUCTION, since they are byte-identical
    # — and without a final tiebreak the ordering falls through to the KB dict's iteration order. The
    # representative of an equivalence class is arbitrary; it still has to be arbitrary the SAME way on
    # every run, or `candidates[0].technology` flips between runs of an unchanged input.
    valid = sorted((e for e in evaluations if e.valid), key=lambda e: (-e.value, -e.rung, e.tech))
    if not valid:
        blocker = _no_candidate_blocker(evaluations, hypothesis_value, specs)
        return Escalation(candidates=[], blockers=[blocker], rung_reached=2)

    # Within the score tie (candidates within θ of the best), the STRONGER evidence TIER wins: rung 3
    # (an onlist was consulted) outranks rung-2 geometry, so a lower-rung look-alike is DOMINATED, not a
    # divergent-tie question. That is how onlist evidence separates a specific chemistry from the generic
    # bulk fallback that merely failed to be forbidden — but only WITHIN θ. On OVER-LENGTH reads a 75 bp
    # barcode read is also a fine cDNA, so bulk edges the real chemistry out by more than θ and, without
    # help, a single-cell library whose whitelist *hit* (#7) collapses to bulk at exit 0. So anchor the
    # tie on the barcoded candidate whose onlist positively matched, letting its decisive rung-3
    # evidence win. The gate is ``barcode_onlist_hit`` (the whitelist ACTUALLY matched), NOT rung 3 (an
    # onlist was merely consulted): a random ~100 bp bulk read passes a barcode read's over-length
    # geometry gate and reaches rung 3 with a FAILING onlist, and must stay bulk. Canonical single-cell
    # already out-scores bulk (a short barcode read is a poor cDNA), so there the anchor is a no-op.
    #
    # A SECOND way a barcodeless top must yield, and it arrived with read sets (ADR-0029): a fallback
    # whose active read set consumes FEWER files can win while leaving one of them unexplained. A
    # single-end bulk set seats its one cDNA role on the cDNA mate of a 10x deposit, orphans the 28 bp
    # barcode read at ``λ/1`` and still scores 0.75 against a barcoded candidate whose whitelist MISSED
    # (0.57) — so a barcoded library whose barcodes match no shipped list resolved to bulk at exit 0
    # instead of refusing, which is a plausible gene-count matrix rather than a recoverable refusal.
    # The over-length case above must NOT be caught by this and is not: there bulk seats every file, so
    # it orphans nothing, and a random 100 bp read that merely passes a barcode read's over-length gate
    # still stays bulk. The distinguishing fact is EXPLANATION, not score — a deposit holding a read
    # this chemistry cannot seat at all is not this chemistry's deposit.
    anchor = valid[0]
    if _barcode_read_id(specs[anchor.tech]) is None:
        barcoded = [e for e in valid if _barcode_read_id(specs[e.tech]) is not None]
        hit = next((e for e in barcoded if e.barcode_onlist_hit), None)
        seats_dropped = next(
            (e for e in barcoded if seats_a_file_the_fallback_dropped(e, anchor, specs[e.tech])),
            None,
        )
        anchor = hit or seats_dropped or anchor
    best_value = anchor.value
    tie = [e for e in valid if best_value - e.value <= _THETA]
    # The whitelist that HIT is the arbiter. Among the tie, a barcoded candidate whose onlist positively
    # matched (``barcode_onlist_hit``) dominates a same-rung sibling whose onlist did NOT — the failing
    # sibling reached rung 3 by consulting an onlist that came up empty, exactly the FAILING-onlist case
    # the anchor above already refuses to hand the win to. Without this, two chemistries that differ ONLY
    # by whitelist (10x 3' v3 vs Multiome GEX — 3M-february-2018 vs 737K-arc-v1) tie on an over-length
    # read where the barcode read is also a fine cDNA: the non-hitting sibling takes the swapped-role
    # seat, out-scores the honest whitelist-hitting one, and turns a settled call into a divergent
    # ask-human that collapses to bulk. So prefer ``barcode_onlist_hit`` in the ordering, and drop a
    # non-hitting sibling from the divergent set when the winner's whitelist hit — the bytes decided it.
    top = sorted(tie, key=lambda e: (-int(e.barcode_onlist_hit), -e.rung, -e.value, e.tech))[0]
    top_spec = specs[top.tech]
    rung = max(e.rung for e in tie)

    contenders = [
        e
        for e in tie
        if e.tech != top.tech
        and e.rung >= top.rung
        and not (top.barcode_onlist_hit and not e.barcode_onlist_hit)
    ]
    equivalent_ties = [
        e
        for e in contenders
        if is_processing_equivalent(top_spec, e.tech)
        or is_processing_equivalent(specs[e.tech], top.tech)
    ]
    divergent_ties = [e for e in contenders if e not in equivalent_ties]

    conflicts = _detect_conflicts(
        hypothesis_value,
        hypothesis_id,
        hypothesis_confidence,
        top,
        top_spec,
        observations,
        specs,
        rung,
    )
    collapse = _single_cell_collapse_conflict(
        hypothesis_value, hypothesis_id, hypothesis_confidence, top, top_spec, observations, specs
    )
    if collapse is not None:
        conflicts.append(collapse)
    reverse = _bulk_asserted_single_cell_observed(
        hypothesis_value, hypothesis_id, hypothesis_confidence, top, top_spec, observations, specs
    )
    if reverse is not None:
        conflicts.append(reverse)
    # Pre-trimming can only be judged once a role is known — it is variable length *on a read the
    # chemistry says is fixed*, so it needs the winner's assignment, not raw bytes. Hence here and
    # not in `_integrity_blockers`.
    trimmed = _pretrimmed_blockers(top, top_spec, observations)
    if trimmed:
        return Escalation(candidates=[], blockers=trimmed, conflicts=conflicts, rung_reached=rung)
    barcode_absent = _barcodeless_seated_blocker(top, top_spec, valid)
    if barcode_absent is not None:
        return Escalation(
            candidates=[], blockers=[barcode_absent], conflicts=conflicts, rung_reached=rung
        )
    never_deposited = _barcodeless_subset_blocker(
        top, top_spec, evaluations, hypothesis_value, specs
    )
    if never_deposited is not None:
        return Escalation(
            candidates=[], blockers=[never_deposited], conflicts=conflicts, rung_reached=rung
        )
    unexplained = _short_leftover_blockers(top, top_spec, observations)
    if unexplained:
        return Escalation(
            candidates=[], blockers=unexplained, conflicts=conflicts, rung_reached=rung
        )
    equiv_members = sorted(set(top.equivalence_members) | {e.tech for e in equivalent_ties})

    if not divergent_ties:
        candidates = [_candidate(top, equiv_members, rung)]
        candidates += [_candidate(e, e.equivalence_members, rung) for e in valid if e is not top]
        return Escalation(
            candidates=candidates, conflicts=conflicts, rung_reached=rung, winner=top.tech
        )

    # a processing-divergent tie: metadata (rung 0) may still disambiguate; else a human question.
    settled = (
        _metadata_disambiguation(hypothesis_value, top, divergent_ties, specs)
        if breaks_ties
        else None
    )
    if settled is not None:
        picked, named_exactly = settled
        # The rung recorded per field is the one that SETTLED it, not the one the tie was reached at.
        # Where the assertion NAMED the leaf, the bytes tied at 2 or 3 and could not separate these
        # specs at all -- that is what a divergent tie is -- so the step that decided it is rung 0.
        # This read `max(rung, 0)` for as long as it existed, a no-op over a non-negative rung, and so
        # recorded the byte rung every time: the manifest said the bytes had settled a question the
        # bytes had just failed.
        #
        # A FAMILY term is the other case and keeps the byte rung. There the prose narrowed the field
        # and the bytes still chose the leaf within it, which is the whole content of "a family term
        # narrows, it does not conflict" -- and that narrowing already has its own resolved record,
        # so crediting it here would both misattribute the decision and say it twice.
        settled_rung = 0 if named_exactly else rung
        candidates = [_candidate(picked, picked.equivalence_members, settled_rung)]
        candidates += [_candidate(e, e.equivalence_members, rung) for e in valid if e is not picked]
        return Escalation(
            candidates=candidates,
            conflicts=(
                [*conflicts, _metadata_settled_conflict(picked, top, hypothesis_confidence)]
                if named_exactly
                else conflicts
            ),
            rung_reached=settled_rung,
            winner=picked.tech,
        )

    question = _divergent_question(top, divergent_ties, specs)
    # `top` leads, exactly as it does on the two decided paths above. This branch used to hand back
    # `valid` in raw-score order, which on an over-sequenced read puts BULK first: the anchor and the
    # `barcode_onlist_hit` preference had already established that the whitelist-hitting barcoded
    # candidate is the one the library lands on, and then the question path threw that ordering away.
    # `candidates[0]` is what `fill` composes and what the grader reads as `library.chemistry`, so an
    # honest question about which of two chemistries applies was reporting a third one nobody was
    # asking about.
    candidates = [_candidate(top, top.equivalence_members, rung)]
    candidates += [_candidate(e, e.equivalence_members, rung) for e in valid if e is not top]
    return Escalation(
        candidates=candidates,
        conflicts=conflicts,
        questions=[question],
        rung_reached=7,
        winner=None,
    )


#: The kinds of reason the guard after a bulk win collects, each naming the resolved Conflict an
#: assertion leaves, ``conflict-<kind>-asserted-<winner>``.
GuardKind = Literal[
    "unexplained-recurrence", "unscorable-file", "constant-block", "read-name-tag", "method-name"
]


@dataclass(frozen=True)
class GuardReason:
    """One reason the guard after a bulk win has to doubt it, kept apart until the guard decides.

    ``prompt`` is this reason's part of the Question's text: what fired, with evidence that names
    files, windows or records and never quotes a read or a k-mer. ``observed`` is the side an
    operator's assertion overrules, and ``finding`` opens the note of the resolved Conflict that
    keeps it; ``kind`` names that Conflict, ``conflict-<kind>-asserted-<winner>``.
    """

    kind: GuardKind
    prompt: str
    observed: ConflictPosition
    finding: str


def guard_bulk_win(
    esc: Escalation,
    specs: dict[str, Spec],
    heads: dict[str, tuple[Observation, list[str]]],
    seated: dict[str, str],
    lanes: list[list[str]],
    operator_value: str | None,
    hypothesis_confidence: float,
    records: Sequence[ArchiveRecord],
) -> Escalation:
    """Ask a human before a winner with no barcode role stands, when anything gives reason to doubt it.

    A DRUG-seq plate sequenced 2x150 is two long reads to the bulk fallback, which explains every
    byte by geometry and wins with nothing standing against it; the plate then compiles as one
    sample. So once such a winner stands with no Blocker and no open Conflict, the guard collects
    every reason to doubt it, then decides once: **Unexplained recurrence** in a window the winner
    declares cDNA (see :func:`_unexplained_recurrence`), a file in which the scan could score no
    window at all (see :func:`_unscorable_files`), a constant block in such a read (see
    :func:`_constant_blocks`), read names that end in tags that differ (see
    :func:`_read_name_tags`), and an archive record of the run that names a sample-pooled method
    (see :func:`_method_names`). ``seated`` maps each file of the run to the role the manifest will
    give it, a surplus lane that joins a role after the assignment included, so every lane of a
    cDNA read is judged. ``lanes`` groups the run's files so that read i of each file in a group is
    one spot. ``records`` are the experiment and study records the join links to
    the run; they only add a reason, and never enter the evidence or move the winner. Any reason
    asks one Question listing them all, and the compile stops at exit 4. A barcoded winner, or one
    whose sample is one cell, is never checked, so its verdict cannot move; nor is a winner outside
    :data:`RECURRENCE_BAR_MEASURED_ON`, whose runs the checks were never measured on. A record that
    files the run under a library strategy that is not RNA (see :func:`_strategy_veto`) is no reason
    but an open Conflict beside the Question, in the same stop.

    An operator's assertion that names the winner (``operator_value``) answers the question before
    it is asked: the chemistry is then settled at rung 0 on an ``asserted`` basis with one resolved
    Conflict per reason, and the strategy Conflict resolved, the way an assertion that breaks a
    processing-divergent tie is recorded. A
    harvested or recipe hypothesis does not answer it, because the question is for a person and
    prose naming bulk RNA-seq is common in a plate-barcoded paper.
    """
    if (
        esc.winner is None
        or esc.blockers
        or esc.questions
        or any(c.status == "open" for c in esc.conflicts)
    ):
        return esc
    # Only a winner the bar was measured on is checked. That leaves out every barcoded winner, a
    # one-cell-per-file plate such as Smart-seq3, and any KB entry added after the measurement.
    if esc.winner not in RECURRENCE_BAR_MEASURED_ON:
        return esc
    top = next(c for c in esc.candidates if c.technology == esc.winner)
    cdna = _cdna_reads(seated, specs[esc.winner], heads)
    scans = _scan_cdna(cdna, heads, lanes)
    declared = _declared_cdna(cdna, heads)
    checks = (
        _unexplained_recurrence(top, scans),
        _unscorable_files(top, scans),
        _constant_blocks(top, declared),
        _read_name_tags(top, declared),
        _method_names(top, records),
    )
    reasons = [r for r in checks if r]
    # Checked here, after the gate on an open Conflict, so that it joins the reasons in one stop
    # rather than ending the guard before they are collected.
    veto = _strategy_veto(top, records)
    if not reasons and veto is None:
        return esc
    if resolve_chemistry_id(operator_value, specs) == esc.winner:
        settled = top.model_copy(update={"rung_resolved": {**top.rung_resolved, "chemistry": 0}})
        return replace(
            esc,
            candidates=[settled if c is top else c for c in esc.candidates],
            conflicts=[
                *esc.conflicts,
                *(_guard_settled_conflict(top, r, hypothesis_confidence) for r in reasons),
                *([_settle_strategy_veto(veto, top.technology)] if veto else []),
            ],
            rung_reached=0,
        )
    opened = [*esc.conflicts, *([veto] if veto else [])]
    if not reasons:
        # An open Conflict alone stops at exit 4 and leaves the winner standing, as every other
        # observed-against-asserted Conflict does.
        return replace(esc, conflicts=opened)
    return replace(
        esc,
        conflicts=opened,
        questions=[_guard_question(esc.winner, reasons)],
        rung_reached=7,
        winner=None,
    )


@dataclass(frozen=True)
class _CdnaScan:
    """One fixed range a winner declares cDNA, in one file, and what the recurrence scan found."""

    basename: str
    sha: str
    start: int
    end: int
    scan: RecurrenceScan


#: Each seated file whose read the winner declares cDNA, by hash, with the fixed cDNA ranges of
#: that read; an end is ``None`` when neither the element nor the read declares one.
_CdnaReads = list[tuple[str, list[tuple[int, int | None]]]]


def _cdna_reads(
    seated: dict[str, str], spec: Spec, heads: dict[str, tuple[Observation, list[str]]]
) -> _CdnaReads:
    """Each seated file with a head whose read the winner declares cDNA, and its fixed ranges.

    Every lane of a read is seated on its role, so each lane comes on its own. A floating cDNA
    element has no fixed range, so a read holding only those comes with none.
    """
    reads = {r.id: r for r in spec.reads}
    out: _CdnaReads = []
    for sha, role in sorted(seated.items(), key=lambda item: (item[1], item[0])):
        if sha not in heads or role not in reads:
            continue
        read = reads[role]
        cdna = [el for el in read.elements if el.type == "cdna"]
        if cdna:
            ranges = [(el.start, el.end or read.max_len) for el in cdna if el.start is not None]
            out.append((sha, ranges))
    return out


def _scan_cdna(
    cdna: _CdnaReads, heads: dict[str, tuple[Observation, list[str]]], lanes: list[list[str]]
) -> list[_CdnaScan]:
    """Scan each fixed range the winner declares cDNA, in every seated file with a head.

    ``heads`` maps a file hash to its Observation and the reads already in memory. The files of
    each group in ``lanes`` are prepared together by :func:`prepare_spots`, a file the winner left
    unassigned included, so a spot dropped or collapsed goes from every file of its group and from
    no other. A range with no declared end runs to the longest prepared read.
    """
    prepared = {
        sha: head
        for lane in lanes
        for sha, head in zip(lane, prepare_spots([heads[sha][1] for sha in lane]), strict=True)
    }
    scans: list[_CdnaScan] = []
    for sha, ranges in cdna:
        head = prepared[sha]
        for start, declared_end in ranges:
            end = declared_end or max((len(s) for s in head), default=0)
            scan = recurrence_scan(head, start, end)
            scans.append(_CdnaScan(heads[sha][0].file.basename, sha, start, end, scan))
    return scans


def _unexplained_recurrence(top: Candidate, scans: list[_CdnaScan]) -> GuardReason | None:
    """Values that repeat beside new flanks in a window the winner declares cDNA.

    A plate's well barcode repeats a pool of values at a fixed offset, each beside a different UMI,
    and cDNA does not. Strength at :data:`UNEXPLAINED_RECURRENCE_BAR` or more in any file is one
    reason. The window reported is a candidate for review, and nothing copies it into a read
    layout, a recipe or a STARsolo parameter.
    """
    strong = [
        (c.basename, c.sha, c.scan.strongest)
        for c in scans
        if c.scan.strongest is not None
        and (c.scan.strongest.strength or 0.0) >= UNEXPLAINED_RECURRENCE_BAR
    ]
    if not strong:
        return None
    evidence = "; ".join(_recurrence_evidence(name, w) for name, _sha, w in strong)
    winner = top.technology
    name, sha, w = max(strong, key=lambda s: s[2].strength or 0.0)
    return GuardReason(
        kind="unexplained-recurrence",
        prompt=(
            f"Unexplained recurrence: {evidence} (the bar is {UNEXPLAINED_RECURRENCE_BAR:.2f}). "
            f"{winner} calls this read cDNA, and no validated read layout or whitelist explains "
            "values that repeat at a fixed offset, "
            f"{_must_review(winner)}. The window is a candidate for review, not a coordinate for a "
            "read layout or a STARsolo parameter."
        ),
        observed=_observed(
            f"unexplained recurrence in {name} at [{w.start},{w.start + w.k})",
            [sha],
            confidence=min(w.strength or 0.0, 1.0),
        ),
        finding="a window the winner declares cDNA repeats beyond chance and nothing in the KB "
        "explains it",
    )


def _unscorable_files(top: Candidate, scans: list[_CdnaScan]) -> GuardReason | None:
    """Files the winner declares cDNA in which the scan could score no window, judged per file.

    Such a file can show neither a pool of values nor its absence: too few reads reached a window
    to test, or every window holds one value in so many reads that the scan reads it as constant
    sequence. Missing evidence is not proof of a barcodeless library, so every such file of the run
    goes into one reason that names each file and why.
    """
    by_file: dict[str, list[_CdnaScan]] = {}
    for c in scans:
        by_file.setdefault(c.sha, []).append(c)
    unscored = [
        ranges for ranges in by_file.values() if all(c.scan.strongest is None for c in ranges)
    ]
    if not unscored:
        return None
    evidence = "; ".join(
        f"{ranges[0].basename} " + ", ".join(_unscored_evidence(c) for c in ranges)
        for ranges in unscored
    )
    names = ", ".join(ranges[0].basename for ranges in unscored)
    winner = top.technology
    return GuardReason(
        kind="unscorable-file",
        prompt=(
            f"Unscorable file: {evidence}. {winner} calls each read named here cDNA, but with no "
            "window scored the scan cannot tell cDNA from a pool of barcode values there, "
            f"{_must_review(winner)}."
        ),
        observed=_observed(f"no window scored in {names}", [ranges[0].sha for ranges in unscored]),
        finding="a file the winner declares cDNA has no window the scan could score, so nothing "
        "showed it holds no pool of barcode values",
    )


#: A file's read names carry a moved UMI or barcode when this share of them hold a tag ...
NAME_TAG_SHARE = 0.9
#: ... and at least this share of those tags differ, so one sample index repeated is not one. On the
#: corpus the pool whose UMI sits in every read name passes both, with 0.78 of its tags distinct,
#: and no bulk run or hard negative does (docs/research/unexplained-recurrence-corpus-2026-12-11.md).
NAME_TAG_DISTINCT_SHARE = 0.5


def _declared_cdna(
    cdna: _CdnaReads, heads: dict[str, tuple[Observation, list[str]]]
) -> list[tuple[Observation, list[tuple[int, int]]]]:
    """Each seated file whose read the winner declares cDNA, with its fixed cDNA ranges.

    These checks read the raw head the probe summarised, as the measurement did, and not the
    spots the recurrence scan prepares. A range with no declared end runs to the head's width.
    """
    out: list[tuple[Observation, list[tuple[int, int]]]] = []
    for sha, ranges in cdna:
        obs = heads[sha][0]
        width = len(obs.per_cycle_composition)
        out.append((obs, [(start, end or width) for start, end in ranges]))
    return out


def _constant_blocks(
    top: Candidate, declared: list[tuple[Observation, list[tuple[int, int]]]]
) -> GuardReason | None:
    """A constant block inside a read the winner declares cDNA: a linker, primer or poly-T.

    A plate split per sample before deposit keeps the long barcode read it was built around, and
    its barcode no longer repeats a pool of values once one well is left; what stays is the fixed
    sequence beside it. All such files of the run fold into one reason, naming each block's columns
    and its share, never its bases.
    """
    found = [
        (obs, block)
        for obs, ranges in declared
        for start, end in ranges
        if (block := constant_block(obs.per_cycle_composition, start, end)) is not None
    ]
    if not found:
        return None
    evidence = "; ".join(
        f"{obs.file.basename} at [{b.start},{b.end}), each column at least {b.share:.2f} one base"
        for obs, b in found
    )
    files = list({obs.file.sha256: obs.file.basename for obs, _b in found}.items())
    winner = top.technology
    return GuardReason(
        kind="constant-block",
        prompt=(
            f"Constant block: {evidence} (a block is {CONSTANT_BLOCK_MIN_COLUMNS} or more columns, "
            f"each with at least {CONSTANT_BLOCK_SHARE:.2f} of its called bases one base). "
            f"{winner} calls this read cDNA, and cDNA holds no fixed sequence at a fixed offset, "
            f"{_must_review(winner)}."
        ),
        observed=_observed(
            f"constant block in {', '.join(name for _sha, name in files)}",
            [sha for sha, _name in files],
        ),
        finding="a read the winner declares cDNA holds a constant block at a fixed offset",
    )


def _read_name_tags(
    top: Candidate, declared: list[tuple[Observation, list[tuple[int, int]]]]
) -> GuardReason | None:
    """Read names that carry a tag of bases that differs from read to read: a moved UMI or barcode.

    One field position of the names is enough, whatever the others hold. All such files of the run
    fold into one reason, naming each file's shares, never a tag.
    """
    tagged: list[tuple[Observation, ReadNameTagShares]] = []
    for obs, _ranges in declared:
        for tag in obs.read_name.tags:
            if tag.share >= NAME_TAG_SHARE and tag.distinct_share >= NAME_TAG_DISTINCT_SHARE:
                tagged.append((obs, tag))
                break
    if not tagged:
        return None
    evidence = "; ".join(
        f"{obs.file.basename}: {tag.share:.2f} of the read names carry a "
        f"tag of bases, {tag.distinct_share:.2f} of those tags distinct"
        for obs, tag in tagged
    )
    winner = top.technology
    return GuardReason(
        kind="read-name-tag",
        prompt=(
            f"Read-name tag: {evidence} (the bar is {NAME_TAG_SHARE:.2f} tagged and "
            f"{NAME_TAG_DISTINCT_SHARE:.2f} distinct). A tag that differs from read to read is a "
            "UMI or barcode moved out of the read, which bulk RNA-seq does not carry, "
            f"{_must_review(winner)}."
        ),
        observed=_observed(
            f"read-name tag in {', '.join(obs.file.basename for obs, _tag in tagged)}",
            [obs.file.sha256 for obs, _tag in tagged],
        ),
        finding="the read names of a file the winner declares cDNA end in tags that differ",
    )


#: The free text the method-name check reads, by record level: what the archive reader hands harvest
#: about how the library was built and what the study did. An alias is an id, not a description.
METHOD_TEXT = {
    "experiment": (
        "experiment_title",
        "design_description",
        "library_name",
        "library_construction_protocol",
    ),
    "project": ("study_title", "study_abstract"),
}


def _method_names(top: Candidate, records: Sequence[ArchiveRecord]) -> GuardReason | None:
    """An experiment or study record of the run that names a sample-pooled method.

    Such a library holds several samples told apart by a barcode inside a read, and a deposit of
    only its cDNA read, or of one split per sample, leaves nothing in the bytes to show it. Code
    reads the names, with no model. Every hit of the run folds into one reason that names the
    record, the field and the method.
    """
    hits = [
        (record.accession, label, name)
        for record in records
        for label in METHOD_TEXT.get(record.level, ())
        if (text := record.text(label))
        for name, pattern in sample_pooled_methods()
        if pattern.search(text)
    ]
    if not hits:
        return None
    evidence = "; ".join(f"{acc} {label} names {name}" for acc, label, name in hits)
    names = ", ".join(dict.fromkeys(name for _acc, _label, name in hits))
    winner = top.technology
    return GuardReason(
        kind="method-name",
        prompt=(
            f"Method name: {evidence}. A sample-pooled method holds several samples in one library, "
            f"told apart by a barcode inside a read, {_must_review(winner)}."
        ),
        observed=ConflictPosition(
            value=f"the records name {names}",
            basis="asserted",
            evidence=sorted({acc for acc, _label, _name in hits}),
            confidence=1.0,
        ),
        finding="an archive record of the run names a sample-pooled method",
    )


#: The library strategies whose libraries are RNA, from the ``typeLibraryStrategy`` vocabulary of the
#: SRA experiment schema: each is one whose documentation there says it sequences RNA, a
#: transcriptome or cDNA, or, for Inverse rRNA, depletes ribosomal RNA from one. Read from the
#: schema ENA publishes, at
#: https://github.com/enasequence/schema/blob/21aab62650e2f918b79d610c22d0d2b1b3b1e050/src/main/resources/uk/ac/ebi/ena/sra/schema/SRA.experiment.xsd
#: AMPLICON ("PCR or RT-PCR products") and Targeted-Capture name no molecule, and they are left out
#: on purpose: a bulk win filed under either asks a human.
RNA_LIBRARY_STRATEGIES = frozenset(
    {
        "RNA-Seq",
        "ssRNA-seq",
        "snRNA-seq",
        "miRNA-Seq",
        "ncRNA-Seq",
        "FL-cDNA",
        "EST",
        "RIP-Seq",
        "Ribo-Seq",
        "Inverse rRNA",
    }
)
#: The vocabulary's own "library strategy not listed", which declares nothing to disagree with.
_UNLISTED_STRATEGY = "OTHER"
_NOT_VETOED = frozenset(s.casefold() for s in (*RNA_LIBRARY_STRATEGIES, _UNLISTED_STRATEGY))


def _strategy_veto(top: Candidate, records: Sequence[ArchiveRecord]) -> Conflict | None:
    """An experiment record that files the run under a library strategy that is not RNA.

    The bytes say the winner, an RNA library, and the record says, for instance, ATAC-seq: an
    observed value against an asserted one, surfaced open for a human, never picked by code. Only
    the strategy is read. The library source is not, because RNA-Seq experiments filed as GENOMIC
    are common. A record with no strategy, or OTHER, declares nothing and raises nothing.
    """
    declared = sorted(
        {
            (record.accession, attr.value.strip())
            for record in records
            for attr in record.attributes
            if attr.name == "library_strategy" and attr.value.strip()
        }
    )
    vetoing = [(acc, s) for acc, s in declared if s.casefold() not in _NOT_VETOED]
    if not vetoing:
        return None
    return Conflict(
        id=f"conflict-library-strategy-{top.technology}",
        field="library.chemistry",
        kind="observed_vs_asserted",
        positions=[
            ConflictPosition(
                value=top.technology,
                basis="observed",
                evidence=sorted(top.role_assignment.assignment.values()),
                confidence=0.99,
            ),
            ConflictPosition(
                value=", ".join(dict.fromkeys(s for _acc, s in vetoing)),
                basis="asserted",
                evidence=sorted({acc for acc, _s in vetoing}),
                confidence=1.0,
            ),
        ],
        decidable_by=["user"],
        status="open",
    )


def _settle_strategy_veto(veto: Conflict, winner: str) -> Conflict:
    """The strategy Conflict, resolved by an assertion naming the winner."""
    return veto.model_copy(
        update={
            "status": "resolved",
            "resolution": Resolution(
                chosen_value=winner,
                basis="asserted",
                rung=0,
                decided_by="code",
                note=(
                    "an experiment record files the run under a library strategy that is not RNA; "
                    "an assertion named the winner, so it stands on that assertion at rung 0"
                ),
            ),
        }
    )


def _must_review(winner: str) -> str:
    """The clause every reason's prompt closes on."""
    return f"so a human must review the library before it compiles as {winner}"


def _observed(value: str, evidence: list[str], *, confidence: float = 1.0) -> ConflictPosition:
    """What the bytes showed, the side of a reason an operator's assertion overrules."""
    return ConflictPosition(value=value, basis="observed", evidence=evidence, confidence=confidence)


def _unscored_evidence(c: _CdnaScan) -> str:
    """Why one range had no window scored, as numbers only."""
    if c.scan.too_thin:
        why = f"no window had {RECURRENCE_MIN_TESTED} reads to test"
    else:
        why = (
            f"every window with {RECURRENCE_MIN_TESTED} reads to test has one value in more "
            f"than {RECURRENCE_CONSTANT_SHARE:.0%} of them, so the scan reads it as constant "
            "sequence"
        )
    return f"[{c.start},{c.end}): {why}"


def _recurrence_evidence(basename: str, w: WindowRecurrence) -> str:
    """One window's numbers, which carry no read and no k-mer."""
    return (
        f"{basename} at [{w.start},{w.start + w.k}): {w.n_tested} reads tested, "
        f"{w.recurrent_share or 0.0:.2f} of them share their value with another read, the most "
        f"common value holds {w.top_share or 0.0:.3f}, flank diversity "
        f"{w.flank_diversity or 0.0:.2f}, strength {w.strength or 0.0:.2f}"
    )


def _guard_question(winner: str, reasons: list[GuardReason]) -> Question:
    """The one stop: every reason, then the two ways forward."""
    return Question(
        id="q-bulk-guard",
        field="library.chemistry",
        prompt=(
            " ".join(r.prompt for r in reasons)
            + " If the library is barcoded, add a KB entry with `seqforge-kb-author`: a spec needs "
            "the barcode and UMI coordinates, the whitelist and the barcode-to-well map. If it is "
            f"{winner}, confirm it with `--assert-chemistry {winner}`."
        ),
        options=[winner],
        decidable_by=["user"],
        rung=7,
    )


def ask_about_technology(esc: Escalation, technologies: Sequence[str]) -> Escalation:
    """Ask a person when the text names ``technologies`` that are not on the support list.

    The reads cannot answer: they can look like those of a technology that seqforge takes. The text
    cannot either: it can be about another library of the study, as where a 10x 5' V(D)J kit also made
    the expression library. A library that is refused already gets no question.
    """
    if esc.blockers:
        return esc
    options = next((q.options for q in esc.questions), [esc.candidates[0].technology])
    either = " or ".join(technologies)
    question = Question(
        id="q-technology-not-on-list",
        field="library.chemistry",
        prompt=(
            f"The text names {' and '.join(technologies)}, which the support list does not take. The "
            f"reads of this library look like {' or '.join(options)}. If the library is {either}, "
            "leave its files out of the run. If it is not, pass `--assert-chemistry` with one of "
            "the options. That answer holds for every library in the run, so compile libraries of "
            "different technologies in separate runs."
        ),
        options=options,
        decidable_by=["user"],
        rung=7,
    )
    return replace(esc, questions=[*esc.questions, question], rung_reached=7, winner=None)


def _guard_settled_conflict(top: Candidate, reason: GuardReason, confidence: float) -> Conflict:
    """A reason an assertion naming the winner overruled, kept so the artifact says who did."""
    return Conflict(
        id=f"conflict-{reason.kind}-asserted-{top.technology}",
        field="library.chemistry",
        positions=[
            ConflictPosition(
                value=top.technology,
                basis="asserted",
                evidence=sorted(top.role_assignment.assignment.values()),
                confidence=confidence,
            ),
            reason.observed,
        ],
        kind="other",
        decidable_by=["user"],
        status="resolved",
        resolution=Resolution(
            chosen_value=top.technology,
            basis="asserted",
            rung=0,
            decided_by="code",
            note=(
                f"{reason.finding}; an assertion named the winner, so it stands on that assertion "
                "at rung 0 and not on the bytes"
            ),
        ),
    )


def _declared_fixed_length(spec: Spec, read: Read) -> tuple[int, int | None] | None:
    """A read's declared fixed length and its over-length escape, or ``None`` if it is not fixed-cycle.

    Fixed either by ``min_len == max_len`` (a bare geometry) OR by a ``segment_length`` requires —
    which is how an over-length-capable read (a 10x R1) declares its canonical length while ``max_len``
    stays null. Returning the ``over_length_min`` lets the caller exempt a genuinely over-length read.
    """
    if read.min_len is not None and read.min_len == read.max_len:
        return read.min_len, None
    for t in spec.signature.requires:
        if isinstance(t, SegmentLength) and t.read == read.id:
            return t.length, t.over_length_min
    return None


def _pretrimmed_blockers(
    top: TechEvaluation, spec: Spec, observations: list[Observation]
) -> list[Blocker]:
    """A fixed-cycle read whose reads have mostly LEFT that length => someone trimmed before uploading.

    This is the quiet failure the escalation ladder is built around, and it survives every other
    check by construction. ``read_length_compatible`` matches on the **mode**, and a mode says nothing
    about how many reads are at it — so a barcode read most of which has been trimmed off 28 bp scores
    exactly like a clean one and wins its candidate outright. Nothing downstream looks again: STARsolo
    reads the barcode from a fixed offset, and on a shifted read that offset is an arbitrary 16-mer. It
    matches no whitelist, the cell is dropped, the matrix comes out thin, and STAR exits 0.

    A fixed-cycle Illumina run does not move its reads off the length it was configured for. If most
    of the technical read has left that length, a trimmer ran — and cutadapt/trimmomatic do not know a
    barcode from an adapter.

    **Where "most" is** — ``_MODE_SHARE_MIN``. Asking for a share rather than for uniformity is the
    whole of #190. The gate used to be ``n_distinct == 1``: one read a single base short in a
    2 000-read head refused the dataset at exit 3, with no appeal and no remedy short of re-fetching a
    file that was never wrong — while the Observation carried the share that separates a 0.05% ragged
    tail from a library whose offsets moved, and nothing asked it.

    An OVER-LENGTH read (a barcode read sequenced past CB+UMI) is exempt whatever its share: its
    length varies only in the junk tail, while CB/UMI stay at their fixed offsets, so that variation is
    not a trimmed barcode. The canonical length is still enforced — a read sitting AT its declared
    length, most of whose reads have left it, is trimmed and blocks.

    **The WINNING read set's reads, not the maximal set's.** The claim is about a file this library
    actually has: a read the winning configuration does not carry has no seated file to measure, so a
    maximal-set loop would only ever reach the `continue` below. Saying which set is meant is the point
    — a predicate over a spec's reads has two readings now, and the type system asks neither.
    """
    by_sha = {o.file.sha256: o for o in observations}
    assigned = top.role_assignment_shas()
    blockers: list[Blocker] = []
    for read in spec.reads_in(top.read_set):
        fixed = _declared_fixed_length(spec, read)
        if fixed is None:
            continue
        declared, over_min = fixed
        sha = assigned.get(read.id)
        obs = by_sha.get(sha) if sha else None
        if obs is None or obs.read_length.mode_share >= _MODE_SHARE_MIN:
            continue
        if over_min is not None and obs.read_length.mode >= over_min:
            continue  # over-length: variation is in the junk tail, not the barcode
        role_id = read.id
        ref = obs.file.basename
        profile = obs.read_length
        blockers.append(
            Blocker(
                id=f"blk-pretrimmed-{obs.file.sha256[:8]}",
                code=BlockerCode.PRETRIMMED_VARIABLE_LENGTH,
                message=(
                    f"{ref}: {spec.identity.id} declares read {role_id!r} as fixed-cycle "
                    f"({declared} bp), but only {profile.mode_share:.0%} of the sampled reads sit at "
                    f"the modal length {profile.mode} — lengths span {profile.min_len}-"
                    f"{profile.max_len} bp across {profile.n_distinct} distinct values. A trimmer "
                    f"ran before upload, so barcode/UMI offsets may have shifted — counts would be "
                    f"silently wrong."
                ),
                # Naming the bucket is a lead; naming the verb that prints its URI is an
                # instruction. `seqforge io records <accession>` lists the submitter's own uploads
                # out of the record set the records stage already fetched. The pointer stays a
                # pointer: this gate is handed an evaluation and a spec, and threading a record set
                # in to print the concrete URI would put archive facts inside the byte resolver
                # (ADR-0033).
                remedy=(
                    f"Re-fetch the untrimmed original — {SUBMITTED_FILES_REMEDY} — or confirm the "
                    "technical read was excluded from trimming and re-probe."
                ),
                subject=BlockerSubject(kind="file", ref=ref),
                evidence=[obs.file.sha256],
            )
        )
    return blockers


def _barcodeless_seated_blocker(
    top: TechEvaluation, top_spec: Spec, valid: list[TechEvaluation]
) -> Blocker | None:
    """F1b — the winner is barcoded and its barcode role FILLED, yet no whitelist is hit.

    NO byte-consistent barcoded candidate hits a whitelist, though one WAS available to check
    (``barcode_onlist_available``). STARsolo would read barcodes from a read matching nothing and
    report ~0 valid barcodes at exit 0 — a silently empty matrix. Refuse instead.

    The gate is over ALL valid candidates, not just ``top``: if any barcoded leaf's whitelist positively
    matched, the data IS barcoded and the winner resolves to that leaf, so this must abstain. The case
    that forces it is the over-length v2/v3 tie — a 150 bp 10x v3 library where v2 edges v3 on raw score
    (so ``top`` is v2, whose 737K list misses) while v3's 3M list hits; blocking on ``top`` alone would
    refuse a perfectly good v3 dataset before the tie/hypothesis picks v3. Only a dataset where no
    barcoded chemistry matched at all is genuinely barcode-absent.

    Fires only where the whitelist is the arbiter: a bulk winner (no barcode role) is the
    ``_single_cell_collapse_conflict`` guard's job, and a chemistry whose whitelist was never consulted
    is not onlist-judgeable (abstain). Distinct from ``MISSING_TECHNICAL_READ``, where the barcode role
    is structurally UNFILLABLE — here the role is filled, the seated read just is not barcoded.
    """
    if _barcode_read_id(top_spec) is None:
        return None  # a bulk winner has no barcode role — the collapse guard's job, not this
    if any(e.barcode_onlist_hit for e in valid):
        return None  # some byte-consistent barcoded leaf DID hit — the data is barcoded, not absent
    if not top.barcode_onlist_available:
        return None  # no whitelist was consulted: absence is not decidable, defer to the geometry gates
    return Blocker(
        id=f"blk-barcode-absent-{top.tech}",
        code=BlockerCode.BARCODE_READ_ABSENT,
        message=(
            f"{top.tech} is barcoded, but no read carries whitelist-matchable barcodes: the seated "
            "barcode read matches the chemistry's whitelist only at chance. STARsolo would report "
            "near-zero valid barcodes and exit 0 with an empty matrix."
        ),
        # The fifth site saying "go ask SDL", and the one ADR-0033 did not enumerate — found by
        # implementing the other four. Leaving it would be worse than never touching any of them: a
        # reader who hit two of these would get two different answers to the same question, and the
        # stale one names the route that only *might* have the file over the one already on disk.
        remedy=(
            "Confirm the barcode/technical read was included — SRA drops it unless dumped with "
            f"`fasterq-dump --include-technical`. If it was stripped, {SUBMITTED_FILES_REMEDY}. "
            "Then re-probe."
        ),
        subject=BlockerSubject(kind="dataset", ref=top.tech),
    )


def _barcodeless_subset_blocker(
    top: TechEvaluation,
    top_spec: Spec,
    evaluations: list[TechEvaluation],
    hypothesis_value: str | None,
    specs: dict[str, Spec],
) -> Blocker | None:
    """F1c — a **barcodeless** winner on a **proper-subset** read set.

    It wins while an ASSERTED single-cell chemistry's barcode role is unfillable. The technical read
    was never deposited: refuse.

    **The degenerate twin of the orphan rule, and it needs its own condition because the orphan
    predicate provably cannot see it.** ``confuse.seats_a_file_the_fallback_dropped`` asks whether the
    fallback left a file another candidate seats as its barcode read — evidence living in a file the
    fallback declined to explain. Here there is no such file: the deposit is one cDNA read, the
    fallback's ``se`` set seats it, and nothing is orphaned. What is missing was never deposited at
    all, so the only witness is the ASSERTION — which is why this guard reads the hypothesis and that
    one does not.

    The shape it reads is :func:`_asserted_barcode_role_unfillable`, the same one
    :func:`_no_candidate_blocker` has always raised ``MISSING_TECHNICAL_READ`` on. That is deliberate
    rather than convenient: until read sets (ADR-0029), a single cDNA file made EVERY spec invalid —
    no spec could seat two roles on one file — so this dataset fell into that branch and refused
    there. ``bulk-rnaseq``'s ``se`` set then made one candidate valid, the branch became unreachable,
    and the refusal silently degraded into a question offering ``bulk-rnaseq`` (#309, GSE208154). One
    predicate, one blocker, two entrances.

    **Why a legitimate single-end bulk deposit cannot reach it.** The gate is an asserted chemistry
    that ``kb.match`` resolves to a BARCODED node; a deposit with no hypothesis, or one whose
    hypothesis names bulk (or names nothing the KB knows), returns ``None`` before anything else is
    asked. #277's headline case — one bulk FASTQ, no assertion — is untouched, and that is asserted in
    both directions in ``tests/test_resolve.py``.

    **Why the read set must be a PROPER subset.** A maximal-set bulk winner over an asserted
    single-cell chemistry is ``_single_cell_collapse_conflict``'s case and stays an open Conflict at
    exit 4: there the deposit's every file WAS explained, so a human is being shown a real
    disagreement between the bytes and the paper rather than a structural dead end. Scoping to a
    proper subset keeps this rule's blast radius equal to the feature that created the hole.
    """
    if _barcode_read_id(top_spec) is not None:
        return None  # a barcoded winner is F1b's case: the role is filled, not missing
    if top.read_set == FULL_READ_SET:
        return None  # the fallback explained the whole deposit — the collapse conflict's case
    hyp_tech = _asserted_barcode_role_unfillable(evaluations, hypothesis_value, specs)
    return None if hyp_tech is None else _missing_technical_read(hyp_tech)


def _short_leftover_blockers(
    top: TechEvaluation, top_spec: Spec, observations: list[Observation]
) -> list[Blocker]:
    """A winner with no barcode role left an index-sized file over that is not a sample index.

    GSE176150 is the shape: bulk wins on its single-end read set, seated on the cDNA mate, and the
    20 bp read beside it holds a well barcode and a UMI. When read length alone decided, that file
    was set aside as a sample index and the plate compiled as one sample at exit 0. Its reads do not
    repeat, so :func:`is_sample_index` declines it, and a winner with no barcode role has nowhere to
    seat it.

    ``UNSUPPORTED_TECHNOLOGY`` and not a whitelist miss: nothing here proves a whitelist is absent,
    only that this chemistry does not explain the read. A barcoded winner abstains, because its
    roleless file reaches ``validate``'s refusal instead.
    """
    if _barcode_read_id(top_spec) is not None:
        return []
    by_sha = {o.file.sha256: o for o in observations}
    blockers: list[Blocker] = []
    for f in top.assignment.unassigned_files:
        obs = by_sha.get(top.file_shas[f])
        if obs is None or is_sample_index(obs) is not False:  # an index, or too long to be one
            continue
        ref = obs.file.basename
        blockers.append(
            Blocker(
                id=f"blk-short-leftover-{obs.file.sha256[:8]}",
                code=BlockerCode.UNSUPPORTED_TECHNOLOGY,
                message=(
                    f"{ref}: its reads are {obs.read_length.mode} bp, short enough for a sample "
                    f"index, but they do not repeat the way a sample index's do. {top.tech} has no "
                    "barcode role to seat this read, so nothing explains it: it may carry a well "
                    "or cell barcode that no knowledge-base technology describes."
                ),
                remedy=(
                    "If the library is barcoded, add a KB entry for it with `seqforge-kb-author`: "
                    "a spec needs the barcode and UMI coordinates, the whitelist and the "
                    "barcode-to-well map. If the read was trimmed or truncated on its way here, "
                    "re-fetch it and re-probe."
                ),
                subject=BlockerSubject(kind="file", ref=ref),
                evidence=[obs.file.sha256],
            )
        )
    return blockers


def _asserted_barcode_role_unfillable(
    evaluations: list[TechEvaluation], hypothesis_value: str | None, specs: dict[str, Spec]
) -> str | None:
    """The asserted chemistry whose BARCODE role no file can fill while its cDNA role can.

    Else ``None``. The one condition ``MISSING_TECHNICAL_READ`` is reachable through.

    Every clause carries weight. A chemistry must have been **asserted** (a hypothesis, or an
    operator's ``--assert-chemistry``) and must NAME a KB node, or "single-cell" is not established
    and the honest code is the generic ``UNSUPPORTED_TECHNOLOGY``. It must be **barcoded**
    (``barcode_role_ids``), so a bulk assertion cannot reach a single-cell blocker. Its barcode role
    must be **structurally unfillable** — forbidden on every file, not merely mis-seated. And its cDNA
    role must be **fillable**, which is what makes "the technical read is missing" a truthful sentence
    about the deposit rather than a guess about bytes that match nothing at all.
    """
    hyp_tech = resolve_chemistry_id(hypothesis_value, specs)
    if hyp_tech is None:
        return None
    e = next((ev for ev in evaluations if ev.tech == hyp_tech), None)
    if e is None or not e.barcode_role_ids or not e.cdna_role_fillable:
        return None
    if not set(e.unfillable_role_ids) & set(e.barcode_role_ids):
        return None
    return hyp_tech


def _missing_technical_read(hyp_tech: str) -> Blocker:
    """``Blocker(MISSING_TECHNICAL_READ)`` for an asserted single-cell chemistry with no barcode read.

    One builder for both entrances (:func:`_no_candidate_blocker` and
    :func:`_barcodeless_subset_blocker`), because the defect and the remedy are one: the read is not
    in the archive's read space, and the human has to go back for the submitter's own files. Two
    copies of that sentence would be two remedies to keep true.

    It says ``<accession>`` and not the run's — deliberately. The exact ``s3://sra-pub-src-*`` URI is
    two lines away in an ``ArchiveRecordSet``, and taking it would mean records reaching a decision
    that is made from bytes alone; ADR-0033 argues the trade and refuses it, naming the
    parameter-with-a-default as the shape it would arrive in. The reader pays one command instead.
    """
    return Blocker(
        id=f"blk-missing-technical-{hyp_tech}",
        code=BlockerCode.MISSING_TECHNICAL_READ,
        message=(
            f"Metadata asserts {hyp_tech} (single-cell), but the technical/barcode read is "
            "absent — only a cDNA-shaped read is present."
        ),
        remedy=MISSING_TECHNICAL_READ_REMEDY,
        subject=BlockerSubject(kind="dataset", ref=hyp_tech),
    )


def _integrity_blockers(observations: list[Observation]) -> list[Blocker]:
    blockers: list[Blocker] = []
    for obs in observations:
        ref = obs.file.basename
        if obs.gzip.truncated:
            blockers.append(
                Blocker(
                    id=f"blk-truncated-{obs.file.sha256[:8]}",
                    code=BlockerCode.TRUNCATED_GZIP,
                    message=f"{ref}: gzip stream ends mid-record (truncated upload/transfer).",
                    remedy="Re-download the file and verify its checksum before re-probing.",
                    subject=BlockerSubject(kind="file", ref=ref),
                    evidence=[obs.file.sha256],
                )
            )
        elif not obs.gzip.ok:
            blockers.append(
                Blocker(
                    id=f"blk-corrupt-{obs.file.sha256[:8]}",
                    code=BlockerCode.CORRUPT_FASTQ,
                    message=f"{ref}: not a readable gzip FASTQ.",
                    remedy="Re-download the file; confirm it is gzip-compressed FASTQ.",
                    subject=BlockerSubject(kind="file", ref=ref),
                    evidence=[obs.file.sha256],
                )
            )
    return blockers


def _no_candidate_blocker(
    evaluations: list[TechEvaluation], hypothesis_value: str | None, specs: dict[str, Spec]
) -> Blocker:
    """No technology passed its requires: a missing technical read, or genuinely unsupported."""
    hyp_tech = _asserted_barcode_role_unfillable(evaluations, hypothesis_value, specs)
    if hyp_tech is not None:
        return _missing_technical_read(hyp_tech)
    return Blocker(
        id="blk-unsupported",
        code=BlockerCode.UNSUPPORTED_TECHNOLOGY,
        message="No knowledge-base technology matches these reads' structure.",
        remedy="Add a KB entry for this technology, or verify the inputs are the expected FASTQs.",
        subject=BlockerSubject(kind="dataset", ref="dataset"),
    )


def _detect_conflicts(
    hypothesis_value: str | None,
    hypothesis_id: str | None,
    hypothesis_confidence: float,
    top: TechEvaluation,
    top_spec: Spec,
    observations: list[Observation],
    specs: dict[str, Spec],
    rung: int,
) -> list[Conflict]:
    """Surface an observed-vs-asserted geometry contradiction (e.g. asserted v2 26 bp, observed 28 bp).

    A WITHIN-FAMILY difference (asserted v2, observed v3 — both ``10x-3p-gex`` leaves) is NOT a blocking
    conflict: a paper names the assay *family* reliably and the exact *leaf* vaguely, and the bytes
    decide the leaf (whitelist + UMI length). So it is recorded as a ``resolved`` conflict — the
    discarded claim survives for audit ("three truths, never merged"), but it does not block. A
    CROSS-FAMILY length difference stays an ``open`` conflict (exit 4, a human decides). This is the
    GSE229022 lesson: "10x 3' v2/v3" in prose, byte-provably v3, is agreement at the family level.
    """
    if not hypothesis_value:
        return []
    asserted_tech = resolve_chemistry_id(hypothesis_value, specs)
    if asserted_tech is not None and narrows_to(specs, asserted_tech, top.tech):
        # ADR-0020: the asserted term is an ANCESTOR of the winner — the prose named a node and the
        # bytes named one of its descendants, so the claim is satisfied and there is no delta to
        # surface. (Unfirable on today's KB: every family node declares a length RANGE rather than a
        # fixed one, so the comparison below returns early anyway. It is the invariant, not the
        # observation — a family that ever pinned one number would conflict with every leaf under it.)
        return []
    asserted_len = _asserted_barcode_length(hypothesis_value, specs)
    observed_len = _observed_barcode_length(top, top_spec, observations)
    if asserted_len is None or observed_len is None or asserted_len == observed_len:
        return []
    over_min = _spec_over_length_min(top_spec)
    if over_min is not None and observed_len >= over_min:
        # An over-length barcode read is EXPECTED for this chemistry (CB/UMI at fixed offsets, the rest
        # junk), not a geometry contradiction — so 28-vs-150 is agreement, not a conflict to surface.
        return []
    positions = [
        ConflictPosition(
            value=str(asserted_len),
            basis="asserted",
            evidence=[hypothesis_id] if hypothesis_id else [],
            confidence=hypothesis_confidence,
        ),
        ConflictPosition(
            value=str(observed_len),
            basis="observed",
            evidence=[o.file.sha256 for o in observations],
            confidence=0.99,
        ),
    ]
    if asserted_tech is not None and same_family(specs, asserted_tech, top.tech):
        # Within-family leaf difference: harvest named the family (reliable), the bytes decide the leaf
        # (v2 vs v3). Resolve to the observed leaf; keep the asserted claim as a RESOLVED conflict so the
        # disagreement is auditable but does not block (exit 0).
        return [
            Conflict(
                id="conflict-barcode-length",
                field="library.read_layout.R1.length",
                kind="observed_vs_asserted",
                positions=positions,
                decidable_by=["reads"],
                status="resolved",
                resolution=Resolution(
                    chosen_value=str(observed_len),
                    basis="observed",
                    rung=rung,
                    decided_by="code",
                    note=(
                        f"within-family leaf difference; the bytes decide the leaf ({top.tech}) — "
                        "the paper's family-level claim is satisfied"
                    ),
                ),
            )
        ]
    return [
        Conflict(
            id="conflict-barcode-length",
            field="library.read_layout.R1.length",
            kind="observed_vs_asserted",
            positions=positions,
            decidable_by=["reads"],
            status="open",
        )
    ]


def _single_cell_collapse_conflict(
    hypothesis_value: str | None,
    hypothesis_id: str | None,
    hypothesis_confidence: float,
    top: TechEvaluation,
    top_spec: Spec,
    observations: list[Observation],
    specs: dict[str, Spec],
) -> Conflict | None:
    """A single-cell chemistry was asserted, but the byte winner is a **barcodeless bulk** library.

    Surface it (#7/#11) rather than let it collapse silently.

    The failure this catches: the asserted single-cell tech's barcode read was *forbidden* — trimmed,
    or over-sequenced past its length gate — so that tech dropped out of ``valid`` and the generic bulk
    fallback won by default. The result is a bulk manifest for a single-cell dataset, at exit 0. That
    is the quiet corpus-poisoning this stage exists to prevent (GSE126954's over-length SRX5411291;
    GSE274290
    before a BD Rhapsody spec exists).

    ``_detect_conflicts`` provably cannot see this: it compares barcode *lengths*, and a bulk winner
    has no barcode read, so ``_observed_barcode_length`` is ``None`` and that guard returns early. This
    one keys on structure — asserted-barcoded vs observed-barcodeless — not on a length delta. Like the
    length conflict it only surfaces (open Conflict, exit 4); it never arbitrates, because whether the
    data *is* single-cell or bulk is exactly the call code may not auto-pick.
    """
    if not hypothesis_value:
        return None
    hyp_tech = resolve_chemistry_id(hypothesis_value, specs)
    if hyp_tech is None:
        return None  # the asserted chemistry names no KB tech, so "single-cell" is not established
    if narrows_to(specs, hyp_tech, top.tech):
        return None  # ADR-0020: the winner lies under the asserted node — the term narrowed
    if _barcode_read_id(specs[hyp_tech]) is None:
        return None  # a bulk chemistry was asserted and bulk won — no collapse, agreement
    if _barcode_read_id(top_spec) is not None:
        return None  # the winner is itself barcoded (single-cell won or tied) — nothing collapsed
    return Conflict(
        id="conflict-single-cell-collapsed-to-bulk",
        field="library.chemistry",
        kind="observed_vs_asserted",
        positions=[
            ConflictPosition(
                value=hyp_tech,
                basis="asserted",
                evidence=[hypothesis_id] if hypothesis_id else [],
                confidence=hypothesis_confidence,
            ),
            ConflictPosition(
                value=top.tech,
                basis="observed",
                evidence=[o.file.sha256 for o in observations],
                confidence=0.99,
            ),
        ],
        decidable_by=["reads"],
        status="open",
    )


def _bulk_asserted_single_cell_observed(
    hypothesis_value: str | None,
    hypothesis_id: str | None,
    hypothesis_confidence: float,
    top: TechEvaluation,
    top_spec: Spec,
    observations: list[Observation],
    specs: dict[str, Spec],
) -> Conflict | None:
    """The mirror image of ``_single_cell_collapse_conflict``: bulk asserted, single-cell won.

    Here a **bulk** chemistry was asserted, but the winning byte candidate is a **barcoded
    single-cell** library. Surface it (exit 4) rather than emit a single-cell manifest for a dataset
    the paper calls bulk.

    Same error class as the collapse, the other direction — a wrong data-vs-paper pairing or a mis-written
    methods section, and equally not something to let go. It is cross-family (bulk vs a single-cell
    family), so ``same_family`` never suppresses it. And ``_detect_conflicts`` cannot see it: an asserted
    *bulk* chemistry has no barcode read, so ``_asserted_barcode_length`` is ``None`` and that guard
    returns early — which is why this is a separate structural check. Like the collapse it only surfaces;
    it never arbitrates.
    """
    if not hypothesis_value:
        return None
    hyp_tech = resolve_chemistry_id(hypothesis_value, specs)
    if hyp_tech is None:
        return None  # the asserted chemistry names no KB tech, so "bulk" is not established
    if narrows_to(specs, hyp_tech, top.tech):
        return None  # ADR-0020: the winner lies under the asserted node — the term narrowed
    if _barcode_read_id(specs[hyp_tech]) is not None:
        return None  # a single-cell chemistry was asserted — the forward collapse guard's job, not this
    if _barcode_read_id(top_spec) is None:
        return None  # the winner is itself bulk (agreement) — nothing to surface
    return Conflict(
        id="conflict-bulk-asserted-single-cell-observed",
        field="library.chemistry",
        kind="observed_vs_asserted",
        positions=[
            ConflictPosition(
                value=hyp_tech,
                basis="asserted",
                evidence=[hypothesis_id] if hypothesis_id else [],
                confidence=hypothesis_confidence,
            ),
            ConflictPosition(
                value=top.tech,
                basis="observed",
                evidence=[o.file.sha256 for o in observations],
                confidence=0.99,
            ),
        ],
        decidable_by=["reads"],
        status="open",
    )


def _metadata_disambiguation(
    hypothesis_value: str | None,
    top: TechEvaluation,
    divergent_ties: list[TechEvaluation],
    specs: dict[str, Spec],
) -> tuple[TechEvaluation, bool] | None:
    """Pick a tie member from prose, and say **which of the two ways** picked it.

    The flag is ``True`` when the assertion NAMED the winner and ``False`` when it only named the
    winner's family. The caller records the two differently and must not merge them: a named leaf is
    settled by the prose, at rung 0, on an ``asserted`` basis; a family term merely *narrowed* the
    field and the bytes still chose the leaf inside it, which stays ``observed`` at the byte rung.
    Crediting the family case to the prose would say an assertion decided something it was explicitly
    vague about, and that is the reading a family term is defined to not support.

    Failing an exact name, fall back to the **family**, and only when the family picks out exactly one
    tie member. That is not a second-guess, it is the authority split this module already runs on and
    ``same_family`` was written for: a paper names the assay family reliably and the exact leaf
    vaguely, so ``_detect_conflicts`` treats an asserted-v2 / observed-v3 disagreement as agreement at
    the family level and lets the bytes pick the leaf.

    Without the fallback that policy stopped one step short of the case it was built for. The 26 bp tie
    — 10x 3' v2 versus 10x 5' v1/v2, identical geometry AND identical whitelist — is `[metadata,
    alignment]`-decidable by declaration, and prose that says "10x 3' v3" (or just "10x 3'") settles the
    3'-versus-5' question completely while naming the wrong leaf. Exact-name matching alone would ask a
    human a question the document already answered.

    Ambiguity still asks: two tie members under the asserted family (a 3' v3 claim against a v3-versus-
    Multiome tie) is exactly the case metadata cannot settle, so it returns ``None`` and escalates.
    """
    if not hypothesis_value:
        return None
    hyp_tech = resolve_chemistry_id(hypothesis_value, specs)
    if hyp_tech is None:
        return None
    members = [top, *divergent_ties]
    for e in members:
        if e.tech == hyp_tech:
            return e, True
    kin = [e for e in members if same_family(specs, hyp_tech, e.tech)]
    return (kin[0], False) if len(kin) == 1 else None


def _divergent_question(
    top: TechEvaluation, divergent_ties: list[TechEvaluation], specs: dict[str, Spec]
) -> Question:
    options = sorted({top.tech, *(e.tech for e in divergent_ties)})
    decidable: set[str] = set()
    for c in specs[top.tech].confusable_with:
        if c.id in options and c.relationship == "processing_divergent":
            decidable.update(c.distinguishable_by)
    # Siblings no longer carry a per-pair edge: their separating mechanism lives in the shared parent's
    # `children_decided_by`, sourced here so a v2-vs-v3 over-length tie is still `decidable_by: onlist`.
    for opt in options:
        if opt != top.tech:
            decidable.update(sibling_decided_by(specs, top.tech, opt))
    decidable.discard("none")
    return Question(
        id="q-chemistry",
        field="library.chemistry",
        prompt=(
            "Reads are byte-consistent with multiple processing-divergent chemistries "
            f"({', '.join(options)}) that onlist/metadata could not separate. Which chemistry applies?"
        ),
        options=options,
        # `none` is discarded above, and every remaining KB mechanism is also a `Decidable`; the two
        # vocabularies are declared apart, so what is collected here stays a `set[str]`.
        decidable_by=sorted(decidable) or ["user"],  # type: ignore[arg-type]
        rung=7,
    )


def _metadata_settled_conflict(
    picked: TechEvaluation, top: TechEvaluation, confidence: float
) -> Conflict:
    """A processing-divergent tie the PROSE broke, recorded so the artifact says who broke it.

    Without this the two outcomes are indistinguishable downstream: a chemistry the bytes decided and
    a chemistry an assertion decided both arrive as a winner with a rung, and only the rung — now 0 —
    hints at the difference. ADR-0010 puts an `observed` value above an `asserted` one and blocks when
    they disagree; that is not this case. Here the bytes returned a *tie*, which is no observed value
    at all, and the assertion is the only position with anything to say. Nothing is overridden, so
    nothing blocks.

    ``status="resolved"`` is the same auditable, non-blocking channel `_inherited_conflict` uses: it
    surfaces in the report, moves no exit code, and asks nobody anything. The losing position is
    carried at the score both specs tied on, because "the bytes preferred neither" is exactly what a
    reader of this record needs to know — a tie recorded as a one-sided decision is how the next
    reader concludes the bytes were decisive and stops looking for the assertion.
    """
    shas = sorted(picked.file_shas)
    return Conflict(
        id=f"conflict-chemistry-metadata-settled-{picked.tech}",
        field="library.chemistry",
        positions=[
            ConflictPosition(
                value=picked.tech, basis="asserted", evidence=shas, confidence=confidence
            ),
            ConflictPosition(
                value=top.tech,
                basis="observed",
                evidence=shas,
                confidence=min(top.value, 1.0) if top.value is not None else 0.0,
            ),
        ],
        kind="other",
        decidable_by=["metadata"],
        status="resolved",
        resolution=Resolution(
            chosen_value=picked.tech,
            basis="asserted",
            rung=0,
            decided_by="code",
            note=(
                "the bytes tied across a processing-divergent pair and a span-verified assertion "
                "named one of them; the tie is the reason this is not an observed-vs-asserted "
                "conflict, and rung 0 is the step that settled it"
            ),
        ),
    )


def _candidate(e: TechEvaluation, equiv_members: list[str], rung: int) -> Candidate:
    return Candidate(
        technology=e.tech,
        score=e.score,
        read_set=e.read_set,
        role_assignment=RoleAssignment(
            assignment=e.role_assignment_shas(),
            unassigned=[e.file_shas[f] for f in e.assignment.unassigned_files],
        ),
        rung_resolved={"chemistry": rung},
        equivalence_members=equiv_members,
        evidence=[],
    )


# ---- geometry helpers ----
def _barcode_read_id(spec: Spec) -> str | None:
    """The id of this chemistry's barcode read, or ``None`` when it has none — i.e. when it is bulk.

    **The MAXIMAL read set**, deliberately: "is this chemistry barcoded?" is a property of the
    chemistry, not of the configuration one deposit was sequenced in, and every guard reading this
    (the collapse conflicts, F1b, the bulk-hint drop) is asking the chemistry-level question. A
    barcoded chemistry whose alternative set dropped the barcode read would still be single-cell.
    """
    for read in spec.reads:
        if any(el.type == "barcode" for el in read.elements):
            return read.id
    return None


def _spec_barcode_length(spec: Spec) -> int | None:
    """The declared barcode-read length: a ``segment_length`` requires, else a fixed ``min_len``."""
    bc = _barcode_read_id(spec)
    if bc is None:
        return None
    for t in spec.signature.requires:
        if isinstance(t, SegmentLength) and t.read == bc:
            return t.length
    for read in spec.reads:
        if read.id == bc and read.min_len is not None and read.min_len == read.max_len:
            return read.min_len
    return None


def _spec_over_length_min(spec: Spec) -> int | None:
    """The barcode read's over-length escape, if it declares one (a mode >= this is expected)."""
    bc = _barcode_read_id(spec)
    if bc is None:
        return None
    for t in spec.signature.requires:
        if isinstance(t, SegmentLength) and t.read == bc:
            return t.over_length_min
    return None


def _asserted_barcode_length(value: str, specs: dict[str, Spec]) -> int | None:
    stripped = value.strip()
    if stripped.isdigit():
        return int(stripped)
    tech = resolve_chemistry_id(value, specs)
    return _spec_barcode_length(specs[tech]) if tech else None


def _observed_barcode_length(
    top: TechEvaluation, top_spec: Spec, observations: list[Observation]
) -> int | None:
    bc = _barcode_read_id(top_spec)
    if bc is None:
        return None
    sha = top.role_assignment_shas().get(bc)
    if sha is None:
        return None
    for obs in observations:
        if obs.file.sha256 == sha:
            return obs.read_length.mode
    return None
