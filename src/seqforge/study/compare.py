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

A reading one side refused disagrees on every claim, and two refusals agree. A study some replicate
never finished has no answer to compare, so it is named under ``missing`` and left out.
"""

from __future__ import annotations

import random
import re
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from itertools import combinations, product
from statistics import fmean
from typing import Any

from labllm import ENDINGS, Outcome, TaskReader

from .labels import LABELS
from .reader import KIND_NAME, file_form
from .reading import Reading, SampleClaim

#: The labels compared.
COMPARED = tuple(row.name for row in LABELS if row.written_by == "writer")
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
        self.disagreement = self.factors = 0.0
        if a is None or b is None:
            self.disagreement = self.factors = float(a is not b)
            return
        ours, theirs = a.rows(), b.rows()
        if ours.keys() != theirs.keys():
            raise ValueError(f"two readings of {a.study} hold different samples")
        compared = 0
        for sample, label in product(ours, COMPARED):
            compared += 1
            if (told := difference(ours[sample][label], theirs[sample][label])) is not None:
                self.differences[told] += 1
        self.disagreement = self.differences.total() / compared
        splits, others = _groupings(a), _groupings(b)
        if either := splits | others:
            self.factors = 1 - len(splits & others) / len(either)


class Arm:
    """One arm: its name, its models, and each replicate's latest outcome of every study."""

    def __init__(self, name: str, tasks: Sequence[TaskReader]) -> None:
        self.name = name
        self.runs: list[dict[str, Outcome]] = []
        self.passes: list[dict[str, Any]] = []
        for task in tasks:
            if not (passes := task.passes(KIND_NAME)):
                raise ValueError(f"arm {name!r}: a task holds no pass of {KIND_NAME}")
            latest = passes[-1]
            self.passes.append(
                {
                    "label": latest.label,
                    "meter": latest.meter,
                    "kind_version": latest.kind_version,
                    "store_build": latest.note,
                }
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
        labels = [p["label"] for p in self.passes]
        # Two tasks of one replicate hold one set of cached answers, which agree by construction.
        if len(set(labels)) != len(labels):
            raise ValueError(f"arm {name!r}: two tasks hold passes with one label, {labels[0]!r}")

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


def compare(
    arms: Mapping[str, Sequence[TaskReader]], reference: str, *, margin: float | None = None
) -> dict[str, Any]:
    """Each arm's cost and its agreement with ``reference``, over the studies the reference ended.

    With a ``margin``, each arm says whether it is ``non_inferior``: the upper end of the interval
    on its mean excess is below the margin. An arm that lacks a study gets no such verdict, since
    the studies it finished may be the easier ones.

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
    truth = {study: base.readings(study) for study in studies}
    noise = {s: [_Pair(a, b) for a, b in combinations(truth[s], 2)] for s in studies}
    said: dict[str, Any] = {
        "reference": reference,
        "labels": list(COMPARED),
        "studies": studies,
        "margin": margin,
        "bootstrap": {"draws": DRAWS, "seed": SEED, "ends": list(ENDS)},
        "arms": {},
    }
    for name, arm in built.items():
        done = [study for study in studies if arm.ended(study)]
        report: dict[str, Any] = {
            "models": arm.models,
            "passes": arm.passes,
            "missing": {s: arm.endings(s) for s in asked if s not in done},
        }
        said["arms"][name] = report
        if not done:
            continue
        own = {study: arm.readings(study) for study in done}
        pairs = (
            {study: noise[study] for study in done}
            if arm is base
            else {s: [_Pair(a, b) for a, b in product(own[s], truth[s])] for s in done}
        )
        report["studies"] = {
            study: {
                "endings": arm.endings(study),
                "first_cost_usd": arm.costs(study),
                "disagreement": fmean(p.disagreement for p in pairs[study]),
                "factor_disagreement": fmean(p.factors for p in pairs[study]),
            }
            for study in done
        }
        rows = report["studies"].values()
        report["first_cost_usd_per_study"] = fmean(fmean(r["first_cost_usd"]) for r in rows)
        report["disagreement"] = fmean(r["disagreement"] for r in rows)
        report["factor_disagreement"] = fmean(r["factor_disagreement"] for r in rows)
        told = sum((p.differences for s in done for p in pairs[s]), Counter[str]())
        report["differences"] = dict(told.most_common())
        repeats = [_Pair(a, b).disagreement for s in done for a, b in combinations(own[s], 2)]
        report["repeat_disagreement"] = fmean(repeats) if repeats else None
        if arm is base:
            continue
        excess = [
            report["studies"][s]["disagreement"] - fmean(p.disagreement for p in noise[s])
            for s in done
        ]
        report["excess"] = fmean(excess)
        report["excess_interval"] = interval(excess)
        if margin is not None:
            whole = len(done) == len(studies)
            report["non_inferior"] = report["excess_interval"][1] < margin if whole else None
    return said
