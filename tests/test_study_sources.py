"""The sources of a study: where a quote is found, and which samples its passage speaks for."""

from __future__ import annotations

import pytest

from seqforge.study.sources import PaperSource, SampleSource, StudySources, find_quote

_VALUES = ("24", "24. Fasted", "24.8", "248", "24,800", "8 kg")


@pytest.mark.parametrize(
    ("source", "quote", "record"),
    [
        pytest.param("GSM1", "donor bmi: 24", ["GSM1", "GSM2"], id="the start of a number"),
        pytest.param("GSM6", "8", "GSM6", id="the end of a number"),
        pytest.param("GSM3", "donor bmi: 24.8", "GSM3", id="a whole number"),
        pytest.param("GSM1", "donor bmi", "each_sample", id="words before a number"),
    ],
)
def test_a_record_quote_speaks_for_no_sample_whose_number_it_cuts(
    source: str, quote: str, record: str | list[str]
) -> None:
    """A passage speaks for every sample whose record holds its words, and can back their claims.
    A BMI of 24 was found letter by letter in the records of donors at 24.8, and its passage then
    spoke for them too."""
    field = "Sample_characteristics_ch1"
    samples = tuple(
        SampleSource(id=f"GSM{n}", fields={field: (f"donor bmi: {value}",)})
        for n, value in enumerate(_VALUES, start=1)
    )

    found = find_quote(
        {"source": source, "field": field, "text": quote},
        StudySources(id="GSE1", samples=samples),
    )

    assert found is not None
    assert found.passage["record"] == record


@pytest.mark.parametrize(
    "paper_id",
    [
        pytest.param("pmid:1", id="pmid"),
        pytest.param("doi:10.1101/2024.01.15.575678", id="doi"),
    ],
)
def test_a_paper_quote_is_found_before_a_citation_mark_joined_to_its_number(paper_id: str) -> None:
    """Without its markup, the citation 12,13 after "day 24." reads "day 24.12,13". A quote that
    leaves the citation out is still the paper's words, for both PMID and DOI-only papers."""
    text = "Mice were killed at day 24.12,13 Then livers were taken."
    paper = PaperSource(id=paper_id, sections=(("Methods", text),))

    found = find_quote(
        {"source": paper_id, "text": "killed at day 24."},
        StudySources(id="GSE1", papers=(paper,)),
    )

    assert found is not None
    assert found.passage == {
        "paper": paper_id,
        "section": "Methods",
        "quote": "killed at day 24.",
    }
