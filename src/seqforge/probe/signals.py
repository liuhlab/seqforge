"""Tier A structural signals — computed from a bounded sample, with no KB and no role assignment.

Every function here reports *structure* (composition, segmentation, recurrence, header grammar,
integrity). None of it assigns a role — ``constant`` is "a constant span", never "the TSO". That
interpretation is the resolver's job.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Literal

import numpy as np

from ..models.observation import (
    ConstantSegment,
    CycleComposition,
    HeadCoverage,
    HomopolymerSegment,
    RandomSegment,
    ReadLengthProfile,
    ReadNameGrammar,
    Segment,
    WindowDistinctRatio,
)

_PURE_THRESHOLD = 0.9  # a cycle whose dominant base fraction >= this is "constant sequence"
_HOMOPOLYMER_MIN = (
    4  # a run of >= this many identical dominant bases is a homopolymer, not a linker
)
_SRA_HEADER = re.compile(r"^[SED]RR\d+\.\d+")
_ILLUMINA_INDEX = re.compile(r"[ /]([ACGTN]{6,})(?:\+([ACGTN]{6,}))?\s*$")
#: A tag at the end of a read name's field: 6 or more bases after ``_``, ``:`` or ``+``, before
#: an optional mate suffix. Matched on each whitespace-separated field of a header.
_READ_NAME_TAG = re.compile(r"[_:+]([ACGTN]{6,})(?:/[12])?$")


def per_cycle_composition(seqs: list[str]) -> list[CycleComposition]:
    """Fraction of A/C/G/T/N at each 0-based cycle, over reads long enough to reach that cycle.

    Vectorized (numpy) but arithmetically identical to the plain per-base loop it replaces: the counts
    are exact integer column-reductions and the fractions are the same Python ``int / int`` divisions,
    so every :class:`CycleComposition` — and therefore the observation hash — is byte-for-byte the same.
    This was ~79% of a full-size probe (issue #66); it is the dominant per-read cost and the cleanest to
    lift out of Python, which matters most on the explicit large-``--max-reads`` path.

    The per-cycle denominator is *reported*, not just used: ``n_sampled`` carries the column's own
    ``denom``, which every coverage figure downstream reduces. Computing it costs nothing here — it
    is the reduction the fractions were already divided by — and it cannot be recovered later from a
    fraction.
    """
    if not seqs:
        return []
    max_len = max(len(s) for s in seqs)
    if max_len == 0:  # every read empty -> no cycles, same as the loop's empty range
        return []
    # Pack reads into a padded (n_reads x max_len) uint8 matrix of ASCII codes. 0 is the pad sentinel:
    # never a FASTQ base byte, so a column's non-zero cells are exactly the reads that reach that cycle
    # (== the loop's per-cycle `denom`). `encode("ascii", "replace")` maps any non-ASCII to '?' (one
    # byte), which is non-ACGT and lands in the N bucket — exactly as `_BASE_IDX.get(ch, 4)` did.
    arr = np.zeros((len(seqs), max_len), dtype=np.uint8)
    for j, s in enumerate(seqs):
        b = s.encode("ascii", "replace")
        arr[j, : len(b)] = np.frombuffer(b, dtype=np.uint8)
    denom = (arr != 0).sum(axis=0)  # reads reaching each cycle
    a = (arr == 0x41).sum(axis=0)  # 'A'
    c = (arr == 0x43).sum(axis=0)  # 'C'
    g = (arr == 0x47).sum(axis=0)  # 'G'
    t = (arr == 0x54).sum(axis=0)  # 'T'
    nb = denom - (a + c + g + t)  # covered but non-ACGT (incl. N) -> the N bucket
    out: list[CycleComposition] = []
    for i in range(max_len):
        d = int(denom[i]) or 1  # the loop's `denom[i] or 1` guard, preserved
        out.append(
            CycleComposition(
                cycle=i,
                a=int(a[i]) / d,
                c=int(c[i]) / d,
                g=int(g[i]) / d,
                t=int(t[i]) / d,
                n=int(nb[i]) / d,
                n_sampled=int(denom[i]),  # the true count, never the divide-by-zero guard
            )
        )
    return out


def _called_cells(comps: list[CycleComposition], lo: int, hi: int) -> int:
    """Cells over cycles ``[lo, hi)`` that carried a called base: reads reaching, minus uncalled.

    Recovered from the fractions rather than re-counted, so the head is walked once. Both factors
    came from exact ``int / int`` divisions of the same column, so the product is an integer that has
    made one round trip through a double; ``round`` returns it rather than trusting the last bit.
    """
    return sum(round(c.n_sampled * (1.0 - c.n)) for c in comps[lo:hi])


def _span_coverage(comps: list[CycleComposition], lo: int, hi: int, n_reads: int) -> float:
    """Share of the head's ``(read, cycle)`` cells over ``[lo, hi)`` that carried a called base.

    The denominator is every sampled read across the whole span — the material that *could* have
    contributed — so both ways a cell goes missing are counted: a read too short to reach the cycle,
    and a base the sequencer never called. A span nothing could contribute to reads ``0.0``.

    Nothing clamps the result: a called-cell count above the cells that exist is arithmetically
    impossible, so the ``Confidence`` bound on the field refusing it is the report we want, not a
    quietly capped number.
    """
    possible = n_reads * (hi - lo)
    if possible <= 0:
        return 0.0
    return _called_cells(comps, lo, hi) / possible


def head_coverage(comps: list[CycleComposition], n_reads: int) -> HeadCoverage:
    """Split the head's overall coverage into its two loss channels — reach, then base call.

    ``n_reads`` is the head's own sampled-read count (what the observation reports as
    ``probe.n_reads_sampled``), so the denominator is the sample the caller will see beside the
    figure rather than a count re-derived here. The two multiply to the head's overall coverage —
    the same quantity each segment reports over its own span — and
    :class:`~seqforge.models.observation.HeadCoverage` argues why they are reported apart, and why
    nothing reads either.
    """
    possible = n_reads * len(comps)
    reached = sum(c.n_sampled for c in comps)
    if possible <= 0 or reached <= 0:  # no cells at all: an empty head covers nothing
        return HeadCoverage(reach_fraction=0.0, called_fraction=0.0)
    return HeadCoverage(
        reach_fraction=reached / possible,
        called_fraction=_called_cells(comps, 0, len(comps)) / reached,
    )


def _dominant(comp: CycleComposition) -> tuple[str, float]:
    """Return the dominant ACGT base and its fraction for one cycle."""
    pairs = (("A", comp.a), ("C", comp.c), ("G", comp.g), ("T", comp.t))
    base, frac = max(pairs, key=lambda p: p[1])
    return base, frac


def _entropy_bits(comp: CycleComposition) -> float:
    """Shannon entropy (bits) of the ACGT distribution at one cycle; ~2.0 for uniform."""
    total = comp.a + comp.c + comp.g + comp.t
    if total <= 0:
        return 0.0
    bits = 0.0
    for p in (comp.a, comp.c, comp.g, comp.t):
        q = p / total
        if q > 0:
            bits -= q * math.log2(q)
    return bits


def segment(comps: list[CycleComposition], n_reads: int) -> list[Segment]:
    """Merge cycles into constant / homopolymer / random segments (structural, role-free).

    A cycle whose dominant base fraction >= ``_PURE_THRESHOLD`` is "constant sequence". Within a run
    of pure cycles, a run of the same dominant base (>= ``_HOMOPOLYMER_MIN``) is a homopolymer (polyT
    capture / polyA tail); a stretch of varying pure bases is a linker/adapter/TSO (constant).
    Everything else is random (CB/UMI/cDNA candidate). Index == cycle by construction.

    ``n_reads`` is the head's sampled-read count and is the coverage denominator, nothing else: each
    segment records what share of the sampled material its span was classified over. That is the one
    thing a classification cannot say about itself — a dominant-base fraction of 0.08 looks like
    "random" whether the cycle is genuinely random or 92% uncalled — and no consumer decides anything
    from it.
    """
    if not comps:
        return []
    labels: list[tuple[str, str, float]] = []  # (kind, dominant_base, purity) per cycle
    for comp in comps:
        base, frac = _dominant(comp)
        labels.append(("pure", base, frac) if frac >= _PURE_THRESHOLD else ("random", base, frac))

    segments: list[Segment] = []
    i = 0
    n = len(labels)
    while i < n:
        kind = labels[i][0]
        j = i + 1
        while j < n and labels[j][0] == kind:
            j += 1
        if kind == "random":
            mean_bits = sum(_entropy_bits(comps[k]) for k in range(i, j)) / (j - i)
            segments.append(
                RandomSegment(
                    start=i,
                    end=j,
                    mean_entropy_bits=mean_bits,
                    coverage=_span_coverage(comps, i, j, n_reads),
                )
            )
        else:
            segments.extend(_split_pure_run(labels, comps, i, j, n_reads))
        i = j
    return segments


def _split_pure_run(
    labels: list[tuple[str, str, float]],
    comps: list[CycleComposition],
    lo: int,
    hi: int,
    n_reads: int,
) -> list[Segment]:
    """Split a run of pure cycles ``[lo, hi)`` into homopolymer + constant (linker) segments."""
    out: list[Segment] = []
    const_start: int | None = None

    def flush_constant(end: int) -> None:
        nonlocal const_start
        if const_start is None:
            return
        bases = [labels[k][1] for k in range(const_start, end)]
        purity = sum(labels[k][2] for k in range(const_start, end)) / (end - const_start)
        out.append(
            ConstantSegment(
                start=const_start,
                end=end,
                consensus="".join(bases),
                purity=purity,
                coverage=_span_coverage(comps, const_start, end, n_reads),
            )
        )
        const_start = None

    k = lo
    while k < hi:
        base = labels[k][1]
        r = k + 1
        while r < hi and labels[r][1] == base:
            r += 1
        if r - k >= _HOMOPOLYMER_MIN:
            flush_constant(k)
            out.append(
                HomopolymerSegment(
                    # `_dominant` picks this out of a literal ACGT 4-tuple; it is typed `str`.
                    base=base,  # type: ignore[arg-type]
                    start=k,
                    end=r,
                    mean_run=float(r - k),
                    coverage=_span_coverage(comps, k, r, n_reads),
                )
            )
        elif const_start is None:
            const_start = k
        k = r
    flush_constant(hi)
    return out


def read_length_profile(seqs: list[str]) -> ReadLengthProfile:
    """Mode, its share of the reads, distinct-count, min/max, and (when variable) percentiles.

    ``mode_share`` is the share of the sampled reads sitting at the modal length -- the population
    statement ``n_distinct`` cannot make, since counting which lengths are present says nothing about
    how the reads divide among them. Every read has a length, so the denominator is the whole sample
    and an empty head reports 0.0 rather than a vacuous 1.0.
    """
    lengths = sorted(len(s) for s in seqs)
    if not lengths:
        return ReadLengthProfile(mode=0, n_distinct=1, min_len=0, max_len=0, mode_share=0.0)
    freq: dict[int, int] = {}
    for length in lengths:
        freq[length] = freq.get(length, 0) + 1
    mode = max(freq, key=lambda k: freq[k])
    n_distinct = len(freq)
    percentiles = None
    if n_distinct > 1:
        percentiles = {
            "p1": lengths[max(0, (len(lengths) * 1) // 100 - 1)],
            "p50": lengths[len(lengths) // 2],
            "p99": lengths[min(len(lengths) - 1, (len(lengths) * 99) // 100)],
        }
    return ReadLengthProfile(
        mode=mode,
        n_distinct=n_distinct,
        min_len=lengths[0],
        max_len=lengths[-1],
        mode_share=freq[mode] / len(lengths),
        percentiles=percentiles,
    )


def window_bases(seqs: list[str], start: int, end: int) -> list[str]:
    """The bases each read carries in the fixed column ``[start, end)``.

    A read shorter than ``end`` does not contain the column at all, so it contributes nothing --
    never a partial slice, which would compare a short string against full-width ones. The anchored
    twin is :func:`seqforge.kb.anchor.element_bases`, which cuts a per-read frame instead and guards
    a different failure (a resolved window of zero width).
    """
    return [s[start:end] for s in seqs if len(s) >= end]


def distinct_ratio(bases: list[str]) -> float | None:
    """distinct/total over already-cut bases; ``None`` when nothing was cut.

    Deliberately dumb: it counts what it is handed and never decides which reads contribute. That is
    the cutter's job, because *which* bases to cut is role-conditioned (a KB spec, or probe's own
    segmentation, decided the range meant something) while this arithmetic never is.
    """
    if not bases:
        return None
    return len(set(bases)) / len(bases)


def modal_consensus(bases: list[str]) -> str | None:
    """The column-wise most common base over already-cut reads; ``None`` when nothing was cut.

    What :func:`consensus_match_rate` measures agreement *against*, returned rather than consumed. The
    rate answers "do the reads agree here"; this answers "on WHAT" — and the second question had no
    answer anywhere, which is why the round-trip could prove a spec's linker window was constant
    without ever proving it held the sequence the spec declares.

    Deliberately dumb in the same way as its neighbours: it counts what it is handed and decides
    nothing about which reads contribute. A column no read reaches is all pad, and pad is not a base,
    so it falls to ``A`` by argmax — harmless where every cut is the same width (a fixed column, or an
    element cut at a resolved frame), which is every caller there is.
    """
    arr = _padded(bases)
    if arr is None:
        return None
    return _consensus(arr).tobytes().decode("ascii")


def _padded(bases: list[str]) -> np.ndarray | None:
    """``bases`` as a right-padded ``(n, width)`` uint8 matrix; ``None`` when there is nothing to read.

    0 is the pad sentinel -- never a base byte, so it never equals a consensus base and a read that
    falls short of the column counts as a non-carrier rather than a partial match.
    """
    if not bases:
        return None
    width = max(len(b) for b in bases)
    if width == 0:
        return None
    arr = np.zeros((len(bases), width), dtype=np.uint8)
    for j, b in enumerate(bases):
        raw = b.encode("ascii", "replace")
        arr[j, : len(raw)] = np.frombuffer(raw, dtype=np.uint8)
    return arr


def _consensus(arr: np.ndarray) -> np.ndarray:
    """The modal base of each column, as ASCII codes. One owner, because two callers now read it."""
    counts = np.stack([(arr == ord(base)).sum(axis=0) for base in "ACGT"])
    return np.frombuffer(b"ACGT", dtype=np.uint8)[counts.argmax(axis=0)]


def consensus_match_rate(bases: list[str], max_mismatch: int) -> float | None:
    """The SHARE of already-cut reads within ``max_mismatch`` of the column-wise modal consensus.

    "Is a fixed sequence here" is a question about a population of reads, and its honest form is a
    proportion: how many of them carry it. A mean over per-cycle purities answers a different
    question, and cannot tell *every read carries this linker* from *most do and the rest of the head
    is junk* -- the two agree only on a head with no junk in it, which is the one kind of head a
    generated fixture ever has.

    **Counted, never selected.** A read that does not carry the sequence stays in the denominator, so
    contamination lowers this honestly. Filtering to the reads that agree with the consensus and then
    measuring their agreement would return ~1.0 for any window in any dataset, pure noise included --
    a statistic that cannot fail, which is worse than one calibrated too tight. Uniform-random bases
    put this at ~0 for any window wide enough to have a consensus worth the name: matching 30 columns
    to within 3 by chance is ~1e-13.

    ``None`` when nothing was cut. Like :func:`distinct_ratio`, deliberately dumb -- it counts what it
    is handed.

    **Its denominator is the reads that REACH the column**, because :func:`window_bases` drops a read
    too short to span it before this ever sees it. So on a ragged file this is "of the reads long
    enough to carry this sequence, how many do", not "of all reads" -- and the share reads higher than
    a whole-file share would. That is the right split of labour rather than a lost case: whether a
    file's reads are long enough to fill a role at all is the declared geometry's question, and
    ``read_length_compatible`` asks it before scoring gets here. Contamination this cannot see is
    contamination the length gate already refused.

    **How many reads that was, is reported elsewhere and not here.** This function is handed a list
    and counts it; the window it came from is role-conditioned, chosen at scoring time, and unknown
    to the probe. The observation records the denominator per cycle instead
    (``CycleComposition.n_sampled``), from which the count for any window is the value at its last
    cycle — one figure that covers every window anyone will ever cut, rather than a coverage number
    this function would have to invent a window to report.
    """
    arr = _padded(bases)
    if arr is None:
        return None
    mismatches = (arr != _consensus(arr)).sum(axis=1)
    return float((mismatches <= max_mismatch).mean())


def distinct_ratios(seqs: list[str], segments: list[Segment]) -> list[WindowDistinctRatio]:
    """distinct/total over each random segment (candidate CB/UMI/cDNA window). Supports-only signal."""
    out: list[WindowDistinctRatio] = []
    for seg in segments:
        if not isinstance(seg, RandomSegment):
            continue
        bases = window_bases(seqs, seg.start, seg.end)
        ratio = distinct_ratio(bases)
        if ratio is None:
            continue
        out.append(
            WindowDistinctRatio(
                start=seg.start, end=seg.end, distinct_ratio=ratio, n_sampled=len(bases)
            )
        )
    return out


# Settings of the recurrence scan, taken from the prototype that first measured it. They shape what
# is measured and decide nothing: a caller that judges a library sets its own bar from a dated
# corpus measurement.

#: The k-mer widths the recurrence scan cuts at every start, narrow enough for a short plate barcode
#: and wide enough that chance alone rarely repeats one.
RECURRENCE_WIDTHS = (6, 8, 10, 12)
#: The bases beside a window whose variety tells a pool of values from copies of one molecule.
RECURRENCE_FLANK = 8
#: A column where one base holds at least this share of the called bases is constant sequence, and
#: a window's flank starts past a stretch of such columns that follows it. It is the constant
#: block's column share; on the corpus it lifted a barcode followed by poly-T and moved no bulk run
#: or hard negative across the bar (docs/research/unexplained-recurrence-corpus-2026-12-11.md).
RECURRENCE_FLANK_CONSTANT_SHARE = 0.85
#: A window whose most common value holds more than this share of its tested reads is constant
#: sequence (a linker, a homopolymer), which the scan reports but never ranks.
RECURRENCE_CONSTANT_SHARE = 0.05
#: The fewest tested reads a window needs before the scan reports its strength: the smallest head
#: the prototype read.
RECURRENCE_MIN_TESTED = 500
#: A neighbouring window keeps the strongest window's signal while it holds this share of its
#: strength.
RECURRENCE_HOLD_SHARE = 0.5
#: The seed of the column shuffle that measures chance, fixed so that one head always scores the same.
RECURRENCE_SHUFFLE_SEED = 0

#: A spot goes before the scan when any of its reads has at least this share of its called bases
#: as G: a two-colour sequencer reads a cluster that gave no signal as G. On the corpus it lifted a
#: pool whose blank reads held every window over the constant gate above the bar, and left every
#: bulk run under it (docs/research/unexplained-recurrence-corpus-2026-12-11.md).
RECURRENCE_POLY_G_SHARE = 0.8


def prepare_spots(heads: list[list[str]]) -> list[list[str]]:
    """The heads of one run as the recurrence scan reads them: poly-G spots out, copies collapsed.

    ``heads`` holds every file of the run, read i of each file forming spot i; a spot past the
    shortest head is not whole and goes. A spot goes when any of its reads has at least
    :data:`RECURRENCE_POLY_G_SHARE` of its called bases as G, because poly-G in a few percent of
    reads holds every window over the constant-sequence gate. Poly-T stays: it follows a well
    barcode in a real library. Identical spots then collapse to their first, because a PCR
    duplicate repeats a value with its own flank and so lowers the flank diversity of a real
    pool; two spots that share a barcode but differ anywhere else both stay. Returns each file's
    kept reads, in order.
    """
    n = min((len(h) for h in heads), default=0)
    seen: set[tuple[str, ...]] = set()
    keep: list[int] = []
    for i in range(n):
        spot = tuple(h[i] for h in heads)
        if spot in seen or any(_mostly_g(read) for read in spot):
            continue
        seen.add(spot)
        keep.append(i)
    return [[h[i] for i in keep] for h in heads]


def _mostly_g(read: str) -> bool:
    called = sum(read.count(base) for base in "ACGT")
    return called > 0 and read.count("G") >= RECURRENCE_POLY_G_SHARE * called


#: Base code per ASCII byte: ACGT are 0-3, anything uncalled is 4.
_BASE_CODE = np.full(256, 4, dtype=np.int64)
_BASE_CODE[np.frombuffer(b"ACGT", dtype=np.uint8)] = np.arange(4)


@dataclass(frozen=True)
class WindowRecurrence:
    """What one fixed ``[start, start + k)`` column of a head repeats, as numbers only.

    The shares are ``None`` when no read was tested, and ``flank_diversity`` is ``None`` when no
    tested value repeats. ``strength`` is ``None`` when the window is too thin to judge or holds
    constant sequence.
    """

    start: int
    k: int
    #: Reads that reach the window and its flank and whose window is all called bases.
    n_tested: int
    #: Share of tested reads whose value occurs at least twice among them.
    recurrent_share: float | None
    #: Share of tested reads the single most common value holds.
    top_share: float | None
    #: Distinct (value, flank) pairs per read, among the reads whose value repeats.
    flank_diversity: float | None
    #: The recurrent share beyond chance, times the flank diversity. Chance is the higher of what
    #: uniform random bases repeat at this depth and what the same head repeats here once each base
    #: position is shuffled across reads.
    strength: float | None


@dataclass(frozen=True)
class RecurrenceScan:
    """Every window a recurrence scan measured, and the one it names."""

    windows: tuple[WindowRecurrence, ...]
    #: The window with the highest strength, the wider on a tie; ``None`` when no window has a
    #: strength.
    strongest: WindowRecurrence | None
    #: Whether the strongest window's signal holds in a neighbouring window and falls away along
    #: the read; ``None`` when there is no strongest window.
    bounded: bool | None
    #: No window reached the fewest tested reads, so the head can show neither recurrence nor its
    #: absence.
    too_thin: bool


def recurrence_scan(seqs: list[str], start: int, end: int) -> RecurrenceScan:
    """Measure **Recurrence** at every fixed k-mer position inside ``[start, end)`` of a head.

    ``seqs`` is a head already bounded by its budget; nothing here opens a file. For each width in
    :data:`RECURRENCE_WIDTHS` and each start, the window is cut from every read that reaches it, and
    the scan counts how often its values repeat. A barcode drawn from a pool of a few hundred values
    repeats; random bases at k of 10 or more do not. A PCR duplicate or a highly expressed
    transcript repeats too, but it repeats with its neighbouring bases, so the flank diversity is
    what tells it from a pool of values. The flank is the :data:`RECURRENCE_FLANK` bases after the
    window, past any constant stretch that follows it at once (poly-T after a barcode), or before
    it where the range ends first; a window with room for neither is not cut.

    Chance repeats narrow k-mers: at the default budget about two reads in five share a random
    6-mer with another read. Real cDNA repeats more than uniform bases do, because its first bases
    are biased, so chance is measured on the head itself: each base position is shuffled across the
    reads that reach it, which keeps every position's composition and breaks every link between
    positions. The strength subtracts the higher of that floor and the uniform one, and divides by
    what the uniform floor leaves, so widths compare on one scale. The scan names the window with
    the highest strength and, on a tie, the wider one, since a barcode's narrower windows repeat at
    least as often as the barcode does.

    Role-free like its neighbours: what the range means is the caller's question. It returns
    numbers and coordinates only, never a read or a k-mer, and its coordinates are candidates.
    """
    lengths = np.fromiter((len(s) for s in seqs), dtype=np.int64, count=len(seqs))
    stop = min(end, int(lengths.max())) if seqs else start
    # A window is cut only with room for its flank beside it, so a width that cannot fit is skipped.
    widths = [k for k in RECURRENCE_WIDTHS if k + RECURRENCE_FLANK <= stop - start]
    windows: list[WindowRecurrence] = []
    if widths:
        codes = _BASE_CODE[_padded_to(seqs, stop)]
        null = _column_shuffled(codes, lengths, start)
        uncalled, null_uncalled = (_uncalled_before(c) for c in (codes, null))
        flanks = _rolling_codes(codes, RECURRENCE_FLANK, base=5)
        varied = _next_varied_column(codes)
        for k in widths:
            # The flank follows the window, past any constant stretch right after it, or precedes
            # it where the range ends first.
            cut = [
                (s, _flank_start(s, k, stop, varied))
                for s in range(start, stop - k + 1)
                if s + k + RECURRENCE_FLANK <= stop or s - RECURRENCE_FLANK >= start
            ]
            at = np.array([s for s, _ in cut])
            flank_at = np.array([f for _, f in cut])
            reach = lengths[:, None] >= np.maximum(at + k, flank_at + RECURRENCE_FLANK)
            tested = reach & (uncalled[:, at + k] == uncalled[:, at])
            null_tested = reach & (null_uncalled[:, at + k] == null_uncalled[:, at])
            values = _rolling_codes(codes, k, base=4)[:, at]
            n_tested = tested.sum(axis=0)
            n_recurrent, n_top = _repeats(values, tested)
            # A value that does not repeat holds exactly one (value, flank) pair of its own, so the
            # pairs among repeating values are all the distinct pairs less one per such value.
            pairs = values * 5**RECURRENCE_FLANK + flanks[:, flank_at]
            n_pairs = _distinct(pairs, tested) - (n_tested - n_recurrent)
            n_null = null_tested.sum(axis=0)
            n_null_recurrent, _ = _repeats(_rolling_codes(null, k, base=4)[:, at], null_tested)
            counts = zip(
                n_tested.tolist(),
                n_recurrent.tolist(),
                n_top.tolist(),
                n_pairs.tolist(),
                n_null.tolist(),
                n_null_recurrent.tolist(),
                strict=True,
            )
            for s, (n, rec, top, distinct, null_n, null_rec) in zip(
                at.tolist(), counts, strict=True
            ):
                shuffled = null_rec / null_n if null_n else None
                windows.append(_window_recurrence(s, k, n, rec, top, distinct, shuffled))
    ranked = [(w.strength, w.k, -w.start, w) for w in windows if w.strength is not None]
    strongest = max(ranked, key=lambda r: r[:3])[3] if ranked else None
    return RecurrenceScan(
        windows=tuple(windows),
        strongest=strongest,
        bounded=None if strongest is None else _bounded(windows, strongest),
        too_thin=not any(w.n_tested >= RECURRENCE_MIN_TESTED for w in windows),
    )


def _next_varied_column(codes: np.ndarray) -> np.ndarray:
    """For each column, the first column at or after it that is not constant sequence.

    A barcode followed at once by poly-T, or by a fixed linker, would otherwise take its flank from
    bases every read shares, and a pool of values would look like copies of one molecule. A column
    with no called base counts as varied, so the stretch skipped is only one the reads show.
    """
    counts = np.stack([(codes == base).sum(axis=0) for base in range(4)])
    called = counts.sum(axis=0)
    constant = (called > 0) & (counts.max(axis=0) >= RECURRENCE_FLANK_CONSTANT_SHARE * called)
    out = np.arange(codes.shape[1] + 1)
    for col in range(codes.shape[1] - 1, -1, -1):
        if constant[col]:
            out[col] = out[col + 1]
    return out


def _flank_start(s: int, k: int, stop: int, varied: np.ndarray) -> int:
    """Where the flank of window ``[s, s + k)`` starts: past a constant stretch if there is room."""
    past = int(varied[s + k])
    if past + RECURRENCE_FLANK <= stop:
        return past
    return s + k if s + k + RECURRENCE_FLANK <= stop else s - RECURRENCE_FLANK


def _padded_to(seqs: list[str], width: int) -> np.ndarray:
    """The first ``width`` bases of each read as a right-padded ``(n, width)`` uint8 matrix."""
    arr = np.zeros((len(seqs), width), dtype=np.uint8)
    for j, s in enumerate(seqs):
        raw = s[:width].encode("ascii", "replace")
        arr[j, : len(raw)] = np.frombuffer(raw, dtype=np.uint8)
    return arr


def _column_shuffled(codes: np.ndarray, lengths: np.ndarray, start: int) -> np.ndarray:
    """``codes`` with each column from ``start`` on permuted across the reads that reach it.

    Every read keeps its length, every position its base composition, and no position its link to
    another: what a window repeats here is what its composition alone repeats.
    """
    rng = np.random.default_rng(RECURRENCE_SHUFFLE_SEED)
    out = codes.copy()
    for col in range(start, codes.shape[1]):
        rows = np.flatnonzero(lengths > col)
        out[rows, col] = codes[rng.permutation(rows), col]
    return out


def _uncalled_before(codes: np.ndarray) -> np.ndarray:
    """Uncalled bases before each position of each read, so a window's count is one subtraction."""
    out = np.zeros((codes.shape[0], codes.shape[1] + 1), dtype=np.int64)
    out[:, 1:] = np.cumsum(codes == 4, axis=1)
    return out


def _repeats(values: np.ndarray, tested: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per column, the tested entries whose value another tested entry repeats, and the top count.

    The top count is how often the commonest tested value occurs. One sort per column replaces a
    set count per window. An untested entry takes a negative value of its own, so it never repeats
    and no tested value can equal it.
    """
    n, width = values.shape
    ordered = np.sort(np.where(tested, values, -1 - np.arange(n)[:, None]).T, axis=1)
    same = ordered[:, 1:] == ordered[:, :-1]
    in_run = np.zeros((width, n), dtype=bool)
    in_run[:, 1:] |= same
    in_run[:, :-1] |= same
    run = np.cumsum(np.hstack([np.ones((width, 1), dtype=bool), ~same]), axis=1)
    run += np.arange(width)[:, None] * (n + 1)
    top = np.bincount(run.ravel(), minlength=width * (n + 1)).reshape(width, n + 1).max(axis=1)
    return in_run.sum(axis=1), top


def _distinct(values: np.ndarray, keep: np.ndarray) -> np.ndarray:
    """Per column, how many distinct values the kept entries hold."""
    ordered = np.sort(np.where(keep, values, -1).T, axis=1)
    new = (ordered[:, 1:] != ordered[:, :-1]) & (ordered[:, 1:] >= 0)
    counts: np.ndarray = new.sum(axis=1) + (ordered[:, 0] >= 0)
    return counts


def _rolling_codes(codes: np.ndarray, k: int, *, base: int) -> np.ndarray:
    """Each read's ``k`` bases from every start, packed into one integer per ``(read, start)``.

    Base 4 packs called bases exactly, and a window holding an uncalled base is masked by the
    caller. Base 5 keeps an uncalled base as a value of its own, which a flank may hold.
    """
    width = codes.shape[1] - k + 1
    packed = np.zeros((codes.shape[0], max(width, 0)), dtype=np.int64)
    for j in range(k):
        packed = packed * base + codes[:, j : j + width]
    return packed


def _window_recurrence(
    start: int,
    k: int,
    n: int,
    n_recurrent: int,
    n_top: int,
    n_pairs: int,
    shuffled_share: float | None,
) -> WindowRecurrence:
    """The shares and the strength of one window, from counts over its ``n`` tested reads.

    ``n_top`` reads hold the commonest value, ``n_pairs`` distinct (value, flank) pairs sit among
    the ``n_recurrent`` reads whose value repeats, and ``shuffled_share`` is the recurrent share of
    the same window in the column-shuffled head.
    """
    if n == 0:
        return WindowRecurrence(start, k, 0, None, None, None, None)
    recurrent = n_recurrent / n
    top = n_top / n
    diversity = n_pairs / n_recurrent if n_recurrent else None
    strength = None
    uniform = 1.0 - (1.0 - 4.0**-k) ** (n - 1)
    # A head deep enough that uniform bases repeat every value of the window leaves nothing beyond
    # chance to measure: the floor rounds to one, and the window gets no strength.
    if n >= RECURRENCE_MIN_TESTED and top <= RECURRENCE_CONSTANT_SHARE and uniform < 1.0:
        # Divided by what the uniform floor leaves, not the shuffled one: over a window that is
        # mostly constant spacer the shuffled floor nears one, and dividing by its rest blows up.
        beyond = max(0.0, recurrent - max(uniform, shuffled_share or 0.0)) / (1.0 - uniform)
        strength = beyond * diversity if diversity is not None else 0.0
    return WindowRecurrence(start, k, n, recurrent, top, diversity, strength)


def _bounded(windows: list[WindowRecurrence], strongest: WindowRecurrence) -> bool:
    """Whether the strongest window's signal holds next door and falls away along the read.

    It holds when a window one base either side, or the next width at the same start, keeps
    :data:`RECURRENCE_HOLD_SHARE` of its strength. It falls away when the run of starts that keep
    it, at the strongest window's width, does not cover every start the scan cut: the signal drops
    on one side at least, and a side the run reaches is the end of the range, which bounds it.
    """
    floor = (strongest.strength or 0.0) * RECURRENCE_HOLD_SHARE
    by_place = {(w.start, w.k): w for w in windows}

    def keeps(w: WindowRecurrence | None) -> bool:
        return w is not None and w.strength is not None and w.strength >= floor

    s, k = strongest.start, strongest.k
    neighbours = [(s - 1, k), (s + 1, k), (s, k - 2), (s, k + 2)]
    if not any(keeps(by_place.get(place)) for place in neighbours):
        return False
    row = [w for w in windows if w.k == k]
    at = row.index(strongest)
    lo = at
    while lo > 0 and keeps(row[lo - 1]):
        lo -= 1
    hi = at
    while hi < len(row) - 1 and keeps(row[hi + 1]):
        hi += 1
    return hi - lo + 1 < len(row)


#: A column of a read is scored for a constant block only when this many reads carry a called base
#: there: the recurrence scan's floor per window, so a column is judged on as many reads as a
#: window; the block was measured with it (docs/research/unexplained-recurrence-corpus-2026-12-11.md).
CONSTANT_BLOCK_MIN_CALLED = 500
#: The share of a column's called bases one base must hold for the column to be constant. On the
#: corpus, 0.95 caught fewer plate positives and removed no false alarm (same page).
CONSTANT_BLOCK_SHARE = 0.85
#: The fewest consecutive constant columns that make a block. On the corpus, 12 caught fewer plate
#: positives and removed no false alarm (same page).
CONSTANT_BLOCK_MIN_COLUMNS = 6


@dataclass(frozen=True)
class ConstantBlock:
    """Consecutive columns ``[start, end)`` in each of which one base holds at least ``share``."""

    start: int
    end: int
    share: float


def constant_block(comps: list[CycleComposition], start: int, end: int) -> ConstantBlock | None:
    """The longest constant block in columns ``[start, end)`` of a head, or ``None`` under the floor.

    A column is constant when one base holds :data:`CONSTANT_BLOCK_SHARE` of its called bases (N
    left out), and it is scored only when :data:`CONSTANT_BLOCK_MIN_CALLED` reads called a base
    there; an unscored column ends a block. A homopolymer counts. ``share`` is the lowest column
    share inside the block. Counts are recovered from the per-cycle fractions, which are exact
    integer divisions of the head's own counts.
    """
    best: ConstantBlock | None = None
    run_start: int | None = None
    shares: list[float] = []
    for col in range(start, min(end, len(comps)) + 1):
        share = None
        if col < min(end, len(comps)):
            comp = comps[col]
            called = round(comp.n_sampled * (1.0 - comp.n))
            if called >= CONSTANT_BLOCK_MIN_CALLED:
                top = max(round(f * comp.n_sampled) for f in (comp.a, comp.c, comp.g, comp.t))
                share = top / called
        if share is not None and share >= CONSTANT_BLOCK_SHARE:
            if run_start is None:
                run_start, shares = col, []
            shares.append(share)
            continue
        if run_start is not None and (best is None or len(shares) > best.end - best.start):
            best = ConstantBlock(run_start, run_start + len(shares), min(shares))
        run_start = None
    if best is None or best.end - best.start < CONSTANT_BLOCK_MIN_COLUMNS:
        return None
    return best


def _name_tags(name_fields: list[list[str]]) -> ReadNameGrammar:
    """The share of read names with a tag, and the share of those tags that are distinct.

    Each field position of the headers is judged on its own, and the shares are those of the
    position with the most distinct tags, more tags breaking a tie. A sample index repeated in the
    comment then cannot mask a UMI that varies on the identifier before it.
    """
    if not name_fields:
        return ReadNameGrammar(tag_share=None, tag_distinct_share=None)
    best: list[str] = []
    for pos in range(max(len(fields) for fields in name_fields)):
        tags = [
            m.group(1)
            for fields in name_fields
            if pos < len(fields) and (m := _READ_NAME_TAG.search(fields[pos]))
        ]
        if (len(set(tags)), len(tags)) > (len(set(best)), len(best)):
            best = tags
    return ReadNameGrammar(
        tag_share=len(best) / len(name_fields),
        tag_distinct_share=len(set(best)) / len(best) if best else None,
    )


def parse_read_name(name: str | None, name_fields: list[list[str]]) -> ReadNameGrammar:
    """Parse an Illumina header; detect SRA-normalized headers (the index has been stripped).

    ``name_fields``, the whitespace fields of every header in the head, gives the two tag shares.
    """
    tags = _name_tags(name_fields)
    if not name:
        return tags
    if _SRA_HEADER.match(name):
        return tags.model_copy(update={"sra_normalized": True})
    fields = name.split(":")
    if len(fields) >= 7:
        index_match = _ILLUMINA_INDEX.search(name)
        index = index_match.group(1) if index_match else None
        lane: int | None
        tile: int | None
        try:
            lane = int(fields[3])
            tile = int(fields[4])
        except ValueError:
            lane = None
            tile = None
        return tags.model_copy(
            update={
                "parsed": True,
                "instrument": fields[0],
                "run": fields[1],
                "flowcell": fields[2],
                "lane": lane,
                "tile": tile,
                "index": index,
            }
        )
    return tags


def quality_encoding(
    min_ord: int | None, max_ord: int | None
) -> Literal["phred33", "phred64", "unknown"]:
    """Infer the Phred offset from the observed quality-char ordinal range."""
    if min_ord is None or max_ord is None:
        return "unknown"
    if min_ord < 64:
        return "phred33"
    if max_ord > 74:
        return "phred64"
    return "unknown"
