# Bulk Illumina RNA-seq

Standard bulk RNA-seq on an Illumina sequencer: cDNA reads with no cell barcode and no UMI. Every
base is transcript sequence, and there are no cells to separate. seqforge aligns these reads with
plain STAR and counts reads per gene, instead of using STARsolo, STAR's single-cell mode.

## How it's read

- **R1 and R2** are the two ends of the same cDNA fragment, a mate pair. Both are transcript
  sequence, usually 75 to 150 bp. seqforge accepts 40 to 300 bp.
- There is no barcode, no UMI and no barcode list.

**Paired-end and single-end are one entry.** They are the same chemistry, sequenced two ways. The
entry declares the paired layout and names R1 alone as its single-end form, and the bytes choose
between them. A deposit with one file per run is read as single-end, not refused. The reads are
described once, so the two forms cannot drift apart.

## How seqforge tells it from single-cell data

The absence of a barcode read identifies bulk. seqforge looks for a short technical read whose
first bases repeat across many reads, which is what a cell barcode looks like. In bulk data it finds
none: only two long cDNA mates whose reads are almost all different from the first base. A 10x
barcode read is 26 or 28 bp and repeats the same 16 bp barcodes, so it is never mistaken for bulk
cDNA.

Because this entry demands so little, it also accepts almost any pair of reads. That is on purpose:
it is the fallback for paired-end data. It also means some single-cell kits look like bulk on the
first, cheap checks. seqforge then settles each case on firmer evidence:

| Kit that can look like bulk | What settles it |
| --- | --- |
| BD Rhapsody (both beads), SPLiT-seq | Their barcode lists. Bulk has no list to match |
| 10x Multiome, chromatin (ATAC) arm | Its barcode read matches the Multiome ATAC list |
| Smart-seq3 | The paper or archive record. Neither kit has a barcode list, so if the record does not say, seqforge asks you |

So seqforge never quietly treats a single-cell library as bulk.

## A barcode in a read it calls cDNA

Bulk wins whenever no kit in the knowledge base explains a library better. So a plate-barcoded
library the knowledge base lacks, such as DRUG-seq, can win as bulk. After bulk wins, seqforge
checks each read it calls cDNA for values that repeat at a fixed position, each beside different
bases, the way a well barcode does. Real cDNA starts are biased, so chance is measured on the same
reads with each position shuffled across reads. If a window repeats far beyond chance, at a strength
of 0.8 or more on the first 2,000 reads, seqforge stops at exit 4 and asks you to review the
library.

- If the library is bulk, confirm it with `--assert-chemistry bulk-rnaseq`. The manifest then
  records that a person decided, not the bytes. A paper or record that says "bulk RNA-seq" does
  not answer the question, because plate-barcoded papers often say it too.
- If the library is barcoded, add an entry for it with `seqforge-kb-author`. The window seqforge
  reports is a place to look, not a barcode position to copy into a spec.

This check prompts a review. It does not find every library the knowledge base lacks. These pass
it:

- **A large barcode pool.** At 2,000 reads, a pool of more than a few thousand values barely
  repeats.
- **A barcode at a floating position.** The check reads fixed positions only.
- **A barcode read that is also a long cDNA read.** On a 2x150 layout the barcode is a small part
  of the read, and the strength can stay far below the bar.
- **A barcode read that was never deposited.** seqforge can't read what is not in the files. If
  the archive record or the paper names a single-cell chemistry, seqforge refuses for the missing
  read instead.

## Coverage note

This entry is for poly(A)-selected libraries. seqforge does not model a strand protocol for bulk
data yet.

## References

The exact definition seqforge runs is this entry's `spec.yaml`. scg_lib_structs documents
single-cell library structures, and plain bulk RNA-seq is not one of them, so there is no page to
link.
