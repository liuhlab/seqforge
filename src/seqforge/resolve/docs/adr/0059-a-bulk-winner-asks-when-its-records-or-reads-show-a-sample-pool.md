# 59. A bulk winner asks when its records or reads show a sample pool

After `bulk-rnaseq` wins, the guard of ADR-0058 collects every reason to doubt it and stops once,
at exit 4, with one Question listing them: the recurrence scan, a cDNA file in which no window could
be scored, a constant block or read-name tag in a cDNA read, and a **Sample-pooled library**'s name
in the run's archive records. A record whose `library_strategy` is not RNA is an open
Conflict beside that Question, `conflict-library-strategy-<tech>`; alone it carries no Question
prompt, and an operator's assertion resolves it under that id. The record checks run in code
with no model, so they work under `--no-llm`. They match method names, never generic words, in
the text the archive reader hands harvest: four experiment fields and the study's title and
abstract. The reader keeps no study description, so none is read. The names are data, not KB specs,
because a spec needs a pipeline these methods lack. The veto keys on the strategy, not the source:
keying on `library_source` would stop 5,308 RNA-Seq experiments filed GENOMIC, and a missing
strategy or OTHER raises nothing. A file the scan cannot score now asks, reversing "a head too thin
to judge refuses nothing", because silence is not a clean result. Records reaching the guard agree
with "a reading never blocks a compile": a submitter deposited them, no model wrote them, and they
reach the byte resolver only through the guard, by the metadata join's `link_runs`, never entering
the evidence matrix or moving the winner, as `library_source` already doubts a bulk hint.
`PROBE_VERSION` moved for the read-name tag shares. Known limits: a per-sample split whose barcode
read is 20 bp or shorter and opens with the well barcode is set aside as a sample index and compiles
as bulk, UMI unused, because bytes cannot tell it from a UMI-bearing I1 and its samples do
not mix, unless the records name the method; a barcode read too short for bulk, or one followed by
20 or more T, is left unassigned and never scanned, so one MAC-seq pool whose records name no method
passes resolve and is refused only at validation; with the flank fix, one PLATE-seq pool still
scores 0.60, under the bar; and `dataset_id` and `resume_key` fold no records, so every caller
that passes records skips the cache. What each check caught on the corpus, and how often each
would ask across GEO, is in `docs/research/unexplained-recurrence-corpus-2026-12-11.md`.
