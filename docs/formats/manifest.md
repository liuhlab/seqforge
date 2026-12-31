# The manifest file

A dataset's **manifest** says what the data is: the library type, how the reads of each file are
laid out, the organism, and which files belong to which sample. The manifest file, `manifest.yaml`,
writes it down, one file per dataset and library type, in YAML, a plain-text format of fields and
lists. `seqforge compose` reads it with a recipe and writes a pipeline.

`seqforge manifest fill` writes the file from the FASTQ files and the archive's records. Nobody
edits it. The file records a hash of its two main sections, `experiment` and `library`, and every
command refuses a file whose sections no longer match it.

This page describes every field and every rule of the file. It is all you need to read one.

## A short example

This is part of the manifest that seqforge wrote for one mouse RNA-seq library of the BioProject
PRJNA1192296. Comments mark what is cut.

```yaml
format: 1
experiment:
  # ... the accessions cut
  organism:
    basis: asserted
    confidence: null
    evidence: [SAMN45105215]
    rung: 0
    value: 10090
  # ... the project cut
  samples:
  - accession: SAMN45105215
    file_uris: [SRR31555437_1.fastq.gz, SRR31555437_2.fastq.gz]
    sample_id: SAMN45105215
library:
  assay:
  - {chemistry: bulk-rnaseq, curie: 'EFO:0008896'}
  chemistry:
    basis: observed
    confidence: 0.96125
    evidence: [321387fe08dd0ff3d5707de1184dc2e3c29f574920e840949fbd67c84633ea32, 83a6049da788e19fa0fb3d7339618ae0df124a9a2216f7f19497877b3f729265]
    rung: 2
    value: [bulk-rnaseq]
  files:
  - {basename: SRR31555437_1.fastq.gz, read_id: R1, sha256: 321387fe08dd0ff3d5707de1184dc2e3c29f574920e840949fbd67c84633ea32, size_bytes: 6855414690, uri: SRR31555437_1.fastq.gz}
  - {basename: SRR31555437_2.fastq.gz, read_id: R2, sha256: 83a6049da788e19fa0fb3d7339618ae0df124a9a2216f7f19497877b3f729265, size_bytes: 7141124909, uri: SRR31555437_2.fastq.gz}
  onlists: []
  # ... the read layout cut
provenance:
  dataset_hash: 658380d9ecd2cf4e2cdb363c3ce60d6c3a16ab8770fb5fd552a14b44bff5b33e
  # ... the read counts and the versions cut
```

Read it from the top:

- `organism` is 10090, the NCBI taxonomy id of the mouse. The BioSample record in `evidence` says so.
- `samples` holds one sample with two files.
- `chemistry` says that this is bulk RNA-seq. seqforge decided it from the reads, and `evidence`
  names the two files that it read, each by its `sha256`.
- `files` holds one line per FASTQ file. `read_id` says which read of the library the file holds.
- `dataset_hash` is the hash of `experiment` and `library`. It identifies the dataset.

## Where the files are

| File | What it is |
| --- | --- |
| `seqforge/manifest.yaml` | A valid manifest. `seqforge manifest fill` writes it, and `seqforge run` does so as one of its steps. |
| `seqforge/<assay>/manifest.yaml` | The same, for a dataset whose samples were made with several library types: one manifest for each, in a folder named after its chemistry. |
| `seqforge/manifest.draft.yaml` | What `manifest fill` writes instead when the manifest has a problem. No other command reads it. Correct the cause and run `manifest fill` again. |

To check one file, run:

```bash
seqforge manifest validate seqforge/manifest.yaml
```

The check reads the file alone, and it needs no network. See [The check](#the-check).

## The fields

`manifest fill` writes every field below. It writes `null` or an empty list where there is nothing
to say. The check rejects a file that lacks one of them or has any other.

| Field | Holds |
| --- | --- |
| `format` | The whole number `1`, on the first line. See [When the format changes](#when-the-format-changes). |
| `experiment` | The organism, the samples and the project, from the archive's records or from a person. See [The experiment](#the-experiment). |
| `library` | The library type, the files and their reads, from the bytes of the files. See [The library](#the-library). |
| `provenance` | The hash of the two sections above, the read counts, and the versions that wrote the file. See [The provenance](#the-provenance). |

### Values with their evidence

Three fields are decisions or statements that could be wrong: `library.chemistry`,
`experiment.organism` and `experiment.accessions`. Each has these five parts:

| Part | Holds |
| --- | --- |
| `value` | The value. |
| `basis` | How seqforge knows it. `observed`: from the reads. `asserted`: a record, a document or a person says so. `inferred`: worked out from other facts. `user_confirmed`: a person gave it with a flag. |
| `evidence` | What the value rests on: the `sha256` of each file for the chemistry, and the accession of each sample record for the organism. |
| `confidence` | A number from 0 to 1, or `null` when the value was copied and nothing was judged. |
| `rung` | The step that settled the value, a whole number from 0 to 7. seqforge tries the cheap steps first. 0 is a record or a person, 2 is the shape of the reads, and 3 is a comparison with a list of barcodes. |

### The experiment

| Field | Holds |
| --- | --- |
| `organism` | The NCBI taxonomy id of the organism, such as `10090`, as a [value with its evidence](#values-with-their-evidence). |
| `accessions` | The accessions of the samples and of the project, as a value with its evidence. The list is empty for data that no archive holds. |
| `samples` | The samples. At least one. |
| `project` | The archive's project, or `null` when there is no record of one. |

Each entry of `samples` has:

| Field | Holds |
| --- | --- |
| `sample_id` | The sample's name: its BioSample accession, or a name taken from the file names or the record set. No two samples share one. |
| `accession` | The sample's accession in the archive, or `null`. |
| `file_uris` | The `uri` of each file of the sample. At least one. |

`project` has `accession`, `title`, `center` (who deposited the data), `data_type` and `released`
(the date that the project's record gives). Each is copied from the record, or `null`.

### The library

| Field | Holds |
| --- | --- |
| `chemistry` | The library type, as a [value with its evidence](#values-with-their-evidence). `value` lists the ids of one or more entries of the [knowledge base](../kb/index.md). It lists several when seqforge processes them in the same way and the reads cannot tell them apart, such as 10x 3' v3 and v3.1. |
| `assay` | One entry for each chemistry, in the same order: `chemistry` is its id, and `curie` is its term in the ontology of assays, such as `EFO:0009922`. |
| `files` | The data files. At least one. |
| `read_layout` | What each read of the library holds. |
| `onlists` | The barcode lists that the library uses. Empty for a library without cell barcodes. |

Each entry of `files` has:

| Field | Holds |
| --- | --- |
| `uri` | Where the file is, below the folder that all the files share. It is never an absolute path, so the manifest is the same on every computer. No two files share one. |
| `basename` | The file's name, as `manifest fill` was given it. It is the last part of `uri`, unless you gave a link that has another name than its file: `uri` then names the file, and `basename` the link. When that file is outside the folder that all the files share, `uri` names the link too. |
| `sha256` | The file's identity, 64 characters. It is not a checksum of the whole file, because seqforge never reads a whole FASTQ file. seqforge computes it from the name, the size and the first reads, or from the checksum that the archive gives. No two files share one. |
| `size_bytes` | The size of the file, compressed. |
| `read_id` | Which read of `read_layout` the file holds, such as `R1`. `index` marks a file of sample index reads, which the pipeline does not use. In a draft it can be `null`: seqforge found no read that the file fits. |

`read_layout` has `modality`, which is `rna`, `atac`, `protein`, `crispr` or `dna`, and `reads`. Each
entry of `reads` has:

| Field | Holds |
| --- | --- |
| `read_id` | The read's name, such as `R1`. |
| `strand` | `pos` or `neg`: the strand of the molecule that the read follows. |
| `min_len`, `max_len` | The shortest and the longest among the first reads of one file. seqforge measures one file for each read of the layout, so another file can hold shorter or longer ones. `min_len` is never above `max_len`. |
| `elements` | The parts of the read, in order. |

Each entry of `elements` has:

| Field | Holds |
| --- | --- |
| `role` | What the part is for: `CB` (cell barcode), `UMI` (unique molecular identifier), `cDNA`, `gDNA`, `index`, `linker`, `polyT` or `polyA`. |
| `region_type` | The same in the words of seqspec, a standard for describing reads: `barcode`, `umi`, `cdna`, `gdna`, `index5`, `index7`, `linker`, `poly_A`, `poly_t` or `custom_primer`. |
| `start` | The position of its first base, counted from 0. `null` for a part whose position changes from read to read. |
| `length` | Its length, when it is fixed. |
| `min_len`, `max_len` | The limits of its length, when it is not fixed. |
| `sequence` | Its bases, when they are always the same. |
| `onlist_ref` | The name of the barcode list that holds its possible values. |
| `anchor` | For a part whose position changes, how to find it: `relative_to` (`read_start`, `read_end` or `element`), `ref_element` and `ref_side` (which part, and its `start` or `end`), `offset` (how many bases from there), `motif` (bases to look for) and `max_mismatch` (how many of them may differ). |

Each entry of `onlists` has `name`, `uri` (where to download the list), `sha256` (a hash of the set
of barcodes, not of the file), `length` (the length of a barcode), `n_entries` (how many barcodes) and
`orientation_hint` (`forward`, `reverse_complement` or `null`).

### The provenance

| Field | Holds |
| --- | --- |
| `dataset_hash` | The hash of `experiment` and `library`. See [What moves the dataset hash](#what-moves-the-dataset-hash). |
| `estimated_reads` | The number of reads in each file, under the file's `sha256`. For a large file it is an estimate from the reads that seqforge read. |
| `kb_version` | The version of the knowledge base that decided the chemistry. |
| `seqforge_version` | The version of seqforge that wrote the file. |

## What is not in the file

- **What each sample was**, such as its tissue, strain or treatment. The study's
  [reading](reading.md) says that.
- **What to do with the data**, such as the genome to align to. The recipe, `processing.yaml`, says
  that. One manifest can have many recipes.

## What moves the dataset hash

Any change in `library` or `experiment` gives another `dataset_hash`. Nothing in `provenance` does,
and `format` does not either. So the check cannot see an edit there, such as another read count. `compose` names the pipeline folder after a hash that includes this
one, so two datasets never share a folder.

If you run `manifest fill` twice on the same files with the same records and flags, you get the same
hash.

## How to correct a manifest

Do not edit the file. An edited file shows neither who changed it nor what changed, and the check
rejects a change in `library` or `experiment`. Run `seqforge manifest fill` again on all of the dataset's files, with the flag that
corrects the value:

| To correct | Give `manifest fill` |
| --- | --- |
| The organism | `--organism` with a taxonomy id or a scientific name. `basis` then says `user_confirmed`. |
| The samples, the accessions or the project | `--accession` to fetch the archive's records, or `--records` with a record set. For files that no archive holds, `seqforge records new` drafts a record set that you can edit. |
| The chemistry, when the reads fit two equally well | `--assert-chemistry` with an id from the knowledge base. It cannot overrule what the reads show. |
| The files | Each data file of the dataset, once. |

No flag sets the other fields. `manifest fill` works them out from the files.

## An example with every part

This example is made up to show every part of the format: a 10x library type with a barcode list, two
samples, a project, and a file of sample index reads. Its accessions, names and numbers are not
real. It passes the check.

```yaml
format: 1
experiment:
  accessions:
    basis: asserted
    confidence: null
    evidence: []
    rung: 0
    value: [PRJNA900001, SAMN90000001, SAMN90000002]
  organism:
    basis: asserted
    confidence: null
    evidence: [SAMN90000001, SAMN90000002]
    rung: 0
    value: 10090
  project: {accession: PRJNA900001, center: Example University, data_type: Transcriptome or Gene expression, released: '2026-01-15', title: Liver of young and old
      mice}
  samples:
  - accession: SAMN90000001
    file_uris: [young/SRR90000001_I1.fastq.gz, young/SRR90000001_R1.fastq.gz, young/SRR90000001_R2.fastq.gz]
    sample_id: SAMN90000001
  - accession: SAMN90000002
    file_uris: [old/SRR90000002_R1.fastq.gz, old/SRR90000002_R2.fastq.gz]
    sample_id: SAMN90000002
library:
  assay:
  - {chemistry: 10x-3p-gex-v3, curie: 'EFO:0009922'}
  - {chemistry: 10x-3p-gex-v3.1, curie: 'EFO:0022980'}
  chemistry:
    basis: observed
    confidence: 0.98
    evidence: [1a5cbab3b80fa5cb2c400c929682cc59e33cc3cc7b7cf1cbb87125e1de52dede, 2a78c59591006c222018ee529e330449edc7ddb70cac64879730934068364877, 403655e77e3d7f3d146a6b097179df86e4a8bdb82d208265a5a8849b2d13e5a2,
      4088f5fb5a8d80006df733636b1c9284ad6679c0d483a1ddc232aee58476a80c, bc23211ed1bdcc6410a5e8b88b8beb1465e528a735f7243ab21873ac12965e27]
    rung: 3
    value: [10x-3p-gex-v3, 10x-3p-gex-v3.1]
  files:
  - {basename: SRR90000002_R1.fastq.gz, read_id: R1, sha256: 1a5cbab3b80fa5cb2c400c929682cc59e33cc3cc7b7cf1cbb87125e1de52dede, size_bytes: 876543210, uri: old/SRR90000002_R1.fastq.gz}
  - {basename: SRR90000001_I1.fastq.gz, read_id: index, sha256: 2a78c59591006c222018ee529e330449edc7ddb70cac64879730934068364877, size_bytes: 123456789, uri: young/SRR90000001_I1.fastq.gz}
  - {basename: SRR90000002_R2.fastq.gz, read_id: R2, sha256: 403655e77e3d7f3d146a6b097179df86e4a8bdb82d208265a5a8849b2d13e5a2, size_bytes: 2109876543, uri: old/SRR90000002_R2.fastq.gz}
  - {basename: SRR90000001_R2.fastq.gz, read_id: R2, sha256: 4088f5fb5a8d80006df733636b1c9284ad6679c0d483a1ddc232aee58476a80c, size_bytes: 2345678901, uri: young/SRR90000001_R2.fastq.gz}
  - {basename: SRR90000001_R1.fastq.gz, read_id: R1, sha256: bc23211ed1bdcc6410a5e8b88b8beb1465e528a735f7243ab21873ac12965e27, size_bytes: 912345678, uri: young/SRR90000001_R1.fastq.gz}
  onlists:
  - {length: 16, n_entries: 6794880, name: 3M-february-2018, orientation_hint: forward, sha256: 53d8182fd8d4c705ff99b6a583c640e28f58b847ac5bc7b20bb8f4f11ebe50ee,
    uri: 'https://teichlab.github.io/scg_lib_structs/data/10X-Genomics/3M-february-2018.txt.gz'}
  read_layout:
    modality: rna
    reads:
    - elements:
      - {anchor: null, length: 16, max_len: null, min_len: null, onlist_ref: 3M-february-2018, region_type: barcode, role: CB, sequence: null, start: 0}
      - {anchor: null, length: 12, max_len: null, min_len: null, onlist_ref: null, region_type: umi, role: UMI, sequence: null, start: 16}
      max_len: 28
      min_len: 28
      read_id: R1
      strand: pos
    - elements:
      - {anchor: null, length: null, max_len: null, min_len: null, onlist_ref: null, region_type: cdna, role: cDNA, sequence: null, start: 0}
      max_len: 91
      min_len: 91
      read_id: R2
      strand: pos
provenance:
  dataset_hash: 0a63d3bfb191d8c7cf5f1b3a6c96e69ea363ae92921b6ea65f0d5edb71d7c27d
  estimated_reads: {1a5cbab3b80fa5cb2c400c929682cc59e33cc3cc7b7cf1cbb87125e1de52dede: 47000000, 2a78c59591006c222018ee529e330449edc7ddb70cac64879730934068364877: 52000000,
    403655e77e3d7f3d146a6b097179df86e4a8bdb82d208265a5a8849b2d13e5a2: 47000000, 4088f5fb5a8d80006df733636b1c9284ad6679c0d483a1ddc232aee58476a80c: 52000000, bc23211ed1bdcc6410a5e8b88b8beb1465e528a735f7243ab21873ac12965e27: 52000000}
  kb_version: 2026.8.8
  seqforge_version: 2026.12.1
```

## How code writes the file

`manifest fill` writes the format number first, then every section and field in alphabetical order. A
list of plain values takes one line, and so does a small group of fields, such as a data file or a
sample's project. Lines wrap at about 160 characters. The check reads the content and accepts any
layout.

## The check

`seqforge manifest validate <file>` reads one file and prints one JSON object:

```json
{
  "file": "seqforge/manifest.yaml",
  "format": 1,
  "valid": false,
  "problems": [
    {"field": "provenance.dataset_hash", "reason": "not the hash of library and experiment: they changed after `manifest fill` wrote them. Run `seqforge manifest fill` again: --organism, --accession or --records, and --assert-chemistry each correct a value."},
    {"field": "experiment.samples[1].sample_id", "reason": "the same sample_id as experiment.samples[0]. Run `seqforge manifest fill` again: --accession or --records sets the samples."}
  ],
  "blockers": [],
  "warnings": []
}
```

`file` is the path you gave. `format` is the format number that the check accepts. Each problem names
the field, the reason and what to do. `experiment.samples[1]` is the second entry of
`experiment.samples`. `blockers` and `warnings` are there only when the shape of the file is right.

| Exit code | Meaning |
| --- | --- |
| 0 | The file is valid. It can still have warnings. |
| 3 | The file is rejected. `problems` and `blockers` say why. |
| 2 | The file cannot be read. A file that is not UTF-8 text cannot be read. |

The check rejects a file for any of these reasons:

- **The format number is wrong or missing.** The check asks about it first, and alone.
- **The shape is wrong.** A field is missing, or the format has no such field. A key is written
  twice. A value has the wrong type, such as a number in quotes, or a form that its field does not
  allow, such as an absolute path. The text is not YAML. For a problem with the whole file, the
  field is `(file)`.
- **`library` or `experiment` changed** after `manifest fill` wrote the file, so they do not match
  `dataset_hash`.
- **Its parts disagree.** The rules are below.
- **It has a blocker**, a reason why `compose` could not make a correct pipeline: a file whose
  `read_id` is `null` or names no read of the layout, a read of the layout that no file holds, a
  sample that names a file that is not in `files`, or no chemistry. Each blocker has a `code`, a
  `message` and a `remedy`.

The rules between the parts are:

- The file lists at least one data file and at least one sample.
- Each data file belongs to exactly one sample, and each sample has at least one data file.
- No two samples share a `sample_id`, and no two data files share a `uri` or a `sha256`.
- `estimated_reads` has one count for each data file and no other count.
- The `evidence` of the chemistry names each data file and nothing else.
- The knowledge base has an entry for each chemistry.
- `assay` names only chemistries of `chemistry`, in the same order. It can leave out one whose
  knowledge base entry has no assay id.
- In each read of the layout, `min_len` is not above `max_len`.

A warning does not make a file invalid. There are two: a barcode list that the layout names and
`onlists` does not hold, and a chemistry with a low confidence.

The check does not open the FASTQ files, and it does not judge whether the chemistry or the samples
are right.

`seqforge manifest hash <file>` prints the hash of the content and the hash that the file records,
and says whether they match. It prints both for a changed file too.

## When the format changes

There is one format at a time. `format` is a whole number, and the check accepts only the current
one. A file with another number, or with none, is rejected, and the message says to run
`manifest fill` again.

A change that adds, renames or drops a field always raises the number, even when the field is
optional. The check asks for every field, so it would reject every file from before the change.

Files from before the format had a number have no `format` line. If such a file has the fields of
this page, add the line `format: 1` at the top. The hash leaves that line out, so the dataset keeps
its identity. Otherwise, run `manifest fill` again.
