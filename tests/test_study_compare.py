"""`seqforge study compare`: arms of reading tasks against a reference arm.

Each task is made by a real pass over liulab-llms's fake gateway, by a kind of the reading kind's
name whose writer answers with a whole reading. So the command reads what a pass leaves behind.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from labllm import Inputs, Model, Role, Task, Unit, UnitKind
from labllm.testing import Price
from typer.testing import CliRunner

import gateway_kit
from seqforge.cli import app
from seqforge.passes.replicate import ReplicateGateway
from seqforge.study.compare import COMPARED, difference
from seqforge.study.reader import KIND_NAME
from seqforge.study.reading import SampleClaim
from study_kit import READING, quoted

runner = CliRunner()
SAMPLES = len(READING["samples"])
#: One label of every sample, as a share of a study's claims.
ONE_LABEL = 1 / len(COMPARED)
#: Changes a writer may make to the shared claims of :data:`READING`, by study and replicate.
Changes = Callable[[str, int], dict[str, Any] | None]


def _task(folder: Path, writer: str, changes: Changes, *, replicate: int = 1) -> str:
    """A finished reading task of ``writer`` over two studies; ``None`` for a change refuses."""

    def answer(form: dict[str, Any]) -> str:
        change = changes(form["messages"][-1]["content"], form.get("replicate", 1))
        if change is None:
            return "null"
        reading = copy.deepcopy(READING)
        reading["models"] = {"reading": "writer", "probabilities": None}
        reading["shared"].update(change)
        return json.dumps(reading, default=str)

    def run(u: Unit) -> dict[str, Any]:
        reading = json.loads(u.chat("writer", user=u.key).text)
        if reading is None:
            u.refuse("writer_answer", "no answer")
        return {"reading": reading}

    kind = UnitKind(
        name=KIND_NAME,
        version="1",
        roles={"writer": Role("chat")},
        load=lambda key: Inputs(None, tag=key),
        run=run,
        answer_schema={"type": "object"},
    )
    fake = gateway_kit.fake(answer, prices={writer: Price(0.0, 0.0001)})
    client = ReplicateGateway(fake.client(repo="test"), replicate)
    label = "reading" if replicate == 1 else f"reading replicate {replicate}"
    model = Model("openai", writer, max_output_tokens=50)
    with Task(folder, gateway=client, reviews=folder / "reviews") as task:
        task.run_pass(kind, ["GSE1", "GSE2"], models={"writer": model}, ceiling_usd=9, label=label)
    return str(folder)


def _compare(*argv: str) -> dict[str, Any]:
    result = runner.invoke(app, ["study", "compare", *argv])
    assert result.exit_code == 0, result.stderr
    said: dict[str, Any] = json.loads(result.stdout)
    return said


@pytest.fixture
def reference(tmp_path: Path) -> list[str]:
    """Two replicates of the reference; the second gives another tissue in GSE1 alone."""

    def noisy(study: str, replicate: int) -> dict[str, Any]:
        moved = study == "GSE1" and replicate == 2
        return {"tissue": quoted("spleen", term="UBERON:0002106")} if moved else {}

    out = ["--reference", "ref"]
    for n in (1, 2):
        out += ["--arm", f"ref={_task(tmp_path / f'ref{n}', 'large', noisy, replicate=n)}"]
    return out


def test_an_arm_is_measured_against_the_references_own_noise(
    tmp_path: Path, reference: list[str]
) -> None:
    same = _task(tmp_path / "same", "small", lambda *_: {})
    wrong = _task(tmp_path / "worse", "tiny", lambda *_: {"sex": quoted("male", term="male")})
    said = _compare(
        *reference, "--arm", f"same={same}", "--arm", f"worse={wrong}", "--margin", "0.05"
    )

    arms = said["arms"]
    # The reference's repeats differ on one label of one study of two.
    assert arms["ref"]["strict"]["disagreement"] == pytest.approx(ONE_LABEL / 2)
    assert arms["ref"]["differences"] == {"term": SAMPLES}
    # An arm that always answers as the first replicate is nearer to the pair than they are.
    assert arms["same"]["strict"]["excess"] == pytest.approx(-ONE_LABEL / 4)
    assert arms["same"]["strict"]["non_inferior"] is True
    # One more label wrong everywhere: above the margin in both studies.
    worse = arms["worse"]["strict"]
    assert worse["excess"] == pytest.approx(ONE_LABEL * 3 / 4)
    assert worse["excess_interval"] == pytest.approx([ONE_LABEL / 2, ONE_LABEL])
    assert worse["non_inferior"] is False
    # With no judge, nothing says which rewordings mean the same.
    assert "meaning" not in arms["worse"]
    assert arms["worse"]["studies"]["GSE1"]["first_cost_usd"][0] > 0
    assert arms["worse"]["models"] == {"writer": "openai/tiny"}


def test_a_refusal_disagrees_on_every_claim_and_a_study_not_run_gives_no_verdict(
    tmp_path: Path, reference: list[str]
) -> None:
    refuses = _task(tmp_path / "refuses", "tiny", lambda study, _: None if study == "GSE2" else {})
    arm = _compare(*reference, "--arm", f"refuses={refuses}", "--margin", "0.9")["arms"]["refuses"]
    assert arm["studies"]["GSE2"] == {
        "endings": ["refused"],
        "first_cost_usd": arm["studies"]["GSE2"]["first_cost_usd"],
        "strict": 1.0,
        "factor_disagreement": 1.0,
    }

    def breaks(study: str, _: int) -> dict[str, Any]:
        if study == "GSE2":
            raise RuntimeError("the provider broke")
        return {}

    lacks = _task(tmp_path / "lacks", "tiny", breaks)
    arm = _compare(*reference, "--arm", f"lacks={lacks}", "--margin", "0.9")["arms"]["lacks"]
    assert arm["missing"] == {"GSE2": ["unfinished"]}
    assert arm["strict"]["non_inferior"] is None


def test_a_judge_takes_a_rewording_as_the_same_only_when_both_askings_agree(
    tmp_path: Path, reference: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    changed = {"dose": quoted("one per side"), "strain": quoted("C57"), "duration": quoted("a day")}
    arm = f"small={_task(tmp_path / 'small', 'small', lambda *_: changed)}"

    def judge(form: dict[str, Any]) -> dict[str, Any]:
        # The dose is only reworded; the duration's two askings contradict each other.
        text = json.dumps(form)
        same, different = (0.9, 0.1) if "one per side" in text else (0.9, 0.8)
        return {"same": {"noul": same}, "different": {"noul": different}}

    fake = gateway_kit.install(monkeypatch, judge, prices={"decides": Price(0.0001, 0.0)})
    asked = ("--arm", arm, "--margin", "0.15", "--judge", "openai/decides")
    result = runner.invoke(app, ["study", "compare", *reference, *asked, "--ceiling-usd", "0"])
    assert result.exit_code == 3
    assert json.loads(result.stdout)["stopped"] == "ceiling_reached"

    said = _compare(*reference, *asked, "--ceiling-usd", "5")

    small = said["arms"]["small"]
    # Every replicate pair: the strain is a value for a gap, so no judge is asked about it.
    assert small["differences"]["reworded"] == small["differences"]["words"] == 4 * SAMPLES
    assert small["strict"]["disagreement"] - small["meaning"]["disagreement"] == pytest.approx(
        ONE_LABEL
    )
    assert (small["strict"]["non_inferior"], small["meaning"]["non_inferior"]) == (False, True)
    # One request for each distinct pair of texts, once the ceiling lets it through.
    assert sum(x.cost_usd > 0 for x in fake.record) == 2
    assert said["judge"]["spent_usd"] > 0


def test_arms_that_cannot_be_compared_exit_2(tmp_path: Path, reference: list[str]) -> None:
    first = reference[3]
    for argv, why in (
        (["--reference", "ref", "--arm", first], "two replicates"),
        (["--reference", "ref", "--arm", first, "--arm", first], "one label"),
        (["--reference", "other", "--arm", first], "not one of the arms"),
        (["--reference", "ref", "--arm", f"ref={tmp_path / 'none'}"], "no task"),
    ):
        result = runner.invoke(app, ["study", "compare", *argv])
        assert (result.exit_code, result.stdout) == (2, "")
        assert why in result.stderr


@pytest.mark.parametrize(
    ("a", "b", "told"),
    [
        ({"text": "28 months"}, {"text": "28-Months"}, None),
        ({"text": "rat", "term": "X:1"}, {"text": "Rat hippocampus", "term": "X:1"}, None),
        ({"text": "same", "term": "X:1"}, {"text": "same", "term": "X:2"}, "term"),
        ({"text": "a", "term": ["X:1", "X:2"]}, {"text": "b", "term": ["X:2", "X:1"]}, None),
        (
            {"text": "a", "value": 2, "unit": "h"},
            {"text": "b", "value": 2.0, "unit": "hours"},
            None,
        ),
        (
            {"text": "a", "value": 2, "unit": "day"},
            {"text": "a", "value": 2, "unit": "h"},
            "number",
        ),
        ({"text": "wt"}, {"text": "wild type"}, "words"),
        ({"text": "wt"}, {"unknown": "not said"}, "presence"),
        ({"na": "no pull-down"}, {"unknown": "not said"}, "gap"),
        ({"unknown": "one note"}, {"unknown": "another"}, None),
    ],
)
def test_two_claims_are_told_apart_by_the_strongest_thing_both_carry(
    a: dict[str, Any], b: dict[str, Any], told: str | None
) -> None:
    ours, theirs = (SampleClaim.model_validate({**claim, "p": None}) for claim in (a, b))
    assert (difference(ours, theirs), difference(theirs, ours)) == (told, told)
