# The unit lane on CI at two and four workers

Measured **2026-11-28** on GitHub's `ubuntu-latest` runner for a public repository, at commit
3eebc7e plus a throwaway workflow. It decided that the unit lane counts logical CPUs
(`-n logical`) while the corpus and external lanes count cores (`-n auto`).

## Why it was measured

The unit lane's suite budget is 45 s. Over 17 CI runs from 2026-11-26 to 2026-11-28 the lane took
27.8 to 47.6 s, and 3 runs failed on time alone, every test passing. The corpus lane slowed by the
same factor in the same runs: the unit lane took 2.1 to 2.7 times the corpus lane's time in every
run. So the spread is the runner's speed, not a test. No single test stood out: the slowest ten took
0.9 to 1.3 s each.

## The runner

`lscpu` reports 2 cores per socket and 2 threads per core: 4 logical CPUs. With psutil installed,
`-n auto` counts the 2 cores, so every lane started 2 workers. GitHub handed out two CPU models in
three runs: AMD EPYC 9V74 (twice) and AMD EPYC 9V45 (once).

## Method

One `workflow_dispatch` job per run, dispatched three times so that each lands on its own runner.
A collect-only pass first compiles every module's bytecode. Then the unit lane runs four times on
the same runner, varying only `-n`, in the order 2, 4, 4, 2 so that a drift in the runner's speed
cancels. Then the corpus lane runs once at each count. The figure is the plugin's own `suite time`.

## Results

| CPU | `-n 2` | `-n 4` |
| --- | --- | --- |
| EPYC 9V74 | 33.1, 32.6 s | 23.5, 23.6 s |
| EPYC 9V74 | 32.7, 31.8 s | 23.4, 23.6 s |
| EPYC 9V45 | 25.3, 25.2 s | 17.4, 17.8 s |

- Four workers ran the unit lane 1.39 to 1.45 times faster on every runner, warm. All 1,622
  tests passed in all twelve runs.
- The slowest unit test took 1.31 s at both counts. It waits on purpose, as do most of the slowest
  tests. The test slowed most by four workers rose to 1.22 s on the 9V74.
- The corpus lane at four workers failed on both 9V74 runners:
  `test_corpus_is_green[plate-cell-below-the-tag-floor]` went past the 2 s per-test limit. At two
  workers it passed, and the lane took 11.8 to 15.6 s.

## On real CI runs

The warm-up in the method hid a cost that a real CI run pays. The unit lane is the first test step
there, so its workers start cold: they compile bytecode, import the libraries and collect the
tests before the first test runs. Over the 17 earlier runs at two workers that took 4.3 to 10.1 s.

The pull request that made the change ran CI twice at four workers. The corpus lane, still at two
workers, gives the runner's speed:

| Corpus lane | Unit cold start | Unit tests | Unit lane |
| --- | --- | --- | --- |
| 14.6 s | 8.4 s | 22.8 s | 30.5 s |
| 19.2 s | 11.0 s | 30.4 s | 40.4 s |

At two workers, the five earlier runs with a corpus lane of 19.2 to 19.5 s took 41.5 to 46.3 s,
with cold starts of 5.8 to 7.1 s and 36.5 to 40.5 s of tests. On a slow runner, then, four workers
cut the tests by 1.2 to 1.3 times but lengthened the cold start by 4 to 5 s: every worker imports
and collects at once, on two cores. The lane ran 3 to 13 % faster, not 1.4 times, and stayed only
4.6 s under its budget. The cold start is now the larger lever.

## What this could not establish

- **Two real runs are a small sample.** The slowest runner seen may still take the lane past 45 s.
- **What the cold start is made of.** Bytecode, imports and collection were not timed apart.
- **The external lane was not measured at four workers.** It keeps `auto` with the corpus lane.
- **Nothing on a Mac or a large box changed.** An Apple-silicon Mac has one thread per core, so
  `logical` and `auto` give the same count there, and on a large box the cap of 6 applies first.
