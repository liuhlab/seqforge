"""Print the three lists of new labels that a person confirms, from the 50 job readings in format 3.

    python scripts/research/reading_format_3/lists.py AFTER > lists.tsv

``said`` has each new label whose value is not its default, one row for each study and value, with the
words that the first sample's claim quotes. ``silent`` has each new label at its default although the
sample's own record uses a word of the rule for it. ``assay`` has each wording of a technology, with
the name that the lookup gives it. The records come from the lab's store.
"""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from compare import load, rows, said

from seqforge.kb.support import lookup_technology
from seqforge.store_session import StoreSession
from seqforge.study import sources as src
from seqforge.study.folder import bounds_in
from seqforge.study.labels import label_row

#: The words that raise a label's point in a record. They find a sample to look at, and no more.
WORDS = {
    "rna_type": r"nuclei|nuclear|nucleus|ribosome|ribosomal prof|polysom|\bTRAP\b|small RNA"
    r"|mi(?:cro)?RNA|piRNA|vesicle|exosom|synaptosom|axon|nascent|4sU|\b(?-i:CLIP|CAGE)\b|V\(D\)J"
    r"|hashtag|\bHTO|\bADT|guide RNA|\bs?gRNA|CRISPR",
    "sample_mark": r"hashtag|hashing|\bHTO|\bCMO|multiplex|pooled|\bOCM\b|\bFlex\b|guide RNA"
    r"|\bs?gRNA|CRISPR",
    "other_species": r"xenograft|graft|chimer|spike-?in|co-?cultur",
    "parental_copies": r"hybrid(?!i[sz])|\bF1\b|(?<!par)allel|\bCAST\b|SPRET",
}


def main(after: Path) -> None:
    """Print the rows of the three lists."""
    with StoreSession.open(papers=False) as session:
        store = session.store
        found: dict[tuple[str, ...], list[str]] = defaultdict(list)
        words: dict[tuple[str, ...], str] = {}
        key: tuple[str, ...]
        for path in sorted(after.glob("*/job-reading.yaml")):
            study = path.parent.name
            reading = load(after, study)
            sources = src.read_sources(store, None, bounds_in(after, study))
            records = {s.id: src.sample_lines(s) for s in sources.samples}
            for g, row in rows(reading).items():
                for label, raised in WORDS.items():
                    claim = row[label]
                    if _is_default(label, claim):
                        text = " ".join(value for _, value in records[g])
                        hits = {
                            hit.group().lower() for hit in re.finditer(raised, text, re.IGNORECASE)
                        }
                        if hits and not _is_tags(row):
                            found[("silent", study, label, ", ".join(sorted(hits)))].append(g)
                        continue
                    key = ("said", study, label, said(claim))
                    found[key].append(g)
                    quotes = [reading["passages"][n]["quote"] for n in claim.get("quoted", [])]
                    words.setdefault(key, " | ".join(quotes))
                wording = row["assay"].get("text") or said(row["assay"])
                name = lookup_technology(wording)
                key = ("assay", "", wording, name.name)
                found[key].append(g)
                studies = words.setdefault(key, f"in {name.found_in}:")
                words[key] = studies if study in studies else f"{studies} {study}"
    print("list", "study", "label or wording", "value or name", "n", "first", "words", sep="\t")
    for key, of in sorted(found.items()):
        print(*key, len(of), of[0], words.get(key, ""), sep="\t")


def _is_default(label: str, claim: Mapping[str, Any]) -> bool:
    default = label_row(label).default
    return "na" in claim if default == "na" else claim.get("term") == default


def _is_tags(row: Mapping[str, Any]) -> bool:
    """A tag library, which is refused for that and marks no samples of its own."""
    return bool(row["rna_type"].get("term") == "tags")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
