# Registration: gpt-6-luna as the reading job's writer, on the other 44 studies

Dated 2026-12-21, and committed before either arm below was run on any of these studies. **This note
fixes one comparison: `gpt-6-luna` against `gpt-6-sol` on the 44 studies of the standard set that
[the writer cost pilot](writer-cost-pilot-2026-12-21.md) did not read. It holds no result.**

The question: the pilot left `gpt-6-luna` inconclusive on six studies. On studies it has not been seen
on, is its disagreement with `gpt-6-sol` less than 5 points above `gpt-6-sol`'s disagreement with
itself?

`gpt-6-luna` was chosen for this run because of its pilot result. So the six pilot studies are kept out
of the main comparison: they would count the same luck twice.

## What is the same as in the pilot

The [pilot's registration](writer-cost-pilot-registration-2026-12-21.md) defines a claim, the strict
count, the count in meaning and its judge, the excess, the interval and the treatment of refused and
unfinished studies. All of them hold here unchanged. So do the two writers' settings, the closed
questions' model, two replicates per arm, the studies' own `bounds.yaml` and the local stores.

## What differs

- **Studies.** Every study of the standard set but GSE100021, GSE112068, GSE117724, GSE126954,
  GSE140511 and GSE255902. That is all 44 that remain, so none is picked by its content. GSE235532,
  which the pilot declared as an extension, is one of them.
- **Arms.** `sol` (reference) and `luna`. The three Modal writers are not run.
- **Order.** The reference's second replicate starts after its first has ended.

## Decision

The margin is **0.05**, for the strict count and the count in meaning, each by itself:

| Interval on the mean excess | Reading |
| --- | --- |
| Upper end below 0.05 | Non-inferior within the margin |
| Lower end above 0.05 | Beyond the margin |
| Otherwise | Inconclusive |

Both are reported, whatever they show. If the two differ, no single verdict is given.

**Secondary, with no verdict:** the same figures over all 50 studies, cost per study with and without
the provider's prompt-cache discount, endings, what told the claims apart by label, and how far the
factors split the samples differently.

This is the last look at this comparison on the standard set. An inconclusive result is reported as
one, and no replicate is added to change it.

## Limits known before the run

- The reference is a model. Agreement with it is not correctness.
- The 44 studies are the rest of a set picked for three subjects, not a random draw from GEO.
- `gpt-6-luna` also answers the closed questions and judges the rewordings.

## Spend

About $8 is expected, from the pilot's cost per study. The run stops at $10, the judge included.
