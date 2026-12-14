# Unexplained recurrence on a corpus of real runs

Measured 2026-12-11 for [#729](https://github.com/liuhlab/seqforge/issues/729). It sets no
threshold. It records how `recurrence_scan` scores real bulk RNA-seq, hard negatives and
plate-barcoded libraries, so that a threshold can be argued from numbers.

## What was measured

`recurrence_scan` in `seqforge.probe.signals`, as committed at `5e45a19`, over bases `[0, 300)` of
each file. That span is what a `bulk-rnaseq` winner declares cDNA: its reads' `max_len`. Each head
is the file's first 2,000 reads, the probe's default budget. A subset was also read at 500 and
5,000 reads.

For each file the page reads the scan's `strongest` window and its `strength`. A run's score is the
highest score of its files, because the guard reads every file the winner declares cDNA. Two
choices inside the function are provisional, so the script also computes four other scores from the
same windows:

- **Chance floor.** The shipped strength subtracts the recurrence that uniform random bases show at
  the same depth. The variant subtracts the recurrence of the same head with each base position
  shuffled across reads. That null keeps each position's base composition and breaks every link
  between positions. The variant keeps the shipped scale. It subtracts the higher of the two floors
  and divides by one minus the uniform floor. Dividing by one minus the shuffled floor instead is
  unstable: over a window that is mostly a constant spacer, that floor is close to one.
- **Ranking.** The shipped rule names the window with the most recurrent bases, strength × k. The
  variant names the window with the highest strength. A third score takes the highest strength among
  windows of k ≥ 8.

## How the corpus was built

Three parts, one run per deposit. A run is ENA's first listed run of the deposit that has FASTQ,
among its first five.

**Bulk negatives.** The pool is the committed control pool of the
[plate-deposit cardinality](plate-deposit-cardinality.md) measurement. A deposit is kept when a
bulk term found it (`bulk RNA-seq`, `TruSeq Stranded mRNA` or `polyA selected RNA-seq`) and every
assay triple it carries is `RNA-Seq|TRANSCRIPTOMIC|…`. That rule gives 4,289 deposits. The spec
quotes 4,317, and no rule tried here gives that number. Seed 20261211 draws 450 of the 4,289. Each
drawn deposit gets a stratum from ENA's `filereport` fields: layout, mean read length per file, and
instrument family. Library kit comes from the protocol text. Each stratum gets one run, and the
rest of the 150 go by stratum size, by largest remainder. Inside a stratum, runs are taken in drawn
order, one kit class at a time, so each stratum holds as many kits as it can.

**Hard negatives.** Each class comes from one ENA `read_run` query, read up to its first 3,000 runs.
The seed shuffles the studies found, and the first ones with FASTQ are kept.

**Positives.** Each method comes from an E-utilities term search of GEO Series, mapped to the Series'
BioProject. Three Series named Drug-seq are a different assay and are left out. GSE176150's
SRR14730301, the spec's reproduction, is added by hand.

## How each file was read

Each file is a bounded head read through seqforge's own range read, `seqforge.io.remote._range_get`,
the function behind `io probe-remote`. The script sizes each range from ENA's `fastq_bytes` and
`read_count`, with a 12% margin. If the head holds too few reads, it reads once more, larger.
`FastqHead.read` then cuts the head under a two-part budget of reads and decompressed bytes.

ENA's FASTQ host refused HTTPS connections from the measuring machine during the run. It answered
plain HTTP with HTTP 206 and the same bytes, so the heads were read over HTTP.

The script's own log counts 57.1 MB received: 3.8 MB of metadata and 53.1 MB of heads. Searches
and probes run by hand added about 2 MB. The cap was 150 MB, and every response was logged with
its size.

## Results

A run's score is the highest of its files'. An upper bound is the one-sided 95% Clopper-Pearson
bound; at zero runs it is the rule of three. Each bulk deposit is its own study, so a split by
study is a split by run.

### Corpus

| role | class | runs listed | runs read | studies | files |
|---|---|---|---|---|---|
| bulk | bulk | 150 | 150 | 150 | 248 |
| hard-negative | adaptase | 5 | 5 | 5 | 10 |
| hard-negative | amplicon | 5 | 5 | 5 | 5 |
| hard-negative | bam-derived | 6 | 6 | 6 | 10 |
| hard-negative | high-duplicate | 5 | 5 | 5 | 6 |
| hard-negative | umi-bulk | 8 | 8 | 8 | 14 |
| positive | brb-seq | 8 | 8 | 8 | 13 |
| positive | drug-seq | 9 | 9 | 9 | 17 |
| positive | mac-seq | 3 | 3 | 3 | 5 |
| positive | plate-seq | 6 | 6 | 6 | 10 |
| positive | prime-seq | 5 | 5 | 5 | 9 |

### Strongest-window strength per run, as shipped (min, median, p90, p95, max)

| role | class | runs | min | median | p90 | p95 | max |
|---|---|---|---|---|---|---|---|
| bulk | bulk | 150 | 0.00 | 0.35 | 0.73 | 0.81 | 0.92 |
| hard-negative | adaptase | 5 | 0.00 | 0.37 | 0.75 | 0.75 | 0.75 |
| hard-negative | amplicon | 5 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| hard-negative | bam-derived | 6 | 0.18 | 0.23 | 0.43 | 0.94 | 0.94 |
| hard-negative | high-duplicate | 5 | 0.00 | 0.00 | 0.39 | 0.39 | 0.39 |
| hard-negative | umi-bulk | 8 | 0.00 | 0.32 | 0.47 | 0.60 | 0.60 |
| positive | brb-seq | 8 | 0.00 | 0.81 | 0.88 | 0.94 | 0.94 |
| positive | drug-seq | 9 | 0.18 | 0.71 | 0.89 | 0.92 | 0.92 |
| positive | mac-seq | 3 | 0.34 | 0.84 | 0.94 | 0.94 | 0.94 |
| positive | plate-seq | 6 | 0.00 | 0.26 | 0.39 | 0.87 | 0.87 |
| positive | prime-seq | 5 | 0.35 | 0.91 | 0.95 | 0.95 | 0.95 |

### Runs at or above each threshold, per variant

**uniform floor, most recurrent bases (as shipped)** (`strength`)

| threshold | bulk at or above | hard negatives at or above | positives at or above |
|---|---|---|---|
| 0.2 | 138/150 (≤95.3%) | 16/29 (≤71.1%) | 28/31 |
| 0.3 | 116/150 (≤82.8%) | 12/29 (≤58.3%) | 24/31 |
| 0.4 | 34/150 (≤29.0%) | 6/29 (≤36.8%) | 19/31 |
| 0.5 | 22/150 (≤20.3%) | 4/29 (≤28.8%) | 17/31 |
| 0.6 | 19/150 (≤18.0%) | 3/29 (≤24.6%) | 17/31 |
| 0.7 | 17/150 (≤16.5%) | 2/29 (≤20.2%) | 16/31 |
| 0.8 | 9/150 (≤10.2%) | 1/29 (≤15.3%) | 13/31 |

**uniform floor, highest strength** (`u_max_strength`)

| threshold | bulk at or above | hard negatives at or above | positives at or above |
|---|---|---|---|
| 0.2 | 144/150 (≤98.2%) | 17/29 (≤74.1%) | 29/31 |
| 0.3 | 121/150 (≤85.8%) | 14/29 (≤64.8%) | 24/31 |
| 0.4 | 35/150 (≤29.7%) | 6/29 (≤36.8%) | 19/31 |
| 0.5 | 22/150 (≤20.3%) | 5/29 (≤32.9%) | 17/31 |
| 0.6 | 19/150 (≤18.0%) | 4/29 (≤28.8%) | 17/31 |
| 0.7 | 17/150 (≤16.5%) | 3/29 (≤24.6%) | 16/31 |
| 0.8 | 11/150 (≤11.8%) | 2/29 (≤20.2%) | 14/31 |

**column-shuffled floor, most recurrent bases** (`n_k_strength`)

| threshold | bulk at or above | hard negatives at or above | positives at or above |
|---|---|---|---|
| 0.2 | 61/150 (≤47.7%) | 10/29 (≤51.4%) | 18/31 |
| 0.3 | 8/150 (≤9.4%) | 3/29 (≤24.6%) | 12/31 |
| 0.4 | 5/150 (≤6.9%) | 2/29 (≤20.2%) | 12/31 |
| 0.5 | 4/150 (≤6.0%) | 1/29 (≤15.3%) | 12/31 |
| 0.6 | 4/150 (≤6.0%) | 1/29 (≤15.3%) | 12/31 |
| 0.7 | 3/150 (≤5.1%) | 1/29 (≤15.3%) | 11/31 |
| 0.8 | 0/150 (≤2.0%) | 0/29 (≤9.8%) | 9/31 |

**column-shuffled floor, highest strength** (`n_max_strength`)

| threshold | bulk at or above | hard negatives at or above | positives at or above |
|---|---|---|---|
| 0.2 | 88/150 (≤65.4%) | 12/29 (≤58.3%) | 23/31 |
| 0.3 | 9/150 (≤10.2%) | 4/29 (≤28.8%) | 13/31 |
| 0.4 | 5/150 (≤6.9%) | 2/29 (≤20.2%) | 12/31 |
| 0.5 | 5/150 (≤6.9%) | 1/29 (≤15.3%) | 12/31 |
| 0.6 | 4/150 (≤6.0%) | 1/29 (≤15.3%) | 12/31 |
| 0.7 | 4/150 (≤6.0%) | 1/29 (≤15.3%) | 11/31 |
| 0.8 | 0/150 (≤2.0%) | 1/29 (≤15.3%) | 10/31 |

**uniform floor, highest strength at k ≥ 8** (`u_max_k8plus`)

| threshold | bulk at or above | hard negatives at or above | positives at or above |
|---|---|---|---|
| 0.2 | 30/150 (≤26.1%) | 9/29 (≤47.9%) | 22/31 |
| 0.3 | 18/150 (≤17.3%) | 6/29 (≤36.8%) | 18/31 |
| 0.4 | 14/150 (≤14.2%) | 5/29 (≤32.9%) | 17/31 |
| 0.5 | 12/150 (≤12.6%) | 5/29 (≤32.9%) | 17/31 |
| 0.6 | 6/150 (≤7.7%) | 3/29 (≤24.6%) | 16/31 |
| 0.7 | 6/150 (≤7.7%) | 2/29 (≤20.2%) | 15/31 |
| 0.8 | 4/150 (≤6.0%) | 1/29 (≤15.3%) | 13/31 |

### Runs at or above each threshold, per class

**uniform floor, most recurrent bases (as shipped)** (`strength`)

| role | class | 0.2 | 0.3 | 0.4 | 0.5 | 0.6 | 0.7 | 0.8 |
|---|---|---|---|---|---|---|---|---|
| bulk | bulk | 138/150 | 116/150 | 34/150 | 22/150 | 19/150 | 17/150 | 9/150 |
| hard-negative | adaptase | 4/5 | 3/5 | 2/5 | 2/5 | 2/5 | 1/5 | 0/5 |
| hard-negative | amplicon | 0/5 | 0/5 | 0/5 | 0/5 | 0/5 | 0/5 | 0/5 |
| hard-negative | bam-derived | 4/6 | 2/6 | 2/6 | 1/6 | 1/6 | 1/6 | 1/6 |
| hard-negative | high-duplicate | 1/5 | 1/5 | 0/5 | 0/5 | 0/5 | 0/5 | 0/5 |
| hard-negative | umi-bulk | 7/8 | 6/8 | 2/8 | 1/8 | 0/8 | 0/8 | 0/8 |
| positive | brb-seq | 7/8 | 5/8 | 5/8 | 4/8 | 4/8 | 4/8 | 4/8 |
| positive | drug-seq | 8/9 | 8/9 | 7/9 | 6/9 | 6/9 | 5/9 | 3/9 |
| positive | mac-seq | 3/3 | 3/3 | 2/3 | 2/3 | 2/3 | 2/3 | 2/3 |
| positive | plate-seq | 5/6 | 3/6 | 1/6 | 1/6 | 1/6 | 1/6 | 1/6 |
| positive | prime-seq | 5/5 | 5/5 | 4/5 | 4/5 | 4/5 | 4/5 | 3/5 |

**column-shuffled floor, most recurrent bases** (`n_k_strength`)

| role | class | 0.2 | 0.3 | 0.4 | 0.5 | 0.6 | 0.7 | 0.8 |
|---|---|---|---|---|---|---|---|---|
| bulk | bulk | 61/150 | 8/150 | 5/150 | 4/150 | 4/150 | 3/150 | 0/150 |
| hard-negative | adaptase | 4/5 | 1/5 | 0/5 | 0/5 | 0/5 | 0/5 | 0/5 |
| hard-negative | amplicon | 0/5 | 0/5 | 0/5 | 0/5 | 0/5 | 0/5 | 0/5 |
| hard-negative | bam-derived | 3/6 | 2/6 | 2/6 | 1/6 | 1/6 | 1/6 | 0/6 |
| hard-negative | high-duplicate | 1/5 | 0/5 | 0/5 | 0/5 | 0/5 | 0/5 | 0/5 |
| hard-negative | umi-bulk | 2/8 | 0/8 | 0/8 | 0/8 | 0/8 | 0/8 | 0/8 |
| positive | brb-seq | 5/8 | 2/8 | 2/8 | 2/8 | 2/8 | 2/8 | 2/8 |
| positive | drug-seq | 5/9 | 4/9 | 4/9 | 4/9 | 4/9 | 3/9 | 2/9 |
| positive | mac-seq | 2/3 | 2/3 | 2/3 | 2/3 | 2/3 | 2/3 | 2/3 |
| positive | plate-seq | 2/6 | 1/6 | 1/6 | 1/6 | 1/6 | 1/6 | 1/6 |
| positive | prime-seq | 4/5 | 3/5 | 3/5 | 3/5 | 3/5 | 3/5 | 2/5 |

### Bulk by study half (seeded split, as shipped)

| threshold | half A | half B |
|---|---|---|
| 0.2 | 68/75 (≤95.5%) | 70/75 (≤97.3%) |
| 0.3 | 59/75 (≤86.1%) | 57/75 (≤83.9%) |
| 0.4 | 17/75 (≤32.0%) | 17/75 (≤32.0%) |
| 0.5 | 12/75 (≤24.6%) | 10/75 (≤21.6%) |
| 0.6 | 10/75 (≤21.6%) | 9/75 (≤20.0%) |
| 0.7 | 8/75 (≤18.4%) | 9/75 (≤20.0%) |
| 0.8 | 6/75 (≤15.2%) | 3/75 (≤10.0%) |

### Bulk: where the shipped rule's window sits

| window | bulk files |
|---|---|
| k=10, start >2 | 1 |
| k=12, start >2 | 25 |
| k=12, start ≤2 | 1 |
| k=6, start >2 | 21 |
| k=6, start ≤2 | 192 |
| k=8, start >2 | 3 |
| k=8, start ≤2 | 2 |
| none | 3 |

### Per study, hard negatives and positives (as shipped; per file)

| role | class | study | file | length | dup50 | strength | window | max strength | shuffled floor | its window |
|---|---|---|---|---|---|---|---|---|---|---|
| hard-negative | adaptase | PRJNA1068029 | SRR31357434_1.fastq.gz | 150 | 0.5585 | 0.3696 | [44,56) | 0.3696 | 0.3616 | [45,57) |
| hard-negative | adaptase | PRJNA1068029 | SRR31357434_2.fastq.gz | 150 | 0.5750 | — | — | — | — | — |
| hard-negative | adaptase | PRJNA1072566 | SRR27843604_1.fastq.gz | 151 | 0.3515 | 0.2140 | [131,143) | 0.2607 | 0.2140 | [131,143) |
| hard-negative | adaptase | PRJNA1072566 | SRR27843604_2.fastq.gz | 151 | 0.1755 | 0.6454 | [0,8) | 0.6824 | 0.2305 | [131,143) |
| hard-negative | adaptase | PRJNA1245333 | SRR32960603_1.fastq.gz | 151 | 0.0480 | 0.2955 | [145,151) | 0.2955 | 0.2083 | [114,120) |
| hard-negative | adaptase | PRJNA1245333 | SRR32960603_2.fastq.gz | 151 | 0.0380 | 0.2383 | [3,9) | 0.2383 | 0.2173 | [3,9) |
| hard-negative | adaptase | PRJNA517073 | SRR8486306_1.fastq.gz | 150 | 0.1095 | 0.2475 | [0,6) | 0.2475 | 0.2427 | [144,150) |
| hard-negative | adaptase | PRJNA517073 | SRR8486306_2.fastq.gz | 150 | 0.1015 | 0.7476 | [0,8) | 0.8324 | 0.1667 | [4,12) |
| hard-negative | adaptase | PRJNA925130 | SRR28470431_1.fastq.gz | 150 | 0.2865 | — | — | — | — | — |
| hard-negative | adaptase | PRJNA925130 | SRR28470431_2.fastq.gz | 150 | 0.1860 | — | — | — | — | — |
| hard-negative | amplicon | PRJNA1089208 | SRR28379577.fastq.gz | 115 | 0.8825 | — | — | — | — | — |
| hard-negative | amplicon | PRJNA512203 | SRR8380071.fastq.gz | 113 | 0.8835 | — | — | — | — | — |
| hard-negative | amplicon | PRJNA526214 | SRR8699531.fastq.gz | 113 | 0.8785 | — | — | — | — | — |
| hard-negative | amplicon | PRJNA563652 | SRR10059761.fastq.gz | 110 | 0.9085 | — | — | — | — | — |
| hard-negative | amplicon | PRJNA573616 | SRR10162366.fastq.gz | 113 | 0.8415 | — | — | — | — | — |
| hard-negative | bam-derived | PRJEB12299 | ERR1199490_1.fastq.gz | 126 | 0.6575 | 0.2201 | [86,98) | 0.3077 | 0.2201 | [86,98) |
| hard-negative | bam-derived | PRJEB12299 | ERR1199490_2.fastq.gz | 126 | 0.6525 | 0.2331 | [54,66) | 0.3245 | 0.2331 | [54,66) |
| hard-negative | bam-derived | PRJEB1500 | ERR1939878_1.fastq.gz | 75 | 0.7355 | — | — | — | — | — |
| hard-negative | bam-derived | PRJEB1500 | ERR1939878_2.fastq.gz | 75 | 0.6910 | 0.1887 | [59,71) | 0.2632 | 0.1887 | [57,69) |
| hard-negative | bam-derived | PRJEB4193 | ERR303420.fastq.gz | 48 | 0.0030 | 0.1807 | [37,43) | 0.1807 | 0.1807 | [37,43) |
| hard-negative | bam-derived | PRJEB76148 | ERR13245224.fastq.gz | 461 | 0.0030 | 0.4290 | [19,31) | 0.5204 | 0.4243 | [19,31) |
| hard-negative | bam-derived | PRJNA541288 | SRR10326544_1.fastq.gz | 151 | 0.0315 | 0.9415 | [34,46) | 0.9471 | 0.7875 | [37,49) |
| hard-negative | bam-derived | PRJNA541288 | SRR10326544_2.fastq.gz | 151 | 0.2675 | 0.2810 | [0,6) | 0.2810 | 0.2464 | [16,22) |
| hard-negative | bam-derived | PRJNA731132 | SRR14597018_1.fastq.gz | 151 | 0.0265 | 0.2289 | [4,10) | 0.2289 | 0.1638 | [98,104) |
| hard-negative | bam-derived | PRJNA731132 | SRR14597018_2.fastq.gz | 151 | 0.0310 | 0.2601 | [1,7) | 0.2601 | 0.1768 | [8,14) |
| hard-negative | high-duplicate | PRJEB113198 | ERR17349168.fastq.gz | 50 | 0.8215 | — | — | — | — | — |
| hard-negative | high-duplicate | PRJEB3266 | ERR171555.fastq.gz | 51 | 0.0000 | — | — | — | — | — |
| hard-negative | high-duplicate | PRJNA754796 | SRR15462528.fastq.gz | 50 | 0.7440 | — | — | — | — | — |
| hard-negative | high-duplicate | PRJNA851188 | SRR19792095_1.fastq.gz | 101 | 0.1465 | 0.3863 | [0,6) | 0.3863 | 0.2109 | [48,54) |
| hard-negative | high-duplicate | PRJNA851188 | SRR19792095_2.fastq.gz | 101 | 0.1180 | 0.3542 | [1,7) | 0.3542 | 0.1729 | [66,72) |
| hard-negative | high-duplicate | PRJNA853343 | SRR19868607.fastq.gz | 22 | 0.7595 | — | — | — | — | — |
| hard-negative | umi-bulk | PRJEB98207 | ERR15652098_1.fastq.gz | 151 | 0.3060 | 0.2105 | [2,14) | 0.3698 | 0.1559 | [1,13) |
| hard-negative | umi-bulk | PRJEB98207 | ERR15652098_2.fastq.gz | 151 | 0.2680 | 0.2045 | [2,14) | 0.3354 | 0.1533 | [1,13) |
| hard-negative | umi-bulk | PRJNA1086904 | SRR28305582_1.fastq.gz | 39 | 0.0000 | 0.3174 | [6,12) | 0.3174 | 0.1360 | [23,29) |
| hard-negative | umi-bulk | PRJNA1086904 | SRR28305582_2.fastq.gz | 39 | 0.0270 | 0.2914 | [0,6) | 0.2914 | 0.1721 | [0,6) |
| hard-negative | umi-bulk | PRJNA1111414 | SRR29016676_1.fastq.gz | 151 | 0.1750 | 0.1615 | [61,73) | 0.2806 | 0.1615 | [61,73) |
| hard-negative | umi-bulk | PRJNA1111414 | SRR29016676_2.fastq.gz | 151 | 0.0060 | 0.5958 | [8,16) | 0.7682 | 0.1542 | [8,18) |
| hard-negative | umi-bulk | PRJNA1174708 | SRR31038631.fastq.gz | 76 | 0.0330 | 0.4727 | [0,6) | 0.4727 | 0.2116 | [18,24) |
| hard-negative | umi-bulk | PRJNA1438609 | SRR37659112_1.fastq.gz | 151 | 0.1420 | 0.3129 | [6,12) | 0.3129 | 0.1465 | [139,151) |
| hard-negative | umi-bulk | PRJNA1438609 | SRR37659112_2.fastq.gz | 151 | 0.1435 | 0.3276 | [0,6) | 0.3276 | 0.1415 | [139,151) |
| hard-negative | umi-bulk | PRJNA1455953 | SRR38202933_1.fastq.gz | 150 | 0.0000 | 0.3024 | [6,12) | 0.3024 | 0.1878 | [138,144) |
| hard-negative | umi-bulk | PRJNA1455953 | SRR38202933_2.fastq.gz | 150 | 0.0135 | 0.2839 | [4,10) | 0.2839 | 0.1786 | [85,91) |
| hard-negative | umi-bulk | PRJNA471910 | SRR7180895_1.fastq.gz | 126 | 0.1070 | 0.3032 | [0,6) | 0.3032 | 0.2010 | [70,76) |
| hard-negative | umi-bulk | PRJNA471910 | SRR7180895_2.fastq.gz | 126 | 0.0855 | 0.2486 | [120,126) | 0.2486 | 0.1823 | [120,126) |
| hard-negative | umi-bulk | PRJNA543123 | SRR9062715.fastq.gz | 42 | 0.7445 | — | — | — | — | — |
| positive | brb-seq | PRJNA1011883 | SRR25870949_1.fastq.gz | 100 | 0.0580 | 0.8779 | [0,10) | 0.8883 | 0.1503 | [15,27) |
| positive | brb-seq | PRJNA1011883 | SRR25870949_2.fastq.gz | 100 | 0.0685 | 0.3419 | [0,6) | 0.3419 | 0.1816 | [40,46) |
| positive | brb-seq | PRJNA1168516 | SRR30873068_1.fastq.gz | 19 | 0.2125 | 0.8574 | [8,18) | 0.8603 | 0.8285 | [8,18) |
| positive | brb-seq | PRJNA1168516 | SRR30873068_2.fastq.gz | 81 | 0.2150 | 0.3263 | [0,6) | 0.3263 | 0.2490 | [14,20) |
| positive | brb-seq | PRJNA1256485 | SRR33343703_1.fastq.gz | 34 | 0.0240 | 0.8081 | [5,13) | 0.9171 | 0.2623 | [6,16) |
| positive | brb-seq | PRJNA1256485 | SRR33343703_2.fastq.gz | 150 | 0.1555 | 0.3390 | [0,6) | 0.3390 | 0.1280 | [110,122) |
| positive | brb-seq | PRJNA1368764 | SRR36176767.fastq.gz | 90 | 0.9620 | — | — | — | — | — |
| positive | brb-seq | PRJNA1373139 | SRR36289576_1.fastq.gz | 28 | 0.0550 | 0.9413 | [1,13) | 0.9456 | 0.9413 | [1,13) |
| positive | brb-seq | PRJNA1373139 | SRR36289576_2.fastq.gz | 80 | 0.1075 | 0.3548 | [0,6) | 0.3548 | 0.2264 | [44,50) |
| positive | brb-seq | PRJNA577156 | SRR10270099.fastq.gz | 77 | 0.0645 | 0.2847 | [0,6) | 0.2847 | 0.2156 | [52,58) |
| positive | brb-seq | PRJNA706656 | SRR12906073_1.fastq.gz | 51 | 0.1525 | 0.3559 | [0,6) | 0.3559 | 0.2097 | [11,17) |
| positive | brb-seq | PRJNA706656 | SRR12906073_2.fastq.gz | 51 | 0.1610 | 0.4027 | [0,6) | 0.4027 | 0.2316 | [32,38) |
| positive | brb-seq | PRJNA818188 | SRR18396199.fastq.gz | 58 | 0.3135 | 0.2946 | [0,6) | 0.2946 | 0.1225 | [2,14) |
| positive | drug-seq | PRJNA1121248 | SRR29319974_1.fastq.gz | 150 | 0.3025 | 0.3669 | [0,8) | 0.3762 | 0.2722 | [0,10) |
| positive | drug-seq | PRJNA1121248 | SRR29319974_2.fastq.gz | 150 | 0.1925 | — | — | — | — | — |
| positive | drug-seq | PRJNA1241214 | SRR32835298_1.fastq.gz | 81 | 0.0270 | 0.8015 | [15,27) | 0.8015 | 0.1992 | [18,30) |
| positive | drug-seq | PRJNA1241214 | SRR32835298_2.fastq.gz | 101 | 0.1810 | 0.3937 | [0,6) | 0.3937 | 0.1310 | [36,48) |
| positive | drug-seq | PRJNA1265730 | SRR33645511_1.fastq.gz | 28 | 0.5130 | 0.6935 | [2,14) | 0.6944 | 0.6922 | [2,14) |
| positive | drug-seq | PRJNA1265730 | SRR33645511_2.fastq.gz | 90 | 0.5290 | 0.2280 | [28,40) | 0.3552 | 0.2280 | [28,40) |
| positive | drug-seq | PRJNA1518169 | SRR40332761_1.fastq.gz | 150 | 0.3120 | 0.7141 | [0,6) | 0.7141 | 0.1606 | [14,26) |
| positive | drug-seq | PRJNA1518169 | SRR40332761_2.fastq.gz | 150 | 0.0685 | 0.5664 | [0,10) | 0.5839 | 0.1802 | [142,150) |
| positive | drug-seq | PRJNA735181 | SRR14730301_1.fastq.gz | 20 | 0.0390 | 0.7683 | [0,10) | 0.8848 | 0.7681 | [0,10) |
| positive | drug-seq | PRJNA735181 | SRR14730301_2.fastq.gz | 52 | 0.0000 | 0.3377 | [0,6) | 0.3377 | 0.1357 | [18,30) |
| positive | drug-seq | PRJNA762488 | SRR15853483.fastq.gz | 82 | 0.3750 | 0.4080 | [0,6) | 0.4080 | 0.1740 | [1,13) |
| positive | drug-seq | PRJNA817544 | SRR18365260_1.fastq.gz | 25 | 0.0280 | 0.9213 | [0,10) | 0.9240 | 0.9213 | [0,10) |
| positive | drug-seq | PRJNA817544 | SRR18365260_2.fastq.gz | 50 | 0.1165 | 0.1290 | [1,13) | 0.2076 | 0.1290 | [1,13) |
| positive | drug-seq | PRJNA887803 | SRR21832107_1.fastq.gz | 81 | 0.1350 | 0.1809 | [48,60) | 0.2793 | 0.1809 | [48,60) |
| positive | drug-seq | PRJNA887803 | SRR21832107_2.fastq.gz | 21 | 0.1150 | — | — | — | — | — |
| positive | drug-seq | PRJNA995437 | SRR25302512_1.fastq.gz | 26 | 0.0575 | 0.8914 | [0,10) | 0.8977 | 0.8914 | [0,10) |
| positive | drug-seq | PRJNA995437 | SRR25302512_2.fastq.gz | 75 | 0.3580 | 0.1450 | [0,12) | 0.2899 | 0.1450 | [0,12) |
| positive | mac-seq | PRJNA1294227 | SRR34631331_1.fastq.gz | 26 | 0.0075 | 0.8447 | [16,26) | 0.8502 | 0.8241 | [0,10) |
| positive | mac-seq | PRJNA1294227 | SRR34631331_2.fastq.gz | 66 | 0.0205 | 0.1783 | [3,9) | 0.1783 | 0.1783 | [3,9) |
| positive | mac-seq | PRJNA1387236 | SRR36466997_1.fastq.gz | 26 | 0.0320 | 0.9374 | [16,26) | 0.9445 | 0.8883 | [0,10) |
| positive | mac-seq | PRJNA1387236 | SRR36466997_2.fastq.gz | 94 | 0.0505 | 0.1989 | [75,81) | 0.1989 | 0.1835 | [33,39) |
| positive | mac-seq | PRJNA768765 | SRR16203722.fastq.gz | 75 | 0.1025 | 0.3396 | [0,6) | 0.3396 | 0.1720 | [26,32) |
| positive | plate-seq | PRJNA1026607 | SRR26341902_1.fastq.gz | 150 | 0.1420 | 0.1911 | [69,75) | 0.1911 | 0.1598 | [67,73) |
| positive | plate-seq | PRJNA1026607 | SRR26341902_2.fastq.gz | 150 | 0.0780 | 0.2011 | [32,38) | 0.2011 | 0.1890 | [40,46) |
| positive | plate-seq | PRJNA1101034 | SRR28708315_1.fastq.gz | 101 | 0.2880 | 0.2415 | [2,14) | 0.2594 | 0.2378 | [0,12) |
| positive | plate-seq | PRJNA1101034 | SRR28708315_2.fastq.gz | 100 | 0.2090 | 0.2613 | [16,22) | 0.2613 | 0.2154 | [17,23) |
| positive | plate-seq | PRJNA740299 | SRR14890373_1.fastq.gz | 76 | 0.1285 | 0.3349 | [0,6) | 0.3349 | 0.1370 | [6,18) |
| positive | plate-seq | PRJNA740299 | SRR14890373_2.fastq.gz | 76 | 0.0945 | 0.3918 | [1,7) | 0.3918 | 0.1520 | [11,23) |
| positive | plate-seq | PRJNA741223 | SRR14904723_1.fastq.gz | 26 | 0.0125 | 0.8700 | [12,24) | 0.9162 | 0.9116 | [0,8) |
| positive | plate-seq | PRJNA741223 | SRR14904723_2.fastq.gz | 58 | 0.0555 | 0.2402 | [6,12) | 0.2402 | 0.0911 | [0,12) |
| positive | plate-seq | PRJNA750065 | SRR15262439.fastq.gz | 58 | 0.0340 | 0.3716 | [3,9) | 0.3716 | 0.1807 | [13,19) |
| positive | plate-seq | PRJNA821828 | SRR18558286.fastq.gz | 66 | 0.1660 | — | — | — | — | — |
| positive | prime-seq | PRJNA1192301 | SRR31555846.fastq.gz | 50 | 0.0270 | 0.3525 | [0,6) | 0.3525 | 0.1957 | [11,17) |
| positive | prime-seq | PRJNA1198939 | SRR31734507_1.fastq.gz | 28 | 0.3190 | 0.7439 | [18,28) | 0.7468 | 0.7414 | [18,28) |
| positive | prime-seq | PRJNA1198939 | SRR31734507_2.fastq.gz | 94 | 0.3345 | 0.3692 | [0,6) | 0.3692 | 0.1771 | [16,28) |
| positive | prime-seq | PRJNA1208984 | SRR31954769_1.fastq.gz | 60 | 0.0925 | 0.9345 | [3,15) | 0.9385 | 0.0584 | [7,19) |
| positive | prime-seq | PRJNA1208984 | SRR31954769_2.fastq.gz | 60 | 0.0965 | 0.7599 | [0,6) | 0.7599 | 0.2055 | [36,42) |
| positive | prime-seq | PRJNA866485 | SRR20921676_1.fastq.gz | 28 | 0.0475 | 0.9480 | [1,13) | 0.9503 | 0.9480 | [1,13) |
| positive | prime-seq | PRJNA866485 | SRR20921676_2.fastq.gz | 90 | 0.0450 | 0.5063 | [0,6) | 0.5063 | 0.1964 | [12,18) |
| positive | prime-seq | PRJNA868948 | SRR21023817_1.fastq.gz | 28 | 0.0040 | 0.9132 | [0,12) | 0.9304 | 0.9123 | [0,12) |
| positive | prime-seq | PRJNA868948 | SRR21023817_2.fastq.gz | 48 | 0.0065 | 0.3184 | [0,6) | 0.3184 | 0.2176 | [38,44) |

### Depth curve (as shipped; per file)

| class | study | file | 500 reads | 2000 reads | 5000 reads |
|---|---|---|---|---|---|
| adaptase | PRJNA1072566 | SRR27843604_1.fastq.gz | 0.1480 | 0.2140 | 0.2318 |
| adaptase | PRJNA1072566 | SRR27843604_2.fastq.gz | 0.4744 | 0.6454 | 0.7080 |
| amplicon | PRJNA512203 | SRR8380071.fastq.gz | — | — | — |
| bam-derived | PRJEB12299 | ERR1199490_1.fastq.gz | 0.2220 | 0.2201 | 0.1782 |
| bam-derived | PRJEB12299 | ERR1199490_2.fastq.gz | 0.2340 | 0.2331 | 0.1844 |
| brb-seq | PRJNA1373139 | SRR36289576_1.fastq.gz | 0.9320 | 0.9413 | 0.9085 |
| brb-seq | PRJNA1373139 | SRR36289576_2.fastq.gz | 0.1874 | 0.3548 | 0.3631 |
| bulk | PRJNA1214981 | SRR32120167_1.fastq.gz | 0.2082 | 0.3834 | 0.3577 |
| bulk | PRJNA1214981 | SRR32120167_2.fastq.gz | 0.2253 | 0.3988 | 0.3193 |
| bulk | PRJNA1249052 | SRR33096682_1.fastq.gz | 0.1633 | 0.3660 | 0.3961 |
| bulk | PRJNA1249052 | SRR33096682_2.fastq.gz | 0.1211 | 0.2884 | 0.2823 |
| bulk | PRJNA1314207 | SRR35225765_1.fastq.gz | 0.6989 | 0.8021 | 0.6689 |
| bulk | PRJNA1314207 | SRR35225765_2.fastq.gz | 0.0860 | 0.1309 | 0.1687 |
| bulk | PRJNA1423802 | SRR37238176_1.fastq.gz | 0.1620 | 0.1635 | 0.1671 |
| bulk | PRJNA1423802 | SRR37238176_2.fastq.gz | 0.1600 | 0.3268 | 0.1645 |
| bulk | PRJNA352039 | SRR4778533_1.fastq.gz | 0.2718 | 0.3745 | 0.4298 |
| bulk | PRJNA352039 | SRR4778533_2.fastq.gz | 0.1196 | 0.2775 | 0.3732 |
| bulk | PRJNA550425 | SRR9591164.fastq.gz | 0.1153 | 0.3294 | 0.3141 |
| bulk | PRJNA765577 | SRR16020785.fastq.gz | 0.1698 | 0.3824 | 0.3761 |
| bulk | PRJNA881290 | SRR21604355.fastq.gz | 0.1759 | 0.3622 | 0.4022 |
| drug-seq | PRJNA1265730 | SRR33645511_1.fastq.gz | 0.7820 | 0.6935 | 0.6530 |
| drug-seq | PRJNA1265730 | SRR33645511_2.fastq.gz | 0.2000 | 0.2280 | 0.2418 |
| drug-seq | PRJNA735181 | SRR14730301_1.fastq.gz | 0.5083 | 0.7683 | 0.8258 |
| drug-seq | PRJNA735181 | SRR14730301_2.fastq.gz | 0.1100 | 0.3377 | 0.1932 |
| high-duplicate | PRJEB3266 | ERR171555.fastq.gz | — | — | — |
| mac-seq | PRJNA1294227 | SRR34631331_1.fastq.gz | 0.7099 | 0.8447 | 0.7751 |
| mac-seq | PRJNA1294227 | SRR34631331_2.fastq.gz | 0.1059 | 0.1783 | 0.1882 |
| plate-seq | PRJNA750065 | SRR15262439.fastq.gz | — | 0.3716 | 0.3862 |
| prime-seq | PRJNA866485 | SRR20921676_1.fastq.gz | 0.9620 | 0.9480 | 0.9282 |
| prime-seq | PRJNA866485 | SRR20921676_2.fastq.gz | 0.3190 | 0.5063 | 0.4894 |
| umi-bulk | PRJNA1086904 | SRR28305582_1.fastq.gz | 0.1415 | 0.3174 | 0.3343 |
| umi-bulk | PRJNA1086904 | SRR28305582_2.fastq.gz | 0.1434 | 0.2914 | 0.2874 |
| umi-bulk | PRJNA1111414 | SRR29016676_1.fastq.gz | 0.1260 | 0.1615 | 0.1584 |
| umi-bulk | PRJNA1111414 | SRR29016676_2.fastq.gz | 0.6291 | 0.5958 | 0.7106 |

### Duplication and strength, bulk files

| dup50 | files | median strength | max strength |
|---|---|---|---|
| 0.0–0.1 | 146 | 0.33 | 0.92 |
| 0.1–0.3 | 84 | 0.33 | 0.82 |
| 0.3–0.6 | 15 | 0.23 | 0.35 |
| 0.6–1.0 | 3 | 0.18 | 0.34 |

## What the two provisional choices did

**The uniform chance floor.** Real cDNA repeats short k-mers more often than uniform bases do. On
the shipped rule, 166 of 248 bulk files name a k = 6 window that starts at base 0, 1 or 2. That is
library start bias, and it puts the bulk median at about 0.35. The column-shuffled floor removes
most of it: bulk runs at or above 0.4 fall from 34 of 150 to 5 of 150. The same floor also removes
the GSE176150 cDNA mate's 0.34 at `[0,6)`, and keeps its barcode read at 0.77.

**Ranking by strength × k.** On these heads the shipped ranking and the highest-strength ranking
give almost the same counts. The ranking moves which window is named. It names a 12-mer that
straddles a constant run and a few variable bases, as in `[16,26)` on the MAC-seq barcode reads,
where the shuffled floor names `[0,10)`. It also makes the score fall with depth on some files,
because a wider window with a lower strength overtakes a narrow one.

## Detection limits seen

- **No barcode read deposited.** Several positive deposits hold one file per well or per sample,
  or only the cDNA read. Their score is a cDNA score: PRJNA1368764, PRJNA577156, PRJNA818188,
  PRJNA762488 and PRJNA821828 among them.
- **A barcode read that is the cDNA read's mate.** Where the barcode sits in a short first read,
  the shipped rule finds it (0.69 to 0.95). No public run here has a barcode pool in a 2×150
  read, so that layout is not measured. PRJNA1518169 was first listed as one. A recheck of its
  heads on 2026-12-12 found otherwise: its second read opens with the constant `CCTAAA` in 94% of
  reads, so its file holds one sample and no pool. Its 0.71 and 0.16 come from windows in the first
  read, where cDNA starts are biased.
- **Constant sequence.** Every amplicon and most small-RNA files have no window under the 5%
  top-share bar, so the scan reports no strength for them at all.
- **Bulk runs that score like positives.** Five bulk runs keep 0.4 or more under the shuffled floor.
  Checked against ENA's `library_construction_protocol` on 2026-12-11, three are barcoded
  single-cell libraries registered as plain RNA-Seq: SRR12103332 (10x Chromium 3' v3),
  SRR5445416 (cells lysed in droplets, modified CEL-Seq) and SRR18184360 (Drop-seq, the 28-base
  first read). SRR35323188 is 3' tag-based RNA-seq, a bulk library with a fixed spacer, and
  SRR35225765 states no protocol. Neither of the last two reaches 0.8 under any variant with the
  shuffled floor. The tables above keep the archive's labels.
- **A hard negative that is a positive.** SRR10326544, sampled as a BAM-derived deposit, states
  the Microwell-seq protocol, a barcoded single-cell method. It is the one hard negative at 0.8
  or more when the shuffled floor ranks by strength.
- **A scan failure.** `recurrence_scan` raised on SRR23750319, whose reads are 8 bases long: a
  head whose longest read is 6 to 11 bases breaks the rolling cut. The run is counted with no
  strength.

## The bulk guard on this corpus, 2026-12-14

The guard after a bulk win now runs five checks, recorded in ADR-0059. Each run went through the
shipped resolver twice, on the same 2,000-read heads, with its archive records. The first resolve
is what a compile gets. The second asserts `bulk-rnaseq` as a person would, so each check that
fires leaves a resolved Conflict of its own. Records came from the lab's metadata store for 178
runs and from ENA `filereport` for 32. ENA answered for 1 of those 32; for the other 31, the
`filereport` row that `fetch` stored on 2026-12-11 stands in. That row has the strategy and the
protocol, but no experiment title, library name or study title.

Some runs are not what their class says. No run is deleted, so the measurement still reproduces.

- **7 bulk runs are not ordinary bulk.** SRR29003403 is a bulk MARS-seq library and SRR5445416 is
  inDrop, a modified CEL-Seq. SRR15824036 is CEL-Seq2 and SRR4778533 is CEL-seq. SRR12103332 and
  SRR35225765 are single-cell libraries, and SRR36949649 is QIAseq UPX 3'.
- **17 positives hold no pool in their files.** In 7 only the cDNA read was deposited, 4 were
  split per sample, and 3 had the barcode or UMI trimmed or moved into the read names. The last 3
  are not pooled at all: an ATAC-seq run, a QuantSeq run and a Smart-seq2 run.

A stop is an ask or a refusal, so long as no Snakefile is written. In the table, a run counts as
stopped when the first resolve exits 3 or 4. The check columns count runs where the asserted
resolve reached the guard.

| group | runs | stopped | guard reached | scan | unscorable | constant block | name tag | method name | strategy |
|---|---|---|---|---|---|---|---|---|---|
| ordinary bulk | 143 | 7 | 138 | 0 | 2 | 0 | 0 | 0 | 0 |
| bulk, not ordinary | 7 | 6 | 5 | 0 | 0 | 1 | 0 | 4 | 0 |
| hard negatives | 29 | 13 | 26 | 1 | 7 | 2 | 0 | 0 | 2 |
| positives, pool in files | 14 | 13 | 7 | 0 | 0 | 1 | 0 | 6 | 0 |
| positives, no pool in files | 17 | 17 | 17 | 0 | 1 | 4 | 1 | 17 | 1 |

**Ordinary bulk.** Only the unscorable check asks, on SRR7741303 and SRR26321416. Five more stop
at exit 3 before the guard runs, because no entry in the knowledge base fits their reads:
SRR23360215 and SRR35356240 (36 and 38 bp), SRR902918, SRR11344386 and SRR23750319 (8 bp). The
guard adds no refusal of that kind, so these come from scoring.

**Hard negatives.** The scan fires on 1 run (SRR10326544), the constant block on 2 and method
names on none. The strategy check fires on 2 runs that their records file as ChIP-Seq.

**Positives.** All 31 positives stop before a Snakefile is written. At resolve, 23 stop on the
guard's checks and 7 at exit 3, on refusals that come before it. The last, SRR36466997, is a
MAC-seq pool whose records name no method. It passes resolve at exit 0, but `seqforge run`
refuses it at validation with exit 3 (`NO_VALID_ROLE_ASSIGNMENT`), checked end to end on
2026-12-14. Its barcode read, like any of 20 to 28 bp, is too short for bulk. So bulk leaves it
unassigned and wins on the cDNA read alone, and the scan never reads the barcode. Of the 14
positives that hold a pool, 13 stop at resolve and SRR36466997 at validation. The checks that stop
them at resolve are method names, and the constant block on SRR28708315. The scan stops no
positive.

The per-run results are in
[`verdicts.tsv`](unexplained-recurrence-corpus-2026-12-11/verdicts.tsv).

### How often the record checks would ask across GEO

The store pass read the lab's GEO/SRA metadata store, build 20261107T163933Z, in 66 seconds with
no download. It counts experiments filed TRANSCRIPTOMIC, and the bulk-looking ones among them: no
single-cell word in the experiment's or its study's text. A study is hit when any of its
experiments is.

| check | bulk-looking studies | TRANSCRIPTOMIC studies |
|---|---|---|
| method name | 538 of 100,353 (0.54%) | 1,041 of 120,616 (0.86%) |
| strategy veto | 258 of 100,353 (0.26%) | 315 of 120,616 (0.26%) |

The veto was counted before `Inverse rRNA` joined the RNA strategies. That strategy accounts for
1 bulk-looking study, with 87 experiments. Without it the count is 257, or 258 if another
experiment of that study is vetoed too.

Bulk-looking studies by the name they match. A study can match more than one.

| method name | studies |
|---|---|
| CEL-Seq | 144 |
| MARS-seq | 143 |
| BRB-seq | 81 |
| RNAtag-seq | 51 |
| QIAseq UPX 3' | 38 |
| DRUG-seq | 24 |
| prime-seq | 19 |
| SCRB-seq | 18 |
| PLATE-seq | 17 |
| QuantSeq-Pool | 7 |
| MAC-seq | 3 |
| DeCode-seq | 1 |
| STRT-seq | 0 |

Bulk-looking studies by the strategy that vetoes them. AMPLICON and Targeted-Capture are left out
of the RNA strategies on purpose, so they ask too.

| vetoed strategy | studies |
|---|---|
| ATAC-seq | 80 |
| ChIP-Seq | 78 |
| Bisulfite-Seq | 53 |
| AMPLICON | 21 |
| WGS | 8 |
| Targeted-Capture | 3 |
| eight others | 5 or fewer each |

### Where the checks' thresholds come from

Each threshold was measured on these 2,000-read heads. Where a second value was measured, it is
named.

- **Poly-G spots, 80% G.** In SRR21832107, 128 of 2,000 barcode reads are all G, the blank a
  two-colour sequencer reads. That is 6.4%, over the 5% constant gate, so the scan scored no
  window. With spots of 80% G or more dropped, the run scores 0.83, and no bulk run reaches 0.8.
- **Flank past a constant stretch, 85%.** This is the constant block's column share. SRR28708315
  has a 9 bp barcode followed by poly-T, 97% T. Its score rose from 0.26 to 0.60, and bulk and the
  hard negatives at 0.8 did not change.
- **Constant block, 6 columns at 85%, 500 reads a column.** It fires on 2 of 150 bulk runs, 2 of
  29 hard negatives and 10 of 31 positives. At 95% the positives fall to 7, and at 12 columns to 5;
  neither removes a false alarm. A column needs the same 500 reads that a scan window needs.
- **Read-name tag, 90% of names, half of the tags distinct.** In SRR15853483 every read name ends
  in a 12-base tag, 1,563 distinct in 2,000 reads. A sample index repeated in every name has one
  value, so the distinct share tells the two apart. No bulk run and no hard negative fires.

## Reproducing

The accession list, [`accessions.tsv`](unexplained-recurrence-corpus-2026-12-11/accessions.tsv), and
the per-file results, [`per-file.tsv`](unexplained-recurrence-corpus-2026-12-11/per-file.tsv), sit
beside this page. The seed is 20261211, in `seed.txt` there and in the script. The script is
`scripts/research/unexplained_recurrence_corpus.py`. It lives under `scripts/`, not beside this
page, because every tracked Python file must sit inside the type checker's scope.

The scan has changed since this measurement, so run the script from the commit it was measured on.
`W` is an empty scratch folder; any path works.

```bash
git worktree add /tmp/recurrence-5e45a19 5e45a19
cd /tmp/recurrence-5e45a19
D=docs/research/unexplained-recurrence-corpus-2026-12-11
W=/tmp/recurrence-scratch
pixi run -e test python -I scripts/research/unexplained_recurrence_corpus.py fetch \
  --accessions $D/accessions.tsv --heads $W/heads --ledger $W/ledger.jsonl
pixi run -e test python -I scripts/research/unexplained_recurrence_corpus.py measure \
  --accessions $D/accessions.tsv --heads $W/heads --out $W/per-file.tsv
pixi run -e test python -I scripts/research/unexplained_recurrence_corpus.py summarize \
  --accessions $D/accessions.tsv --results $D/per-file.tsv
```

To reproduce the guard's results, run `records` and `measure` from the commit that added this
section, then `summarize`. `S` is the root of a labdata GEO/SRA store, and `H` is the `--heads`
folder of `fetch`.

```bash
pixi run -e test python -I scripts/research/unexplained_recurrence_corpus.py records \
  --accessions $D/accessions.tsv --heads $H --store $S --out $W/records
pixi run -e test python -I scripts/research/unexplained_recurrence_corpus.py measure \
  --accessions $D/accessions.tsv --heads $H --out $W/per-file.tsv \
  --records $W/records --verdicts $W/verdicts.tsv
pixi run -e test python -I scripts/research/unexplained_recurrence_corpus.py summarize \
  --accessions $D/accessions.tsv --results $W/per-file.tsv --verdicts $W/verdicts.tsv
```

The GEO-wide rates come from one pass over a labdata GEO/SRA store. It reads the store and writes
nothing.

```bash
pixi run -e test python -I scripts/research/sample_pool_guard_store_pass.py --store $S
```

`summarize` prints every table on this page from `per-file.tsv` alone, with no network. `fetch`
and `measure` rebuild `per-file.tsv` from ENA. The `select` step drew the accession list from live
archives. It will draw other runs on a later day, so its output is committed and not regenerated.
