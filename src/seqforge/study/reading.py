"""The reading file of one study: what each sequenced sample is, with the words that say so.

One claim is one label of one sample, written as :mod:`.claims` has every study file write a claim,
with one more backing mark of the reading's own: ``na``, for a label that does not apply. A claim
under ``shared`` belongs to every sample whose own row does not write that label, and a row's claim
replaces the shared one whole. A **factor** names a label the study varied on purpose and the
levels it took; a sample's claim on that label names its level. A claim may also name the
passages that speak against it, under ``against``, when the sources disagree. A quote from another
sample's record neither backs a sample's claim nor speaks against it. A reading that writes an
ontology id names, once, the dated snapshot of the ontologies its ids came from.

:func:`check_reading` is the format check. It takes a file's content as loaded and returns what is
wrong with it, each problem naming its field; an empty list is a valid file. The check is
structural and reads the file alone: it never opens a record, so it does not look for a quote in
its source. :func:`read_reading` hands back the reading itself as well, for what is worked out of a
valid one.
"""

from __future__ import annotations

import datetime
import hashlib
import json
from collections.abc import Iterator, Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StrictBool, ValidationError

from ..liulab_data import needed
from .claims import (
    MARKS,
    Claim,
    Passage,
    Strict,
    claim_problems,
    covers,
    format_problems,
    passage_problems,
    validation_problems,
)
from .labels import LABELS, OWN, LabelRow, label_row

#: The one format the check accepts. A change to the file's shape raises it, and rewrites every file.
FORMAT = 3

#: A sample's claim has one more backing mark than a bounds claim: the label does not apply.
SAMPLE_MARKS = (*MARKS, "na")

#: What says a value. A claim that marks a gap carries none of them.
_VALUE_FIELDS = ("text", "term", "value", "unit", "level")


class ReadingClaim(Claim):
    """A claim of a reading. Beside its backing, it may name the passages that speak against it."""

    against: list[int] | None = None


class SampleClaim(ReadingClaim):
    """One label of one sample: what the source says, and how that is backed."""

    na: str | None = None
    text: str | None = None
    #: One ontology id, or one of the label's own words; a list only where the label table has one.
    term: str | list[str] | None = None
    #: One number, or the two ends of a range. Typed loosely so that the check says which in the
    #: format's own words: see :func:`_number_or_range`.
    value: Any = None
    unit: str | None = None
    level: str | None = None
    id: str | None = None
    #: The sample whose library holds the tags of this one. Written as ``None`` when the study has no
    #: sample for it, which is not the same as left out: see :func:`_library_problems`.
    library: str | None = None

    @property
    def terms(self) -> list[str]:
        """The claim's term as a list, whether it writes one, several or none."""
        return [self.term] if isinstance(self.term, str) else self.term or []

    @property
    def says(self) -> bool:
        """Whether the claim gives the label a value, and is not a marked gap."""
        return self.unknown is None and self.na is None


#: The one field of a sample's row that is no label: the BioSample accession its record links.
BIOSAMPLE_ACCESSION = "biosample_accession"
#: What a BioSample accession looks like: NCBI's, EBI's or DDBJ's.
BIOSAMPLE_ID = r"^SAM(N|EA|D)\d+$"


class SampleRow(BaseModel):
    """One sample's row: its claims, each under its label, and its BioSample accession.

    The accession is the one the sample's GEO record links, an id copied from that record and no
    claim. It is absent when the record links none.
    """

    model_config = ConfigDict(extra="allow", strict=True)
    __pydantic_extra__: dict[str, SampleClaim] = Field(init=False)

    biosample_accession: str | None = Field(default=None, pattern=BIOSAMPLE_ID)

    @property
    def claims(self) -> dict[str, SampleClaim]:
        """The row's claims by label."""
        return dict(self.__pydantic_extra__ or {})


class Factor(ReadingClaim):
    """A label the study varied on purpose, and the levels it took. A factor is a claim too."""

    levels: list[str] = Field(min_length=1)
    #: Required. ``None`` when the study compares the levels with each other and none is a reference.
    baseline: str | None
    ordered: StrictBool


class Models(Strict):
    """Who wrote the file: the model that read the study, and the one that gave probabilities."""

    reading: str | None
    probabilities: str | None


class OntologySnapshot(Strict):
    """Where a reading's ontology ids came from: a named source of the ontologies, and its date."""

    source: str
    date: datetime.date


class Reading(Strict):
    """A whole reading file."""

    format: Literal[3]
    study: str = Field(min_length=1)
    models: Models
    read: list[Literal["records", "abstract", "full_text"]] = Field(min_length=1)
    read_detail: str | None = None
    #: Required once any claim writes an ontology id: see :func:`_between_fields`.
    ontology_snapshot: OntologySnapshot | None = None
    passages: dict[PositiveInt, Passage]
    factors: dict[str, Factor]
    shared: dict[str, SampleClaim]
    samples: dict[str, SampleRow] = Field(min_length=1)

    def rows(self) -> dict[str, dict[str, SampleClaim]]:
        """Every sample's claims by label, once the shared claims are applied."""
        return {sample: {**self.shared, **own.claims} for sample, own in self.samples.items()}

    def content_hash(self) -> str:
        """The reading's identity: a sha256 over its content, so a change of layout changes nothing.

        A compile records it beside the labels it joined from the reading, and the report compares
        it with the reading on disk to tell a label that a newer reading has replaced.
        """
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()


def _number_or_range(value: object) -> bool:
    def number(one: object) -> bool:
        return isinstance(one, int | float) and not isinstance(one, bool)

    return number(value) or (
        isinstance(value, list) and len(value) == 2 and all(number(end) for end in value)
    )


def _either(names: Sequence[str]) -> str:
    """A choice as a sentence writes it: ``a, b or c``."""
    return " or ".join(part for part in (", ".join(names[:-1]), *names[-1:]) if part)


def _label_problems(
    where: str, label: str, claim: SampleClaim, factors: dict[str, Factor]
) -> Iterator[tuple[str, str]]:
    """What is wrong with one written claim that depends on the label it is written under."""
    rules = label_row(label)
    named = rules.id_alone
    if claim.value is not None and not _number_or_range(claim.value):
        yield f"{where}.value", "a value is a number, or a range as [low, high]"
    # The table says which of its labels take a number; a label of the study's own may take one.
    if claim.value is not None and rules is not OWN and not rules.number:
        numbered = ", ".join(r.name for r in LABELS if r.number)
        yield (
            f"{where}.value",
            f"{label} takes no number; a number is for {numbered} or a label of the study's own",
        )
    one_of = "one of " if len(rules.words) > 1 else ""
    its_word = f"a {label} term is {one_of}{_either(list(rules.words))}"
    if rules.words and any(term not in rules.words for term in claim.terms):
        yield f"{where}.term", its_word
    if isinstance(claim.term, list):
        if not rules.many_terms:
            listed = _either([r.name for r in LABELS if r.many_terms])
            yield f"{where}.term", f"{label} takes one term; a list is for {listed}"
        elif not claim.term:
            yield f"{where}.term", "an empty list names no term"
    if not claim.says:
        for name in _VALUE_FIELDS:
            if getattr(claim, name) is not None:
                yield f"{where}.{name}", f"an unknown or na claim gives no value, so no {name}"
    elif rules.needs_term:
        if claim.term is None:
            yield f"{where}.term", f"missing: {its_word}"
    elif not ((claim.text or "").strip() or claim.value is not None or (named and claim.id)):
        what = "text, value or id" if named else "text or value"
        yield where, f"a quoted or inferred claim says something: {what}"
    if rules.always_known and not claim.says:
        yield where, f"{label} is quoted or inferred, never unknown or na"
    if rules.id_names and not claim.id:
        yield f"{where}.id", f"missing: a {label} claim carries the id of {rules.id_names}"
    if claim.level is not None:
        if label not in factors:
            yield f"{where}.level", f"{label} is not a factor, so its claims name no level"
        elif claim.level not in factors[label].levels:
            yield f"{where}.level", f"{claim.level} is not a level of the factor {label}"


def _prefixes() -> Mapping[str, tuple[str, ...]]:
    """The id prefixes of each vocabulary's own terms, as liulab-data keeps them.

    Raises :class:`.liulab_data.LiulabDataMissing` without liulab-data: an id it cannot judge is
    no reason to call the file invalid, so the check cannot run.
    """
    with needed():
        from labdata.ontology.vocabularies import VOCABULARIES
    return {v.name: v.prefixes for v in VOCABULARIES}


def _term_problem(rules: LabelRow, term: str, taxid: str | None) -> str | None:
    """Why ``term`` is no id from the vocabulary of ``rules``' label for species ``taxid``.

    A species not known allows the label's vocabulary for any species. The ids code maps on its
    own, such as the one for healthy, are allowed beside the vocabulary.
    """
    if term in rules.ids.values():
        return None
    prefixes = _prefixes()
    named = (
        [rules.vocabulary_for(taxid)] if taxid else [rules.vocabulary, *rules.by_species.values()]
    )
    vocabularies = sorted({v for v in named if v is not None})
    if any(term.startswith(p) for v in vocabularies for p in prefixes.get(v, ())):
        return None
    label = rules.name or "a label of the study's own"
    if not vocabularies:
        return f"{label} takes no ontology id"
    return f"an id for {label} comes from {' or '.join(vocabularies)}"


def _vocabulary_problems(reading: Reading) -> Iterator[tuple[str, str]]:
    """A claim's term that is no id from its label's vocabulary for the species of its sample.

    A shared claim is checked against the species of each sample it stands for, and named once.
    """
    seen: set[str] = set()
    for sample, row in reading.rows().items():
        species = row.get("species")
        taxid = None
        if species is not None and isinstance(species.term, str) and ":" in species.term:
            taxid = species.term.partition(":")[2]
        for label, claim in row.items():
            rules = label_row(label)
            if claim.term is None or rules.words:
                continue
            own = label in reading.samples[sample].claims
            where = f"samples.{sample}.{label}.term" if own else f"shared.{label}.term"
            if where in seen:
                continue
            for term in claim.terms:
                if (why := _term_problem(rules, term, taxid)) is not None:
                    seen.add(where)
                    yield where, why
                    break


def _against_problems(
    where: str, claim: ReadingClaim, passages: Mapping[int, Passage]
) -> Iterator[tuple[str, str]]:
    """A passage named as speaking against a claim that the file does not hold."""
    for number in claim.against or []:
        if number not in passages:
            yield f"{where}.against", f"passage {number} does not exist"


def _coverage_problems(
    where: str, claim: SampleClaim, samples: Sequence[str], reading: Reading
) -> Iterator[tuple[str, str]]:
    """A claim that quotes no passage covering its sample, or lists one against it that does not.

    ``samples`` are the ones the claim stands for. A shared claim can stand for hundreds, so one
    problem names all that are left out. ``see`` may list any passage, so nothing is asked of it.
    """

    def left_out(passages: Sequence[Passage]) -> list[str]:
        """The samples that none of ``passages`` covers."""
        return [
            sample
            for sample in samples
            if not any(
                covers(passage, sample, reading.samples[sample].biosample_accession)
                for passage in passages
            )
        ]

    held = reading.passages
    quoted = [held[number] for number in claim.quoted or [] if number in held]
    if quoted and (out := left_out(quoted)):
        yield (
            f"{where}.quoted",
            f"no passage here covers {_either(out)}: "
            "each record is another sample's, or of no known form",
        )
    for number in claim.against or []:
        if number in held and (out := left_out([held[number]])):
            yield (
                f"{where}.against",
                f"passage {number} does not cover {_either(out)}: "
                "its record is another sample's, or of no known form",
            )


def _library_problems(
    where: str,
    claim: SampleClaim,
    samples: Sequence[str],
    rows: Mapping[str, Mapping[str, SampleClaim]],
) -> Iterator[tuple[str, str]]:
    """What is wrong with the library that a claim names as the one that holds its sample's tags.

    ``samples`` are the ones the claim stands for, and ``rows`` every sample's claims by label.
    """
    at, written = f"{where}.library", "library" in claim.model_fields_set
    if "second_library" not in claim.terms:
        if written:
            yield at, "only a second_library claim names the library that holds the tags"
    elif not written:
        yield (
            at,
            "missing: a second_library claim names the library that holds the tags, or null when "
            "the study has no sample for it",
        )
    elif claim.library is None:
        return
    elif claim.library not in rows:
        yield at, f"{claim.library} is not a sample of this reading"
    elif claim.library in samples:
        yield at, f"{claim.library} itself: the tags are in another library"
    elif (held := rows[claim.library].get("rna_type")) is None or "tags" not in held.terms:
        yield at, f"the rna_type of {claim.library} is not tags"


def _between_fields(reading: Reading) -> Iterator[tuple[str, str]]:
    """What no single field shows: a claim's mark, a pointer to nothing, a label a sample lacks."""
    by = reading.models.probabilities
    yield from passage_problems(reading.passages)
    snapshot = reading.ontology_snapshot
    if snapshot is not None and not snapshot.source.strip():
        yield "ontology_snapshot.source", "blank: the snapshot names where the ids came from"
    rows = reading.rows()
    for label in reading.factors:
        if not label_row(label).factor:
            yield f"factors.{label}", f"{label} is never a factor; it stays a label of each sample"
    for label, factor in reading.factors.items():
        where = f"factors.{label}"
        yield from claim_problems(where, factor, reading.passages, probabilities_by=by)
        yield from _against_problems(where, factor, reading.passages)
        if len(set(factor.levels)) != len(factor.levels):
            yield f"{where}.levels", "a level is named twice"
        if factor.baseline is not None and factor.baseline not in factor.levels:
            yield f"{where}.baseline", f"{factor.baseline} is not one of the factor's levels"
        if not any(label in row for row in rows.values()):
            yield where, "no sample has this label"
            continue
        carried = {row[label].level for row in rows.values() if label in row}
        for level in dict.fromkeys(factor.levels):
            if level not in carried:
                yield f"{where}.levels", f"no sample is at the level {level}"
    # Each written claim with the samples it stands for. A shared claim stands for those whose own row
    # does not write its label.
    written = [
        (
            f"shared.{label}",
            label,
            claim,
            [s for s, own in reading.samples.items() if label not in own.claims],
        )
        for label, claim in reading.shared.items()
    ]
    written += [
        (f"samples.{sample}.{label}", label, claim, [sample])
        for sample, own in reading.samples.items()
        for label, claim in own.claims.items()
    ]
    for where, label, claim, samples in written:
        yield from claim_problems(
            where, claim, reading.passages, marks=SAMPLE_MARKS, probabilities_by=by
        )
        yield from _against_problems(where, claim, reading.passages)
        yield from _coverage_problems(where, claim, samples, reading)
        yield from _library_problems(where, claim, samples, rows)
        yield from _label_problems(where, label, claim, reading.factors)
    # An id is only as good as the ontology it was read from, so a file that writes one says which.
    # A term from a label's own words is no id.
    yield from _vocabulary_problems(reading)
    ids = [where for where, label, claim, _ in written if claim.term and not label_row(label).words]
    if ids and snapshot is None:
        yield (
            "ontology_snapshot",
            f"missing: {ids[0]} writes an ontology id, so the file names the snapshot it came from",
        )
    # A row's claim replaces the shared one whole, its level too: a row that forgets the level
    # would leave its sample outside the factor without saying so.
    for sample, own in reading.samples.items():
        for label, claim in own.claims.items():
            default = reading.shared.get(label)
            names_level = label in reading.factors and default is not None and default.level
            if names_level and claim.says and claim.level is None:
                yield (
                    f"samples.{sample}.{label}.level",
                    "missing: the shared claim this one replaces names a level",
                )
    # A gap is written as unknown or na, so a label that is absent was forgotten.
    varied = [label for label in reading.factors if any(label in row for row in rows.values())]
    for sample, row in rows.items():
        for label in dict.fromkeys((*(r.name for r in LABELS), *varied)):
            if label not in row:
                yield (
                    f"samples.{sample}.{label}",
                    "missing: every sample has this label, in its own row or under shared",
                )


def read_reading(data: object) -> tuple[Reading | None, list[dict[str, str]]]:
    """One reading file's content as a reading, and what is wrong with it.

    The reading is ``None`` when the content is not one in this format at all. Use the reading only
    when the problems are empty.
    """
    if problems := format_problems(data, FORMAT):
        return None, problems
    try:
        reading = Reading.model_validate(data)
    except ValidationError as exc:
        return None, validation_problems(exc)
    return reading, [{"field": f, "reason": reason} for f, reason in _between_fields(reading)]


def check_reading(data: object) -> list[dict[str, str]]:
    """What is wrong with one reading file's content, each as ``{"field", "reason"}``; none if valid."""
    return read_reading(data)[1]
