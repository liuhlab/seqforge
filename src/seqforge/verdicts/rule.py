"""The rule: the facts about one library in, its entry of the verdict file out.

``docs/how-it-works/refusal.md`` states the rule, and :func:`verdict_for` follows it. It calls no
model and opens no file of the study, so the same facts always give the same verdict. Which
technologies and species seqforge takes is in the support list alone, and nothing here names one.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Literal, Self

from pydantic import Field, model_validator

from ..kb.loader import list_spec_ids
from ..kb.support import SupportLine, Technology, lookup_technology, support_list
from ..study.claims import Strict
from ..study.labels import label_row
from .check import REASONS, Library, Reason

#: The reason that each word of the reading's ``sample_mark`` gives.
_MARK_REASONS = {
    "second_library": "mark_in_second_library",
    "cell_barcode": "mark_in_cell_barcode",
    "genotype": "mark_in_genotype",
    "sample_barcode": "technology_not_on_list",
}


class DecidingFacts(Strict):
    """What the rule needs to know about one library, in the names and words of a reading's labels.

    The facts are what the sources say, whether or not it is true. When the sources differ about the
    species or the technology, its field holds every version. When they contradict each other about
    another fact, that fact is ``unknown``. Each default means that no source mentions the point,
    and a special step that nobody mentions counts as not done.
    """

    #: Scientific names, as in the species table. Empty when no source names one.
    species: list[str]
    #: The sources' words for the technology. Empty when no source names one. An archive category
    #: that says nothing, such as OTHER, is left out.
    assay: list[str]
    #: A word of the reading's label, or ``na`` for a library of DNA.
    rna_type: str = "whole_cell"
    #: The sources' words for that RNA.
    rna: str | None = None
    #: Every other species in the library.
    other_species: list[str] | Literal["unknown"] = Field(default_factory=list)
    #: Words of the reading's label.
    sample_mark: list[str] | Literal["unknown"] = Field(default_factory=list)
    #: The GEO Sample that holds the tags. ``None`` when the study has no sample for them.
    tag_library: str | None = None
    parental_copies: Literal["na", "apart", "unknown"] = "na"
    #: The entries that fit the reads best, as in the verdict file. ``None`` when nobody looked.
    reads: dict[str, float] | None = None
    read_missing: Literal["read_not_deposited", "barcodes_only_in_bam"] | None = None
    #: Whether the reads show a pattern that no record explains.
    reads_unexplained: bool = False

    @model_validator(mode="after")
    def _words_are_known(self) -> Self:
        """A misspelled word would fit no line, and come out as a refusal instead of an error."""
        marks = [] if isinstance(self.sample_mark, str) else self.sample_mark
        for field, words, known in (
            ("rna_type", [self.rna_type], {*label_row("rna_type").words, "na", "unknown"}),
            ("sample_mark", marks, {*_MARK_REASONS}),
            # An entry that is on no line is no mistake: reads that fit only that one fit no line.
            ("reads", [*(self.reads or {})], {*list_spec_ids()}),
        ):
            if wrong := [word for word in words if word not in known]:
                raise ValueError(f"{field}: {wrong[0]!r} is not one of {', '.join(sorted(known))}")
        return self


def verdict_for(facts: DecidingFacts) -> Library:
    """The verdict on a library with these facts, with every reason that holds.

    The caller adds what only the sources can give: the quotes, ``p``, the text of each question and
    the BioSample accession.

    The reads only narrow what the records leave, so they never undo a refusal, and a library that
    is refused without them needs no download. ``process`` without ``reads`` is not the last word:
    the check of the verdict file rejects such an entry until someone has looked at them.
    """
    if facts.rna_type == "tags":
        return Library(verdict="refuse", reasons={"tags_only": Reason()}, reads=facts.reads)

    lines = support_list().lines
    named = _technologies(facts.assay)
    taking = [line for line in lines if _takes(line, facts.rna_type)]
    # Without a wording, the kind of RNA alone says which lines are left.
    said = [[line for line in one.lines if line in taking] for one in named] or [taking]
    agreed = [line for line in lines if all(line in some for some in said)]
    by_records = agreed or [line for line in lines if any(line in some for some in said)]
    # What the other reads fit says nothing once a read is missing.
    reads = None if facts.read_missing else facts.reads
    left = [line for line in by_records if _fits(line, reads)]

    not_on_list = Reason(technology=_name_not_on_list(facts, named, by_records))
    given: dict[str, Reason] = {}
    if not by_records or not any(_fits(line, reads) for line in lines):
        given["technology_not_on_list"] = not_on_list
    elif facts.read_missing:
        given[facts.read_missing] = Reason()
    elif (
        not named
        or not agreed
        or len(left) != 1
        or facts.rna_type == "unknown"
        or facts.reads_unexplained
    ):
        given["technology_unclear"] = Reason()

    entries = {entry for line in left for entry in line.entries if reads is None or entry in reads}
    given |= _species_reasons(facts, entries)
    given |= _sample_reasons(facts, not_on_list)
    if facts.parental_copies == "apart":
        given["parental_copies"] = Reason()
    elif facts.parental_copies == "unknown":
        given["parental_copies_unclear"] = Reason()

    # One refusal reason decides, so the questions are looked at only when there is none.
    verdict: Literal["refuse", "ask"]
    for verdict in ("refuse", "ask"):
        if reasons := {word: given[word] for word in REASONS[verdict] if word in given}:
            return Library(verdict=verdict, reasons=reasons, reads=facts.reads)
    return Library(verdict="process", reads=facts.reads)


def _takes(line: SupportLine, rna_type: str) -> bool:
    return rna_type == "unknown" or any(take.rna_type == rna_type for take in line.takes)


def _fits(line: SupportLine, reads: Collection[str] | None) -> bool:
    return reads is None or not set(line.entries).isdisjoint(reads)


def _technologies(wordings: list[str]) -> list[Technology]:
    """What each wording names. RNA-Seq counts only when no other wording is there.

    The archive files most libraries under that word, so it contradicts nothing.
    """
    found = [lookup_technology(wording) for wording in wordings]
    return [technology for technology in found if _tells_lines_apart(technology)] or found


def _tells_lines_apart(technology: Technology) -> bool:
    """Whether the name says more than RNA-Seq does, which fits every line that takes RNA."""
    return not all(line in technology.lines for line in support_list().lines if line.takes_rna)


def _name_not_on_list(
    facts: DecidingFacts, named: list[Technology], by_records: list[SupportLine]
) -> str:
    """The name of what the support list lacks, as a refusal gives it."""
    if off_list := [technology.name for technology in named if not technology.lines]:
        return off_list[0]
    # The words for the RNA name what is missing only when no line takes that RNA.
    if facts.rna and not by_records:
        return lookup_technology(facts.rna).name
    return next((one.name for one in named if _tells_lines_apart(one)), "unknown")


def _species_reasons(facts: DecidingFacts, entries: set[str]) -> dict[str, Reason]:
    """The reasons about the species of a library that can still be any of ``entries``."""
    given: dict[str, Reason] = {}
    names = set(facts.species)
    listed = {row.name for row in support_list().species}
    if names and names.isdisjoint(listed):
        given["species_not_on_list"] = Reason(species=facts.species[0])
    elif len(names) != 1 or facts.other_species == "unknown":
        given["species_unclear"] = Reason()
    others = set() if isinstance(facts.other_species, str) else set(facts.other_species)
    # `own` is what the library's own species can be. When no source names it, two others are still
    # two species. The reason needs both names, so one other alone gives only a question.
    own = names or others
    held = [version for one in own if len(version := {one, *others}) > 1]
    references = [
        set(reference.species)
        for reference in support_list().combined_references
        if not entries.isdisjoint(reference.entries)
    ]
    # A reference helps only when the own species is in the table too. When none of them is, that has
    # its own reason above, and here only the pair counts.
    own_listed = own & listed or own
    if held and not any(version in references and version & own_listed for version in held):
        given["two_species"] = Reason(species=sorted(names | others))
    return given


def _sample_reasons(facts: DecidingFacts, not_on_list: Reason) -> dict[str, Reason]:
    """The reasons about what tells the samples of the library apart."""
    if isinstance(facts.sample_mark, str):
        return {"samples_unclear": Reason()}
    named = {
        "mark_in_second_library": Reason(library=facts.tag_library),
        "technology_not_on_list": not_on_list,
    }
    words = [_MARK_REASONS[mark] for mark in facts.sample_mark]
    return {word: named.get(word, Reason()) for word in words}
