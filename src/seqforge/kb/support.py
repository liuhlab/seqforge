"""What seqforge processes: technologies with the RNA each takes, and species with their genomes.

``support_list.yaml`` sits beside the specs. A line of it names a technology and points to its specs
by id, and the read layout stays in the spec.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from functools import cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import Field, ValidationError

from .loader import list_spec_ids, load_all_specs, runnable_spec_ids
from .match import curated_forms
from .schema import _Forbid

SUPPORT_LIST = Path(__file__).parent / "support_list.yaml"

#: The words of a reading's ``rna_type`` that a line may take. ``na`` is a library of DNA. The two
#: words left out, for tag libraries and for any other RNA, are never taken.
RnaType = Literal["whole_cell", "nuclear", "ribosome_bound", "cell_part", "na"]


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


def _data(path: Path) -> Any:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.CSafeLoader)


@cache
def support_list() -> SupportList:
    """The shipped support list. Shared, so a caller must not change it."""
    return SupportList.model_validate(_data(SUPPORT_LIST))


# --- one way to write a spelling ------------------------------------------------------------------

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


# --- the check ------------------------------------------------------------------------------------


def support_problems() -> list[str]:
    """What is wrong with the file as it stands on disk, one line each.

    An entry that has a pipeline and no line is a problem too. seqforge would compile such a library
    while the support list says that it is not processed.
    """
    try:
        listed = SupportList.model_validate(_data(SUPPORT_LIST))
    except (ValidationError, yaml.YAMLError) as exc:
        return [f"{SUPPORT_LIST.name}: {exc}"]
    return [*_entry_problems(listed), *_assembly_problems(listed), *_home_problems(listed)]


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


def _assembly_problems(listed: SupportList) -> Iterator[str]:
    # Imported here, because `resolve` and most commands read the KB and never this check.
    from genome.assembly.metadata import assembly_metadata

    # The species check accepts each pair that this file names, so a pair must be right.
    for row in listed.species:
        for assembly in row.assemblies:
            species = assembly_metadata(assembly).species
            if species != row.name:
                says = f"lists for {species}" if species else "does not list with a species"
                yield f"{row.name} names the assembly {assembly!r}, which liulab-genome {says}"


def _home_problems(listed: SupportList) -> Iterator[str]:
    """Each spelling that two homes hold. An entry, a kit and a general name are one home each."""
    homes = [
        *((f"the entry {t!r}", curated_forms(t, spec)) for t, spec in load_all_specs().items()),
        *(
            (f"{name!r}, which {line.technology!r} takes", [name, *spellings])
            for line in listed.lines
            for take in line.takes
            for name, spellings in take.names.items()
        ),
        *((f"the general name {g.name!r}", [g.name, *g.spellings]) for g in listed.general_names),
    ]
    first: dict[str, int] = {}
    for number, (home, spellings) in enumerate(homes):
        for spelling in spellings:
            other = first.setdefault(_key(spelling), number)
            if other != number:
                yield f"the spelling {spelling!r} has two homes: {homes[other][0]} and {home}"


# --- the tables of the support page ---------------------------------------------------------------

_RNA_IN_WORDS: dict[RnaType, str] = {
    "whole_cell": "cells",
    "nuclear": "nuclei",
    "ribosome_bound": "ribosome-bound mRNA",
    "cell_part": "mRNA from one part of the cell",
}


def support_tables() -> dict[str, str]:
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
