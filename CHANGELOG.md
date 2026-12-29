# Changelog

Versioning is **CalVer `YYYY.M.PATCH`** — year, month without zero-padding, then a patch counter that
increments per release within the month and resets when the month changes. The version is the
release's git tag (`v2026.7.1` is version `2026.7.1`), which hatch-vcs reads at build time;
`pyproject.toml` carries no version.

## Unreleased

### Added

- The verdict file, `library_verdicts.yaml`, has a written format, on the new page "The verdict file".
  It says for each library of a dataset whether seqforge processes it, asks a person about it or
  refuses it, with the reasons and the quotes that back them. `seqforge verdicts validate` checks a
  file against the format. It exits 0 for a valid file, 3 for a rejected one and 2 for one it cannot
  read. No command writes the file yet, and seqforge gives no verdicts yet.
- `seqforge pass start <kind>` runs one pass of a seqforge unit kind through the lab gateway, with
  a dollar ceiling you must give (`--ceiling-usd`), the models per role (`--model`), and which units
  to run (`--keys FILE`, `--only unsettled,refused`, or the kind's own). It prints one JSON object
  with the count of each ending and the dollars spent, and exits 0 at the end of its units, 3 when
  it stops, and 2 for a setup it cannot use. A model name the gateway rejects, such as a misspelled
  one, is such a setup: the gateway's message goes to stderr. Rerunning the same command resumes
  it, and every unit answered before comes back from the gateway's cache at no cost. Two kinds
  are registered, `study-bounds` and `study-reading`. The new "Passes" page of the docs
  describes it.
- `seqforge pass status <kind>` reports where a kind's task stands: how many units have each
  ending, a person's review included, and, for each pass, its models, store build, ceiling and
  spend, with the total, median and 90th percentile of its dollars, requests and seconds per unit.
  Its `not_done` list names each unit whose latest outcome is unfinished or held, with the reason
  and the pass, such as a study held for a missing bounds file. It reads the task folder only and
  takes no hold, so it works with the gateway down and while a pass runs.
- `seqforge study write-bounds` and `seqforge study write-reading` refuse a task that a pass
  holds. They exit 3 with `stopped: task_in_use`, name the holder and the time it took the hold,
  and write no file. A file once written is never replaced, so a write during a pass would keep
  an earlier pass's answer for each study the pass has not reached. Run the command again once the
  pass ends.
- seqforge now depends on liulab-llms (2026.11.10 or later), from PyPI.
- The knowledge base page of the docs now says which libraries seqforge processes: the
  technologies, the kinds of RNA that each takes, and the species with their genomes. Its tables come
  from `src/seqforge/kb/support_list.yaml`. seqforge does not check a library against this list yet.
- `seqforge kb lint` also checks that list, and the table of technologies that seqforge does not
  take. Its JSON has a new key, `support_list`, with the problems it found, and it exits 3 on any. An
  entry with a pipeline has to be on one line of the list.
- `manifest.yaml` has a written format, on the new page "The manifest file", and a format number: its
  first line is `format: 1`. `seqforge manifest validate` checks a file against it and rejects a
  field that is missing, unknown or misspelled, a value of the wrong type, a file whose content no
  longer matches its `dataset_hash`, and a file whose parts disagree. Each problem names the field
  and the `manifest fill` flag that corrects it. A manifest written before has no `format` line and
  is rejected. If it has the fields of the page, add the line `format: 1` at the top: no dataset
  hash and no `run_id` changes. Otherwise run `manifest fill` again.

### Changed

- A study reading is now in format 3, and `seqforge study check-reading` rejects a file in format 2.
  Every sample has four more labels, which hold the facts that the rule for refusing a library rests
  on: `rna_type`, `sample_mark`, `other_species` and `parental_copies`. A quoted claim now needs a
  passage that covers its sample, such as one from the sample's own record, a Series or a paper, and
  `against` lists only such passages. A claim that quotes only another sample's record used to pass.
  A `sample_mark` that says `second_library` also names the library that holds the tags. To move a
  file of your own, delete it and run `seqforge study run` again, or add the labels by hand and run
  `check-reading`, which names each claim that still breaks a rule.
- The study reading job writes format 3. It asks Jev about the four new labels for every sample, even
  when the writer lists nothing for them. It also reads `Sample_data_processing`, and it judges every
  species that a GEO record lists instead of taking the first. When a claim quotes only the records of
  other samples, the job looks for the line of the sample's own record that says the value. It quotes
  that line, or writes `unknown` with the value that it dropped. Its questions are new, so the next
  pass finds none of its answers in the gateway's cache and pays for them.
- `seqforge manifest validate` prints `file`, `format`, `valid` and `problems`, with `blockers` and
  `warnings` once the shape of the file is right, as `study check-bounds` does. It printed `ok`,
  `blockers`, `conflicts` and `warnings`. It exits 0 for a valid file, 3 for a rejected one and 2
  for one it cannot read, and never 4.
- `seqforge manifest fill` applies the same rules before it writes `manifest.yaml`. If one fails, it
  writes `manifest.draft.yaml`, lists the `problems` and exits 3. The file is also shorter: a short
  list or a small group of fields takes one line.
- Every command that reads a manifest now runs that check first: `compose`, `run`, `processing new`,
  `processing validate --dataset`, `project metadata` and `report`. Each exits 3 on a manifest whose
  `library` or `experiment` changed after `manifest fill` wrote it, or that has no `format: 1` line,
  and says how to correct it. Until now they used such a file without a word. `manifest hash` still prints both hashes. The
  hook that runs after an agent edits a manifest answers `block` and names `manifest fill`.
- With `--study`, `sample_metadata.tsv` now has a column for `rna_type`, `reading_assay`, `target`,
  `cell_type`, `control_type` and `strain` whenever a sample in it has a value, even when every
  sample shares that value. Until now a label had a column only when it was a factor or differed
  between samples. So a run of TRAP-seq libraries alone did not show what was enriched, or from
  which cells. A cell of `rna_type` gives the reading's fixed word and then the words of the source,
  as in `ribosome_bound: EGFP-L10a pulldown`. The droplet pipelines copy the new columns into each
  `.h5ad`. To add them to an earlier compile, run `seqforge project metadata --study <folder>`
  again, and then the same Snakefile.
  `seqforge study relations` changed too: samples are replicates only when their `rna_type` is the
  same, and two versions of one technology, such as 10x 3' v2 and v3, count as one assay.
- When bulk RNA-seq wins a run, seqforge now runs five checks before the run compiles as bulk.
  They look for a library that pools many samples behind a barcode inside a read, such as
  DRUG-seq. The checks are values that repeat at a fixed position in a read called cDNA, a cDNA
  file with no window it could check, a constant block in such a read, read names that carry
  tags that differ, and a pooled method named in the run's archive records. Any of them stops the
  run once, at exit 4, with every reason listed. A library strategy in the records that is not
  RNA, such as ATAC-seq, also stops it, as an open conflict. One `--assert-chemistry bulk-rnaseq`
  answers them all, and the manifest keeps each reason it overruled. The record checks read text
  in code, with no model, so they also work with `--no-llm`. A file too thin to check used to pass
  with a note; it now asks. `RESOLVE_VERSION` is now 2026.12.3. `PROBE_VERSION` is now 2026.12.1,
  because each observation now records the tags in its read names, so cached
  observations are probed again.
- `harvest extract`, `run` and `eval run` now exit 2, not 1, for a request the gateway rejects,
  such as one for a model the gateway has no price for. `pass start` already did: the setup is
  wrong, and running the same command again meets the same refusal. The four commands build their
  gateway client, check `--ceiling-usd` and refuse a missing gateway address in one shared module.
- Harvest and the study reading job read the JSON out of a reply sent with no schema by one rule,
  liulab-llms's: the whole reply is JSON, or the reply holds exactly one fenced block. The reading
  job used to take the first JSON object anywhere in the reply, so a writer's answer with an object
  among prose and no fence is now asked for once more. Needs `liulab-llms>=2026.11.10`.
- The study reading job asks Jev each sample's label values once. The second asking, with the
  options reversed, holds only the sample's level on each factor, the one answer it compares, so
  each second request is shorter. How a study ends does not change.
- Python 3.13 is now the minimum supported version (`requires-python = ">=3.13"`). Every pixi
  environment already ran 3.13, so the old 3.12 floor had no test behind it.
- The package version now comes from the git tag, through hatch-vcs. The release wheel is built
  by `pixi run build`, the same task every pull request's CI runs, and is checked by
  `pixi run check-dist`.
- Tests now have time limits: 2 seconds per test and 45 seconds per test run, set once in
  `pyproject.toml`. A test marked `slow` is exempt and runs only through `pixi run test-slow`.
- CI is one job that runs on pull requests only and skips drafts, instead of seven jobs that also
  ran on every push to `main`.
- `pixi run check` runs the three test lanes one after another, as CI does, so each lane is timed
  with the machine to itself.
- liulab-genome is now pinned at `2026.11.1.dev23+gf06a39df7`, up from
  `2026.8.1.dev2+g30e302516`. seqforge now imports from `genome.assembly.metadata` and
  `genome.assembly.chimera`, so an installed liulab-genome older than
  `2026.11.1.dev15+gb88e2c40e` fails with an `ImportError`.
- `harvest extract`, `run` and `eval run --llm` now call their model through the lab gateway, at
  `LABLLM_GATEWAY`, instead of calling a provider directly. A machine that reads prose needs a
  tunnel to the gateway and no provider key; `DEEPSEEK_API_KEY`, `ANTHROPIC_API_KEY` and the
  `SEQFORGE_LLM_*` variables are no longer read. A repeated harvest is answered from the gateway's
  cache at no cost. `--provider` and `--model` name the model directly, with `deepseek` and
  `deepseek-v4-pro` as the defaults; any other provider needs `--model`, and the
  `openai-compatible` provider is gone.
- `--ceiling-usd` replaces `--ceiling` on `harvest extract`, `run` and `eval run`. It is in
  dollars, defaults to one dollar per harvest (per case for `eval run`), and has no "no ceiling"
  value. `eval plan` no longer takes `--ceiling`, and its report drops `ceiling` and
  `estimated_over_ceiling`.
- Harvest's calls now stop with exit 3 and a `MODEL_CALLS_STOPPED` blocker, which replaces
  `TOKEN_CEILING_EXCEEDED`, for four reasons: the ceiling is reached, the provider's balance or
  cap is used up, the provider stays unavailable, or the gateway cannot be reached. The `reason`
  field names which. A request the gateway rejects as malformed or unauthorized exits 1.
- `seqforge/logs/usage.json` is now in dollars: its totals are `spent_usd`, `first_cost_usd`,
  `ceiling_usd`, `provider_requests`, `cache_hits`, `n_calls` and `n_documents`, and each document's
  row has `cost_usd` and `cached`. Each exchange in `transcript.jsonl` has `cost_usd` and `cached`
  too. The eval report shows dollars in place of token counts.
- The Anthropic and OpenAI client libraries are no longer dependencies.
- The manifest's `library.assay` holds, for each chemistry, its id and the first ontology id its
  spec declares, and no name. Every chemistry now gets one; Smart-seq3, BD Rhapsody, the 10x 5'
  chemistries, GEM-X and multiome ATAC used to get none. `manifest fill` opens no ontology store.
  A manifest filled now has a different dataset hash from one filled before. The report takes the
  assay's name from liulab-data's ontology store; with no store, or no liulab-data, it shows the
  ontology id.

### Removed

- `seqforge schema export RunResult` is gone. It described an output that `seqforge run` never
  printed: the schema put the exit code in `exit`, and `run` prints it as `exit_code`.
- Sample attributes are gone from the compiler. `harvest` no longer asks for tissue, cell type,
  strain, genotype, treatment, disease, sex, developmental stage or age, so sample and run records
  are no longer sent to a model; the metadata resolver no longer chooses among attributes or warns
  about them; the manifest's samples carry no `attributes`; `sample_metadata.tsv` has no attribute
  columns; the report's Samples tab lists each sample and its files only; and `seqforge eval` no
  longer grades `experiment.samples.*`. What a sample was now lives only in a study reading.
  Matching files to samples, the organism, cells versus nuclei and the chemistry hint are
  unchanged. `harvest extract` no longer prints `n_stored`, and each `fanned` row names its one
  `assertion_id` instead of `assertion_ids` and `materialized`.
- `seqforge io attributes` is gone, and the wheel no longer ships NCBI's list of 960 sample
  attribute names. `io records` keeps each sample attribute under the tag the submitter typed and
  no longer renames it to NCBI's name, so it makes no separate BioSample request and costs one
  request fewer for every 100 samples. A record attribute has no `harmonized` or `raw_name` field
  any more; a record set written earlier with them still loads. The organism still comes from
  each sample's taxonomy id.
- `seqforge io efo` is gone, and the wheel no longer ships seqforge's table of EFO names.
- A hand-written record set (`source: user`) may no longer carry `free_text`. The loader refuses
  it like any other unknown key, and the remedy says that what a sample was belongs in a study
  reading. No model read that prose. A record set fetched by `io records` keeps its prose.

### Fixed

- A library no longer passes as a technology that seqforge processes when the text names one that it
  does not. seqforge read `10x 5' V(D)J` as 10x 5' and Smart-seq3xpress as Smart-seq3, so such a claim
  could answer a question that the reads left open, and the run compiled with no warning. It now stops
  with exit code 4 and asks a person, also when only the quote holds the name, or only the sentence
  that the quote stands in. If the library is not of that technology, answer with
  `--assert-chemistry` and the id of an entry. A study with V(D)J libraries often has 10x 5'
  expression libraries too, and its text can raise the question for both. `assertions.json` now holds
  that sentence, as `sentence` of each claim. A file from before has none, so run
  `harvest extract` again before `manifest fill --assertions`. The prompt did not change, so the
  gateway's cache still answers. `RESOLVE_VERSION` is now 2026.12.8.
- A recipe that names the wrong genome is now refused for seven more species: rat `GRCr8`, fruit fly
  `BDGP6`, zebrafish `GRCz13ab`, *Arabidopsis* `TAIR10`, rhesus macaque `T2TMMU8`, marmoset
  `calJac240` and chimpanzee `mPanTro3`. The liulab-genome that seqforge pinned before did not list
  these genomes, so the check had no species to compare and let a rat dataset through with the fruit
  fly genome. It now stops with `GENOME_ORGANISM_MISMATCH`.
- A yeast dataset no longer stops at the species check. Records give *Saccharomyces cerevisiae* the
  taxid 4932, and `liulab-genome` gives `sacCer3` the taxid of its strain, 559292, so you had to pass
  `--organism 559292`. The check now takes `sacCer3` for either taxid.
- The scan for repeated values that runs when bulk RNA-seq wins now prepares each lane on its own.
  It used to pair the reads of different lanes as if they came from one molecule. A run sequenced
  on several lanes then kept its PCR duplicates, and a library that pools many samples could
  compile as bulk. Blank reads in one lane also took reads from the others, which could leave them
  too thin to check and stop an ordinary bulk run. `RESOLVE_VERSION` is now 2026.12.6.
- `manifest fill` and `run` no longer report that a paper "claims a different study" when the
  accession it names is spelled another way in your input. An accession now counts in lowercase, as in
  `gse200001`, and before an underscore, as in `GSE200001_R1.fastq.gz`. This holds for `--accession`,
  the paper or README, and the record set. A document that names only another study in one of these
  spellings used to pass. It now stops the compile, as it does in the usual spelling.
- The read-name check that runs when bulk RNA-seq wins now tests each part of the read names on its
  own. It used to test only the part with the most distinct tags. When that part had a tag in fewer
  than 90% of the names, it hid a tag that every name carried elsewhere, and the run could compile
  as bulk. `PROBE_VERSION` is now 2026.12.2, so cached observations are probed again, and
  `RESOLVE_VERSION` is now 2026.12.5.
- `manifest fill` and `run` no longer report that a paper "claims a different study" when you pass
  several `--accession` and the paper names one that no record names, such as a GEO SuperSeries.
  Each accession you pass now counts as the dataset's own, as a single one already did.
- The checks that run when bulk RNA-seq wins now read every lane of a read called cDNA. A run
  sequenced on several lanes has several files for each read, and the checks read only one of
  them, while the manifest listed them all. A repeated value, a constant block or a read-name tag
  in another lane, or a lane the scan cannot check, now stops the run at exit 4 and names that
  lane's file. `RESOLVE_VERSION` is now 2026.12.4.
- `compose` no longer downloads an assembly this machine has not registered. Its dry run opened
  the genome to look the index up, and liulab-genome fetched what it did not hold, so planning a
  recipe for `rn7` pulled 859 MB from UCSC and left a half-registered assembly behind. Every mapping
  module now asks liulab-genome whether the assembly is registered, which fetches nothing, and the
  plan is refused naming the assembly and the annotation. `WORKFLOW_VERSION` is now 2026.12.0. The
  wiring gate's reason also keeps the end of both output streams, where it used to drop stdout,
  and with it snakemake's error, whenever stderr held anything else.
- `manifest fill` no longer reports that a paper "claims a different study" when the records were
  fetched by BioProject and the paper names the deposit's own GEO series. `io records` now keeps the
  series accession the SRA study record carries, as the project's `geo_series`. That is the
  SubSeries, so a paper that names only its SuperSeries still conflicts. `IO_VERSION` is now
  2026.12.0; a record set fetched earlier lacks the field until it is fetched again.
- `probe` no longer estimates a gzip FASTQ's read count from a size trailer that has wrapped past
  4 GiB. The trailer holds the uncompressed size mod 2^32, so a 9.7 GB file was estimated at about
  3 million reads. The trailer is now used only when it is at least the compressed size and the
  sampled reads' compression ratio puts the file under 4 GiB; otherwise the estimate comes from that
  ratio. `PROBE_VERSION` is now 2026.12.0, so cached observations are probed again.
- `seqforge eval run --trials N` now asks the model for a fresh answer on each trial, by sending
  trial k as replicate k. Through the lab gateway, trials 2 to N used to get trial 1's cached reply,
  so stability always read 1. Needs `liulab-llms>=2026.11.10`; the compiler's own calls are
  unchanged.
- Scoring reads against a shipped barcode onlist no longer converts the whole onlist to a wider
  integer type on every lookup. Each lookup against the 6.8 million barcodes of `3M-february-2018`
  took about 9 ms and now takes about 0.04 ms; the result is the same.
