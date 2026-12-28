"""The verdict file of one dataset: process, ask or refuse for each library, with what backs it.

A refusal and a question carry **reasons**, each a fixed word from a closed list. A refusal quotes
a passage for each of its reasons, and so can be given before the reads are fetched. A library to
process needs both, a passage and reads that fit a knowledge base entry. A question needs only its
text, since nothing can be quoted for a fact that no source names. Each quoted passage list has at
least one passage that covers the library.

:func:`check_verdicts` is the format check. It takes a file's content as loaded and returns what is
wrong with it, each problem naming its field; an empty list is a valid file. It reads the file
alone: it opens no record, so it does not look for a quote in its source, and it does not judge
whether a verdict is right.
"""

from __future__ import annotations

import datetime
from collections.abc import Iterator
from typing import Annotated, Any, Literal

from pydantic import BeforeValidator, Field, PositiveInt, ValidationError

from ..models.blocker import BlockerCode
from ..study.claims import (
    SOURCES,
    Passage,
    Strict,
    covers,
    format_problems,
    passage_problems,
    validation_problems,
)
from ..study.reading import BIOSAMPLE_ID

#: The one format the check accepts. A change to the file's shape raises it, and rewrites every file.
FORMAT = 1

#: Every reason a verdict can carry, by the verdict that carries it and in the order of the rule
#: page's tables, each with the one field it has beside its backing.
REASONS: dict[str, dict[str, str | None]] = {
    "refuse": {
        "technology_not_on_list": "technology",
        "species_not_on_list": "species",
        "two_species": "species",
        "mark_in_second_library": "library",
        "mark_in_cell_barcode": None,
        "mark_in_genotype": None,
        "tags_only": None,
        "parental_copies": None,
        "read_not_deposited": None,
        "barcodes_only_in_bam": None,
    },
    "ask": {
        "technology_unclear": "question",
        "species_unclear": "question",
        "samples_unclear": "question",
        "parental_copies_unclear": "question",
    },
}

#: The fields that only some reasons have.
_OWN_FIELDS = ("technology", "species", "library", "question")

_Named = Annotated[str, Field(min_length=1)]
_Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
_Share = Annotated[float, Field(ge=0, le=1)]
_BioSample = Annotated[str, Field(pattern=BIOSAMPLE_ID)]


def _day(value: object) -> object:
    """A date in quotes as the date it writes, so that a day reads the same with quotes or without."""
    return datetime.date.fromisoformat(value) if isinstance(value, str) else value


class VerdictPassage(Passage):
    """A passage as a study file has it, or what a person said, with who said it and on which day."""

    person: str | None = None
    date: Annotated[datetime.date | None, BeforeValidator(_day)] = None


class Backing(Strict):
    """What backs a verdict or a reason in the sources."""

    quoted: list[int] | None = None
    #: The lowest probability among the claims of the reading that it rests on.
    p: _Share | None = None


class Reason(Backing):
    """Why a library is refused or asked about. :data:`REASONS` says which field each word has."""

    technology: str | None = None
    #: One name, or a list with the name of each. Typed loosely, so that the check says which it wants.
    species: Any = None
    #: Written as ``None`` when the study has no sample for the library that holds the tags.
    library: str | None = None
    question: str | None = None


class Library(Backing):
    """One library's verdict. ``quoted`` and ``p`` are here for ``process``, else under a reason."""

    biosample_accession: _BioSample | None = None
    verdict: Literal["process", "ask", "refuse"]
    reasons: dict[str, Reason] | None = None
    #: The knowledge base entries that fit the reads best, by score. Empty when none fits, and
    #: absent when nothing looked at the reads.
    reads: dict[_Named, _Share] | None = None


class NoVerdict(Strict):
    """A library that a local file, a setting or the run itself kept from having a verdict."""

    biosample_accession: _BioSample | None = None
    #: Absent when the run stopped without a code, as it does when an archive gives no records. Not
    #: strict, or only the enum's own members would pass and never the code a file writes.
    blocker: Annotated[BlockerCode | None, Field(strict=False)] = None
    #: The steps of ``seqforge run`` that can stop it, by the names its summary has for them.
    step: Literal["records", "harvest", "manifest", "processing", "compose"]


class LibraryVerdicts(Strict):
    """A whole verdict file."""

    format: Literal[1]
    #: The study and its reading, both absent for a dataset without a reading.
    study: _Named | None = None
    reading_hash: _Sha256 | None = None
    support_list_hash: _Sha256
    kb_version: _Named
    resolve_version: _Named
    seqforge_version: _Named
    passages: dict[PositiveInt, VerdictPassage]
    libraries: dict[_Named, Library]
    no_verdict: dict[_Named, NoVerdict] = Field(default_factory=dict)


def _blank(value: object) -> bool:
    return not (isinstance(value, str) and value.strip())


def _backing_problems(
    where: str, backing: Backing, name: str, file: LibraryVerdicts, *, needs_quote: bool
) -> Iterator[tuple[str, str]]:
    """What is wrong with the passages and the ``p`` of the library ``name``, written at ``where``."""
    biosample = file.libraries[name].biosample_accession
    if backing.quoted is None and needs_quote:
        yield f"{where}.quoted", "missing: a refusal and a library to process quote a passage"
    if backing.quoted == []:
        yield f"{where}.quoted", "quoted lists at least one passage"
    there = []
    for number in backing.quoted or []:
        if number in file.passages:
            there.append(file.passages[number])
        else:
            yield f"{where}.quoted", f"passage {number} does not exist"
    if there and not any(covers(passage, name, biosample) for passage in there):
        yield (
            f"{where}.quoted",
            f"no passage here covers {name}: each record is another sample's, or of no known form",
        )
    if backing.p is not None and file.reading_hash is None:
        yield f"{where}.p", "a p is copied from a reading, and this file names no reading"


def _own_field_problems(
    where: str, word: str, own: str | None, reason: Reason
) -> Iterator[tuple[str, str]]:
    """What is wrong with the field ``own`` of the reason ``word``; a field of another reason too."""
    for name in _OWN_FIELDS:
        if name != own and name in reason.model_fields_set:
            yield f"{where}.{name}", f"not a field of {word}"
    if own is None:
        return
    value = getattr(reason, own)
    if own not in reason.model_fields_set:
        yield f"{where}.{own}", f"missing: {word} has this field"
    elif word == "two_species":
        if not isinstance(value, list) or any(map(_blank, value)) or len(set(value)) < 2:
            yield f"{where}.{own}", "a list with the name of each species, at least two"
    elif _blank(value) and not (own == "library" and value is None):
        yield f"{where}.{own}", f"{word} has one text here, and it is not blank"


def _reason_problems(
    where: str, word: str, reason: Reason, name: str, file: LibraryVerdicts
) -> Iterator[tuple[str, str]]:
    """What is wrong with one reason of the library ``name``, apart from its passages."""
    library = file.libraries[name]
    words = REASONS[library.verdict]
    if word not in words:
        yield where, f"not a reason to {library.verdict}, which is one of {', '.join(words)}"
        return
    yield from _own_field_problems(where, word, words[word], reason)
    if words[word] == "library" and reason.library is not None:
        tags = file.libraries.get(reason.library)
        if reason.library == name:
            yield f"{where}.library", "the library itself: the tags are in another one"
        elif tags is not None and "tags_only" not in (tags.reasons or {}):
            yield f"{where}.library", f"{reason.library} is listed without the reason tags_only"


def _library_problems(name: str, file: LibraryVerdicts) -> Iterator[tuple[str, str]]:
    """What is wrong with one library's verdict: the parts it needs, and the ones it cannot have."""
    where, library = f"libraries.{name}", file.libraries[name]
    if library.verdict == "process":
        if library.reasons is not None:
            yield f"{where}.reasons", "a library to process carries no reason"
        if not library.reads:
            yield f"{where}.reads", "a library to process has reads that fit an entry"
        yield from _backing_problems(where, library, name, file, needs_quote=True)
        return
    for field in Backing.model_fields:
        if getattr(library, field) is not None:
            yield f"{where}.{field}", f"written under a reason, for a library to {library.verdict}"
    if not library.reasons:
        yield f"{where}.reasons", f"a library to {library.verdict} carries at least one reason"
    for word, reason in (library.reasons or {}).items():
        at = f"{where}.reasons.{word}"
        yield from _reason_problems(at, word, reason, name, file)
        # Reads that fit no line of the support list are enough for this one reason.
        by_reads = word == "technology_not_on_list" and library.reads is not None
        needs_quote = library.verdict == "refuse" and not by_reads
        yield from _backing_problems(at, reason, name, file, needs_quote=needs_quote)


def _between_fields(file: LibraryVerdicts) -> Iterator[tuple[str, str]]:
    """What no single field shows: a verdict without its backing, a library listed twice or never."""
    for one, other in (("study", "reading_hash"), ("reading_hash", "study")):
        if getattr(file, one) is None and getattr(file, other) is not None:
            yield one, f"missing: a file has study and reading_hash together, and here is {other}"
    yield from passage_problems(
        file.passages, sources={**SOURCES, "a person and the date": ("person", "date")}
    )
    if not file.libraries and not file.no_verdict:
        yield "libraries", "the file lists no library"
    for name in file.libraries:
        yield from _library_problems(name, file)
    for name in file.no_verdict:
        if name in file.libraries:
            yield f"no_verdict.{name}", "it has a verdict above, and a library is listed once"


def check_verdicts(data: object) -> list[dict[str, str]]:
    """What is wrong with one verdict file's content, each as ``{"field", "reason"}``; none if valid."""
    if problems := format_problems(data, FORMAT):
        return problems
    try:
        file = LibraryVerdicts.model_validate(data)
    except ValidationError as exc:
        return validation_problems(exc)
    return [{"field": field, "reason": reason} for field, reason in _between_fields(file)]
