# gpt-6-luna as the reading job's writer, on the other 44 studies

Dated 2026-12-21. **`gpt-6-luna` was not shown to be non-inferior to `gpt-6-sol` within 5 points. On
the strict count it is beyond the margin: its mean excess disagreement is 6.8 points (interval 5.1 to
8.6). On the count in meaning it is inconclusive: 5.8 points (4.3 to 7.3). It costs $0.011 per study
against $0.071, both without a prompt-cache discount. The run paid $6.06.**

The comparison was [registered](luna-on-the-other-44-registration-2026-12-21.md) in commit `8cf2ebce`
of [PR 742](https://github.com/liuhlab/seqforge/pull/742), before either arm ran on these studies.
Nothing registered was changed. The two counts read differently, so by that note no single verdict is
given, and this was the last look.

Evidence class: everything here is **measured** in one run on one laptop, unless a line says
**inferred** or **exploratory**. The reference is a model, so a disagreement with it is not an error.

## Method

The code, the stores, the gateway and the commands are those of
[the pilot](writer-cost-pilot-2026-12-21.md#method). Each arm read the 44 studies twice. The whole
outputs of `study compare` hold every figure per study and the gateway meter id of every pass:

- [`compare-44.json`](luna-on-the-other-44-2026-12-21/compare-44.json), the registered comparison,
  SHA-256 `422c3cbd027c5d41aa804e638052b567028ba9713557b78f166495157c5e4be4`.
- [`compare-50.json`](luna-on-the-other-44-2026-12-21/compare-50.json), the secondary one, SHA-256
  `10a4d01c206408fa21b075251309efb6c0127fad8356fb71a04fc26bb4c685a1`.

## Agreement

All figures are points. Each interval is the 5% and 95% ends from drawing whole studies again.

| Studies | Count | `sol` against itself | `luna` against `sol` | Excess | Interval | Reading |
| --- | --- | --- | --- | --- | --- | --- |
| The 44 | Strict | 5.5 | 12.3 | 6.8 | 5.1 to 8.6 | Beyond the margin |
| The 44 | In meaning | 4.0 | 9.8 | 5.8 | 4.3 to 7.3 | Inconclusive |
| All 50 | Strict | 5.2 | 11.7 | 6.4 | 4.9 to 8.1 | Secondary |
| All 50 | In meaning | 3.7 | 9.4 | 5.7 | 4.4 to 7.2 | Secondary |

The excess is not spread evenly. On the strict count, 10 of the 44 studies have none and 24 have more
than 5 points. The largest are GSE335500 at 23.3 and GSE288106 at 22.6.

`luna` also repeats itself less closely than `sol` does here: 8.2 points against 5.5 on the strict
count. The pilot's six studies had shown the opposite.

## What the differences are

This section is **exploratory**: the breakdown by label was registered, and its reading was not.

**One label carries about a third of the excess.** `development_stage` gives 2.2 of the 6.8 points.
In the first replicates it differs in 20 studies. In 9 of them `sol` wrote a stage, such as `adult`,
and `luna` wrote that no stage is stated. In 6 of those 9 (GSE125850, GSE132886, GSE142633, GSE329430,
GSE77720 and GSE97461) `sol` also gave an age, such as 6 months. There the two differ on whether an
age is enough to name a stage, which the job's instructions or its code could settle for any writer.

**Leaving that label out does not rescue `luna`.** Over the other 14 labels the strict excess is still
5.0 points. The next largest shares are `strain`, `cell_type`, `genotype` and `assay`.

**`luna` leaves more gaps.** Of its 12.3 points of disagreement, 4.3 are a gap where `sol` gives a
value, and 2.0 are the reverse. Nothing here says which of the two is right.

**The factors.** The two replicates of `sol` split the samples differently by 0.17 on a scale from 0 to
1, and `luna` differs from `sol` by 0.23.

## Cost

| Arm | Writer | Closed questions | Total per study | Share of the reference |
| --- | --- | --- | --- | --- |
| `sol` | $0.0633 | $0.0076 | $0.0709 | 100% |
| `luna` | $0.0039 | $0.0070 | $0.0109 | 15% |

The writers are priced from their token counts at the full input price. With the prompt-cache discount
that repeats of one text get, `sol` paid $0.0513 and `luna` $0.0033. At these prices a study read by
`luna` saves about $0.06, or about $600 over 10,000 studies (**inferred**, for studies as small as
these).

## Endings and failures

| Arm | Settled, of 88 readings | Unsettled | Refused | Unfinished |
| --- | --- | --- | --- | --- |
| `sol` | 37 | 51 | 0 | 0 |
| `luna` | 49 | 39 | 0 | 0 |

No writer answer needed a retry. For the 50-study figures, the pilot's readings were replayed from the
gateway's cache at no cost. One of those four replays stopped on a failed connection to the local
gateway, and was run again.

## What this does and does not show

- On these studies `luna` departs from `sol` by more than `sol` departs from itself, on both counts.
  Whether that departure is a loss of quality needs a person to judge the claims that differ.
- The count in meaning is inconclusive only because its lower end, 4.3, is under the margin. Its mean is
  over it, so it is no evidence for non-inferiority either.
- The judge of rewordings and the model of the closed questions are `gpt-6-luna` too.
- The 44 are the rest of a set picked for three subjects. They are not a random draw from GEO.
- The reading job's default writer, `deepseek/deepseek-flash`, was not measured here or in the pilot.
