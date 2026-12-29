# The 50 job readings in format 3

Dated 2026-12-29, for part 5 of [#770](https://github.com/liuhlab/seqforge/issues/770), on the lab's record
store, build `20261107T163933Z`. **One pass moved the 50 job readings of the standard set to format 3
without reading the studies again. It asked for five labels, and for a quote wherever a claim quoted only
other samples' records. It paid $0.38, and the trials before it $1.32. Of the 15,531 old claims, 14,859 say
what they said before, 239 of them with a quote from the sample's own record now. Another 658 are `assay`,
asked anew, and 14 became `unknown`. The five labels of all 787 libraries, 3,935 answers, agree with the
values that had been read off the GEO records before the pass. All 50 files pass `study check-reading`.**

The question: can a set of readings take four new labels and a stricter rule for quotes, and keep every
other claim as it was?

Evidence class: everything here is **measured** on 2026-12-29, unless a line says **inferred**. The values
that the answers are scored against were read off the records by one AI agent, and no second reader checked
them.

## Method

A script, `add_labels.py`, ran as a pass of its own kind, `standard-set-format-3`. For each study:

1. The writer, `deepseek/deepseek-flash` with thinking on, read the records and the paper as in the
   reading job. It listed the values of five labels only: `assay`, `rna_type`, `sample_mark`,
   `other_species` and `parental_copies`.
2. Jev, `typesafe/jev-1.14.0`, picked each sample's value, with the job's own questions.
3. Code put the five claims in place of the old `assay`, and kept every other claim, factor and passage.
4. For each claim that quoted only other samples' records, Jev picked the line of the sample's own record
   that says the value. When none does, the claim became `unknown`.

The passages of the old file keep their numbers, and new ones take the next. `assay` was asked again
because it now names the technology as exactly as the sources do, such as "10x 3' v3" in place of
"RNA-Seq". Six studies ran alone first. The other 44 ran only after all answers of the six were right.

Before the paid pass, the whole run was rehearsed on the 50 with a fake gateway that answered from a
table filled in by hand. It showed that all 50 files pass the format check, and that the only claims
whose quotes change are the 253 that an earlier count had found.

## What the trial runs changed

The six studies have 87 samples, so 435 answers. The first run got 15 of them wrong. So the questions were
changed, and the six ran again. Each run asked the writer anew, and its lists differed from run to run. That
is why the later changes are to what the options offer, and not only to their wording. "Rows met" counts the
22 rows of `expected.py` on the six, in its present form.

| Run of the six | Wrong | `unknown` where the record says it | Rows met |
| --- | --- | --- | --- |
| First | 15 | 7 | 14 |
| Second, options say whose record they quote | 1 | 6 | 16 |
| Third, the same code, new lists | 5 | 7 | 13 |
| Trial with each word offered alone | 7 | 5 | 18 |
| Trial with example libraries | 2 | 0 | 17 |
| Fifth, low-input kits named | 19 | 1 | 20 |
| Last, the one kept | 0 | 0 | 22 |

What went wrong, and what now prevents it:

| Slip | Example | Change |
| --- | --- | --- |
| One library's words were taken for another's | Bulk libraries of GSE329430 marked as pooled, from a line about its cell hashing | Each listed option says which record it is quoted from, with that sample's title |
| The writer missed one of several kinds | Only antibody tags listed, so the CMO libraries had no answer that fitted | Each fixed word is offered without a listed text too, and answers with one word share their probability |
| A right word came with another library's text | HTO libraries called "Cell-multiplexing oligonucleotide (CMO)" | The text stays only when the sample's own record says it |
| One protocol lists several kits | Four 10x kits in every record of GSE329430 | The writer names a library of each kind for each technology |
| A knockout was read as a mark by genotype | The OCM libraries of GSE329430 | The option names natural variants, as demuxlet or souporcell reads them |
| Tag libraries share the text of their protocols with the expression libraries of the same cells | Public tag and V(D)J libraries outside the 50 taken for ordinary RNA | The question holds the title of the sample |
| A kit hid the assay | The ribosome footprinting libraries of GSE97461 named by their SMARTer kit | A kit is named only for ordinary RNA-seq |

The trials cost $1.3176. Part of that paid for single questions on public libraries, inside and outside the
50, to choose between wordings.

## The pass

| Measure | First six | The other 44 | Total |
| --- | --- | --- | --- |
| Dollars paid | 0.0583 | 0.3242 | 0.3825 |
| Dollars without the answers cached from trials | 0.0727 | 0.3316 | 0.4043 |
| Requests sent | 97 | 976 | 1,073 |
| Settled | 6 | 44 | 50 |
| Unsettled or refused | 0 | 0 | 0 |

A study is unsettled when Jev left a question unanswered.

## What changed in the old claims

`compare.py` compares every claim of every sample, with the shared claims applied.

| Change | Claims |
| --- | --- |
| None | 14,615 |
| The same value, with a quote from the sample's own record | 239 |
| The same value, without a passage against it that speaks of other samples | 5 |
| `unknown` now, because the sample's own record does not say the value | 14 |
| `assay`, asked anew | 658 |
| Anything else, which would be an error | 0 |

The 14 values that became `unknown`:

| Study | Label | Value before | Samples |
| --- | --- | --- | --- |
| GSE125850 | `control_type` | input | 3 |
| GSE129928 | `genotype` | N2 | 1 |
| GSE140511 | `disease` | healthy | 1 |
| GSE254687 | `age` | 3-4 months old | 2 |
| GSE254687 | `dose` | 4 ug/g body weight | 2 |
| GSE254687 | `duration` | 6 h | 2 |
| GSE97461 | `strain` | C56BL/6J background | 3 |

Two of these were wrong before. The three libraries of GSE125850 are the ChIP libraries, and the one of
GSE129928 gives its strain as "mixed".

`study relations` gives the same groups for 48 of the 50 studies. In GSE125850 the three ChIP libraries are
now paired with their inputs, and one contrast is new. In GSE329430 a tag library no longer counts as a
replicate of an expression library.

Two things in the head of the files changed as well. Each file names the ontology snapshots of today's
store. GSE60340 also says that the full text of pmid:25483067 was read: the store holds it now, and the
five new labels rest on it. Its other claims still rest on the abstract.

## The answers against the records

`expected.py` holds the values that the spec promised, and what a trial run got wrong. All of its 32 rows are
right, over 14 studies.

A longer table gives the five labels of every library. For the first six it was read off the records after
their first run, and for the other 44 before they ran. In the 44, 3,476 of the 3,500 answers were right. The
other 24 are the technology of GSE222631, below. All 3,935 are right now.

## The names of the technologies

The 50 readings use 36 wordings for a technology, in `lists.tsv`. The lookup knew all but one. GSE222631 says
only "Illumina ultra-low input" for its 24 libraries of ordinary RNA. It does not say which kit that was, so
the support list now has it as a spelling of the general name `RNA-seq`, and the reads pick the line.

## What a person confirms

`lists.py` prints every label with a value that is not its default, every default where the record uses a word
of the rule, and every wording of a technology. The driver of stage 1 goes through them, and through the 14
dropped values, before the pull request with these files is merged.

## Limits

- The six are no independent test, because the questions were changed until their answers were right. The
  other 44 are a better one, but not a clean one: single libraries of some of them were among the ones that
  the wordings were chosen on.
- The four new labels were asked once, by the same two models that wrote the readings. Another run asks the
  writer anew, and its lists can differ.
- None of the 44 has pooled samples, a second species or tag libraries. Those labels are therefore tested only
  on three of the six, GSE274290, GSE329430 and GSE335500, and on the trials.
- `lists.py` finds an overlooked label only when the sample's own record uses one of the words that it
  looks for.

## Reproducing

The scripts are in `scripts/research/reading_format_3/`. They live under `scripts/`, not beside this page,
because every tracked Python file must sit inside the type checker's scope. `changes.tsv` and `lists.tsv`
in [the folder beside this page](reading-format-3-on-the-50-2026-12-29/) hold every row behind the tables.
The old files are at commit `954354be`.
