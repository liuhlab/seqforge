"""Move the 50 job readings of the standard set to format 3, without reading the studies again.

One study is one unit of a pass. The writer lists the values of five labels only: the four that are
new, and ``assay``, which now names the technology as exactly as the sources do. Jev picks each
sample's value, and then finds the line of its own record for each claim that quoted only other
samples' records. Every step and every question is the reading job's own. All other claims keep
their value.

``--studies`` names a folder of study folders that still holds the readings in format 2:

    cd scripts/research/reading_format_3
    python add_labels.py pass start standard-set-format-3 --ceiling-usd 2 --studies BEFORE \
        --keys first-six.txt --task TASK
    python add_labels.py write TASK AFTER

``write`` never overwrites a file, so AFTER holds no job reading of a study that is asked again.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sys
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import yaml
from labllm import Inputs, TaskReader, Unit, UnitKind

from seqforge.cli import app
from seqforge.passes.kinds import KIND_MODULES, Built
from seqforge.store_session import StoreSession
from seqforge.study import reader
from seqforge.study import sources as src
from seqforge.study.labels import LABELS, label_row
from seqforge.study.lists import Label, instructions, snake
from seqforge.study.reading import BIOSAMPLE_ACCESSION, FORMAT

NAME = "standard-set-format-3"
JOB_READING = "job-reading.yaml"
FIVE = ("assay", "rna_type", "sample_mark", "other_species", "parental_copies")

ONLY_FIVE = f"""
This study has a reading already, and only these labels are missing from it: {", ".join(FIVE)}.
Give "labels" these five keys and no other, and list every value of each label there. That holds for a
label that the study varied on purpose too: no list of levels says its values here. Leave "factors",
"extra_labels", "materials" and "donors" empty.
"""


def _merged(u: Unit, ontology: reader.Ontology) -> dict[str, Any]:
    """The unit's answer: its old reading with five labels written anew, and what was asked."""
    sources, old = u.inputs.data["sources"], u.inputs.data["reading"]
    listed, answers = reader._write_lists(
        u, u.inputs.data["writer_text"], instructions([]) + ONLY_FIVE
    )
    for factor in listed.factors:
        if (name := snake(factor.label)) in FIVE:
            listed.labels.setdefault(name, Label()).values += factor.levels
    listed.factors, listed.extra_labels, listed.materials, listed.donors = [], {}, [], []
    lists = reader._tidy(listed, set(old["samples"]))
    lists.labels = {name: lists.labels[name] for name in FIVE}
    if not lists.labels["assay"].values:
        u.refuse("no_assay", "the writer listed no technology, and every library has one")
    unanswered: list[str] = []
    said = reader._claim_labels(u, ontology, sources, lists, [], {}, "", unanswered)

    # An old passage keeps its number, and a new one takes the next.
    passages = reader._Passages()
    for passage in old["passages"].values():
        passages.number(passage)
    moved = {n: passages.number(passage) for n, passage in said.passages.by_number.items()}
    rows = {}
    for g, row in old["samples"].items():
        claims = copy.deepcopy({**old["shared"], **row})
        claims.pop(BIOSAMPLE_ACCESSION, None)
        level = claims["assay"].get("level")
        claims |= {label: _renumbered(said.rows[g][label], moved) for label in FIVE}
        if level is not None and "text" in claims["assay"]:
            claims["assay"]["level"] = level
        rows[g] = _in_order(claims, old["factors"])
    own = reader._quote_own_records(u, sources, rows, passages, unanswered)

    factors = {}
    for label, factor in old["factors"].items():
        at = {row[label].get("level") for row in rows.values()}
        if levels := [name for name in factor["levels"] if name in at]:
            baseline = factor["baseline"] if factor["baseline"] in levels else None
            factors[label] = {**factor, "levels": levels, "baseline": baseline}
    _find_snapshots(u, ontology, rows, said.terms)
    shared = reader._share(rows)
    accessions = src.biosample_accessions(sources)
    reading = {
        "format": FORMAT,
        "study": old["study"],
        "models": {"reading": reader.WRITER_ROLE, "probabilities": reader.JEV_ROLE},
        "read": reader._read_what(sources),
        "read_detail": reader._read_detail(sources),
        "ontology_snapshot": reader._snapshot(rows, shared, said.terms, ontology.date),
        "passages": passages.by_number,
        "factors": factors,
        "shared": shared,
        "samples": {
            g: {BIOSAMPLE_ACCESSION: accessions[g], **row} if g in accessions else row
            for g, row in rows.items()
        },
    }
    if problems := reader.reading_problems(reading):
        u.refuse("reading_format", "; ".join(f"{p['field']}: {p['reason']}" for p in problems[:10]))
    notes = {"writer_answers": answers, **said.counts, **own}
    return {"reading": reading, "askings": [], "unanswered": unanswered, "notes": notes}


def _renumbered(claim: Mapping[str, Any], moved: Mapping[int, int]) -> dict[str, Any]:
    marks = {k: [moved[n] for n in claim[k]] for k in ("quoted", "see", "against") if k in claim}
    return {**claim, **marks}


def _in_order(claims: Mapping[str, Any], factors: Mapping[str, Any]) -> dict[str, Any]:
    """A sample's claims in the order that the reading job writes them."""
    first = ("biosample", "donor", "species", *factors, *(row.name for row in LABELS))
    return {label: claims[label] for label in dict.fromkeys([*first, *claims]) if label in claims}


def _find_snapshots(
    u: Unit, ontology: reader.Ontology, rows: Mapping[str, Any], terms: Any
) -> None:
    """Look up each id that came with the old reading, so that the file names today's snapshots."""
    for row in rows.values():
        for label, claim in row.items():
            for term in [] if label_row(label).words else reader._terms_of(claim):
                if term in terms.snapshots:
                    continue
                if (live := reader._live(ontology, term)) is None:
                    u.refuse("ontology_id", f"the ontology store holds no live term {term}")
                terms.snapshots[term] = live.snapshot


def _build(folder: Path) -> Built:
    """The reading job over the same stores, with each study's old reading beside its sources."""
    session = StoreSession.open(papers=True, ontology=True, kind_name=NAME)
    assert session.ontology is not None
    ontology = session.ontology
    job = reader.reading_kind(session.store, session.papers, folder=folder, ontology=ontology)

    def load(key: str) -> Inputs:
        inputs = job.load(key)
        text = (folder / key / JOB_READING).read_text(encoding="utf-8")
        tag = hashlib.sha256(f"{inputs.tag}\n{text}".encode()).hexdigest()[:16]
        old = yaml.load(text, Loader=yaml.CSafeLoader)
        return Inputs({**inputs.data, "reading": old}, tag=tag)

    kind = UnitKind(
        name=NAME,
        version="2026.12.0",
        roles=job.roles,
        load=load,
        run=lambda u: _merged(u, ontology),
        answer_schema=reader.ANSWER_SCHEMA,
        answer_checks=(reader.all_answered,),
    )
    return Built(
        kind,
        store_build=session.store_build,
        paper_release=session.paper_release,
        close=session.close,
    )


KIND = replace(reader.KIND, name=NAME, build=_build)

if __name__ == "__main__":
    if sys.argv[1] == "write":
        task, out = map(Path, sys.argv[2:])
        said = reader.write_readings(TaskReader(task), NAME, out, JOB_READING)
        print(json.dumps(said, indent=1))
    else:
        KIND_MODULES[NAME] = "__main__"
        app()
