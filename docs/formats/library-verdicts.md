# The verdict file

A **verdict** is what seqforge concludes about one library: process it, ask a person about it, or
refuse it. In GEO, the Gene Expression Omnibus, a library is usually one Sample, with an id such as
`GSM9703838`. [When seqforge refuses a library](../how-it-works/refusal.md) gives the rule that a
verdict follows.

The verdict file, `library_verdicts.yaml`, writes the verdicts of a dataset down, with the reasons
and the words that back them. It is YAML, a plain-text format of fields and lists.

**No command writes this file yet, and seqforge gives no verdicts yet.** This page is the format that
the file will have. You can already [check a file](#the-check) against it, such as one that you
write by hand.

## A short example

These are three of the 20 libraries of the GEO study GSE329430. A person gave the verdicts by hand,
from the rule. The quotes come from the study's records, and the scores under `reads` come from
seqforge, which looked at the first 20,000 reads of each library. Each `p` is made up. A comment
marks each cut.

```yaml
format: 1
study: GSE329430
# ... reading_hash and support_list_hash cut
kb_version: 2026.8.8
resolve_version: 2026.12.2
seqforge_version: 2026.7.2.dev960+g43c664c10
passages:
  1:
    record: [GSM9703838, GSM9703840]
    field: Sample_title
    quote: HSPC from WT and 5xFAD skull and femur BM, lane 1
  2: {record: GSM9703840, field: Sample_characteristics_ch1, quote: 'CMO301 is 5xFAD femur, CMO303 is WT femur'}
  5:
    record: [GSM9703840, GSM9703841]
    field: Sample_description
    quote: Read 2 file contains CMO reads.
  16:
    record: [GSM9703851, GSM9703852, GSM9703853, GSM9703854, GSM9703855, GSM9703856, GSM9703857]
    field: Sample_title
    quote: bulk RNAseq
  17: {record: each_sample, field: Sample_organism_ch1, quote: Mus musculus}
  # ... the other passages cut
libraries:
  GSM9703838:
    biosample_accession: SAMN57541506
    verdict: refuse
    reasons:
      mark_in_second_library:
        library: GSM9703840
        quoted: [1, 2]
        p: 0.9
    reads: {10x-3p-gex-v3: 0.84, 10x-3p-gex-v3.1: 0.84}
  GSM9703840:
    biosample_accession: SAMN57541504
    verdict: refuse
    reasons:
      tags_only:
        quoted: [5]
        p: 0.9
    reads: {10x-3p-gex-v3: 0.4, 10x-3p-gex-v3.1: 0.4}
  GSM9703851:
    biosample_accession: SAMN57541493
    verdict: process
    quoted: [16, 17]
    p: 0.9
    reads: {bulk-rnaseq: 0.98}
  # ... the other 17 libraries cut
```

Read it from the libraries outward:

- `GSM9703838` holds the cells of wild-type (WT) and 5xFAD mice together. Tags in another library,
  `GSM9703840`, say which mice each cell came from. Passages 1 and 2 quote the records that say so.
  seqforge has no step that reads the two libraries together, so the verdict is to refuse.
- `GSM9703840` is that other library. It holds only tags.
- The reads of both libraries fit 10x 3' v3 best. Only the records say that one of them holds tags.
- `GSM9703851` is ordinary bulk RNA-seq from mouse. Its record says so, and its reads fit that entry.

## Where the file is

The file will sit at the top of a dataset's `seqforge/` folder, beside `manifest.yaml` and
`sample_metadata.tsv`. A dataset has one verdict file, also when its libraries end up in several
manifests. Each run will write the file again, so an answer typed into it would be lost.

It is not the `verdict.yaml` of the standard set. That file holds a second model's judgement of a
draft, and [Files from the hand work](../hand-work-files.md) describes it.

## The fields

The check rejects a file with any other field.

| Field | Holds |
| --- | --- |
| `format` | The whole number `1`. See [When the format changes](#when-the-format-changes). |
| `study` | The name of the study, such as `GSE329430`. |
| `reading_hash` | The content hash of the study's [reading](reading.md) that the verdicts rest on. |
| `support_list_hash` | One content hash of the support list and the table of technology names. The support list says which technologies, kinds of RNA and species seqforge takes. |
| `kb_version` | The version of the knowledge base, which holds the technologies that the reads are compared with. |
| `resolve_version` | The version of the code that compares the reads with the knowledge base. |
| `seqforge_version` | The version of seqforge that wrote the file. |
| `passages` | The quotes, each under its number. It may be empty: `{}`. See [Passages](#passages). |
| `libraries` | One entry for each library that has a verdict. It is `{}` when none has. |
| `no_verdict` | One entry for each library that has none. It is absent when every library has a verdict. |

`study` and `reading_hash` go together. A dataset without a reading, such as your own sequencing, has
neither. Every other field is required, except `no_verdict`. Each hash is 64 characters, the digits
and the letters `a` to `f`.

### When a verdict is out of date

A verdict is out of date when one of these four values is no longer today's value: `reading_hash`,
`support_list_hash`, `kb_version` or `resolve_version`. The remedy is to run seqforge again. No
command compares the values yet. `seqforge_version` is there for a person to look up. It does not
count, because it changes with every change to the code.

## One entry for each library

The key of an entry is the library's id in the reading, which is its GEO Sample. For a dataset
without a reading, it is the `sample_id` of the manifest.

| Field | When | Holds |
| --- | --- | --- |
| `biosample_accession` | when it is known | The library's id in BioSample, the archive of sample records. It finds the library's sample in the manifest. |
| `verdict` | always | `process`, `ask` or `refuse`. |
| `reasons` | for `ask` and `refuse` | Every reason that holds, under its name. At least one. |
| `quoted` and `p` | for `process` | The same as in a reason. |
| `reads` | when seqforge looked at the reads | The knowledge base entries that fit the reads best, each with its score from 0 to 1. `{}` says that no entry fits. |

### Reasons

The names of the reasons are fixed. A refusal takes the ten names under
[Reasons for a refusal](../how-it-works/refusal.md#reasons-for-a-refusal), and a question the four
under [When seqforge asks](../how-it-works/refusal.md#when-seqforge-asks). Those tables say what each
name means. Each reason holds these fields:

| Field | When | Holds |
| --- | --- | --- |
| `quoted` | when a quote backs it | The numbers of the passages. At least one of them has to cover the library. |
| `p` | when a claim of the reading backs it | The lowest `p` among the claims that it rests on. |
| `technology` | `technology_not_on_list` | The name of the technology, or `unknown`. |
| `species` | `species_not_on_list` and `two_species` | The name of the species. For `two_species`, a list with the name of each. |
| `library` | `mark_in_second_library` | The library that holds the tags, or `null` when the study has no sample for it. A dataset can hold only part of a study, so the file does not have to list this library. |
| `question` | every reason of an `ask` | The question that a person reads. |

`p` is the chance, from 0 to 1, that a claim is right, as a model judged it. It is copied from the
reading, so a file without a reading has none. It is there for a person, who can look at the least
certain verdicts first, and it does not change a verdict.

## What backs a verdict

- **A refusal needs a quote for each reason, and nothing else.** So seqforge can refuse a library
  before it downloads the reads. There is one exception: `technology_not_on_list` can stand without a
  quote when the library has `reads`. Reads that fit no line of the support list are enough for it.
- **To process a library takes both**, a quote and reads that fit an entry.
- **A question can stand without a quote.** When no source names the species, there is nothing to
  quote.

### Passages

A quote is written once in the file, however many verdicts it backs. `passages` is keyed by number,
a whole number of 1 or more. Each passage holds the quote and where it comes from, in one of three
ways.

| Field | Holds |
| --- | --- |
| `quote` | The words, copied from the source. It cannot be empty. |
| `record` and `field` | For a quote from an archive record: the record, and the field of it. |
| `paper` and `section` | For a quote from a paper: the paper, written `pmid:<number>`, and the section of it. |
| `person` and `date` | For something a person said: who said it, and on which day, written `2026-12-27`, with or without quotes. |

The first two ways are the same as in a [reading](reading.md#passages). `record` takes one id, a list
of ids, or the word `each_sample`. Only this file takes the third way. A bounds file and a reading
cannot quote a person.

### Which libraries a passage covers

A quote about one sample says nothing about another. So `quoted` has to list at least one passage
that covers the library. It can list others beside it.

| Where the passage comes from | The libraries it covers |
| --- | --- |
| The record of a GEO Sample or of a BioSample | That sample alone. |
| A list of such records | Each sample on the list. |
| `each_sample` | Every library. |
| The record of a Series, or a paper | Every library. |
| A record of the Sequence Read Archive, such as that of the run `SRR20172077`, or the record of a project | Every library, because the file does not say which library a run belongs to. |
| A person | Every library. |

In the short example, passage 2 comes from the record of `GSM9703840` alone, so it cannot back the
verdict on `GSM9703838` by itself. Passage 1 comes from the records of both.

A record of any other form covers no library, so a mistyped id backs nothing. In a dataset without a
reading, a library goes by its `sample_id`, which is usually a BioSample. Quote the BioSample's record
there: the file cannot say which GEO Sample is the same library.

The check sees only where a quote was read. A paper covers every library, also when the quoted
sentence is about one of them.

## Libraries without a verdict

A verdict judges the library as it was deposited. When a file on your computer, a setting or the run
itself is the problem, the library gets no verdict. It is listed under `no_verdict`, so every
library is in the file exactly once.

| Field | Holds |
| --- | --- |
| `biosample_accession` | The same as above, when it is known. |
| `blocker` | The code of the problem, as `seqforge run` prints it, such as `TRUNCATED_GZIP`. It is absent when the run stopped without a code, as it does when an archive gives no records. |
| `step` | The step of `seqforge run` that stopped: `records`, `harvest`, `manifest`, `processing` or `compose`. |

## An example with every part

This example is made up to show every part of the format. No such study exists. Its accessions have
nine digits and start with `999999`, which no real one does. Its quotes, scores and hashes are not
real either. It passes the check.

```yaml
format: 1
study: GSE999999001
reading_hash: 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
support_list_hash: fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210
kb_version: 2026.8.8
resolve_version: 2026.12.6
seqforge_version: 2026.7.2
passages:
  1:
    record: [GSM999999001, GSM999999002]
    field: Sample_title
    quote: Spleen cells of an old and a young mouse, pool A
  2: {record: GSM999999002, field: Sample_description, quote: Tag 1 is the old mouse and tag 2 is the young mouse}
  3: {record: GSM999999003, field: Sample_title, quote: 'Whole spleen, bulk RNA-seq'}
  4: {record: each_sample, field: Sample_organism_ch1, quote: Mus musculus}
  5:
    record: [GSM999999004, GSM999999005]
    field: Sample_extract_protocol_ch1
    quote: Cells of three mice were labeled with a sample-tag kit and pooled
  6:
    person: the first author, by email
    date: 2026-12-27
    quote: The files were split by mouse before the upload, so GSM999999005 holds one mouse
  7:
    paper: pmid:999999001
    section: Methods
    quote: Single cells were captured on a 10x Chromium with the 3' v3 kit
libraries:
  GSM999999001:
    biosample_accession: SAMN999999001
    verdict: refuse
    reasons:
      mark_in_second_library:
        library: GSM999999002
        quoted: [1, 2]
        p: 0.94
    reads: {10x-3p-gex-v3: 0.84, 10x-3p-gex-v3.1: 0.84}
  GSM999999002:
    biosample_accession: SAMN999999002
    verdict: refuse
    reasons:
      tags_only:
        quoted: [2]
        p: 0.97
  GSM999999003:
    biosample_accession: SAMN999999003
    verdict: process
    quoted: [3, 4]
    p: 0.98
    reads: {bulk-rnaseq: 0.98}
  GSM999999004:
    biosample_accession: SAMN999999004
    verdict: ask
    reasons:
      samples_unclear:
        question: The record names a sample-tag kit. Were the files split by mouse before they were uploaded?
        quoted: [5]
        p: 0.62
    reads: {10x-3p-gex-v3: 0.83, 10x-3p-gex-v3.1: 0.83}
  GSM999999005:
    biosample_accession: SAMN999999005
    verdict: process
    quoted: [4, 6, 7]
    p: 0.91
    reads: {10x-3p-gex-v3: 0.85, 10x-3p-gex-v3.1: 0.85}
  GSM999999006:
    biosample_accession: SAMN999999006
    verdict: refuse
    reasons:
      technology_not_on_list:
        technology: unknown
    reads: {}
no_verdict:
  GSM999999007: {biosample_accession: SAMN999999007, blocker: TRUNCATED_GZIP, step: manifest}
```

- `GSM999999004` waits for an answer. The records raise a point and leave it open, so the question
  has a quote.
- `GSM999999005` had the same open point, and a person answered it. The answer is passage 6.
- `GSM999999006` has no quote. No record names its technology, and its reads fit no entry.
- The download of `GSM999999007` stopped halfway. That says nothing about the library, so it has no
  verdict.

## The check

`seqforge verdicts validate <file>` reads one file and prints one JSON object. It needs no model and
no network.

```json
{
  "file": "library_verdicts.yaml",
  "format": 1,
  "valid": false,
  "problems": [
    {"field": "libraries.GSM999999002.reasons.tags_only.quoted", "reason": "passage 9 does not exist"},
    {"field": "resolve_version", "reason": "missing"}
  ]
}
```

`file` is the path you gave. `format` is the format number that the check accepts. Each problem
names the field and the reason.

| Exit code | Meaning |
| --- | --- |
| 0 | The file is valid. |
| 3 | The file is rejected. `problems` lists why. |
| 2 | The file cannot be read. A file that is not UTF-8 text cannot be read. |

The check rejects a file with a field that is missing, unknown or of the wrong type, and a file that
breaks one of these rules between the fields:

- A verdict and each of its reasons have what backs them.
- A reason is on the list of its verdict, and it has the fields that the table gives it.
- Every number in `quoted` is a passage in the file, and one of those passages covers the library.
- Every passage says where it comes from, in one of the three ways.
- `library` names another library. When the file gives that library a verdict, its reasons include
  `tags_only`.
- A library is in `libraries` or in `no_verdict`, and not in both. The file has at least one
  library.
- `study` and `reading_hash` are both there or both absent. A file without them has no `p`.

It also rejects these, as the checks of the [bounds file](bounds.md#the-check) and the
[reading file](reading.md#the-check) do:

- **Text that is not YAML, or YAML that is not a mapping of fields.** The problem's field is
  `(file)`.
- **A wrong or missing `format`.** The check asks about the format number first, and alone.
- **A key that one mapping writes twice.** Plain YAML keeps the last of the two and reports nothing,
  so a second entry for one library would replace the first unseen.
- **A value of the wrong type**, such as a number in quotes.

The check asks only whether the file is well formed. It opens no record, so it does not look for a
quote in its source, and it does not judge whether a verdict is right. If a library names the wrong
one of two tag libraries, the check accepts it. Only a person who reads the quotes can see that.

## When the format changes

There is one format at a time. `format` is a whole number, and the check accepts only the current
one. A file with another number is rejected, and the message names the number that the check
expected. The next run will write the file again, so nobody has to convert an old one.
