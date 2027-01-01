"""The open lists a writing model drafts for a study reading: what it is told, and what it answers.

The writer reads a study's records and papers and lists, for every label, the distinct values the
sequenced samples take, each with a quote, the labels the study varied on purpose, each with its
levels, and the groups of libraries that share one piece of material or one individual donor.
Apart from example libraries of a technology and those shared groups, it never says which sample
has which value:
Jev, a model that answers closed questions with probabilities, picks that from these lists.
:data:`INSTRUCTIONS` is what the writer is told, plus the text of each assay guide that applies;
:func:`parse_lists` reads its answer, or says why the answer cannot be used.

An **assay guide** is a short text file in ``guides/`` beside this module, added for a study whose
records name one of its library strategies: :func:`guides_for` picks them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from importlib.resources import files
from typing import Any

from labllm import ReplyNotJson, reply_json
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .labels import LABELS, label_row

#: The guides by file, each with the library strategies that pick it, written as
#: :func:`_strategy` folds them.
GUIDES = {"pull-down.txt": ("chipseq", "chipexo", "cutrun", "cuttag")}

_QUOTE = """Q = {"source": "a GSE or GSM id, or each_sample, or pmid:<number>, or doi:<doi>",
     "field": "for a record: the field name exactly as written before the colon, such as
               Sample_characteristics_ch1; for a paper: title, abstract or the section heading
               shown in square brackets",
     "text": "words copied exactly from that one field, one unbroken passage of at most 40 words"}"""

#: The labels that a sample has a value of also when no text raises the point.
_DEFAULTED = [row for row in LABELS if row.default]


def _and(names: Iterable[str]) -> str:
    """Names as a sentence lists them, with "and" before the last."""
    *most, last = names
    return f"{', '.join(most)} and {last}"


INSTRUCTIONS = (
    """You read the GEO records of one study, and its paper, and write the open lists that a later
step uses to describe every sequenced sample. Apart from an example library of each technology and
groups of libraries that share a material or a donor, you do not say which sample has which value:
a later step decides that from your lists. Write only what the text supports.

Every sequenced sample gets these labels:
"""
    + "\n".join(f"- {r.name}: {r.explained}" for r in LABELS if r.written_by == "writer")
    + """

Points of meaning:
- control_type is only for background-control libraries, such as input or IgG. An untreated or
  wild-type group that the study compares the others with is a baseline, not a control.
- duration is the length of the treatment itself. Any other time, such as from the end of a
  treatment to the harvest, is a label of the study's own: put it under extra_labels.
- In a study that treats some samples, an untreated or vehicle sample's treatment is its text,
  such as "untreated" or "vehicle (PBS)". The gap na is for a study with no treatment.
- dose and duration give a value and a unit when one number applies. When none does, such as
  "overnight" or "per side", give the text alone.
- disease is "healthy" for a sample with no disease and no disease model.
- assay speaks of one library alone. The expression library of a V(D)J experiment goes by its own
  chemistry, such as "10x 5' v2", also when the kit is called V(D)J, and the input library of a
  RIP-seq experiment is "RNA-Seq". An assay of a special kind of RNA, such as TRAP-seq, Ribo-seq or
  small RNA-seq, goes by its own name, also when the record names the kit that made the library. A
  single-cell or single-nucleus library goes by its platform or kit, such as "10x 3' v3". When each
  file holds one cell, the text says so, such as "Smart-seq2, one cell per file". The text names the
  technology also when a protocol gives only its version, so it is "10x 3' v3.1 with dual indexes"
  and not "v3.1 with dual indexes". Its quote is the words that name it, and "samples" is one
  library of each kind made with it, such as an expression library and its tag library. A library of
  tags has the technology of its run, so CMO, HTO and ADT are no assay.
"""
    + f"- {_and(row.name for row in _DEFAULTED)} have a default, which a later step writes:\n"
    + f"  {_and(f'{row.name} is {row.default}' for row in _DEFAULTED)}.\n"
    + """  List only the values that the text names beside the default. When the text raises the point and
  leaves it open for some samples, give the gap "unknown", with what is open as its reason. When it
  never raises the point, the gap is null.
- rna_type is "other" also for a library whose reads mark a position on the RNA, such as CLIP or
  CAGE. Its text names the RNA. The input library of a RIP-seq or m6A experiment is ordinary RNA.
- sample_mark is only for a library that holds several samples. Its quote says that they were pooled,
  and not only what a tag is called. The index that split a sequencing run into files is no mark, also
  when a record calls it a barcode. When the files were split by sample, the gap is "na" with that as
  the reason. When a record names a kit for tagging samples, no other library holds the tags, and
  nothing says whether the files were split, the gap is "unknown". When a library has two marks,
  "word" is a list of both.
- other_species counts the cells or the RNA of another animal, plant or yeast: from a graft, a
  co-culture, a mixture or a spike-in, also when the study left its reads out after sequencing. It
  counts a virus, a bacterium or a parasite only when the study counts its genes too. It leaves out
  synthetic spike-ins such as ERCC, a cross of two species, a species whose cells were sorted out before
  sequencing, and one that only gave a gene that the samples carry, such as human APP in a mouse.
  "search" is its NCBI Taxonomy id, such as "9606".
- parental_copies is apart only when the study counts the two parental copies of each gene apart, as
  for allele-specific expression. For a cross with a wild-derived strain, when nothing shows what the
  study needs, its gap is "unknown".

Answer with ONE JSON object:
{
 "factors": [  // the labels the study varied ON PURPOSE to compare, such as treatment or age
   {"label": "one of the labels above, or a short snake_case name of the study's own",
    "levels": [{"name": "a short unique name", "text": "the source's own words for this level",
                "value": number or [low, high] or null, "unit": "one word or null",
                "search": "a short name to look the text up in an ontology, or null",
                "word": "as for a label below", "quote": Q or null}],
    "baseline": "the level name the study compares the others with, or null",
    "ordered": true or false, "quote": Q or null, "against": [Q], "how": "at most 15 words"}],
 "labels": {   // EVERY label above, as a key
   "<label>": {"values": [{"text": "the source's own words", "value": number or [low, high] or null,
                           "unit": "one word or null", "search": "a short name, or null",
                           "word": "for """
    + _and(row.name for row in LABELS if row.needs_term)
    + """: the word that the
                                    label's line above gives for it; null for any other label",
                           "samples": ["GSM..."] for assay, one of each kind; null for any other label,
                           "quote": Q or null, "against": [Q], "how": "at most 15 words"}],
               "gap": null or {"kind": "na" or "unknown", "why": "at most 15 words"}}},
 "extra_labels": { "<snake_case name>": same shape as a label },  // labels of the study's own
 "materials": [{"samples": ["GSM...", "GSM..."], "quote": Q or [Q] or null, "how": "at most 15 words"}],
 "donors": [{"samples": ["GSM...", "GSM..."], "quote": Q or [Q] or null, "how": "at most 15 words"}]
}
"""
    + _QUOTE
    + """

Rules:
- A label the study varied is a factor. For that label leave "values" empty: the levels say it.
- List every distinct value a label takes among the sequenced samples. A label with one value for
  every sample has one entry. A label with no value has empty values and a gap: "na" when it does
  not apply, such as the cell line of tissue taken from an animal, "unknown" when it applies but
  nothing read says it. The labels with a default take a gap only as said above.
- "search" is a short name of the value, for an ontology search only: "hippocampus" for "Rat
  hippocampus", "Alzheimer's disease" for "Alzheimer's disease (5XFAD)". Give it for assay,
  tissue, cell_type, cell_line, disease, treatment and development_stage. For a treatment of
  several compounds, give a list of names, one per compound. For other_species it is the NCBI
  Taxonomy id and no name, or a list of ids for several species.
- Copy every quote exactly: never join pieces, never fix spelling, never add words. Prefer the
  words of a GEO record over the paper when both say it. each_sample means every sample record
  holds the words in that field.
- "against" lists the passages that say otherwise, when the sources disagree, such as an age the
  paper gives differently from the records. A passage that is merely not used is not against.
- "materials" lists each group of two or more sequenced libraries made from the same piece of
  material: one preparation of cells, nuclei, chromatin or extract. Examples are the gene
  expression and ATAC libraries of one 10x Multiome run, an expression library and its library of
  tags (such as CMO, HTO, ADT or guides) or receptors from the same cells or lane, and a
  pull-down library and its control from the same chromatin. Two separate preparations are two
  materials, also from the same donor and site. For example, CITE-seq takes whole cells and
  Multiome takes nuclei, so a CITE-seq library and a Multiome pair from the same person and site
  are probably two materials unless the text says they shared one preparation. Two tissues of one
  individual are two materials too. Leave "materials" empty when no two libraries share a
  material.
- "donors" lists each group of two or more sequenced libraries whose material came from the same
  individual person or animal, such as two tissues, sites, time points or assays of one person or
  mouse, including libraries that also share a material. Never group libraries of a cell line or
  culture, or libraries that pool several individuals. Never group libraries only because their
  records share a study or run number, a group or batch prefix, a strain or genotype, or a
  replicate number across separate conditions or independent cohorts: "WT-1" in two housing
  conditions is two mice, and "Whole brain, 6m, rep 1" in a second independent cohort is not the
  mouse of the first cohort, whereas an Illumina library and an ONT library that the paper says
  came from the same cohort's mice can share a donor by replicate number. When some libraries
  share an individual and nothing shows which ones, leave them out of "donors".
- Give each group in "materials" and "donors" a quote, a reason in "how", or both. Quote a sample
  record when the record itself names the shared preparation or individual, such as a donor or
  animal id in an attribute, title or description, or a Multiome sample or lane name that those
  records share in one field (or a list of quotes when the records spell or place it
  differently). When you worked the group out by combining the Series or paper with sample labels
  or replicate numbers, quote the Series or paper passage (or null) and say how in "how".
- Only sequenced samples count. GEO supplementary files are not available: a value found only
  there is unknown.
"""
)

#: The note sent with the one retry, after an answer that could not be used.
RETRY = (
    "\n\nYour previous answer could not be used: {reason}. Answer again: one JSON object in "
    "the shape the instructions give."
)


def _strategy(name: str) -> str:
    """A library strategy folded for matching: ``ChIP-Seq`` and ``CUT&Tag`` as ``chipseq``, ``cuttag``."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def guides_for(strategies: Iterable[str]) -> list[str]:
    """The guides a study's library strategies pick, by file name."""
    folded = {_strategy(s) for s in strategies}
    return [name for name, picked_by in GUIDES.items() if folded & set(picked_by)]


def guide_text(name: str) -> str:
    """One guide's text."""
    return files("seqforge.study").joinpath("guides", name).read_text(encoding="utf-8")


def instructions(guides: Iterable[str]) -> str:
    """What the writer is told: the general instructions, then each guide's text."""
    notes = [guide_text(name) for name in guides]
    return INSTRUCTIONS + "".join(f"\nNotes for this study's assay:\n{n}" for n in notes)


class _Loose(BaseModel):
    """A part of the writer's answer: unknown keys are dropped, and plain types coerced.

    A level named ``3`` is the text ``"3"``: a name or a text written as a number is not broken.
    """

    model_config = ConfigDict(extra="ignore", coerce_numbers_to_str=True)


class Quote(_Loose):
    """A quote as the writer cites it: where, and the words."""

    source: str
    field: str = ""
    text: str


def _as_list(items: object) -> list[Any]:
    """One item, several or none, as a list."""
    return [] if items is None else items if isinstance(items, list) else [items]


class Value(_Loose):
    """One value a label takes, or one level of a factor."""

    name: str | None = None
    text: str = ""
    value: float | list[float] | None = None
    unit: str | None = None
    search: str | list[str] | None = None
    #: The label's own words for it, on a label whose claim always has one.
    word: list[str] = Field(default_factory=list)
    #: For a technology, one library of each kind made with it.
    samples: list[str] = Field(default_factory=list)
    quote: Quote | None = None
    against: list[Quote] = Field(default_factory=list)
    how: str = ""

    @field_validator("word", mode="before")
    @classmethod
    def _words(cls, word: object) -> object:
        """One word, several or none, as a list of words written as the format writes them."""
        return [w.strip().lower() if isinstance(w, str) else w for w in _as_list(word)]

    @field_validator("samples", mode="before")
    @classmethod
    def _several(cls, samples: object) -> object:
        return _as_list(samples)

    @field_validator("value")
    @classmethod
    def _range(cls, value: float | list[float] | None) -> float | list[float] | None:
        if isinstance(value, list) and len(value) != 2:
            raise ValueError("a range is [low, high]")
        return value


class Gap(_Loose):
    """Why a label has no value."""

    kind: str
    why: str = ""


class Label(_Loose):
    """The values one label takes, or why it has none."""

    values: list[Value] = Field(default_factory=list)
    gap: Gap | None = None


class FactorList(_Loose):
    """A label the writer says the study varied on purpose, with its levels."""

    label: str
    levels: list[Value] = Field(min_length=1)
    baseline: str | None = None
    ordered: bool | None = None
    quote: Quote | None = None
    against: list[Quote] = Field(default_factory=list)
    how: str = ""


class Group(_Loose):
    """Libraries that share one piece of material or one individual donor, and what shows it."""

    samples: list[str] = Field(default_factory=list)
    quote: list[Quote] = Field(default_factory=list)
    how: str = ""

    @field_validator("samples", "quote", mode="before")
    @classmethod
    def _several(cls, items: object) -> object:
        return _as_list(items)


class Lists(_Loose):
    """The writer's whole answer."""

    factors: list[FactorList] = Field(default_factory=list)
    labels: dict[str, Label]
    extra_labels: dict[str, Label] = Field(default_factory=dict)
    materials: list[Group] = Field(default_factory=list)
    donors: list[Group] = Field(default_factory=list)


def snake(name: str) -> str:
    """A label name as the reading writes one: lower case, words joined by ``_``."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def parse_lists(text: str) -> tuple[Lists | None, str | None]:
    """The writer's answer as lists, or ``None`` and why it cannot be used.

    The writer answers in text, with no schema, so its JSON is read by liulab-llms's one rule for
    such a reply: the whole text, or the one fenced block it holds. An answer is broken when that
    rule reads no JSON object, when the object does not have the shape the instructions give, when
    it names one level of a factor twice, or when a value lacks the word that its label asks for.
    """
    try:
        data = reply_json(text)
    except ReplyNotJson as exc:
        return None, f"not JSON: {exc}"
    if not isinstance(data, dict):
        return None, "not a JSON object"
    try:
        lists = Lists.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        return None, f"not in the shape asked for, at {where}: {first['msg']}"
    for factor in lists.factors:
        names = [str(level.name or level.text) for level in factor.levels]
        if len(set(names)) != len(names):
            return None, f"factor {factor.label} names a level twice"
        if why := _word_problem(factor.label, factor.levels):
            return None, why
    for name, label in lists.labels.items():
        if why := _word_problem(name, label.values):
            return None, why
    return lists, None


def _word_problem(name: str, values: Iterable[Value]) -> str | None:
    """Why the values listed for the label ``name`` cannot be used, when one lacks the label's word."""
    rules = label_row(snake(name))
    if not rules.needs_term:
        return None
    for value in values:
        # A value that only says that the label does not apply is no broken answer.
        if not value.word or any(w not in (*rules.words, "na") for w in value.word):
            said = " and ".join(value.word) or "missing"
            return (
                f'{name} {value.text!r}: its "word" is {said}, not one of {", ".join(rules.words)}'
            )
        if len(value.word) > 1 and not rules.many_terms:
            return f'{name} {value.text!r}: its "word" is one word, not {len(value.word)}'
    return None
