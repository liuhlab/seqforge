# The reading file

A **study** is one piece of research: the experiments that one paper reports, or one project that
has no paper yet. The [bounds file](bounds.md) says which GEO Series and which papers belong to a
study. GEO is the Gene Expression Omnibus, and a Series is one deposit of samples in it.

The study's **reading** says what each sequenced sample was: the species, the tissue, the
treatment, the assay, and which labels the study varied between its samples. Each statement comes
with the words that back it, the words that speak against it where the sources disagree, and a
probability. The reading file writes the reading down, one file per study, in YAML, a plain-text
format of fields and lists.

This page describes every field and every rule of the file. It is all you need to read one.

## A short example

This is part of the reading that the reading job wrote for the standard-set study GSE112068, a time
course of human lung fibroblasts treated with the drug bleomycin. The job read only the GEO
records. The excerpt keeps one factor, four shared claims and one of the 23 samples, and a comment
marks each cut.

```yaml
format: 3
study: GSE112068
models:
  reading: deepseek/deepseek-flash
  probabilities: typesafe/jev-1.14.0
read: [records]
read_detail: The records of GSE112068 and their 23 sequenced samples; no paper.
ontology_snapshot:
  source: 'liulab-data ontology store: cellosaurus-57.0, chebi-257, cl-2026-11-13, efo-3.96.0, hsapdv-2025-01-23, ncbitaxon-2026-11-26, pato-2026-10-01, uberon-2026-11-05'
  date: 2026-11-28
passages:
  # ... passages 1 to 3 cut
  4: {record: GSE112068, field: Series_summary, quote: 'bleomycin at 0 ug/ml, 2 ug/ml and 40 ug/ml for 2 h'}
  5: {record: [GSM3056966, GSM3056967, GSM3056968], field: Sample_characteristics_ch1, quote: 'dose: 0 ug/ml'}
  # ... passages 6 to 20 cut
  21: {record: each_sample, field: Sample_library_strategy, quote: RNA-Seq}
  # ... passages 22 to 25 cut
  26: {record: each_sample, field: Sample_organism_ch1, quote: Homo sapiens}
factors:
  # ... the factors treatment and time_point cut
  dose: {levels: [0_ug_ml, 2_ug_ml, 40_ug_ml], baseline: 0_ug_ml, ordered: true, quoted: [4], p: 0.99}
shared:
  species: {text: Homo sapiens, term: 'NCBITaxon:9606', quoted: [26], p: null}
  assay: {text: RNA-Seq, term: 'EFO:0008896', quoted: [21], p: 1.0}
  target: {na: RNA-Seq has no pull-down target, p: 1.0}
  control_type: {na: 'Untreated samples are baseline, not control libraries', p: 1.0}
  # ... the other shared claims cut
samples:
  GSM3056966:
    biosample_accession: SAMN08742201
    biosample: {id: B1, inferred: no text read ties this library's material to another's, p: null}
    dose: {text: 0 ug/ml, value: 0, unit: ug/ml, level: 0_ug_ml, quoted: [5], p: 1.0}
    # ... the sample's other claims, and the other 22 samples, cut
```

Read it from the samples outward:

- Sample `GSM3056966` got a dose of 0 ug/ml. Passage 5 quotes the words from its GEO record, and its
  level on the factor `dose` is `0_ug_ml`.
- The factor `dose` says the study varied the dose on purpose, in three ordered levels, and compared
  the others with `0_ug_ml`.
- The claims under `shared` hold for every sample: each is human, and each library is RNA-Seq,
  RNA sequencing. `target` and `control_type` do not apply, so each is marked `na`.
- Each `p` is the chance that the claim is right, as Jev judged it. Jev is a model that answers
  yes-or-no and multiple-choice questions with a probability.
- `biosample_accession` is the sample's id in BioSample, the archive of sample records.

## Where the files are

| File | What it is |
| --- | --- |
| `<folder>/<ID>/reading.yaml` | A study's reading. `seqforge study write-reading --out <folder>` writes one per study from the reading pass's answers. `seqforge study run` runs that pass and that write after the bounds, and calls models through the model gateway. |
| `evals/standard-set/<ID>/job-reading.yaml` | The reading that the reading job wrote for each of the 50 studies of the standard set. A script then moved each one to format 3, as [the note on that run](https://github.com/liuhlab/seqforge/blob/main/docs/research/reading-format-3-on-the-50-2026-12-29.md) says. |
| `evals/standard-set/<ID>/reading.yaml` | A reading worked by hand, for five studies of the standard set: GSE100021, GSE112068, GSE117724, GSE235532 and GSE241718. |

`<ID>` is the study's name, such as `GSE112068`. `study write-reading` never overwrites a file that
is already there. It writes no file for a study that the job refused, and it writes no text that the
format check rejects.

Two commands read one file. Neither needs a model or a network.

```bash
seqforge study check-reading reading.yaml
seqforge study relations reading.yaml
```

The first command checks the file against this page. See [The check](#the-check). The second command
prints what the reading implies between its samples, such as replicates and contrasts. See
[The relations](#the-relations).

`seqforge run --study <folder>` joins a reading into the compiler's sample table,
`sample_metadata.tsv`. It matches each reading row to a compiled sample by
[`biosample_accession`](#samples-and-shared-claims).

## The file at a glance

A reading file has five parts. The arrows show how one part points at another.

```mermaid
flowchart TD
    HEAD["<b>header</b><br/><code>format</code> · <code>study</code><br/><code>models</code> · <code>read</code><br/><code>ontology_snapshot</code><br/><i>which study, who wrote it,<br/>what was read, where ids came from</i>"]
    SHARED["<b>shared</b><br/>the claims every sample has"]
    SAMPLES["<span style='color:#fff'><b>samples</b><br/>one row per sequenced sample:<br/>the claims of its own</span>"]
    FACTORS["<b>factors</b><br/>the labels the study varied:<br/>levels, baseline, ordered or not"]
    PASSAGES["<b>passages</b><br/>the numbered quotes,<br/>each with where it was read"]
    SRC[("GEO records<br/>and papers")]

    HEAD ~~~ SHARED
    SHARED -->|"a row's claim replaces<br/>the shared claim"| SAMPLES
    SAMPLES -->|"<code>level</code> names one<br/>of the factor's levels"| FACTORS
    SHARED -->|"<code>quoted</code>, <code>see</code> and<br/><code>against</code> list passage numbers"| PASSAGES
    SAMPLES --> PASSAGES
    FACTORS --> PASSAGES
    PASSAGES -->|"<code>record</code> or <code>paper</code>"| SRC

    %% The inline white <span> is required on dark fills — see the comment in docs/index.md.
    classDef artifact fill:#00695c,stroke:#004d40
    class SAMPLES artifact
```

A sample's claims are its own row plus whatever `shared` adds. A claim that a source backs gives
passage numbers, and each passage names the record or the paper that holds the quote. A claim that
a source contradicts names that passage too, under `against`. A claim on a label that the study
varied also names its level.

## The fields

Every field below is required unless the table says otherwise. The check rejects a file with any
other top-level field.

| Field | Holds |
| --- | --- |
| `format` | The whole number `3`. See [When the format changes](#when-the-format-changes). |
| `study` | The study's name: the GEO Series it was picked by, such as `GSE100021`. It cannot be empty. |
| `models` | Who wrote the file. `reading` is the model that read the study. `probabilities` is the model that gave the `p` values. Either may be `null`. |
| `read` | What the model read: one or more of `records`, `abstract` and `full_text`. No other word is accepted. |
| `read_detail` | Optional. One sentence that says which records and which papers were read. |
| `ontology_snapshot` | Where the file's ontology ids came from. See [The ontology snapshot](#the-ontology-snapshot). |
| `passages` | The quotes that back the claims, each under its number. It may be empty: `{}`. |
| `factors` | The labels that the study varied on purpose, each under its label. It may be empty: `{}`. |
| `shared` | The claims that every sample has unless its own row says otherwise. It may be empty: `{}`. |
| `samples` | One row per sequenced sample, each under the sample's id, such as `GSM2668015`. At least one. |

The reading job writes `read` from what it had: always `records`, then `abstract` when a paper's
abstract or full text was read, then `full_text` when a paper's full text was read.

### The ontology snapshot

An ontology is a published list of terms, each with an id, such as UBERON for anatomy.
`ontology_snapshot` names, once for the whole file, where the file's ontology ids came from.

| Field | Holds |
| --- | --- |
| `source` | The dated snapshot of the ontologies, or the service that the ids were looked up in. It cannot be blank. |
| `date` | Its date, written as a date such as `2026-11-21`. |

- `ontology_snapshot` is required when any claim has an ontology id as its `term`. Some terms are
  words of this page's own, such as those of `sex` and `rna_type`, and they do not count.
- For ids from liulab-data's ontology store, `date` is the UTC day that the pass opened the store,
  which pinned its snapshots for the pass. liulab-data is the lab's package for archive records,
  papers and ontologies.

## Passages

A quote is written once in the file, however many claims it backs. `passages` is keyed by number, a
whole number of 1 or more. Each passage holds the quote and where it was read, in one of two ways.

| Field | Holds |
| --- | --- |
| `quote` | The words, copied from the source as one unbroken span. It cannot be empty. |
| `record` and `field` | For a quote from a GEO record: the record, and the field of it. |
| `paper` and `section` | For a quote from a paper: the paper, written `pmid:<number>`, and the section of it. |

A passage has `record` and `field`, or it has `paper` and `section`. The check rejects a passage
with only one of a pair, or with parts of both.

`record` takes one of three forms:

- one record id, such as `GSE100021` or `GSM2668015`;
- a list of record ids, when each of those records holds the quote in that field;
- the word `each_sample`, when every sample record of the study holds the quote in that field.

A record quote is exact: the field holds it character for character, and the quote cuts no number. A
record that says `donor bmi: 24.8` does not hold the quote `donor bmi: 24`. A paper's text comes with
markup and broken lines. So a paper quote is exact after the markup is removed and each run of white
space is collapsed to one space. A paper's `section` is where the quote was found: `title`,
`abstract`, or a section of the full text.

The format check does not look for a quote in its source. The reading job finds every quote in its
record or paper when it writes the file, and it drops a quote that it cannot find. Jev then judges
whether each found passage backs its claim or speaks against it.

### Which samples a passage covers

A quote about one sample says nothing about another. So where a passage was read decides which
samples it can speak for:

| Where the passage comes from | The samples it covers |
| --- | --- |
| The record of a GEO Sample, or of the BioSample that its row names in `biosample_accession` | That sample alone. |
| A list of such records | Each sample on the list. |
| `each_sample` | Every sample. |
| The record of a Series, or a paper | Every sample. |
| A record of the Sequence Read Archive, such as that of a run, or the record of a project | Every sample, because the file does not say which sample a run belongs to. |

A record of any other form covers no sample, so a mistyped id backs nothing.

The fields of a [claim](#claims) that list passages follow from this:

- **`quoted`** lists at least one passage that covers the sample. It can list others beside it.
- **`against`** lists only passages that cover the sample.
- **`see`** can list any passage. Sometimes the records of other samples support a value, and
  something shows that it holds for this sample too. The claim is then `inferred`. Its text gives
  the reason, and `see` lists those records. Without a reason, the claim is `unknown`.

A shared claim follows these rules for every sample that it stands for. Several passages can cover
those samples together, such as one for each age. When a passage speaks against the value for only
some of the samples, those samples write the claim in their own rows. A factor is a claim about the
study and not about a sample, so the rules do not apply to it.

In GSE196554, a study of human muscle, the check rejects this claim, because it quotes only the
title of another sample:

```yaml
passages:
  8: {record: GSM5889068, field: Sample_title, quote: Vastus Lateralis 20M}
samples:
  GSM5889071:
    tissue: {text: Vastus Lateralis, term: 'UBERON:0001379', quoted: [8], p: 1.0}
```

It accepts the same claim with the sample's own title:

```yaml
passages:
  17: {record: GSM5889071, field: Sample_title, quote: Vastus Lateralis 52M}
samples:
  GSM5889071:
    tissue: {text: Vastus Lateralis, term: 'UBERON:0001379', quoted: [17], p: 1.0}
```

The check sees only where a quote was read, and not what it is about. A paper covers every sample,
even when the quoted sentence is about one of them.

## Claims

A **claim** is one label of one sample: what the label's value is, how that is backed, and how sure
the model is. In the short example, the `dose` entry of `GSM3056966` is one claim.

| Field | Holds |
| --- | --- |
| `text` | The value, in the source's own words. On [`assay`](#assay), a name that the source cuts short is made whole. |
| `term` | An ontology id for the value, such as `UBERON:0002107`. Written only when the match is clear. On some labels it is one of this page's own words instead, and on three labels it can be a list. See [Which labels take a term or a value](#which-labels-take-a-term-or-a-value). |
| `value` | For an age, a dose, a duration or a label of the study's own: the number, or a range written `[low, high]`. YAML reads `1.7e12` as text, so write `1.7e+12`. |
| `unit` | The unit of `value`, as a short text such as `month`, `day`, `hour` or `ug/ml`. |
| `level` | On a label that is a factor: the name of the sample's level. See [Factors](#factors). |
| `id` | On `biosample` and `donor`: a short name made up in the file, such as `B1`. |
| `library` | On a `sample_mark` that says `second_library`: the sample whose library holds the tags, or `null` when the study has no sample for it. See [`sample_mark`](#sample_mark). |
| `quoted` | Backing mark. A source says it of this sample. The mark lists the numbers of the passages that say so. |
| `inferred` | Backing mark. No passage says it outright. The mark is a short text that says how it was worked out. |
| `unknown` | Backing mark. What was read does not say. The mark is a short note. |
| `na` | Backing mark. The label does not apply to this sample. The mark is a short text that says why. |
| `see` | Optional, and never beside `quoted`. The numbers of the passages that the claim rests on. |
| `against` | Optional, beside any backing mark. The numbers of the passages that say otherwise. |
| `p` | A number from 0 to 1, or `null`. Required. |

Only `p` and one backing mark are required. The check rejects a claim with any other field.

### The rules for a claim

- It has exactly one of `quoted`, `inferred`, `unknown` and `na`. The check rejects a claim with
  none, and a claim with two.
- `quoted` lists at least one passage that covers the sample, and `against` lists only passages that
  do. See [Which samples a passage covers](#which-samples-a-passage-covers).
- Every number in `quoted`, in `see` and in `against` must be a passage in the file.
- The text after `inferred`, `unknown` or `na` cannot be blank.
- A `quoted` claim and an `inferred` claim say something: each has `text` or `value`. A `biosample`
  claim and a `donor` claim may have an `id` and neither of the two. On `rna_type`, `sample_mark`
  and `parental_copies`, such a claim always has a `term` instead, and it may have no `text`.
- An `unknown` claim and an `na` claim give no value. So neither has `text`, `term`, `value`,
  `unit`, `level` or `library`.
- A `term` list is allowed only on `sample_mark`, `other_species` and `treatment`, and it cannot be
  empty.
- A claim whose `term` says `second_library` always has the field `library`, even when it holds
  `null`. No other claim has it.
- A value has the type that this page writes for it. The check rejects a number in quotes, such as
  `p: "0.5"`, and `true` where a number belongs.

### Which backing mark

The four backing marks answer three questions in turn:

```mermaid
flowchart LR
    A(["Does the label apply<br/>to this sample?"])
    B(["Can its value be told<br/>from what was read?"])
    C(["Does a passage<br/>say it outright?"])
    NA["<b><code>na</code></b><br/>why it does not apply<br/><i>no value</i>"]
    UNK["<b><code>unknown</code></b><br/>a short note<br/><i>no value</i>"]
    Q["<span style='color:#fff'><b><code>quoted</code></b><br/>the passage numbers<br/><i>has a value</i></span>"]
    I["<span style='color:#fff'><b><code>inferred</code></b><br/>how it was worked out<br/><i>has a value</i></span>"]

    A -->|yes| B
    A -->|no| NA
    B -->|yes| C
    B -->|no| UNK
    C -->|yes| Q
    C -->|no| I

    %% The inline white <span> is required on dark fills — see the comment in docs/index.md.
    classDef artifact fill:#00695c,stroke:#004d40
    class Q,I artifact
```

`unknown` and `na` are different gaps. `unknown` means that the label has a value and nothing that
was read gives it. `na` means that the label has no value for this sample, such as the cell line of
a tissue sample.

### When the sources disagree

**`against`** is for sources that disagree. Say the records give one value and the paper another.
The claim writes the value that it judges right and backs it as usual. Then it lists the passages
that say otherwise under `against`. Its `p` is the chance that the value it wrote is the right one.

A passage that the claim merely does not use is not `against` it: `against` names a contradiction.
A factor is a claim, so a factor can have `against` too.

### What `p` means

**`p`** is the chance that the claim as written is right, given what `read` lists. A model judged
it.

- On an `unknown` claim, `p` is the chance that what was read really does not say.
- `null` means that no model has given a probability yet. It does not mean that the claim is in
  doubt.
- When any claim has a number, `models.probabilities` must name the model that gave it.

A [bounds file](bounds.md) writes its claims and its passages the same way.

## Samples and shared claims

Each row under `samples` holds the claims of one sample, each under its label. `shared` holds claims
in the same form.

**A shared claim stands for every sample.** A sample has every claim under `shared`, except for a
label that its own row writes. The row's claim replaces the shared claim whole: no field of the
shared claim carries over. The reading job moves a claim that is the same on every sample, its `p`
aside, under `shared`, and gives it the smallest of the samples' `p`. It never moves `biosample`, and
it leaves `shared` empty for a study of one sample.

### The BioSample accession

A row can also hold one field that is not a claim: `biosample_accession`. It is the BioSample
accession that the sample's GEO record links, such as `SAMN08742201`.

- It is copied from the record and not read from any text. So it has no backing mark and no `p`.
- It is written as `SAMN`, `SAMEA` or `SAMD` followed by digits: the accession forms of NCBI, of
  EMBL-EBI and of DDBJ, the three archives that share BioSample records.
- It is absent when the record links no BioSample, and also when the record links more than one:
  an accession is copied, never chosen.
- It is never under `shared`.
- `seqforge run --study` joins the reading into `sample_metadata.tsv` by this accession.

Do not confuse it with the `biosample` label below, whose `id` is a name made up in the file.

### The 22 labels

Once the shared claims are applied, every sample must have all 22 labels below. A gap is written as
`unknown` or `na`. So a label that is absent was forgotten, and the check rejects it.

| Label | Holds |
| --- | --- |
| `biosample` | The piece of material that the library was made from. Its `id` is required. Two samples with one `id` were made from the same material. |
| `donor` | The person or animal that the material came from. Its `id` names the individual. `na` when the material is a pool or has no single individual. |
| `assay` | The technology, as exactly as the sources name it, such as `10x 3' v3`, `ChIP-Seq` or `RNA-Seq`. Term: EFO, the Experimental Factor Ontology, such as `EFO:0008896` for RNA-Seq. |
| `rna_type` | Which RNA went into the library. Term, always: one of [six words](#rna_type). `na` for a library of DNA. |
| `sample_mark` | What tells the samples of one library apart. Term, always: one or more of [four words](#sample_mark). `na` for a library of one sample. Never a factor. |
| `target` | What a pull-down enriches: a histone mark or a protein. `na` for an assay with no pull-down, and for a control library. No term. Never a factor. |
| `control_type` | The kind of background-control library, such as input or IgG. `na` for every other library. |
| `species` | The species. Term: NCBI Taxonomy, written `NCBITaxon:9606`. Must be `quoted` or `inferred`. |
| `other_species` | Every other species in the library. Term: NCBI Taxonomy, or a list of its ids. `na` when there is none. Never a factor. |
| `sex` | The sex. Term: one of `female`, `male`, `hermaphrodite` and `mixed`. |
| `age` | The age, with `value` and `unit`. |
| `development_stage` | The stage of life, such as fetal, larval or adult. Term: the stage list of the species: HsapDv for human, MmusDv for mouse, WBls for *C. elegans*, FBdv for the fruit fly. Any other species, such as the rat, has no stage list and no term. |
| `tissue` | The tissue or organ. Term: UBERON, or WBbt for *C. elegans*. |
| `cell_type` | The cell type. Term: Cell Ontology (CL). |
| `cell_line` | The cell line. Term: Cellosaurus. |
| `disease` | The disease or disease model. Term: MONDO, or `PATO:0000461` for healthy. |
| `genotype` | The genotype, as text. |
| `strain` | The strain, as text. |
| `parental_copies` | Whether the study counts the two parental copies of each gene apart. Term, always: `apart`. `na` for every other library. Never a factor. |
| `treatment` | What was applied to the sample. Term: ChEBI for a chemical, or a list of ChEBI ids when one sample got several compounds. A protein keeps its text with no term. |
| `dose` | How much of the treatment, with `value` and `unit` for one number. Text alone when no single number applies, such as "per side". |
| `duration` | How long the treatment was applied, with `value` and `unit` for one number. Text alone when no single number applies, such as "overnight". |

Tissue, cell type and cell line are three labels, and a sample can have a value in each.

In the reading job, code writes `biosample` and `donor` from the groups of libraries that the model
lists and Jev checks, and it takes `species` from the record's taxonomy id. Code also maps the text
`healthy` to `PATO:0000461`.

A row or `shared` may hold more labels than the 22. Such a label is an attribute of the study's own,
such as `time_point` in GSE112068 or a harvest time. Its claim has the same form.

### What the labels mean

Four points of meaning matter when you write or read these labels. The check does not test them.

- **`control_type` is about background-control libraries only.** An input library or an IgG library
  measures the background of a pull-down. An untreated or wild-type group that the study compares
  the others with is a comparison baseline, not a control. Its `control_type` is `na`, and the
  factor's `baseline` names it.
- **`duration` is the length of the treatment itself.** Any other time is an attribute of the
  study's own. The time from the end of a treatment to the harvest is one example.
- **An untreated sample in a study that treats writes its text.** Its `treatment` says what it got,
  such as "untreated" or "vehicle (PBS)", and is not `na`. `na` on `treatment` is for a study with no
  treatment. The route, the side and what a time is measured from stay in `text`.
- **A pull-down library and its control are tied by the `biosample` id.** No other field ties them.
  In the [example with every part](#an-example-with-every-part), each input has the `id` of the
  pull-down made from the same chromatin. This tie has a known limit. One control library that
  serves pull-downs made from different material cannot be tied to all of them, because the control
  has one `biosample` id.

### Which labels take a term or a value

- A `sex` term is one of the four words `female`, `male`, `hermaphrodite` and `mixed`. The terms of
  `rna_type`, `sample_mark` and `parental_copies` are words of this page too, and the
  [next section](#the-labels-that-the-refusal-rule-reads) lists them.
- Any other term is an id from the vocabulary that the table above names for the label and the
  sample's species. Examples are `UBERON:0002107` for a mouse tissue and `WBbt:0005772` for a worm
  tissue. A shared claim must fit the species of each sample that it stands for. On `disease`,
  `PATO:0000461` for healthy is allowed too.
- A label for which the table names no vocabulary takes no term. These are `target`,
  `control_type`, `genotype`, `strain`, `age`, `dose` and `duration`, a `development_stage` of a
  species with no stage list, and a label of the study's own.
- On `sample_mark`, `other_species` and `treatment`, the term can be a list. The check judges each
  entry of it.
- Only `age`, `dose`, `duration` and a label of the study's own take a `value`.

The check judges each id by the vocabularies that liulab-data keeps. So `check-reading` needs
liulab-data installed. Without it, the command exits 2 and prints no verdict.

## The labels that the refusal rule reads

[When seqforge refuses a library](../how-it-works/refusal.md) gives the rule that sorts the
libraries into the ones to process, to refuse and to ask a person about. The rule rests on a few
facts about each library, and six labels hold them:

| Fact | Label |
| --- | --- |
| The technology | `assay` |
| What was done to the RNA | `rna_type` |
| Which sample each cell or file belongs to | `sample_mark` |
| The species, and whether a second one is mixed in | `species` and `other_species` |
| Whether the study needs the two parental copies of each gene apart | `parental_copies` |

What `rna_type`, `sample_mark`, `other_species` and `parental_copies` say depends on whether the
sources raise the point at all:

- **No source raises it.** The special step counts as not done. `rna_type` says `whole_cell`, or
  `nuclear` for a technology that takes only nuclei, such as 10x Multiome. `sample_mark`,
  `other_species` and `parental_copies` say `na`.
- **The sources raise it and leave it open.** The label says `unknown`, and the rule asks a person.
  For example, the records name a tagging kit, no other library holds the tags, and nothing says
  whether the files were split by sample.
- **The sources contradict each other.** The claim lists the passages that say otherwise under
  `against`, as [any claim does](#when-the-sources-disagree), and the rule asks a person.

A fixed word goes in `term`, and `text` keeps the words of the source. The ordinary case often has
no words of a source to keep, so the word can stand alone.

### `assay`

`assay` names the technology as exactly as the sources do, such as `10x 3' v3`, `QuantSeq` or
`NASC-seq`. It says `RNA-Seq` when the sources name nothing more exact, or only a kit for ordinary
RNA-seq, such as TruSeq. A kit for small amounts of RNA is more exact, and so is one that reads only
the 3' end of each transcript, so its name goes here. An assay of a special kind of RNA, such as
TRAP-seq or Ribo-seq, keeps its own name, also when the record names a kit. When each file holds one
cell, the text says so. The name is whole, also when a protocol gives only its version: `v3.1 with dual indexes` becomes
`10x 3' v3.1 with dual indexes`.

It speaks of this library alone. The expression library of a V(D)J experiment, which also reads the
T cell or B cell receptors, says `10x 5' v2`, even when the kit itself is called V(D)J. The input
library of a RIP-seq experiment says `RNA-Seq`. A tag library goes by the technology of its run,
such as `10x 3' v4`, and its `rna_type` says that it holds tags.

### `rna_type`

| Word | What the library holds | What the rule says |
| --- | --- | --- |
| `whole_cell` | All the RNA, or all the polyA RNA, of whole cells or tissue | The [support list](../kb/index.md#what-seqforge-processes) says which technologies may have it |
| `nuclear` | All the RNA, or all the polyA RNA, of isolated nuclei | The same |
| `ribosome_bound` | mRNA bound to ribosomes, as in TRAP-seq, RiboTag and polysome RNA | The same |
| `cell_part` | mRNA of one part of the cell, such as synaptosomes or axons | The same |
| `other` | Any other RNA | Refuse, `technology_not_on_list` |
| `tags` | No RNA of the cells, only sample tags, antibody tags or guides | Refuse, `tags_only` |

- **The title often says which library of an experiment this one is.** Libraries of gene expression,
  tags and V(D)J that were made from the same cells share the text of their protocols.
- **With `other`, the text names the RNA.** Examples are small RNA, ribosome footprints and RNA that
  was labeled with 4sU. A library also says `other` when it holds only chosen genes, as in V(D)J,
  when its reads mark a position on the RNA, as in CLIP or CAGE, and when it was made from
  extracellular vesicles.
- **For enriched RNA, three labels work together.** The text of `rna_type` says how the RNA was
  enriched, `target` says what was pulled down, and `cell_type` names the cells.
- **The input library of a RIP-seq or m6A experiment is ordinary RNA.** It says `whole_cell`, and
  its `control_type` marks it as an input.
- **GEO's molecule field never goes under `against` here.** It often says total RNA for RNA of
  nuclei and for RNA bound to ribosomes. A tag library often has it too, so total RNA or polyA RNA
  in that field is no quote for a word either.

### `sample_mark`

A **mark** is what tells the samples of one library apart.

| Word | Where the mark is | What the rule says |
| --- | --- | --- |
| `second_library` | In another library, as in cell hashing or a CRISPR screen | Refuse, `mark_in_second_library` |
| `cell_barcode` | In a part of the cell barcode, as in on-chip multiplexing or SPLiT-seq | Refuse, `mark_in_cell_barcode` |
| `genotype` | In natural genetic variants, which a tool such as souporcell reads in each cell | Refuse, `mark_in_genotype` |
| `sample_barcode` | In a barcode of its own in the read, as in DRUG-seq or 10x Flex | Refuse, `technology_not_on_list` |

- **`na`** means that the library holds one sample, or that the depositor split the files by sample.
  The note says which. Several animals that were combined into one sample on purpose are one sample,
  and cells with different guides are several. A tag library says `na` too, because it is the second
  library itself.
- **The index that split a sequencing run into files is no mark**, also when a record calls it a
  barcode.
- **A library can have two marks**, written as a list such as `[second_library, genotype]`. In
  GSE271974, tags tell the samples apart, and the authors used genotypes for the cells that the tags
  left open.

A `second_library` claim names the library that holds the tags, in its field `library`. That library
is another sample of the reading, and its `rna_type` is `tags`. When the study has no sample for it,
`library` is `null`.

The words that say so are often in the record of the tag library. The claim can quote that record,
and it also needs a passage that [covers its own library](#which-samples-a-passage-covers), such as
a title that names the same lane. Here are two libraries of the study GSE329430, with these claims
alone:

```yaml
passages:
  1: {record: [GSM9703838, GSM9703840], field: Sample_title, quote: 'HSPC from WT and 5xFAD skull and femur BM, lane 1'}
  2: {record: GSM9703840, field: Sample_characteristics_ch1, quote: 'CMO301 is 5xFAD femur, CMO303 is WT femur'}
  3: {record: GSM9703840, field: Sample_description, quote: Read 2 file contains CMO reads.}
samples:
  GSM9703838:
    sample_mark: {text: CMO, term: second_library, library: GSM9703840, quoted: [1, 2], p: null}
  GSM9703840:
    rna_type: {text: CMO, term: tags, quoted: [3], p: null}
    sample_mark: {na: This is the tag library itself, p: null}
```

Without a passage that covers its own library, the claim is `inferred`. It says why the two
libraries belong together, and it lists the record of the tag library under `see`.

### `other_species`

`other_species` lists every species in the library except the one in `species`. The rule refuses
such a library with `two_species`, unless its pipeline can use a reference built from both genomes.
These rules say what counts:

- **Cells or RNA of another animal, plant or yeast** count, whether they come from a graft, a
  co-culture, a mixture or a spike-in.
- **A virus, a bacterium or a parasite** counts only when the study counts its genes too. The
  bacteria that worms eat follow the same rule.
- **Synthetic spike-ins** such as ERCC do not count, because they are not a species.
- **A species that was sorted out before sequencing** does not count. A species whose reads the
  authors left out after sequencing does, because the raw files still hold them.
- **A cross between two species** does not count, because every cell holds both genomes.
  `parental_copies` covers it.
- **A species that the sources leave open** makes the label `unknown`, also when another species is
  known to be there. The note names both, because a list that may lack one is not every species.

### `parental_copies`

`apart` means that the study counts the two parental copies of each gene apart in this library. The
rule refuses it with `parental_copies`. Every other library says `na`, and so does a cross whose
study uses only total counts. `unknown` is for a cross with a wild-derived strain when the sources
do not show what the study needs.

### What these labels say for some public libraries

| Library | Its labels |
| --- | --- |
| `GSM2565655` in GSE97461, TRAP-seq of D1 neurons | `rna_type` is `ribosome_bound`, `target` is EGFP-L10a, and `cell_type` is D1 spiny projection neurons |
| The 3 ribosome footprinting libraries of GSE97461 | `rna_type` is `other` |
| `GSM4160643` in GSE140511, nuclei of mouse brain | `assay` is 10x 3', and `rna_type` is `nuclear` |
| `GSM9703846` in GSE329430, 10x Flex | `assay` is 10x Flex, and `sample_mark` is `sample_barcode` |
| `GSM6365793` in GSE208733, with sample tags and no word on split files | `sample_mark` is `unknown` |
| GSE335500, mouse cortex with a graft of human astrocytes | `other_species` is *Homo sapiens* |
| GSE202324, mouse lung infected with influenza | `other_species` is `na` |
| `GSM8406809` in GSE272616, a hybrid of two worm strains | `parental_copies` is `apart` |
| `GSM8406801` in GSE272616, one of the parental strains | `parental_copies` is `na`, and `strain` is CB4108 |

## Factors

A **factor** is a label that the study varied on purpose, such as the treatment in a drug study or
the age in an aging study. `factors` is keyed by that label. A sample's value is written once, in the
sample's claim on the label. The factor adds the list of levels and how they compare.

| Field | Holds |
| --- | --- |
| `levels` | The names of the levels, at least one, each a short text. For an ordered factor, the order of this list is the order of the levels. |
| `baseline` | The level that the study compares the others with. `null` when the study compares the levels with each other and none is a reference, such as two tissues. Required. |
| `ordered` | `true` when the levels run along a scale, such as a time course or a dose series. Otherwise `false`. |
| a backing mark, `see`, `against`, `p` | A factor is a claim too. It is backed by `quoted`, `inferred` or `unknown`, never `na`. |

The rules for a factor:

- Its label must be a label of every sample. Where the label does not apply to a sample, the
  sample's claim on it is `na`.
- `baseline` is one of `levels`, or `null`.
- No level is named twice. A level name is text, so quote a name that YAML reads as a number:
  `"0"`.
- At least one sample is at each level in `levels`.
- A sample's claim on the factor's label names its level in `level`, with one of the names in
  `levels`. Two samples with different `text` and the same `level` are at the same level.
- A claim with no `level` on a factor's label means that the factor does not cover that sample. An
  example is a study that varied the genotype among its RNA-Seq samples only.
- When the claim under `shared` names a level, a row's claim that replaces it names a level too. A
  row's claim that is `unknown` or `na` is the exception, because it names none.
- The check rejects `level` on a label that is not a factor.
- `target`, `sample_mark`, `other_species` and `parental_copies` are never factors, and the check
  rejects a factor with one of these names. The relations already keep samples with different
  targets apart, and a target has no baseline. `rna_type` can be a factor, as in a study that
  compares cells with nuclei.

## An example with every part

A liver study of two ages. Each age has one pull-down library and the input library made from the
same chromatin. One more library holds single cells of both ages together. The paper gives the old
mice a different age from the records.

```yaml
format: 3
study: GSE900001
models:
  reading: example/model-a
  probabilities: example/model-b
read: [records, abstract]
read_detail: The Series, its five samples, and the abstract of the one paper.
ontology_snapshot: {source: example ontology snapshot, date: 2026-11-21}

passages:
  1: {record: GSE900001, field: Series_overall_design, quote: "H3K27me3 ChIP-seq, input and single-cell RNA-seq from liver of young and old male mice"}
  2: {record: each_sample, field: Sample_organism_ch1, quote: "Mus musculus"}
  3: {record: [GSM9000001, GSM9000002], field: Sample_characteristics_ch1, quote: "age: 2 months"}
  4: {record: [GSM9000003, GSM9000004], field: Sample_characteristics_ch1, quote: "age: 24 months"}
  5: {record: [GSM9000002, GSM9000004], field: Sample_characteristics_ch1, quote: "antibody: none (input)"}
  6: {paper: "pmid:99000001", section: abstract, quote: "livers were collected at noon from C57BL/6J mice"}
  7: {paper: "pmid:99000001", section: abstract, quote: "old mice were 22 months of age"}
  8: {record: GSM9000005, field: Sample_description, quote: "Cells of mice of 2 and 24 months were labeled with hashtag antibodies and pooled"}
  9: {record: GSM9000005, field: Sample_extract_protocol_ch1, quote: "Chromium Single Cell 3' v3"}

factors:
  age:
    levels: [young, old]
    baseline: young
    ordered: true
    quoted: [1]
    p: 0.97

shared:
  donor:             {unknown: "No record says which animal a library came from", p: 0.8}
  assay:             {text: ChIP-seq, term: "EFO:0002692", quoted: [1], p: 0.99}
  rna_type:          {na: "A ChIP-seq library, which holds DNA", p: 0.99}
  sample_mark:       {na: "The library holds one sample", p: 0.95}
  target:            {text: H3K27me3, quoted: [1], p: 0.98}
  control_type:      {na: "Not a background control", p: 0.97}
  species:           {text: Mus musculus, term: "NCBITaxon:10090", quoted: [2], p: 0.99}
  other_species:     {na: "No record names a second species", p: 0.98}
  sex:               {text: male, term: male, quoted: [1], p: 0.97}
  development_stage: {text: adult, inferred: "A mouse of 2 months or more is an adult", see: [3, 4, 8], p: 0.9}
  tissue:            {text: liver, term: "UBERON:0002107", quoted: [1], p: 0.98}
  cell_type:         {na: "Whole tissue, no cell type was isolated", p: 0.9}
  cell_line:         {na: "Tissue taken from the animal", p: 0.99}
  disease:           {text: healthy, term: "PATO:0000461", inferred: "No disease is named", p: 0.85}
  genotype:          {unknown: "No record gives a genotype", p: 0.9}
  strain:            {text: C57BL/6J, quoted: [6], p: 0.95}
  parental_copies:   {na: "An inbred strain and no cross", p: 0.98}
  treatment:         {na: "No treatment is described", p: 0.9}
  dose:              {na: "No treatment", p: 0.9}
  duration:          {na: "No treatment", p: 0.9}
  time_of_day:       {text: noon, quoted: [6], p: 0.9}

samples:
  GSM9000001:
    biosample_accession: SAMN90000001
    biosample:    {id: B1, inferred: "One chromatin prep per age gave the pull-down and the input", see: [1], p: 0.7}
    age:          {text: 2 months, value: 2, unit: month, level: young, quoted: [3], p: 0.97}
  GSM9000002:
    biosample:    {id: B1, inferred: "One chromatin prep per age gave the pull-down and the input", see: [1], p: 0.7}
    age:          {text: 2 months, value: 2, unit: month, level: young, quoted: [3], p: 0.97}
    target:       {na: "Input chromatin, no pull-down", p: 0.98}
    control_type: {text: input, quoted: [5], p: 0.98}
  GSM9000003:
    biosample:    {id: B2, inferred: "One chromatin prep per age gave the pull-down and the input", see: [1], p: 0.7}
    age:          {text: 24 months, value: 24, unit: month, level: old, quoted: [4], against: [7], p: 0.9}
  GSM9000004:
    biosample:    {id: B2, inferred: "One chromatin prep per age gave the pull-down and the input", see: [1], p: 0.7}
    age:          {text: 24 months, value: 24, unit: month, level: old, quoted: [4], against: [7], p: 0.9}
    target:       {na: "Input chromatin, no pull-down", p: 0.98}
    control_type: {text: input, quoted: [5], p: 0.98}
  GSM9000005:
    biosample:    {id: B3, inferred: "One pool of cells gave this library alone", see: [8], p: 0.8}
    assay:        {text: 10x 3' v3, term: "EFO:0009922", quoted: [9], p: 0.97}
    rna_type:     {term: whole_cell, quoted: [8], p: 0.95}
    sample_mark:  {text: hashtag antibodies, term: second_library, library: null, quoted: [8], p: 0.9}
    target:       {na: "Single-cell RNA-seq has no pull-down", p: 0.98}
    age:          {text: 2 and 24 months, quoted: [8], p: 0.9}
```

This example is made up to show every part. Its records, quotes, numbers and model names are not
real. It passes the check.

- The two input rows replace the shared `target` and the shared `control_type`.
- The two old samples quote the records' age, 24 months, and name passage 7 under `against`,
  because the paper says 22 months.
- `GSM9000005` holds cells of both ages, and hashtags in a second library tell them apart. That
  library is not among the samples, so `library` is `null`. The claim on `age` has no `level`,
  because the factor does not cover a library of both ages.
- `time_of_day` is a label of the study's own.

## How code writes the file

Code writes each entry on one line, as [the short example](#a-short-example) shows. An entry is a
claim, a passage or a factor. A sample's row holds several claims, and each of them takes its own
line. A list of plain values, such as `read`, also takes one line. Lines wrap at about 160
characters.

### Files that a person writes

`check-reading` reads the content and accepts any layout. A file written by hand can keep its own
layout and its comments.

Some texts need quotes in any layout, such as one with a colon before a space. In an entry on one
line, a text with a comma or a bracket needs them too. If the quotes are missing, the check rejects
the file.

## The check

`seqforge study check-reading <file>` reads one file and prints one JSON object:

```json
{
  "file": "reading.yaml",
  "format": 3,
  "valid": false,
  "problems": [
    {"field": "shared.assay.quoted", "reason": "passage 7 does not exist"},
    {"field": "samples.GSM9000003.age.quoted", "reason": "no passage here covers GSM9000003: each record is another sample's, or of no known form"},
    {"field": "samples.GSM9000003.strain", "reason": "missing: every sample has this label, in its own row or under shared"}
  ]
}
```

`file` is the path you gave. `format` is the format number that the check accepts. Each problem
names the field and the reason. `samples.GSM9000003.strain` is the `strain` claim of that sample.

| Exit code | Meaning |
| --- | --- |
| 0 | The file is valid. |
| 3 | The file is rejected. `problems` lists why. |
| 2 | The file cannot be read, or liulab-data is not installed. A file that is not UTF-8 text cannot be read. |

The check also rejects these, each with exit code 3:

- **Text that is not YAML, or YAML that is not a mapping of fields.** The problem's field is
  `(file)`.
- **A wrong or missing `format`.** The check asks about the format number first, and alone. A file
  with another number gets that one problem, which names the number that the check expected.
- **A key that one mapping writes twice.** The problem names the key. Plain YAML keeps the last of
  the two and reports nothing, so a second row for one sample would replace the first unseen.

The check asks only whether the file is well formed. It reads the file alone and opens no record.
So it does not look for a quote in its source, and it does not judge whether a claim is right. If a
claim names the wrong one of two tag libraries, the check accepts it. Only a person who reads the
quotes can see that.

## The relations

A reading does not store which samples are replicates or which groups the study contrasts. Those
follow from the claims. So `seqforge study relations <file>` works them out on every run and writes
no file. The command checks the file first, and it rejects a broken file exactly as `check-reading`
does. For a valid file, the JSON object has one more field, `relations`.

These terms define the relations:

- Two samples are the **same** on a label when both claims are `na`, when both are `unknown`, or
  when both give the same value.
- For `target` and `control_type`, the same value is the same `text`.
- For `assay`, it is the same technology, whatever its version. So `10x 3' v2` and `10x 3' v3` are
  the same assay. A technology that seqforge does not know goes by its `text`.
- For `rna_type`, it is the same word, whatever the texts say. Only `other` stands for many kinds of
  RNA, so there the texts have to be the same too.
- A **group** is the set of samples that have the same assay, `rna_type`, target, control type and
  level on every factor. A group can be one sample.
- A **control library** is a sample whose `control_type` claim is `quoted` or `inferred`. A sample
  whose control type is `unknown` is not a control library.
- A **signal** is a sample whose `target` claim is `quoted` or `inferred` and that is not a control
  library.

| Relation | Holds |
| --- | --- |
| `replicates` | Each group of two or more samples: the same assay, `rna_type`, target, control type and level on every factor. Each entry gives the `assay`, `rna_type`, `target`, `control_type`, the `levels` on every factor, and the `samples`. |
| `contrasts` | Each pair of groups that have the same assay, `rna_type`, target and control type, and differ in the level of exactly one factor. Neither group is a control library. One of the two is at the factor's `baseline`. For a factor with a `null` baseline, each pair of levels is one contrast. |
| `series` | For each ordered factor: the samples in level order, among the samples that have the same assay, `rna_type`, target, control type and level on every other factor. So input libraries and IgG libraries never share a series. A series has at least two levels. |
| `shared_biosample` | Each set of two or more samples with one `biosample` id. |
| `signal_to_control` | Within one such set: each signal, paired with each control library. |

A study can vary `rna_type` on purpose, as one that compares cells with nuclei does. Along that
factor, a contrast or a series compares samples whose `rna_type` differs. Everything else still has
to be the same.

For the [example with every part](#an-example-with-every-part), the command prints the relations
below. Samples, factors and levels are listed in the file's order. The picture shows the same
relations, and the JSON follows it.

```mermaid
flowchart LR
    subgraph B1["biosample B1 · age: young"]
        S1["<span style='color:#fff'><b>GSM9000001</b><br/>H3K27me3 pull-down<br/><i>signal</i></span>"]
        S2["<b>GSM9000002</b><br/>input<br/><i>its control</i>"]
    end
    subgraph B2["biosample B2 · age: old"]
        S3["<span style='color:#fff'><b>GSM9000003</b><br/>H3K27me3 pull-down<br/><i>signal</i></span>"]
        S4["<b>GSM9000004</b><br/>input<br/><i>its control</i>"]
    end

    S1 ==>|"contrast and series<br/>young to old"| S3
    S2 -.->|"series only<br/>young to old"| S4

    %% The inline white <span> is required on dark fills — see the comment in docs/index.md.
    classDef artifact fill:#00695c,stroke:#004d40
    class S1,S3 artifact
```

Each box is one `shared_biosample` set. Inside a box, the pull-down library and the input library
make one `signal_to_control` pair. The two pull-down libraries make the one contrast. The two input
libraries make a series and no contrast, because a control library is never in a contrast. No group
has two samples, so there are no replicates.

```json
{
  "replicates": [],
  "contrasts": [
    {
      "factor": "age",
      "baseline": "young",
      "levels": ["young", "old"],
      "samples": {"young": ["GSM9000001"], "old": ["GSM9000003"]},
      "assay": "ChIP-seq",
      "rna_type": null,
      "target": "H3K27me3",
      "fixed": {}
    }
  ],
  "series": [
    {
      "factor": "age",
      "assay": "ChIP-seq",
      "rna_type": null,
      "target": "H3K27me3",
      "control_type": null,
      "fixed": {},
      "steps": [
        {"level": "young", "samples": ["GSM9000001"]},
        {"level": "old", "samples": ["GSM9000003"]}
      ]
    },
    {
      "factor": "age",
      "assay": "ChIP-seq",
      "rna_type": null,
      "target": null,
      "control_type": "input",
      "fixed": {},
      "steps": [
        {"level": "young", "samples": ["GSM9000002"]},
        {"level": "old", "samples": ["GSM9000004"]}
      ]
    }
  ],
  "shared_biosample": [
    {"biosample": "B1", "samples": ["GSM9000001", "GSM9000002"]},
    {"biosample": "B2", "samples": ["GSM9000003", "GSM9000004"]}
  ],
  "signal_to_control": [
    {"biosample": "B1", "signal": "GSM9000001", "control": "GSM9000002"},
    {"biosample": "B2", "signal": "GSM9000003", "control": "GSM9000004"}
  ]
}
```

How to read the output:

- In a contrast, `levels` holds the two levels, with the baseline first when the factor has one.
- `fixed` holds the level of every other factor, which the two groups share.
- `assay` is the standard name of the technology, because the samples of one group can word it in
  several ways. For `10x 3' v3`, it is `10x Chromium 3' gene expression`.
- `rna_type` is the word of the claims. For `other`, the text follows it, as in `other: small RNA`.
- A `null` assay, `rna_type`, target or control type means that the claim is `na` or `unknown`.
  Along the factor `rna_type`, the `rna_type` is always `null`, because the samples differ in it.
- A `null` level means that the factor does not cover those samples.

## When the format changes

There is one format at a time. `format` is a whole number, and the check accepts only the current
one. A file with another number is rejected, and the message names the number that the check
expected.

A change to the format raises the number and rewrites every existing file in the same change. No
file stays behind in an older format. Git history is the only record of the old form.
