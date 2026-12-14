#!/usr/bin/env python3
"""Reproduce the unexplained-recurrence corpus measurement of 2026-12-11.

Five steps, one subcommand each. Each step reads what the ones before it wrote:

    python scripts/research/unexplained_recurrence_corpus.py select    --work W --out accessions.tsv
    python scripts/research/unexplained_recurrence_corpus.py fetch     --accessions A --heads H --ledger L
    python scripts/research/unexplained_recurrence_corpus.py records   --accessions A --heads H --store S --out D
    python scripts/research/unexplained_recurrence_corpus.py measure   --accessions A --heads H --out R \
        [--records D --verdicts V]
    python scripts/research/unexplained_recurrence_corpus.py summarize --accessions A --results R [--verdicts V]

``select`` is a snapshot of live archives: ENA and GEO gain deposits daily, so a later run picks
other runs. That is why its output, the accession list, is committed beside the page and is the
input to the other steps. ``fetch`` reads each FASTQ as a bounded head through seqforge's own
range read and stores the compressed bytes it received, logging the size of every response and
refusing a request that would cross the cap. ``records`` reads each run's archive records from a
labdata metadata store, or from ENA for a run the store lacks. ``measure`` reads each stored head
through ``FastqHead`` (so through ``BoundedReader``) under a two-part budget, prepares each run's
heads with ``prepare_spots`` as the guard does, and runs ``recurrence_scan`` over the first 300
bases; with ``--verdicts`` it also resolves each run with its records and writes the bulk guard's
verdict on each check. ``summarize`` prints the page's tables from those results alone.

No request carries a name, an email or any other personal identifier, and E-utilities is called
without a key at under one request a second.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import re
import statistics
import sys
import tempfile
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
import requests

from seqforge.io.archive import _joined, one_record_per_accession, parse_sra_package_set
from seqforge.io.remote import _range_get, fastq_targets_meta, hosted_whole_file
from seqforge.models.records import ArchiveRecord, ArchiveRecordSet, FreeText, RecordAttribute
from seqforge.probe import DEFAULT_MAX_BYTES, DEFAULT_MAX_READS, build_observation
from seqforge.probe.signals import (
    RecurrenceScan,
    WindowRecurrence,
    prepare_spots,
    recurrence_scan,
)
from seqforge.probe.streaming import Budget, FastqHead
from seqforge.resolve import (
    OPERATOR_HYPOTHESIS_ID,
    Hypothesis,
    ResolveOutput,
    exit_code_for,
    resolve_dataset,
)
from seqforge.resolve.escalate import GuardKind

#: Every random choice in every step derives from this seed.
SEED = 20261211
#: The probe's default head, and the two depths the depth curve adds around it.
DEPTHS = (500, DEFAULT_MAX_READS, 5000)
#: The span a ``bulk-rnaseq`` winner declares cDNA: its reads' ``max_len``.
SCAN_END = 300
#: The total download the user approved, metadata included.
CAP_BYTES = 150_000_000
#: Strengths the summary counts false positives at. Candidates to argue over, not a choice.
THRESHOLDS = (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8)

ENA_FILEREPORT = "https://www.ebi.ac.uk/ena/portal/api/filereport"
ENA_SEARCH = "https://www.ebi.ac.uk/ena/portal/api/search"
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
RUN_FIELDS = (
    "run_accession,study_accession,library_layout,instrument_platform,instrument_model,"
    "library_strategy,library_source,read_count,base_count,fastq_bytes,fastq_ftp,fastq_md5,"
    "submitted_format,library_construction_protocol"
)

#: The control pool's search terms that name bulk RNA-seq.
BULK_TERMS = frozenset({"bulk RNA-seq", "TruSeq Stranded mRNA", "polyA selected RNA-seq"})
#: Deposits drawn from the bulk pool before stratifying, and how many the corpus keeps.
BULK_OVERSAMPLE = 450
BULK_KEEP = 150
#: Bulk runs that also get the 500 and 5,000 read heads.
DEPTH_BULK_RUNS = 8
#: Metadata requests in flight at once.
WORKERS = 6
#: Head reads in flight at once: the FASTQ host refuses connections above a few per client.
HEAD_WORKERS = 3
#: The scheme heads are read over. ENA's FASTQ host refused HTTPS connections from the measuring
#: machine on 2026-12-11 while it answered plain HTTP, with the same 206 and the same bytes.
FASTQ_SCHEME = "http://"


@dataclass(frozen=True)
class Search:
    """One archive search that yields studies of a class, and how many of them the corpus keeps."""

    klass: str
    role: str
    source: str  # "ena": a read_run query; "geo": an E-utilities GDS term
    query: str
    n_studies: int


#: The hard-negative and positive searches. An ENA query that returns more runs than
#: ``ENA_SEARCH_LIMIT`` is read only that far, in ENA's own order.
SEARCHES = (
    Search(
        "umi-bulk",
        "hard-negative",
        "ena",
        'library_construction_protocol="*CORALL*" AND library_source="TRANSCRIPTOMIC"',
        4,
    ),
    Search(
        "umi-bulk",
        "hard-negative",
        "ena",
        'library_construction_protocol="*Pico*" AND library_construction_protocol="*v3*"'
        ' AND library_source="TRANSCRIPTOMIC"',
        4,
    ),
    Search(
        "amplicon",
        "hard-negative",
        "ena",
        'library_construction_protocol="*AmpliSeq*" AND library_strategy="RNA-Seq"',
        5,
    ),
    Search(
        "high-duplicate",
        "hard-negative",
        "ena",
        'library_strategy="miRNA-Seq" AND library_source="TRANSCRIPTOMIC"',
        5,
    ),
    Search(
        "adaptase",
        "hard-negative",
        "ena",
        'library_construction_protocol="*Adaptase*" AND library_source="TRANSCRIPTOMIC"',
        5,
    ),
    Search(
        "bam-derived",
        "hard-negative",
        "ena",
        'submitted_format="BAM" AND library_strategy="RNA-Seq" AND library_source="TRANSCRIPTOMIC"',
        6,
    ),
    Search("drug-seq", "positive", "geo", '"DRUG-seq" OR "DRUGseq"', 8),
    Search("brb-seq", "positive", "geo", '"BRB-seq"', 8),
    Search("plate-seq", "positive", "geo", '"PLATE-seq"', 6),
    Search("prime-seq", "positive", "geo", '"prime-seq"', 6),
    Search("mac-seq", "positive", "geo", '"MAC-seq"', 3),
)
ENA_SEARCH_LIMIT = 3000
#: Series a term search finds that are another method of the same name: a chemical-target
#: ChIP assay called Drug-seq, which carries no plate barcode.
EXCLUDED_SERIES = frozenset({"GSE55901", "GSE55903", "GSE55904"})
#: The deposit the spec reproduces the failure on, at its lowest run accession.
FIXED_ROWS = (("PRJNA735181", "SRR14730301", "drug-seq", "positive", "the spec's reproduction"),)

#: Bulk runs that are not ordinary bulk, found by reading their records on 2026-12-12 and 2026-12-13:
#: SRR29003403 bulk MARS-seq, SRR5445416 inDrop (a modified CEL-Seq), SRR15824036 CEL-Seq2,
#: SRR4778533 CEL-seq, SRR12103332 10x Chromium 3' v3, SRR35225765 single-cell RNA-seq, and
#: SRR36949649 QIAseq UPX 3'. They stay in the corpus, so the measurement still reproduces.
NOT_ORDINARY_BULK = frozenset(
    {
        "SRR29003403",
        "SRR5445416",
        "SRR15824036",
        "SRR4778533",
        "SRR12103332",
        "SRR35225765",
        "SRR36949649",
    }
)
#: Positives whose deposited files hold no barcode pool, read off their heads and records on
#: 2026-12-12: only the cDNA read deposited (7), split per sample before upload (4), barcode or UMI
#: trimmed or moved to the read names (3), and not a sample-pooled library at all (3).
NO_POOL_IN_FILES = frozenset(
    {
        "SRR10270099",
        "SRR18396199",
        "SRR36176767",
        "SRR15262439",
        "SRR18558286",
        "SRR26341902",
        "SRR31555846",
        "SRR25870949",
        "SRR29319974",
        "SRR40332761",
        "SRR31954769",
        "SRR32835298",
        "SRR33343703",
        "SRR15853483",
        "SRR12906073",
        "SRR16203722",
        "SRR14890373",
    }
)

ACCESSION_COLUMNS = (
    "study",
    "run",
    "role",
    "class",
    "stratum",
    "layout",
    "mean_len",
    "instrument",
    "kit",
    "depth_curve",
    "found_by",
)


class Ledger:
    """Every byte received, one JSON line per response, held under a cap across invocations."""

    def __init__(self, path: Path, cap: int) -> None:
        self.path = path
        self.cap = cap
        self.total = 0
        self._lock = threading.Lock()
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self.total += int(json.loads(line)["bytes"])

    def allows(self, planned: int) -> bool:
        """Whether a response of ``planned`` bytes keeps the total under the cap.

        Up to :data:`WORKERS` requests run at once, so each must also leave room for the others.
        """
        return self.total + planned * WORKERS <= self.cap

    def log(self, kind: str, what: str, n_bytes: int) -> None:
        """Add one response to the total and to the log."""
        with self._lock, self.path.open("a", encoding="utf-8") as fh:
            self.total += n_bytes
            row = {"kind": kind, "what": what, "bytes": n_bytes, "total": self.total}
            fh.write(json.dumps(row) + "\n")


_LAST_CALL: dict[str, float] = {}
#: Where answers to metadata GETs are kept, so a re-run of ``select`` asks nothing twice.
_CACHE: list[Path] = []


def _get_text(url: str, params: dict[str, str], ledger: Ledger, kind: str, gap: float) -> str:
    """A GET that waits ``gap`` seconds between calls to one host and retries a transient status."""
    key = hashlib.sha256(f"{url} {json.dumps(params, sort_keys=True)}".encode()).hexdigest()
    cached = _CACHE[0] / f"{key}.txt" if _CACHE else None
    if cached is not None and cached.exists():
        return cached.read_text(encoding="utf-8")
    text = _get_live(url, params, ledger, kind, gap)
    if cached is not None:
        cached.write_text(text, encoding="utf-8")
    return text


def _get_live(url: str, params: dict[str, str], ledger: Ledger, kind: str, gap: float) -> str:
    """The network half of :func:`_get_text`."""
    host = url.split("/")[2]
    for attempt in range(5):
        wait = _LAST_CALL.get(host, 0.0) + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        if not ledger.allows(1 << 20):
            raise SystemExit(f"stopping before the {ledger.cap}-byte cap: {ledger.total} received")
        try:
            response = requests.get(url, params=params, timeout=90)
        except (requests.ConnectionError, requests.Timeout):
            _LAST_CALL[host] = time.monotonic()
            time.sleep(2.0**attempt)
            continue
        _LAST_CALL[host] = time.monotonic()
        ledger.log(kind, f"{url} {json.dumps(params, sort_keys=True)}", len(response.content))
        if response.status_code == 200:
            return response.text
        if response.status_code in {429, 500, 502, 503, 504}:
            time.sleep(2.0**attempt)
            continue
        raise RuntimeError(f"GET {url} -> HTTP {response.status_code}: {response.text[:200]}")
    raise RuntimeError(f"GET {url}: no answer after retries")


def _tsv_rows(text: str) -> list[dict[str, str]]:
    """ENA's TSV as rows; a header-only answer is an empty list."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return []
    header = lines[0].split("\t")
    return [dict(zip(header, ln.split("\t"), strict=False)) for ln in lines[1:]]


def _runs(accession: str, ledger: Ledger, limit: int) -> list[dict[str, str]]:
    """ENA's first ``limit`` runs of an accession, in ENA's order."""
    params = {
        "accession": accession,
        "result": "read_run",
        "fields": RUN_FIELDS,
        "format": "tsv",
        "limit": str(limit),
    }
    return _tsv_rows(_get_text(ENA_FILEREPORT, params, ledger, "meta", 0.35))


def _fastq_files(run: dict[str, str]) -> list[tuple[str, str, int]]:
    """The run's FASTQ files to read: ``_1`` and ``_2`` when both exist, else every file."""
    targets = fastq_targets_meta(run)
    mates = [t for t in targets if re.search(r"_[12]\.fastq\.gz$", t[0])]
    return mates if len(mates) == 2 else targets


# ---------------------------------------------------------------- select


def bulk_pool(control_pool: Path) -> list[str]:
    """Deposits a bulk term found whose every assay triple is transcriptomic RNA-Seq."""
    out = []
    with control_pool.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            triples = [t for t in row["assay_triples"].split(";") if t]
            if not BULK_TERMS & set(row["found_by"].split(";")) or not triples:
                continue
            if all(t.split("|")[:2] == ["RNA-Seq", "TRANSCRIPTOMIC"] for t in triples):
                out.append(row["project"])
    return sorted(out)


def mean_mate_length(run: dict[str, str]) -> float | None:
    """Bases per read file per spot, from ENA's totals."""
    try:
        reads, bases = int(run["read_count"]), int(run["base_count"])
    except (KeyError, ValueError):
        return None
    n_files = len(_fastq_files(run)) or 1
    return bases / reads / n_files if reads else None


def length_bin(mean_len: float | None) -> str:
    """The read-length stratum."""
    if mean_len is None:
        return "len?"
    for top, name in ((50, "≤50"), (75, "51–75"), (100, "76–100"), (150, "101–150")):
        if mean_len <= top + 0.5:
            return name
    return ">150"


def instrument_family(model: str) -> str:
    """The instrument stratum."""
    for pattern, name in (
        (r"NovaSeq", "NovaSeq"),
        (r"NextSeq", "NextSeq"),
        (r"HiSeq (X|3000|4000)", "HiSeq 3000/4000/X"),
        (r"HiSeq|Genome Analyzer", "HiSeq 2000/2500"),
        (r"BGISEQ|DNBSEQ|MGISEQ|BGI|MGI", "DNBSEQ"),
    ):
        if re.search(pattern, model, re.IGNORECASE):
            return name
    return "other"


def kit_class(protocol: str) -> str:
    """The library-kit class a protocol text names, or ``unstated``."""
    text = protocol.lower()
    for needle, name in (
        ("truseq", "TruSeq"),
        ("nebnext", "NEBNext"),
        ("quantseq", "Lexogen"),
        ("lexogen", "Lexogen"),
        ("smart", "SMART"),
        ("kapa", "KAPA"),
        ("illumina", "Illumina other"),
    ):
        if needle in text:
            return name
    return "unstated" if not text.strip() else "other"


def allocate(sizes: dict[str, int], n: int) -> dict[str, int]:
    """One per stratum, the rest proportional to stratum size by largest remainder."""
    keys = sorted(sizes)
    alloc = dict.fromkeys(keys, 1)
    left = n - len(keys)
    spare = {k: sizes[k] - 1 for k in keys}
    while left > 0 and any(spare.values()):
        total = sum(spare.values())
        quota = {k: left * spare[k] / total for k in keys}
        give = {k: min(spare[k], math.floor(quota[k])) for k in keys}
        rest = left - sum(give.values())
        order = sorted(keys, key=lambda k: (quota[k] - math.floor(quota[k]), k), reverse=True)
        for k in order:
            if rest <= 0:
                break
            if spare[k] > give[k]:
                give[k] += 1
                rest -= 1
        for k in keys:
            alloc[k] += give[k]
            spare[k] -= give[k]
        left = n - sum(alloc.values())
    return alloc


def _first_run_with_fastq(accession: str, ledger: Ledger) -> dict[str, str] | None:
    """ENA's first run of an accession that has FASTQ, among its first five."""
    for run in _runs(accession, ledger, 5):
        if _fastq_files(run):
            return run
    return None


def _row(run: dict[str, str], role: str, klass: str, found_by: str) -> dict[str, str]:
    """One accession-list row from a run's metadata."""
    mlen = mean_mate_length(run)
    layout = "PE" if len(_fastq_files(run)) == 2 else "SE"
    inst = instrument_family(run.get("instrument_model", ""))
    kit = kit_class(run.get("library_construction_protocol", ""))
    return {
        "study": run["study_accession"],
        "run": run["run_accession"],
        "role": role,
        "class": klass,
        "stratum": f"{layout}|{length_bin(mlen)}|{inst}",
        "layout": layout,
        "mean_len": f"{mlen:.0f}" if mlen else "",
        "instrument": run.get("instrument_model", ""),
        "kit": kit,
        "depth_curve": "no",
        "found_by": found_by,
    }


def select_bulk(control_pool: Path, ledger: Ledger, rng: random.Random) -> list[dict[str, str]]:
    """The stratified bulk sample: oversample, read one run each, then allocate by stratum."""
    pool = bulk_pool(control_pool)
    print(f"bulk pool: {len(pool)} deposits", file=sys.stderr)
    drawn = rng.sample(pool, BULK_OVERSAMPLE)
    with ThreadPoolExecutor(WORKERS) as pool_ex:
        runs = list(pool_ex.map(lambda p: _first_run_with_fastq(p, ledger), drawn))
    rows = [_row(run, "bulk", "bulk", "control pool, bulk-only") for run in runs if run]
    print(f"  {len(rows)} of {len(drawn)} drawn have FASTQ; {ledger.total} bytes", file=sys.stderr)
    by_stratum: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        by_stratum[row["stratum"]].append(row)
    alloc = allocate({k: len(v) for k, v in by_stratum.items()}, BULK_KEEP)
    chosen = []
    for stratum in sorted(by_stratum):
        members = by_stratum[stratum]
        kits: dict[str, list[dict[str, str]]] = defaultdict(list)
        for row in members:  # drawn order, so the seed decides
            kits[row["kit"]].append(row)
        queue = list(kits.values())
        picked: list[dict[str, str]] = []
        while len(picked) < alloc[stratum]:
            for bucket in queue:
                if bucket and len(picked) < alloc[stratum]:
                    picked.append(bucket.pop(0))
        chosen.extend(picked)
    for row in rng.sample(chosen, DEPTH_BULK_RUNS):
        row["depth_curve"] = "yes"
    return chosen


def _geo_bioprojects(term: str, ledger: Ledger) -> list[tuple[str, str]]:
    """``(GSE, BioProject)`` for every GEO Series an E-utilities term search finds."""
    params = {
        "db": "gds",
        "term": f"({term}) AND gse[ETYP]",
        "retmax": "500",
        "retmode": "json",
    }
    ids = json.loads(_get_text(f"{EUTILS}/esearch.fcgi", params, ledger, "meta", 1.2))
    uids = ids["esearchresult"]["idlist"]
    if not uids:
        return []
    params = {"db": "gds", "id": ",".join(uids), "retmode": "json"}
    summary = json.loads(_get_text(f"{EUTILS}/esummary.fcgi", params, ledger, "meta", 1.2))
    out = []
    for uid in summary["result"]["uids"]:
        rec = summary["result"][uid]
        if rec.get("bioproject") and rec["accession"] not in EXCLUDED_SERIES:
            out.append((rec["accession"], rec["bioproject"]))
    return sorted(out)


def _ena_studies(query: str, ledger: Ledger) -> list[str]:
    """The studies among ENA's first runs that match a read_run query."""
    params = {
        "result": "read_run",
        "query": query,
        "fields": "study_accession",
        "format": "tsv",
        "limit": str(ENA_SEARCH_LIMIT),
    }
    rows = _tsv_rows(_get_text(ENA_SEARCH, params, ledger, "meta", 0.35))
    return sorted({r["study_accession"] for r in rows if r.get("study_accession")})


def select_extra(ledger: Ledger, rng: random.Random, taken: set[str]) -> list[dict[str, str]]:
    """Hard negatives and positives: one run from each of a seeded draw of studies per search."""
    rows: list[dict[str, str]] = []
    for study, run_acc, klass, role, why in FIXED_ROWS:
        run = _runs(run_acc, ledger, 1)[0]
        row = _row(run, role, klass, why)
        row["depth_curve"] = "yes"
        rows.append(row)
        taken.add(study)
    for search in SEARCHES:
        if search.source == "geo":
            found = [
                (bp, f"GEO {gse}: {search.query}")
                for gse, bp in _geo_bioprojects(search.query, ledger)
            ]
        else:
            found = [(s, f"ENA: {search.query}") for s in _ena_studies(search.query, ledger)]
        found = [f for f in found if f[0] not in taken]
        rng.shuffle(found)
        kept = 0
        for at in range(0, len(found), WORKERS):
            chunk = found[at : at + WORKERS]  # looked up together; kept in drawn order
            with ThreadPoolExecutor(WORKERS) as ex:
                looked = list(ex.map(lambda f: _first_run_with_fastq(f[0], ledger), chunk))
            for (study, why), found_run in zip(chunk, looked, strict=True):
                if found_run is None or kept >= search.n_studies:
                    continue
                row = _row(found_run, search.role, search.klass, why)
                row["depth_curve"] = "yes" if kept == 0 else "no"
                rows.append(row)
                taken.add(study)
                kept += 1
            if kept >= search.n_studies:
                break
        print(f"  {search.klass}: {kept} of {len(found)} studies", file=sys.stderr)
    return rows


def cmd_select(args: argparse.Namespace) -> None:
    """Write the accession list."""
    ledger = Ledger(Path(args.ledger), CAP_BYTES)
    if args.cache:
        Path(args.cache).mkdir(parents=True, exist_ok=True)
        _CACHE.append(Path(args.cache))
    rng = random.Random(SEED)
    bulk = select_bulk(Path(args.control_pool), ledger, rng)
    extra = select_extra(ledger, rng, {r["study"] for r in bulk})
    _write_tsv(Path(args.out), [*extra, *bulk], ACCESSION_COLUMNS)
    print(f"{len(bulk)} bulk, {len(extra)} other runs; {ledger.total} bytes", file=sys.stderr)


# ---------------------------------------------------------------- fetch


def _reads_wanted(row: dict[str, str]) -> int:
    """The deepest head a row is measured at."""
    return max(DEPTHS) if row["depth_curve"] == "yes" else DEFAULT_MAX_READS


def _head_reads(blob: bytes, n: int) -> FastqHead:
    """The first ``n`` reads of a stored head, through the probe's bounded reader."""
    return FastqHead.read(BytesIO(blob), Budget(n, DEFAULT_MAX_BYTES))


def _plan_bytes(want: int, size: int, read_count: int) -> int:
    """A range expected to hold ``want`` reads: the file's mean bytes per read, plus a margin."""
    per_read = size / read_count if size and read_count else 200.0
    planned = math.ceil(want * per_read * 1.12) + 8192
    return min(planned, size) if size else planned


def _fetch_row(row: dict[str, str], heads: Path, ledger: Ledger) -> str:
    """Range-read one run's FASTQ heads into its own folder; what happened, in a word."""
    folder = heads / row["run"]
    folder.mkdir(parents=True, exist_ok=True)
    meta_path = folder / "run.json"
    if meta_path.exists():
        run = json.loads(meta_path.read_text(encoding="utf-8"))
    else:
        found = _runs(row["run"], ledger, 1)
        if not found:
            return "no run"
        run = found[0]
        meta_path.write_text(json.dumps(run, sort_keys=True), encoding="utf-8")
    want = _reads_wanted(row)
    read_count = int(run.get("read_count") or 0)
    for url, _md5, size in _fastq_files(run):
        path = folder / (url.rsplit("/", 1)[-1] + ".head")
        if path.exists() and _head_reads(path.read_bytes(), want).n_reads >= min(
            want, read_count or want
        ):
            continue
        planned = _plan_bytes(want, size, read_count)
        url = url.replace("https://", FASTQ_SCHEME, 1)
        for _attempt in range(2):
            if not ledger.allows(planned):
                return "cap"
            blob = _range_get_patiently(url, planned)
            if blob is None:
                return "error"
            ledger.log("head", url, len(blob))
            path.write_bytes(blob)
            got = _head_reads(blob, want).n_reads
            if got >= want or len(blob) < planned:
                break
            planned = math.ceil(len(blob) / max(got, 1) * want * 1.1) + 8192
    return "ok"


def _range_get_patiently(url: str, planned: int) -> bytes | None:
    """The bounded range read, retried with backoff when the host refuses a connection."""
    for attempt in range(5):
        try:
            blob, _total = _range_get(url, max_bytes=planned)
        except RuntimeError as exc:
            if "failed:" not in str(exc) or attempt == 4:
                print(f"{url}: {exc}", file=sys.stderr)
                return None
            time.sleep(5.0 * 2**attempt)
            continue
        return blob
    return None


def cmd_fetch(args: argparse.Namespace) -> None:
    """Range-read each listed run's FASTQ heads into ``--heads``, under the cap, in list order."""
    ledger = Ledger(Path(args.ledger), CAP_BYTES)
    heads = Path(args.heads)
    rows = _read_tsv(Path(args.accessions))
    with ThreadPoolExecutor(HEAD_WORKERS) as ex:
        outcomes = list(ex.map(lambda r: _fetch_row(r, heads, ledger), rows))
    for row, outcome in zip(rows, outcomes, strict=True):
        if outcome != "ok":
            print(f"{row['run']}: {outcome}", file=sys.stderr)
    print(f"done: {ledger.total} bytes in total", file=sys.stderr)


# ---------------------------------------------------------------- records

#: The ENA fields a run's records are built from when the metadata store lacks the run.
ENA_RECORD_FIELDS = (
    "run_accession,experiment_accession,study_accession,library_strategy,library_source,"
    "experiment_title,library_name,library_construction_protocol,study_title"
)


def _ena_record_set(run: str, fields: dict[str, str]) -> ArchiveRecordSet:
    """A run's records from ENA ``filereport`` fields, under the labels the archive reader uses.

    Only what the guard reads: the study's title, and the experiment's strategy, source, title,
    library name and protocol. A stored ``run.json`` lacks the experiment accession, so the
    experiment is then named after its run.
    """
    study = fields.get("study_accession") or f"{run}-study"
    experiment = fields.get("experiment_accession") or f"{run}-experiment"

    def free(*labels: str) -> list[FreeText]:
        return [FreeText(label=lb, text=fields[lb]) for lb in labels if fields.get(lb)]

    records = [
        ArchiveRecord(level="project", accession=study, free_text=free("study_title")),
        ArchiveRecord(
            level="experiment",
            accession=experiment,
            parent=study,
            attributes=[
                RecordAttribute(name=name, value=fields[name])
                for name in ("library_strategy", "library_source")
                if fields.get(name)
            ],
            free_text=free("experiment_title", "library_name", "library_construction_protocol"),
        ),
        ArchiveRecord(level="run", accession=run, parent=experiment),
    ]
    return ArchiveRecordSet(source="ena-filereport", query=run, records=records)


def cmd_records(args: argparse.Namespace) -> None:
    """Each listed run's archive records: the lab's metadata store first, then ENA ``filereport``.

    The store is read through ``labdata`` for these runs' experiments only, and each experiment's
    package goes through the archive reader's own parser. For a run the store lacks, ENA's
    ``filereport`` is asked; when ENA does not answer, the ``filereport`` row that ``fetch`` stored
    as ``run.json`` stands in. ``sources.tsv`` says which source served each run.
    """
    import labdata

    rows = _read_tsv(Path(args.accessions))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    store = labdata.open_store(root=args.store)
    runs = [r["run"] for r in rows]
    walk = store.experiments_for_many(runs, partial=True)
    sources = []
    for row in rows:
        run = row["run"]
        experiments = sorted({e.accession for e in walk.held.get(run, [])})
        if experiments:
            packages = parse_sra_package_set(
                _joined("EXPERIMENT_PACKAGE_SET", store.raw(experiments))
            )
            rs = ArchiveRecordSet(
                source="ncbi-sra", query=run, records=one_record_per_accession(packages)
            )
            source = f"store {store.settings.get('build')}"
        else:
            try:
                text = requests.get(
                    ENA_FILEREPORT,
                    params={"accession": run, "result": "read_run", "fields": ENA_RECORD_FIELDS},
                    timeout=60,
                ).text
                found = _tsv_rows(text)
            except requests.RequestException:
                found = []
            if found and found[0].get("run_accession") == run:
                rs, source = _ena_record_set(run, found[0]), "ena filereport"
            else:
                folder = _run_folder([Path(h) for h in args.heads], run)
                if folder is None:
                    print(f"{run}: no records", file=sys.stderr)
                    continue
                stored = json.loads((folder / "run.json").read_text("utf-8"))
                rs, source = _ena_record_set(run, stored), "ena filereport stored by fetch"
        (out / f"{run}.json").write_text(rs.model_dump_json(indent=1), encoding="utf-8")
        sources.append({"run": run, "source": source})
        print(f"{run}: {source}", file=sys.stderr)
    _write_tsv(out / "sources.tsv", sources, ("run", "source"))


# ---------------------------------------------------------------- measure


def column_shuffled(seqs: list[str], rng: np.random.Generator) -> list[str]:
    """The reads with each base position permuted across the reads that reach it.

    Every position keeps its own base composition and loses its link to every other position,
    which is the null a composition-aware floor needs: what a window repeats when its bases are
    drawn at their observed frequencies and independently.
    """
    width = min(SCAN_END, max(len(s) for s in seqs))
    lengths = np.fromiter((len(s) for s in seqs), dtype=np.int64, count=len(seqs))
    arr = np.full((len(seqs), width), ord("N"), dtype=np.uint8)
    for j, s in enumerate(seqs):
        raw = s[:width].encode("ascii", "replace")
        arr[j, : len(raw)] = np.frombuffer(raw, dtype=np.uint8)
    for col in range(width):
        rows = np.flatnonzero(lengths > col)
        arr[rows, col] = arr[rng.permutation(rows), col]
    return [
        arr[j, : min(int(lengths[j]), width)].tobytes().decode("ascii") for j in range(len(seqs))
    ]


def null_strength(w: WindowRecurrence, null_share: float | None) -> float | None:
    """A window's strength with the column-shuffled recurrence as its chance floor.

    The floor is the higher of the shipped uniform floor and the shuffled one, and the scale stays
    the shipped one (divided by one minus the uniform floor), so the two variants differ only where
    composition raises chance above uniform. Dividing by one minus the shuffled floor instead blows
    up where that floor nears one, as it does over a window that is mostly a constant spacer.
    """
    if w.strength is None or w.recurrent_share is None:
        return None
    uniform = 1.0 - (1.0 - 4.0**-w.k) ** (w.n_tested - 1)
    floor = max(uniform, null_share or 0.0)
    beyond = max(0.0, w.recurrent_share - floor) / (1.0 - uniform)
    return beyond * (w.flank_diversity or 0.0)


def _best(
    windows: Iterable[tuple[WindowRecurrence, float | None]], by_bases: bool
) -> tuple[WindowRecurrence, float] | None:
    """The window a rule names: most recurrent bases (strength × k), or highest strength."""
    ranked = [
        ((s * w.k if by_bases else s), -w.start, w.k, w, s) for w, s in windows if s is not None
    ]
    if not ranked:
        return None
    top = max(ranked, key=lambda r: r[:3])
    return top[3], top[4]


def duplicate_share(seqs: list[str], width: int = 50) -> float:
    """Share of reads whose first ``width`` bases occur in another read: a PCR-duplicate proxy."""
    counts: dict[str, int] = defaultdict(int)
    for s in seqs:
        counts[s[:width]] += 1
    return sum(1 for s in seqs if counts[s[:width]] >= 2) / len(seqs)


def _fmt(x: float | None) -> str:
    return "" if x is None else f"{x:.4f}"


def file_metrics(seqs: list[str], seed: int) -> dict[str, str]:
    """Every number the page reads off one head."""
    scan: RecurrenceScan = recurrence_scan(seqs, 0, SCAN_END)
    null = recurrence_scan(column_shuffled(seqs, np.random.default_rng(seed)), 0, SCAN_END)
    null_share = {(w.start, w.k): w.recurrent_share for w in null.windows}
    uniform = [(w, w.strength) for w in scan.windows]
    shuffled = [(w, null_strength(w, null_share.get((w.start, w.k)))) for w in scan.windows]
    out: dict[str, str] = {
        "n_reads": str(len(seqs)),
        "median_len": f"{statistics.median(len(s) for s in seqs):.0f}",
        "dup50": _fmt(duplicate_share(seqs)),
        "too_thin": str(scan.too_thin),
        "bounded": str(scan.bounded),
    }
    for name, windows, by_bases in (
        ("u_k", uniform, True),
        ("u_max", uniform, False),
        ("n_k", shuffled, True),
        ("n_max", shuffled, False),
    ):
        best = _best(windows, by_bases)
        out[f"{name}_strength"] = _fmt(best[1] if best else None)
        out[f"{name}_window"] = f"[{best[0].start},{best[0].start + best[0].k})" if best else ""
    cur = scan.strongest
    out["strength"] = _fmt(cur.strength if cur else None)
    out["recurrent_share"] = _fmt(cur.recurrent_share if cur else None)
    out["flank_diversity"] = _fmt(cur.flank_diversity if cur else None)
    out["top_share"] = _fmt(cur.top_share if cur else None)
    out["n_tested"] = str(cur.n_tested) if cur else ""
    for k in (6, 8, 10, 12):
        best = _best(((w, s) for w, s in uniform if w.k == k), by_bases=False)
        out[f"u_max_k{k}"] = _fmt(best[1] if best else None)
    best = _best(((w, s) for w, s in uniform if w.k >= 8), by_bases=False)
    out["u_max_k8plus"] = _fmt(best[1] if best else None)
    return out


RESULT_COLUMNS = (
    "study",
    "run",
    "role",
    "class",
    "file",
    "depth",
    "n_reads",
    "median_len",
    "dup50",
    "too_thin",
    "bounded",
    "strength",
    "u_k_window",
    "recurrent_share",
    "flank_diversity",
    "top_share",
    "n_tested",
    "u_k_strength",
    "u_max_strength",
    "u_max_window",
    "n_k_strength",
    "n_k_window",
    "n_max_strength",
    "n_max_window",
    "u_max_k6",
    "u_max_k8",
    "u_max_k10",
    "u_max_k12",
    "u_max_k8plus",
)


def _run_folder(heads: list[Path], run: str) -> Path | None:
    """The first of the head folders that holds the run's heads."""
    return next((h / run for h in heads if (h / run).is_dir()), None)


def cmd_measure(args: argparse.Namespace) -> None:
    """Measure every stored head at its depths, each run's heads prepared as the guard does.

    With ``--verdicts``, each run also goes through the shipped resolver with its records from
    ``--records``, and the guard's verdict on each check is written there, one row per run.
    """
    heads = [Path(h) for h in args.heads]
    rows = _read_tsv(Path(args.accessions))
    out_rows = []
    no_folder = 0
    empty: set[Path] = set()
    for row in rows:
        folder = _run_folder(heads, row["run"])
        no_folder += folder is None
        files = sorted(folder.glob("*.head")) if folder is not None else []
        depths = DEPTHS if row["depth_curve"] == "yes" else (DEFAULT_MAX_READS,)
        blobs = [path.read_bytes() for path in files]
        for depth in depths:
            read = [
                (path, _head_reads(blob, depth).seqs)
                for path, blob in zip(files, blobs, strict=True)
            ]
            empty.update(path for path, seqs in read if not seqs)
            read = [(path, seqs) for path, seqs in read if seqs]
            prepared = prepare_spots([seqs for _path, seqs in read])
            for (path, _seqs), seqs in zip(read, prepared, strict=True):
                if not seqs:
                    continue
                name = path.name.removesuffix(".head")
                seed = int(hashlib.sha256(f"{SEED}:{name}:{depth}".encode()).hexdigest()[:8], 16)
                try:
                    metrics = file_metrics(seqs, seed)
                except ValueError as exc:  # recurrence_scan on reads of 6 to 11 bases, 2026-12-11
                    print(f"{name}: scan failed: {exc}", file=sys.stderr)
                    metrics = {"n_reads": str(len(seqs)), "too_thin": "scan failed"}
                out_rows.append(
                    {
                        **{k: row[k] for k in ("study", "run", "role", "class")},
                        "file": name,
                        "depth": str(depth),
                        **metrics,
                    }
                )
        print(f"{row['run']}: {len(files)} files", file=sys.stderr)
    # Neither is measured, and neither reaches the verdicts: say how many, so none goes unseen.
    print(
        f"{no_folder} of {len(rows)} runs had no head folder; {len(empty)} heads were empty",
        file=sys.stderr,
    )
    _write_tsv(Path(args.out), out_rows, RESULT_COLUMNS)
    if args.verdicts:
        _measure_verdicts(rows, heads, Path(args.records) if args.records else None, args)


#: The bulk guard's reasons, by the kind its resolved Conflict is named after, and the column each
#: gets in the verdicts.
GUARD_CHECKS: dict[GuardKind, str] = {
    "unexplained-recurrence": "recurrence",
    "unscorable-file": "unscorable",
    "constant-block": "constant_block",
    "read-name-tag": "read_name_tag",
    "method-name": "method_name",
}
BULK = "bulk-rnaseq"
VERDICT_COLUMNS = (
    "study",
    "run",
    "role",
    "class",
    "label",
    "records_from",
    "exit",
    "top",
    "stopped_by",
    "guard",
    *GUARD_CHECKS.values(),
    "strategy",
    "method_names",
    "strategy_value",
)


def _label(row: dict[str, str]) -> str:
    """Where a run's class is not what its files show, the relabel; otherwise empty."""
    if row["run"] in NOT_ORDINARY_BULK:
        return "not ordinary bulk"
    if row["run"] in NO_POOL_IN_FILES:
        return "no pool in its files"
    return ""


def _probed(folder: Path) -> dict[str, tuple[Any, list[str]]]:
    """Each stored head of a run as the probe sees a remote file: its Observation and its reads."""
    run = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    hosted = {url.rsplit("/", 1)[-1]: (url, md5, size) for url, md5, size in _fastq_files(run)}
    probed = {}
    for path in sorted(folder.glob("*.head")):
        blob = path.read_bytes()
        head = _head_reads(blob, DEFAULT_MAX_READS)
        if not head.seqs:
            continue
        url, md5, size = hosted[path.name.removesuffix(".head")]
        probed[url] = build_observation(
            head, hosted_whole_file(url, md5 or None, size or len(blob), head.seqs)
        )
    return probed


def _stops(out: ResolveOutput) -> str:
    """What stops a resolve: its Blockers, Questions and open Conflicts, by code or id."""
    r = out.result
    return ";".join(
        [
            *(b.code for b in r.blockers),
            *(q.id for q in r.questions),
            *(c.id for c in r.conflicts if c.status == "open"),
        ]
    )


def run_verdict(row: dict[str, str], folder: Path, records_dir: Path | None) -> dict[str, str]:
    """One run through the shipped resolver twice: as a headless compile sees it, and asserted bulk.

    The first resolve gives the verdict a compile gets: its exit code and what stopped it. The second
    asserts ``bulk-rnaseq`` as an operator would, so the guard after the bulk win records each check
    that fired as a resolved Conflict of its own; that is each check's verdict on the run. A run
    whose asserted resolve still stops on something else never reaches the guard, and its checks
    are left empty.
    """
    probed = _probed(folder)
    paths = list(probed)
    path = records_dir / f"{row['run']}.json" if records_dir else None
    records = (
        ArchiveRecordSet.model_validate_json(path.read_text(encoding="utf-8"))
        if path is not None and path.exists()
        else None
    )
    with tempfile.TemporaryDirectory() as ws:
        plain = resolve_dataset(
            paths, records=records, workspace=ws, use_cache=False, _probed=probed
        )
        asserted = resolve_dataset(
            paths,
            records=records,
            hypothesis=Hypothesis(value=BULK, id=OPERATOR_HYPOTHESIS_ID, confidence=1.0),
            workspace=ws,
            use_cache=False,
            _probed=probed,
        )
    a = asserted.result
    reached = not a.blockers and not a.questions and all(c.status != "open" for c in a.conflicts)
    resolved = {c.id: c for c in a.conflicts if c.status == "resolved"}
    out = {
        **{k: row[k] for k in ("study", "run", "role", "class")},
        "label": _label(row),
        "records_from": "" if records is None else records.source,
        "exit": str(exit_code_for(plain.result)),
        "top": plain.result.candidates[0].technology if plain.result.candidates else "",
        "stopped_by": _stops(plain),
        "guard": "reached" if reached else f"not reached: {_stops(asserted)}",
    }
    for kind, col in GUARD_CHECKS.items():
        out[col] = (
            ("1" if f"conflict-{kind}-asserted-{BULK}" in resolved else "0") if reached else ""
        )
    veto = resolved.get(f"conflict-library-strategy-{BULK}")
    out["strategy"] = ("1" if veto else "0") if reached else ""
    named = resolved.get(f"conflict-method-name-asserted-{BULK}")
    out["method_names"] = next(
        (
            p.value.removeprefix("the records name ")
            for p in (named.positions if named else [])
            if p.value.startswith("the records name ")
        ),
        "",
    )
    out["strategy_value"] = next(
        (p.value for p in (veto.positions if veto else []) if p.basis == "asserted"), ""
    )
    return out


def _measure_verdicts(
    rows: list[dict[str, str]],
    heads: list[Path],
    records_dir: Path | None,
    args: argparse.Namespace,
) -> None:
    """Every run's verdicts, in list order, across ``--workers`` processes."""
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor

    jobs = [(row, folder) for row in rows if (folder := _run_folder(heads, row["run"])) is not None]
    with ProcessPoolExecutor(args.workers, mp_context=mp.get_context("fork")) as ex:
        futures = [ex.submit(run_verdict, row, folder, records_dir) for row, folder in jobs]
        verdicts = [f.result() for f in futures]
    _write_tsv(Path(args.verdicts), verdicts, VERDICT_COLUMNS)


# ---------------------------------------------------------------- summarize


def upper_bound(x: int, n: int, level: float = 0.95) -> float:
    """One-sided Clopper-Pearson upper bound; at ``x = 0`` it is ``1 - 0.05^(1/n)``, about 3/n."""
    if n == 0:
        return float("nan")
    if x >= n:
        return 1.0

    def cdf(p: float) -> float:
        return sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(x + 1))

    lo, hi = x / n, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if cdf(mid) > 1 - level:
            lo = mid
        else:
            hi = mid
    return hi


def _num(v: str) -> float:
    return float(v) if v else 0.0


VARIANTS: dict[str, str] = {
    "strength": "uniform floor, most recurrent bases (as shipped)",
    "u_max_strength": "uniform floor, highest strength",
    "n_k_strength": "column-shuffled floor, most recurrent bases",
    "n_max_strength": "column-shuffled floor, highest strength",
    "u_max_k8plus": "uniform floor, highest strength at k ≥ 8",
}


def _per_run(rows: list[dict[str, str]], col: str) -> dict[str, float]:
    """A run's score: the highest of its files'."""
    out: dict[str, float] = {}
    for r in rows:
        out[r["run"]] = max(out.get(r["run"], 0.0), _num(r[col]))
    return out


def _quantiles(xs: Sequence[float]) -> str:
    if not xs:
        return "| — | — | — | — | — |"
    s = sorted(xs)

    def q(p: float) -> float:
        return s[min(len(s) - 1, round(p * (len(s) - 1)))]

    return f"| {q(0):.2f} | {q(0.5):.2f} | {q(0.9):.2f} | {q(0.95):.2f} | {s[-1]:.2f} |"


def _table(header: Sequence[str], body: Iterable[Sequence[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(row) + " |" for row in body]
    return "\n".join(lines)


def cmd_summarize(args: argparse.Namespace) -> None:
    """Print the page's tables."""
    acc = _read_tsv(Path(args.accessions))
    res = _read_tsv(Path(args.results))
    main = [r for r in res if int(r["depth"]) == DEFAULT_MAX_READS]
    klass_of = {r["run"]: (r["role"], r["class"]) for r in acc}
    order = sorted({klass_of[r["run"]] for r in main}, key=lambda rc: (rc[0] != "bulk", rc))
    say = print

    say("## Corpus\n")
    body = []
    for role, klass in order:
        rr = [r for r in main if klass_of[r["run"]] == (role, klass)]
        listed = [a for a in acc if (a["role"], a["class"]) == (role, klass)]
        body.append(
            [
                role,
                klass,
                str(len(listed)),
                str(len({r["run"] for r in rr})),
                str(len({r["study"] for r in rr})),
                str(len(rr)),
            ]
        )
    say(_table(["role", "class", "runs listed", "runs read", "studies", "files"], body))

    say("\n## Strongest-window strength per run, as shipped (min, median, p90, p95, max)\n")
    say(
        "| role | class | runs | min | median | p90 | p95 | max |\n|---|---|---|---|---|---|---|---|"
    )
    for role, klass in order:
        rr = [r for r in main if klass_of[r["run"]] == (role, klass)]
        scores = list(_per_run(rr, "strength").values())
        say(f"| {role} | {klass} | {len(scores)} " + _quantiles(scores))

    say("\n## Runs at or above each threshold, per variant\n")
    groups = {
        "bulk": [r for r in main if r["role"] == "bulk"],
        "hard negatives": [r for r in main if r["role"] == "hard-negative"],
        "positives": [r for r in main if r["role"] == "positive"],
    }
    for col, label in VARIANTS.items():
        say(f"\n**{label}** (`{col}`)\n")
        body = []
        for t in THRESHOLDS:
            cells = [f"{t:.1f}"]
            for name, rr in groups.items():
                run_scores = _per_run(rr, col)
                x, n = sum(1 for v in run_scores.values() if v >= t), len(run_scores)
                bound = f" (≤{upper_bound(x, n):.1%})" if name != "positives" else ""
                cells.append(f"{x}/{n}{bound}")
            body.append(cells)
        say(_table(["threshold", *[f"{g} at or above" for g in groups]], body))

    say("\n## Runs at or above each threshold, per class\n")
    for col in ("strength", "n_k_strength"):
        say(f"\n**{VARIANTS[col]}** (`{col}`)\n")
        body = []
        for role, klass in order:
            rr = [r for r in main if klass_of[r["run"]] == (role, klass)]
            run_scores = _per_run(rr, col)
            n = len(run_scores)
            body.append(
                [
                    role,
                    klass,
                    *(f"{sum(1 for v in run_scores.values() if v >= t)}/{n}" for t in THRESHOLDS),
                ]
            )
        say(_table(["role", "class", *[f"{t:.1f}" for t in THRESHOLDS]], body))

    say("\n## Bulk by study half (seeded split, as shipped)\n")
    studies = sorted({r["study"] for r in groups["bulk"]})
    random.Random(SEED).shuffle(studies)
    half = set(studies[: len(studies) // 2])
    body = []
    for t in THRESHOLDS:
        cells = [f"{t:.1f}"]
        for side in (True, False):
            rr = [r for r in groups["bulk"] if (r["study"] in half) is side]
            run_scores = _per_run(rr, "strength")
            x, n = sum(1 for v in run_scores.values() if v >= t), len(run_scores)
            cells.append(f"{x}/{n} (≤{upper_bound(x, n):.1%})")
        body.append(cells)
    say(_table(["threshold", "half A", "half B"], body))

    say("\n## Bulk: where the shipped rule's window sits\n")
    pos: dict[str, int] = defaultdict(int)
    for r in groups["bulk"]:
        w = r["u_k_window"]
        if not w:
            pos["none"] += 1
            continue
        start, end = (int(x) for x in w.strip("[)").split(","))
        pos[f"k={end - start}, start {'≤2' if start <= 2 else '>2'}"] += 1
    say(_table(["window", "bulk files"], [[k, str(v)] for k, v in sorted(pos.items())]))

    say("\n## Per study, hard negatives and positives (as shipped; per file)\n")
    body = []
    for r in sorted(
        main, key=lambda r: (r["role"] == "positive", r["class"], r["study"], r["file"])
    ):
        if r["role"] == "bulk":
            continue
        body.append(
            [
                r["role"],
                r["class"],
                r["study"],
                r["file"],
                r["median_len"],
                r["dup50"],
                r["strength"] or "—",
                r["u_k_window"] or "—",
                r["u_max_strength"] or "—",
                r["n_k_strength"] or "—",
                r["n_k_window"] or "—",
            ]
        )
    say(
        _table(
            [
                "role",
                "class",
                "study",
                "file",
                "length",
                "dup50",
                "strength",
                "window",
                "max strength",
                "shuffled floor",
                "its window",
            ],
            body,
        )
    )

    say("\n## Depth curve (as shipped; per file)\n")
    deep = [
        r
        for r in res
        if klass_of[r["run"]] and r["run"] in {a["run"] for a in acc if a["depth_curve"] == "yes"}
    ]
    by_file: dict[tuple[str, str, str], dict[int, str]] = defaultdict(dict)
    for r in deep:
        by_file[(r["class"], r["study"], r["file"])][int(r["depth"])] = r["strength"] or "—"
    body = [
        [klass, study, name, *(vals.get(d, "—") for d in DEPTHS)]
        for (klass, study, name), vals in sorted(by_file.items())
    ]
    say(_table(["class", "study", "file", *[f"{d} reads" for d in DEPTHS]], body))

    say("\n## Duplication and strength, bulk files\n")
    body = []
    for lo, hi in ((0.0, 0.1), (0.1, 0.3), (0.3, 0.6), (0.6, 1.01)):
        xs = [_num(r["strength"]) for r in groups["bulk"] if lo <= _num(r["dup50"]) < hi]
        med = f"{statistics.median(xs):.2f}" if xs else "—"
        top = f"{max(xs):.2f}" if xs else "—"
        body.append([f"{lo:.1f}–{min(hi, 1.0):.1f}", str(len(xs)), med, top])
    say(_table(["dup50", "files", "median strength", "max strength"], body))
    if args.verdicts:
        summarize_verdicts(_read_tsv(Path(args.verdicts)))


#: The groups the guard's verdicts are reported in, each with the rows that belong to it.
VERDICT_GROUPS: dict[str, Callable[[dict[str, str]], bool]] = {
    "ordinary bulk": lambda r: r["role"] == "bulk" and not r["label"],
    "bulk, not ordinary": lambda r: r["role"] == "bulk" and bool(r["label"]),
    "hard negatives": lambda r: r["role"] == "hard-negative",
    "positives, pool in files": lambda r: r["role"] == "positive" and not r["label"],
    "positives, no pool in files": lambda r: r["role"] == "positive" and bool(r["label"]),
}


def summarize_verdicts(rows: list[dict[str, str]]) -> None:
    """Print the guard's verdicts per group and per check, and every ordinary bulk run that asks."""
    say = print
    checks = [*GUARD_CHECKS.values(), "strategy"]
    say("\n## The bulk guard's checks, per group\n")
    body = []
    for name, keep in VERDICT_GROUPS.items():
        rr = [r for r in rows if keep(r)]
        reached = [r for r in rr if r["guard"] == "reached"]
        fired = [r for r in reached if any(r[c] == "1" for c in checks)]
        body.append(
            [
                name,
                str(len(rr)),
                str(sum(1 for r in rr if r["exit"] != "0")),
                str(len(reached)),
                *(str(sum(1 for r in reached if r[c] == "1")) for c in checks),
                str(len(fired)),
            ]
        )
    say(
        _table(
            ["group", "runs", "stop", "guard reached", *checks, "any check"],
            body,
        )
    )
    say("\n## Positives a compile does not stop, and bulk runs whose checks did not run\n")
    body = [
        [name, r["run"], r["exit"], r["top"], r["guard"]]
        for name, keep in VERDICT_GROUPS.items()
        for r in rows
        if keep(r)
        and (
            (r["role"] == "positive" and r["exit"] == "0")
            or (r["role"] == "bulk" and r["guard"] != "reached")
        )
    ]
    say(_table(["group", "run", "exit", "top candidate", "guard"], body))
    say("\n## Ordinary bulk runs that ask, and why\n")
    body = [
        [r["run"], r["exit"], r["stopped_by"], ", ".join(c for c in checks if r[c] == "1")]
        for r in rows
        if VERDICT_GROUPS["ordinary bulk"](r) and r["exit"] != "0"
    ]
    say(_table(["run", "exit", "stopped by", "checks that fired"], body))


# ---------------------------------------------------------------- shared


def _read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def _write_tsv(path: Path, rows: list[dict[str, str]], columns: Sequence[str]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(columns), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)


def main(argv: Sequence[str] | None = None) -> None:
    """Parse the subcommand and run it."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    commands: dict[str, Callable[[argparse.Namespace], None]] = {
        "select": cmd_select,
        "fetch": cmd_fetch,
        "records": cmd_records,
        "measure": cmd_measure,
        "summarize": cmd_summarize,
    }
    p = sub.add_parser("select")
    p.add_argument(
        "--control-pool", default="docs/research/plate-deposit-cardinality/control-pool.tsv"
    )
    p.add_argument("--ledger", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--cache", default="", help="a folder that keeps metadata answers")
    p = sub.add_parser("fetch")
    p.add_argument("--accessions", required=True)
    p.add_argument("--heads", required=True)
    p.add_argument("--ledger", required=True)
    p = sub.add_parser("records")
    p.add_argument("--accessions", required=True)
    p.add_argument("--heads", nargs="+", required=True, help="where fetch stored run.json")
    p.add_argument("--store", required=True, help="the root of a labdata GEO/SRA metadata store")
    p.add_argument("--out", required=True)
    p = sub.add_parser("measure")
    p.add_argument("--accessions", required=True)
    p.add_argument("--heads", nargs="+", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--records", default="", help="the folder the records step wrote")
    p.add_argument("--verdicts", default="", help="where to write the guard's verdicts per run")
    p.add_argument("--workers", type=int, default=4)
    p = sub.add_parser("summarize")
    p.add_argument("--accessions", required=True)
    p.add_argument("--results", required=True)
    p.add_argument("--verdicts", default="", help="the guard's verdicts that measure wrote")
    args = parser.parse_args(argv)
    commands[args.cmd](args)


if __name__ == "__main__":
    main()
