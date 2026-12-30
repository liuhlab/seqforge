"""The rule that gives a library its verdict, through ``verdict_for``.

Each case has the facts of one library and the whole answer. The answers were written by hand, from
the two pages that state the rule and from the cases that those pages leave out.
"""

from __future__ import annotations

import re
from functools import cache
from itertools import combinations, product
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from pydantic import ValidationError

from seqforge.study.labels import label_row
from seqforge.verdicts.check import REASONS, check_verdicts
from seqforge.verdicts.rule import DecidingFacts, verdict_for

_DOCS = Path(__file__).resolve().parents[1] / "docs"

HUMAN, MOUSE = "Homo sapiens", "Mus musculus"
WORM, E_COLI = "Caenorhabditis elegans", "Escherichia coli"

BULK = ("bulk-rnaseq",)
TENX_3P_V3 = ("10x-3p-gex-v3", "10x-3p-gex-v3.1")
#: The read layout of the two is the same, so reads that fit one fit both.
TENX_V2 = ("10x-3p-gex-v2", "10x-5p-gex-v2")
RHAPSODY = ("bd-rhapsody-wta",)


class Case(NamedTuple):
    """One library: its facts, its verdict, and each reason with the name or the library it gives."""

    name: str
    facts: dict[str, Any]
    verdict: str
    reasons: dict[str, Any] | None = None


def _facts(
    *assay: str,
    species: str | list[str] = MOUSE,
    reads: tuple[str, ...] | None = None,
    **others: Any,
) -> dict[str, Any]:
    """The facts of a mouse library that is ordinary in all that is not given."""
    return {
        "species": [species] if isinstance(species, str) else species,
        "assay": list(assay),
        # The rule looks at which entries fit, and not at how well.
        "reads": None if reads is None else dict.fromkeys(reads, 0.9),
        **others,
    }


#: The examples of `docs/how-it-works/refusal.md`, each under the first accession of its row.
REFUSAL_PAGE = [
    Case(
        "GSM9703838",
        _facts(
            "10x 3' v3.1",
            sample_mark=["second_library"],
            tag_library="GSM9703840",
            reads=TENX_3P_V3,
        ),
        "refuse",
        {"mark_in_second_library": "GSM9703840"},
    ),
    Case(
        "GSM8797509",
        _facts("10x 3' v3.1", species=HUMAN, sample_mark=["second_library"], reads=TENX_3P_V3),
        "refuse",
        {"mark_in_second_library": None},
    ),
    Case(
        "GSM9703847",
        _facts(
            "10x 3' v4 with feature barcodes and on-chip multiplexing",
            sample_mark=["cell_barcode"],
            reads=("10x-gemx-3p-v4",),
        ),
        "refuse",
        {"mark_in_cell_barcode": None},
    ),
    Case(
        "GSM5945058",
        _facts(
            "SPLiT-seq",
            species=HUMAN,
            rna_type="nuclear",
            sample_mark=["cell_barcode"],
            reads=("splitseq",),
        ),
        "refuse",
        {"mark_in_cell_barcode": None},
    ),
    Case(
        "GSM8098645",
        _facts("10x 3' v3", species=HUMAN, sample_mark=["genotype"], reads=TENX_3P_V3),
        "refuse",
        {"mark_in_genotype": None},
    ),
    Case(
        "GSM5967896",
        _facts("SPLiT-seq", species=HUMAN, rna_type="nuclear", reads=("splitseq",)),
        "process",
    ),
    Case(
        "GSE97461",
        _facts("TRAP-seq", rna_type="ribosome_bound", rna="ribosome bound mRNA", reads=BULK),
        "process",
    ),
    Case("GSE115244", _facts("RNA-Seq", rna_type="nuclear", reads=BULK), "process"),
    Case(
        "GSE97461",
        _facts("ribosome footprinting", rna_type="other", rna="ribosome footprints", reads=BULK),
        "refuse",
        {"technology_not_on_list": "Ribo-seq"},
    ),
    Case(
        "GSM5772947",
        _facts(
            "chromatin-associated RNA-seq", rna_type="other", parental_copies="apart", reads=BULK
        ),
        "refuse",
        {"technology_not_on_list": "chromatin-associated RNA-seq", "parental_copies": None},
    ),
    Case(
        "GSM8436476",
        _facts("10x 5' V(D)J", rna_type="other", rna="TCR", reads=TENX_V2),
        "refuse",
        {"technology_not_on_list": "V(D)J"},
    ),
    Case(
        "GSM9703840",
        _facts(
            "10x 3' v3.1",
            rna_type="tags",
            rna="Cell-multiplexing oligonucleotide (CMO)",
            reads=TENX_3P_V3,
        ),
        "refuse",
        {"tags_only": None},
    ),
    Case(
        "GSM3983984",
        _facts("RNA-Seq", species="Nothobranchius furzeri", reads=BULK),
        "refuse",
        {"species_not_on_list": "Nothobranchius furzeri"},
    ),
    Case(
        "GSE232546",
        _facts("RNA-Seq", parental_copies="apart", reads=BULK),
        "refuse",
        {"parental_copies": None},
    ),
    Case("GSM8406801", _facts("RNA-Seq", species=WORM, reads=BULK), "process"),
    Case(
        "GSM8238055",
        _facts("BD Rhapsody", species=HUMAN, other_species=[MOUSE], reads=RHAPSODY),
        "refuse",
        {"two_species": [HUMAN, MOUSE]},
    ),
    Case("GSE202324", _facts("RNA-Seq", reads=BULK), "process"),
    Case(
        "GSM3669614",
        _facts("NASC-seq", species=HUMAN, reads=BULK),
        "refuse",
        {"technology_not_on_list": "NASC-seq"},
    ),
    Case(
        "GSE126954",
        _facts("10X Genomics v2 chemistry", species=WORM, reads=TENX_V2),
        "ask",
        {"technology_unclear": None},
    ),
    Case(
        "GSE222638",
        _facts("RiboTag", "RIP-Seq", rna_type="ribosome_bound", reads=BULK),
        "ask",
        {"technology_unclear": None},
    ),
    Case(
        "GSM3351628",
        _facts("RNA-Seq", species=HUMAN, reads=BULK, reads_unexplained=True),
        "ask",
        {"technology_unclear": None},
    ),
    Case(
        "GSM8446960",
        _facts(
            "BD Rhapsody Express Single-Cell Analysis System",
            species=WORM,
            sample_mark="unknown",
            reads=RHAPSODY,
        ),
        "ask",
        {"samples_unclear": None},
    ),
    Case(
        "SRR20172077",
        _facts("10x 3' v3", species=WORM, reads=BULK, read_missing="barcodes_only_in_bam"),
        "refuse",
        {"barcodes_only_in_bam": None},
    ),
]

#: The examples of `docs/kb/index.md`. One row there names no study, and two are on both pages.
KB_PAGE = [
    Case("GSE234962", _facts("10x 3' v3", species=WORM, reads=TENX_3P_V3), "process"),
    Case("", _facts("RNA-Seq", reads=BULK), "process"),
    Case(
        "GSE128273",
        _facts(
            "NASC-seq", species=HUMAN, rna_type="other", rna="RNA labelled with 4sU", reads=BULK
        ),
        "refuse",
        {"technology_not_on_list": "NASC-seq"},
    ),
    Case(
        "GSE131351",
        _facts("sci-fate", species=HUMAN, rna_type="other", rna="RNA labelled with 4sU", reads=()),
        "refuse",
        {"technology_not_on_list": "sci-fate"},
    ),
    *(case for case in REFUSAL_PAGE if case.name in ("GSE126954", "GSE222638")),
]


#: What the two pages do not show. Some wordings are made up, such as "FooBar-seq".
EDGES = [
    # What the records leave.
    Case(
        "the records name one line, and nobody looked at the reads", _facts("10x 3' v3"), "process"
    ),
    Case(
        "the records say only RNA-Seq, and nobody looked at the reads",
        _facts("RNA-Seq"),
        "ask",
        {"technology_unclear": None},
    ),
    Case(
        "a wording that no table has",
        _facts("FooBar-seq", reads=BULK),
        "refuse",
        {"technology_not_on_list": "FooBar-seq"},
    ),
    Case(
        "two wordings, and neither is on the list",
        _facts("Drop-seq", "inDrops"),
        "refuse",
        {"technology_not_on_list": "Drop-seq"},
    ),
    Case(
        "filed as RNA-Seq, and the text says NASC-seq",
        _facts("RNA-Seq", "NASC-seq", reads=BULK),
        "refuse",
        {"technology_not_on_list": "NASC-seq"},
    ),
    Case(
        "filed as RNA-Seq, and the text says 10x 3' v3", _facts("RNA-Seq", "10x 3' v3"), "process"
    ),
    Case(
        "one source is more exact than the other",
        _facts("10x Genomics", "10x 5' v2", reads=TENX_V2),
        "process",
    ),
    Case("two versions on one line", _facts("10x 3' v2", "10x 3' v3", reads=TENX_3P_V3), "process"),
    Case(
        "two wordings on two lines",
        _facts("10x 3' v2", "10x 5' v2", reads=TENX_V2),
        "ask",
        {"technology_unclear": None},
    ),
    Case(
        "GSE241718 from its records alone",
        _facts("GEXSCOPE® Single NucleusRNA-seq Kit", "10x Genomics", rna_type="nuclear"),
        "ask",
        {"technology_unclear": None},
    ),
    Case(
        "GSE241718, if its reads fit no line",
        _facts("GEXSCOPE® Single NucleusRNA-seq Kit", "10x Genomics", rna_type="nuclear", reads=()),
        "refuse",
        {"technology_not_on_list": "Singleron GEXSCOPE"},
    ),
    Case(
        "no source names a technology, and the reads fit bulk",
        _facts(reads=BULK),
        "ask",
        {"technology_unclear": None},
    ),
    Case(
        "no source names a technology, and the RNA is small RNA",
        _facts(rna_type="other", rna="small RNA", reads=BULK),
        "refuse",
        {"technology_not_on_list": "small RNA-seq"},
    ),
    Case(
        "the kind of RNA is open",
        _facts("RNA-Seq", rna_type="unknown", reads=BULK),
        "ask",
        {"technology_unclear": None},
    ),
    Case(
        "a kit on the list, with RNA that no line takes",
        _facts(
            "Ovation RNA-Seq System V2",
            species=HUMAN,
            rna_type="other",
            rna="Total extracellular vesicle RNAs",
            reads=BULK,
        ),
        "refuse",
        {"technology_not_on_list": "extracellular vesicle RNA-seq"},
    ),
    Case(
        "the ATAC library of a Multiome kit",
        _facts("10x Multiome", rna_type="na", reads=("10x-multiome-atac",)),
        "process",
    ),
    Case(
        "ATAC-seq of any other kind",
        _facts("ATAC-seq", rna_type="na", reads=BULK),
        "refuse",
        {"technology_not_on_list": "ATAC-seq"},
    ),
    # What the reads change.
    Case(
        "a general 10x name, and the reads fit one line",
        _facts("10x Genomics", reads=TENX_3P_V3),
        "process",
    ),
    Case(
        "the reads fit both 3' v2 and 5' v2, and the records say 5' v2",
        _facts("10x 5' v2", reads=TENX_V2),
        "process",
    ),
    Case(
        "the reads fit another line than the one that the records name",
        _facts("10x 3' v3", reads=BULK),
        "ask",
        {"technology_unclear": None},
    ),
    Case(
        "the same, and the archive has no barcode read",
        _facts("10x 3' v3", reads=BULK, read_missing="read_not_deposited"),
        "refuse",
        {"read_not_deposited": None},
    ),
    Case(
        "the reads fit no line, and the records name 10x 3' v3",
        _facts("10x 3' v3", rna="polyA RNA", reads=()),
        "refuse",
        {"technology_not_on_list": "10x Chromium 3' gene expression"},
    ),
    Case(
        "the reads fit no line, and the records say only RNA-Seq",
        _facts("RNA-Seq", reads=()),
        "refuse",
        {"technology_not_on_list": "unknown"},
    ),
    Case(
        "the reads fit no line, and no source names a technology",
        _facts(rna="polyA RNA", reads=()),
        "refuse",
        {"technology_not_on_list": "unknown"},
    ),
    # The species.
    Case(
        "no source names the species",
        _facts("RNA-Seq", species=[], reads=BULK),
        "ask",
        {"species_unclear": None},
    ),
    Case(
        "the sources name two species, and one is in the table",
        _facts("RNA-Seq", species=[MOUSE, "Mus spretus"], reads=BULK),
        "ask",
        {"species_unclear": None},
    ),
    Case(
        "the sources name two species, and neither is in the table",
        _facts("RNA-Seq", species=["Danio kerri", "Danio choprae"], reads=BULK),
        "refuse",
        {"species_not_on_list": "Danio kerri"},
    ),
    Case(
        "whether a second species is in the library is open",
        _facts("RNA-Seq", other_species="unknown", reads=BULK),
        "ask",
        {"species_unclear": None},
    ),
    Case(
        "a second species is in the library, and no source names the first",
        _facts("RNA-Seq", species=[], other_species=[HUMAN], reads=BULK),
        "ask",
        {"species_unclear": None},
    ),
    Case(
        "a second species is in the library, and the first is not in the table",
        _facts("RNA-Seq", species="Danio kerri", other_species=[MOUSE], reads=BULK),
        "refuse",
        {"species_not_on_list": "Danio kerri", "two_species": ["Danio kerri", MOUSE]},
    ),
    Case(
        "worm with E. coli, Smart-seq3",
        _facts("Smart-seq3", species=WORM, other_species=[E_COLI], reads=("smartseq3",)),
        "process",
    ),
    Case(
        "worm with E. coli, Smart-seq3, and a read is missing",
        _facts(
            "Smart-seq3",
            species=WORM,
            other_species=[E_COLI],
            reads=BULK,
            read_missing="read_not_deposited",
        ),
        "refuse",
        {"read_not_deposited": None},
    ),
    Case(
        "worm with E. coli, bulk",
        _facts("RNA-Seq", species=WORM, other_species=[E_COLI], reads=BULK),
        "refuse",
        {"two_species": [WORM, E_COLI]},
    ),
    Case(
        "worm with E. coli, only scRNA-seq, and nobody looked at the reads",
        _facts("scRNA-seq", species=WORM, other_species=[E_COLI]),
        "ask",
        {"technology_unclear": None},
    ),
    Case(
        "worm with E. coli, the records say 10x, and the reads fit Smart-seq3",
        _facts(
            "scRNA-seq", "10x Genomics", species=WORM, other_species=[E_COLI], reads=("smartseq3",)
        ),
        "refuse",
        {"two_species": [WORM, E_COLI]},
    ),
    Case(
        "human with mouse, Smart-seq3, and the sources differ about which one is its own",
        _facts(
            "Smart-seq3", species=[HUMAN, MOUSE], other_species=[HUMAN, MOUSE], reads=("smartseq3",)
        ),
        "refuse",
        {"two_species": [HUMAN, MOUSE]},
    ),
    Case(
        "human with mouse, bulk, and no source says which one is its own",
        _facts("RNA-Seq", species=[], other_species=[HUMAN, MOUSE], reads=BULK),
        "refuse",
        {"two_species": [HUMAN, MOUSE]},
    ),
    Case(
        "E. coli with worm, Smart-seq3",
        _facts("Smart-seq3", species=E_COLI, other_species=[WORM], reads=("smartseq3",)),
        "refuse",
        {"species_not_on_list": E_COLI},
    ),
    Case(
        "worm in the library, and the sources name E. coli or human as its own species",
        _facts("Smart-seq3", species=[E_COLI, HUMAN], other_species=[WORM], reads=("smartseq3",)),
        "refuse",
        {"two_species": [WORM, E_COLI, HUMAN]},
    ),
    # Marks, parental copies, and several points at once.
    Case(
        "two marks in one library",
        _facts("10x 3' v3.1", sample_mark=["genotype", "second_library"], reads=TENX_3P_V3),
        "refuse",
        {"mark_in_second_library": None, "mark_in_genotype": None},
    ),
    Case(
        "10x Flex",
        _facts("10x GEM-X Flex v2", sample_mark=["sample_barcode"], reads=()),
        "refuse",
        {"technology_not_on_list": "10x Flex"},
    ),
    Case(
        "a pooled plate method that no source names",
        _facts("RNA-Seq", sample_mark=["sample_barcode"], reads=BULK),
        "refuse",
        {"technology_not_on_list": "unknown"},
    ),
    Case(
        "whether the study needs the parental copies apart is open",
        _facts("RNA-Seq", parental_copies="unknown", reads=BULK),
        "ask",
        {"parental_copies_unclear": None},
    ),
    Case(
        "a refusal reason and an open point",
        _facts("NASC-seq", sample_mark="unknown", reads=BULK),
        "refuse",
        {"technology_not_on_list": "NASC-seq"},
    ),
    Case(
        "two open points",
        _facts("10X Genomics v2 chemistry", sample_mark="unknown", reads=TENX_V2),
        "ask",
        {"technology_unclear": None, "samples_unclear": None},
    ),
]


CASES = [*REFUSAL_PAGE, *KB_PAGE, *EDGES]


def _found(facts: dict[str, Any]) -> dict[str, Any]:
    return verdict_for(DecidingFacts(**facts)).model_dump(exclude_unset=True)


@pytest.mark.parametrize(
    "case",
    [
        *(pytest.param(case, id=f"refusal page, {case.name}") for case in REFUSAL_PAGE),
        *(pytest.param(case, id=f"kb page, {case.name or 'no study'}") for case in KB_PAGE),
        *(pytest.param(case, id=case.name) for case in EDGES),
    ],
)
def test_the_facts_of_a_library_give_its_verdict_with_every_reason_that_holds(case: Case) -> None:
    """The rule is what the two pages say, and a refusal names what a person has to ask for."""
    found = _found(case.facts)

    # The caller writes the text of a question, so here a question's reason is empty.
    own = {**REASONS["refuse"], **dict.fromkeys(REASONS["ask"])}
    reasons = [
        (word, {field: name} if (field := own[word]) else {})
        for word, name in (case.reasons or {}).items()
    ]
    assert found["verdict"] == case.verdict
    assert [*found.get("reasons", {}).items()] == reasons, "in the order of the rule page"
    assert found["reads"] == case.facts["reads"]


def test_the_reads_never_undo_a_refusal() -> None:
    """A refusal from the records alone saves the download, so nothing in the reads may change it."""
    unread = {"reads": None, "read_missing": None, "reads_unexplained": False}
    refused = [case for case in CASES if _found(case.facts | unread)["verdict"] == "refuse"]

    assert refused
    assert [case.name for case in refused if _found(case.facts)["verdict"] != "refuse"] == []


@pytest.mark.parametrize(("assay", "entry"), [("RNA-Seq", BULK), ("Smart-seq3", ("smartseq3",))])
def test_the_species_is_asked_for_only_when_an_answer_leads_to_processing(
    assay: str, entry: tuple[str, ...]
) -> None:
    """Every small set of names is tried, because an example shows only a case that someone thought of.

    One species is not in the table, *E. coli* is only in a combined reference, and only the Smart-seq3
    pipeline can use that reference.
    """

    @cache
    def verdict(own: tuple[str, ...], others: tuple[str, ...]) -> str:
        found = _found(_facts(assay, species=[*own], other_species=[*others], reads=entry))
        return str(found["verdict"])

    names = (HUMAN, WORM, E_COLI, "Danio kerri")
    few = [some for size in range(3) for some in combinations(names, size)]
    wrong = []
    for own, others in product(few, few):
        # One name settles the point. One other species and no own is asked about on purpose, because
        # `two_species` needs both names.
        if len(own) == 1 or (not own and len(others) == 1):
            continue
        answers = []
        for one in own or names:
            rest = tuple(name for name in others if name != one)
            # An own species that is also listed as the other one leaves the second to another name.
            seconds = [rest] if rest or not others else [(name,) for name in own if name != one]
            answers += [verdict((one,), second) for second in seconds]
        if verdict(own, others) != ("ask" if "process" in answers else "refuse"):
            wrong.append((own, others, verdict(own, others)))
    assert wrong == []


def test_each_answer_is_an_entry_that_the_verdict_file_takes() -> None:
    """The caller adds the quotes and the text of a question, and changes nothing else."""
    entries = {}
    for number, case in enumerate(CASES):
        entry = _found(case.facts)
        if entry["verdict"] == "process":
            if case.facts["reads"] is None:
                continue  # The caller still has to look at the reads.
            entry["quoted"] = [1]
        for reason in entry.get("reasons", {}).values():
            reason |= {"question": "?"} if entry["verdict"] == "ask" else {"quoted": [1]}
        entries[f"library {number}"] = entry

    file = {
        "format": 1,
        "support_list_hash": "0" * 64,
        "kb_version": "2026.8.8",
        "resolve_version": "2026.12.6",
        "seqforge_version": "2026.7.2",
        "passages": {1: {"record": "each_sample", "field": "Sample_title", "quote": "any words"}},
        "libraries": entries,
    }
    assert check_verdicts(file) == []


def test_every_mark_that_a_reading_can_name_refuses_the_library() -> None:
    """A mark without a reason is an error, so no library that a reading marks so could get a verdict."""
    marks = label_row("sample_mark").words
    assert marks
    for mark in marks:
        assert _found(_facts("10x 3' v3.1", sample_mark=[mark]))["verdict"] == "refuse", mark


@pytest.mark.parametrize(
    "wrong",
    [
        {"rna_type": "wholecell"},
        {"sample_mark": ["second library"]},
        {"parental_copies": "yes"},
        {"read_missing": "bam"},
        {"reads": {"bulk": 0.9}},
        {"assay": "RNA-Seq"},
        {"other_species": MOUSE},
    ],
    ids=str,
)
def test_a_misspelled_word_is_an_error_and_not_a_refusal(wrong: dict[str, Any]) -> None:
    """A word that no field knows would fit no line, and come out as a library to refuse."""
    with pytest.raises(ValidationError, match=next(iter(wrong))):
        DecidingFacts(**{**_facts("RNA-Seq"), **wrong})


def _examples_on(page: str) -> list[tuple[str, str]]:
    """Each row with a verdict in the tables of a page: its first accession, and the verdict."""
    examples = []
    for table in re.findall(r"(?:^\|.*\n)+", (_DOCS / page).read_text(), re.MULTILINE):
        header, _, *rows = (
            [cell.strip() for cell in line.strip("|").split("|")] for line in table.splitlines()
        )
        if "Verdict" not in header:
            continue
        library = header.index("Library" if "Library" in header else "Example")
        for row in rows:
            accession = re.search(r"(?:GSE|GSM|SRR)\d+", row[library])
            examples.append((accession.group() if accession else "", row[header.index("Verdict")]))
    return examples


def _on_the_rule_page(case: Case) -> str:
    """A verdict as its table has it, such as ``refuse, `species_not_on_list` (*Danio kerri*)``."""
    reasons = []
    for word, name in (case.reasons or {}).items():
        field = REASONS["refuse"].get(word)
        if field == "species":
            name = ", ".join(f"*{one}*" for one in ([name] if isinstance(name, str) else name))
        reasons.append(f"`{word}` ({name})" if field in ("technology", "species") else f"`{word}`")
    return f"{case.verdict}, {' and '.join(reasons)}" if reasons else case.verdict


@pytest.mark.repo
def test_the_two_pages_and_the_cases_here_have_the_same_examples() -> None:
    """The pages are the rule, so an example changes on its page and here in one pull request."""
    rule = [
        example for example in _examples_on("how-it-works/refusal.md") if example[1] != "none yet"
    ]

    assert sorted(rule) == sorted((case.name, _on_the_rule_page(case)) for case in REFUSAL_PAGE)
    assert sorted(_examples_on("kb/index.md")) == sorted(
        (case.name, case.verdict) for case in KB_PAGE
    )
