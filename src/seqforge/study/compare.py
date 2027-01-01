"""How often the readings of one writer agree with a reference writer's, and what each cost.

No person has read the studies, so a writer is judged against a reference writer. An **arm** is one
set of models, run once per replicate, each replicate a reading task of its own. A claim here is one
label of one sample, over the labels every sample has and the writer lists: the labels code writes
would agree whatever the writer did, and a label of the study's own has no fixed name to match on.

Two readings of a study **disagree** by the share of those claims that :func:`difference` tells
apart. The reference's own repeats disagree too, and that is the noise an arm is measured against:
its **excess** in a study is its mean disagreement with the reference's repeats, less the mean
disagreement among those repeats. The interval on the mean excess comes from drawing whole studies
again with replacement, since the claims of one study rise and fall together.

The disagreement is counted twice. The **strict** count takes two values that differ in words alone as
different. The **meaning** count, which needs a judge, takes them as the same when a model that
answers closed questions says so, asked both plain and negated: anything less than two agreeing
answers leaves them different. Each pair of texts is a request of its own, so a study added later
changes no earlier judgement.

A reading one side refused disagrees on every claim, and two refusals agree. A study some replicate
never finished has no answer to compare, so it is named under ``missing`` and left out.
"""

from __future__ import annotations

import random
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations, product
from statistics import fmean
from typing import Any

from labllm import ENDINGS, Meter, Model, Outcome, TaskReader

from ..passes.kinds import decode_store_note
from .closed import NO, YES, YesNo
from .labels import LABELS, label_row
from .reader import KIND_NAME, file_form
from .reading import Reading, SampleClaim

#: The labels compared.
COMPARED = tuple(row.name for row in LABELS if row.written_by == "writer")
#: The two counts of disagreement. The second needs a judge.
MEASURES = ("strict", "meaning")
#: How many times the studies are drawn again, and the seed that makes the interval repeatable.
DRAWS, SEED = 10_000, 0
#: The interval's two ends: its upper end is a one-sided 95% bound.
ENDS = (0.05, 0.95)
#: The spellings of a unit of time that say the same.
_UNITS = {
    spelling: unit
    for unit, spellings in {
        "second": "s sec",
        "minute": "min",
        "hour": "h hr",
        "day": "d",
        "week": "wk w",
        "month": "mo",
        "year": "y yr",
    }.items()
    for spelling in spellings.split()
}


def _words(text: str | None) -> str:
    """A text's letters and digits, so that case, spacing and punctuation tell nothing apart."""
    return "".join(re.findall(r"\w+", unicodedata.normalize("NFKC", text or "").casefold()))


def _unit(unit: str | None) -> str:
    said = unicodedata.normalize("NFKC", unit or "").strip().casefold()
    one = said[:-1] if len(said) > 2 and said.endswith("s") else said
    return _UNITS.get(one, one)


def difference(a: SampleClaim, b: SampleClaim) -> str | None:
    """What tells two claims on one label apart, or ``None`` when they agree.

    ``presence``: one gives a value and the other marks a gap. ``gap``: one says unknown, the other
    na. Two values are told apart by the strongest thing both carry: their ontology ids (``term``),
    else their number and unit (``number``), else their words (``words``).
    """
    if a.says != b.says:
        return "presence"
    if not a.says:
        return None if (a.na is None) == (b.na is None) else "gap"
    if a.term and b.term:
        terms = [{c.term} if isinstance(c.term, str) else set(c.term or ()) for c in (a, b)]
        return None if terms[0] == terms[1] else "term"
    if a.value is not None and b.value is not None:
        same = a.value == b.value and _unit(a.unit) == _unit(b.unit)
        return None if same else "number"
    return None if _words(a.text) == _words(b.text) else "words"


#: Two texts of one label that differ in words: the label, and both texts in order.
Rewording = tuple[str, str, str]
#: Says which of the rewordings it is given mean the same.
Judge = Callable[[Collection[Rewording]], set[Rewording]]


def _rewording(label: str, a: SampleClaim, b: SampleClaim) -> Rewording:
    first, second = sorted((a.text or "", b.text or ""))
    return label, first, second


def judge_with(meter: Meter, model: Model) -> Judge:
    """A judge that asks ``model`` whether each pair of texts says the same thing of a sample."""

    def same(pair: Rewording) -> bool:
        label, a, b = pair
        question = YesNo(
            label,
            "Do text A and text B say the same thing about the sample, one only worded differently "
            "or in more detail than the other?",
            "Do text A and text B say different things about the sample, so that one could be true "
            "and the other false?",
        )
        said = label_row(label).explained
        reply = meter.jev(
            model,
            description=f"Two texts each give one sequenced sample's {label}: {said}.\n"
            f"Text A: {a}\nText B: {b}",
            questions={
                "same": question.form(second=False),
                "different": question.form(second=True),
            },
        ).answers
        answers = reply if isinstance(reply, Mapping) else {}
        plain, negated = (question.read(answers.get(name)) for name in ("same", "different"))
        return (
            plain is not None
            and negated is not None
            and (plain.option, negated.option) == (YES, NO)
        )

    def judge(pairs: Collection[Rewording]) -> set[Rewording]:
        ordered = sorted(pairs)
        with ThreadPoolExecutor(8) as pool:
            return {p for p, yes in zip(ordered, pool.map(same, ordered), strict=True) if yes}

    return judge


def _groupings(reading: Reading) -> set[frozenset[frozenset[str]]]:
    """How each factor splits the samples, whatever the factor and its levels are called."""
    rows = reading.rows()
    out = set()
    for factor in reading.factors:
        groups: dict[str | None, set[str]] = {}
        for sample, row in rows.items():
            groups.setdefault(row[factor].level if factor in row else None, set()).add(sample)
        out.add(frozenset(frozenset(group) for group in groups.values()))
    return out


class _Pair:
    """Two readings of one study: the claims compared, what told them apart, and their factors."""

    def __init__(self, a: Reading | None, b: Reading | None) -> None:
        self.differences: Counter[str] = Counter()
        self.rewordings: Counter[Rewording] = Counter()
        self.compared = 0
        self.refused = float((a is None) != (b is None))
        self.factors = self.refused
        if a is None or b is None:
            return
        ours, theirs = a.rows(), b.rows()
        if ours.keys() != theirs.keys():
            raise ValueError(f"two readings of {a.study} hold different samples")
        for sample, label in product(ours, COMPARED):
            self.compared += 1
            claims = ours[sample][label], theirs[sample][label]
            if (told := difference(*claims)) is not None:
                self.differences[told] += 1
                if told == "words":
                    self.rewordings[_rewording(label, *claims)] += 1
        splits, others = _groupings(a), _groupings(b)
        if either := splits | others:
            self.factors = 1 - len(splits & others) / len(either)

    def settle(self, same: Collection[Rewording]) -> None:
        """Count each of ``same`` as reworded and no longer as different words."""
        self.differences["reworded"] = sum(n for r, n in self.rewordings.items() if r in same)
        self.differences["words"] -= self.differences["reworded"]
        self.differences = +self.differences

    def disagreement(self, measure: str) -> float:
        """The share of claims told apart, by one of :data:`MEASURES`."""
        if not self.compared:
            return self.refused
        kept = self.differences["reworded"] if measure == "meaning" else 0
        return (self.differences.total() - kept) / self.compared


class Arm:
    """One arm: its name, its models, and each replicate's latest outcome of every study."""

    def __init__(self, name: str, tasks: Sequence[TaskReader]) -> None:
        self.name = name
        self.runs: list[dict[str, Outcome]] = []
        self.passes: list[list[dict[str, Any]]] = []
        for task in tasks:
            if not (passes := task.passes(KIND_NAME)):
                raise ValueError(f"arm {name!r}: a task holds no pass of {KIND_NAME}")
            self.passes.append(
                [
                    {
                        "label": p.label,
                        "meter": p.meter,
                        "kind_version": p.kind_version,
                        "store_build": decode_store_note(p.note)[0],
                        "paper_release": decode_store_note(p.note)[1],
                    }
                    for p in passes
                ]
            )
            self.runs.append(
                {key: task.outcomes(KIND_NAME, key)[-1] for key in task.keys(KIND_NAME)}
            )
        models = [
            {role: f"{m.provider}/{m.name}" for role, m in sorted(o.stamp.models.items())}
            for run in self.runs
            for o in run.values()
        ]
        if any(m != models[0] for m in models):
            raise ValueError(f"arm {name!r}: its outcomes come from different models")
        self.models = models[0] if models else {}
        labels = [label for passes in self.passes for label in {p["label"] for p in passes}]
        # Two tasks of one replicate hold one set of cached answers, which agree by construction.
        if len(set(labels)) != len(labels):
            raise ValueError(f"arm {name!r}: two tasks hold passes with one label")

    def endings(self, study: str) -> list[str]:
        """How ``study`` ended in each replicate; ``not_run`` where its task never ran it."""
        return [run[study].ending if study in run else "not_run" for run in self.runs]

    def ended(self, study: str) -> bool:
        """Whether every replicate reached an ending for ``study``, a refusal included."""
        return all(ending in ENDINGS for ending in self.endings(study))

    def readings(self, study: str) -> list[Reading | None]:
        """Each replicate's reading of ``study``, ``None`` where it was refused."""
        answers = [run[study].answer for run in self.runs]
        return [
            None if a is None else Reading.model_validate(file_form(a["reading"])) for a in answers
        ]

    def costs(self, study: str) -> list[float]:
        """What ``study`` cost in each replicate when its answers were first paid."""
        costs = [cost for run in self.runs if (cost := run[study].cost) is not None]
        if len(costs) != len(self.runs):
            raise ValueError(f"arm {self.name!r}: a task holds no cost for {study}")
        return [cost.first_cost_usd for cost in costs]


def interval(values: Sequence[float]) -> list[float]:
    """The :data:`ENDS` of the mean of ``values`` when whole studies are drawn again."""
    draw = random.Random(SEED)
    means = sorted(fmean(draw.choices(values, k=len(values))) for _ in range(DRAWS))
    return [means[min(DRAWS - 1, int(end * DRAWS))] for end in ENDS]


def _against(
    pairs: Mapping[str, list[_Pair]], noise: Mapping[str, list[_Pair]], measure: str
) -> dict[str, Any]:
    """An arm's disagreement by one measure, and its excess over the reference's noise."""

    def mean(of: list[_Pair]) -> float:
        return fmean(p.disagreement(measure) for p in of)

    excess = [mean(pairs[study]) - mean(noise[study]) for study in pairs]
    return {
        "disagreement": fmean(mean(of) for of in pairs.values()),
        "excess": fmean(excess),
        "excess_interval": interval(excess),
    }


def compare(
    arms: Mapping[str, Sequence[TaskReader]],
    reference: str,
    *,
    margin: float | None = None,
    judge: Judge | None = None,
) -> dict[str, Any]:
    """Each arm's cost and its agreement with ``reference``, over the studies the reference ended.

    With a ``judge``, the disagreement is also counted by meaning. With a ``margin``, each arm says
    of each count whether it is ``non_inferior``: the upper end of the interval on its mean excess
    is below the margin. An arm that lacks a study gets no such verdict, since the studies it
    finished may be the easier ones.

    Raises ``ValueError`` for a reference that is no arm or has one replicate, and for tasks whose
    outcomes cannot be compared.
    """
    if reference not in arms:
        raise ValueError(f"the reference {reference!r} is not one of the arms: {', '.join(arms)}")
    built = {name: Arm(name, tasks) for name, tasks in arms.items()}
    base = built[reference]
    if len(base.runs) < 2:
        raise ValueError(f"the reference {reference!r} needs two replicates to show its own noise")
    asked = sorted({study for arm in built.values() for run in arm.runs for study in run})
    studies = [study for study in asked if base.ended(study)]
    if not studies:
        raise ValueError(f"no study ended in every replicate of the reference {reference!r}")
    done = {name: [s for s in studies if arm.ended(s)] for name, arm in built.items()}
    read = {name: {s: arm.readings(s) for s in done[name]} for name, arm in built.items()}
    repeats = {
        name: {s: [_Pair(a, b) for a, b in combinations(own, 2)] for s, own in of.items()}
        for name, of in read.items()
    }
    noise = repeats[reference]
    pairs = {
        name: {
            s: [_Pair(a, b) for a, b in product(own, read[reference][s])] for s, own in of.items()
        }
        for name, of in read.items()
        if name != reference
    }
    pairs[reference] = noise

    def every() -> Iterator[_Pair]:
        for group in (*repeats.values(), *(of for name, of in pairs.items() if name != reference)):
            for of in group.values():
                yield from of

    measures = MEASURES[:1] if judge is None else MEASURES
    if judge is not None:
        same = judge({rewording for pair in every() for rewording in pair.rewordings})
        for pair in every():
            pair.settle(same)

    said: dict[str, Any] = {
        "reference": reference,
        "labels": list(COMPARED),
        "studies": studies,
        "margin": margin,
        "bootstrap": {"draws": DRAWS, "seed": SEED, "ends": list(ENDS)},
        "arms": {},
    }
    for name, arm in built.items():
        ours = pairs[name]
        report: dict[str, Any] = {
            "models": arm.models,
            "passes": arm.passes,
            "missing": {s: arm.endings(s) for s in asked if s not in done[name]},
        }
        said["arms"][name] = report
        if not ours:
            continue
        report["studies"] = {
            study: {
                "endings": arm.endings(study),
                "first_cost_usd": arm.costs(study),
                **{m: fmean(p.disagreement(m) for p in ours[study]) for m in measures},
                "factor_disagreement": fmean(p.factors for p in ours[study]),
            }
            for study in ours
        }
        rows = report["studies"].values()
        report["first_cost_usd_per_study"] = fmean(fmean(r["first_cost_usd"]) for r in rows)
        report["factor_disagreement"] = fmean(r["factor_disagreement"] for r in rows)
        told = sum((p.differences for of in ours.values() for p in of), Counter[str]())
        report["differences"] = dict(told.most_common())
        for measure in measures:
            report[measure] = _against(ours, noise, measure)
            own = [p.disagreement(measure) for of in repeats[name].values() for p in of]
            report[measure]["repeat_disagreement"] = fmean(own) if own else None
            if margin is not None and arm is not base:
                whole = len(done[name]) == len(studies)
                upper = report[measure]["excess_interval"][1]
                report[measure]["non_inferior"] = upper < margin if whole else None
    return said
