# When seqforge refuses a library

A study can hold libraries that seqforge should not process. This page says which libraries those
are, which ones need an answer from a person first, and what each reason means. In GEO, a library is
usually one Sample, with an id such as `GSM9703838`.

**seqforge gives no verdicts yet.** This page is the rule that a verdict follows. It does not
describe what a run does today. A run can still compile a library that this page refuses, with no
warning, so check your libraries against this page before you trust their counts. The
[verdict file](../formats/library-verdicts.md) has a written format already, and no command writes it
yet.

## The rule

seqforge gives each library one verdict: process, ask or refuse.

**seqforge refuses a library when the standard pipeline would give wrong numbers, or would lose what
the library was made to measure.** The standard pipeline is the one that seqforge would write
for the library.

- **Only what the support list names is processed.** The support list has a line for each technology,
  with the kinds of RNA that the line takes, and a table of species. A line can have a condition of
  its own. For example, SPLiT-seq passes only with one sample per library. The
  [knowledge base page](../kb/index.md#what-seqforge-processes) shows the whole list.
- **Each library is judged on its own.** A study with one library to refuse still gets its ordinary
  libraries processed.
- **A missed refusal is the worst error.** Its numbers look normal, and nobody looks again.
- **An unused UMI is not a reason to refuse.** A UMI is a random tag on each molecule. A library that
  loses only that is processed.

The next four sections apply the rule to the cases where it is hard to see, with public libraries as
examples. A word such as `tags_only` is the reason for the verdict.
[Reasons for a refusal](#reasons-for-a-refusal) explains each one.

## Several samples in one library

A **mark** is what tells the samples of one library apart. It can sit in a second library (cell
hashing), in the cell barcode (on-chip multiplexing, SPLiT-seq), or in the genotype of the cells.

<!-- Perturb-seq is the name of a method, and Lab.Jargon reads it as the verb. -->
<!-- vale Lab.Jargon = NO -->

- **Refuse** a library when the study distinguishes its samples and the result cannot say which
  sample each cell or read came from.
- **Refuse** the expression library of a single-cell CRISPR screen (Perturb-seq). The result cannot
  say which guide each cell received.
- **Process** a library that holds one sample, even if its cells carry a tag. The same applies when
  the depositor split the files by sample, and when several animals were combined into one sample on
  purpose.
- **Process** an expression library whose partner library only adds a measurement of the same cells,
  such as surface proteins or T cell receptors.

<!-- vale Lab.Jargon = YES -->

| Library | Verdict | Why |
| --- | --- | --- |
| `GSM9703838` in GSE329430, wild-type (WT) and 5xFAD mouse cells, with sample tags in `GSM9703840` | refuse, `mark_in_second_library` | Nothing in the result separates WT from 5xFAD |
| `GSM8797509` in GSE289721, the expression library of a CRISPR screen | refuse, `mark_in_second_library` | Another library says which guide each cell received |
| `GSM9703847` in GSE329430, on-chip multiplexing | refuse, `mark_in_cell_barcode` | The mark is bases 8 and 9 of the cell barcode, and no step reads it |
| `GSM5945058` in GSE198323, SPLiT-seq of four specimens | refuse, `mark_in_cell_barcode` | The mark is in the cell barcode here too, and the record says "non-demultiplexed" |
| `GSM8098645` in GSE256448, cells of several donors, split by genetic variants | refuse, `mark_in_genotype` | Only the genotype of a cell says which donor it came from |
| `GSM5967896` in GSE199243, SPLiT-seq of one specimen | process | It holds one sample |

## What the library holds

- **Process** a library when counts per gene are what it was made to measure, as in TRAP-seq, RiboTag
  and polysome-bound RNA. The metadata has to say what was enriched, how, and from which cells. The
  sample table, `sample_metadata.tsv`, [shows all three](compiler.md#joining-a-studys-reading), even
  when every sample shares them.
- **Process** bulk RNA-seq of nuclei, with the same kind of label. Counts over exons stay valid. The
  bulk pipeline does not count reads in introns, and the label has to say so.
- **Refuse** a library whose signal is not a count per gene. The three kinds are listed below.
- **Refuse** a library that holds only chosen genes. Examples are T cell and B cell receptors (V(D)J)
  and a panel of genes, as in BD Rhapsody Targeted. Its reads look like those of an expression
  library, but its counts say nothing about all the other genes. The expression library of the same
  cells is still processed.
- **Refuse** a library that holds only tags, such as sample tags or antibody tags. Its reads are tag
  sequences, so gene counts from them mean nothing.

A signal that is not a count per gene is one of these:

- a position on the RNA, as in Ribo-seq, CLIP and m6A sequencing
- a ratio to an input library, as in RIP-seq
- RNA that is still being made, as in chromatin-associated RNA-seq. It is counted over whole genes,
  introns included, and the bulk pipeline counts only exons.

| Library | Verdict | Why |
| --- | --- | --- |
| The 16 TRAP-seq libraries of GSE97461, D1 and D2 neurons | process | They measure counts per gene, and the label names the enrichment |
| The NeuN nuclei of GSE115244, bulk RNA-seq | process | Counts over exons stay valid, and the label says nuclei |
| The 3 ribosome footprinting libraries of GSE97461 | refuse, `technology_not_on_list` (Ribo-seq) | The signal is a position on the RNA |
| `GSM5772947` in GSE193728, chromatin-associated RNA of an F1 hybrid | refuse, `technology_not_on_list` (chromatin-associated RNA-seq) and `parental_copies` | Introns are not counted, and the study needs the parental copies apart |
| `GSM8436476` in GSE273758, the T cell receptors of a 10x 5' experiment | refuse, `technology_not_on_list` (V(D)J) | It holds only chosen genes |
| `GSM9703840` in GSE329430, the tag library | refuse, `tags_only` | Its reads are tags |

## Material that differs from the reference genome

- **Refuse** a library whose species is not in the support list's table.
- **Refuse** a library from a cross when the study needs the two parental copies of each gene apart
  (allele-specific expression). The pipeline gives one count per gene.
- **Process** a cross or a single strain when the study uses total counts. The metadata names the
  strain. Counts of a wild-derived strain such as CAST/EiJ are biased. In CAST liver, 25% of the
  expressed genes differ by more than 10% between alignment to the standard transcripts and to CAST
  ones ([Munger et al. 2014](https://pmc.ncbi.nlm.nih.gov/articles/PMC4174954/)).
- **Refuse** a library that holds RNA of two species, unless the pipeline maps it to one reference
  built from both genomes. Against one genome, reads of the other species are lost or counted on the
  wrong genes. If the cells of one species were sorted out before sequencing, the library is
  processed. If the authors only left its reads out afterwards, it is refused, because seqforge
  starts from the raw files.

Not everything foreign in a library counts as a second species:

- Cells or RNA of another species count, even when they were added as a spike-in. The fly cells in
  GSE208348 are an example, and they lead to a refusal with `two_species`.
- Synthetic spike-ins such as ERCC do not count, because they are not a species.
- A virus, a bacterium or a parasite counts only when the study counts its genes too.

| Library | Verdict | Why |
| --- | --- | --- |
| `GSM3983984` in GSE135032, killifish muscle | refuse, `species_not_on_list` (*Nothobranchius furzeri*) | The table does not have this species |
| GSE232546, RNA-seq of B6 x CAST mouse hippocampus | refuse, `parental_copies` | The study needs the parental copies apart |
| `GSM8406801` in GSE272616, a parental strain in a study of worm hybrids | process | It is a single strain, CB4108, and not a cross |
| `GSM8238055` in GSE266161, mouse and human cells mixed | refuse, `two_species` (*Homo sapiens*, *Mus musculus*) | Its pipeline cannot use a reference built from two genomes |
| GSE202324, mouse lung infected with influenza | process | The study does not count the genes of the virus |

## Controls

A control gets the verdict of the method that made it.

- **Refuse** a control that went through the special method itself, such as the IgG control of a
  RIP-seq experiment, or a NASC-seq cell without 4sU. 4sU is the label that marks new RNA in NASC-seq.
- **Process** a control that is ordinary RNA-seq, such as the input library of a RIP-seq or m6A
  experiment. The metadata marks it as an input. RNA-seq made alongside Ribo-seq is ordinary RNA-seq
  too.

| Library | Verdict | Why |
| --- | --- | --- |
| `GSM3669614` in GSE128273, a NASC-seq cell without 4sU | refuse, `technology_not_on_list` (NASC-seq) | NASC-seq is not supported, whatever the label state is |

## Reasons for a refusal

Every refusal and every question carries at least one reason from a fixed list. After a run that
nobody watched, the counts by reason show what to support next. Each refusal reason therefore stands
for one thing that is missing.

| Reason | A library carries it when | What is missing |
| --- | --- | --- |
| `technology_not_on_list`, with the name | no line of the support list takes its technology or its kind of RNA, or its reads fit no line | a line for it, with a pipeline |
| `species_not_on_list`, with the name | the species table does not have its species | the genome of that species in `liulab-genome`, the lab's genome package, and a row in the table |
| `two_species`, with both names | it holds RNA of two species, and its pipeline cannot use a reference built from both | a reference built from both genomes, and a pipeline that can use it |
| `mark_in_second_library` | another library says which sample each cell came from, or which guide it received | a step that reads the two libraries together |
| `mark_in_cell_barcode` | part of the cell barcode says which sample each cell came from | a step that reads that part |
| `mark_in_genotype` | only the genotype of a cell says which sample it came from | a step that splits the cells by genotype |
| `tags_only` | it holds only sample tags, antibody tags or guides | a pipeline that counts tags |
| `parental_copies` | the study needs the two parental copies of each gene apart | a count for each copy |
| `read_not_deposited` | the archive has no usable copy of a read that the line needs | the read itself, which only the depositor has |
| `barcodes_only_in_bam` | the depositor uploaded the cell barcodes inside a Cell Ranger BAM file, and not as a read | a step that turns the BAM file back into FASTQ |

Some libraries need a word on which reason they get:

- **A signal that is not a count per gene** has no reason of its own. Ribo-seq, RIP-seq and
  chromatin-associated RNA carry `technology_not_on_list`, and the name tells them apart. A library
  that holds only chosen genes carries the same reason.
- **A pooled plate method**, such as DRUG-seq, carries only `technology_not_on_list`. Its barcode
  names a sample and not a cell, so support for the method includes reading that barcode.
- **A tag library** carries only `tags_only`.
- **A library that breaks the condition of its own line** carries the reason behind that condition.
  This is why SPLiT-seq of several specimens carries `mark_in_cell_barcode`.

The list is closed. When a library has to be refused and none of the reasons fits, a person adds one,
with that library as its example.

### A library with several reasons

seqforge checks every reason and writes all that hold, in the order of the table. One refusal reason
is enough to refuse the library, and seqforge then asks nothing.

A count by reason gives two numbers: the libraries that carry the reason, and the libraries that
carry no other. The second number says how many libraries one addition would let through. The count
also gives the number of studies, because one study can hold hundreds of libraries. GSE128273 has 784
samples.

### How a technology gets its name

The support list names each technology that seqforge takes. The table of names holds technologies and
kinds of RNA that it does not take. Both give the standard name and the other ways to write it, and
code looks the name up there. When neither has a name, the verdict keeps the wording of the record
until a person adds it.

A row of the table of names can stop a library, and it never lets one through. A record can write a
name that is not on the support list together with one that is. The name that is not on the list then
wins, so `10x 5' V(D)J` is V(D)J and not 10x 5' gene expression. seqforge refuses a technology that
is not on the support list, whether or not the table of names has it.

When the reads fit no line and no record names a technology, the name is `unknown`. A species goes by
its scientific name.

## When seqforge asks

seqforge asks a person when both of these hold:

1. A deciding fact is missing, or the records contradict each other about it.
2. At least one possible answer leads to processing.

When every answer leads to a refusal, seqforge refuses at once. When it does ask, it asks for every
missing fact at once. The deciding facts are the ones that these four questions ask for:

| Reason | The question for a person |
| --- | --- |
| `technology_unclear` | Which line of the support list is it, by its technology and by what was done to its RNA, such as enrichment or labelling? |
| `species_unclear` | Which species is it, and is a second one mixed in? |
| `samples_unclear` | Which sample does each cell or file belong to? |
| `parental_copies_unclear` | For a cross with a wild-derived strain, does the study need the two parental copies of each gene apart? |

A fact that no record states is not always missing:

- The technology and the species must always be known.
- Any other fact is missing only when the records raise it and leave it open. For example, they name
  a tagging kit, no other library holds the tags, and nothing says whether the files were split.
- A special step that the records never mention counts as not done, unless the reads show otherwise.
- A missing label that the rule does not use, such as sex or age, is recorded as unknown and raises no
  question.

`technology_unclear` covers five cases:

- Two lines fit the reads.
- The reads and the records name different lines.
- The archive's category and the text disagree.
- No record says what the library is.
- The reads show a pattern that no record explains.

| Library | Verdict | Why |
| --- | --- | --- |
| The 10x libraries of GSE126954 | ask, `technology_unclear` | The reads fit both 3' v2 and 5' v2 |
| GSE222638, filed as RIP-Seq | ask, `technology_unclear` | The text says RiboTag |
| `GSM3351628` in GSE118944, bulk RNA-seq | ask, `technology_unclear` | Half of its first 2,000 reads start with one of six 10-base sequences, and its record does not say why |
| `GSM8446960` in GSE274290, BD Rhapsody with sample tags | ask, `samples_unclear` | The record does not say whether the files were split |

Sequencing that was never deposited has no public record. A person states the deciding facts once,
before seqforge gives a verdict.

## When seqforge gives no verdict

A verdict judges the library as it was deposited. Some problems say nothing about the library:

- A file on this computer is wrong, such as a download that stopped halfway.
- A setting or an input is wrong, such as a mouse genome for human data, or a paper from another
  study.
- The run stopped, for example because the model budget ran out.

seqforge then gives no verdict. It lists the library apart, with the blocker code, such as
`CORRUPT_FASTQ`, and the step where it stopped. Once someone fixes the problem, the library runs
again.

### When a read looks missing

A read can look absent although the archive has it. Before seqforge gives `read_not_deposited`, it
checks every run of the library and the files that the depositor uploaded:

- `fasterq-dump`, the archive's download tool, skips the barcode read unless it runs with
  `--include-technical`.
- The archive's converted copy can lack a read that the depositor's files hold, as in GSE144062.
- The two reads of a library can sit in two runs, as in GSE201920.

A file that is still broken after a second download counts as not deposited. So does a barcode read
that was trimmed before upload.

| Library | Verdict | Why |
| --- | --- | --- |
| `SRR27685600` in GSE229022, fetched without its barcode read | none yet | The archive has the read, so someone fetches it again |
| `SRR20172077` in GSE208154, 10x 3' v3 | refuse, `barcodes_only_in_bam` | The cell barcodes are only in the depositor's BAM file, and no step reads them from there |
