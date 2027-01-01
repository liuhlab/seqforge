"""The reading job: a pass of ``study-reading`` over a store, then ``seqforge study write-reading``.

The writer and Jev are played by liulab-llms's fake gateway, liulab-data's record store by a few
records held in memory, liulab-paper's paper store by :func:`labpaper.build_tiny_store`, and its
ontology store by a tiny one built with liulab-data's own writer. No test reads a real store, calls
a model or searches a real ontology.
"""

from __future__ import annotations

import datetime as dt
import gc
import json
import os
import re
import socket
import time
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, ClassVar

import pytest
import yaml
from labdata.ontology import SnapshotData, SourceTerm, build_tiny_store
from labdata.store.model import Link, Record
from labllm import Task
from labllm.testing import FakeGateway, Price
from labpaper import TinyFile, TinyPaper
from labpaper import build_tiny_store as build_tiny_paper_store
from typer.testing import CliRunner

import gateway_kit
from seqforge.cli import app
from seqforge.study import bounding, closed, reader
from seqforge.study.lists import guide_text
from seqforge.study.reading import check_reading, read_reading
from seqforge.study.relations import relations

runner = CliRunner()
#: The module shares one pass, so its tests run on one worker.
pytestmark = pytest.mark.xdist_group("study-reader")

_MOUSE = {"Sample_organism_ch1": "Mus musculus", "Sample_taxid_ch1": "10090", "Sample_type": "SRA"}


#: A record that lists a second species.
_TWO_SPECIES = {
    "Sample_organism_ch1": ["Mus musculus", "Homo sapiens"],
    "Sample_taxid_ch1": ["10090", "9606"],
}


def _sample(title: str, source: str, strategy: str, *chars: str) -> dict[str, Any]:
    return {
        **_MOUSE,
        "Sample_title": title,
        "Sample_source_name_ch1": source,
        "Sample_library_strategy": strategy,
        "Sample_characteristics_ch1": list(chars),
    }


#: Every Series and sample record of the store, by accession, each field with its values.
SERIES = {
    "GSE10": {
        "Series_title": "Liver of young and old mice",
        "Series_overall_design": "RNA-seq of young and old mouse livers",
    },
    "GSE20": {
        "Series_title": "H3K4me3 in liver",
        "Series_overall_design": "ChIP-seq of H3K4me3 and input",
    },
    "GSE30": {"Series_title": "A study the writer cannot list"},
    "GSE40": {"Series_title": "Brain of vehicle and drug mice"},
    "GSE50": {
        "Series_title": "Brain of vehicle and drug mice",
        "Series_overall_design": "Drug or vehicle",
    },
    "GSE60": {"Series_title": "Liver of 26 mouse strains"},
    "GSE70": {"Series_title": "Intestine of a mouse and a worm"},
    "GSE80": {"Series_title": "Liver of wild type and knockout mice"},
    "GSE90": {"Series_title": "Liver of fed and fasted mice"},
    "GSE100": {"Series_title": "Pooled cells, their hashtags, and single mice"},
    "GSE110": {"Series_title": "Brain of fed, fasted and refed mice"},
    "GSE120": {"Series_title": "Mouse brain with human cells"},
    "GSE130": {"Series_title": "Cells and nuclei of one brain, and the tags of the cells"},
    "GSE140": {
        "Series_title": "Liver of female mice from a preprint",
        "Series_overall_design": "RNA-seq of mouse liver reported in a DOI-only preprint",
    },
    "GSE150": {
        "Series_title": "Multiome, CITE-seq and two cohorts of mouse brain",
        "Series_overall_design": "Cohort 1 mice were sequenced on Illumina and ONT; cohort 2 is independent",
    },
}
SAMPLES = {
    "GSE10": {
        "GSM11": _sample("liver young 1", "liver", "RNA-Seq", "age: 2 months"),
        "GSM12": _sample("liver young 2", "liver", "RNA-Seq", "age: 2 months"),
        "GSM13": _sample("liver old 1", "liver", "RNA-Seq", "age: 24 months"),
        "GSM14": {**_sample("liver array", "liver", "", "age: 2 months"), "Sample_type": "RNA"},
    },
    "GSE20": {
        "GSM21": _sample("input liver rep1", "liver", "ChIP-Seq", "antibody: none (input)"),
        "GSM22": _sample("H3K4me3 liver rep1", "liver", "ChIP-Seq", "antibody: H3K4me3"),
        "GSM23": _sample("input liver rep2", "liver", "ChIP-Seq", "antibody: none (input)"),
        "GSM24": _sample("H3K4me3 liver rep2", "liver", "ChIP-Seq", "antibody: H3K4me3"),
    },
    "GSE30": {"GSM31": _sample("brain 1", "brain", "RNA-Seq")},
    "GSE40": {
        "GSM41": _sample("brain 1", "brain", "RNA-Seq"),
        "GSM42": _sample("brain 2", "brain", "RNA-Seq"),
    },
    "GSE50": {
        "GSM51": _sample("brain vehicle", "brain", "RNA-Seq", "treatment: vehicle"),
        "GSM52": _sample("brain drug", "brain", "RNA-Seq", "treatment: drug"),
    },
    "GSE60": {"GSM61": _sample("liver", "liver", "RNA-Seq")},
    "GSE70": {
        "GSM71": _sample("mouse gut", "intestine", "RNA-Seq"),
        "GSM72": {
            **_sample("worm gut", "intestine", "RNA-Seq"),
            # No organism written: the species is named from the taxonomy id alone.
            "Sample_organism_ch1": [],
            "Sample_taxid_ch1": "6239",
        },
    },
    "GSE80": {
        "GSM81": _sample("liver wild type", "liver", "RNA-Seq", "genotype: wild type"),
        "GSM82": _sample("liver knockout", "liver", "RNA-Seq", "genotype: knockout"),
    },
    "GSE90": {
        "GSM91": _sample("liver fed", "liver", "RNA-Seq", "diet: fed"),
        "GSM92": _sample("liver fasted 1", "liver", "RNA-Seq", "diet: fasted"),
        "GSM93": _sample("liver fasted 2", "liver", "RNA-Seq", "diet: fasted"),
    },
    "GSE100": {
        "GSM101": _sample("pooled cells, lane 1", "brain", "RNA-Seq"),
        "GSM102": _sample("hashtags, lane 1", "brain", "RNA-Seq"),
        "GSM103": {
            **_sample("one mouse, sorted", "brain", "RNA-Seq"),
            "Sample_data_processing": "reads of nuclei, introns counted too",
        },
        "GSM104": {
            **_sample("one mouse, cells", "brain", "RNA-Seq"),
            "Sample_molecule_ch1": "polyA RNA",
        },
        "GSM105": _sample("two mice, multiplexing kit", "brain", "RNA-Seq"),
        "GSM106": _sample("pooled cells, second day", "brain", "RNA-Seq"),
        "GSM107": _sample("antibody tags, lane 1", "brain", "RNA-Seq"),
        "GSM108": _sample("antibody tags, second day", "brain", "RNA-Seq"),
        "GSM109": _sample("guides, lane 1", "brain", "RNA-Seq"),
        "GSM110": _sample("cells stained with hashtag oligos", "brain", "RNA-Seq"),
        "GSM114": _sample("unsorted cells, lane 1", "brain", "RNA-Seq"),
        "GSM115": _sample("cells, third day", "brain", "RNA-Seq"),
        "GSM116": _sample("cells, fourth day", "brain", "RNA-Seq"),
        "GSM117": _sample("cells, fifth day", "brain", "RNA-Seq"),
    },
    "GSE110": {
        "GSM111": _sample("brain 1", "whole brain", "RNA-Seq", "diet: fed"),
        "GSM112": _sample("brain 2", "all of the brain", "RNA-Seq", "diet: fasted"),
        "GSM113": _sample("brain 3", "cerebellum", "RNA-Seq"),
    },
    "GSE120": {
        "GSM121": {**_sample("graft", "brain", "RNA-Seq"), **_TWO_SPECIES},
        "GSM122": {**_sample("graft, human cells removed", "brain", "RNA-Seq"), **_TWO_SPECIES},
        "GSM123": _sample("with human astrocytes", "brain", "RNA-Seq"),
        "GSM124": _sample("no graft, hashed cells", "brain", "RNA-Seq"),
    },
    "GSE130": {
        "GSM131": _sample("brain with human and rat cells, lane 1", "brain", "RNA-Seq"),
        "GSM132": _sample("nuclei, lane 2", "brain", "RNA-Seq"),
        # A record with no title: the library can be named, and its title not quoted.
        "GSM133": {**_sample("", "hashtags of lane 1", "RNA-Seq"), "Sample_title": []},
        "GSM134": _sample("small RNA, lane 3", "brain", "RNA-Seq"),
        "GSM135": _sample("ribosome footprints, lane 4", "brain", "RNA-Seq"),
        "GSM136": _sample("brain with human cells, lane 5", "brain", "RNA-Seq"),
        "GSM137": _sample("brain with human and maybe rat cells, lane 6", "brain", "RNA-Seq"),
        "GSM138": _sample("brain with chicken cells, lane 7", "brain", "RNA-Seq"),
    },
    "GSE140": {
        "GSM141": _sample("liver female 1", "liver", "RNA-Seq"),
        "GSM142": _sample("liver female 2", "liver", "RNA-Seq"),
    },
    "GSE150": {
        "GSM151": _sample("donor 7 cortex Multiome GEX", "cortex", "RNA-Seq", "donor id: 7"),
        "GSM152": _sample("donor 7 cortex Multiome ATAC", "cortex", "ATAC-seq"),
        "GSM153": _sample("donor 7 cortex CITE-seq", "cortex", "RNA-Seq", "donor id: 7"),
        "GSM154": _sample("8m rep 2 Illumina", "brain", "RNA-Seq"),
        "GSM155": _sample("8m rep 2 ONT", "brain", "RNA-Seq"),
        "GSM156": _sample("6m rep 1 cohort 2", "brain", "RNA-Seq"),
        "GSM157": _sample("12m rep 3 Illumina", "brain", "RNA-Seq"),
        "GSM158": _sample("12m rep 3 ONT", "brain", "RNA-Seq"),
    },
}
#: The one paper: an abstract, and a full text whose white space differs from the writer's quote.
ARTICLE = (
    b"<article><body><sec><title>Methods</title><p>We used male\n   C57BL/6J mice.</p></sec>"
    b"</body></article>"
)
ABSTRACT = "Livers of young and old mice. The old mice were 22 months of age."
#: A DOI-only preprint (no PMID) with its own JATS XML full text.
PREPRINT_DOI = "10.1101/2024.01.15.575678"
PREPRINT_ID = f"doi:{PREPRINT_DOI}"
PREPRINT_ARTICLE = (
    b"<article><body><sec><title>Methods</title><p>All liver samples came from female "
    b"BALB/c mice.</p></sec></body></article>"
)
PREPRINT_ABSTRACT = "Single-tissue liver RNA-seq from a preprint."
#: The papers each Series links: GSE10 links a PMID, GSE140 links a DOI-only preprint.
PAPER_OF = {"GSE10": ["PMID:100"], "GSE140": [f"DOI:{PREPRINT_DOI}"]}
#: The BioSample each sample record links: GSM11 links one, and GSM12 none.
BIOSAMPLE_OF = {"GSM11": "SAMN00000011"}


class Store:
    """liulab-data's record store, as the reader reads it: Series, their sample links, samples."""

    settings: ClassVar[dict[str, str]] = {}

    def links(self, accessions: Iterable[str], relation: str | None = None) -> dict[str, Any]:
        """Each record's links, as the bounding job follows them from either end."""
        return {
            a: [k for k in self._links(a) if relation in (None, k.relation)] for a in accessions
        }

    def _links(self, accession: str) -> list[Link]:
        if accession in SERIES:
            paper = [
                Link("DOI" if p.startswith("DOI:") else "PubMed", p, "SOFT", True)
                for p in PAPER_OF.get(accession, [])
            ]
            return [*(Link("sample", s, "SOFT", True) for s in SAMPLES[accession]), *paper]
        if accession in BIOSAMPLE_OF:
            return [Link("BioSample", BIOSAMPLE_OF[accession], "SOFT", True)]
        rev_rel = "DOI of" if accession.startswith("DOI:") else "PubMed of"
        return [Link(rev_rel, s, "SOFT", False) for s, ps in PAPER_OF.items() if accession in ps]

    def open_many(self, accessions: Iterable[str]) -> dict[str, Record]:
        day = dt.date(2026, 1, 1)
        out = {}
        for a in accessions:
            fields = SERIES[a] if a in SERIES else next(s[a] for s in SAMPLES.values() if a in s)
            pairs = tuple(
                (name, v)
                for name, vs in fields.items()
                for v in ([vs] if isinstance(vs, str) else vs)
            )
            out[a] = Record(a, "GEO", None, day, day, day, pairs, "", day, tuple(self._links(a)))
        return out


#: The UTC day the module's pass started, the day its ontology search pins the store's snapshots.
PINNED_ON: list[dt.date] = []


def _stores(monkeypatch: pytest.MonkeyPatch, papers_root: Path) -> None:
    """liulab-data's record store and liulab-paper's tiny paper store behind the kind."""
    import labdata

    monkeypatch.setattr(labdata, "open_store", lambda root=None: Store())
    monkeypatch.setenv("LABPAPER_ROOT", str(papers_root))


#: The ontology store: a few terms of each vocabulary the studies need. ChEBI is not held.
VOCABULARIES = [
    SnapshotData(
        "uberon",
        "2026-11-05",
        [
            SourceTerm("UBERON:0002107", "liver"),
            SourceTerm("UBERON:0000160", "intestine"),
        ],
    ),
    # One text, two species: a mouse's intestine is UBERON's, a worm's is WBbt's.
    SnapshotData("wbbt", "2025-08-19", [SourceTerm("WBbt:0005772", "intestine")]),
    # The mouse's adult stage is named neither "adult" nor "adult stage".
    SnapshotData("mmusdv", "2025-01-23", [SourceTerm("MmusDv:0000110", "mature stage")]),
    SnapshotData("efo", "3.96.0", [SourceTerm("EFO:0008896", "RNA-seq")]),
    SnapshotData("pato", "2026-10-01", [SourceTerm("PATO:0000461", "normal")]),
    SnapshotData(
        "ncbitaxon",
        "2026-11-22",
        [
            SourceTerm("NCBITaxon:10090", "Mus musculus"),
            SourceTerm("NCBITaxon:9606", "Homo sapiens"),
            SourceTerm("NCBITaxon:10116", "Rattus norvegicus"),
            SourceTerm("NCBITaxon:9031", "Gallus gallus"),
            SourceTerm("NCBITaxon:9823", "Sus scrofa"),
            SourceTerm("NCBITaxon:6239", "Caenorhabditis elegans"),
        ],
        searchable=False,
    ),
]


def _q(source: str, field: str, text: str) -> dict[str, str]:
    return {"source": source, "field": field, "text": text}


def _values(*values: dict[str, Any]) -> dict[str, Any]:
    return {"values": list(values), "gap": None}


#: What the writer answers for each study.
LISTS: dict[str, dict[str, Any]] = {
    "GSE10": {
        "factors": [
            {
                "label": "age",
                "levels": [
                    {
                        "name": "young",
                        "text": "2 months",
                        "value": 2,
                        "unit": "month",
                        "quote": _q("GSM11", "Sample_characteristics_ch1", "age: 2 months"),
                    },
                    # No sample is at this level, so code drops it.
                    {"name": "middle", "text": "12 months", "value": 12, "unit": "month"},
                    {
                        "name": "old",
                        "text": "24 months",
                        "value": 24,
                        "unit": "month",
                        "quote": _q("GSM13", "Sample_characteristics_ch1", "age: 24 months"),
                        "against": [
                            _q("pmid:100", "abstract", "The old mice were 22 months of age.")
                        ],
                    },
                ],
                "baseline": "young",
                "ordered": True,
                "quote": _q(
                    "GSE10", "Series_overall_design", "RNA-seq of young and old mouse livers"
                ),
            }
        ],
        "labels": {
            "assay": _values(
                {
                    "text": "RNA-Seq",
                    "search": "RNA-seq",
                    "quote": _q("each_sample", "Sample_library_strategy", "RNA-Seq"),
                }
            ),
            "tissue": _values(
                {
                    "text": "liver",
                    "search": "liver",
                    "quote": _q("GSM11", "Sample_source_name_ch1", "liver"),
                }
            ),
            "disease": _values({"text": "healthy", "how": "no disease is named"}),
            "sex": _values(
                {"text": "male", "quote": _q("pmid:100", "Methods", "male C57BL/6J mice")}
            ),
            # A quote the record does not hold: not found, so the claim is inferred.
            "strain": _values(
                {
                    "text": "C57BL/6J",
                    "how": "the paper's mice",
                    "quote": _q("GSE10", "Series_overall_design", "C57BL/6J mice were used"),
                }
            ),
        },
    },
    "GSE20": {
        # The writer makes the target a factor; it is a label, never a factor.
        "factors": [
            {
                "label": "target",
                "levels": [
                    {
                        "name": "H3K4me3",
                        "text": "H3K4me3",
                        "quote": _q("GSM22", "Sample_characteristics_ch1", "antibody: H3K4me3"),
                    }
                ],
            }
        ],
        "labels": {
            "assay": _values(
                {
                    "text": "ChIP-Seq",
                    "samples": ["GSM21", "GSM21", "GSM22", "GSM999"],
                    "quote": _q("each_sample", "Sample_library_strategy", "ChIP-Seq"),
                }
            ),
            "control_type": _values(
                {
                    "text": "input",
                    "quote": _q("GSM21", "Sample_characteristics_ch1", "antibody: none (input)"),
                }
            ),
            "tissue": _values(
                {
                    "text": "liver",
                    "search": "liver",
                    "quote": _q("GSM21", "Sample_source_name_ch1", "liver"),
                }
            ),
        },
        "materials": [
            {
                "samples": ["GSM21", "GSM22"],
                "quote": _q("GSM21", "Sample_title", "liver rep1"),
            },
            {
                "samples": ["GSM23", "GSM24"],
                "quote": _q("GSM23", "Sample_title", "liver rep2"),
            },
        ],
    },
    "GSE40": {"factors": [], "labels": {"tissue": _values({"text": "brain"})}},
    "GSE50": {
        "factors": [
            {
                "label": "treatment",
                "baseline": "vehicle",
                "levels": [
                    {
                        "name": "vehicle",
                        "text": "vehicle",
                        "quote": _q("GSM51", "Sample_characteristics_ch1", "treatment: vehicle"),
                    },
                    {
                        "name": "drug",
                        "text": "drug",
                        "quote": _q("GSM52", "Sample_characteristics_ch1", "treatment: drug"),
                    },
                ],
            }
        ],
        "labels": {"tissue": _values({"text": "brain"})},
    },
    # One more strain than Jev chooses among.
    "GSE60": {
        "factors": [],
        "labels": {"strain": _values(*({"text": f"strain {n}"} for n in range(26)))},
    },
    "GSE70": {
        "factors": [],
        "labels": {
            "tissue": _values({"text": "intestine"}),
            "development_stage": _values({"text": "adult"}),
        },
    },
    "GSE80": {
        "factors": [
            {
                "label": "genotype",
                "baseline": "wild type",
                "levels": [
                    {"name": "wild type", "text": "wild type"},
                    {"name": "knockout", "text": "knockout"},
                ],
            }
        ],
        "labels": {"tissue": _values({"text": "liver"})},
    },
    "GSE90": {
        "factors": [
            {
                "label": "diet",
                "baseline": "fed",
                "levels": [{"name": "fed", "text": "fed"}, {"name": "fasted", "text": "fasted"}],
            }
        ],
        "labels": {"tissue": _values({"text": "liver"})},
    },
    # The nuclei are overlooked, and what the kit was used for is left open.
    "GSE100": {
        "factors": [],
        "labels": {
            "rna_type": _values(
                {
                    "text": "hashtag oligos",
                    "word": "tags",
                    "samples": None,
                    "quote": _q("GSM102", "Sample_title", "hashtags, lane 1"),
                },
                {
                    "text": "antibody tags",
                    "word": "tags",
                    "samples": None,
                    "quote": _q("GSM107", "Sample_title", "antibody tags, lane 1"),
                },
            ),
            "sample_mark": {
                "values": [
                    {
                        "text": "hashtags",
                        "word": "second_library",
                        "quote": _q("GSM102", "Sample_title", "hashtags, lane 1"),
                    }
                ],
                "gap": {
                    "kind": "unknown",
                    "why": "a kit is named, and not whether files were split",
                },
            },
        },
        "donors": [
            {
                "samples": ["GSM103", "GSM104"],
                "how": "same mouse sorted and whole cells",
            }
        ],
    },
    # Each value has one quote, from the record of GSM111, or from GSM112's for its diet.
    "GSE110": {
        "factors": [
            {
                "label": "diet",
                "baseline": "fed",
                "levels": [
                    {
                        "name": "fed",
                        "text": "fed",
                        "quote": _q("GSM111", "Sample_characteristics_ch1", "diet: fed"),
                    },
                    {
                        "name": "fasted",
                        "text": "fasted",
                        "quote": _q("GSM112", "Sample_characteristics_ch1", "diet: fasted"),
                        "against": [_q("GSM111", "Sample_characteristics_ch1", "diet: fed")],
                    },
                    {
                        "name": "refed",
                        "text": "refed",
                        "quote": _q("GSM111", "Sample_characteristics_ch1", "diet: fed"),
                    },
                ],
            }
        ],
        "labels": {
            "tissue": _values(
                {
                    "text": "whole brain",
                    "quote": _q("GSM111", "Sample_source_name_ch1", "whole brain"),
                }
            )
        },
    },
    "GSE120": {
        "factors": [],
        "labels": {
            "other_species": _values(
                {
                    "text": "human astrocytes",
                    "search": "9606",
                    "quote": _q("GSM123", "Sample_title", "with human astrocytes"),
                }
            ),
            "sample_mark": {"values": [], "gap": {"kind": "na", "why": "split with a tool"}},
        },
    },
    # The study varied the kind of RNA, and the writer lists only the level beside the default.
    "GSE130": {
        "factors": [
            {
                "label": "rna_type",
                "baseline": "whole_cell",
                "levels": [
                    {
                        "name": "nuclei",
                        "text": "",
                        "word": "nuclear",
                        "quote": _q("GSM132", "Sample_title", "nuclei, lane 2"),
                    },
                    {
                        "name": "small RNA",
                        "text": "small RNA",
                        "word": "other",
                        "quote": _q("GSM134", "Sample_title", "small RNA, lane 3"),
                    },
                ],
            }
        ],
        "labels": {
            "sample_mark": {
                "values": [
                    {
                        "text": "hashed lanes",
                        "word": "second_library",
                        "quote": _q("GSM132", "Sample_title", "nuclei, lane 2"),
                    }
                ],
                "gap": {"kind": "na", "why": "each lane is one mouse"},
            },
            "other_species": _values(
                {
                    "text": "human and rat cells",
                    "search": ["9606", "10116"],
                    "quote": _q("GSM131", "Sample_title", "human and rat cells"),
                },
                {
                    "text": "chicken and pig cells",
                    "search": ["9031", "9823"],
                    "quote": _q("GSM138", "Sample_title", "with chicken cells"),
                },
            ),
        },
    },
    "GSE140": {
        "factors": [],
        "labels": {
            "assay": _values(
                {
                    "text": "RNA-Seq",
                    "quote": _q("each_sample", "Sample_library_strategy", "RNA-Seq"),
                }
            ),
            "tissue": _values(
                {
                    "text": "liver",
                    "search": "liver",
                    "quote": _q("each_sample", "Sample_source_name_ch1", "liver"),
                }
            ),
            "sex": _values(
                {"text": "female", "quote": _q(PREPRINT_ID, "Methods", "female BALB/c mice")}
            ),
            "strain": _values(
                {"text": "BALB/c", "quote": _q(PREPRINT_ID, "Methods", "female BALB/c mice")}
            ),
        },
    },
    "GSE150": {
        "factors": [],
        "labels": {"tissue": _values({"text": "cortex"}, {"text": "brain"})},
        "materials": [
            {
                "samples": ["GSM153", "GSM152", "GSM151"],
                "quote": [
                    _q("GSM153", "Sample_title", "donor 7 cortex"),
                    _q("GSM151", "Sample_title", "donor 7 cortex Multiome"),
                ],
                "how": "same donor and cortex",
            },
        ],
        "donors": [
            {
                "samples": ["GSM151", "GSM153"],
                "quote": _q("GSM151", "Sample_characteristics_ch1", "donor id: 7"),
            },
            {
                "samples": ["GSM154", "GSM155"],
                "quote": [
                    _q(
                        "GSE150",
                        "Series_overall_design",
                        "Cohort 1 mice were sequenced on Illumina and ONT",
                    ),
                    _q("GSM154", "Sample_title", "8m rep 2"),
                ],
                "how": "cohort 1 rep 2 sequenced on Illumina and ONT",
            },
            {
                "samples": ["GSM157", "GSM158"],
                "quote": _q("GSM157", "Sample_title", "12m rep 3"),
                "how": "cohort 1 rep 3 across platforms",
            },
            {
                "samples": ["GSM154", "GSM156"],
                "how": "same study",
            },
        ],
    },
}

#: Each sample's value texts, as Jev picks them; a label it has none of is na.
_YOUNG = ("2 months", "RNA-Seq", "liver", "healthy", "male", "C57BL/6J")
TRUTH = {
    "GSM11": frozenset(_YOUNG),
    "GSM12": frozenset(_YOUNG),
    "GSM13": frozenset({"24 months", *_YOUNG[1:]}),
    "GSM21": frozenset({"ChIP-Seq", "input", "liver"}),
    "GSM23": frozenset({"ChIP-Seq", "input", "liver"}),
    "GSM22": frozenset({"ChIP-Seq", "H3K4me3", "liver"}),
    "GSM24": frozenset({"ChIP-Seq", "H3K4me3", "liver"}),
    "GSM41": frozenset({"brain"}),
    "GSM42": frozenset({"brain"}),
    "GSM51": frozenset({"vehicle", "brain"}),
    "GSM52": frozenset({"drug", "brain"}),
    "GSM61": frozenset({"strain 0"}),
    "GSM71": frozenset({"intestine", "adult"}),
    "GSM72": frozenset({"intestine"}),
    "GSM81": frozenset({"wild type", "liver"}),
    "GSM82": frozenset({"knockout", "liver"}),
    "GSM91": frozenset({"fed", "liver"}),
    "GSM92": frozenset({"fasted", "liver"}),
    "GSM93": frozenset({"fasted", "liver"}),
    "GSM111": frozenset({"fed", "whole brain"}),
    "GSM112": frozenset({"fasted", "whole brain"}),
    "GSM113": frozenset({"refed", "whole brain"}),
    "GSM141": frozenset({"RNA-Seq", "liver", "female", "BALB/c"}),
    "GSM142": frozenset({"RNA-Seq", "liver", "female", "BALB/c"}),
    "GSM151": frozenset({"cortex"}),
    "GSM152": frozenset({"cortex"}),
    "GSM153": frozenset({"cortex"}),
    "GSM154": frozenset({"brain"}),
    "GSM155": frozenset({"brain"}),
    "GSM156": frozenset({"brain"}),
    "GSM157": frozenset({"brain"}),
    "GSM158": frozenset({"brain"}),
    **{
        f"GSM{n}": frozenset()
        for n in (*range(101, 111), *range(114, 118), *range(121, 125), *range(131, 139))
    },
}
#: What Jev picks where no text of TRUTH answers, by the sample and how the question starts: the
#: first option that holds these words.
PICKS = {
    ("GSM101", "The sample mark"): "hashtags",
    ("GSM101", "Several samples can share"): "GSM102",
    ("GSM101", "Which line of the record"): "Sample_title: pooled cells, lane 1",
    ("GSM102", "The rna type"): "hashtag oligos",
    ("GSM102", "The sample mark"): "hashtags",
    ("GSM103", "The rna type"): "isolated nuclei",
    ("GSM103", "Claim: the rna type"): "Sample_data_processing: reads of nuclei",
    ("GSM104", "The rna type"): "mRNA bound to ribosomes",
    ("GSM104", "Claim: the rna type"): "Sample_molecule_ch1: polyA RNA",
    ("GSM104", "Is another species in"): "yes",
    ("GSM105", "The sample mark"): "nothing says whether the files were split",
    ("GSM106", "The sample mark"): "hashtags",
    ("GSM106", "Several samples can share"): "GSM102",
    ("GSM108", "Claim: the rna type"): "antibody tags, second day",
    ("GSM109", "The rna type"): "hashtag oligos",
    ("GSM109", "Claim: the rna type of `sample` is: hashtag oligos"): "is something else",
    ("GSM109", "Claim: the rna type of `sample` is: no RNA"): "guides, lane 1",
    ("GSM110", "The rna type"): "hashtag oligos",
    ("GSM110", "Claim: the rna type of `sample` is: hashtag oligos"): "cells stained with",
    ("GSM110", "Claim: the rna type of `sample` is: no RNA"): "is something else",
    ("GSM112", "Claim: the tissue"): "all of the brain",
    ("GSM113", "Claim: the tissue"): "something else",
    ("GSM114", "Several samples can share"): "GSM102",
    ("GSM114", "Which line of the record"): "Sample_title: unsorted cells, lane 1",
    ("GSM117", "Several samples can share"): "GSM110",
    ("GSM121", "Is Homo sapiens in"): "yes",
    ("GSM123", "Is Homo sapiens in"): "yes",
    ("GSM124", "The sample mark"): "a library of their own",
    ("GSM124", "Claim: the sample mark"): "hashed cells",
    ("GSM131", "The rna type"): "whole cells or tissue",
    ("GSM131", "The sample mark"): "hashed lanes",
    ("GSM131", "Several samples can share"): "GSM133",
    ("GSM131", "Which line of the record"): "Sample_title: brain with",
    ("GSM131", "Is Homo sapiens in"): "yes",
    ("GSM131", "Is Rattus norvegicus in"): "yes",
    ("GSM132", "The rna type"): "isolated nuclei",
    ("GSM133", "The rna type"): "only tags",
    ("GSM133", "Claim: the rna type"): "hashtags of lane 1",
    ("GSM134", "The rna type"): "small RNA, lane 3",
    ("GSM135", "The rna type"): "small RNA, lane 3",
    ("GSM135", "Claim: the rna type of `sample` is: small RNA"): "is something else",
    ("GSM135", "Claim: the rna type of `sample` is: any other"): "ribosome footprints, lane 4",
    ("GSM136", "Is Homo sapiens in"): "yes",
    ("GSM136", "Claim: the other species"): "brain with human cells, lane 5",
    ("GSM137", "Is Homo sapiens in"): "yes",
    ("GSM137", "Is Rattus norvegicus in"): "leaves open",
    ("GSM138", "Is Gallus gallus in"): "yes",
    ("GSM138", "Is Sus scrofa in"): "yes",
    ("GSM152", "The rna type"): "library of DNA",
}
#: Where Jev spreads its probability, by the sample and how the question starts: the share of each
#: option, the one that Jev picks first.
SHARES = {
    ("GSM106", "The rna type"): {"w_whole_cell": 0.3, "v0": 0.1, "w_tags": 0.2},
    ("GSM107", "The rna type"): {"w_whole_cell": 0.4, "v1": 0.35, "w_tags": 0.25},
    ("GSM108", "The rna type"): {"w_tags": 0.5, "v1": 0.3, "v0": 0.1},
    ("GSM115", "Several samples can share"): {"GSM102": 0.5, "none": 0.4},
    ("GSM116", "Several samples can share"): {"none": 0.34, "GSM102": 0.33, "GSM107": 0.33},
    ("GSM132", "The sample mark"): {"na_too": 0.8, "na": 0.15},
    ("GSM136", "Is Rattus norvegicus in"): {"na": 0.6, "unknown": 0.3, "in": 0.1},
}
#: Jev's p(yes) that the study varied a factor on purpose, asked plain and then negated, by the
#: factor's label; any other factor gets 0.9 and 0.1. Jev says yes to both askings about the GSE50
#: treatment, and exactly 0.5 to the plain asking about the GSE80 genotype.
VARIED = {"treatment": (0.9, 0.8), "genotype": (0.5, 0.1)}
#: The level of each factor Jev calls a study's reference.
BASELINES = ("young", "vehicle", "wild type", "fed", "whole_cell")
#: The samples whose level Jev answers with an option it was not offered, in both askings, and
#: whose tissue it leaves out. Jev's second asking of a sample holds only its levels, and a reply
#: with no answer in it is an outage the engine retries, not an answer.
NO_LEVEL, NO_TISSUE = ("GSM93",), ("GSM92",)


def _writer(form: dict[str, Any]) -> str:
    user = form["messages"][-1]["content"]
    study = re.search(r"=== GEO Series (GSE\d+) ===", user)
    assert study is not None
    key = study.group(1)
    if key == "GSE30":
        return "{the writer's answer, cut off"
    if key == "GSE40" and "could not be used" not in user:
        return f"Here are the lists:\n{json.dumps(LISTS[key])}\nDone."
    if key == "GSE100" and "could not be used" not in user:
        return json.dumps(LISTS[key]).replace('"word": "tags"', '"word": "hashtag oligos"')
    if key == "GSE40":
        return f"Here are the lists {{as asked}}:\n```json\n{json.dumps(LISTS[key])}\n```\nDone."
    return json.dumps(LISTS[key])


def _p_yes(asked: str) -> float | None:
    """Jev's p(yes), by what the question is about; ``None`` leaves it out."""
    if varied := re.match(r"Did the study vary (\w+) on purpose", asked):
        return VARIED.get(varied.group(1), (0.9, 0.1))[0]
    if negated := re.match(r"Is (\w+) \(values: .* only a description", asked, re.DOTALL):
        return VARIED.get(negated.group(1), (0.9, 0.1))[1]
    if ordered := re.match(r"Do the levels of (\w+) ", asked):
        return {"age": 0.9, "diet": None}.get(ordered.group(1), 0.1)
    if "sample mark is hashed lanes" in asked or "RNA of Sus scrofa are in" in asked:
        return 0.1
    if 'GSM153 ("donor 7 cortex CITE-seq")' in asked and "same piece of material" in asked:
        return 0.1
    if 'GSM156 ("6m rep 1 cohort 2")' in asked and "same individual" in asked:
        return 0.1
    if '"12m rep 3"' in asked and "sample records themselves name one individual" in asked:
        return 0.1
    return 0.9


def _choose(
    asked: str, options: dict[str, str], sample: str | None, description: str = ""
) -> tuple[str, float] | None:
    """Jev's pick and its probability, by what the question is about; ``None`` leaves it out."""
    if "is the reference" in asked:
        return next(k for k, v in options.items() if v in BASELINES), 0.9
    if " what about their " in asked:
        return "na", 0.9
    if asked.startswith("Where did each"):
        if "=== GEO Series GSE40 ===" in description:
            return "shared", 0.75
        return "one_each", 0.8
    if asked.startswith("Which ontology term"):
        first = next(iter(options))
        return first, 0.95 if options[first].startswith(("UBERON", "WBbt")) else 0.6
    assert sample is not None
    if sample in NO_LEVEL and re.match(r"Which \w+ does `sample` have\?", asked):
        return "a level not offered", 0.9
    if sample in NO_TISSUE and asked.startswith("What is the tissue of `sample`"):
        return None
    for k, text in options.items():
        if any(
            re.search(rf"(=| is) {re.escape(v)}(, (from|as in) .*)?$", text) for v in TRUTH[sample]
        ):
            return k, 0.9
    for (of, start), words in PICKS.items():
        held = [k for k, text in options.items() if words in text]
        if of == sample and asked.startswith(start) and held:
            return held[0], 0.8
    if "none" in options:
        return "none", 0.7
    return "w_whole_cell" if "w_whole_cell" in options else "na", 0.85


def _jev(form: dict[str, Any]) -> dict[str, Any]:
    named = re.match(r"`sample` is (GSM\d+)\.", form["description"])
    sample = named.group(1) if named else None
    out: dict[str, Any] = {}
    for name, question in form["questions"].items():
        # What a label means comes before the claim that a line of the record has to say.
        asked = question["instructions"][max(question["instructions"].find("Claim: "), 0) :]
        if question["type"] == "noul":
            if (p := _p_yes(asked)) is not None:
                out[name] = {"noul": p}
        elif shares := next(
            (
                of
                for (who, start), of in SHARES.items()
                if who == sample and asked.startswith(start)
            ),
            None,
        ):
            out[name] = {"choice": next(iter(shares)), "probabilities": shares}
        elif picked := _choose(asked, question["criteria"], sample, form["description"]):
            out[name] = {"choice": picked[0], "probabilities": {picked[0]: picked[1]}}
    return out


@pytest.fixture(scope="module")
def ontologies(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The tiny ontology store, built once per module: every test that shares it only reads it."""
    return build_tiny_store(tmp_path_factory.mktemp("ontologies"), VOCABULARIES)


@pytest.fixture(scope="module")
def paper_store(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The tiny ``labpaper`` store, built once per module with a PMID paper and a DOI preprint."""
    return build_tiny_paper_store(
        tmp_path_factory.mktemp("papers"),
        [
            TinyPaper(
                key="100",
                title="Aging liver",
                abstract=ABSTRACT,
                files=(TinyFile(kind="xml", name="100.xml", content=ARTICLE),),
            ),
            TinyPaper(
                key=PREPRINT_DOI,
                title="Preprint liver study",
                abstract=PREPRINT_ABSTRACT,
                files=(TinyFile(kind="xml", name="preprint.xml", content=PREPRINT_ARTICLE),),
            ),
        ],
        release_id="reader-papers-1",
    )


def _serve(
    monkeypatch: pytest.MonkeyPatch, here: Path, ontologies: Path, paper_store: Path
) -> FakeGateway:
    """The stores, the ontology store and the fake gateway behind the commands, run from ``here``."""
    _stores(monkeypatch, paper_store)
    fake = gateway_kit.install(
        monkeypatch,
        lambda form: _writer(form) if form["route"] == "chat" else _jev(form),
        prices={closed.JEV.name: Price(0.0, 0.0), reader.WRITER.name: Price(0.0, 0.0)},
    )
    monkeypatch.setenv("LABDATA_ONTOLOGIES", str(ontologies))
    monkeypatch.chdir(here)
    return fake


def _bounds(key: str) -> str:
    """A bounds file the format check accepts: the one Series, and the papers it links."""
    bounds = {
        "format": 1,
        "study": key,
        "models": {"bounds": None, "probabilities": None},
        "series": [{"id": key, "inferred": "the Series the study was picked by", "p": None}],
        "papers": [p.lower() for p in PAPER_OF.get(key, [])],
        "left_out": [],
        "reason": "The study is its one Series.",
        "passages": {},
    }
    return yaml.safe_dump(bounds)


@pytest.fixture(scope="module")
def read(
    tmp_path_factory: pytest.TempPathFactory, ontologies: Path, paper_store: Path
) -> Iterator[tuple[Path, dict[str, Any], FakeGateway]]:
    """One pass over every study of the store, written beside the folder's own files."""
    here = tmp_path_factory.mktemp("reader")
    set_dir = here / "set"
    for key in SERIES:
        (set_dir / key).mkdir(parents=True)
        (set_dir / key / "bounds.yaml").write_text(_bounds(key))
    (set_dir / "GSE10" / "reading.yaml").write_text("the standard set's own\n")
    with pytest.MonkeyPatch.context() as monkeypatch:
        fake = _serve(monkeypatch, here, ontologies, paper_store)
        (here / "keys.txt").write_text("\n".join(SERIES) + "\n")
        PINNED_ON.append(dt.datetime.now(dt.UTC).date())
        started = runner.invoke(
            app,
            [
                *("pass", "start", reader.KIND_NAME, "--ceiling-usd", "1", "--keys", "keys.txt"),
                *("--studies", str(set_dir)),
            ],
        )
        assert started.exit_code == 0, started.output
        write = [
            "study",
            "write-reading",
            "--out",
            str(set_dir),
            "--name",
            "job-reading.yaml",
        ]
        written = runner.invoke(app, write)
        assert written.exit_code == 0, written.output
        yield set_dir, json.loads(written.stdout)["studies"], fake


def _reading(set_dir: Path, key: str) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((set_dir / key / "job-reading.yaml").read_text())
    assert check_reading(data) == []
    return data


def _sent(fake: FakeGateway) -> list[dict[str, Any]]:
    """Every request the fake gateway answered, as its form."""
    return [e.form for e in fake.record if e.form is not None]


def _first_id(text: str) -> str:
    found = re.search(r"GS[EM]\d+", text)
    assert found is not None
    return found.group(0)


def _claim(reading: dict[str, Any], sample: str, label: str) -> dict[str, Any]:
    claim: dict[str, Any] = {**reading["shared"], **reading["samples"][sample]}[label]
    return claim


def test_a_study_is_read_into_a_reading_that_passes_the_check_beside_the_sets_own(
    read: tuple[Path, dict[str, Any], FakeGateway],
) -> None:
    """The writer lists, Jev picks, code writes a file the format check accepts, beside the set's
    own reading and never over it. Only sequenced samples get a row; a factor level no sample is at
    is dropped; the models are named as the pass ran them. Jev is asked about each sample twice:
    the first asking carries its level and label questions, and the second, with the options
    reversed, its level questions only, because only the level is compared."""
    set_dir, said, fake = read
    reading = _reading(set_dir, "GSE10")
    carried = []
    for form in _sent(fake):
        named = (
            re.match(r"`sample` is (GSM1\d)\.", form["description"])
            if form["route"] != "chat"
            else None
        )
        if named:
            asked = form["questions"].values()
            second = all(next(iter(q["criteria"])) == "na" for q in asked)
            level = re.compile(r"Which \w+ does `sample` have\?")
            kinds = {"level" if level.match(q["instructions"]) else "label" for q in asked}
            carried.append((named.group(1), second, sorted(kinds)))

    assert said["GSE10"] == {"ending": "settled", "file": "written"}
    assert (set_dir / "GSE10" / "reading.yaml").read_text() == "the standard set's own\n"
    assert list(reading["samples"]) == ["GSM11", "GSM12", "GSM13"]
    age = reading["factors"]["age"]
    assert (age["levels"], age["baseline"], age["ordered"]) == (["young", "old"], "young", True)
    assert [_claim(reading, g, "age")["level"] for g in ("GSM11", "GSM12", "GSM13")] == [
        "young",
        "young",
        "old",
    ]
    assert reading["models"] == {
        "reading": "deepseek/deepseek-flash",
        "probabilities": "typesafe/jev-1.14.0",
    }
    assert reading["read"] == ["records", "abstract", "full_text"]
    assert sorted(carried) == [
        (g, second, ["level"] if second else ["label", "level"])
        for g in ("GSM11", "GSM12", "GSM13")
        for second in (False, True)
    ]


def test_a_claim_is_quoted_only_from_a_passage_code_found_and_terms_come_from_a_clear_pick(
    read: tuple[Path, dict[str, Any], FakeGateway],
) -> None:
    """A record quote is found character for character, a paper quote once white space is one
    space; a quote its source does not hold leaves the claim inferred, citing nothing. A passage
    Jev judges to speak against a claim is listed under against. Species is the record's taxonomy
    id, healthy its PATO id, and a searched term is written only for a pick Jev is sure of. The
    file names the snapshot of each vocabulary its ids came from, and the day the store was opened;
    a vocabulary searched for a term not written is not named."""
    set_dir, _, _ = read
    reading = _reading(set_dir, "GSE10")
    passages = reading["passages"]
    cited = {
        label: _claim(reading, "GSM13", label)
        for label in ("age", "sex", "strain", "species", "disease", "tissue", "assay")
    }

    assert passages[cited["age"]["quoted"][0]]["record"] == "GSM13"
    assert passages[cited["age"]["against"][0]] == {
        "paper": "pmid:100",
        "section": "abstract",
        "quote": "The old mice were 22 months of age.",
    }
    assert passages[cited["sex"]["quoted"][0]] == {
        "paper": "pmid:100",
        "section": "Methods",
        "quote": "male C57BL/6J mice",
    }
    assert cited["strain"]["inferred"] == "the paper's mice"
    assert "see" not in cited["strain"]
    assert not any("C57BL/6J mice were used" in p.get("quote", "") for p in passages.values())
    assert cited["species"]["term"] == "NCBITaxon:10090"
    assert passages[cited["species"]["quoted"][0]]["record"] == "each_sample"
    assert cited["disease"]["term"] == "PATO:0000461"
    assert cited["tissue"]["term"] == "UBERON:0002107"
    assert "term" not in cited["assay"]
    assert reading["ontology_snapshot"] == {
        "source": "liulab-data ontology store: ncbitaxon-2026-11-22, pato-2026-10-01, "
        "uberon-2026-11-05",
        "date": PINNED_ON[0],
    }


def test_a_study_whose_two_askings_disagree_is_unsettled_and_still_written(
    read: tuple[Path, dict[str, Any], FakeGateway],
) -> None:
    """Jev says yes both to whether GSE50 varied its treatment on purpose and to the negated
    question. The study is unsettled, and its reading is written. Its treatment's vocabulary,
    ChEBI, is not in the store, so its only ids are the species', and the snapshot names only the
    taxonomy's."""
    set_dir, said, _ = read
    reading = _reading(set_dir, "GSE50")

    assert said["GSE50"]["ending"] == "unsettled"
    assert "factor treatment: varied on purpose" in said["GSE50"]["checks_failed"][0]
    assert reading["factors"]["treatment"]["baseline"] == "vehicle"
    assert reading["ontology_snapshot"] == {
        "source": "liulab-data ontology store: ncbitaxon-2026-11-22",
        "date": PINNED_ON[0],
    }


def test_a_probability_of_exactly_one_half_is_neither_yes_nor_no_and_leaves_the_study_unsettled(
    read: tuple[Path, dict[str, Any], FakeGateway],
) -> None:
    """Jev's p(yes) that GSE80 varied its genotype on purpose is exactly 0.5, and its p(yes) to
    the negated question is 0.1. At 0.5 Jev leans neither way, so the two askings do not agree:
    the study is unsettled. The genotype is not kept as a factor, so it stays a label."""
    set_dir, said, _ = read
    reading = _reading(set_dir, "GSE80")

    assert said["GSE80"]["ending"] == "unsettled"
    assert "factor genotype: varied on purpose" in said["GSE80"]["checks_failed"][0]
    assert reading["factors"] == {}
    assert _claim(reading, "GSM82", "genotype")["text"] == "knockout"


def test_a_question_jev_leaves_unanswered_is_an_unknown_claim_and_leaves_the_study_unsettled(
    read: tuple[Path, dict[str, Any], FakeGateway],
) -> None:
    """Jev answers GSM93's diet with an option it was not offered, in both askings, so neither is
    an answer. Its claim is unknown with no probability, and two missing answers do not agree: the
    study is unsettled, naming the sample.
    GSM92's tissue and whether the diet's levels are ordered, each asked once and left unanswered,
    are named too."""
    set_dir, said, _ = read
    reading = _reading(set_dir, "GSE90")

    assert said["GSE90"]["ending"] == "unsettled"
    assert "GSM93: level of diet" in said["GSE90"]["checks_failed"][0]
    left = said["GSE90"]["checks_failed"][1]
    assert left == "all_answered: Jev left unanswered factor diet: ordered; GSM92: value of tissue"
    assert reading["samples"]["GSM93"]["diet"] == {
        "unknown": "what was read does not say its diet",
        "p": None,
    }


def test_a_broken_writer_answer_is_asked_for_once_more_and_a_second_refuses(
    read: tuple[Path, dict[str, Any], FakeGateway],
) -> None:
    """The writer thinks and is sent no schema, so its JSON is read out of the reply's text by the
    one rule: the whole reply, or its one fenced block. GSE40's first answer sets the object among
    prose with no fence, which the rule does not read; its second fences it among prose, and it is
    read. GSE100's first answer gives a kind of RNA by a word that the reading does not have, and
    code would have nothing to compare. GSE30's writer is cut off twice: the study is refused with
    the reason, and no file is written."""
    set_dir, said, fake = read
    asked = [_first_id(f["messages"][-1]["content"]) for f in _sent(fake) if f["route"] == "chat"]

    assert {key: asked.count(key) for key in ("GSE10", "GSE30", "GSE40", "GSE100")} == {
        "GSE10": 1,
        "GSE30": 2,
        "GSE40": 2,
        "GSE100": 2,
    }
    assert said["GSE40"] == {"ending": "settled", "file": "written"}
    assert said["GSE30"]["ending"] == "refused"
    assert "could not be used twice" in said["GSE30"]["reason"]
    assert not (set_dir / "GSE30" / "job-reading.yaml").exists()


def test_the_pull_down_guide_goes_only_to_a_pull_down_study_and_jev_checks_each_tie(
    read: tuple[Path, dict[str, Any], FakeGateway],
) -> None:
    """GSE20's records name ChIP-Seq, so the writer and Jev get the pull-down guide; no other study
    does. The target stays a label even when the writer makes it a factor. Each control the writer
    ties to a pull-down, by words the titles share, is tied once Jev agrees: one biosample id, and
    so one signal-to-control pair."""
    set_dir, said, fake = read
    guide = guide_text("pull-down.txt")
    with_guide = {
        _first_id(f["messages"][-1]["content"] if f["route"] == "chat" else f["description"])
        for f in _sent(fake)
        if guide in (f["messages"][0]["content"] if f["route"] == "chat" else f["description"])
    }
    reading = _reading(set_dir, "GSE20")
    valid, problems = read_reading(reading)
    assert valid is not None, problems

    assert said["GSE20"]["ending"] == "settled"
    assert {s[:4] for s in with_guide} == {"GSE2", "GSM2"}
    assert reading["factors"] == {}
    assert _claim(reading, "GSM22", "target")["text"] == "H3K4me3"
    assert relations(valid)["signal_to_control"] == [
        {"biosample": "B1", "signal": "GSM22", "control": "GSM21"},
        {"biosample": "B2", "signal": "GSM24", "control": "GSM23"},
    ]


def test_a_study_listing_more_values_than_jev_chooses_among_is_refused_naming_the_label(
    read: tuple[Path, dict[str, Any], FakeGateway],
) -> None:
    """GSE60's writer lists 26 strains, one more than Jev's options hold. No value is cut from
    the options unseen: the study is refused, and the reason names the label and the count."""
    set_dir, said, _ = read

    assert said["GSE60"]["ending"] == "refused"
    assert "strain (26)" in said["GSE60"]["reason"]
    assert not (set_dir / "GSE60" / "job-reading.yaml").exists()


def test_a_term_is_looked_up_in_the_vocabulary_of_each_samples_species(
    read: tuple[Path, dict[str, Any], FakeGateway],
) -> None:
    """GSE70's mouse and worm both have the tissue "intestine". The mouse's term is UBERON's and
    the worm's is WBbt's: a term found for one species is never written for the other. The worm's
    record names no organism, so its species is named from its taxonomy id. The mouse is adult,
    and its stage is MmusDv's mature stage, the parent of its adult stages."""
    set_dir, _, _ = read
    reading = _reading(set_dir, "GSE70")

    assert _claim(reading, "GSM71", "tissue")["term"] == "UBERON:0000160"
    assert _claim(reading, "GSM72", "tissue")["term"] == "WBbt:0005772"
    assert _claim(reading, "GSM71", "development_stage")["term"] == "MmusDv:0000110"
    assert _claim(reading, "GSM72", "species") == {
        "text": "Caenorhabditis elegans",
        "term": "NCBITaxon:6239",
        "inferred": "the record's taxonomy id, named by NCBI Taxonomy",
        "p": None,
    }


def _backed(reading: dict[str, Any], sample: str, label: str) -> dict[str, Any]:
    """A claim with each passage it lists in place of its number, as its record and its words."""
    claim = dict(_claim(reading, sample, label))
    for mark in {"quoted", "see"} & set(claim):
        passages = [reading["passages"][n] for n in claim[mark]]
        claim[mark] = [(p["record"], p["quote"]) for p in passages]
    return claim


_POOLED, _HASHTAGS = ("GSM101", "pooled cells, lane 1"), ("GSM102", "hashtags, lane 1")


@pytest.mark.parametrize(
    ("sample", "label", "claim"),
    [
        pytest.param(
            "GSM105",
            "rna_type",
            {"term": "whole_cell", "inferred": "nothing read says otherwise", "p": 0.85},
            id="silence is the default",
        ),
        pytest.param(
            "GSM103",
            "rna_type",
            {
                "term": "nuclear",
                "quoted": [("GSM103", "reads of nuclei, introns counted too")],
                "p": 0.8,
            },
            id="a word that the writer overlooked is quoted from the sample's own record",
        ),
        pytest.param(
            "GSM104",
            "rna_type",
            {
                "unknown": "ribosome_bound dropped: no line of this sample's record says it",
                "p": 0.7,
            },
            id="an overlooked word that only the molecule field could back is a question",
        ),
        pytest.param(
            "GSM105",
            "sample_mark",
            {"unknown": "a kit is named, and not whether files were split", "p": 0.8},
            id="a point left open is a question, with the writer's reason",
        ),
        pytest.param(
            "GSM101",
            "sample_mark",
            {
                "text": "hashtags",
                "term": "second_library",
                "library": "GSM102",
                "quoted": [_POOLED, _HASHTAGS],
                "p": 0.8,
            },
            id="a mark in a second library names it and quotes the line that ties the two",
        ),
        pytest.param(
            "GSM106",
            "sample_mark",
            {
                "text": "hashtags",
                "term": "second_library",
                "library": "GSM102",
                "inferred": "Jev picked GSM102 as the tag library",
                "see": [_HASHTAGS],
                "p": 0.8,
            },
            id="with no line that ties the two, the mark is inferred",
        ),
        pytest.param(
            "GSM114",
            "sample_mark",
            {
                "term": "second_library",
                "library": "GSM102",
                "quoted": [("GSM114", "unsorted cells, lane 1"), _HASHTAGS],
                "p": 0.8,
            },
            id="a library whose own record names no tags, and whose tag library Jev finds",
        ),
        pytest.param(
            "GSM115",
            "sample_mark",
            {"unknown": "GSM102 may hold tags that tell its samples apart", "p": 0.5},
            id="a tag library that Jev is not sure of is a question",
        ),
        pytest.param(
            "GSM116",
            "sample_mark",
            {"unknown": "a tag library may hold tags that tell its samples apart", "p": 0.66},
            id="several tag libraries that together are likelier than none are a question",
        ),
        pytest.param(
            "GSM117",
            "sample_mark",
            {"unknown": "GSM110 may hold tags that tell its samples apart", "p": 0.8},
            id="a library whose own claim of tags was dropped may still hold them",
        ),
        pytest.param(
            "GSM124",
            "sample_mark",
            {
                "term": "second_library",
                "library": None,
                "quoted": [("GSM124", "no graft, hashed cells")],
                "p": 0.8,
            },
            id="a study with no tag library",
        ),
        pytest.param(
            "GSM102",
            "sample_mark",
            {"na": "a tag library, whose tags mark the samples of another library", "p": 0.8},
            id="the tag library marks no samples of its own",
        ),
        pytest.param(
            "GSM107",
            "rna_type",
            {
                "text": "antibody tags",
                "term": "tags",
                "quoted": [("GSM107", "antibody tags, lane 1")],
                "p": 0.6,
            },
            id="options that give one answer win together, although Jev picks another",
        ),
        pytest.param(
            "GSM106",
            "rna_type",
            {"term": "whole_cell", "inferred": "nothing read says otherwise", "p": 0.3},
            id="a tie goes to the option that Jev picks",
        ),
        pytest.param(
            "GSM108",
            "rna_type",
            {
                "text": "antibody tags",
                "term": "tags",
                "quoted": [("GSM108", "antibody tags, second day")],
                "p": 0.9,
            },
            id="a word that Jev picks alone keeps the likeliest listed text that the record backs",
        ),
        pytest.param(
            "GSM109",
            "rna_type",
            {"term": "tags", "quoted": [("GSM109", "guides, lane 1")], "p": 0.8},
            id="a word that holds for a library whose record does not say the listed text",
        ),
        pytest.param(
            "GSM110",
            "rna_type",
            {
                "unknown": "hashtag oligos dropped: this sample's record says something else",
                "p": 0.8,
            },
            id="a record that has the listed text and not the word",
        ),
        pytest.param(
            "GSM121",
            "other_species",
            {
                "text": "Homo sapiens",
                "term": "NCBITaxon:9606",
                "quoted": [(["GSM121", "GSM122"], "Homo sapiens")],
                "p": 0.8,
            },
            id="a second species that GEO lists is kept",
        ),
        pytest.param(
            "GSM122",
            "other_species",
            {"na": "Homo sapiens: named, but not in this library", "p": 0.85},
            id="a second species that GEO lists and that is not in the library is dropped",
        ),
        pytest.param(
            "GSM104",
            "other_species",
            {
                "unknown": "the text puts another species in this library, and nothing names which",
                "p": 0.8,
            },
            id="a second species that the writer overlooked is a question",
        ),
        pytest.param(
            "GSM123",
            "other_species",
            {
                "text": "human astrocytes",
                "term": "NCBITaxon:9606",
                "quoted": [("GSM123", "with human astrocytes")],
                "p": 0.8,
            },
            id="a second species that only the text names",
        ),
        pytest.param(
            "GSM131",
            "other_species",
            {
                "text": "human and rat cells",
                "term": ["NCBITaxon:9606", "NCBITaxon:10116"],
                "quoted": [("GSM131", "human and rat cells")],
                "p": 0.8,
            },
            id="one value that names two species",
        ),
        pytest.param(
            "GSM136",
            "other_species",
            {
                "text": "Homo sapiens",
                "term": "NCBITaxon:9606",
                "quoted": [("GSM136", "brain with human cells, lane 5")],
                "p": 0.6,
            },
            id="one of the two species that a value names, as sure as that the other is not there",
        ),
        pytest.param(
            "GSM138",
            "other_species",
            {
                "text": "chicken and pig cells",
                "term": ["NCBITaxon:9031", "NCBITaxon:9823"],
                "inferred": "Jev picked it from the values the writer listed",
                "see": [("GSM138", "with chicken cells")],
                "p": 0.8,
            },
            id="a quote that backs one of the two species that a value names",
        ),
        pytest.param(
            "GSM137",
            "other_species",
            {
                "unknown": "Homo sapiens: in this library, and nothing read settles whether "
                "Rattus norvegicus is too",
                "p": 0.8,
            },
            id="a second species is in the library and a third is left open",
        ),
        pytest.param(
            "GSM123",
            "sample_mark",
            {"na": "a library that holds one sample", "p": 0.85},
            id="one sample, although the writer's reason for the study is another",
        ),
        pytest.param(
            "GSM132",
            "sample_mark",
            {
                "na": "a library that held several samples, whose files were split by sample",
                "p": 0.95,
            },
            id="files split by sample",
        ),
        pytest.param(
            "GSM131",
            "sample_mark",
            {
                "text": "hashed lanes",
                "term": "second_library",
                "library": "GSM133",
                "quoted": [("GSM131", "brain with human and rat cells, lane 1")],
                "p": 0.8,
            },
            id="a mark quotes no title that is missing and no passage that does not back it",
        ),
        pytest.param(
            "GSM131",
            "rna_type",
            {
                "term": "whole_cell",
                "level": "whole_cell",
                "inferred": "nothing read says otherwise",
                "p": 0.8,
            },
            id="the default is a level when the study varied the label",
        ),
        pytest.param(
            "GSM132",
            "rna_type",
            {
                "term": "nuclear",
                "level": "nuclei",
                "quoted": [("GSM132", "nuclei, lane 2")],
                "p": 0.8,
            },
            id="a word that the writer gives no text for stands alone",
        ),
        pytest.param(
            "GSM133",
            "rna_type",
            {"term": "tags", "quoted": [("GSM133", "hashtags of lane 1")], "p": 0.8},
            id="a word that is no level of the varied label",
        ),
        pytest.param(
            "GSM135",
            "rna_type",
            {"unknown": "small RNA dropped: this sample's record says something else", "p": 0.8},
            id="a record that has a level's word and not its text",
        ),
    ],
)
def test_the_labels_that_decide_a_refusal_are_asked_of_every_sample(
    read: tuple[Path, dict[str, Any], FakeGateway], sample: str, label: str, claim: dict[str, Any]
) -> None:
    """A wrong default would let through a library that should be refused, and nobody would be
    asked. So Jev is asked about every sample, also for a point that the writer lists nothing on,
    and what it finds needs the sample's own record."""
    set_dir, _, _ = read
    study = next(key for key, samples in SAMPLES.items() if sample in samples)

    assert _backed(_reading(set_dir, study), sample, label) == claim


@pytest.mark.parametrize(
    ("sample", "question", "said"),
    [
        ("GSM103", "lab_rna_type", '"hashtag oligos", from GSM102, "hashtags, lane 1"'),
        (
            "GSM103",
            "lab_rna_type",
            "of antibody tags (ADT, CITE-seq, CSP) or of guides (sgRNA, GDO)",
        ),
        ("GSM13", "lab_assay", "assay is RNA-Seq, from a field that every sample carries"),
        ("GSM24", "lab_assay", 'as in GSM21, "input liver rep1" and GSM22, "H3K4me3 liver rep1"'),
    ],
)
def test_jev_is_told_whose_record_a_listed_word_or_technology_is_from(
    read: tuple[Path, dict[str, Any], FakeGateway], sample: str, question: str, said: str
) -> None:
    """The writer lists values for the whole study, and one often speaks of a few libraries only.
    Told that a study's RNA is hashtag oligos, Jev picked that for its RNA libraries too. So a listed
    word comes with the record it is from, it is also offered alone, for a library with other tags,
    and it is not listed again as a value of the study."""
    _, _, fake = read
    asked = next(
        form
        for form in _sent(fake)
        if form.get("description", "").startswith(f"`sample` is {sample}.")
        and question in form["questions"]
    )

    assert any(text.endswith(said) for text in asked["questions"][question]["criteria"].values())
    assert "rna_type: " not in asked["description"]


@pytest.mark.parametrize(
    ("sample", "question", "title"),
    [
        ("GSM102", "lab_rna_type", "hashtags, lane 1"),
        ("GSM134", "lvl0", "small RNA, lane 3"),
        ("GSM109", "rna_type", "guides, lane 1"),
    ],
)
def test_the_kind_of_rna_is_asked_with_the_title_of_the_sample(
    read: tuple[Path, dict[str, Any], FakeGateway], sample: str, question: str, title: str
) -> None:
    """The libraries of one experiment share the text of their protocols, and often only the title
    says that one holds tags or receptors. With the title in the record alone, Jev took most of them
    for libraries of the cells' RNA, which would be counted as gene expression."""
    _, _, fake = read
    asked = [
        form["questions"][question]["instructions"]
        for form in _sent(fake)
        if form.get("description", "").startswith(f"`sample` is {sample}.")
        and question in form["questions"]
    ]

    assert asked
    assert all(f'The title of `sample` is "{title}".' in text for text in asked)


def test_a_claim_that_quotes_another_sample_gets_the_line_of_its_own_record_that_says_it(
    read: tuple[Path, dict[str, Any], FakeGateway],
) -> None:
    """The writer quotes GSM111 for the tissue, and Jev picks that tissue for GSM112 too. A quote
    about one sample says nothing about another, so GSM112's claim quotes its own words, and the
    value and its probability stay. For the same reason a passage of GSM111 no longer speaks
    against GSM112's diet."""
    set_dir, _, _ = read
    reading = _reading(set_dir, "GSE110")

    assert _backed(reading, "GSM112", "tissue") == {
        "text": "whole brain",
        "quoted": [("GSM112", "all of the brain")],
        "p": 0.9,
    }
    assert "against" not in _claim(reading, "GSM112", "diet")


def test_a_value_that_no_line_of_the_samples_own_record_says_is_unknown_and_its_level_goes_too(
    read: tuple[Path, dict[str, Any], FakeGateway],
) -> None:
    """GSM113's record names another tissue and no diet. Both values are dropped, and the notes
    name them. It was the only refed sample, so refed is no level of the diet any more."""
    set_dir, _, _ = read
    reading = _reading(set_dir, "GSE110")

    assert _claim(reading, "GSM113", "tissue") == {
        "unknown": "whole brain dropped: this sample's record says something else",
        "p": 0.8,
    }
    assert _claim(reading, "GSM113", "diet") == {
        "unknown": "refed dropped: no line of this sample's record says it",
        "p": 0.7,
    }
    assert reading["factors"]["diet"]["levels"] == ["fed", "fasted"]


@pytest.mark.parametrize(("sample", "accession"), [("GSM11", "SAMN00000011"), ("GSM12", None)])
def test_a_rows_biosample_accession_is_copied_from_its_record_and_absent_when_it_links_none(
    read: tuple[Path, dict[str, Any], FakeGateway], sample: str, accession: str | None
) -> None:
    """The compile joins a reading to its samples by BioSample accession, so a row carries the one
    its GEO Sample record links, copied id to id and apart from the ``biosample`` label's made-up
    id. A record that links none leaves the field out: it is never guessed."""
    set_dir, _, _ = read
    reading = _reading(set_dir, "GSE10")
    row = reading["samples"][sample]

    assert row.get("biosample_accession") == accession
    assert "biosample_accession" not in reading["shared"]


@pytest.mark.parametrize(
    ("study", "sample", "label", "claim"),
    [
        pytest.param(
            "GSE150",
            "GSM151",
            "biosample",
            {
                "id": "B1",
                "quoted": [(["GSM151", "GSM152"], "donor 7 cortex Multiome")],
                "p": 0.9,
            },
            id="two Multiome libraries share a material, quoted from their own records",
        ),
        pytest.param(
            "GSE150",
            "GSM152",
            "biosample",
            {
                "id": "B1",
                "quoted": [(["GSM151", "GSM152"], "donor 7 cortex Multiome")],
                "p": 0.9,
            },
            id="the second Multiome library gets the same biosample id",
        ),
        pytest.param(
            "GSE150",
            "GSM153",
            "biosample",
            {
                "id": "B2",
                "inferred": "no text read ties this library's material to another's",
                "p": None,
            },
            id="a CITE-seq library from the same donor and site is kept as a separate material",
        ),
        pytest.param(
            "GSE150",
            "GSM153",
            "donor",
            {
                "id": "D1",
                "quoted": [(["GSM151", "GSM153"], "donor id: 7")],
                "p": 0.9,
            },
            id="libraries whose own records name one donor share a donor id, marked quoted",
        ),
        pytest.param(
            "GSE150",
            "GSM152",
            "donor",
            {
                "id": "D1",
                "inferred": "made from the same material as GSM151",
                "see": [(["GSM151", "GSM153"], "donor id: 7")],
                "p": 0.9,
            },
            id="a library sharing a material with a grouped donor library shares its donor id too",
        ),
        pytest.param(
            "GSE150",
            "GSM155",
            "donor",
            {
                "id": "D2",
                "inferred": "cohort 1 rep 2 sequenced on Illumina and ONT",
                "see": [
                    ("GSE150", "Cohort 1 mice were sequenced on Illumina and ONT"),
                    (["GSM154", "GSM155"], "8m rep 2"),
                ],
                "p": 0.9,
            },
            id="a donor pair combining the Series design with an exclusive replicate quote stays inferred",
        ),
        pytest.param(
            "GSE150",
            "GSM158",
            "donor",
            {
                "id": "D4",
                "inferred": "cohort 1 rep 3 across platforms",
                "see": [(["GSM157", "GSM158"], "12m rep 3")],
                "p": 0.9,
            },
            id="a donor pair citing only a replicate label that Jev says is no individual id stays inferred",
        ),
        pytest.param(
            "GSE150",
            "GSM156",
            "donor",
            {
                "id": "D3",
                "inferred": "Jev judged each library to come from its own individual",
                "p": 0.8,
            },
            id="a remaining library whose false pair Jev rejected gets its own donor id",
        ),
        pytest.param(
            "GSE40",
            "GSM41",
            "donor",
            {
                "unknown": "some libraries share a donor, and nothing read shows which",
                "p": 0.75,
            },
            id="when some libraries share a donor and nothing shows which, the claim says so",
        ),
    ],
)
def test_shared_materials_and_donors_are_checked_by_jev_and_marked_by_how_they_are_backed(
    read: tuple[Path, dict[str, Any], FakeGateway],
    study: str,
    sample: str,
    label: str,
    claim: dict[str, Any],
) -> None:
    """The writer lists which libraries share a piece of material and which share an individual
    donor, and Jev checks each group. A group whose own sample records name it alone is quoted; one
    worked out from the Series or paper, or citing words that another sample outside the group also
    holds, is inferred; a false group Jev rejects leaves the other library to get its own id; and a
    study where libraries share a donor with nothing showing which says just that."""
    set_dir, _, _ = read

    assert _backed(_reading(set_dir, study), sample, label) == claim


def test_the_follow_up_donor_question_names_every_remaining_ungrouped_library(
    read: tuple[Path, dict[str, Any], FakeGateway],
) -> None:
    """GSE100 pairs GSM103 and GSM104 as one donor, leaving twelve ungrouped libraries, two more
    than carry quoted titles in the question. Jev still sees every remaining accession so the
    residual set is never ambiguous."""
    _, _, fake = read
    asked = next(
        form["questions"]["donor"]["instructions"]
        for form in _sent(fake)
        if "=== GEO Series GSE100 ===" in form.get("description", "")
        and "donor" in form.get("questions", {})
    )

    for remaining in (*(f"GSM{n}" for n in (101, 102, *range(105, 111), *range(114, 118))),):
        assert remaining in asked
    assert "GSM103" not in asked
    assert "GSM104" not in asked


def _start(kind: str, studies: Path, *more: str) -> Any:
    """``seqforge pass start <kind>`` on the folder of study folders ``studies``, with ``more``."""
    argv = ["pass", "start", kind, "--ceiling-usd", "1", "--studies", str(studies), *more]
    return runner.invoke(app, argv)


def test_a_doi_only_paper_is_read_in_full_and_quoted_by_section(
    read: tuple[Path, dict[str, Any], FakeGateway],
) -> None:
    """GSE140 links only a DOI preprint: its JATS XML is read via labpaper and quoted by section."""
    set_dir, said, _ = read
    reading = _reading(set_dir, "GSE140")
    passages = reading["passages"]

    assert said["GSE140"] == {"ending": "settled", "file": "written"}
    assert reading["read"] == ["records", "abstract", "full_text"]
    sex = _claim(reading, "GSM141", "sex")
    assert sex["term"] == "female"
    assert passages[sex["quoted"][0]] == {
        "paper": PREPRINT_ID,
        "section": "Methods",
        "quote": "female BALB/c mice",
    }


def test_both_jobs_run_on_a_folder_that_is_not_the_standard_set_and_join_through_its_bounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ontologies: Path, paper_store: Path
) -> None:
    """A fresh folder holds no pick, so a pass that names no units refuses and says how to name
    them. Then the four commands run in order with the default file names, and the reading job
    reads the bounds the bounding job wrote there: the paper Jev kept, GSE10's, is read in full.
    Each write run while a pass holds its task exits 3, names the holder and writes no file: a
    file once written is never replaced, so it would keep an earlier pass's answer."""
    studies = tmp_path / "studies"
    studies.mkdir()
    fake = _serve(monkeypatch, tmp_path, ontologies, paper_store)
    (tmp_path / "keys.txt").write_text("GSE10\nGSE140\n")

    unnamed = _start(bounding.KIND_NAME, studies)
    assert unnamed.exit_code == 2
    assert "--keys" in unnamed.stderr
    for kind, write, file in (
        (bounding.KIND_NAME, "write-bounds", "bounds.yaml"),
        (reader.KIND_NAME, "write-reading", "reading.yaml"),
    ):
        started = _start(kind, studies, "--keys", "keys.txt")
        assert started.exit_code == 0, started.output
        assert json.loads(started.stdout)["paper_release"] == "reader-papers-1"
        argv = ["study", write, "--out", str(studies)]
        task = Path("seqforge", "passes", kind)
        with Task(task, gateway=fake.client(), reviews=task / "reviews"):
            held = runner.invoke(app, argv)
        assert held.exit_code == 3, held.output
        assert json.loads(held.stdout)["stopped"] == "task_in_use"
        assert f"process {os.getpid()} on {socket.gethostname()}" in held.stdout
        assert not (studies / "GSE10" / file).exists()
        done = runner.invoke(app, argv)
        assert done.exit_code == 0, done.output
    bounds = yaml.safe_load((studies / "GSE10" / "bounds.yaml").read_text())
    reading = yaml.safe_load((studies / "GSE10" / "reading.yaml").read_text())
    doi_bounds = yaml.safe_load((studies / "GSE140" / "bounds.yaml").read_text())
    doi_reading = yaml.safe_load((studies / "GSE140" / "reading.yaml").read_text())

    assert bounds["papers"] == ["pmid:100"]
    assert check_reading(reading) == []
    assert reading["read"] == ["records", "abstract", "full_text"]
    assert doi_bounds["papers"] == [PREPRINT_ID]
    assert check_reading(doi_reading) == []
    assert doi_reading["read"] == ["records", "abstract", "full_text"]


def test_a_study_held_for_its_bounds_or_its_paper_store_is_named_with_the_reason_by_pass_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ontologies: Path, paper_store: Path
) -> None:
    """GSE10's bounds file names its paper, and no paper store is set up; GSE20 has no bounds file;
    GSE30's has three fields and no format number, which the format check rejects. Each study is
    held before a model is asked. `pass status` names each with the reason, reading the task alone:
    no store opens and no gateway client is built."""
    import labdata
    from labdata.exceptions import StoreNotConfiguredError

    studies = tmp_path / "studies"
    for key in ("GSE10", "GSE30"):
        (studies / key).mkdir(parents=True)
    (studies / "GSE10" / "bounds.yaml").write_text(_bounds("GSE10"))
    three = {"study": "GSE30", "series": [{"id": "GSE30"}], "papers": []}
    (studies / "GSE30" / "bounds.yaml").write_text(yaml.safe_dump(three))
    fake = _serve(monkeypatch, tmp_path, ontologies, paper_store)

    def no_store(root: Any = None) -> Any:
        raise StoreNotConfiguredError("no store is set up")

    monkeypatch.delenv("LABPAPER_ROOT", raising=False)
    (tmp_path / "keys.txt").write_text("GSE10\nGSE20\nGSE30\n")

    started = _start(reader.KIND_NAME, studies, "--keys", "keys.txt")
    assert started.exit_code == 0, started.output
    monkeypatch.setattr(labdata, "open_store", no_store)
    monkeypatch.delenv("LABDATA_ONTOLOGIES")
    gateway_kit.forbidden(monkeypatch)
    status = runner.invoke(app, ["pass", "status", reader.KIND_NAME])

    assert status.exit_code == 0, status.output
    assert json.loads(started.stdout)["counts"]["held"] == 3
    assert fake.record == []
    held = {unit.pop("key"): unit for unit in json.loads(status.stdout)["not_done"]}
    assert {(unit["ending"], unit["pass"]) for unit in held.values()} == {("held", 1)}
    assert "no paper store is configured" in held["GSE10"]["reason"]
    assert "no bounds file for GSE20" in held["GSE20"]["reason"]
    assert "format: expected 1, missing" in held["GSE30"]["reason"]


@pytest.mark.parametrize(
    ("unopened", "said"),
    [
        ("record", "liulab-data's record store"),
        ("paper", "liulab-paper's paper store"),
        ("ontology", "LABDATA_ONTOLOGIES"),
        # Every store opens, and the setup is refused after: what the build opened is closed.
        (None, "no role reader"),
    ],
)
def test_the_reading_pass_refuses_to_start_without_a_store_it_reads(
    unopened: str | None,
    said: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    paper_store: Path,
) -> None:
    """A store the kind reads cannot be opened: no record store is set up, the paper store set up
    is not a store, or the ontology store's variable names a folder that is no store. The pass
    exits 2 naming that store, rather than read without it. A setup refused once every store is
    open, such as a model for a role the kind lacks, leaves no store open: the suite fails a test
    on the warning an unclosed one raises."""
    import labdata

    fake = gateway_kit.install(monkeypatch, lambda form: "{}", prices={})
    (tmp_path / "empty").mkdir()
    if unopened != "record":  # the suite's own stub leaves no record store set up
        monkeypatch.setattr(labdata, "open_store", lambda root=None: Store())
    monkeypatch.setenv(
        "LABPAPER_ROOT", str(tmp_path / "empty" if unopened == "paper" else paper_store)
    )
    ontologies = tmp_path / "empty"
    if unopened is None:
        ontologies = build_tiny_store(tmp_path / "ontologies", VOCABULARIES)
    monkeypatch.setenv("LABDATA_ONTOLOGIES", str(ontologies))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "keys.txt").write_text("GSE10\n")
    role = ["--model", "reader=test/echo-weak"] if unopened is None else []

    started = runner.invoke(
        app,
        [
            *("pass", "start", reader.KIND_NAME, "--ceiling-usd", "1", "--keys", "keys.txt"),
            *role,
        ],
    )
    # A store left open is found when it is collected: here, so this test is the one that fails.
    gc.collect()

    assert started.exit_code == 2, started.output
    assert said in started.stderr
    assert fake.record == []


def test_the_ontology_store_pins_its_snapshots_on_the_utc_day_and_a_units_tag_names_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The store's snapshots are named by UTC day, so the day a reading says they were pinned is
    the UTC day too, wherever the pass runs: here in a zone whose own date is another day.

    A store update changes no record yet can change a reading's terms, so a unit's inputs tag
    names every snapshot the store pinned: a review of the old reading stops holding."""
    store = build_tiny_store(tmp_path / "store", VOCABULARIES)
    utc = dt.datetime.now(dt.UTC)
    # Twelve hours behind UTC is yesterday before noon UTC; fourteen ahead is tomorrow after it.
    zone = "Etc/GMT+12" if utc.hour < 12 else "Etc/GMT-14"
    try:
        with pytest.MonkeyPatch.context() as clock:
            clock.setenv("TZ", zone)
            clock.setenv("LABDATA_ONTOLOGIES", str(store))
            time.tzset()
            assert dt.date.today() != utc.date()
            ontology = reader.Ontology()
    finally:
        time.tzset()
    ontology.close()

    assert ontology.date == utc.date()

    studies = tmp_path / "studies"
    (studies / "GSE20").mkdir(parents=True)
    (studies / "GSE20" / "bounds.yaml").write_text(_bounds("GSE20"))
    monkeypatch.setenv("LABDATA_ONTOLOGIES", str(store))

    def tag() -> str:
        pinned = reader.Ontology()
        try:
            kind = reader.reading_kind(Store(), None, folder=studies, ontology=pinned)
            return kind.load("GSE20").tag
        finally:
            pinned.close()

    before, again = tag(), tag()
    # One vocabulary gets a new release; every other snapshot, and every record, stays.
    build_tiny_store(store, [SnapshotData("efo", "3.97.0", [SourceTerm("EFO:0008896", "RNA-seq")])])
    assert before == again != tag()
