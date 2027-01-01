"""What a study's bounding reads from liulab-data and liulab-paper: its linked Series and papers.

A study starts from one GEO Series. Its **linked group** is that Series, every Series one link away
from it, and every paper any of them links (whether indexed by PubMed id or DOI alone).
:func:`linked_series` gathers the group's Series, :func:`read_group` reads the group as plain data,
and :func:`group_text` renders what the model is shown: the records and each paper's abstract. Record
and paper text is only ever passed on: the repo keeps identifiers.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

from ..store_session import is_placeholder_paper, normalize_paper_key
from .bounds import SERIES

#: The Series fields the model sees, in this order, each with its label.
_SERIES_FIELDS = (
    ("Series_title", "Title"),
    ("Series_type", "Type"),
    ("Series_status", "Status"),
    ("Series_submission_date", "Submitted"),
    ("Series_summary", "Summary"),
    ("Series_overall_design", "Overall design"),
    ("Series_citation", "Citation"),
    ("Series_relation", "Relation"),
)
#: A record's link to a paper, by PubMed id or DOI.
_PAPER = ("PubMed", "DOI")


def paper_id(key: object) -> str:
    """A paper as the study files write it: ``pmid:<number>`` or ``doi:<lower_doi>``."""
    raw = str(key).strip()
    if raw.startswith(("pmid:", "doi:")):
        return raw.lower()
    canonical = normalize_paper_key(raw)
    if canonical is None:
        return f"pmid:{raw.split(':')[-1]}"
    return f"pmid:{canonical}" if canonical.isdigit() else f"doi:{canonical}"


def _fields(record: Any, name: str) -> list[str]:
    return [str(value) for value in record.field(name) if str(value).strip()]


def _far_ends(record: Any, relation: str) -> list[str]:
    return sorted({link.other for link in record.links if link.relation == relation})


def _papers(links: Iterable[Any]) -> list[str]:
    """The papers ``links`` reach, as ``PMID:<n>`` or ``DOI:<doi>``, placeholder/invalid dropped."""
    sources: dict[str, set[str]] = defaultdict(set)
    for link in links:
        if link.relation in _PAPER:
            sources[link.other].add(link.source)
    kept: list[str] = []
    for raw, said in sorted(sources.items()):
        canonical = normalize_paper_key(raw)
        if canonical is not None and not is_placeholder_paper(canonical, said):
            kept.append(raw)
    return kept


def _ends(store: Any, accessions: Iterable[str], *relations: str) -> set[str]:
    """The far ends of ``relations`` from each of ``accessions``, in one read of the store."""
    wanted = sorted(set(accessions))
    found = store.links(wanted) if wanted else {}
    return {link.other for links in found.values() for link in links if link.relation in relations}


def linked_series(store: Any, start: str) -> list[str]:
    """``start`` and every Series one link away from it, in accession order.

    Four kinds of link tie two Series: a SuperSeries and its sub-Series, a shared BioProject, two
    BioProjects one umbrella step apart, and a shared paper. A paper that only a BioProject links
    ties nothing, and neither does a reanalysis. A Series the store does not hold is kept.
    """
    own = store.links([start])[start]
    supers = {link.other for link in own if link.relation == "SubSeries of"}
    projects = {link.other for link in own if link.relation == "BioProject"}
    umbrellas = _ends(store, projects, "under umbrella")
    projects |= umbrellas | _ends(store, projects | umbrellas, "umbrella of")
    found = {start} | supers | {link.other for link in own if link.relation == "SuperSeries of"}
    found |= _ends(store, supers, "SuperSeries of")
    found |= _ends(store, projects, "BioProject of")
    found |= _ends(store, _papers(own), "PubMed of", "DOI of")
    return sorted((s for s in found if SERIES.fullmatch(s)), key=lambda s: int(s[3:]))


def _series_linking(store: Any, raw_targets: Iterable[str]) -> dict[str, set[str]]:
    """Map each raw paper link target (``PMID:...`` or ``DOI:...``) to all Series linking it."""
    pmid_targets = sorted({t for t in raw_targets if t.upper().startswith("PMID:")})
    doi_targets = sorted({t for t in raw_targets if t.upper().startswith("DOI:")})
    by_target: dict[str, set[str]] = defaultdict(set)
    if pmid_targets:
        for target, found in store.links(pmid_targets, "PubMed of").items():
            by_target[target].update(link.other for link in found if SERIES.fullmatch(link.other))
    if doi_targets:
        for target, found in store.links(doi_targets, "DOI of").items():
            by_target[target].update(link.other for link in found if SERIES.fullmatch(link.other))
    return by_target


def read_group(store: Any, papers: Any | None, entry: Mapping[str, Any]) -> dict[str, Any]:
    """One study's linked group: its Series with their samples, and the papers they link.

    ``entry`` names the study's ``id`` and its ``linked_series``. ``store`` is liulab-data's record
    store and ``papers`` is liulab-paper's :class:`~labpaper.PaperReader`, or ``None`` when no paper
    store is configured. A linked Series the store does not hold is kept, marked not held. Both
    PubMed and DOI-only papers are kept. A paper lists every Series it links, those outside the
    group included, since a paper shared with another Series is the main sign of a re-cite.
    """
    wanted = [str(gse) for gse in entry["linked_series"]]
    opened = store.open_many(wanted)
    held = {gse: rec for gse, rec in opened.items() if not isinstance(rec, Exception)}
    sample_ids = {gse: _far_ends(rec, "sample") for gse, rec in held.items()}
    samples = store.open_many(sorted({s for ids in sample_ids.values() for s in ids}))

    series: list[dict[str, Any]] = []
    raw_by_series: dict[str, list[str]] = {}
    all_raw_targets: list[str] = []
    for gse in wanted:
        record = held.get(gse)
        if record is None:
            series.append({"id": gse, "held": False})
            continue
        linked_raw = _papers(record.links)
        raw_by_series[gse] = linked_raw
        all_raw_targets.extend(linked_raw)
        series.append(
            {
                "id": gse,
                "held": True,
                "fields": {label: _fields(record, name) for name, label in _SERIES_FIELDS},
                "superseries_of": _far_ends(record, "SuperSeries of"),
                "papers": [],
                "samples": [
                    _sample(samples[s]) for s in sample_ids[gse] if not _is_error(samples[s])
                ],
            }
        )

    normalized_keys = list(
        dict.fromkeys(
            key for raw in all_raw_targets if (key := normalize_paper_key(raw)) is not None
        )
    )
    details = papers.papers(normalized_keys) if papers is not None and normalized_keys else {}

    def canonical_key(raw: str) -> str:
        norm = normalize_paper_key(raw)
        assert norm is not None
        found = details.get(norm)
        return str(found.key) if found is not None else norm

    raw_by_canonical: dict[str, set[str]] = defaultdict(set)
    paper_order: list[str] = []
    for s in series:
        if not s["held"]:
            continue
        seen_in_series: list[str] = []
        for raw in raw_by_series[s["id"]]:
            canon = canonical_key(raw)
            raw_by_canonical[canon].add(raw)
            pid = paper_id(canon)
            if pid not in seen_in_series:
                seen_in_series.append(pid)
            if canon not in paper_order:
                paper_order.append(canon)
        s["papers"] = seen_in_series

    series_by_raw = _series_linking(store, all_raw_targets)
    paper_rows = []
    for canon in paper_order:
        paper = details.get(canon)
        if paper is None:
            for raw in raw_by_canonical[canon]:
                if (norm := normalize_paper_key(raw)) is not None and norm in details:
                    paper = details[norm]
                    break
        info = getattr(paper, "info", None)
        linked_gse = sorted(
            {g for raw in raw_by_canonical[canon] for g in series_by_raw.get(raw, ())}
        )
        paper_rows.append(
            {
                "id": paper_id(canon),
                "key": canon,
                "title": getattr(info, "title", None),
                "journal": getattr(info, "journal", None),
                "published": str(info.published) if info and info.published else None,
                "types": list(getattr(info, "publication_types", ()) or ()),
                "abstract": getattr(info, "abstract", None),
                "series": linked_gse,
            }
        )
    return {"id": str(entry["id"]), "series": series, "papers": paper_rows}


def _is_error(record: object) -> bool:
    return isinstance(record, Exception)


def _sample(record: Any) -> dict[str, Any]:
    return {
        "id": record.accession,
        "title": " ".join(_fields(record, "Sample_title")),
        "source": " ".join(_fields(record, "Sample_source_name_ch1")),
        "characteristics": _fields(record, "Sample_characteristics_ch1"),
        "library": " / ".join(
            _fields(record, "Sample_library_strategy") + _fields(record, "Sample_library_source")
        ),
        "series": _fields(record, "Sample_series_id"),
    }


def group_text(group: Mapping[str, Any]) -> str:
    """The records and paper abstracts of one linked group, as the text the model reads.

    A paper with no abstract is shown by its title, journal and date only.
    """
    out = [f"STUDY PICKED BY: {group['id']}", ""]
    for s in group["series"]:
        out.append(f"=== GEO Series {s['id']} ===")
        if not s["held"]:
            out += ["(linked, but its record is not available)", ""]
            continue
        for label, values in s["fields"].items():
            out += [f"{label}: {value}" for value in values]
        out.append(f"Papers linked by this record: {', '.join(s['papers']) or 'none'}")
        out.append(f"Samples ({len(s['samples'])}):")
        for sample in s["samples"]:
            also = [g for g in sample["series"] if g != s["id"]]
            parts = [sample["title"], sample["source"], "; ".join(sample["characteristics"])]
            parts += [sample["library"], f"also in {', '.join(also)}" if also else ""]
            out.append(f"- {sample['id']}: " + " | ".join(p for p in parts if p))
        out.append("")
    for p in group["papers"]:
        out.append(f"=== Paper {p['id']} ===")
        out.append(f"Title: {p['title'] or '(not available)'}")
        out.append(f"Journal: {p['journal'] or '?'}; published {p['published'] or '?'}")
        if p["types"]:
            out.append(f"Publication type: {', '.join(p['types'])}")
        out.append(f"GEO Series that link this paper: {', '.join(p['series']) or 'none'}")
        if p["abstract"]:
            out.append(f"Abstract: {p['abstract']}")
        out.append("")
    if not group["papers"]:
        out.append("No paper is linked by any of these records.")
    return "\n".join(out).rstrip() + "\n"
