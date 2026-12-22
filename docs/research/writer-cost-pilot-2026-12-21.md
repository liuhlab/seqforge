# What a cheaper writer costs the reading job: the pilot

Dated 2026-12-21. **On six studies, no cheaper writer was shown to be non-inferior to `gpt-6-sol`
within the registered margin of 5 points. `gpt-6-luna` came closest and is inconclusive on both
counts: its mean excess disagreement is 3.9 points on the strict count (interval 0.0 to 7.7) and 5.2
points on the count in meaning (0.9 to 10.5). It costs $0.013 per study against $0.076, both without a
prompt-cache discount. `Qwen4-35B-A3B` and `inkling-2-small` are beyond the margin on both counts, and
`DeepSeek-V4.1-Flash` on the strict count only. The pilot paid $1.84 of its $25.**

The arms, studies, comparison and margin were
[registered](writer-cost-pilot-registration-2026-12-21.md) before any arm ran, in commit `25d5967b` of
[PR 741](https://github.com/liuhlab/seqforge/pull/741). Nothing registered was changed.

Evidence class: everything here is **measured** in one run on one laptop, unless a line says
**inferred**. The reference is a model. A disagreement with it is not an error, and no person has said
which side is right.

## Method

`study-reading` ran at seqforge `25d5967b`, kind `2026.11.10`, with liulab-llms 2026.11.10 as the
client. The gateway was a local one from the `benj-sic/liulab-llms` fork at `df6fb6f`, which adds the
Decisions API and the Modal addresses. The stores were a local build from public records. Each arm ran
twice over the six studies, one task per replicate, and all ten passes ran at once:

```bash
seqforge pass start study-reading --studies evals/standard-set --keys six.txt --ceiling-usd <n> \
  --model writer=<writer>,max-output-tokens=40000 --model jev=openai/gpt-6-luna \
  --replicate <r> --label pilot-<arm> --task <arm>-r<r>
seqforge study compare --reference sol --margin 0.05 --judge openai/gpt-6-luna --ceiling-usd 1 \
  --arm sol=sol-r1 --arm sol=sol-r2 --arm luna=luna-r1 ...
```

The whole output of `study compare` is [`compare.json`](writer-cost-pilot-2026-12-21/compare.json),
with SHA-256 `75486cde35358ab6097d235da235ef096314b709c8d6063c02fa334dd1a8c0d5`. It holds every figure
per study, and the gateway meter id of every pass, which is the run id.

## Agreement

The reference's two replicates disagreed with each other on 3.6% of claims on the strict count and on
0.9% in meaning. Excess is an arm's disagreement with the reference beyond that. All figures are
points, and each interval is the 5% and 95% ends from drawing whole studies again.

| Arm | Strict excess | Interval | Reading | Excess in meaning | Interval | Reading |
| --- | --- | --- | --- | --- | --- | --- |
| `luna` | 3.9 | 0.0 to 7.7 | Inconclusive | 5.2 | 0.9 to 10.5 | Inconclusive |
| `inkling` | 8.8 | 5.5 to 13.0 | Beyond the margin | 9.9 | 5.9 to 14.3 | Beyond the margin |
| `deepseek` | 9.7 | 5.3 to 14.4 | Beyond the margin | 10.1 | 4.7 to 15.8 | Inconclusive |
| `qwen` | 13.8 | 7.9 to 22.3 | Beyond the margin | 12.6 | 5.7 to 20.8 | Beyond the margin |

**Rewording does not explain the gap.** Counting reworded values as the same lowers every arm's
disagreement, but it lowers the reference's own noise too, from 3.6 to 0.9 points. Three of the four
excesses grow. Of the reference's 69 differing claims between its replicates, 51 were rewordings.

**What the differences are.** For `luna`, 340 of its 512 differing claims are one side giving a value
where the other marks a gap. In GSE140511 it left `development_stage` and `cell_type` as gaps where the
reference wrote `adult` and `all brain cell types`. In GSE112068 it marked `development_stage` as not
applicable where the reference wrote a gestational age. Some differences cannot be called errors
without a person: `deepseek` wrote `hermaphrodite` for a *C. elegans* study where the reference wrote
unknown.

**Each arm against itself.** The repeat disagreement is 3.6 points for `sol`, 2.2 for `luna`, 7.2 for
`inkling`, 9.1 for `deepseek` and 12.1 for `qwen`, on the strict count. `luna` repeats itself at least
as closely as the reference does.

**The factors are unstable in every arm, the reference included.** The reference's two replicates
split the samples differently by 0.46 on a scale from 0 to 1, and the cheaper arms differ from it by
0.30 to 0.42. So this measure cannot tell the arms apart. Which labels the study varied on purpose
changes from run to run, whatever the writer costs.

## Cost

| Arm | Writer | Closed questions | Total per study | Share of the reference |
| --- | --- | --- | --- | --- |
| `sol` | $0.0670 | $0.0092 | $0.0762 | 100% |
| `deepseek` | $0.0236 | $0.0087 | $0.0323 | 42% |
| `inkling` | $0.0211 | $0.0090 | $0.0301 | 40% |
| `qwen` | $0.0071 | $0.0096 | $0.0167 | 22% |
| `luna` | $0.0041 | $0.0086 | $0.0127 | 17% |

Closed questions are at what each answer cost when first paid, replays included. The `sol` and
`luna` writers are priced here from their token counts at the full input price. The two
replicates ran side by side, so OpenAI's prompt cache discounted repeats of the same text, which one
reading of a new study would not get. What was paid for those writers was $0.0544 and $0.0035, and
`compare.json` holds those paid figures. The Modal prices have no such discount.

**A cheap token is not a cheap writer.** `deepseek` writes about 19,000 tokens per study and `sol`
about 3,100, so an output price ten times lower gives a writer about three times cheaper. With `luna`
and `qwen`, the closed questions cost more than the writer does, so a still cheaper writer would save
little.

## Endings and failures

| Arm | Settled, of 12 readings | Unsettled |
| --- | --- | --- |
| `sol` | 5 | 7 |
| `luna` | 8 | 4 |
| `inkling` | 7 | 5 |
| `deepseek` | 6 | 6 |
| `qwen` | 6 | 6 |

All 60 readings ended, and none was refused. `qwen` gave one answer that could not be used, for
GSE126954 in its first replicate, and its one retry was used. A settled reading is one whose closed
questions agree with themselves, so more settled readings do not mean better ones.

Two harness failures cost nothing and touched no reading. The first call to Modal went to an address
without its `/v1` and was rejected. The first replicate of `inkling` met 30 "provider unavailable"
replies before the endpoint answered, and the gateway retried them.

## What this does and does not show

- **Inconclusive is not a pass.** For `luna` the data fit both no loss and a loss larger than the
  margin. Six studies cannot separate the two: a label that is the same for all samples moves its
  study by 6.7 points.
- With six clusters the intervals are too narrow, and nothing was corrected for four arms and two
  counts. An arm just beyond the margin, such as `deepseek` at 5.3 on the strict count, is weak
  evidence.
- The studies were picked and not drawn at random, and half of them were picked for being unsettled.
  The rates here do not carry over to the 50.
- `gpt-6-luna` judged the rewordings and is also an arm. Its excess is larger in meaning than on the
  strict count, which gives no sign that the judge favoured it, and does not rule it out.
- The reading job's default writer, `deepseek/deepseek-flash`, is not an arm. Neither is Jev, which
  this machine could not reach. These figures say nothing of the job as the lab runs it.
