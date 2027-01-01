"""What a study's reader reads from liulab-data and liulab-paper, and where a quote is found in it.

A study's **sources** are the records of the Series its bounds file keeps, the sequenced samples of
those Series, and the bounds' papers: each paper's abstract, and its structured full-text sections
from ``labpaper.PaperReader``. A sample that is not sequenced, such as a microarray sample, is left
out, and no supplementary file of GEO or of a paper is read. A sample keeps the BioSample accession
its record links, an id copied from the record and not text a model reads. :func:`read_sources`
reads them as typed :class:`StudySources`, :func:`records_text` and :func:`papers_text` render what
a model reads, and :func:`find_quote` says where a quote is: in its record's field character for
character, or in its paper once each run of white space is one space. The text of a record or a
paper is only ever passed on: the repo keeps identifiers and short quotes.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from itertools import zip_longest
from typing import TYPE_CHECKING, Any

from ..store_session import normalize_paper_key
from .bounds import is_paper_id
from .reading import BIOSAMPLE_ID

if TYPE_CHECKING:
    from labpaper import PaperReader

    from .bounds import Bounds

#: The Series fields a model reads, in this order.
SERIES_FIELDS = (
    "Series_title",
    "Series_type",
    "Series_summary",
    "Series_overall_design",
    "Series_relation",
)
#: The sample fields a model reads, in this order.
SAMPLE_FIELDS = (
    "Sample_title",
    "Sample_source_name_ch1",
    "Sample_organism_ch1",
    "Sample_characteristics_ch1",
    "Sample_molecule_ch1",
    "Sample_description",
    "Sample_library_strategy",
    "Sample_library_source",
    "Sample_library_selection",
    "Sample_instrument_model",
    "Sample_treatment_protocol_ch1",
    "Sample_growth_protocol_ch1",
    "Sample_extract_protocol_ch1",
    "Sample_data_processing",
)
#: Fields that are read but never shown: code reads them itself.
_CODE_FIELDS = ("Sample_type", "Sample_taxid_ch1")
#: Fields that are shown once for the whole study when every sample holds the same lines.
_ONCE_FIELDS = (
    "Sample_organism_ch1",
    "Sample_molecule_ch1",
    "Sample_library_source",
    "Sample_library_selection",
    "Sample_instrument_model",
    "Sample_treatment_protocol_ch1",
    "Sample_growth_protocol_ch1",
    "Sample_extract_protocol_ch1",
    "Sample_data_processing",
)
#: The word a passage's ``record`` takes when every sample record holds the quote.
EACH_SAMPLE = "each_sample"
#: A GEO record's value is cut here in what a model reads; a protocol can run for pages.
_VALUE_CAP = 1500
#: The most characters of a line of a record that is quoted whole; a longer one is quoted by sentence.
LINE_CAP = 300
#: The most characters of one paper's full text a model reads.
FULL_TEXT_CAP = 150_000
#: The one ``Sample_type`` that marks a sequenced sample.
SEQUENCED = "SRA"
#: The relation liulab-data's store names a sample record's link to its BioSample by.
BIOSAMPLE = "BioSample"


@dataclass(frozen=True, slots=True)
class SeriesSource:
    """One GEO Series record read for a study."""

    id: str
    held: bool
    fields: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SampleSource:
    """One sequenced GEO Sample record read for a study."""

    id: str
    fields: Mapping[str, tuple[str, ...]]
    biosample_accession: str | None = None


@dataclass(frozen=True, slots=True)
class LeftOutSample:
    """One linked sample record excluded from reading (unheld or unsequenced)."""

    id: str
    why: str


@dataclass(frozen=True, slots=True)
class PaperSource:
    """One paper read for a study: normalized metadata and full-text sections from ``labpaper``."""

    id: str
    title: str | None = None
    abstract: str | None = None
    sections: tuple[tuple[str, str], ...] = ()

    @property
    def full_text(self) -> tuple[tuple[str, str], ...]:
        """The paper's full-text ``(section, text)`` pairs, empty when none is held."""
        return self.sections


@dataclass(frozen=True, slots=True)
class StudySources:
    """Typed sources of one study: Series, sequenced samples, left-out samples, and papers."""

    id: str
    series: tuple[SeriesSource, ...] = ()
    samples: tuple[SampleSource, ...] = ()
    left_out: tuple[LeftOutSample, ...] = ()
    papers: tuple[PaperSource, ...] = ()

    def sample_by_id(self) -> dict[str, SampleSource]:
        """Sequenced samples indexed by GEO Sample accession."""
        return {s.id: s for s in self.samples}


def _values(record: Any, name: str) -> tuple[str, ...]:
    return tuple(str(value) for value in record.field(name) if str(value).strip())


def read_sources(store: Any, papers: PaperReader | None, bounds: Bounds) -> StudySources:
    """The sources of the study ``bounds`` draws, as typed :class:`StudySources`.

    ``store`` is liulab-data's record store and ``papers`` is liulab-paper's
    :class:`~labpaper.PaperReader`, or ``None`` when no paper store is set up. A Series the store
    does not hold is kept, marked not held; a sample the store does not hold, or one that is not
    sequenced, is recorded under ``left_out``. Both ``pmid:<number>`` and ``doi:<lower_doi>``
    papers are resolved through ``labpaper``.
    """
    wanted = [claim.id for claim in bounds.series]
    opened = store.open_many(wanted)
    series: list[SeriesSource] = []
    sample_ids_list: list[str] = []
    for gse in wanted:
        record = opened.get(gse)
        if record is None or isinstance(record, Exception):
            series.append(SeriesSource(id=gse, held=False))
            continue
        series.append(
            SeriesSource(
                id=gse,
                held=True,
                fields={f: _values(record, f) for f in SERIES_FIELDS},
            )
        )
        for link in record.links:
            if link.relation == "sample" and link.other not in sample_ids_list:
                sample_ids_list.append(link.other)
    sample_ids_list.sort(key=lambda s: int(s[3:]) if s[3:].isdigit() else 0)
    records = store.open_many(sample_ids_list) if sample_ids_list else {}
    samples: list[SampleSource] = []
    left_out: list[LeftOutSample] = []
    for gsm in sample_ids_list:
        record = records.get(gsm)
        if record is None or isinstance(record, Exception):
            left_out.append(LeftOutSample(id=gsm, why="the store does not hold it"))
            continue
        fields = {f: _values(record, f) for f in (*SAMPLE_FIELDS, *_CODE_FIELDS)}
        kind = (fields["Sample_type"] or ("?",))[0]
        if kind != SEQUENCED:
            left_out.append(LeftOutSample(id=gsm, why=f"Sample_type {kind}: not sequenced"))
            continue
        samples.append(
            SampleSource(
                id=gsm,
                fields=fields,
                biosample_accession=_biosample_accession(record),
            )
        )

    paper_pairs = [(pid, normalize_paper_key(pid)) for pid in bounds.papers]
    lookup_keys = [key for _, key in paper_pairs if key is not None]
    details = papers.papers(lookup_keys) if papers is not None and lookup_keys else {}
    paper_sources = tuple(
        _paper_source(pid, key, details.get(key) if key is not None else None, papers)
        for pid, key in paper_pairs
    )
    return StudySources(
        id=bounds.study,
        series=tuple(series),
        samples=tuple(samples),
        left_out=tuple(left_out),
        papers=paper_sources,
    )


def _biosample_accession(record: Any) -> str | None:
    """The BioSample accession a sample record links, copied as the link writes it.

    ``None`` when the record links none, or more than one: an accession is copied, never chosen.
    A link whose far end is no BioSample accession is not one.
    """
    linked = {
        link.other
        for link in record.links
        if link.relation == BIOSAMPLE and link.forward and re.match(BIOSAMPLE_ID, link.other)
    }
    return next(iter(linked)) if len(linked) == 1 else None


def _paper_source(
    pid: str, key: str | None, paper: Any | None, reader: PaperReader | None
) -> PaperSource:
    """One paper's metadata and full-text sections, delegated to ``labpaper.PaperReader``."""
    info = getattr(paper, "info", None)
    sections: tuple[tuple[str, str], ...] = ()
    if reader is not None and paper is not None and key is not None:
        sections = tuple(reader.sections(key))
    return PaperSource(
        id=pid,
        title=getattr(info, "title", None),
        abstract=getattr(info, "abstract", None),
        sections=sections,
    )


def read_full_text(sources: StudySources) -> bool:
    """Whether any of the study's papers is read in full."""
    return any(p.sections for p in sources.papers)


def library_strategies(sources: StudySources) -> set[str]:
    """The library strategies the study's sequenced sample records name."""
    return {v for s in sources.samples for v in s.fields["Sample_library_strategy"]}


def _once(samples: tuple[SampleSource, ...]) -> dict[str, tuple[str, ...]]:
    """The fields every sample holds with the same lines, when there are two samples or more."""
    if len(samples) < 2:
        return {}
    out: dict[str, tuple[str, ...]] = {}
    for name in _ONCE_FIELDS:
        lines = {tuple(s.fields[name]) for s in samples}
        if len(lines) == 1 and (only := next(iter(lines))):
            out[name] = only
    return out


def records_text(sources: StudySources) -> str:
    """The records as a model reads them: each line ``FIELD: value``, so a quote names its field.

    Lines that every sample holds are shown once, under ``EACH_SAMPLE``.
    """
    out: list[str] = []
    for series in sources.series:
        out.append(f"=== GEO Series {series.id} ===")
        if not series.held:
            out.append("(its record is not available)")
            continue
        out += [f"{name}: {v}" for name, values in series.fields.items() for v in values]
    samples = sources.samples
    once = _once(samples)
    out.append(f"\n=== Sequenced samples: {len(samples)} ===")
    if once:
        out.append(f"{EACH_SAMPLE} (every sample record holds these lines):")
        out += [f"  {name}: {v[:_VALUE_CAP]}" for name, values in once.items() for v in values]
    for sample in samples:
        out.append(f"--- {sample.id} ---")
        out += [f"{name}: {v[:_VALUE_CAP]}" for name, v in sample_lines(sample) if name not in once]
    if sources.left_out:
        out.append(f"(left out, not sequenced or not held: {len(sources.left_out)} samples)")
    return "\n".join(out)


def sample_lines(sample: SampleSource) -> list[tuple[str, str]]:
    """The lines of one sample's own record that a model reads, each as its field and its value."""
    return [(name, value) for name in SAMPLE_FIELDS for value in sample.fields.get(name, ())]


def quotable_lines(sample: SampleSource) -> list[tuple[str, str]]:
    """What a claim can quote of one sample's own record, each piece with its field.

    A piece is one line of the record, or one sentence of a line longer than :data:`LINE_CAP`.
    """
    return [
        (name, piece)
        for name, value in sample_lines(sample)
        for piece in (
            [value] if len(value) <= LINE_CAP else re.split(r"(?<=[.;])\s+(?=[A-Z])", value)
        )
    ]


def own_record_text(sample: SampleSource) -> str:
    """One sample's own record and nothing else."""
    lines = "\n".join(f"{name}: {v[:_VALUE_CAP]}" for name, v in sample_lines(sample))
    return f"`sample` is {sample.id}. These are the lines of its own GEO record:\n{lines}"


def sample_text(sources: StudySources, sample: SampleSource) -> str:
    """One sample's record, and the title and design of the study's Series."""
    out = [f"`sample` is {sample.id}."]
    out += [f"{name}: {v[:700]}" for name, v in sample_lines(sample)]
    for series in sources.series:
        if series.held:
            for name in ("Series_title", "Series_overall_design"):
                out += [f"{name}: {v[:_VALUE_CAP]}" for v in series.fields.get(name, ())]
    return "\n".join(out)


def papers_text(sources: StudySources, *, full: bool) -> str:
    """Each paper's title and abstract, and its full text when ``full`` and the store holds it."""
    out: list[str] = []
    for paper in sources.papers:
        out.append(f"=== Paper {paper.id} ===")
        out.append(f"title: {paper.title or '(not available)'}")
        if paper.abstract:
            out.append(f"abstract: {paper.abstract}")
        if full and paper.sections:
            out.append("Full text, each paragraph headed by its section in square brackets:")
            size = 0
            for section, text in paper.sections:
                piece = f"[{section}] {text}"
                if size + len(piece) > FULL_TEXT_CAP:
                    out.append("[... the full text is cut here ...]")
                    break
                out.append(piece)
                size += len(piece)
    if not sources.papers:
        out.append("No paper belongs to this study.")
    return "\n".join(out)


@dataclass(frozen=True)
class Found:
    """Where a quote was found: a passage as the reading file writes it."""

    passage: dict[str, Any]


def _spaced(text: str) -> str:
    return " ".join(text.split())


#: A number as a record writes it: ``24``, ``24.8`` or ``24,800``.
_NUMBER = re.compile(r"\d+(?:,\d{3}(?!\d))*(?:\.\d+)*")


def _holds(line: str, text: str) -> bool:
    """Whether ``line`` holds ``text`` with no number cut in two: ``bmi: 24.8`` has no ``bmi: 24``."""
    if text not in line:
        return False
    numbers = [number.span() for number in _NUMBER.finditer(line)]
    return any(
        not any(first < end < last for end in match.span(1) for first, last in numbers)
        for match in re.finditer(f"(?=({re.escape(text)}))", line)
    )


def find_quote(quote: Mapping[str, Any] | None, sources: StudySources) -> Found | None:
    """Where ``quote`` is in its source, or ``None`` when it is not there.

    ``quote`` names its ``source`` (a record id, ``each_sample``, ``pmid:<n>`` or ``doi:<doi>``),
    the ``field`` of a record and the ``text``. A record quote is found when the named field holds
    it character for character, with no number cut: in the named record, or in every sample for
    ``each_sample``. The passage then lists every sample record that holds it in that field. A paper
    quote is found anywhere in the named paper once each run of white space is one space, and its
    section is where it was found. It may cut a number, because a citation mark joins the number
    before it: ``day 24`` with the mark 12 reads ``day 2412``.
    """
    if not quote:
        return None
    text, source = str(quote.get("text") or "").strip(), str(quote.get("source") or "").strip()
    field_name = str(quote.get("field") or "").strip()
    if not text:
        return None
    if is_paper_id(source):
        return _in_paper(text, source, sources)
    samples = {s.id: s.fields for s in sources.samples}
    holders = [
        g
        for g, fields in samples.items()
        if any(_holds(v, text) for v in fields.get(field_name, ()))
    ]
    if source == EACH_SAMPLE:
        if samples and len(holders) == len(samples):
            return Found({"record": EACH_SAMPLE, "field": field_name, "quote": text})
        return None
    if source in samples:
        if source not in holders:
            return None
        if len(holders) == len(samples) and len(samples) > 1:
            return Found({"record": EACH_SAMPLE, "field": field_name, "quote": text})
        record: str | list[str] = holders if len(holders) > 1 else source
        return Found({"record": record, "field": field_name, "quote": text})
    for series in sources.series:
        holds = series.held and any(_holds(v, text) for v in series.fields.get(field_name, ()))
        if series.id == source and holds:
            return Found({"record": source, "field": field_name, "quote": text})
    return None


def _in_paper(text: str, source: str, sources: StudySources) -> Found | None:
    paper = next((p for p in sources.papers if p.id == source), None)
    if paper is None:
        return None
    sections: list[tuple[str, str]] = []
    if paper.title:
        sections.append(("title", paper.title))
    if paper.abstract:
        sections.append(("abstract", paper.abstract))
    sections.extend(paper.sections)
    wanted = _spaced(text)
    for section, body in sections:
        if wanted in _spaced(body):
            return Found({"paper": source, "section": section, "quote": wanted})
    return None


def organisms(sample: SampleSource) -> list[tuple[str | None, str | None]]:
    """Every species a sample's record lists, as written, each with its NCBI Taxonomy id."""
    fields = sample.fields
    return list(
        zip_longest(fields.get("Sample_organism_ch1", ()), fields.get("Sample_taxid_ch1", ()))
    )


def taxonomy(sample: SampleSource) -> tuple[str | None, str | None]:
    """The first species a sample's record lists, which is the sample's own, and its id."""
    return next(iter(organisms(sample)), (None, None))


def biosample_accessions(sources: StudySources) -> dict[str, str]:
    """Each sequenced sample's BioSample accession, for the samples whose record links one."""
    return {
        s.id: s.biosample_accession for s in sources.samples if s.biosample_accession is not None
    }


def sample_ids(sources: StudySources) -> list[str]:
    """The study's sequenced samples, in accession order."""
    return [s.id for s in sources.samples]
