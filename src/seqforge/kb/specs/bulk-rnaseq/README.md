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

Bulk wins whenever no kit in the knowledge base explains a library better. So a sample-pooled
library the knowledge base lacks, such as DRUG-seq or BRB-seq, can win as bulk. One such library
holds many samples, told apart by a barcode inside a read. Compiled as bulk, it would count the
whole pool as one sample, or align barcode bases as if they were cDNA.

So after bulk wins, seqforge runs five checks:

- **Repeated values.** A read it calls cDNA repeats values at a fixed position, each beside
  different bases, the way a well barcode does. Real cDNA starts are biased, so chance is measured
  on the same reads with each position shuffled across reads. The bar is a strength of 0.8 on the
  first 2,000 reads.
- **A file it cannot check.** In a read it calls cDNA, no window had enough varied reads to test.
  Silence is not a clean result, so this asks too.
- **A constant block or a tag in the read names.** A read it calls cDNA holds 6 or more columns
  of one base, such as a linker or a poly-T. Or the read names end in tags of bases that differ,
  such as a UMI moved out of the read.
- **A method name in the archive records.** The run's experiment or study record names a
  sample-pooled method, such as DRUG-seq or BRB-seq. Code reads the names; no model is called.
- **A library strategy that is not RNA.** The run's experiment record says, for example, ATAC-seq.
  This is a conflict between the bytes and the record. A missing strategy, or OTHER, raises
  nothing.

If any check fires, seqforge stops once at exit 4 and lists every reason.

- If the library is bulk, confirm it with `--assert-chemistry bulk-rnaseq`. That one answer covers
  every reason. The manifest then records that a person decided, not the bytes. A paper or record
  that says "bulk RNA-seq" does not answer the question, because papers on pooled libraries often
  say it too.
- If the library is barcoded, add an entry for it with `seqforge-kb-author`. The window seqforge
  reports is a place to look, not a barcode position to copy into a spec.

These checks prompt a review. They do not find every library the knowledge base lacks. These pass
them when the records name no method:

- **A large barcode pool.** At 2,000 reads, a pool of more than a few thousand values barely
  repeats.
- **A barcode at a floating position.** The checks read fixed positions only.
- **A barcode read that was never deposited.** seqforge can't read what is not in the files. If
  the archive record or the paper names a single-cell chemistry, seqforge refuses for the missing
  read instead.
- **A short barcode read from a deposit split per sample.** A read of 20 bp or less that opens
  with a constant run of 6 bases or more is set aside as a sample index. A split deposit can ship
  its well barcode and UMI in such a read. The run then compiles as bulk with the UMI unused.
  Samples do not mix, and the cDNA read still aligns.
- **A barcode followed at once by a long poly-T.** Bulk may leave that read unassigned, so the
  checks never see it. A later step refuses the file bulk left out. With a shorter poly-T, one
  public pool of this shape still scores 0.60, under the bar.

## Coverage note

This entry is for poly(A)-selected libraries. seqforge does not model a strand protocol for bulk
data yet.

## References

The exact definition seqforge runs is this entry's `spec.yaml`. scg_lib_structs documents
single-cell library structures, and plain bulk RNA-seq is not one of them, so there is no page to
link.
