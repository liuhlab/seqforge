"""The reading job's kind: a writer lists a study's values, Jev picks each sample's, and code writes the reading.

The kind table lists this module as ``study-reading``, so ``seqforge pass start study-reading`` runs
its kind on the run engine. One unit is one study, keyed by the GEO Series it was picked by, and
read from its bounds file in the folder of study folders the pass names: the records of the Series
it keeps, their sequenced samples, and its papers, each in full where the paper store holds the
full text and by its abstract otherwise.

The chain, for one study:

1. **The writer** (DeepSeek Flash, thinking on) reads the records and the papers and writes the
   open lists: the labels the study varied on purpose with their levels and baseline, every value
   each label takes, each with a quote, a short search name per value, and the groups of libraries
   that share one piece of material or one individual donor. A study whose records name a
   pull-down library strategy also gets that assay's guide. An answer that cannot be used is asked
   for once more.
2. **Jev**, a model that answers closed questions with probabilities, answers every closed
   question, each asked as :mod:`.closed` asks one: whether each listed factor was varied on
   purpose (asked plain and negated), its baseline (the options in order and reversed), whether
   its levels are ordered, what a label with no listed value is, and where the libraries' material
   came from. Then, for each sample, its level on each factor, asked twice, the options in order
   and reversed, and its value on each label, asked once with the first asking. A label with a
   default is asked of every sample, with each of its words as an answer, listed or not, so a
   point that the writer overlooked can still be found. Each species that a
   record or the writer names beside a library's own is a question too. A question Jev leaves
   unanswered makes its claim ``unknown``, with no probability.
3. **Code** finds every quote in its record or paper; Jev judges whether each found passage backs
   its claim, or speaks against it, and checks each listed group of libraries that share a
   material or a donor.
4. **liulab-data's ontology search** gives candidates for each value's search name, and Jev picks
   one or none. Code maps the species from the record's taxonomy id and ``healthy`` to its PATO
   id, each named through the same store, so every id in the file comes from a snapshot it names.
5. **Jev** picks, for each claim whose quotes are all from other samples' records, the line of the
   sample's own record that says so, and code quotes that line. When no line does, the claim is
   ``unknown``; only a default stands, as inferred. Then Jev names the tag library of each library
   whose samples are marked in a second one.
6. **Code** writes the reading, drops a factor level no sample is at, and runs the format check.

A unit ends **refused** when the writer's answer cannot be used after one retry or the reading
fails the format check, **unsettled** when Jev's two askings do not agree on whether a factor was
varied on purpose, on its baseline or on any sample's level (an asking left unanswered never
agrees), and **settled** otherwise.
:func:`write_readings` writes each answer as a reading file.
"""

from __future__ import annotations

import datetime
import hashlib
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, TypeGuard

from labllm import Held, Inputs, Model, Outcome, Role, TaskReader, Unit, UnitKind

from ..passes.kinds import Built, Kind, name_of
from ..store_session import Ontology as Ontology
from ..store_session import StoreSession
from . import sources as src
from .bounds import SERIES, is_paper_id
from .claims import Passage, covers
from .closed import (
    ASKINGS_SCHEMA,
    JEV,
    YES,
    YES_ABOVE,
    Answer,
    Asking,
    Askings,
    Choice,
    Option,
    YesNo,
    ask,
    disagreeing,
)
from .folder import bounds_in, file_text, model_name, picked_studies, text_problems, write_files
from .labels import LABELS, LabelRow, label_row, vocabulary
from .lists import (
    RETRY,
    FactorList,
    Gap,
    Group,
    Label,
    Lists,
    Value,
    guide_text,
    guides_for,
    instructions,
    parse_lists,
    snake,
)
from .reading import BIOSAMPLE_ACCESSION, FORMAT, check_reading

if TYPE_CHECKING:
    from labpaper import PaperReader

    from ..store_session import OntologyCandidate as Candidate
    from ..store_session import OntologyTerm as Term

KIND_NAME = name_of(__name__)
#: Raise it when an instruction, a question, a guide, the answer's shape or a rule of writing the
#: reading changes.
KIND_VERSION = "2027.1.0"
#: The roles, and the models that fill them unless a pass names others: the writer, and
#: :data:`.closed.JEV`.
WRITER_ROLE, JEV_ROLE = "writer", "jev"
WRITER = Model("deepseek", "deepseek-flash", thinking=True, max_output_tokens=40000)
#: A searched term is written only when Jev's pick of it has at least this probability.
TERM_AT = 0.8
#: The most values of one label Jev chooses among. A study whose writer lists more for one label
#: is refused, naming the label: a value cut from the options would be a quiet loss, and asking in
#: batches would give picks whose probabilities do not compare.
MOST_VALUES = 25
#: The Jev requests one study sends at once.
AT_ONCE = 4
#: The most libraries named as examples of one listed technology.
MOST_EXAMPLES = 4
#: The most candidates one ontology search returns.
MOST_CANDIDATES = 10
#: What ``source`` in a reading's ``ontology_snapshot`` starts with, before the snapshots' names.
STORE_SOURCE = "liulab-data ontology store"
#: The most characters of a description Jev reads, for the study and for one sample.
_STUDY_CAP, _SAMPLE_CAP = 90_000, 20_000
#: The labels whose claims this module handles by name.
_ASSAY, _RNA_TYPE, _SAMPLE_MARK = "assay", "rna_type", "sample_mark"
_OTHER_SPECIES = "other_species"
#: The words of those labels that it handles by name.
_TAGS, _SECOND_LIBRARY = "tags", "second_library"
#: How a claim that a sample is at its label's default was worked out.
_SILENT = "nothing read says otherwise"
ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "reading": {"type": "object"},
        "askings": ASKINGS_SCHEMA,
        "unanswered": {"type": "array", "items": {"type": "string"}},
        "notes": {"type": "object"},
    },
    "required": ["reading", "askings", "unanswered", "notes"],
    "additionalProperties": False,
}


# ---------------------------------------------------------------- Jev's answers

#: The option a choice offers for a label that does not apply.
_NA = "na"
#: Jev's answer when a label does not apply for the second reason that its row gives.
_NA_TOO = "na_too"
#: Keeps the place of a sample's title in a question that is written once for the whole study.
_ITS_TITLE = "{its title}"
#: The most characters of a title that a question quotes.
_TITLE_CAP = 200
#: The most remaining ungrouped libraries whose titles are quoted in the follow-up donor question.
_MOST_UNGROUPED_TITLED = 10
#: The molecules that a record gives for any kind of library, one of tags included.
_ANY_KIND = ("total RNA", "polyA RNA")


def _sample_titles(sources: src.StudySources) -> dict[str, str]:
    """Each sequenced sample's title, joined as one line."""
    return {s.id: " ".join(s.fields["Sample_title"]) for s in sources.samples}


def _donor_choice(
    ungrouped: Sequence[str], samples: Sequence[str], titles: Mapping[str, str]
) -> Choice:
    """Where the material of each library not in a shared-donor group came from."""
    whole = len(ungrouped) == len(samples)
    if whole:
        question = "Where did each sequenced library's material come from?"
        each = "each library"
        shared_text = "some libraries share one individual, and the text does not show which"
        own_end = ""
    else:
        shown = ", ".join(
            [
                *(f'{g} ("{titles[g][:_TITLE_CAP]}")' for g in ungrouped[:_MOST_UNGROUPED_TITLED]),
                *ungrouped[_MOST_UNGROUPED_TITLED:],
            ]
        )
        question = (
            "Where did each of these remaining sequenced libraries' material come from "
            f"(the other libraries of the study are already grouped by individual): {shown}?"
        )
        each = "each of these remaining libraries"
        shared_text = (
            "some of these remaining libraries share an individual with another library of "
            "the study, and the text does not show which"
        )
        own_end = ", shared with no other library"
    return Choice(
        "donor",
        question,
        (
            Option(
                "one_each",
                f"{each} (or group of libraries made from one material) came from its own "
                f"individual animal or person{own_end}",
            ),
            Option("shared", shared_text),
            Option("pool", f"{each} pools many individuals"),
            Option("cell_line", "a cell line or a culture, no single individual"),
            Option("cannot_tell", "the text does not say"),
        ),
    )


def _yes(answer: Answer | None) -> TypeGuard[Answer]:
    """Whether Jev's answer to a yes/no question is yes."""
    return answer is not None and answer.option is YES


def _left(askings: Mapping[str, Asking], answers: Mapping[str, Answer | None]) -> list[str]:
    """What each asked question Jev left unanswered is about, in the order asked."""
    return [a.closed_question.about for n, a in askings.items() if answers[n] is None]


def _listed(answer: Answer | None) -> tuple[Option, float] | None:
    """The listed level, value or term Jev picked, and its probability.

    ``None`` when Jev picked an option that lists nothing (na, unknown, no reference, none of the
    terms) or gave no answer.
    """
    if answer is None or answer.option is None or answer.option.value is None:
        return None
    return answer.option, answer.p


def _r(p: float | None) -> float | None:
    return None if p is None else round(p, 3)


# ---------------------------------------------------------------- the writer's lists


def _write_lists(u: Unit, user: str, system: str) -> tuple[Lists, int]:
    """The writer's lists, and how many answers it took. A second broken answer refuses the unit.

    No schema is sent: the gateway sends a DeepSeek schema as a strict function call, which needs
    thinking off, and the writer thinks. :func:`.lists.parse_lists` reads the object out of the
    reply's text.
    """
    reply = u.chat(WRITER_ROLE, system=system, user=user)
    lists, broken = parse_lists(reply.text)
    if lists is not None:
        return lists, 1
    again = u.chat(WRITER_ROLE, system=system, user=user + RETRY.format(reason=broken))
    lists, still = parse_lists(again.text)
    if lists is None:
        u.refuse("writer_answer", f"the writer's answer could not be used twice: {still}")
    return lists, 2


@dataclass
class _Factor:
    """A listed factor as the chain carries it: the writer's list and Jev's answers.

    ``varied`` holds both askings of whether it was varied on purpose, ``reference`` both of its
    baseline, and ``ordered`` the one answer on whether its levels run along a scale, which
    ``ordered_about`` names.
    """

    label: str
    listed: FactorList
    levels: list[Value]
    names: list[str]
    varied: Askings = field(init=False)
    reference: Askings = field(init=False)
    ordered: Answer | None = None
    ordered_about: str = ""

    @property
    def baseline(self) -> str | None:
        """The level Jev's first asking names the reference, while it is still a level."""
        picked = _listed(self.reference.first)
        name = picked[0].name if picked else None
        return name if name in self.names else None

    def keep(self, at: Collection[str | None]) -> None:
        """Drop each level that is not one of ``at``, the levels that samples have."""
        self.levels = [v for v, n in zip(self.levels, self.names, strict=True) if n in at]
        self.names = [n for n in self.names if n in at]


@dataclass
class _Lists:
    """The writer's lists, made usable: factors by label, every label's values, shared groups."""

    factors: list[_Factor]
    labels: dict[str, Label]
    materials: list[Group] = field(default_factory=list)
    donors: list[Group] = field(default_factory=list)


def _usable_groups(groups: Iterable[Group], samples: set[str]) -> list[Group]:
    """The groups that name at least two of ``samples`` and give a quote or a reason."""
    out: list[Group] = []
    for group in groups:
        members = [g for g in dict.fromkeys(group.samples) if g in samples]
        quotes = [q for q in group.quote if q.text.strip()]
        how = group.how.strip()
        if len(members) >= 2 and (quotes or how):
            out.append(Group(samples=members, quote=quotes, how=how))
    return out


def _tidy(lists: Lists, samples: set[str]) -> _Lists:
    """Fold the writer's answer into the shape the chain asks about.

    A label whose row rules a factor out, such as ``target``, is none: its levels become values. A
    factor on a label with a default gets a level for the default when the writer lists none.
    A factor's label lists no values of its own, since its levels say them. A value that says
    nothing is dropped, and so is one whose word is ``na`` and a shared group without two samples
    of the study and a quote or a reason.
    """
    labels: dict[str, Label] = {
        r.name: lists.labels.get(r.name) or Label() for r in LABELS if r.written_by == "writer"
    }
    for name, label in lists.extra_labels.items():
        own = snake(name)
        if own and own not in labels and label_row(own).written_by == "writer":
            labels[own] = label
    for own, label in labels.items():
        label.values = _usable(own, label.values)
    factors: list[_Factor] = []
    for listed in lists.factors:
        name = snake(listed.label)
        levels = _usable(name, listed.levels)
        if not name or label_row(name).written_by == "code" or not levels:
            continue
        if not label_row(name).factor:
            labels.setdefault(name, Label()).values += levels
            continue
        names = [str(v.name or v.text) for v in levels]
        default = label_row(name).default
        if default and not any(default in v.word for v in levels):
            # The writer lists what differs from the default, and a sample at it needs a level too.
            levels.append(Value(word=[default]))
            names.append(default)
        factors.append(_Factor(name, listed, levels, names))
        labels.setdefault(name, Label())
    for factor in factors:
        labels[factor.label].values = []
    return _Lists(
        factors,
        labels,
        _usable_groups(lists.materials, samples),
        _usable_groups(lists.donors, samples),
    )


def _usable(label: str, values: list[Value]) -> list[Value]:
    """The values that say something of ``label``, each with a text.

    A value with no text takes its word, or its number, as its text. A word of ``na`` says that the
    label does not apply, which is no value.
    """
    if label_row(label).needs_term:
        for value in values:
            value.word = [word for word in value.word if word != _NA]
            value.text = value.text.strip() or " and ".join(value.word)
        values = [value for value in values if value.word]
    return [_said(value) for value in values if value.text.strip() or value.value is not None]


def _said(value: Value) -> Value:
    """A value with its text filled from its number when the writer gave only the number."""
    if not value.text.strip():
        number = (
            value.value if not isinstance(value.value, list) else "-".join(map(str, value.value))
        )
        value.text = f"{number} {value.unit or ''}".strip()
    return value


def _number(value: float | list[float] | None) -> Any:
    """A number as the reading writes it: whole numbers without a decimal point."""
    if isinstance(value, list):
        return [_number(v) for v in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _glossary(lists: _Lists, kept: list[_Factor]) -> str:
    """The listed values, each with its quote, as Jev reads them beside a sample's record.

    A value of a label whose claim always has a word is not here: it speaks of some libraries only,
    and the question says which record it is from.
    """
    out = ["Values listed for this study, each with the words that say it:"]
    for factor in kept:
        out.append(f"Factor {factor.label}:")
        for level in factor.levels:
            said = f' ("{level.quote.text[:200]}")' if level.quote else ""
            out.append(f"  - {level.text}{said}")
    for label, listed in lists.labels.items():
        if listed.values and not label_row(label).needs_term:
            texts = [
                v.text
                + (f' ("{v.quote.text[:150]}")' if v.quote and v.quote.text != v.text else "")
                for v in listed.values
            ]
            out.append(f"{label}: " + " | ".join(texts))
        if label_row(label).default and listed.gap and listed.gap.why:
            left = "left open" if listed.gap.kind == "unknown" else "does not apply"
            out.append(f"{label}, for some samples: {left}, {listed.gap.why}")
    return "\n".join(out)


# ---------------------------------------------------------------- Jev, the study


def _ask_study(u: Unit, text: str, lists: _Lists) -> tuple[dict[str, Answer | None], list[str]]:
    """Jev's answers about the study: each factor, each label with no value, the donors.

    Each factor keeps its own answers; every answer also comes back under its asking's name. Also
    returns what each question asked once is about, where Jev left it unanswered: a label with no
    value, and the donors. A factor's ordered question counts only once the factor is kept. A label
    with a default is asked of each sample, so the study is not asked about it.
    """
    askings: dict[str, Asking] = {}
    for i, f in enumerate(lists.factors):
        levels = "; ".join(
            f"{n} ({_claimed(f.label, v.text, v.word)})"
            for n, v in zip(f.names, f.levels, strict=True)
        )
        levels = levels[:1500]
        varied = YesNo(
            f"factor {f.label}: varied on purpose",
            f"Did the study vary {f.label} on purpose between its sequenced samples, to compare "
            f"these levels: {levels}?",
            f"Is {f.label} (values: {levels}) only a description, a replicate or batch label, or "
            "a restatement of another factor, rather than something the study varied on purpose "
            "to compare?",
        )
        reference = Choice(
            f"factor {f.label}: baseline",
            f"Which level of {f.label} is the reference the study compares the others with, such "
            "as untreated, wild type, control, young or time zero?",
            (
                *(
                    Option(f"L{j}", name, name=name, value=level)
                    for j, (name, level) in enumerate(zip(f.names, f.levels, strict=True))
                ),
                Option(
                    "no_reference",
                    "the study compares the levels with each other; none is a reference",
                ),
            ),
        )
        ordered = YesNo(
            f"factor {f.label}: ordered",
            f"Do the levels of {f.label} ({levels}) run along a scale, such as a time course, a "
            "dose series or a series of ages?",
        )
        askings[f"f{i}_varied"] = varied.first
        askings[f"f{i}_varied_negated"] = varied.second
        askings[f"f{i}_baseline"] = reference.first
        askings[f"f{i}_baseline_reversed"] = reference.second
        askings[f"f{i}_ordered"] = ordered.first
    for label, listed in lists.labels.items():
        if listed.values or label in {f.label for f in lists.factors}:
            continue
        if label_row(label).default is not None:
            continue
        example = label_row(label).na
        meaning = label_row(label).holds
        askings[f"gap_{label}"] = Choice(
            f"{label}: no listed value",
            f"For the samples of this study, what about their {label.replace('_', ' ')} "
            f"({meaning})?",
            (
                Option(
                    _NA, "it does not apply to these samples" + (f": {example}" if example else "")
                ),
                Option("unknown", "it applies, but nothing in the text says it"),
            ),
        ).first
    if not lists.donors:
        askings["donor"] = _donor_choice((), (), {}).first
    answers = ask(u, JEV_ROLE, text, askings)
    for i, f in enumerate(lists.factors):
        f.varied = Askings(
            askings[f"f{i}_varied"].closed_question,
            answers[f"f{i}_varied"],
            answers[f"f{i}_varied_negated"],
        )
        f.reference = Askings(
            askings[f"f{i}_baseline"].closed_question,
            answers[f"f{i}_baseline"],
            answers[f"f{i}_baseline_reversed"],
        )
        f.ordered = answers[f"f{i}_ordered"]
        f.ordered_about = askings[f"f{i}_ordered"].closed_question.about
    unanswered = [
        askings[n].closed_question.about
        for n in askings
        if (n.startswith("gap_") or n == "donor") and answers[n] is None
    ]
    return answers, unanswered


def _kept(lists: _Lists) -> list[_Factor]:
    """The factors Jev says were varied on purpose; of two on one label, the surer one.

    A factor is kept when Jev's answer to the question as written is yes. A listed factor Jev does
    not keep stays a label: its levels become the label's values.
    """
    by_label: dict[str, tuple[_Factor, float]] = {}
    for f in lists.factors:
        said = f.varied.first
        if _yes(said) and said.p > by_label.get(f.label, (f, 0.0))[1]:
            by_label[f.label] = (f, said.p)
    kept = [f for f, _ in by_label.values()]
    for f in lists.factors:
        if f not in kept and f.label not in by_label:
            have = {v.text for v in lists.labels[f.label].values}
            lists.labels[f.label].values += [v for v in f.levels if v.text and v.text not in have]
    return kept


# ---------------------------------------------------------------- Jev, each sample


def _sample_questions(
    kept: list[_Factor], labels: Mapping[str, Label], titles: Mapping[str, str]
) -> tuple[dict[str, Choice], dict[str, Choice]]:
    """The choices Jev is asked about each sample, by name: its levels, then its label values.

    A label with words of its own and a default is asked about whether or not the writer lists a
    value of it. :func:`_species_questions` asks about the species beside a sample's own. The
    libraries of one study can differ in technology while their records share one protocol, so a
    listed technology comes with libraries that have it, each with its title from ``titles``.
    """
    levels: dict[str, Choice] = {}
    for i, f in enumerate(kept):
        if label_row(f.label).default is not None:
            levels[f"lvl{i}"] = _word_choice(label_row(f.label), f.levels, titles, f.names)
            continue
        levels[f"lvl{i}"] = Choice(
            f"level of {f.label}",
            f"Which {f.label} does `sample` have?",
            (
                *(
                    Option(f"L{j}", f"`sample` has {f.label} = {v.text}", name=name, value=v)
                    for j, (name, v) in enumerate(zip(f.names, f.levels, strict=True))
                ),
                Option("unknown", f"`sample`'s text does not say its {f.label}"),
                Option(_NA, f"{f.label} does not apply to `sample`"),
            ),
        )
    values: dict[str, Choice] = {}
    for label, listed in labels.items():
        if label == _OTHER_SPECIES or label in {f.label for f in kept}:
            continue
        if label_row(label).default is not None:
            values[f"lab_{label}"] = _word_choice(label_row(label), listed.values, titles)
            continue
        if not listed.values:
            continue
        words = label.replace("_", " ")
        example = label_row(label).na
        meaning = label_row(label).holds
        alike = (
            " One listed with another sample is that of `sample` too when their titles name the same "
            "kind of library."
            if label == _ASSAY
            else ""
        )
        values[f"lab_{label}"] = Choice(
            f"value of {label}",
            f"What is the {words} of `sample` ({meaning})?{alike}",
            (
                *(
                    Option(
                        f"v{j}",
                        f"{words} is {v.text}{_made_with(v, titles) if label == _ASSAY else ''}",
                        value=v,
                    )
                    for j, v in enumerate(listed.values)
                ),
                Option("unknown", f"`sample`'s text and the listed words do not say its {words}"),
                Option(
                    _NA,
                    f"{words} does not apply to `sample`" + (f" ({example})" if example else ""),
                ),
            ),
        )
    return levels, values


def _made_with(value: Value, titles: Mapping[str, str]) -> str:
    """The libraries a listed technology made, as an option ends, or where it is quoted from."""
    made = [f'{g}, "{titles[g][:_TITLE_CAP]}"' for g in dict.fromkeys(value.samples) if g in titles]
    return f", as in {' and '.join(made[:MOST_EXAMPLES])}" if made else _said_in(value, titles)


def _said_in(value: Value, titles: Mapping[str, str]) -> str:
    """Where a listed value is quoted from, as an option ends: a sample with its title, or a source."""
    if value.quote is None:
        return ""
    source = value.quote.source
    if source in titles:
        return f', from {source}, "{titles[source][:_TITLE_CAP]}"'
    if source == src.EACH_SAMPLE:
        return ", from a field that every sample carries"
    return ", from the paper" if is_paper_id(source) else ", from the study's description"


def _word_choice(
    rules: LabelRow,
    listed: list[Value],
    titles: Mapping[str, str],
    levels: Sequence[str] | None = None,
) -> Choice:
    """The choice among the words of a label with a default.

    It offers each listed value by what its word stands for, with the words that say it and where
    they are from, so that what one library's record says is not taken for another's. It also offers
    each word on its own, so a point that the writer overlooked can still be found. The kind of RNA
    is asked with the sample's title, for which :data:`_ITS_TITLE` keeps the place. The options of
    one word give the same answer. One picked on its own takes the likeliest listed text. When that is
    quoted from another sample's record, the sample's own has to back it. The default rests on
    silence and needs none. For a factor,
    ``levels`` names each listed value's level. One of them is the default's, each gives its own
    answer, and a word is offered on its own, with no name, only when no level has it.
    """
    said = {word for value in listed for word in value.word} if levels else set()
    silent = rules.words.get(rules.default or "", f"that it does not apply: {rules.na}")
    not_here = [Option(_NA, f"it does not apply to `sample`: {rules.na}")]
    if rules.na_too:
        too = f"it does not apply to `sample`: {rules.na_too}"
        not_here.append(Option(_NA_TOO, too, same_as=_NA))
    return Choice(
        f"value of {rules.name}",
        f"The {rules.name.replace('_', ' ')} of `sample` says {rules.holds}. "
        f"{_by_title(rules.name, _ITS_TITLE)}Which of these is it? Quoted words that are not from its "
        "own record count only when they hold for `sample` too. "
        f"When nothing raises the point for `sample`, the answer is: {silent}.",
        (
            *(
                Option(
                    f"v{j}",
                    _word_said(rules.name, value, titles),
                    name=name,
                    value=value,
                    same_as="" if levels or len(value.word) > 1 else f"w_{value.word[0]}",
                )
                for j, (value, name) in enumerate(
                    zip(listed, levels or [""] * len(listed), strict=True)
                )
            ),
            *(
                Option(
                    f"w_{word}",
                    stands_for,
                    value=Value(word=[word]),
                    plain=word != rules.default,
                )
                for word, stands_for in rules.words.items()
                if word not in said
            ),
            Option("unknown", rules.open or ""),
            *not_here,
        ),
    )


def _by_title(label: str, title: str) -> str:
    """The title of `sample`, for a question on the one label that a title often decides alone."""
    return f'The title of `sample` is "{title}". ' if label == _RNA_TYPE else ""


def _word_said(label: str, value: Value, titles: Mapping[str, str]) -> str:
    """What the words of a listed value stand for, then its text and where it is from."""
    meaning = _claimed(label, None, value.word)
    if not meaning or value.text in ("", " and ".join(value.word)):
        return meaning or value.text
    return f'{meaning}: "{value.text}"{_said_in(value, titles)}'


def _claimed(label: str, text: str | None, words: Iterable[str]) -> str:
    """What a claim on ``label`` says, as Jev reads it: its text, and what its words stand for."""
    meanings = " and ".join(m for word in words if (m := label_row(label).words.get(word)))
    return f"{text} ({meanings})" if text and meanings else text or meanings


@dataclass(frozen=True)
class _Species:
    """A species that a sample's record or the writer names beside the sample's own.

    ``term`` is NCBI Taxonomy's entry for it, and ``listed`` the place of the writer's value it
    came from, or ``None`` for a species from the sample's own record. ``together`` are the ids of
    every species that this value names.
    """

    said: str
    term: Term | None = None
    listed: int | None = None
    together: frozenset[str] = frozenset()

    @property
    def name(self) -> str:
        """The taxonomy's name for it, or the source's words when the taxonomy has none."""
        return self.said if self.term is None else str(self.term.name)

    @property
    def key(self) -> str:
        """What the claim that the writer's value names it is called among those checked."""
        return f"value:{_OTHER_SPECIES}:v{self.listed}:{self.name}"

    def words(self, there: set[str]) -> str:
        """The source's words for it, or its name when they also name a species not ``there``."""
        return self.said if self.together <= there else self.name


#: Asked about when nothing names a species beside a sample's own, so that one the writer
#: overlooked can still be found.
_ANOTHER = _Species("another species")


def _species_beside(
    ontology: Ontology, sample: src.SampleSource, listed: list[Value]
) -> list[_Species]:
    """The species named beside a sample's own, by its own record first and then by the writer."""
    # The first species that a record lists is the sample's own.
    named: list[tuple[str, str | None, int | None, frozenset[str]]] = [
        (name or "", number, None, frozenset())
        for name, number in src.organisms(sample) or [(None, None)]
    ]
    for j, value in enumerate(listed):
        numbers = value.search if isinstance(value.search, list) else [value.search]
        together = frozenset(term.id for n in numbers if (term := _taxon(ontology, n)))
        named += [(value.text, number, j, together) for number in numbers]
    out: list[_Species] = []
    seen: set[str] = set()
    texts: set[str] = set()
    for i, (said, number, place, together) in enumerate(named):
        term, text = _taxon(ontology, number), said.strip().lower()
        if term is None and not text:
            continue
        # One value can name two species, so its text tells them apart only without an id.
        known = {text} & (seen | texts) if term is None else {text, term.id} & seen
        if i and not known:
            out.append(_Species(said.strip() or str(term and term.name), term, place, together))
        seen.add(text if term is None else term.id)
        texts.add(text)
    return out


def _taxon(ontology: Ontology, number: str | None) -> Term | None:
    """NCBI Taxonomy's entry for a taxonomy id; ``None`` for a text that is no such id."""
    digits = (number or "").strip().removeprefix("NCBITaxon:")
    return _live(ontology, digits) if digits.isdigit() else None


def _species_questions(own: str | None, beside: list[_Species]) -> dict[str, Choice]:
    """Whether each species named beside a sample's own is in its library, by question name."""
    out = {}
    for j, species in enumerate(beside or [_ANOTHER]):
        name = species.name
        also = f' The words for it: "{species.said}".' if species.said != name else ""
        out[f"sp{j}"] = Choice(
            f"whether {name} is in the library",
            f"Is {name} in the library of `sample`, beside {own or 'its own species'}?{also}",
            (
                Option(
                    "in",
                    f"yes: cells or RNA of {name} went into it, as with a graft, a co-culture, a "
                    "mixture or a spike-in, also when its reads were left out after sequencing",
                    value=species,
                ),
                Option(
                    "unknown",
                    f"the text raises {name} and leaves open whether it is in this library",
                ),
                Option(
                    _NA,
                    "no: nothing says so; or it is food, such as the bacteria that worms eat, or a "
                    "virus, a bacterium or a parasite, and the study does not count its genes; or its "
                    "cells were sorted out before sequencing; or it is a parent of a cross, or only "
                    "gave a gene that the sample carries",
                ),
            ),
        )
    return out


# ---------------------------------------------------------------- passages


@dataclass
class _Passages:
    """The file's passages, numbered in order of first use, each written once."""

    by_number: dict[int, dict[str, Any]] = field(default_factory=dict)
    _numbers: dict[str, int] = field(default_factory=dict)

    def number(self, passage: Mapping[str, Any]) -> int:
        key = repr(sorted(passage.items()))
        if key not in self._numbers:
            self._numbers[key] = len(self._numbers) + 1
            self.by_number[self._numbers[key]] = dict(passage)
        return self._numbers[key]


@dataclass
class _Backing:
    """How a listed value or factor is backed, once code found its quotes and Jev judged them."""

    quoted: list[int] = field(default_factory=list)
    see: list[int] = field(default_factory=list)
    against: list[int] = field(default_factory=list)
    how: str = ""

    def marks(self) -> dict[str, Any]:
        if self.quoted:
            mark: dict[str, Any] = {"quoted": self.quoted}
        else:
            mark = {"inferred": self.how or "Jev picked it from the values the writer listed"}
            if self.see:
                mark["see"] = self.see
        if self.against:
            mark["against"] = self.against
        return mark

    @classmethod
    def of_all(cls, parts: Sequence[_Backing]) -> _Backing:
        """The backing of a claim that says several things: quoted only when each of them is."""
        quoted = list(dict.fromkeys(n for part in parts for n in part.quoted))
        against = list(dict.fromkeys(n for part in parts for n in part.against))
        bare = [part for part in parts if not part.quoted]
        if not bare:
            return cls(quoted=quoted, against=against)
        see = list(dict.fromkeys([*quoted, *(n for part in parts for n in part.see)]))
        return cls(see=see, against=against, how=bare[0].how)


_GroupKind = Literal["material", "donor"]


@dataclass(frozen=True)
class _PendingLink:
    """One pairwise shared-group check waiting for Jev's answer."""

    name: str
    pair: tuple[str, str]
    passages: tuple[int, ...]
    how: str
    record_question: str | None = None


@dataclass(frozen=True)
class _Link:
    """Jev's check of whether two libraries share one material or one donor, and its backing."""

    pair: tuple[str, str]
    answer: Answer | None
    passages: tuple[int, ...]
    how: str
    stated_in_records: bool = False
    carried: bool = False

    @property
    def p(self) -> float | None:
        """Jev's p(yes) that the two share it, or ``None`` for no answer."""
        return None if self.answer is None else self.answer.p_yes

    @property
    def kept(self) -> bool:
        return _yes(self.answer)


def _group_holders(passage: Mapping[str, Any], all_samples: Sequence[str]) -> set[str]:
    """The samples whose own record holds ``passage``, or empty for a Series or paper quote."""
    record = passage.get("record")
    if record == src.EACH_SAMPLE:
        return set(all_samples)
    if isinstance(record, list):
        return {r for r in record if r in all_samples}
    if isinstance(record, str) and record in all_samples:
        return {record}
    return set()


def _add_group_questions(
    kind: _GroupKind,
    groups: Sequence[Group],
    sources: src.StudySources,
    passages: _Passages,
    counts: dict[str, int],
    questions: dict[str, Asking],
) -> list[_PendingLink]:
    """Add Jev's pairwise checks for ``groups`` of ``kind`` (``material`` or ``donor``)."""
    all_ids = [s.id for s in sources.samples]
    titles = _sample_titles(sources)
    pending: list[_PendingLink] = []
    prefix = kind[0]
    for group in groups:
        cited: list[tuple[int, dict[str, Any]]] = []
        for quote in group.quote:
            counts["quotes"] += 1
            where = src.find_quote(quote.model_dump(), sources)
            if where is None:
                counts["not_found"] += 1
                continue
            n = passages.number(where.passage)
            if all(num != n for num, _ in cited):
                cited.append((n, where.passage))
        if not cited and not group.how:
            continue
        holders = {g for _, passage in cited for g in _group_holders(passage, all_ids)}
        ordered = [
            *(g for g in group.samples if g in holders),
            *(g for g in group.samples if g not in holders),
        ]
        parts: list[str] = []
        for _, passage in cited:
            held = passage.get("record")
            held_by = (
                "every sample record"
                if held == src.EACH_SAMPLE
                else ", ".join(held)
                if isinstance(held, list)
                else str(held or passage.get("paper"))
            )
            place = passage.get("field") or passage.get("section")
            parts.append(f'Cited from {place} of {held_by}: "{passage["quote"][:300]}".')
        if group.how:
            parts.append(f'Reason given: "{group.how}".')
        evidence = " ".join(parts)
        numbers = tuple(n for n, _ in cited)
        record_question: str | None = None
        if cited and all(bool(_group_holders(p, all_ids)) for _, p in cited):
            record_question = f"{prefix}r{len(questions)}"
            quoted_words = "; ".join(f'"{p["quote"][:200]}"' for _, p in cited)
            if kind == "material":
                record_text = (
                    "Do the sample records themselves tie these libraries to one shared "
                    f"preparation or lane in {quoted_words} (such as a shared sample, chromatin "
                    "replicate, Multiome or lane name in the records themselves), without needing "
                    "the paper or Series design to pair them?"
                )
            else:
                record_text = (
                    "Do the sample records themselves name one individual person or animal in "
                    f"{quoted_words} (such as a donor, patient, subject or animal identifier), "
                    "rather than only a condition, tissue or replicate label that needs the "
                    "Series design or paper to pair them?"
                )
            questions[record_question] = YesNo(
                f"{kind} named in records for {ordered[0]} and {ordered[1]}", record_text
            ).first
        for at, first in enumerate(ordered[:2]):
            for other in ordered[at + 1 :]:
                name = f"{prefix}{len(pending)}"
                pending.append(
                    _PendingLink(name, (first, other), numbers, group.how, record_question)
                )
                if kind == "material":
                    text = (
                        f'Were library {first} ("{titles[first]}") and library {other} '
                        f'("{titles[other]}") made from the same piece of material, such as one '
                        "suspension of cells or nuclei (as in 10x Multiome, or an expression "
                        "library and its tag library from the same lane) or one chromatin or RNA "
                        f"preparation (as in a pull-down and its control)? {evidence} Two "
                        "separate preparations from the same donor or site, such as whole cells "
                        "for CITE-seq and nuclei for Multiome, or two tissues of one individual, "
                        "are two materials. Answer no unless the text says or clearly implies "
                        "they share one preparation."
                    )
                else:
                    text = (
                        f'Did library {first} ("{titles[first]}") and library {other} '
                        f'("{titles[other]}") come from the same individual person or animal? '
                        f"{evidence} A pool of individuals, a cell line, a shared strain or "
                        "genotype, a shared study or group prefix, or the same replicate number "
                        "across separate conditions or independent cohorts is not one individual. "
                        "Answer no unless the text says or clearly implies they came from one "
                        "person or animal."
                    )
                questions[name] = YesNo(f"{kind} shared by {first} and {other}", text).first
    return pending


def _check_passages(
    u: Unit,
    text: str,
    sources: src.StudySources,
    claims: Mapping[str, tuple[str, Value | FactorList]],
    materials: Sequence[Group],
    donors: Sequence[Group],
    unanswered: list[str],
) -> tuple[dict[str, _Backing], list[_Link], list[_Link], _Passages, dict[str, int]]:
    """Find each claim's quotes, and ask Jev about every found passage and shared group.

    ``claims`` maps a claim's key to what it says and the listed value or factor behind it. Returns
    each claim's backing, the checked material links, the checked donor links, the passages, and
    counts of what was not found. What each check Jev left unanswered is about goes on
    ``unanswered``.
    """
    passages = _Passages()
    found: dict[str, list[tuple[str, int]]] = defaultdict(list)
    counts = {"quotes": 0, "not_found": 0}
    questions: dict[str, Asking] = {}
    roles: dict[str, str] = {}
    for key, (said, listed) in claims.items():
        for role, quote in [("backs", listed.quote)] + [("against", q) for q in listed.against]:
            if quote is None:
                continue
            counts["quotes"] += 1
            where = src.find_quote(quote.model_dump(), sources)
            if where is None:
                counts["not_found"] += 1
                continue
            n = passages.number(where.passage)
            name = f"q{len(questions)}"
            found[key].append((name, n))
            shown = where.passage["quote"][:600]
            source = where.passage.get("paper") or where.passage.get("record")
            place = where.passage.get("section") or where.passage.get("field")
            questions[name] = YesNo(
                f"passage {n} {role} {key}",
                f'Passage from {source}, {place}: "{shown}"\nClaim: {said}.\n'
                + (
                    "Does the passage say so? Yes if it states it or clearly implies it; no if it "
                    "is about something else."
                    if role == "backs"
                    else "Does the passage say something different from the claim, so that the "
                    "two disagree? No if it agrees or is about something else."
                ),
            ).first
            roles[name] = role
    material_names = _add_group_questions(
        "material", materials, sources, passages, counts, questions
    )
    donor_names = _add_group_questions("donor", donors, sources, passages, counts, questions)
    answers = ask(
        u,
        JEV_ROLE,
        "Checking quoted passages against claims about a study's samples.\n\n" + text,
        questions,
    )
    unanswered += _left(questions, answers)
    backing: dict[str, _Backing] = {}
    for key, (_, listed) in claims.items():
        b = _Backing(how=listed.how)
        for name, n in found[key]:
            yes = _yes(answers[name])
            if roles.get(name) == "backs":
                (b.quoted if yes else b.see).append(n)
            elif yes:
                b.against.append(n)
        b.quoted, b.see, b.against = (list(dict.fromkeys(x)) for x in (b.quoted, b.see, b.against))
        b.see = [n for n in b.see if n not in b.quoted]
        backing[key] = b
    checked_materials = [
        _Link(
            item.pair,
            answers[item.name],
            item.passages,
            item.how,
            stated_in_records=bool(item.record_question and _yes(answers[item.record_question])),
        )
        for item in material_names
    ]
    checked_donors = [
        _Link(
            item.pair,
            answers[item.name],
            item.passages,
            item.how,
            stated_in_records=bool(item.record_question and _yes(answers[item.record_question])),
        )
        for item in donor_names
    ]
    return backing, checked_materials, checked_donors, passages, counts


# ---------------------------------------------------------------- ontology terms


@dataclass
class _Terms:
    """The ids code and Jev gave each value's text, and the snapshot each id came from."""

    by_text: dict[tuple[str, str, str | None], str | list[str]] = field(default_factory=dict)
    snapshots: dict[str, str] = field(default_factory=dict)
    searched: int = 0
    not_held: set[str] = field(default_factory=set)


def _terms(
    u: Unit,
    ontology: Ontology,
    used: Mapping[tuple[str, str, str | None], Value],
    glossary: str,
    unanswered: list[str],
) -> _Terms:
    """Each used value's term: the search's candidates for its search names, Jev's pick of them.

    ``used`` maps ``(label, text, vocabulary)`` to the listed value, the vocabulary being the one
    of the species of a sample that has it, so one text is looked up once per vocabulary. A term
    is written only for a pick at least :data:`TERM_AT` sure; a treatment of several
    compounds gets a list, only when every compound got one. ``healthy`` maps to its PATO id when
    the store holds it, and ``adult`` to the species' adult stage when the search finds it by its
    whole name. A vocabulary the store does not hold finds nothing, and is noted. What each pick
    Jev left unanswered is about goes on ``unanswered``.
    """
    terms = _Terms()
    questions: dict[str, Asking] = {}
    asked: dict[str, tuple[tuple[str, str, str | None], int]] = {}
    wanted: dict[tuple[str, str, str | None], int] = {}
    for (label, text, vocab), value in used.items():
        rules, folded = label_row(label), text.strip().lower()
        if folded in rules.ids:
            if (named := _live(ontology, rules.ids[folded])) is not None:
                terms.by_text[(label, text, vocab)] = named.id
                terms.snapshots[named.id] = named.snapshot
            continue
        if vocab is None:
            continue
        if folded in rules.named_by:
            if (whole := _whole_name(ontology, vocab, rules.named_by[folded])) is not None:
                terms.by_text[(label, text, vocab)] = whole.id
                terms.snapshots[whole.id] = whole.snapshot
            continue
        names = value.search if isinstance(value.search, list) else [value.search or text]
        names = [n for n in names if n and n.strip()][: 10 if rules.many_terms else 1]
        wanted[(label, text, vocab)] = len(names)
        for n, name in enumerate(names):
            found = _search(ontology, name.strip(), vocab)
            terms.searched += 1
            if vocab not in ontology.snapshots:
                terms.not_held.add(vocab)
            if not found:
                continue
            key = f"o{len(questions)}"
            questions[key] = Choice(
                f"term for the {label} {name!r}",
                f'Which ontology term names the {label.replace("_", " ")} "{name}" (the text: "{text}")?',
                (
                    *(
                        Option(f"c{j}", f"{c.id} {c.name or c.text}", value=c)
                        for j, c in enumerate(found[:10])
                    ),
                    Option("none", "none of these terms names it"),
                ),
            ).first
            asked[key] = ((label, text, vocab), n)
    answers = ask(
        u, JEV_ROLE, f"Ontology terms for the samples of a study.\n{glossary[:6000]}", questions
    )
    unanswered += _left(questions, answers)
    picked: dict[tuple[str, str, str | None], dict[int, str]] = defaultdict(dict)
    for key, (which, n) in asked.items():
        if (pick := _listed(answers[key])) and pick[1] >= TERM_AT:
            candidate: Candidate = pick[0].value
            picked[which][n] = candidate.id
            terms.snapshots[candidate.id] = candidate.snapshot
    for which, ids in picked.items():
        if len(ids) == wanted[which]:
            ordered = [ids[n] for n in sorted(ids)]
            terms.by_text[which] = (
                ordered if label_row(which[0]).many_terms and len(ordered) > 1 else ordered[0]
            )
    return terms


def _whole_name(ontology: Ontology, vocab: str, names: tuple[str, ...]) -> Candidate | None:
    """The first candidate whose whole text is one of ``names``, tried in order."""
    for name in names:
        for candidate in _search(ontology, name, vocab):
            if candidate.text.strip().lower() == name:
                return candidate
    return None


# ---------------------------------------------------------------- the ontology store


def _search(ontology: Ontology, text: str, vocab: str) -> list[Candidate]:
    """The store's candidates for ``text``, whole-text matches first; none for an unheld vocabulary."""
    return ontology.search(text, vocab, limit=MOST_CANDIDATES)


def _live(ontology: Ontology, id: str) -> Term | None:
    """The live term ``id`` names; ``None`` for an id no snapshot holds or one retired."""
    return ontology.lookup(id)


# ---------------------------------------------------------------- the reading


@dataclass(frozen=True)
class _Context:
    """What the kind's build fixes for every unit: the one open ontology store."""

    ontology: Ontology


@dataclass
class _Claims:
    """Every sample's claims on the factors and the listed labels, and what they were made from."""

    rows: dict[str, dict[str, Any]]
    factors: list[_Factor]
    backing: dict[str, _Backing]
    materials: list[_Link]
    donors: list[_Link]
    passages: _Passages
    terms: _Terms
    askings: list[dict[str, Any]]
    counts: dict[str, int]


def _study_text(sources: src.StudySources, notes_text: str) -> str:
    """The records, paper titles and abstracts, and assay notes Jev reads for the whole study."""
    body = src.records_text(sources) + "\n\n" + src.papers_text(sources, full=False)
    return body[:_STUDY_CAP] + notes_text


def _read(u: Unit, context: _Context) -> dict[str, Any]:
    """The unit's answer: the reading, both answers of every question asked twice, and notes."""
    data = u.inputs.data
    sources: src.StudySources = data["sources"]
    guides: list[str] = data["guides"]
    samples = src.sample_ids(sources)
    if not samples:
        u.refuse("no_samples", "the study has no sequenced sample in the store")
    notes_text = "".join(f"\n\nNotes for this study's assay:\n{guide_text(g)}" for g in guides)
    listed, attempts = _write_lists(u, data["writer_text"], instructions(guides))
    lists = _tidy(listed, set(samples))
    study_text = _study_text(sources, notes_text)
    study, unanswered = _ask_study(u, study_text, lists)
    kept = _kept(lists)
    said = _claim_labels(u, context.ontology, sources, lists, kept, study, notes_text, unanswered)
    by_id = sources.sample_by_id()
    materials_and_donors = _materials_and_donors(
        u, sources, samples, study_text, study, said, unanswered
    )
    rows = {
        g: {
            **materials_and_donors[g],
            "species": _species(sources, by_id[g], said.passages, context.ontology, said.terms),
            **said.rows[g],
        }
        for g in samples
    }
    own = _quote_own_records(u, sources, rows, said.passages, unanswered)

    factors = {}
    for f in said.factors:
        # A claim that no line backs lost its level, and a level can lose its last sample so.
        f.keep({row[f.label].get("level") for row in rows.values()})
        if not f.names:
            continue
        factor: dict[str, Any] = {
            "levels": f.names,
            "baseline": f.baseline,
            "ordered": _yes(f.ordered),
        }
        factor.update(said.backing[f"factor:{f.label}"].marks())
        factor["p"] = _r(f.varied.first.p_yes if f.varied.first else None)
        factors[f.label] = factor
    shared = _share(rows)
    reading: dict[str, Any] = {
        "format": FORMAT,
        "study": sources.id,
        "models": {"reading": WRITER_ROLE, "probabilities": JEV_ROLE},
        "read": _read_what(sources),
        "read_detail": _read_detail(sources),
    }
    if snapshot := _snapshot(rows, shared, said.terms, context.ontology.date):
        reading["ontology_snapshot"] = snapshot
    # An id copied from the sample's record, which the compile joins on: never shared, never a claim.
    accessions = src.biosample_accessions(sources)
    rows = {
        g: {BIOSAMPLE_ACCESSION: accessions[g], **row} if g in accessions else row
        for g, row in rows.items()
    }
    reading |= {
        "passages": said.passages.by_number,
        "factors": factors,
        "shared": shared,
        "samples": rows,
    }
    if problems := reading_problems(reading):
        u.refuse("reading_format", "; ".join(f"{p['field']}: {p['reason']}" for p in problems[:10]))
    return {
        "reading": reading,
        "askings": said.askings,
        "unanswered": unanswered,
        "notes": {
            "guides": guides,
            "writer_answers": attempts,
            "quotes": said.counts["quotes"],
            "quotes_not_found": said.counts["not_found"],
            **own,
            "material_groups_listed": len(lists.materials),
            "donor_groups_listed": len(lists.donors),
            "materials": [{"samples": list(link.pair), "p": _r(link.p)} for link in said.materials],
            "donors": [{"samples": list(link.pair), "p": _r(link.p)} for link in said.donors],
            "searches": said.terms.searched,
            "vocabularies_not_held": sorted(said.terms.not_held),
            "factors_listed": len(lists.factors),
            "factors_kept": len(factors),
            "samples_left_out": len(sources.left_out),
        },
    }


def _claim_labels(
    u: Unit,
    ontology: Ontology,
    sources: src.StudySources,
    lists: _Lists,
    kept: list[_Factor],
    study: Mapping[str, Answer | None],
    notes_text: str,
    unanswered: list[str],
) -> _Claims:
    """Ask Jev about every sample, and write its claim on each kept factor and each listed label.

    ``study`` holds Jev's answers on the labels with no listed value. A quote here can be from
    other samples' records: :func:`_quote_own_records` comes after. What each question left
    unanswered is about goes on ``unanswered``.
    """
    _refuse_crowded(u, {label: len(listed.values) for label, listed in lists.labels.items()})
    samples = src.sample_ids(sources)
    by_id = sources.sample_by_id()
    glossary = _glossary(lists, kept)
    titles = _sample_titles(sources)
    levels, values = _sample_questions(kept, lists.labels, titles)
    questions = levels | values
    listed_species = lists.labels[_OTHER_SPECIES]
    beside = {g: _species_beside(ontology, by_id[g], listed_species.values) for g in samples}
    of_species = {
        g: _species_questions(src.taxonomy(by_id[g])[0], named) for g, named in beside.items()
    }

    def ask_sample(job: tuple[str, bool]) -> dict[str, Answer | None]:
        gsm, second = job
        text = (src.sample_text(sources, by_id[gsm]) + "\n\n" + glossary)[:_SAMPLE_CAP] + notes_text
        # Only a sample's levels are compared between its askings, so only they are asked again.
        asked = levels if second else questions | of_species[gsm]
        title = titles[gsm][:_TITLE_CAP]
        own = {n: replace(q, text=q.text.replace(_ITS_TITLE, title)) for n, q in asked.items()}
        askings = {n: q.second if second else q.first for n, q in own.items()}
        return ask(u, JEV_ROLE, text, askings)

    jobs = [(g, second) for g in samples for second in (False, True)]
    answered = dict(zip(jobs, u.each(ask_sample, jobs, at_once=AT_ONCE), strict=True))
    picks = {g: answered[(g, False)] for g in samples}
    askings = _askings(lists, kept, samples, questions, answered)

    # A level no sample is at is dropped, and a factor with no level left is not a factor.
    for i, f in enumerate(kept):
        f.keep({pick[0].name for g in samples if (pick := _listed(picks[g][f"lvl{i}"]))})
    covered = [f for f in kept if f.names]
    unanswered += [f.ordered_about for f in covered if f.ordered is None]

    claims: dict[str, tuple[str, Value | FactorList]] = {}
    for f in covered:
        claims[f"factor:{f.label}"] = (
            f"the study varied {f.label} on purpose between its samples",
            f.listed,
        )
        for name, level in zip(f.names, f.levels, strict=True):
            if not level.text:
                continue
            claims[f"level:{f.label}:{name}"] = (
                f"{f.label} is {_claimed(f.label, level.text, level.word)} for the samples this "
                "passage describes",
                level,
            )
    used: dict[tuple[str, str, str | None], Value] = {}
    for g in samples:
        taxid = src.taxonomy(by_id[g])[1]
        for i, f in enumerate(kept):
            if (pick := _listed(picks[g][f"lvl{i}"])) and pick[0].value.text:
                at_level: Value = pick[0].value
                used.setdefault((f.label, at_level.text, vocabulary(f.label, taxid)), at_level)
        for label in lists.labels:
            # A word that no listed value has comes with no text and no quote to check.
            if (pick := _listed(picks[g].get(f"lab_{label}"))) and pick[0].value.text:
                option, value = pick[0], pick[0].value
                claims.setdefault(
                    f"value:{label}:{option.key}",
                    (
                        f"{label.replace('_', ' ')} is {_claimed(label, value.text, value.word)} for "
                        "the samples this passage describes",
                        value,
                    ),
                )
                used.setdefault((label, value.text, vocabulary(label, taxid)), value)
        for name in of_species[g]:
            if (pick := _listed(picks[g][name])) and pick[0].value.listed is not None:
                species: _Species = pick[0].value
                claims.setdefault(
                    species.key,
                    (
                        f"cells or RNA of {species.name} are in the library of the samples this "
                        "passage describes",
                        listed_species.values[pick[0].value.listed],
                    ),
                )
    backing, materials, donors, passages, counts = _check_passages(
        u,
        _study_text(sources, notes_text),
        sources,
        claims,
        lists.materials,
        lists.donors,
        unanswered,
    )
    terms = _terms(u, ontology, used, glossary, unanswered)

    rows: dict[str, dict[str, Any]] = {g: {} for g in samples}
    for g in samples:
        taxid = src.taxonomy(by_id[g])[1]
        for i, f in enumerate(kept):
            answer = picks[g][f"lvl{i}"]
            if pick := _listed(answer):
                (option, p), value = pick, pick[0].value
                key = f"level:{f.label}:{option.name}"
                rows[g][f.label] = (
                    _value_claim(f.label, value, backing[key], terms, taxid, p, level=option.name)
                    if value.text
                    else _word_claim(f.label, value.word[0], p, level=option.name)
                )
            else:
                rows[g][f.label] = _gap(f.label, answer)
        for label, listed in lists.labels.items():
            if label in {f.label for f in kept}:
                continue
            if label == _OTHER_SPECIES:
                answers = {name: picks[g][name] for name in of_species[g]}
                unanswered += [
                    f"{g}: {of_species[g][name].about}" for name, a in answers.items() if a is None
                ]
                rows[g][label] = _other_species(
                    sources,
                    g,
                    beside[g],
                    list(answers.values()),
                    listed.gap,
                    backing,
                    passages,
                    terms,
                )
                continue
            question = questions.get(f"lab_{label}")
            answer = study.get(f"gap_{label}") if question is None else picks[g][f"lab_{label}"]
            if question is not None and answer is None:
                unanswered.append(f"{g}: {question.about}")
            if pick := _listed(answer):
                option, p = pick
                rows[g][label] = (
                    _value_claim(
                        label, option.value, backing[f"value:{label}:{option.key}"], terms, taxid, p
                    )
                    if option.value.text
                    else _word_claim(label, option.value.word[0], p)
                )
            else:
                rows[g][label] = _gap(label, answer, listed.gap)
    return _Claims(rows, covered, backing, materials, donors, passages, terms, askings, counts)


def _refuse_crowded(u: Unit, offered: Mapping[str, int]) -> None:
    """Refuse a study with more to choose among for one question than Jev is given."""
    if crowded := {name: n for name, n in offered.items() if n > MOST_VALUES}:
        said = ", ".join(f"{name} ({n})" for name, n in crowded.items())
        u.refuse(
            "too_many_values",
            f"more values listed than Jev chooses among ({MOST_VALUES}) for: {said}",
        )


def _askings(
    lists: _Lists,
    kept: list[_Factor],
    samples: list[str],
    questions: Mapping[str, Choice],
    answered: Mapping[tuple[str, bool], Mapping[str, Answer | None]],
) -> list[dict[str, Any]]:
    """Both askings of every question Jev was asked twice that can make a reading unsettled.

    ``answered`` holds each sample's answers by its key and whether they answer the second asking.
    """
    out = [f.varied.saved() for f in lists.factors]
    for i, f in enumerate(kept):
        out.append(f.reference.saved())
        level = questions[f"lvl{i}"]
        for g in samples:
            asked = replace(level, about=f"{g}: {level.about}")
            first, second = answered[(g, False)][f"lvl{i}"], answered[(g, True)][f"lvl{i}"]
            out.append(Askings(asked, first, second).saved())
    return out


def askings_agree(inputs: Inputs, answer: Any) -> str | None:
    """Fail a reading where Jev's two askings of one question do not agree.

    :func:`.closed.disagreeing` decides: an asking Jev left unanswered never agrees.
    """
    split = disagreeing(answer["askings"])
    if not split:
        return None
    shown = "; ".join(split[:5]) + (f"; and {len(split) - 5} more" if len(split) > 5 else "")
    return f"Jev's two askings do not agree on {shown}"


def all_answered(inputs: Inputs, answer: Any) -> str | None:
    """Fail a reading where Jev left unanswered a question it reads one asking of.

    Those are a label's value, a label with no listed value, whether another species is in a
    library, the donors, whether a kept factor's levels are ordered, each passage check, each
    shared-material or shared-donor check, each term pick, the line of a sample's record that
    backs a claim, and the library that holds another's tags. Each writes what it writes for no
    answer, such as an ``unknown`` claim with no probability, and the study is unsettled, as it is
    when the two askings of a question asked twice do not agree.
    """
    left = answer["unanswered"]
    if not left:
        return None
    shown = "; ".join(left[:5]) + (f"; and {len(left) - 5} more" if len(left) > 5 else "")
    return f"Jev left unanswered {shown}"


def _carried_how(g: str, touching: Sequence[_Link], direct_members: set[str]) -> str:
    """Why ``g`` shares a donor through a shared-material link: name the opposite library."""
    others = [
        link.pair[1] if link.pair[0] == g else link.pair[0] for link in touching if link.carried
    ]
    if not others:
        return ""
    anchor = next((other for other in others if other in direct_members), others[0])
    return f"made from the same material as {anchor}"


def _shared_groups(
    samples: list[str],
    links: Sequence[_Link],
    passages: _Passages,
    *,
    default_how: str,
) -> tuple[list[list[str]], dict[str, dict[str, Any]]]:
    """Connected components from kept ``links``, and each multi-library group's claim per sample."""
    parent = {g: g for g in samples}

    def root(g: str) -> str:
        while parent[g] != g:
            parent[g] = parent[parent[g]]
            g = parent[g]
        return g

    kept = [link for link in links if link.kept]
    for link in kept:
        a, b = link.pair
        parent[root(a)] = root(b)
    by_root: dict[str, list[str]] = defaultdict(list)
    for g in samples:
        by_root[root(g)].append(g)
    components = sorted(by_root.values(), key=lambda m: samples.index(m[0]))
    claims: dict[str, dict[str, Any]] = {}
    for members in components:
        if len(members) < 2:
            continue
        member_set = set(members)
        in_group = [link for link in kept if link.pair[0] in member_set]
        cited = list(dict.fromkeys(n for link in in_group for n in link.passages))
        record_passages = list(
            dict.fromkeys(n for link in in_group if link.stated_in_records for n in link.passages)
        )
        exclusive = {
            n: holders
            for n in record_passages
            if (holders := _group_holders(passages.by_number[n], samples)) and holders <= member_set
        }
        covered: set[str] = set().union(*exclusive.values()) if exclusive else set()
        group_how = (
            next((link.how for link in in_group if not link.carried and link.how), "")
            or default_how
        )
        direct_group = [link.p for link in in_group if not link.carried and link.p is not None]
        direct_members = {x for link in in_group if not link.carried for x in link.pair}
        for g in members:
            touching = [link for link in in_group if g in link.pair]
            direct = [link.p for link in touching if not link.carried and link.p is not None]
            if direct:
                p = _r(max(direct))
            else:
                carried_ps = [link.p for link in touching if link.p is not None]
                p = (
                    _r(min(max(carried_ps), max(direct_group)))
                    if carried_ps and direct_group
                    else None
                )
            own = (
                [n for n, holders in exclusive.items() if g in holders] if len(covered) >= 2 else []
            )
            if own:
                claims[g] = {"quoted": own, "p": p}
            else:
                direct_how = next(
                    (link.how for link in touching if not link.carried and link.how), ""
                )
                carried_how = (
                    _carried_how(g, touching, direct_members) if g not in direct_members else ""
                )
                how = direct_how or carried_how or group_how
                claim: dict[str, Any] = {"inferred": how, "p": p}
                if cited:
                    claim["see"] = cited
                claims[g] = claim
    return components, claims


def _materials_and_donors(
    u: Unit,
    sources: src.StudySources,
    samples: list[str],
    study_text: str,
    study: Mapping[str, Answer | None],
    said: _Claims,
    unanswered: list[str],
) -> dict[str, dict[str, Any]]:
    """Every sample's ``biosample`` and ``donor`` claims, from Jev's checks of the shared groups."""
    material_groups, material_claims = _shared_groups(
        samples,
        said.materials,
        said.passages,
        default_how="Jev judged the shared material the writer listed",
    )
    biosamples: dict[str, dict[str, Any]] = {}
    biosample_of: dict[str, str] = {}
    for n, members in enumerate(material_groups, 1):
        bid = f"B{n}"
        for g in members:
            biosample_of[g] = bid
            if g in material_claims:
                biosamples[g] = {"id": bid, **material_claims[g]}
            else:
                biosamples[g] = {
                    "id": bid,
                    "inferred": "no text read ties this library's material to another's",
                    "p": None,
                }

    in_donor = {g for link in said.donors if link.kept for g in link.pair}
    tied_to_donor = {
        g
        for members in material_groups
        if len(members) >= 2 and in_donor & set(members)
        for g in members
    }
    donor_links = [
        *said.donors,
        *(
            _Link(link.pair, link.answer, (), "", carried=True)
            for link in said.materials
            if link.kept and link.pair[0] in tied_to_donor
        ),
    ]
    donor_components, donor_claims = _shared_groups(
        samples,
        donor_links,
        said.passages,
        default_how="Jev judged the shared donor the writer listed",
    )
    ungrouped = [g for g in samples if g not in donor_claims]
    donor_said = study.get("donor")
    if ungrouped and "donor" not in study:
        titles = _sample_titles(sources)
        asking = {"donor": _donor_choice(ungrouped, samples, titles).first}
        answered = ask(u, JEV_ROLE, study_text, asking)
        unanswered += _left(asking, answered)
        donor_said = answered["donor"]

    donor_kind = donor_said.option.key if donor_said and donor_said.option else None
    p_donor = _r(donor_said.p) if donor_said else None
    confirmed_donors = [m for m in donor_components if len(m) >= 2]
    donors: dict[str, dict[str, Any]] = {}
    if donor_kind == "one_each":
        by_material: dict[str, list[str]] = defaultdict(list)
        for g in ungrouped:
            by_material[biosample_of[g]].append(g)
        all_donors = sorted(
            [*confirmed_donors, *by_material.values()], key=lambda m: samples.index(m[0])
        )
        for n, members in enumerate(all_donors, 1):
            did = f"D{n}"
            for g in members:
                if g in donor_claims:
                    donors[g] = {"id": did, **donor_claims[g]}
                else:
                    donors[g] = {
                        "id": did,
                        "inferred": "Jev judged each library to come from its own individual",
                        "p": p_donor,
                    }
    else:
        for n, members in enumerate(confirmed_donors, 1):
            did = f"D{n}"
            for g in members:
                donors[g] = {"id": did, **donor_claims[g]}
        if donor_kind == "pool":
            fallback: dict[str, Any] = {"na": "the library pools many individuals", "p": p_donor}
        elif donor_kind == "cell_line":
            fallback = {"na": "a cell line or a culture, no single individual", "p": p_donor}
        elif donor_kind == "shared":
            fallback = {
                "unknown": "some libraries share a donor, and nothing read shows which",
                "p": p_donor,
            }
        else:
            fallback = {
                "unknown": "nothing read says which individual a library came from",
                "p": p_donor,
            }
        for g in ungrouped:
            donors[g] = dict(fallback)
    return {g: {"biosample": biosamples[g], "donor": donors[g]} for g in samples}


def _species(
    sources: src.StudySources,
    sample: src.SampleSource,
    passages: _Passages,
    ontology: Ontology,
    terms: _Terms,
) -> dict[str, Any]:
    """A sample's species, from its own record: the organism as written, the taxonomy id as term.

    The id is written only when NCBI Taxonomy's snapshot holds it, and that snapshot is noted; a
    record that writes no organism takes the taxonomy's name for it.
    """
    name, taxid = src.taxonomy(sample)
    named = _live(ontology, taxid) if taxid else None
    if named is not None:
        terms.snapshots[named.id] = named.snapshot
    if not name:
        claim: dict[str, Any] = {"text": named.name if named else f"NCBI Taxonomy {taxid}"}
        if named:
            claim["term"] = named.id
        claim["inferred"] = "the record's taxonomy id" + (
            ", named by NCBI Taxonomy" if named else ""
        )
        claim["p"] = None
        return claim
    where = src.find_quote(
        {"source": sample.id, "field": "Sample_organism_ch1", "text": name}, sources
    )
    claim = {"text": name}
    if named:
        claim["term"] = named.id
    if where is not None:
        claim["quoted"] = [passages.number(where.passage)]
    else:
        claim["inferred"] = "the sample's record names this organism"
    claim["p"] = None
    return claim


def _value_claim(
    label: str,
    value: Value,
    backing: _Backing,
    terms: _Terms,
    taxid: str | None,
    p: float | None,
    *,
    level: str | None = None,
) -> dict[str, Any]:
    """A sample's claim on one listed value, its term looked up in the vocabulary of its species."""
    rules = label_row(label)
    # A text that only repeats the word is no word of the source's.
    only_word = rules.needs_term and value.text == " and ".join(value.word)
    claim: dict[str, Any] = {} if only_word else {"text": value.text}
    term = terms.by_text.get((label, value.text, vocabulary(label, taxid)))
    if rules.needs_term:
        term = _one_or_list(value.word)
    elif value.text.strip().lower() in rules.words:
        term = value.text.strip().lower()
    if term:
        claim["term"] = term
    if rules.number and value.value is not None:
        claim["value"] = _number(value.value)
        if value.unit and value.unit.strip():
            claim["unit"] = value.unit.strip()
    if level is not None:
        claim["level"] = level
    claim.update(backing.marks())
    claim["p"] = _r(p)
    return claim


def _word_claim(label: str, word: str, p: float | None, *, level: str = "") -> dict[str, Any]:
    """A sample's claim on one of its label's own words, for which the writer lists no value.

    The default rests on silence. Any other word needs a line of the sample's own record, which
    :func:`_quote_own_records` looks for, so its claim quotes nothing yet.
    """
    claim: dict[str, Any] = {"term": word}
    if level:
        claim["level"] = level
    if word == label_row(label).default:
        return {**claim, "inferred": _SILENT, "p": _r(p)}
    return {**claim, "quoted": [], "p": _r(p)}


def _other_species(
    sources: src.StudySources,
    g: str,
    beside: list[_Species],
    answers: list[Answer | None],
    gap: Gap | None,
    backing: Mapping[str, _Backing],
    passages: _Passages,
    terms: _Terms,
) -> dict[str, Any]:
    """A sample's claim on the species in its library beside its own.

    ``answers`` are Jev's on each species ``beside`` names, or on another species when it names
    none. A species from the sample's own record is quoted from there, and one that the writer
    lists is backed as any listed value is. Several species make one claim. It names every species
    that is there, so one left open leaves it unknown, and it is as sure as the least sure answer,
    also when that answer keeps a species out.
    """
    there: list[tuple[_Species, float]] = []
    left: list[tuple[_Species, Answer | None]] = []
    for species, a in zip(beside or [_ANOTHER], answers, strict=True):
        if pick := _listed(a):
            there.append((species, pick[1]))
        elif a is None or a.option is None or a.option.key != _NA:
            left.append((species, a))
    if not there:
        claim = _gap(_OTHER_SPECIES, left[0][1] if left else answers[0], gap)
        if beside and "na" in claim:
            names = " and ".join(species.name for species in beside)
            claim["na"] = f"{names}: named, but not in this library"
            claim["p"] = _r(min(a.p for a in answers if a is not None))
        return claim
    if there[0][0] is _ANOTHER:
        why = "the text puts another species in this library, and nothing names which"
        return {"unknown": why, "p": _r(there[0][1])}
    if left:
        held, loose = (" and ".join(s.name for s, _ in some) for some in (there, left))
        unsure = [a.p for _, a in left if a is not None]
        return {
            "unknown": f"{held}: in this library, and nothing read settles whether {loose} is too",
            "p": _r(min(unsure)) if len(unsure) == len(left) else None,
        }
    inside = {species.term.id for species, _ in there if species.term is not None}
    claim = {"text": ", ".join(dict.fromkeys(species.words(inside) for species, _ in there))}
    named = [species.term for species, _ in there if species.term is not None]
    if len(named) == len(there):
        claim["term"] = _one_or_list([term.id for term in named])
        terms.snapshots.update({term.id: term.snapshot for term in named})
    backings = []
    for species, _ in there:
        own = _Backing(how="the record's taxonomy id")
        if species.listed is not None:
            own = backing[species.key]
        elif found := src.find_quote(
            {"source": g, "field": "Sample_organism_ch1", "text": species.said}, sources
        ):
            own = _Backing(quoted=[passages.number(found.passage)])
        backings.append(own)
    p = min(a.p for a in answers if a is not None)
    return {**claim, **_Backing.of_all(backings).marks(), "p": _r(p)}


def _gap(label: str, said: Answer | None, listed: Gap | None = None) -> dict[str, Any]:
    """A claim with no listed value: ``na`` when Jev's answer is na, and ``unknown`` otherwise.

    The writer's reason is the note when it gives the same gap. It speaks of the whole study, so a
    label with two reasons for ``na`` takes the one that Jev picked for the sample. With no answer
    from Jev, the claim has no probability.
    """
    rules, words = label_row(label), label.replace("_", " ")
    p = None if said is None else _r(said.p)
    key = said.option.key if said is not None and said.option is not None else None
    if rules.na_too and key in (_NA, _NA_TOO):
        return {"na": rules.na if key == _NA else rules.na_too, "p": p}
    is_na = key == _NA
    why = listed.why if listed is not None and listed.kind == ("na" if is_na else "unknown") else ""
    if is_na:
        return {"na": why or rules.na or f"{words} does not apply to this sample", "p": p}
    left_open = rules.open if said is not None else None
    return {"unknown": why or left_open or f"what was read does not say its {words}", "p": p}


def _share(rows: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Move a label whose claim is the same on every sample, its ``p`` aside, under ``shared``.

    The shared claim takes the smallest of the samples' ``p``.
    """
    if len(rows) < 2:
        return {}
    shared = {}
    first = next(iter(rows.values()))
    for label in list(first):
        if label == "biosample" or not all(label in row for row in rows.values()):
            continue
        claims = [row[label] for row in rows.values()]
        bare = [{k: v for k, v in c.items() if k != "p"} for c in claims]
        if all(b == bare[0] for b in bare):
            ps = [c["p"] for c in claims if c["p"] is not None]
            shared[label] = {**bare[0], "p": min(ps) if ps else None}
            for row in rows.values():
                del row[label]
    return shared


def _snapshot(
    rows: Mapping[str, Mapping[str, Any]],
    shared: Mapping[str, Any],
    terms: _Terms,
    opened: datetime.date,
) -> dict[str, Any] | None:
    """The file's ``ontology_snapshot``: the snapshots its ids came from, and their pinning day.

    The date is the day the store was opened, which pinned its snapshots for the pass. ``None``
    when no claim writes an ontology id.
    """
    # A term from a label's own words is no ontology id.
    claims = [c for row in rows.values() for label, c in row.items() if not label_row(label).words]
    claims += [c for label, c in shared.items() if not label_row(label).words]
    ids = [i for c in claims for i in _terms_of(c)]
    if not ids:
        return None
    return {
        "source": f"{STORE_SOURCE}: {', '.join(sorted({terms.snapshots[i] for i in ids}))}",
        "date": opened.isoformat(),
    }


def _one_or_list(terms: list[str]) -> str | list[str]:
    """Terms as a claim writes them: a list only when there are several."""
    return terms[0] if len(terms) == 1 else list(terms)


def _terms_of(claim: Mapping[str, Any]) -> list[str]:
    """A claim's terms as a list, empty for one with none."""
    term = claim.get("term", [])
    return term if isinstance(term, list) else [term]


def _read_what(sources: src.StudySources) -> list[str]:
    read = ["records"]
    if any(p.abstract or p.sections for p in sources.papers):
        read.append("abstract")
    if src.read_full_text(sources):
        read.append("full_text")
    return read


def _read_detail(sources: src.StudySources) -> str:
    series = ", ".join(s.id for s in sources.series)
    papers = [
        f"the full text of {p.id}" if p.sections else f"the abstract of {p.id}"
        for p in sources.papers
        if p.sections or p.abstract
    ]
    said = f"The records of {series} and their {len(sources.samples)} sequenced samples"
    return said + (f"; {', '.join(papers)}." if papers else "; no paper.")


def file_form(reading: Mapping[str, Any]) -> dict[str, Any]:
    """A reading as its file holds it: the snapshot's date a date, as YAML writes one."""
    out = dict(reading)
    # The answer is kept as JSON, whose keys are text: a passage is numbered in the file.
    out["passages"] = {int(n): passage for n, passage in reading["passages"].items()}
    if isinstance(snapshot := out.get("ontology_snapshot"), Mapping):
        date = snapshot["date"]
        out["ontology_snapshot"] = {
            **snapshot,
            "date": datetime.date.fromisoformat(date) if isinstance(date, str) else date,
        }
    return out


def reading_problems(reading: Mapping[str, Any]) -> list[dict[str, str]]:
    """What the format check finds wrong with ``reading``, read back from the file it would be."""
    return text_problems(file_text(file_form(reading)), check_reading)


# ---------------------------------------------------------------- each sample's own record


def _quote_own_records(
    u: Unit,
    sources: src.StudySources,
    rows: Mapping[str, dict[str, Any]],
    passages: _Passages,
    unanswered: list[str],
) -> dict[str, int]:
    """Make each quoted claim quote a passage that covers its sample, changing ``rows`` in place.

    The writer gives a value one quote, and Jev picks the value sample by sample, so a claim can
    quote only other samples' records. :func:`_pick_own_lines` then looks for the line of the
    sample's own record that says the value. A mark in a second library comes last, once the
    library it names is known, because the line that ties the two is its quote. A passage against
    a claim is dropped when it does not cover the sample. Returns how many claims were asked
    about, and how many of them lost their value.
    """
    accessions = src.biosample_accessions(sources)
    held = {n: Passage.model_validate(passage) for n, passage in passages.by_number.items()}
    lacking: dict[str, list[str]] = {}
    pooled: dict[str, bool] = {}
    for g, row in rows.items():
        covering = {n for n, passage in held.items() if covers(passage, g, accessions.get(g))}
        for label, claim in row.items():
            if "against" in claim:
                claim["against"] = [n for n in claim["against"] if n in covering]
                if not claim["against"]:
                    del claim["against"]
            lacks = "quoted" in claim and covering.isdisjoint(claim["quoted"])
            if label == _SAMPLE_MARK and _SECOND_LIBRARY in _terms_of(claim):
                pooled[g] = lacks
            elif lacks:
                lacking.setdefault(g, []).append(label)
    tagged = [g for g, row in rows.items() if _TAGS in _terms_of(row.get(_RNA_TYPE, {}))]
    stand = _pick_own_lines(u, sources, rows, passages, lacking, unanswered)
    unnamed = _name_tag_libraries(u, sources, rows, passages, tagged, list(pooled), unanswered)
    marks = {g: [_SAMPLE_MARK] for g in unnamed if pooled[g]}
    stand += _pick_own_lines(u, sources, rows, passages, marks, unanswered)
    return {"claims_with_no_own_quote": len(stand), "claims_dropped": stand.count(False)}


def _pick_own_lines(
    u: Unit,
    sources: src.StudySources,
    rows: Mapping[str, dict[str, Any]],
    passages: _Passages,
    lacking: Mapping[str, list[str]],
    unanswered: list[str],
) -> list[bool]:
    """Quote the line of a sample's own record that Jev says backs each claim, in place.

    ``lacking`` names each sample's claims that no passage of its own backs. A picked line becomes
    the claim's quote, and the value and its ``p`` stay. A fixed word that is no level is asked about
    apart from its text, because the text can be another library's. The word decides, and the text
    stays when the record has a line for it too. When the record says nothing of the value, or
    something else, the claim is ``unknown``: its note names the value that was dropped, and its
    ``p`` is the probability of that answer. A default that the record says nothing of stands,
    because silence is what it rests on. Returns whether each claim still says a value.
    """
    by_id = sources.sample_by_id()

    def ask_own(g: str) -> tuple[dict[str, Asking], dict[str, Answer | None]]:
        askings = {}
        for label in lacking[g]:
            text, terms = rows[g][label].get("text"), _terms_of(rows[g][label])
            word = _claimed(label, None, terms)
            if "level" in rows[g][label] or not (text and word):
                askings[label] = _own_line(by_id[g], label, _claimed(label, text, terms)).first
            else:
                askings[label] = _own_line(by_id[g], label, word).first
                askings[f"{label}_text"] = _own_line(by_id[g], label, text).first
        return askings, ask(u, JEV_ROLE, src.own_record_text(by_id[g]), askings)

    stand = []
    asked = u.each(ask_own, list(lacking), at_once=AT_ONCE)
    for g, (askings, answers) in zip(lacking, asked, strict=True):
        unanswered += _left(askings, answers)
        for label in lacking[g]:
            claim, answer = rows[g][label], answers.get(label)
            if line := _listed(answer):
                lines = [line]
                if f"{label}_text" in answers:
                    if of_text := _listed(answers[f"{label}_text"]):
                        lines = [of_text, line]
                    else:
                        del claim["text"]
                numbers = [_line_number(sources, passages, g, option.value) for option, _ in lines]
                claim["quoted"] = list(dict.fromkeys(numbers))
            else:
                rows[g][label] = _dropped(label, claim, answer)
            stand.append("unknown" not in rows[g][label])
    return stand


def _own_line(sample: src.SampleSource, label: str, said: str) -> Choice:
    """The choice of the line of a sample's own record that says that its ``label`` is ``said``.

    A label with words of its own comes with what it means. The kind of RNA comes with the title too,
    which can say it alone, and without the molecule field where every kind of library has it.
    """
    words, rules, lines = label.replace("_", " "), label_row(label), _line_options(sample)
    meaning = f"The {words} of a library says {rules.holds}. " if rules.words else ""
    implied = "clearly implies it"
    if label == _RNA_TYPE:
        meaning += _by_title(label, " ".join(sample.fields["Sample_title"])[:_TITLE_CAP])
        implied += ", as a title that names the kind of library does"
        lines = [line for line in lines if line.value[1] not in _ANY_KIND]
    return Choice(
        f"{sample.id}: the line of its record that says its {words}",
        f"{meaning}Claim: the {words} of `sample` is: {said}. Which line of its own record says so, in "
        f"the same or in other words, or {implied}?",
        (
            *lines,
            Option("none", f"no line of its record says anything about its {words}"),
            Option(
                "differs",
                f"no line says or implies it, and one says that its {words} is something else",
            ),
        ),
    )


def _line_options(sample: src.SampleSource) -> list[Option]:
    """The lines of a sample's own record as answers, each with its field and its words."""
    return [
        Option(f"L{j}", f"{name}: {piece[: src.LINE_CAP]}", value=(name, piece))
        for j, (name, piece) in enumerate(src.quotable_lines(sample))
    ]


def _line_number(
    sources: src.StudySources, passages: _Passages, g: str, line: tuple[str, str]
) -> int:
    """The number of the passage that quotes ``line``, a field and its words, of a sample's record."""
    name, piece = line
    found = src.find_quote({"source": g, "field": name, "text": piece}, sources)
    if found is None:
        raise ValueError(f"the record of {g} has no {name} that says {piece!r}")
    return passages.number(found.passage)


def _dropped(label: str, claim: Mapping[str, Any], answer: Answer | None) -> dict[str, Any]:
    """The claim that takes the place of one that no line of the sample's own record backs."""
    said = claim.get("text") or " and ".join(_terms_of(claim))
    if answer is None:
        why, p = "Jev did not say which line of this sample's record says it", None
    elif answer.option is not None and answer.option.key == "differs":
        why, p = "this sample's record says something else", answer.p
    elif _terms_of(claim) == [label_row(label).default]:
        said_of_itself = {k: claim[k] for k in ("term", "level") if k in claim}
        return {**said_of_itself, "inferred": _SILENT, "p": claim["p"]}
    else:
        why, p = "no line of this sample's record says it", answer.p
    return {"unknown": f"{said} dropped: {why}", "p": _r(p)}


def _name_tag_libraries(
    u: Unit,
    sources: src.StudySources,
    rows: Mapping[str, dict[str, Any]],
    passages: _Passages,
    tagged: list[str],
    pooled: list[str],
    unanswered: list[str],
) -> list[str]:
    """Name the tag library in each claim on a mark in a second library, in place.

    A tag library is one whose ``rna_type`` is ``tags``, and it marks no samples of its own.
    ``tagged`` lists every library that Jev called one, also when its own record did not back it.
    Such a library is offered too, and a pick of it leaves the mark ``unknown``.
    Jev picks the one that holds the tags of each library in ``pooled``, and the line of the
    pooled library's own record that ties the two, such as a title that names the same lane. With
    a line, the claim quotes it and the other library's title. With none, the claim is inferred
    and ``see`` lists that title. ``library`` is ``None`` when the study has no library for it.
    Returns the samples whose claim names none.

    A record often leaves out that its samples have tags in another library. So Jev is asked about
    every library with no mark too. A tag library that is likelier than not gives it the mark. When
    Jev is not that sure, of one tag library or that there is none, the mark is ``unknown``.
    """
    by_id = sources.sample_by_id()
    tags = [g for g in tagged if _TAGS in _terms_of(rows[g][_RNA_TYPE])]
    for g in tags:
        rows[g][_SAMPLE_MARK] = {
            "na": "a tag library, whose tags mark the samples of another library",
            "p": rows[g][_RNA_TYPE]["p"],
        }
    pooled = [g for g in pooled if g not in tags]
    unmarked = [g for g, row in rows.items() if not _terms_of(row.get(_SAMPLE_MARK, {}))]
    asked_about = pooled + [g for g in unmarked if tagged and g not in tagged]
    if asked_about:
        _refuse_crowded(u, {"tag libraries": len(tagged)})
    titles = {t: "".join(by_id[t].fields["Sample_title"][:1]) for t in tagged}
    others = "\n".join(
        f"{t}, {name}: {value[: src.LINE_CAP]}"
        for t in tagged
        for name, value in src.sample_lines(by_id[t])
    )

    def ask_library(g: str) -> tuple[dict[str, Asking], dict[str, Answer | None]]:
        offered = [
            Option(t, f"{t}: {title or t}", value=t) for t, title in titles.items() if t != g
        ]
        if not offered:
            return {}, {}
        askings = {
            "library": Choice(
                f"{g}: the library that holds its tags",
                "Several samples can share one single-cell library, told apart by sample tags "
                "(hashtags, HTO, CMO) or guides that are sequenced as a library of their own. Which of "
                "these libraries holds such tags of the cells in `sample`, such as one whose title "
                "names the same samples, lane or replicate? Antibody tags (ADT) that measure proteins "
                "tell no samples apart, and a bulk library has no tags.",
                (
                    *offered,
                    Option(
                        "none",
                        "none of them: `sample` is a bulk library, or holds one sample, or its files "
                        "were split by sample, or its samples are told apart in another way",
                    ),
                ),
            ).first,
            "line": Choice(
                f"{g}: the line of its record that ties it to its tags",
                "Which line of the record of `sample` ties it to the library that holds its tags, "
                "such as a title that names the same lane, pool or batch?",
                (*_line_options(by_id[g]), Option("none", "no line of its record does")),
            ).first,
        }
        text = f"{src.own_record_text(by_id[g])}\n\nThe study's tag libraries:\n{others}"
        return askings, ask(u, JEV_ROLE, text, askings)

    asked = u.each(ask_library, asked_about, at_once=AT_ONCE)
    unnamed = []
    for g, (askings, answers) in zip(asked_about, asked, strict=True):
        unanswered += _left(askings, answers)
        answer = answers.get("library")
        pick = _listed(answer)
        unsure = pick is not None and pick[0].value not in tags
        if g not in pooled:
            if answer is None or (pick is None and answer.p > YES_ABOVE):
                continue
            rows[g][_SAMPLE_MARK] = {"term": _SECOND_LIBRARY, "p": answer.p}
            unsure = unsure or answer.p <= YES_ABOVE
        if unsure and answer is not None:
            which, p = (pick[0].value, answer.p) if pick else ("a tag library", 1 - answer.p)
            may = f"{which} may hold tags that tell its samples apart"
            rows[g][_SAMPLE_MARK] = {"unknown": may, "p": _r(p)}
            continue
        claim = rows[g][_SAMPLE_MARK]
        said = {k: claim.pop(k) for k in ("text", "term") if k in claim}
        if askings and answer is None:
            rows[g][_SAMPLE_MARK] = _gap(_SAMPLE_MARK, None)
        elif pick is None:
            rows[g][_SAMPLE_MARK] = {**said, "library": None, **claim}
            unnamed.append(g)
        else:
            library, p = pick[0].value, pick[1]
            title = titles[library]
            tied = (
                [_line_number(sources, passages, library, ("Sample_title", title))] if title else []
            ) + claim.get("quoted", [])
            backing = _Backing(
                against=claim.get("against", []), how=f"Jev picked {library} as the tag library"
            )
            if line := _listed(answers["line"]):
                own = _line_number(sources, passages, g, line[0].value)
                backing.quoted = list(dict.fromkeys([own, *tied]))
            else:
                backing.see = list(dict.fromkeys([*tied, *claim.get("see", [])]))
            rows[g][_SAMPLE_MARK] = {
                **said,
                "library": library,
                **backing.marks(),
                "p": _r(min(p, claim["p"])),
            }
    return unnamed


# ---------------------------------------------------------------- the kind


def reading_kind(
    store: Any,
    papers: PaperReader | None,
    *,
    folder: Path,
    ontology: Ontology,
) -> UnitKind:
    """The liulab-llms kind over liulab-data's record store, liulab-paper's reader, and ontology.

    The paper reader may be ``None``. One open ontology store serves the whole pass. Each study is
    read from its bounds file in ``folder``, and held when the file is missing or fails its check.
    """
    context = _Context(ontology)

    def load_unit(key: str) -> Inputs:
        if not SERIES.fullmatch(key):
            raise Held(f"{key} is not a GEO Series")
        bounds = bounds_in(folder, key)
        if papers is None and bounds.papers:
            raise Held("no paper store is configured, so the papers cannot be read")
        sources = src.read_sources(store, papers, bounds)
        if missing := [s.id for s in sources.series if not s.held]:
            raise Held(f"the store does not hold {', '.join(missing)}")
        guides = guides_for(src.library_strategies(sources))
        text = src.records_text(sources) + "\n\n" + src.papers_text(sources, full=True)
        # A store update can change a reading's terms with no record changed, so the tag names
        # every snapshot pinned: which ones a study will search is not known until it is read.
        # The BioSample accessions are copied into the reading, so a new link is a new reading.
        accessions = [f"{g} {a}" for g, a in src.biosample_accessions(sources).items()]
        identity = "\n".join([text, *guides, *sorted(ontology.snapshots.values()), *accessions])
        tag = hashlib.sha256(identity.encode()).hexdigest()[:16]
        return Inputs({"sources": sources, "guides": guides, "writer_text": text}, tag=tag)

    return UnitKind(
        name=KIND_NAME,
        version=KIND_VERSION,
        roles={
            WRITER_ROLE: Role(
                "chat", "lists the study's factors, levels and label values, each with a quote"
            ),
            JEV_ROLE: Role("jev", "answers every closed question, and judges each passage"),
        },
        load=load_unit,
        run=lambda u: _read(u, context),
        answer_schema=ANSWER_SCHEMA,
        answer_checks=(askings_agree, all_answered),
    )


def _build(folder: Path) -> Built:
    """The kind over liulab-data's record store, liulab-paper's reader, and ontology store.

    Each store is opened once for the pass through :class:`StoreSession`, and every handle is
    closed when the pass ends. Refuses the setup when any required store cannot be opened.
    """
    session = StoreSession.open(papers=True, ontology=True, kind_name=KIND_NAME)
    assert session.ontology is not None
    kind = reading_kind(session.store, session.papers, folder=folder, ontology=session.ontology)
    return Built(
        kind,
        store_build=session.store_build,
        paper_release=session.paper_release,
        close=session.close,
    )


def reading_file(outcome: Outcome) -> dict[str, Any]:
    """One unit's answer as its reading file, each model named as the pass's stamp records it."""
    reading = file_form(outcome.answer["reading"])
    reading["models"] = {
        said: model_name(outcome, role) for said, role in reading["models"].items()
    }
    return reading


def write_readings(
    task: TaskReader, kind: str, out: Path, name: str, keys: Collection[str] | None = None
) -> dict[str, dict[str, Any]]:
    """Write ``<out>/<key>/<name>`` for each study with an answer, and say how each study ended.

    A refused study gets no file, and its reason instead; a file already on disk is never
    overwritten, and a file the format check rejects is not written. See
    :func:`.folder.write_files`.
    """
    return write_files(task, kind, out, name, reading_file, check_reading, keys=keys)


KIND = Kind(
    name=KIND_NAME,
    build=_build,
    default_models={WRITER_ROLE: WRITER, JEV_ROLE: JEV},
    default_keys=picked_studies,
    write=write_readings,
)
