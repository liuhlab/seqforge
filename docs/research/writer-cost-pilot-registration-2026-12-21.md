# Registration: what a cheaper writer costs the reading job

Dated 2026-12-21, and committed before any arm below was run. **This note fixes the arms, the
studies, the comparison and the margin of a pilot. It holds no result.** The results go in a note of
their own.

The question: how much does each of four cheaper writers cost per study in the reading job, and does
each agree with an expensive writer about as well as that writer agrees with itself?

The hypothesis under test, for each cheaper writer: its disagreement with the reference is less than
5 percentage points above the reference's own repeat-to-repeat disagreement.

## Why a reference and not the truth

No person has judged these studies. The 50 bounds verdicts and the 5 reading verdicts of the standard
set were given by a model, `claude-fable-5-2`. So the pilot measures agreement with an expensive
model. It cannot say that a reading is right, and it cannot show that a cheaper writer is better.

## Arms

Every arm runs `study-reading` twice, as replicate 1 and replicate 2, each in its own task. Every
writer has `max-output-tokens=40000`, and no other setting is given, so each runs at its provider's
default effort.

| Arm | Writer | Input / output, dollars per million tokens |
| --- | --- | --- |
| `sol` (reference) | `openai/gpt-6-sol` | 2.00 / 10.00 |
| `luna` | `openai/gpt-6-luna` | 0.10 / 0.50 |
| `deepseek` | `modal/deepseek-ai/DeepSeek-V4.1-Flash-1214` | 0.25 / 1.00 |
| `qwen` | `modal/Qwen/Qwen4-35B-A3B` | 0.06 / 0.36 |
| `inkling` | `modal/thinkingmachines/inkling-2-small` | 0.30 / 1.00 |

The closed questions go to one model in every arm: OpenAI's Decisions API on `gpt-6-luna`, at 0.10
per million input tokens. The gateway takes no replicate of a closed question, so an identical
question replays one answer in every arm. The standard set's own `bounds.yaml` files are used, so the
bounding job does not run.

## Studies

| Study | Direction | Samples | Why |
| --- | --- | --- | --- |
| GSE100021 | aging | 8 | Reading checked by a model, which disagreed |
| GSE112068 | aging | 23 | Reading checked by a model, which disagreed |
| GSE117724 | *C. elegans* | 20 | Reading checked by a model, which agreed; has a pull-down |
| GSE126954 | *C. elegans* | 8 | Unsettled on 2026-11-27, on one sample's level |
| GSE140511 | neurodegeneration | 20 | Unsettled on 2026-11-27, on a factor and its baseline |
| GSE255902 | neurodegeneration | 22 | Unsettled on 2026-11-27, on one sample's level |

The six were chosen by those reasons and not drawn at random, so nothing here estimates a rate over
the 50. The stores are a local build of liulab-data from public records. For GSE100021 it gives the
writer about 6,700 characters in all, which leaves out most of the paper.

**A declared extension.** GSE235532 (aging, 24 samples, checked by a model, which agreed) may be added
later to every arm. If it is, the results for the six stay as reported and the seven are reported
beside them.

## Comparison

`seqforge study compare` computes everything below from the tasks.

- **A claim** is one label of one sample, over the 15 labels that every sample has and the writer
  lists.
- **Strict disagreement** is the share of claims that differ in whether they give a value, in which
  gap they mark, in ontology ids, in number and unit, or, with none of those shared, in words apart
  from case, spacing and punctuation.
- **Disagreement in meaning** is the same share, less the claims that differ in words alone and that
  the judge calls the same. The judge is the Decisions API on `gpt-6-luna`, asked plain and negated.
  Unless both answers say "the same", the claims stay different.
- **Excess** in a study is an arm's mean disagreement over the four pairs of its replicates with the
  reference's, less the disagreement between the reference's two replicates.
- **The interval** is the 5% and 95% ends of the mean excess over 10,000 draws of whole studies, with
  seed 0.
- **Non-inferior** means that the upper end is below **0.05**. It is said of each count by itself, and
  both are reported whatever they show. An arm that misses it has not been shown to be worse: it is
  worse than the margin only if the lower end is above 0.05, and otherwise the pilot is inconclusive.

Reported beside them, with no verdict: dollars per study when first paid, endings, the counts of what
told claims apart, each arm's own repeat disagreement, and how far the factors split the samples
differently.

A study the writer refuses disagrees on every claim. A study that ends unfinished because the gateway,
a provider or the ceiling failed is a harness failure: it is rerun once the cause is fixed, and it is
reported apart from the writer's errors. An arm still missing a study gets no verdict.

## Limits known before the run

- With six studies, a percentile interval from drawing studies again is too narrow. A label that is
  the same for all samples moves its study by 1/15, or 6.7 points, so one label can decide an arm.
- `gpt-6-luna` answers the closed questions, judges the rewordings and is one arm's writer. The judge
  could favour that arm, so its strict count is the safer of its two.
- No correction is made for testing four arms and two counts.

## Spend

The whole pilot stops at $25, the judge and any failed calls included. One study runs first, in the
reference and one Modal arm under $1 each, to check the harness. Its endings and costs are read then,
and its readings are not. Those answers stay in the pilot.
