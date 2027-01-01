"""`seqforge pass`, driven in-process through the CLI, with liulab-llms's fake gateway behind it.

A pass of a seqforge kind is the run engine's (liulab-llms's) work; what seqforge owns is the
command around it: which kind, which models, which keys, which task, and what a caller gets back --
one JSON object on stdout and an exit code it can act on. So every test here asserts only on that
JSON, the exit code and the fake gateway's record, which is part of liulab-llms's contract. None
reads the task's state file.
"""

from __future__ import annotations

import json
import os
import re
import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from labllm import Reviews, Task
from labllm.testing import FakeGateway
from typer.testing import CliRunner

import gateway_kit
import passes_kit
from passes_kit import (
    ECHO_PRICES,
    ECHO_STRONG,
    ECHO_TEXTS,
    ECHO_WEAK,
    echo_unit_kind,
    echo_writer,
)
from seqforge.cli import app
from seqforge.passes.kinds import KIND_MODULES

runner = CliRunner()

#: The echo kind's task folder, where a command run in the test's working directory makes it.
TASK = Path("seqforge", "passes", "echo")
#: The folder liulab-llms reads a task's reviews from. No seqforge command makes it.
REVIEWS = TASK / "reviews"
#: A plain pass of the echo kind, with a ceiling it never reaches.
PASS_START = ("pass", "start", "echo", "--ceiling-usd", "1")


def seqforge(*argv: str) -> tuple[int, dict[str, Any]]:
    """Run ``seqforge <argv>`` and return its exit code and its JSON."""
    result = runner.invoke(app, list(argv))
    assert result.stdout, result.stderr
    return result.exit_code, json.loads(result.stdout)


@pytest.fixture
def echo_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    """The echo kind, listed in the kind table under ``echo`` for this test only."""
    monkeypatch.setitem(KIND_MODULES, "echo", passes_kit.__name__)


def _serve(
    monkeypatch: pytest.MonkeyPatch, provider: Callable[[dict[str, Any]], str]
) -> FakeGateway:
    """liulab-llms's fake gateway, with ``provider`` playing the provider, behind the commands."""
    return gateway_kit.install(monkeypatch, provider, prices=ECHO_PRICES)


@pytest.fixture
def echo_gateway(monkeypatch: pytest.MonkeyPatch) -> FakeGateway:
    """The fake gateway, with :func:`echo_writer` as the provider."""
    return _serve(monkeypatch, echo_writer)


@pytest.fixture(autouse=True)
def here(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty working directory, which a pass's task defaults under."""
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_a_pass_that_reaches_the_end_of_its_keys_exits_0_and_counts_every_ending(
    echo_kind: Any, echo_gateway: FakeGateway
) -> None:
    code, out = seqforge(*PASS_START)

    assert code == 0
    assert out == {
        "kind": "echo",
        "kind_version": "1",
        "task": str(TASK),
        "pass_id": 1,
        "label": "echo",
        "store_build": None,
        "paper_release": None,
        "models": {
            "writer": {
                "provider": ECHO_WEAK.provider,
                "name": ECHO_WEAK.name,
                "thinking": None,
                "effort": None,
                "temperature": None,
                "max_output_tokens": 50,
            }
        },
        "keys": 4,
        "counts": {"settled": 1, "unsettled": 2, "refused": 1, "unfinished": 0, "held": 0},
        "stopped": None,
        "message": None,
        "spent_usd": out["spent_usd"],
        "first_cost_usd": out["first_cost_usd"],
        "requests": 4,
        "cache_hits": 0,
    }
    assert out["spent_usd"] == out["first_cost_usd"] > 0


def test_a_pass_stopped_at_its_ceiling_exits_3_and_its_rerun_replays_answers_at_no_cost(
    echo_kind: Any, echo_gateway: FakeGateway
) -> None:
    # Each call holds back five cents, so six cents lets the first unit through and stops the next.
    code, out = seqforge("pass", "start", "echo", "--ceiling-usd", "0.06", "--units-at-once", "1")

    assert code == 3
    assert out["stopped"] == "ceiling_reached"
    # The gateway's own words for the stop, not only the reason already in `stopped`.
    assert "over its ceiling of 0.06" in out["message"]
    assert out["counts"] == {"settled": 1, "unsettled": 0, "refused": 0, "unfinished": 3, "held": 0}

    sent = len(echo_gateway.record)
    code, out = seqforge("pass", "start", "echo", "--ceiling-usd", "1", "--units-at-once", "1")

    assert code == 0, out
    assert (out["stopped"], out["message"]) == (None, None)
    assert out["counts"] == {"settled": 1, "unsettled": 2, "refused": 1, "unfinished": 0, "held": 0}
    rerun = echo_gateway.record[sent:]
    assert {x.tag for x in rerun if x.cached} == {"u1"}
    assert all(x.cost_usd == 0 for x in rerun if x.cached)
    assert out["cache_hits"] == 1


def test_a_later_replicate_is_answered_fresh_and_each_replicate_replays_itself(
    echo_kind: Any, echo_gateway: FakeGateway
) -> None:
    def spent(*more: str) -> tuple[int, int, str]:
        code, out = seqforge(*PASS_START, *more)
        assert code == 0, out
        return out["requests"], out["cache_hits"], out["label"]

    assert spent() == (4, 0, "echo")
    assert spent("--replicate", "1") == (0, 4, "echo")
    assert spent("--replicate", "2") == (4, 0, "echo replicate 2")
    assert spent("--replicate", "2", "--label", "mine") == (0, 4, "mine replicate 2")


def test_only_unsettled_and_refused_runs_those_units_on_a_stronger_model_and_skips_reviewed_ones(
    echo_kind: Any, echo_gateway: FakeGateway
) -> None:
    code, _ = seqforge(*PASS_START)
    assert code == 0
    # A person settles delta, one of the weak model's two wrong answers, with liulab-llms's own
    # save. The pass made no reviews folder: the save does.
    assert not REVIEWS.exists()
    Reviews(REVIEWS).save(
        echo_unit_kind(ECHO_TEXTS),
        "u4",
        who="a reviewer",
        inputs_tag="text=delta",
        answer={"word": "DELTA"},
    )

    strong = f"writer={ECHO_STRONG.provider}/{ECHO_STRONG.name},max-output-tokens=50"
    sent = len(echo_gateway.record)
    code, out = seqforge(
        "pass",
        "start",
        "echo",
        "--ceiling-usd",
        "1",
        "--only",
        "unsettled,refused",
        "--model",
        strong,
    )

    assert code == 0
    assert out["keys"] == 2
    assert out["models"]["writer"]["name"] == ECHO_STRONG.name
    assert out["counts"] == {"settled": 2, "unsettled": 0, "refused": 0, "unfinished": 0, "held": 0}
    assert {x.tag for x in echo_gateway.record[sent:]} == {"u2", "u3"}


def test_keys_file_runs_exactly_its_keys_in_its_order(
    echo_kind: Any, echo_gateway: FakeGateway, tmp_path: Path
) -> None:
    keys = tmp_path / "keys.txt"
    keys.write_text("u3\nu1\n")

    code, out = seqforge(
        "pass",
        "start",
        "echo",
        "--ceiling-usd",
        "1",
        "--keys",
        str(keys),
        "--units-at-once",
        "1",
    )

    assert code == 0
    assert out["keys"] == 2
    assert [x.tag for x in echo_gateway.record] == ["u3", "u1"]


def _state_file_of_another_layout(monkeypatch: pytest.MonkeyPatch) -> None:
    TASK.mkdir(parents=True)
    (TASK / "state.sqlite").write_text("a file liulab-llms did not write")


_SET_UP = ["echo", "--ceiling-usd", "1"]


@pytest.mark.parametrize(
    ("argv", "arrange", "reason"),
    [
        pytest.param(["nope", *_SET_UP[1:]], None, "no kind named 'nope'", id="unknown-kind"),
        pytest.param(
            [*_SET_UP, "--model", "reader=test/echo-weak"], None, "no role reader", id="roles"
        ),
        pytest.param(
            [*_SET_UP, "--model", "writer=echo-weak"], None, "ROLE=PROVIDER/NAME", id="model"
        ),
        pytest.param(
            [*_SET_UP, "--keys", "absent.txt"], None, "cannot read the keys file", id="keys-file"
        ),
        pytest.param(_SET_UP, gateway_kit.without_address, "LABLLM_GATEWAY", id="no-gateway"),
        pytest.param(
            _SET_UP, _state_file_of_another_layout, "not a task's state file", id="layout"
        ),
        pytest.param(["echo"], None, None, id="no-ceiling"),
        # The gateway is the only judge of a model name: the pass starts, and its first request stops it.
        pytest.param(
            [*_SET_UP, "--model", "writer=test/echo-typo"], None, "no price", id="rejected-model"
        ),
    ],
)
def test_a_setup_the_pass_cannot_use_exits_2_with_a_one_line_reason(
    argv: list[str],
    arrange: Callable[[pytest.MonkeyPatch], None] | None,
    reason: str | None,
    echo_kind: Any,
    echo_gateway: FakeGateway,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if arrange is not None:
        arrange(monkeypatch)

    result = runner.invoke(app, ["pass", "start", *argv])

    assert result.exit_code == 2, result.stdout + result.stderr
    assert result.stdout == ""
    assert echo_gateway.record == []
    if reason is None:  # the ceiling has no default: leaving it out is the CLI's usage error
        # Typer colours its usage errors under CI, which splits the option name with styles.
        assert "--ceiling-usd" in re.sub(r"\x1b\[[0-9;]*m", "", result.stderr)
    else:
        # One line says why; a pass that started first writes only its own progress lines before it.
        *progress, last = result.stderr.strip().splitlines()
        assert reason in last
        assert all(line.startswith("echo: ") for line in progress), result.stderr


# `seqforge pass status`: what a task holds, read back with no gateway.

#: How long the provider takes to answer each text, in seconds on the fake gateway's clock.
ECHO_SECONDS = {"alpha": 1.0, "beta": 2.0, "gamma": 3.0, "delta": 4.0}


@pytest.fixture
def timed_gateway(monkeypatch: pytest.MonkeyPatch) -> FakeGateway:
    """The echo kind's fake gateway, whose provider takes :data:`ECHO_SECONDS` to answer."""

    def writer(form: dict[str, Any]) -> str:
        fake.clock.sleep(ECHO_SECONDS[form["messages"][-1]["content"]])
        return echo_writer(form)

    fake = _serve(monkeypatch, writer)
    return fake


def _spread(total: float, median: float, p90: float) -> dict[str, Any]:
    return {
        "total": pytest.approx(total),
        "median": pytest.approx(median),
        "p90": pytest.approx(p90),
    }


def test_status_counts_each_units_ending_and_each_passs_cost_and_time_per_unit(
    echo_kind: Any, timed_gateway: FakeGateway, tmp_path: Path
) -> None:
    # Output costs a tenth of a cent a character of the reply, so each reply's price is its length:
    # {"word": "ALPHA"} is 17 characters, $0.017. One unit at a time, so each unit's seconds are its
    # own call's.
    one = ("--units-at-once", "1")
    assert seqforge("pass", "start", "echo", "--ceiling-usd", "1", *one)[0] == 0
    # A person drops delta, one of the weak model's two wrong answers.
    Reviews(REVIEWS).save(
        echo_unit_kind(ECHO_TEXTS),
        "u4",
        who="a reviewer",
        inputs_tag="text=delta",
        drop=True,
        note="not a word",
    )
    strong = f"writer={ECHO_STRONG.provider}/{ECHO_STRONG.name},max-output-tokens=50"
    step_up = ("--only", "unsettled,refused", "--model", strong, "--label", "step up")
    assert seqforge("pass", "start", "echo", "--ceiling-usd", "1", *step_up, *one)[0] == 0
    # u9 has no text, so it is held; u2 replays from the cache at no cost; u1 pays; u4 meets the
    # ceiling, since each call holds back five cents against it.
    keys = tmp_path / "keys.txt"
    keys.write_text("u9\nu2\nu1\nu4\n")
    code, _ = seqforge(
        "pass",
        "start",
        "echo",
        "--ceiling-usd",
        "0.06",
        "--keys",
        str(keys),
        "--model",
        strong,
        *one,
    )
    assert code == 3

    code, out = seqforge("pass", "status", "echo")

    assert code == 0, out
    assert out["units"] == 5
    # u4 counts twice: its current ending is the person's drop, and its latest outcome is unfinished.
    assert out["counts"] == {
        "settled": 3,
        "unsettled": 0,
        "refused": 0,
        "dropped": 1,
        "unfinished": 1,
        "held": 1,
    }
    # Each unit whose latest outcome is no ending, with the reason the engine gave and its pass.
    u4, u9 = out["not_done"]
    assert (u4["key"], u4["ending"], u4["pass"]) == ("u4", "unfinished", 3)
    assert "ceiling_reached" in u4["reason"]
    assert u9 == {"key": "u9", "ending": "held", "reason": "no text for u9", "pass": 3}
    first, second, third = out["passes"]
    assert (first["pass_id"], first["label"], first["store_build"]) == (1, "echo", None)
    assert first["models"]["writer"]["name"] == ECHO_WEAK.name
    assert first["ceiling_usd"] == 1
    assert first["counts"] == {
        "settled": 1,
        "unsettled": 2,
        "refused": 1,
        "unfinished": 0,
        "held": 0,
    }
    assert first["spent_usd"] == pytest.approx(0.062)
    # alpha, beta, gamma, delta: 17, 16, 12 and 17 characters, 1 to 4 seconds, one request each.
    assert first["per_unit"] == {
        "units": 4,
        "spent_usd": _spread(0.062, 0.0165, 0.017),
        "first_cost_usd": _spread(0.062, 0.0165, 0.017),
        "requests": {"total": 4, "median": 1, "p90": 1},
        "seconds": _spread(10, 2.5, 4),
    }
    assert (second["label"], second["models"]["writer"]["name"]) == ("step up", ECHO_STRONG.name)
    assert second["per_unit"]["seconds"] == _spread(5, 2.5, 3)
    assert third["stopped"] == "ceiling_reached"
    assert third["counts"] == {
        "settled": 2,
        "unsettled": 0,
        "refused": 0,
        "unfinished": 1,
        "held": 1,
    }
    # The held unit called no model, so it is not among the units the pass ran. u2's answer came
    # from the cache: nothing paid now, $0.016 when first paid.
    assert third["per_unit"]["units"] == 3
    assert third["per_unit"]["spent_usd"] == _spread(0.017, 0, 0.017)
    assert third["per_unit"]["first_cost_usd"] == _spread(0.033, 0.016, 0.017)


def _gateway_refusing_connections(monkeypatch: pytest.MonkeyPatch, fake: FakeGateway) -> None:
    fake.refuse_connections()


def _gateway_address_unset(monkeypatch: pytest.MonkeyPatch, fake: FakeGateway) -> None:
    gateway_kit.without_address(monkeypatch)


@pytest.mark.parametrize("gateway_down", [_gateway_refusing_connections, _gateway_address_unset])
def test_status_reads_a_task_with_the_gateway_down_and_while_a_pass_holds_it(
    gateway_down: Callable[[pytest.MonkeyPatch, FakeGateway], None],
    echo_kind: Any,
    echo_gateway: FakeGateway,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    code, ran = seqforge(*PASS_START)
    assert code == 0
    gateway_down(monkeypatch, echo_gateway)
    sent = len(echo_gateway.record)

    # A pass in another process holds the task: a read takes no hold, so it reads all the same.
    with Task(TASK, gateway=echo_gateway.client(), reviews=REVIEWS):
        code, out = seqforge("pass", "status", "echo")

    assert code == 0, out
    assert out["counts"] == {
        "settled": 1,
        "unsettled": 2,
        "refused": 1,
        "dropped": 0,
        "unfinished": 0,
        "held": 0,
    }
    assert [p["spent_usd"] for p in out["passes"]] == [ran["spent_usd"]]
    assert len(echo_gateway.record) == sent


#: Each command that reads the echo kind's task.
_READS_TASK = [
    pytest.param(["pass", "status", "echo"], id="pass-status"),
]


def test_a_pass_on_a_task_another_process_holds_exits_3_naming_the_holder(
    echo_kind: Any,
    echo_gateway: FakeGateway,
) -> None:
    assert seqforge(*PASS_START)[0] == 0
    sent = len(echo_gateway.record)
    with Task(TASK, gateway=echo_gateway.client(), reviews=REVIEWS):
        code, out = seqforge(*PASS_START)

    assert code == 3
    assert out["stopped"] == "task_in_use"
    assert f"process {os.getpid()} on {socket.gethostname()}" in out["message"]
    assert len(echo_gateway.record) == sent


@pytest.mark.parametrize("name", sorted(KIND_MODULES))
def test_every_kind_in_the_table_loads_under_its_listed_name(name: str) -> None:
    """The kind table is the one place a kind's name is written, and every command finds its kind
    there. A module moved or renamed without its row, or a kind that calls itself by another name,
    fails here and not when a pass starts: the command loads the kind and looks for its task under
    the kind's own name."""
    result = runner.invoke(app, ["pass", "status", name])

    assert result.exit_code == 2, result.stdout + result.stderr
    assert f"no task in {Path('seqforge', 'passes', name)}:" in result.stderr


@pytest.mark.parametrize("argv", _READS_TASK)
def test_a_command_that_reads_a_task_refuses_a_folder_with_none_and_makes_none(
    argv: list[str], echo_kind: Any
) -> None:
    result = runner.invoke(app, argv)

    assert result.exit_code == 2, result.stdout + result.stderr
    assert result.stdout == ""
    assert f"no task in {TASK}" in result.stderr
    assert not TASK.exists()


# `seqforge study run`: the bounding pass, its bounds, the reading pass, its readings, in order.

#: Each step of the study chain, as the existing verb it runs.
STUDY_STEPS = [
    "pass start study-bounds",
    "study write-bounds",
    "pass start study-reading",
    "study write-reading",
]


@pytest.fixture
def studies(monkeypatch: pytest.MonkeyPatch, here: Path) -> Path:
    """The two study jobs played by the echo kind, over an empty folder of study folders."""
    from seqforge.study import bounding, reader

    bounds_kind, reading_kind = passes_kit.study_chain(bounding.KIND_NAME, reader.KIND_NAME)
    monkeypatch.setattr(bounding, "KIND", bounds_kind)
    monkeypatch.setattr(reader, "KIND", reading_kind)
    (here / "studies").mkdir()
    return here / "studies"


def _words(folder: Path, name: str) -> dict[str, str]:
    """The word in each study's file called ``name`` in ``folder``, by study."""
    return {p.parent.name: yaml.safe_load(p.read_text())["word"] for p in folder.glob(f"*/{name}")}


def test_study_run_writes_the_bounds_before_the_reading_pass_reads_them(
    studies: Path, echo_gateway: FakeGateway
) -> None:
    """The reading pass reads each study's bounds file as it starts, so a study is read only when
    its bounds were written first. The weak model refuses gamma, which gets no bounds and is held."""
    code, out = seqforge("study", "run", "--studies", str(studies), "--ceiling-usd", "1")

    assert code == 0, out
    assert [step["verb"] for step in out["steps"]] == STUDY_STEPS
    assert _words(studies, "bounds.yaml") == {"u1": "ALPHA", "u2": "ateb", "u4": "atled"}
    assert _words(studies, "reading.yaml") == {"u1": "AHPLA", "u2": "beta", "u4": "delta"}
    assert out["steps"][2]["counts"]["held"] == 1

    # The task is shared, so a chain over other studies writes its own and none it did not select.
    (keys := studies.parent / "keys.txt").write_text("u4\n")
    other = studies.parent / "other"
    code, out = seqforge(
        "study", "run", "--studies", str(other), "--ceiling-usd", "1", "--keys", str(keys)
    )
    assert code == 0, out
    assert (_words(other, "bounds.yaml"), _words(other, "reading.yaml")) == (
        {"u4": "atled"},
        {"u4": "delta"},
    )


def test_study_run_sends_its_replicate_to_both_passes(
    studies: Path, echo_gateway: FakeGateway
) -> None:
    run = ("study", "run", "--ceiling-usd", "1", "--studies")
    assert seqforge(*run, str(studies))[0] == 0

    # The same study run again in another folder replays; its second replicate is answered fresh.
    for folder, more, hits in (("again", (), (4, 3)), ("second", ("--replicate", "2"), (0, 0))):
        code, out = seqforge(*run, str(studies.parent / folder), *more)
        assert code == 0, out
        assert tuple(out["steps"][i]["cache_hits"] for i in (0, 2)) == hits


#: A ceiling the bounding pass finishes under, with too little left for the reading pass to finish:
#: bounding spends about six cents, and each call holds back five against what is left.
SHARED_CEILING = ("--ceiling-usd", "0.125", "--units-at-once", "1")


def test_study_run_caps_both_passes_with_one_ceiling_and_exits_3_at_it(
    studies: Path, echo_gateway: FakeGateway
) -> None:
    code, out = seqforge("study", "run", "--studies", str(studies), *SHARED_CEILING)

    assert code == 3, out
    bounding, _, reading = out["steps"]
    assert [step["verb"] for step in out["steps"]] == STUDY_STEPS[:3]
    assert (bounding["stopped"], reading["stopped"]) == (None, "ceiling_reached")
    assert reading["ceiling_usd"] == pytest.approx(0.125 - bounding["spent_usd"])
    assert out["spent_usd"] == pytest.approx(bounding["spent_usd"] + reading["spent_usd"])
    assert out["spent_usd"] <= 0.125
    assert not list(studies.glob("*/reading.yaml"))


def test_study_run_resumes_after_a_stop_replaying_every_answered_unit_at_no_cost(
    studies: Path, echo_gateway: FakeGateway
) -> None:
    assert seqforge("study", "run", "--studies", str(studies), *SHARED_CEILING)[0] == 3
    sent = len(echo_gateway.record)

    code, out = seqforge("study", "run", "--studies", str(studies), "--ceiling-usd", "1")

    assert code == 0, out
    bounding, _, reading, _ = out["steps"]
    assert (bounding["cache_hits"], bounding["spent_usd"]) == (4, 0)
    assert reading["cache_hits"] == 1
    rerun = echo_gateway.record[sent:]
    assert all(x.cost_usd == 0 for x in rerun if x.cached)
    assert out["spent_usd"] == pytest.approx(sum(x.cost_usd for x in rerun))
    assert _words(studies, "reading.yaml") == {"u1": "AHPLA", "u2": "beta", "u4": "delta"}
