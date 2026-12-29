"""The 22 labels of a reading, one row each: what a label holds and every rule that hangs on it.

The format check, the writer's instructions, Jev's questions, the term lookup and the report's
sample tables all read this table, so a label is added, or the vocabulary of its terms changed, in
one row. A row's ``holds``, ``na`` and ``open`` and the meanings of its ``words`` are what the
writer and Jev read. A label of the study's own, beyond the 22, takes :data:`OWN`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

#: The topics a label is shown under, one sample table each, in the order the report shows them.
Topic = Literal["Assay", "Organism", "Material", "Treatment & time", "Other"]
TOPICS: tuple[Topic, ...] = ("Assay", "Organism", "Material", "Treatment & time", "Other")


@dataclass(frozen=True)
class LabelRow:
    """One label, and what the reading format and the reading job do with it."""

    name: str
    #: What the label holds, as Jev is told; the writer reads it with its words explained.
    holds: str
    #: The sample table the report shows the label in. Every row names one, so a new label
    #: cannot be left without one.
    topic: Topic = field(kw_only=True)
    #: Whether a compile's sample table has a column for it whenever a sample there has a value,
    #: also when every sample shares it, because a person needs to see it next to the counts.
    always_in_table: bool = False
    #: Who writes its values: the writing model lists them, or code writes them on its own.
    written_by: Literal["writer", "code"] = "writer"
    #: Whether its claim may carry a number and a unit.
    number: bool = False
    #: Whether it may be a factor.
    factor: bool = True
    #: Whether its claim may say only which one it is, by an id made up in the file.
    id_alone: bool = False
    #: What the id every claim of it carries names, such as the material; ``None`` when a claim
    #: may carry none.
    id_names: str | None = None
    #: Whether every claim of it is quoted or inferred, never unknown or na.
    always_known: bool = False
    #: Whether its term may be a list: one sample can be given several compounds, and one library
    #: can have two marks or several other species.
    many_terms: bool = False
    #: The vocabulary its terms come from, for a sample of any species not in ``by_species``.
    vocabulary: str | None = None
    #: The vocabulary for a sample of one species, by NCBI Taxonomy id.
    by_species: Mapping[str, str] = field(default_factory=dict)
    #: The words of the format's own its term is one of, which is no ontology id, each with what it
    #: stands for, or nothing when the word says it.
    words: Mapping[str, str] = field(default_factory=dict)
    #: Whether a claim that gives it a value always has a term, because code reads the word. The
    #: word is then enough, and the claim may have no text.
    needs_term: bool = False
    #: What a sample has when no text raises the point: one of ``words``, or ``na``. ``None`` for a
    #: label where silence is a gap, and Jev says which one.
    default: str | None = None
    #: For a label with a default, when a sample's claim is unknown, as Jev is told.
    open: str | None = None
    #: A text, folded to lower case, whose id code maps on its own.
    ids: Mapping[str, str] = field(default_factory=dict)
    #: A text, folded to lower case, whose term code finds by names of its own, the first
    #: whole-text match taken.
    named_by: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    #: An example of a sample it does not apply to, as Jev is told.
    na: str | None = None
    #: A second reason why it does not apply, for a label whose note has to say which one it is.
    na_too: str | None = None

    @property
    def explained(self) -> str:
        """What the label holds, and what each of its words stands for, as the writer is told."""
        meanings = [f"{word} for {means}" for word, means in self.words.items() if means]
        if not meanings:
            return self.holds
        return f"{self.holds}: {'; '.join(meanings)}; na for {self.na}"

    def vocabulary_for(self, taxid: str | None) -> str | None:
        """The vocabulary its terms come from for a sample of species ``taxid``."""
        return self.by_species.get(str(taxid), self.vocabulary)


#: The labels every sample has once the shared claims are applied, in the order the file's check
#: and the writer list them.
LABELS: tuple[LabelRow, ...] = (
    LabelRow(
        "biosample",
        "the piece of material the library was made from",
        topic="Material",
        written_by="code",
        id_alone=True,
        id_names="the material",
    ),
    LabelRow(
        "donor",
        "the person or animal the material came from",
        topic="Material",
        written_by="code",
        id_alone=True,
    ),
    LabelRow(
        "assay",
        "the technology of this library alone, as exactly as the sources name it, such as 10x 3' v3, "
        "QuantSeq, TRAP-seq, Ribo-seq or ChIP-Seq; for ordinary RNA-seq, its kit when that is one for "
        "small amounts of RNA, such as SMARTer or Ovation, and else RNA-Seq, also when they name "
        "another kit, such as TruSeq",
        topic="Assay",
        always_in_table=True,
        vocabulary="efo",
    ),
    LabelRow(
        "rna_type",
        "which RNA went into this one library (the libraries of one experiment, such as gene "
        "expression, sample tags (HTO, CMO), antibody tags (ADT) and V(D)J, share the text of their "
        "protocols, and the title says which of them this one is; the molecule field, such as total "
        "RNA or polyA RNA, speaks against no answer)",
        topic="Assay",
        always_in_table=True,
        words={
            "whole_cell": "all the RNA, or all the polyA RNA, of whole cells or tissue, as in ordinary "
            "RNA-seq, in single-cell RNA-seq and in the input library of a pull-down, with no RNA "
            "labelled, pulled down or picked out",
            "nuclear": "all the RNA, or all the polyA RNA, of isolated nuclei, as in single-nucleus RNA-seq, "
            "also when the record calls it single-cell RNA-seq, or when the technology takes only "
            "nuclei, as 10x Multiome does",
            "ribosome_bound": "mRNA bound to ribosomes, as in TRAP-seq, RiboTag and polysome RNA, and "
            "not ribosome footprints",
            "cell_part": "mRNA of one part of the cell, such as synaptosomes or axons",
            "other": "any other RNA, such as small RNA, ribosome footprints (Ribo-seq), RNA whose reads "
            "mark a position on it (CLIP, CAGE), RNA labelled with 4sU, RNA still on the chromatin, RNA "
            "of extracellular vesicles, or only chosen genes, such as the receptors of T and B cells "
            "(TCR, BCR, V(D)J)",
            "tags": "no RNA of the cells, only tags: a library of sample tags (hashtag, HTO, CMO), of "
            "antibody tags (ADT, CITE-seq, CSP) or of guides (sgRNA, GDO)",
        },
        needs_term=True,
        default="whole_cell",
        open="the text raises another kind of RNA and leaves open whether this library holds it",
        na="a library of DNA, such as ATAC-seq",
    ),
    LabelRow(
        "sample_mark",
        "whether this library holds several samples, and what tells them apart (animals combined on "
        "purpose are one sample, and cells with different guides are several)",
        topic="Assay",
        factor=False,
        many_terms=True,
        words={
            "second_library": "tags sequenced as a library of their own, as in cell hashing (CMO, HTO), "
            "or guides, as in a CRISPR screen",
            "cell_barcode": "a part of the cell barcode, as in SPLiT-seq or on-chip multiplexing (OCM)",
            "genotype": "the reads of each cell's own genes, as when demuxlet or souporcell sorts cells "
            "by their genetic variants, and not that the samples only differ in genotype, such as a "
            "knockout",
            "sample_barcode": "a barcode of its own in the read, as in DRUG-seq or 10x Flex, and not the "
            "index that split a sequencing run into files",
        },
        needs_term=True,
        default="na",
        open="the text names a way to mark samples, such as a tagging kit; no other library holds the "
        "tags, and nothing says whether the files were split by sample",
        na="a library that holds one sample",
        na_too="a library that held several samples, whose files were split by sample",
    ),
    LabelRow(
        "target",
        "what a pull-down enriches: a histone mark or a protein; na for an assay with no "
        "pull-down and for a control library",
        topic="Assay",
        always_in_table=True,
        # The relations already keep samples with different targets apart, and a target has no
        # baseline to compare the others with.
        factor=False,
        na="an assay with no pull-down, or a control library",
    ),
    LabelRow(
        "control_type",
        "the kind of background-control library, such as input or IgG; na for every other library",
        topic="Assay",
        always_in_table=True,
        na="a library that is not a background control",
    ),
    LabelRow(
        "species",
        "the species",
        topic="Organism",
        written_by="code",
        vocabulary="ncbitaxon",
        always_known=True,
    ),
    LabelRow(
        "other_species",
        "every species in the library except the one in species; na when there is no other",
        topic="Organism",
        factor=False,
        many_terms=True,
        vocabulary="ncbitaxon",
        default="na",
        open="the text raises a second species and leaves open whether it is in this library",
        na="a library with one species in it",
    ),
    LabelRow(
        "sex",
        "the sex: female, male, hermaphrodite or mixed",
        topic="Organism",
        words=dict.fromkeys(("female", "male", "hermaphrodite", "mixed"), ""),
    ),
    LabelRow("age", "the age, with a number and a unit", topic="Organism", number=True),
    LabelRow(
        "development_stage",
        "the stage of life, such as embryo, larval stage or adult",
        topic="Organism",
        # A rat stage has no stage list.
        by_species={"9606": "hsapdv", "10090": "mmusdv", "6239": "wbls", "7227": "fbdv"},
        # The mouse's adult stage is named neither: its adult stages share the parent mature stage.
        named_by={"adult": ("adult stage", "adult", "mature stage")},
    ),
    LabelRow(
        "tissue",
        "the tissue or organ",
        topic="Material",
        vocabulary="uberon",
        # C. elegans names its tissues in its own anatomy list.
        by_species={"6239": "wbbt"},
    ),
    LabelRow(
        "cell_type",
        "the cell type",
        topic="Material",
        always_in_table=True,
        vocabulary="cl",
        na="whole tissue with no cell type isolated",
    ),
    LabelRow(
        "cell_line",
        "the cell line",
        topic="Material",
        vocabulary="cellosaurus",
        na="tissue taken from an animal",
    ),
    LabelRow(
        "disease",
        "the disease or disease model, or healthy",
        topic="Material",
        vocabulary="mondo",
        ids={"healthy": "PATO:0000461"},
    ),
    LabelRow("genotype", "the genotype", topic="Organism"),
    LabelRow(
        "strain",
        "the strain",
        topic="Organism",
        always_in_table=True,
        na="a species with no strains, such as human",
    ),
    LabelRow(
        "parental_copies",
        "whether the study counts the two parental copies of each gene apart in this library",
        topic="Organism",
        factor=False,
        words={
            "apart": "a library of a cross whose study does, as for allele-specific expression, and not "
            "a library of one parent strain"
        },
        needs_term=True,
        default="na",
        open="a cross with a wild-derived strain, and the text leaves open whether the study counts "
        "the two copies apart",
        na="a library whose study uses only total counts",
    ),
    LabelRow(
        "treatment",
        "what was applied to the sample: a drug, a diet, a vector, an infection or a procedure",
        topic="Treatment & time",
        many_terms=True,
        vocabulary="chebi",
        na="no treatment applied in the study",
    ),
    LabelRow(
        "dose",
        "how much of the treatment",
        topic="Treatment & time",
        number=True,
        na="no treatment",
    ),
    LabelRow(
        "duration",
        "how long the treatment itself was applied",
        topic="Treatment & time",
        number=True,
        na="no treatment",
    ),
)

#: A label of the study's own, which the writer lists under its own name.
OWN = LabelRow("", "a label of the study's own", topic="Other")

_BY_NAME = {r.name: r for r in LABELS}


def label_row(label: str) -> LabelRow:
    """The row of ``label``; :data:`OWN` for a label of the study's own."""
    return _BY_NAME.get(label, OWN)


def vocabulary(label: str, taxid: str | None) -> str | None:
    """The vocabulary a label's terms come from for a sample of species ``taxid``.

    ``None`` when the label takes no ontology term there: one with no vocabulary, such as a
    genotype or a sex, or a stage of a species with no stage list, such as the rat.
    """
    return label_row(label).vocabulary_for(taxid)


def varies(claims: Sequence[object]) -> bool:
    """Whether a label varies across samples, given each sample's claim on it: whether any two differ.

    A sample with no claim on the label gives ``None``, which differs from every claim, so a label
    some samples lack varies even where the others agree. The join and the report's sample tables
    both ask this. For a label that does not vary, the report has one line, and the join has a
    column only where :attr:`LabelRow.always_in_table` says so.
    """
    return any(claim != claims[0] for claim in claims[1:])
