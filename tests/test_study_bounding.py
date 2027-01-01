"""The bounding job: a pass of ``study-bounds`` over a store, then ``seqforge study write-bounds``.

Jev is played by liulab-llms's fake gateway, liulab-data's record store by a few links held in
memory, and liulab-paper's paper store by a real tiny store built with :func:`labpaper.build_tiny_store`.
No test reads a real store or calls a model.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import threading
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any, ClassVar

import pytest
import yaml
from labdata.store.model import RELATIONS, Link, Record
from labllm.testing import Price
from labpaper import TinyPaper, build_tiny_store
from typer.testing import CliRunner

import gateway_kit
from seqforge.cli import app
from seqforge.study import bounding, closed
from seqforge.study.bounds import check_bounds

runner = CliRunner()
#: The module shares one pass, so its tests run on one worker.
pytestmark = pytest.mark.xdist_group("study-bounding")

#: A DOI-only preprint (no PMID) linked by GSE95.
PREPRINT_DOI = "10.1101/2024.01.15.575678"
PREPRINT_ID = f"doi:{PREPRINT_DOI}"

#: Every link of the store, as it is stored: from, to, relation, and who stated it.
LINKS = [
    # GSE10's group: one link of each kind away, and records two links away or tied by no kind.
    ("GSE19", "GSE10", "SuperSeries of", "SOFT"),
    ("GSE19", "GSE11", "SuperSeries of", "SOFT"),
    ("GSE10", "PRJNA10", "BioProject", "SOFT"),
    ("GSE12", "PRJNA10", "BioProject", "SOFT"),
    ("PRJNA90", "PRJNA10", "umbrella of", "BioProject XML"),
    ("PRJNA90", "PRJNA13", "umbrella of", "BioProject XML"),
    ("GSE13", "PRJNA13", "BioProject", "SOFT"),
    ("GSE10", "PMID:100", "PubMed", "SOFT"),
    ("GSE14", "PMID:100", "PubMed", "SOFT"),
    ("GSE14", "PMID:200", "PubMed", "SOFT"),
    ("GSE15", "PMID:200", "PubMed", "SOFT"),  # two links away, through GSE14's own paper
    ("GSE10", "GSE16", "Reanalyzed by", "SOFT"),
    ("PRJNA10", "PMID:300", "PubMed", "BioProject XML"),  # a paper only a BioProject links
    ("GSE17", "PMID:300", "PubMed", "SOFT"),
    ("GSE10", "PMID:5", "PubMed", "BioProject XML"),  # a placeholder id
    ("GSE18", "PMID:5", "PubMed", "SOFT"),
    # GSE20: one Series and two papers.
    ("GSE20", "PMID:400", "PubMed", "SOFT"),
    ("GSE20", "PMID:401", "PubMed", "SOFT"),
    # GSE30: a paper that 51 other Series link too.
    *((f"GSE{n}", "PMID:500", "PubMed", "SOFT") for n in range(30, 82)),
    # GSE90 and GSE91: one paper each. GSE92: two papers.
    ("GSE90", "PMID:900", "PubMed", "SOFT"),
    ("GSE91", "PMID:910", "PubMed", "SOFT"),
    ("GSE92", "PMID:920", "PubMed", "SOFT"),
    ("GSE92", "PMID:921", "PubMed", "SOFT"),
    # GSE95: linked to a DOI-only preprint (mixed-case DOI in SOFT normalized to lower case).
    ("GSE95", f"DOI:{PREPRINT_DOI.upper()}", "DOI", "SOFT"),
]

#: Jev's p(yes) for each record, to the question as written and to it reversed; ``None`` leaves
#: the question unanswered.
JEV: dict[str, tuple[float | None, float | None]] = {
    "GSE11": (0.9, 0.1),
    "GSE12": (0.8, 0.2),
    "GSE13": (0.2, 0.9),
    "GSE14": (0.3, 0.7),
    "pmid:100": (0.95, 0.05),
    "pmid:200": (0.1, 0.8),
    "pmid:400": (0.9, 0.1),
    "pmid:401": (0.7, 0.6),  # yes as written, and yes reversed: the two disagree
    "pmid:900": (0.5, 0.8),  # neither as written
    "pmid:910": (0.2, 0.5),  # neither reversed
    "pmid:920": (0.9, None),  # no answer reversed
    "pmid:921": (0.9, 0.1),
    PREPRINT_ID: (0.92, 0.08),
}
#: A record as a question names it.
RECORD = re.compile(r"GSE\d+|pmid:\d+|doi:10\.[^\s/]+/[^\s]+")


class Store:
    """liulab-data's record store, as the job reads it: links from either end, and records."""

    #: The store's marker, whose ``build`` names the build a pass reads.
    settings: ClassVar[dict[str, str]] = {"build": "b1"}

    def links(self, accessions: str | Iterable[str], relation: str | None = None) -> Any:
        wanted = [accessions] if isinstance(accessions, str) else list(accessions)
        found: dict[str, list[Link]] = {a: [] for a in wanted}
        for start, end, forward, source in LINKS:
            if start in found:
                found[start].append(Link(forward, end, source, True))
            if end in found:
                found[end].append(Link(RELATIONS[forward], start, source, False))
        return {a: [k for k in ks if relation in (None, k.relation)] for a, ks in found.items()}

    def open_many(self, accessions: Iterable[str]) -> dict[str, Record]:
        day = dt.date(2026, 1, 1)
        return {
            a: Record(a, "GEO Series", None, day, day, day, _title(a), "", day, tuple(links))
            for a, links in self.links(accessions).items()
        }


def _title(accession: str) -> tuple[tuple[str, str], ...]:
    """A Series record's title field, as the store holds it; GSE12's record has none."""
    return () if accession == "GSE12" else (("Series_title", f"series {accession}"),)


def _tiny_papers(root: Path) -> Path:
    """Real ``labpaper`` store holding all PMID papers plus one DOI-only preprint."""
    pmids = ("100", "200", "400", "401", "500", "900", "910", "920", "921")
    papers = [
        TinyPaper(key=p, title=f"paper {p}", journal="J", abstract="Text.") for p in pmids
    ] + [
        TinyPaper(
            key=PREPRINT_DOI,
            title="Preprint on bioRxiv",
            journal="bioRxiv",
            abstract="Preprint abstract.",
        )
    ]
    return build_tiny_store(root, papers, release_id="papers-r1")


def _jev() -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Plays Jev, answering each question by the record it asks about. The job asks a study's
    questions as written first, then reversed."""
    asked: set[str] = set()
    lock = threading.Lock()

    def answer(form: dict[str, Any]) -> dict[str, Any]:
        with lock:
            reverse = form["description"] in asked
            asked.add(form["description"])
        out = {}
        for name, question in form["questions"].items():
            record = next(r for r in RECORD.findall(question["instructions"]) if r in JEV)
            if (p := JEV[record][reverse]) is not None:
                out[name] = {"noul": p}
        return out

    return answer


@pytest.fixture(scope="module")
def drawn(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Path, dict[str, Any], Any]]:
    """One pass over seven studies, written twice beside the standard set's own files.

    The record store can be opened once: a second open, by the pass or by a unit, fails the pass."""
    import labdata

    opened: list[Store] = []

    def open_once(root: Any = None) -> Store:
        assert not opened, "the record store was opened twice in one pass"
        opened.append(Store())
        return opened[-1]

    here = tmp_path_factory.mktemp("bounding")
    paper_root = _tiny_papers(here / "paper-store")
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(labdata, "open_store", open_once)
        monkeypatch.setenv("LABPAPER_ROOT", str(paper_root))
        gateway_kit.install(monkeypatch, _jev(), prices={closed.JEV.name: Price(0.0, 0.0)})
        monkeypatch.chdir(here)
        (here / "keys.txt").write_text("GSE10\nGSE20\nGSE30\nGSE90\nGSE91\nGSE92\nGSE95\n")
        started = runner.invoke(
            app, ["pass", "start", bounding.KIND_NAME, "--ceiling-usd", "1", "--keys", "keys.txt"]
        )
        assert started.exit_code == 0, started.output
        ran = json.loads(started.stdout)
        counts = ran["counts"]
        assert (counts["settled"], counts["unsettled"], counts["refused"]) == (2, 3, 2)
        assert ran["store_build"] == "b1"
        assert ran["paper_release"] == "papers-r1"

        set_dir = here / "set"
        (set_dir / "GSE10").mkdir(parents=True)
        (set_dir / "GSE10" / "bounds.yaml").write_text("the standard set's own\n")
        write = ["study", "write-bounds", "--out", str(set_dir), "--name", "job-bounds.yaml"]
        written, again = runner.invoke(app, write), runner.invoke(app, write)
        assert (written.exit_code, again.exit_code) == (0, 0), written.output
        yield set_dir, json.loads(written.stdout), json.loads(again.stdout)


def _placed(bounds: dict[str, Any]) -> dict[str, Any]:
    """Each record the bounds place: in or out, and its probability (a kept paper has none)."""
    out: dict[str, Any] = {claim["id"]: ("in", claim["p"]) for claim in bounds["series"]}
    out |= dict.fromkeys(bounds["papers"], ("in", None))
    return out | {claim["id"]: ("out", claim["p"]) for claim in bounds["left_out"]}


def test_a_study_is_its_series_and_every_record_one_link_away_each_placed_by_jev(
    drawn: tuple[Path, dict[str, Any], Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One hop over the four kinds of link, and nothing that a reanalysis, a BioProject's own paper,
    a placeholder paper id or a second hop links. Code keeps the starting Series and leaves the
    SuperSeries out; Jev's answer as written places every other record, and gives its probability.
    The job's file goes beside the standard set's own, which it never overwrites. A text the format
    check rejects is a refusal: it is not written, the others are, and the command exits 3."""
    set_dir, said, again = drawn
    bounds = yaml.safe_load((set_dir / "GSE10" / "job-bounds.yaml").read_text())

    assert check_bounds(bounds) == []
    assert _placed(bounds) == {
        "GSE10": ("in", None),
        "GSE11": ("in", 0.9),
        "GSE12": ("in", 0.8),
        "pmid:100": ("in", None),
        "GSE19": ("out", None),
        "GSE13": ("out", 0.8),
        "GSE14": ("out", 0.7),
        "pmid:200": ("out", 0.9),
    }
    assert bounds["models"] == {
        "bounds": "typesafe/jev-1.14.0",
        "probabilities": "typesafe/jev-1.14.0",
    }
    assert all("inferred" in claim for claim in bounds["series"] + bounds["left_out"])
    assert said["studies"]["GSE10"] == {"ending": "settled", "file": "written"}
    assert again["studies"]["GSE10"]["file"] == "kept the file on disk"
    assert (set_dir / "GSE10" / "bounds.yaml").read_text() == "the standard set's own\n"

    rejected = [{"field": "study", "reason": "rejected"}]
    monkeypatch.setattr(
        bounding, "check_bounds", lambda d: rejected if d["study"] == "GSE10" else []
    )
    other = set_dir.parent / "other"
    refused = runner.invoke(app, ["study", "write-bounds", "--out", str(other)])
    assert (refused.exit_code, sorted(p.parent.name for p in other.glob("*/*"))) == (
        3,
        ["GSE20", "GSE90", "GSE91", "GSE95"],
    ), refused.output


def test_a_doi_only_paper_is_bounded_and_carried_through_with_its_title(
    drawn: tuple[Path, dict[str, Any], Any],
) -> None:
    """A Series linked only by DOI keeps its preprint as ``doi:<lower_doi>`` with its title."""
    set_dir, said, _ = drawn
    bounds = yaml.safe_load((set_dir / "GSE95" / "job-bounds.yaml").read_text())

    assert said["studies"]["GSE95"] == {"ending": "settled", "file": "written"}
    assert check_bounds(bounds) == []
    assert bounds["papers"] == [PREPRINT_ID]
    assert bounds["titles"][PREPRINT_ID] == "Preprint on bioRxiv"


def test_each_placed_record_carries_its_title_copied_from_its_record(
    drawn: tuple[Path, dict[str, Any], Any],
) -> None:
    """Each kept and left-out record's title is copied into the bounds file from its Series record
    or its paper, so the report never reads a store. A record with no title has no entry."""
    set_dir, _, _ = drawn
    bounds = yaml.safe_load((set_dir / "GSE10" / "job-bounds.yaml").read_text())

    assert bounds["titles"] == {
        "GSE10": "series GSE10",
        "GSE11": "series GSE11",
        "pmid:100": "paper 100",
        "GSE19": "series GSE19",
        "GSE13": "series GSE13",
        "GSE14": "series GSE14",
        "pmid:200": "paper 200",
    }


def test_a_study_whose_two_answers_disagree_on_a_record_is_unsettled_and_still_written(
    drawn: tuple[Path, dict[str, Any], Any],
) -> None:
    """Jev says yes to pmid:401 as asked and yes reversed. The study is unsettled, and its file
    places the paper by the answer as written."""
    set_dir, said, _ = drawn
    bounds = yaml.safe_load((set_dir / "GSE20" / "job-bounds.yaml").read_text())

    assert said["studies"]["GSE20"]["ending"] == "unsettled"
    assert "pmid:401" in said["studies"]["GSE20"]["checks_failed"][0]
    assert bounds["papers"] == ["pmid:400", "pmid:401"]


def test_a_pass_reads_one_build_of_the_record_store_and_status_names_it_with_no_store(
    drawn: tuple[Path, dict[str, Any], Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kind opened the stores once, when the pass built it, so every unit read one revision.
    The pass keeps both store_build and paper_release, and status reads them back with no store."""
    import labdata
    import labpaper

    def no_store(root: Any = None, **_kwargs: Any) -> Any:
        raise AssertionError("pass status opened a store")

    monkeypatch.setattr(labdata, "open_store", no_store)
    monkeypatch.setattr(labpaper, "open_paper_store", no_store)
    status = runner.invoke(app, ["pass", "status", bounding.KIND_NAME])

    assert status.exit_code == 0, status.output
    passes = json.loads(status.stdout)["passes"]
    assert [(p["store_build"], p["paper_release"]) for p in passes] == [("b1", "papers-r1")]


def test_a_group_of_more_than_fifty_series_is_refused_and_written_nowhere(
    drawn: tuple[Path, dict[str, Any], Any],
) -> None:
    """GSE30's paper is linked by 51 other Series: the job never reads so large a group, and the
    study ends refused, with the reason, and no file."""
    set_dir, said, _ = drawn

    assert said["studies"]["GSE30"] == {"ending": "refused", "reason": "group too large: 52 Series"}
    assert not (set_dir / "GSE30").exists()


@pytest.mark.parametrize(("study", "paper"), [("GSE90", "pmid:900"), ("GSE91", "pmid:910")])
def test_a_probability_of_exactly_one_half_on_either_asking_leaves_the_study_unsettled(
    drawn: tuple[Path, dict[str, Any], Any], study: str, paper: str
) -> None:
    """Jev's p(yes) of exactly 0.5 is neither yes nor no, so the two askings do not lean the same
    way: as written for GSE90's paper, reversed for GSE91's. The paper is not placed in the study,
    and the file is still written."""
    set_dir, said, _ = drawn
    bounds = yaml.safe_load((set_dir / study / "job-bounds.yaml").read_text())

    assert said["studies"][study]["ending"] == "unsettled"
    assert paper in said["studies"][study]["checks_failed"][0]
    assert bounds["papers"] == []


def test_a_study_where_jev_leaves_a_question_unanswered_is_refused_and_written_nowhere(
    drawn: tuple[Path, dict[str, Any], Any],
) -> None:
    """Jev answers one of GSE92's papers as written and leaves it out reversed: no record is
    placed without both answers, so the study ends refused, naming the paper."""
    set_dir, said, _ = drawn

    assert said["studies"]["GSE92"] == {
        "ending": "refused",
        "reason": "Jev gave no answer about pmid:920",
    }
    assert not (set_dir / "GSE92").exists()
