# 59. A bulk winner asks when its records or reads show a sample pool

After `bulk-rnaseq` wins, the guard of ADR-0058 collects every reason to doubt it and stops once
at exit 4: the recurrence scan, a cDNA file no window could score, a constant block or read-name
tag in a cDNA read, and a **Sample-pooled library**'s name in the run's archive records. A record
whose `library_strategy` is not RNA is an open Conflict beside that Question,
`conflict-library-strategy-<tech>`; alone it carries no Question prompt, and an operator's
assertion resolves it under that id.

**Record checks run in code, with no model**, so they work under `--no-llm`. Names, not generic
words, match what the archive reader hands harvest: four experiment fields and the study's title
and abstract. The reader keeps no study description, so none is read. The list is data,
not KB specs, because a spec needs a pipeline these methods lack.

**Strategy over source.** Keying on `library_source` would stop 5,308 RNA-Seq experiments filed
GENOMIC. Missing or OTHER raises nothing.

**An unscorable file asks**, reversing "a head too thin to judge refuses nothing": silence is not
a clean result.

**This agrees with "a reading never blocks a compile".** The guard reads archive records a
submitter deposited, not a study reading a model wrote. They reach the byte resolver only through
the guard, by the metadata join's `link_runs`, and never enter the evidence matrix or move the
winner, as `library_source` already doubts a bulk hint. `PROBE_VERSION` moved for the read-name
tag shares.

Measured on 2026-12-14 through the resolver: on 143 ordinary bulk runs only the unscorable check
fires, on 2; hard negatives stay at scan 1, constant block 2, names 0. Of 31 plate positives, 30
stop at resolve, 23 on these checks and 7 on earlier refusals.

Known limits:

- A per-sample split whose barcode read is 20 bp or shorter and opens with the well barcode is set
  aside as a sample index and compiles as bulk, UMI unused. Bytes cannot tell it from a UMI-bearing
  I1; samples do not mix, so it passes unless the records name the method.
- A short barcode read bulk leaves unassigned is never scanned, so the scan stopped no positive;
  one MAC-seq pool passes resolve and stops only at validation. A barcode before 20 or more T is
  left unassigned too. With the flank fix kept, one PLATE-seq pool still scores 0.60.
- `dataset_id` and `resume_key` fold no records. Every caller passing records skips the cache.
