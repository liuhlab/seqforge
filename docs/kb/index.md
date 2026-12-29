# Knowledge base

The knowledge base is how seqforge knows what a sequencing library is. It holds one entry per
technology: the layout of each read, where the barcodes sit, and which barcode lists they come from.
seqforge scores your files against every entry and picks the one the bytes match. That entry
decides how your data is aligned.

You do not choose an entry. The bytes do. This page answers "is my library supported?", and helps you
read seqforge's answer when it tells you what your data is.

## What seqforge processes

seqforge processes a library when three things hold:

- its reads and its records fit the same line of the list below
- its species is in [the species table](#the-species)
- [the refusal rule](../how-it-works/refusal.md) gives no ground to refuse it, such as several samples
  in one library

**seqforge gives no verdicts yet.** This list is the rule that a verdict follows. A run today can
still compile a library that the list leaves out, with no warning. So check your library against the
list before you trust its counts.

### The technologies

Each line names a technology, the RNA it takes, and a condition of its own if it has one. seqforge
does not process RNA that the line does not name. A method that nobody thought of therefore stops,
instead of passing as ordinary bulk RNA-seq.

<!-- table: technologies -->

| Technology | RNA it takes | Its own condition | Knowledge base entries |
| --- | --- | --- | --- |
| 10x Chromium 3' gene expression | cells or nuclei | | `10x-3p-gex-v2`, `10x-3p-gex-v3`, `10x-3p-gex-v3.1`, `10x-gemx-3p-v4` |
| 10x Chromium 5' gene expression | cells or nuclei | | `10x-5p-gex-v2`, `10x-5p-gex-v3` |
| 10x Multiome, gene expression | nuclei | | `10x-multiome-gex` |
| 10x Multiome, ATAC | none, it takes open chromatin | | `10x-multiome-atac` |
| BD Rhapsody whole transcriptome | cells or nuclei | | `bd-rhapsody-wta`, `bd-rhapsody-wta-enhanced-v1`, `bd-rhapsody-wta-enhanced-v2` |
| SPLiT-seq, as published in 2018 | cells or nuclei | one sample per library | `splitseq` |
| Smart-seq3 | cells or nuclei | | `smartseq3` |
| Bulk RNA-seq | the 6 kinds in the next table | | `bulk-rnaseq` |

<!-- end of table -->

The entry names show the versions that a line covers. `10x-5p-gex-v2` also covers 5' v1.
[How seqforge tells the entries apart](#how-seqforge-tells-the-entries-apart) has the read layout of
each entry.

The Multiome ATAC line is the only one that gives no counts per gene. Its pipeline writes a fragments
file.

### The RNA that the bulk line takes

A library whose records name no kind of RNA counts as ordinary.

<!-- table: kinds of RNA -->

| Kind of RNA | Kits and methods it covers by name | What the metadata adds |
| --- | --- | --- |
| Ordinary libraries, made with poly(A) selection or rRNA depletion | | nothing |
| Low-input kits that copy the full length | SMARTer, SMART-Seq, Smart-seq2, Ovation, NEBNext Single Cell/Low Input | "one cell per file", when that is so |
| 3' end kits | QuantSeq, TagSeq | only the 3' end was read |
| RNA of nuclei | | introns are not counted |
| Ribosome-bound mRNA, as in TRAP-seq, RiboTag and polysome RNA | TRAP-seq, RiboTag, polysome RNA-seq | what was enriched, how, and from which cells |
| mRNA from one part of the cell, such as cytoplasm, synaptosomes or axons | | which part |

<!-- end of table -->

With a 3' end kit such as QuantSeq, each transcript gives
[one fragment](https://www.lexogen.com/quantseq-3mRNA%20sequencing/). So nobody should correct these
counts for gene length.

The bulk line does not take:

- small RNA, ribosome footprints, m6A, circular RNA or long reads
- RNA labelled with 4sU, which marks new RNA
- pooled plate methods such as QuantSeq-Pool and DRUG-seq, because one library holds several samples
- kits that capture chosen genes with probes or primers, and RNA from extracellular vesicles. Nobody
  has checked these two yet.

### The species

<!-- table: species -->

| Species | Reference genomes |
| --- | --- |
| *Homo sapiens* | hg38, hg19 |
| *Mus musculus* | mm39, mm10 |
| *Caenorhabditis elegans* | ce11 |
| *Saccharomyces cerevisiae* | sacCer3 |
| *Drosophila melanogaster* | BDGP6 |
| *Rattus norvegicus* | GRCr8 |
| *Danio rerio* | GRCz13ab |
| *Arabidopsis thaliana* | TAIR10 |
| *Macaca mulatta* | T2TMMU8 |
| *Callithrix jacchus* | calJac240 |
| *Pan troglodytes* | mPanTro3 |

<!-- end of table -->

`liulab-genome`, the lab's genome package, pins the genome and the gene annotation of each species
with an address and a checksum. By the rule, seqforge refuses a library of any other species, and the
refusal names the species. To add one, pin its genome in that package first, then add a row to the
support list. The macaque genome has no mitochondrion, so macaque counts hold no mitochondrial genes.

Two species in one library need a pinned reference built from both genomes. These species have one,
and only the pipeline of the entry beside them can use it. The *E. coli* in it is strain HT115.

<!-- table: combined references -->

| Species in one library | The entry that can use their reference |
| --- | --- |
| *Caenorhabditis elegans* with *Escherichia coli* | `smartseq3` |

<!-- end of table -->

### Match a library to a line

The reads have to fit the read layout of a line, and the records have to agree with that line. The
records are the archive's records, the paper, the study's reading, and what a person states. The
reads alone are not enough, because almost any library without a cell barcode fits the bulk line.

| The reads fit | The records say | Verdict | Example |
| --- | --- | --- | --- |
| one line | the same technology | process | GSE234962. Its reads are 10x 3' v3, the archive files it as RNA-Seq, and the text says 10x |
| the bulk line | only RNA-Seq | process | most bulk RNA-seq studies |
| the bulk line | a method or a kind of RNA that is not on the list | refuse | GSE128273, NASC-seq |
| no line | anything | refuse | GSE131351, sci-fate |
| two lines | nothing that tells the two apart | ask | GSE126954, 10x 3' v2 or 5' v2 |
| one line | the archive's category names a method that is not on the list, and the text names one that is | ask | GSE222638, filed as RIP-Seq, and the text says RiboTag |

- **RNA-Seq names no line.** The archive files most 10x libraries under that word, so it agrees with
  every line that takes RNA.
- **A general name fits several lines.** When the records say only "10x Genomics" or "scRNA-seq", the
  reads pick one of the lines that the name fits.
- **The reads fit one line and the records name another.** seqforge asks. It refuses in one case: the
  records name a technology with cell barcodes, and the archive has no barcode read. For
  `SRR20172077` in GSE208154, the barcodes are only in the depositor's BAM file.
- **The two differ only in a version on the same line.** The reads decide, and seqforge asks nobody.
- **No record says what the library is.** seqforge asks. An archive category of OTHER, or an empty
  one, says nothing.

## How seqforge tells the entries apart

These are the technologies seqforge can compile today, from `seqforge kb list`. A barcode read is
the read that carries the cell barcode and the UMI (unique molecular identifier, a random tag on
each molecule). A barcode list is the published set of barcodes a chemistry can contain.

### Droplet single-cell RNA-seq from 10x Genomics

| Assay | Entry | How seqforge tells it apart |
| --- | --- | --- |
| [Chromium 3' v3 and v3.1](10x-3p-gex-v3.md) | `10x-3p-gex-v3`, `10x-3p-gex-v3.1` | A 28 bp barcode read (16 bp barcode, 12 bp UMI) that hits the v3 barcode list. v3 and v3.1 are processed the same way, so seqforge records both names |
| [Chromium 3' v2](10x-3p-gex-v2.md) | `10x-3p-gex-v2` | A 26 bp barcode read (16 bp barcode, 10 bp UMI) and its own barcode list |
| GEM-X 3' v4 | `10x-gemx-3p-v4` | The v3 read layout, with its own barcode list |
| Chromium 5' v1 and v2 | `10x-5p-gex-v2` | The same reads and barcode list as 3' v2. The paper or archive record must say 5' or 3' |
| GEM-X 5' v3 | `10x-5p-gex-v3` | The v3 read layout, with its own barcode list |
| Multiome, gene expression arm | `10x-multiome-gex` | The v3 read layout, with the Multiome barcode list |
| Multiome, chromatin (ATAC) arm | `10x-multiome-atac` | Three reads: two from the genome, and a barcode read of up to 24 bp holding a 16 bp barcode and no UMI. It gives a fragments file, not a count matrix |

### Other single-cell RNA-seq

| Assay | Entry | How seqforge tells it apart |
| --- | --- | --- |
| [BD Rhapsody WTA (whole transcriptome), original bead](bd-rhapsody-wta.md) | `bd-rhapsody-wta` | Two fixed linker sequences at fixed places in the barcode read, and three barcode lists |
| [BD Rhapsody WTA, Enhanced bead](bd-rhapsody-wta.md#enhanced-beads-2022) | `bd-rhapsody-wta-enhanced-v1`, `bd-rhapsody-wta-enhanced-v2` | Two short linkers after a 0 to 3 bp insert. The barcode lists tell the 96-label bead from the 384-label bead |
| [SPLiT-seq](splitseq.md) | `splitseq` | Two fixed 30 bp linkers in the barcode read, and three barcode lists, one per round |
| Smart-seq3 | `smartseq3` | One cell per file pair. Some reads start with an 11 bp tag, then an 8 bp UMI |

### Bulk RNA-seq

| Assay | Entry | How seqforge tells it apart |
| --- | --- | --- |
| [Bulk RNA-seq](bulk-rnaseq.md) | `bulk-rnaseq` | No barcode read at all. Paired-end or single-end |

Each linked assay has its own page with its read layout and what goes wrong with it. The other
entries have no page on this site yet. `seqforge kb show <entry>` prints any entry in full.

## How seqforge picks an entry

seqforge reads a bounded head of each file, 2,000 reads by default, and checks the cheapest evidence
first. The number of reads and their lengths come first. Fixed sequences such as linkers come next.
Barcode-list matches come last.

- **A family narrows to its members.** Related chemistries form a family. The 10x 3' family is one loose
  pattern: a 16 bp barcode at the start of a 26 to 28 bp read. seqforge first places the data in the
  family, then picks the exact chemistry by read length and barcode list. So a vague mention in a paper,
  such as "10x 3'", still ends in an exact chemistry chosen from the bytes.
- **Two chemistries processed the same way are both recorded.** 10x 3' v3 and v3.1 look the same in the
  reads and are aligned with the same settings. seqforge records both names and asks nothing.
- **Two chemistries processed differently must be told apart.** Usually the barcode list settles it. When
  nothing in the reads can, as for 10x 3' v2 against 5' v1 and v2, seqforge turns to the paper or
  the archive record. If those do not settle it, it stops and asks you (exit code 4) rather than
  guessing.

A paper's claim about the chemistry is only a hint. It can break a tie the bytes cannot. If the paper and
the bytes disagree, seqforge asks you.

seqforge also asks you when that claim, or the sentence it comes from, names a technology that it does
not process. The text can name both, as in `10x 5' V(D)J`, or one name can hold the other, as
Smart-seq3xpress holds Smart-seq3. If the library is not of that technology, answer with
`--assert-chemistry` and the id of an entry. The expression library of a V(D)J experiment is one
example.

## How an entry is aligned

Each entry names the pipeline that aligns it:

| Pipeline | Used for | What it writes per sample |
| --- | --- | --- |
| STARsolo, the single-cell mode of the STAR aligner | 10x RNA, BD Rhapsody, SPLiT-seq | A count matrix (`.h5ad`) |
| STAR with gene counts | Bulk RNA-seq | Gene counts |
| STAR with UMI counting | Smart-seq3 | One count matrix for the whole plate |
| chromap, a fast aligner for chromatin data | Multiome ATAC | A fragments file (`fragments.tsv.gz`) |

## Add a technology

Every entry is executable. It declares its chemistry precisely enough that seqforge can write
synthetic reads from it, read them back, and check that it recovers what it declared. To teach
seqforge a new chemistry, follow [Add a technology](../tutorials/adding-a-technology.md).

For drawings of each library's structure, the Teichmann Lab's
[scg_lib_structs](https://teichlab.github.io/scg_lib_structs/) is a good reference. Each assay page
links to its entry there where one exists.
