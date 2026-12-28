"""Compare every claim of the 50 job readings before and after they moved to format 3.

    python scripts/research/reading_format_3/compare.py BEFORE AFTER > changes.tsv

Both are folders of study folders. Each sample's claims are compared with the shared ones applied. A
claim that says the same and only quotes something else is counted. A row is printed for each claim
that says something else, is backed another way or lost a passage against it, and a person confirms
those rows. Any other difference is an error, and the exit code is then 1.
"""

from __future__ import annotations

import sys
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import yaml

NEW = {"rna_type", "sample_mark", "other_species", "parental_copies"}
MARKS = ("quoted", "inferred", "unknown", "na")
SAYS = ("text", "term", "value", "unit", "level", "id", "library")


def load(folder: Path, study: str) -> dict[str, Any]:
    """One study's job reading."""
    text = (folder / study / "job-reading.yaml").read_text(encoding="utf-8")
    reading: dict[str, Any] = yaml.load(text, Loader=yaml.CSafeLoader)
    return reading


def rows(reading: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Each sample's claims, the shared ones included."""
    return {g: {**reading["shared"], **row} for g, row in reading["samples"].items()}


def said(claim: Any) -> str:
    """What a claim says and how it is backed, for a person to read."""
    if not isinstance(claim, dict):
        return str(claim)
    mark = next(mark for mark in MARKS if mark in claim)
    if mark in ("unknown", "na"):
        return f"{mark}: {claim[mark]}"
    return f"{', '.join(f'{k} {claim[k]}' for k in SAYS if k in claim)} ({mark})"


def change(label: str, old: Any, new: Any) -> str:
    """How one claim changed: a kind to count, one to list, or an error."""
    if old == new:
        return "the same"
    if not isinstance(old, dict) or not isinstance(new, dict):
        return "ERROR, no claim"
    if label == "assay":
        return "listed, the technology"
    if "quoted" in old and " dropped: " in str(new.get("unknown")):
        return "listed, a value that its own record does not say"
    against = [set(claim.get("against", ())) for claim in (old, new)]
    rest = [{k: v for k, v in c.items() if k not in ("quoted", "against")} for c in (old, new)]
    if rest[0] != rest[1] or ("quoted" in old) != ("quoted" in new) or against[1] - against[0]:
        return "ERROR, another change"
    return "listed, a passage against it" if against[0] - against[1] else "a quote of its own"


def changes(
    old: Mapping[str, Any], new: Mapping[str, Any]
) -> Iterator[tuple[str, str, str, str, str]]:
    """Each comparison of one study: its kind, the label or field, before, after and the sample."""
    for name in ("study", "models", "read", "read_detail"):
        if old[name] != new[name]:
            yield "listed, the head of the file", name, str(old[name]), str(new[name]), ""
    if old.get("ontology_snapshot") != new.get("ontology_snapshot"):
        yield "another snapshot of the ontologies", "", "", "", ""
    for n, passage in old["passages"].items():
        if new["passages"].get(n) != passage:
            yield "ERROR, an old passage", str(n), str(passage), str(new["passages"].get(n)), ""
    for name in {**old["factors"], **new["factors"]}:
        before, after = old["factors"].get(name), new["factors"].get(name)
        if before != after:
            gone = before and (after is None or set(after["levels"]) < set(before["levels"]))
            kind = "listed, a factor lost a level" if gone else "ERROR, a factor"
            yield kind, name, str(before), str(after), ""
    was, now = rows(old), rows(new)
    if list(was) != list(now):
        yield "ERROR, other samples", "", str(list(was)), str(list(now)), ""
    for g in was:
        if set(now[g]) != set(was[g]) | NEW:
            yield "ERROR, other labels", "", str(sorted(was[g])), str(sorted(now[g])), g
        for label, claim in was[g].items():
            after = now[g].get(label)
            yield change(label, claim, after), label, said(claim), said(after), g


def main(before: Path, after: Path) -> int:
    """Print the rows, and the counts on stderr."""
    counts: Counter[str] = Counter()
    samples: dict[tuple[str, ...], list[str]] = defaultdict(list)
    for study in sorted(path.parent.name for path in before.glob("*/job-reading.yaml")):
        for kind, label, old, new, g in changes(load(before, study), load(after, study)):
            counts[kind] += 1
            if kind.startswith(("listed", "ERROR")):
                samples[(kind, study, label, old, new)].append(g)
    print("change", "study", "label", "before", "after", "samples", sep="\t")
    for row, of in sorted(samples.items()):
        print(*row, " ".join(of), sep="\t")
    for kind, n in sorted(counts.items()):
        print(f"{n:6,} {kind}", file=sys.stderr)
    return int(any(kind.startswith("ERROR") for kind in counts))


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
