"""What seqforge processes, and how the wording of a technology gets its name.

Two data files sit beside the specs. ``support_list.yaml`` names what seqforge takes: technologies
with the RNA each takes, and species with their genomes. ``technology_names.yaml`` names what it does
not take. :func:`lookup_technology` turns one wording, such as a reading's ``assay``, into a standard
name and the lines of the support list that it fits. It sits beside
:func:`~seqforge.kb.match.resolve_chemistry_id`, which answers another question for ``resolve``: which
chemistry a string claims.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import AfterValidator, Field, TypeAdapter, ValidationError, model_validator

from .loader import list_spec_ids, load_all_specs, load_spec, runnable_spec_ids
from .match import curated_forms, most_specific_nodes, resolve_chemistry_id
from .schema import _Forbid

SUPPORT_LIST = Path(__file__).parent / "support_list.yaml"
TECHNOLOGY_NAMES = Path(__file__).parent / "technology_names.yaml"

#: The words of a reading's ``rna_type`` that a line may take. ``na`` is a library of DNA. The two
#: words left out, for tag libraries and for any other RNA, are never taken.
RnaType = Literal["whole_cell", "nuclear", "ribosome_bound", "cell_part", "na"]

#: A regular expression that ignores case.
_AnyCase = Annotated[
    re.Pattern[str], AfterValidator(lambda p: re.compile(p.pattern, re.IGNORECASE))
]


class Take(_Forbid):
    """One kind of RNA that a line takes, with the kits and methods that make such a library."""

    rna_type: RnaType
    #: The kind in words, for a line that takes several kinds under one ``rna_type``.
    kind: str | None = None
    #: The standard name of each kit or method, and its other spellings.
    names: dict[str, list[str]] = Field(default_factory=dict)
    #: What the metadata adds to such a library's counts.
    metadata: str | None = None


class SupportLine(_Forbid):
    """One technology that seqforge processes. The read layout stays in the entries it names."""

    technology: str
    entries: list[str] = Field(min_length=1)
    condition: str | None = None
    takes: list[Take] = Field(min_length=1)

    @property
    def takes_rna(self) -> bool:
        """Whether the line takes RNA at all, and not only DNA."""
        return any(take.rna_type != "na" for take in self.takes)


class SpeciesRow(_Forbid):
    """One species that seqforge processes, by the taxid that records name, and its assemblies."""

    name: str
    taxid: int
    assemblies: list[str] = Field(min_length=1)


class CombinedReference(_Forbid):
    """Species that one reference holds together, and the entries whose pipeline can use it."""

    species: list[str] = Field(min_length=2)
    entries: list[str] = Field(min_length=1)


class GeneralName(_Forbid):
    """A name that fits several lines, so that the reads pick one of them."""

    name: str
    spellings: list[str] = Field(default_factory=list)
    #: One entry stands for its whole line. None at all means every line that takes RNA.
    entries: list[str] = Field(default_factory=list)


class SupportList(_Forbid):
    """``support_list.yaml``."""

    lines: list[SupportLine]
    species: list[SpeciesRow]
    combined_references: list[CombinedReference]
    general_names: list[GeneralName]

    def kits(self) -> Iterator[tuple[SupportLine, str, list[str]]]:
        """Each kit or method that a line takes by name: the line, the name and all its spellings."""
        for line in self.lines:
            for take in line.takes:
                for name, spellings in take.names.items():
                    yield line, name, [name, *spellings]


class TechnologyRow(_Forbid):
    """One row of ``technology_names.yaml``: something seqforge does not take.

    The row has no field that could name a line or an entry of the support list, so a name that comes
    from it cannot let a library through.
    """

    name: str
    spellings: list[str] = Field(default_factory=list)
    pattern: _AnyCase | None = None
    #: A wording that holds one of these is not this row's.
    unless: list[str] = Field(default_factory=list)
    #: One library of this method holds several samples, told apart by a barcode inside a read.
    sample_pooled: bool = False

    @model_validator(mode="after")
    def _pooled_has_a_pattern(self) -> TechnologyRow:
        if self.sample_pooled and self.pattern is None:
            raise ValueError(f"{self.name!r}: a sample-pooled method needs a `pattern`")
        return self


_ROWS = TypeAdapter(list[TechnologyRow])


def _data(path: Path) -> Any:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.CSafeLoader)


@cache
def support_list() -> SupportList:
    """The shipped support list. Shared, so a caller must not change it."""
    return SupportList.model_validate(_data(SUPPORT_LIST))


@cache
def technology_names() -> tuple[TechnologyRow, ...]:
    """The shipped table of names. Shared, so a caller must not change a row."""
    return tuple(_ROWS.validate_python(_data(TECHNOLOGY_NAMES)))


def support_list_hash() -> str:
    """One sha256 over the content of both files, for a verdict to record what it rests on."""
    content = {
        "support_list": support_list().model_dump(mode="json"),
        "technology_names": [row.model_dump(mode="json") for row in technology_names()],
    }
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


@cache
def sample_pooled_methods() -> tuple[tuple[str, re.Pattern[str]], ...]:
    """Each sample-pooled method's name and the pattern that finds it in free text."""
    return tuple(
        (row.name, row.pattern)
        for row in technology_names()
        if row.sample_pooled and row.pattern is not None
    )


def names_assembly(taxid: int, assembly: str) -> bool:
    """Whether the support list names ``assembly`` for the species ``taxid``."""
    return any(row.taxid == taxid and assembly in row.assemblies for row in support_list().species)


# --- the lookup -----------------------------------------------------------------------------------

#: Characters that people type for an apostrophe or a prime, and for a hyphen.
_TYPED_ALIKE = str.maketrans(
    {**dict.fromkeys("′’‘`´ʹ", "'"), **dict.fromkeys("‐‑‒–—―−_", "-")}  # noqa: RUF001
)
#: `10x` written onto the next word, as in "10xGenomics" and "10x3'".
_GLUED_10X = re.compile(r"\b10x(?=[a-z0-9])")
#: The ways to write a prime: "3'", "3 prime", "3-prime" and "3prime".
_PRIME = re.compile(r"\b([35])(?:\s*'|[\s-]*prime\b)")
#: `seq` written onto the word before it, as in "RNAseq". After a digit it is part of a name, as in
#: "Smart-3SEQ".
_GLUED_SEQ = re.compile(r"(?<=[a-z])seq\b")
_WORD = re.compile(r"\b[35]'|[a-z0-9]+")


def _normal(wording: str) -> str:
    """``wording`` with one way to write case, spaces, hyphens and a prime."""
    text = " ".join(wording.lower().translate(_TYPED_ALIKE).split())
    return _PRIME.sub(r"\1' ", _GLUED_10X.sub("10x ", text))


def _words(text: str) -> list[str]:
    """The words of a normal text. Anything but a letter, a digit or a prime separates two words."""
    return _WORD.findall(_GLUED_SEQ.sub(" seq", text))


@cache
def _key(spelling: str) -> str:
    """A spelling without its separators: "SMART-Seq v4" and "SMARTSeq v4" share one."""
    return "".join(_words(_normal(spelling)))


def _holds(words: Sequence[str], key: str) -> bool:
    """Whether a run of whole words spells ``key``, or its plural. "Hashtag" does not hold "tag"."""
    for start in range(len(words)):
        run = ""
        for word in words[start:]:
            run += word
            if run in (key, f"{key}s"):
                return True
            if not key.startswith(run):
                break
    return False


#: The three places that a name comes from.
Place = Literal["technology_names", "support_list", "general_names"]


@dataclass(frozen=True)
class Technology:
    """The standard name of one wording, and the lines of the support list that it fits.

    No line means that seqforge does not take the technology. Several lines mean that the reads pick
    one of them.
    """

    name: str
    #: ``None`` when no place holds the wording.
    found_in: Place | None = None
    lines: tuple[SupportLine, ...] = ()


def lookup_technology(wording: str) -> Technology:
    """The technology that ``wording`` names. It reads a short wording and never free text.

    Three places, and the first hit wins. The table of names comes first, so that ``10x 5' V(D)J`` is
    V(D)J although it holds a spelling of a supported line. :func:`_stopped_by` hands back a bare
    name, so nothing in the table can add a line. A wording that no place holds keeps its words as
    its name and fits no line.
    """
    text = _normal(wording)
    words = _words(text)
    stopped = _stopped_by(text, words, technology_names())
    if stopped is not None:
        return Technology(stopped, "technology_names")
    return _listed(words) or _general(words) or Technology(wording)


def misread_technology(text: str) -> str | None:
    """The technology off the support list that ``text`` names, if the KB reads the name as an entry.

    "Smart-seq3xpress" holds "Smart-seq3", so :func:`~.match.resolve_chemistry` takes it for that
    entry, and a claim of it would let the library through. Only such names are searched, so ``text``
    can be a whole sentence. The full table cannot be searched there: "Flex" and "Parse" are words too.
    """
    normal = _normal(text)
    return _stopped_by(normal, _words(normal), _misread_rows())


@cache
def _misread_rows() -> tuple[TechnologyRow, ...]:
    """The rows whose own name, or a spelling of it, the KB reads as an entry."""
    return tuple(
        row
        for row in technology_names()
        if any(resolve_chemistry_id(wording) for wording in (row.name, *row.spellings))
    )


def _stopped_by(text: str, words: Sequence[str], rows: Sequence[TechnologyRow]) -> str | None:
    """The one of ``rows`` that ``text`` holds, by the longest spelling it holds."""
    hits: list[tuple[int, str]] = []
    for row in rows:
        if any(_holds(words, _key(word)) for word in row.unless):
            continue
        keys = [key for key in map(_key, (row.name, *row.spellings)) if _holds(words, key)]
        if row.pattern is not None and (match := row.pattern.search(text)) is not None:
            keys.append(_key(match.group()))
        hits.extend((len(key), row.name) for key in keys)
    return max(hits, key=lambda hit: hit[0])[1] if hits else None


def _entries_named(text: str) -> dict[str, str]:
    """The entries that ``text`` names best, each with the alias that it holds.

    A descriptive alias names nothing here. "Paired-end RNA-seq" is as true of a single-cell library,
    so it must not give one the bulk line.
    """
    return {
        entry: alias
        for entry, alias in most_specific_nodes(text).items()
        if alias not in load_spec(entry).identity.descriptive_aliases
    }


def _listed(words: Sequence[str]) -> Technology | None:
    """The one line that ``words`` name, by a chemistry of it or by a kit or method it takes."""
    text = " ".join(words)
    named = _entries_named(text)
    if not named:
        # Some aliases exist only with the prime spelled out, such as "single cell 3-prime v3".
        spelled_out = _entries_named(text.replace("'", "-prime"))
        named = {entry: alias for entry, alias in spelled_out.items() if "prime" in alias}
    lines = [line for line in support_list().lines if not named.keys().isdisjoint(line.entries)]
    kits = [
        (len(key), name, line)
        for line, name, spellings in support_list().kits()
        for key in map(_key, spellings)
        if _holds(words, key)
    ]
    kit = max(kits, key=lambda hit: hit[0], default=None)
    # A kit says more than the plain words of the line that takes it, such as "bulk RNA-seq".
    if len(lines) == 1 and (kit is None or kit[2] is not lines[0]):
        return Technology(lines[0].technology, "support_list", (lines[0],))
    return None if kit is None else Technology(kit[1], "support_list", (kit[2],))


def _general(words: Sequence[str]) -> Technology | None:
    """The general name with the fewest lines that ``words`` hold."""
    hits = [
        Technology(general.name, "general_names", _lines_of(general))
        for general in support_list().general_names
        if any(_holds(words, _key(spelling)) for spelling in (general.name, *general.spellings))
    ]
    return min(hits, key=lambda hit: len(hit.lines), default=None)


def _lines_of(general: GeneralName) -> tuple[SupportLine, ...]:
    return tuple(
        line
        for line in support_list().lines
        if (
            not set(general.entries).isdisjoint(line.entries) if general.entries else line.takes_rna
        )
    )


# --- the check of both files ----------------------------------------------------------------------


def support_problems() -> list[str]:
    """What is wrong with the two files as they stand on disk, one line each.

    An entry that has a pipeline and no line is a problem too. seqforge would compile such a library
    while the support list says that it is not processed.
    """
    try:
        listed = SupportList.model_validate(_data(SUPPORT_LIST))
    except (ValidationError, yaml.YAMLError) as exc:
        return [f"{SUPPORT_LIST.name}: {exc}"]
    try:
        rows = _ROWS.validate_python(_data(TECHNOLOGY_NAMES))
    except (ValidationError, yaml.YAMLError) as exc:
        return [f"{TECHNOLOGY_NAMES.name}: {exc}"]
    return [*_entry_problems(listed), *_species_problems(listed), *_home_problems(listed, rows)]


def _entry_problems(listed: SupportList) -> Iterator[str]:
    known = set(list_spec_ids())
    for where, entries in (
        *((f"the line {line.technology!r}", line.entries) for line in listed.lines),
        *((f"the reference of {ref.species}", ref.entries) for ref in listed.combined_references),
        *((f"the general name {name.name!r}", name.entries) for name in listed.general_names),
    ):
        for entry in entries:
            if entry not in known:
                yield f"{where} names the entry {entry!r}, which does not exist"
    on_lines = Counter(entry for line in listed.lines for entry in line.entries)
    for entry in runnable_spec_ids():
        if not on_lines[entry]:
            yield f"the entry {entry!r} has a pipeline, and no line of the support list names it"
    for entry, times in on_lines.items():
        if times > 1:
            yield f"the entry {entry!r} is on {times} lines, and it belongs on one"


def _species_problems(listed: SupportList) -> Iterator[str]:
    """A taxid or an assembly that is not the species'. The species check accepts each pair of them."""
    # Imported here, because `resolve` and most commands read the KB and never this check.
    from genome.assembly.metadata import assembly_metadata

    from ..io import taxonomy

    for row in listed.species:
        for assembly in row.assemblies:
            pinned = assembly_metadata(assembly)
            if pinned.species != row.name:
                of = f"lists for {pinned.species}" if pinned.species else "does not list"
                yield f"{row.name} names the assembly {assembly!r}, which liulab-genome {of}"
            elif row.taxid != pinned.ncbi_taxid:
                # The assembly can be a strain's, and then the name has to lead to the taxid.
                named = pinned.ncbi_taxid
                with contextlib.suppress(taxonomy.TaxonomyUnavailable):
                    named = taxonomy.resolve(row.name, offline=True)
                if row.taxid != named:
                    yield f"{row.name} has the taxid {row.taxid}, and {named} is right"


def _home_problems(listed: SupportList, rows: Sequence[TechnologyRow]) -> Iterator[str]:
    """Each spelling that two homes hold. An entry, a kit, a general name and a row are one home."""
    homes = [
        *((f"the entry {t!r}", curated_forms(t, spec)) for t, spec in load_all_specs().items()),
        *(
            (f"{name!r}, which {line.technology!r} takes", spellings)
            for line, name, spellings in listed.kits()
        ),
        *((f"the general name {g.name!r}", [g.name, *g.spellings]) for g in listed.general_names),
        *((f"the row {row.name!r}", [row.name, *row.spellings]) for row in rows),
    ]
    first: dict[str, int] = {}
    for number, (home, spellings) in enumerate(homes):
        for spelling in spellings:
            other = first.setdefault(_key(spelling), number)
            if other != number:
                yield f"the spelling {spelling!r} has two homes: {homes[other][0]} and {home}"
            for row in rows:
                if row.pattern is None or home == f"the row {row.name!r}":
                    continue
                if row.pattern.search(_normal(spelling)):
                    yield f"the spelling {spelling!r} of {home} matches the pattern of {row.name!r}"


# --- the tables of the support page ---------------------------------------------------------------

_RNA_IN_WORDS: dict[RnaType, str] = {
    "whole_cell": "cells",
    "nuclear": "nuclei",
    "ribosome_bound": "ribosome-bound mRNA",
    "cell_part": "mRNA from one part of the cell",
}


#: What closes a table on the page. ``<!-- table: NAME -->`` opens it.
END = "<!-- end of table -->"


def page_with_tables(page: str) -> str:
    """``docs/kb/index.md`` with each of its tables written again, and the text around them kept.

    Raises ``ValueError`` when a table has no place of its own on the page, or no end there.
    """
    for name, table in _tables().items():
        start = f"<!-- table: {name} -->"
        if page.count(start) != 1:
            raise ValueError(f"the page needs one place for the table {name!r}: {start}")
        before, rest = page.split(start)
        old, end, after = rest.partition(END)
        if not end or "<!-- table:" in old:
            raise ValueError(f"the table {name!r} has no end on the page: {END}")
        page = f"{before}{start}\n\n{table}\n\n{END}{after}"
    return page


def _tables() -> dict[str, str]:
    """The Markdown tables of the support page, by the name in the comment above each."""
    listed = support_list()
    runnable = set(runnable_spec_ids())
    return {
        "technologies": _table(
            ("Technology", "RNA it takes", "Its own condition", "Knowledge base entries"),
            (
                (
                    line.technology,
                    _rna_in_words(line),
                    line.condition or "",
                    ", ".join(f"`{entry}`" for entry in line.entries if entry in runnable),
                )
                for line in listed.lines
            ),
        ),
        "kinds of RNA": _table(
            ("Kind of RNA", "Kits and methods it covers by name", "What the metadata adds"),
            (
                (kind, ", ".join(take.names), take.metadata or "nothing")
                for line in listed.lines
                if len(_kinds(line)) > 1
                for kind, take in _kinds(line).items()
            ),
        ),
        "species": _table(
            ("Species", "Reference genomes"),
            ((f"*{row.name}*", ", ".join(row.assemblies)) for row in listed.species),
        ),
        "combined references": _table(
            ("Species in one library", "The entry that can use their reference"),
            (
                (
                    " with ".join(f"*{name}*" for name in reference.species),
                    ", ".join(f"`{entry}`" for entry in reference.entries),
                )
                for reference in listed.combined_references
            ),
        ),
    }


def _kinds(line: SupportLine) -> dict[str, Take]:
    return {take.kind: take for take in line.takes if take.kind is not None}


def _rna_in_words(line: SupportLine) -> str:
    kinds = _kinds(line)
    if not line.takes_rna:
        return f"none, it takes {' and '.join(kinds)}"
    if len(kinds) > 1:
        return f"the {len(kinds)} kinds in the next table"
    return " or ".join(_RNA_IN_WORDS[take.rna_type] for take in line.takes)


def _table(header: Sequence[str], rows: Iterable[Sequence[str]]) -> str:
    lines = [header, ["---"] * len(header), *rows]
    return "\n".join(
        "|" + "|".join(f" {cell} " if cell else " " for cell in line) + "|" for line in lines
    )
