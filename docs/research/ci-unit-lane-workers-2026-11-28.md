# The unit lane on CI at two and four workers

Measured **2026-11-28** on GitHub's `ubuntu-latest` runner for a public repository, at commit
3eebc7e plus a throwaway workflow. It decided that the unit lane counts logical CPUs
(`-n logical`) while the corpus and external lanes count cores (`-n auto`), and that CI compiles
the bytecode the lanes import in a step of its own before the first lane.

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

## What the cold start is made of

Two more `workflow_dispatch` runs (46217255663 and 46217257846), each on an AMD EPYC 9V74 runner,
ran the unit lane at four workers four times on one runner. "Before the first test" is the
session's start, from the end line's timestamp minus pytest's own time, to the first test after the
"N workers [M items]" line.

| Step | Before the first test | Tests | Unit lane |
| --- | --- | --- | --- |
| T1: cold, as CI runs it | 10.3 / 8.0 s | 24.9 / 23.2 s | 34.1 / 30.2 s |
| T2: warm, run again | 2.5 / 2.6 s | 23.2 / 22.2 s | 24.7 / 23.8 s |
| T3: only the bytecode T1 wrote deleted | 8.2 / 8.0 s | 24.8 / 22.4 s | 31.9 / 29.5 s |
| T4: T3, then `compileall` of `src`, `tests` and `site-packages` | 6.0 / 5.8 s | 24.7 / 24.3 s | 28.8 / 28.0 s |

Bytecode is most of the cold start: the environment `setup-pixi` restores holds 5,608 `.pyc` files
against 9,594 `.py`, and T1 wrote 1,611 of them in the environment and more for the repo's own
files. Each of the four workers compiles what it imports, all at once on two cores. A `compileall`
of `site-packages`, `src` and `tests` recovered only about 2 of the 5.4 to 5.7 s.

## Compiling the bytecode first

Measured **2026-11-28** on the maintainer's Apple-silicon Mac, in a fresh worktree with a fresh
`pixi install`: the cold state CI starts in. Every count is the `.pyc` files newer than a marker
taken just before the run, across the environment, `src` and `tests`.

The first unit-lane run wrote 1,307 bytecode files. A `compileall` of `site-packages`, `src` and
`tests` would have written only some of them:

| Where | Files | Made by that `compileall` |
| --- | --- | --- |
| `site-packages`, plain bytecode | 950 | yes |
| `src` and `tests`, plain bytecode | 159 | yes |
| The standard library, beside `site-packages` | 64 | no: outside the folder |
| pytest's assertion rewriter: `*.cpython-313-pytest-9.1.1.pyc` | 134 | no: only pytest writes it |

116 of the 1,307 replaced a file that was already there and out of date.

The rewriter's files are the less obvious miss. pytest imports test modules, conftest files and the
packages of its plugins through its assertion rewriter: xdist, pytest-cov, and zarr, whose plugin
`-p no:zarr` turns off but whose package anndata still imports (inferred). The rewriter caches its
output under a name of its own. 37 of them are the repo's test files, so their plain `.pyc` from
`compileall` is never read. On CI the same lane wrote 1,611 files in the environment, pandas alone
253 against 19 here. The environment started from the same 5,608 `.pyc` files on both; why pandas
differs was not looked into.

So the `compile-bytecode` task runs `compileall` over the whole `lib/python3.x`, `src` and
`tests`, then `pytest --collect-only` over the whole suite, which imports every test module through
the rewriter. CI runs it as its own step before the first lane. pixi has no install-time setting that
writes bytecode: its configuration, manifest (`pypi-options` included) and environment-variable
references name none, read for pixi 0.84 on this date.

| Measurement | Result |
| --- | --- |
| Unit lane, first run in the fresh worktree | 1,307 files written, 48.8 s |
| `pixi run compile-bytecode`, cold | 13.6 s, 6,376 files written |
| Unit lane after it | 12 files written, 13.5 s |
| `pixi run compile-bytecode`, warm, three runs | 6.1, 4.9, 4.9 s, no file written |
| Its halves, warm | `compileall` 0.1 s, collection 2.9 s, pixi 0.4 s |

- **The 12 files left** are xdist's controller modules, `dsession` and the schedulers, through the
  rewriter. xdist switches itself off under `--collect-only`, so no collection imports them, and
  only the controller does, once. The local gate after it wrote 3 more: pulp's own `test_*.py`
  modules, which pulp's `__init__` imports and the rewriter takes for tests, imported by snakemake
  inside a test.
- **The local gate does not run the task.** Warm it costs about 5 s, all but 0.5 s of it pytest
  collecting the suite, against a bound of 1 s. A fresh worktree can run
  `pixi run compile-bytecode` once after `pixi install`.
- **The 48.8 s against 13.5 s is not all bytecode.** A first run on a Mac also pays the
  operating system's first load of every compiled library; the two were not timed apart.

## What this could not establish

- **Two real runs are a small sample.** The slowest runner seen may still take the lane past 45 s.
- **What CI gains.** The task's time on CI and the unit lane's start after it are the pull
  request's run to read; this note holds the local numbers only.
- **The external lane was not measured at four workers.** It keeps `auto` with the corpus lane.
- **Nothing on a Mac or a large box changed.** An Apple-silicon Mac has one thread per core, so
  `logical` and `auto` give the same count there, and on a large box the cap of 6 applies first.
