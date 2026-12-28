#!/usr/bin/env python3
"""How often the bulk guard's two record checks would ask, over a whole GEO/SRA metadata store.

One pass over the SRA experiment records and one over the SRA study records of a labdata store's
current build, read with DuckDB and no network. It reports, for experiments whose library source
is TRANSCRIPTOMIC and for the bulk-looking ones among them:

- **Method names.** An experiment is hit when its own text or its study's text names a
  sample-pooled method, as the guard reads a run's records. The text is what the archive reader
  hands the guard: the experiment's title, design description, library name and library
  construction protocol, and the study's title and abstract. The names and patterns are the
  sample-pooled rows of ``seqforge/kb/technology_names.yaml``, matched case-insensitively by RE2.
- **Strategy veto.** An experiment is vetoed when its library strategy is set, is not OTHER, and
  is outside the shipped list of RNA strategies. Each strategy is counted, AMPLICON and
  Targeted-Capture first.

"Bulk-looking" means neither the experiment's text nor its study's text has a single-cell word
(:data:`SINGLE_CELL`), the definition the 0.50% rate of 2026-12-12 was measured with. Reads the
store only and writes nothing.

    pixi run -e test python -I scripts/research/sample_pool_guard_store_pass.py --store ROOT

``--limit N`` reads only the first N experiment and study rows, to try the queries in seconds.
"""

from __future__ import annotations

import argparse
import tomllib
from collections.abc import Sequence
from pathlib import Path

import duckdb

from seqforge.kb.support import sample_pooled_methods
from seqforge.resolve.escalate import METHOD_TEXT, RNA_LIBRARY_STRATEGIES

#: The store's field path for each label the archive reader gives the text it reads.
STORE_PATH = {
    "experiment_title": "EXPERIMENT/TITLE",
    "design_description": "EXPERIMENT/DESIGN/DESIGN_DESCRIPTION",
    "library_name": "EXPERIMENT/DESIGN/LIBRARY_DESCRIPTOR/LIBRARY_NAME",
    "library_construction_protocol": (
        "EXPERIMENT/DESIGN/LIBRARY_DESCRIPTOR/LIBRARY_CONSTRUCTION_PROTOCOL"
    ),
    "study_title": "STUDY/DESCRIPTOR/STUDY_TITLE",
    "study_abstract": "STUDY/DESCRIPTOR/STUDY_ABSTRACT",
}
#: The fields the guard's method-name check reads, taken from the shipped check: a label it gains
#: that the map above lacks fails here, so the pass never reads less than the guard does.
EXPERIMENT_TEXT = tuple(STORE_PATH[label] for label in METHOD_TEXT["experiment"])
STUDY_TEXT = tuple(STORE_PATH[label] for label in METHOD_TEXT["project"])
STRATEGY = "EXPERIMENT/DESIGN/LIBRARY_DESCRIPTOR/LIBRARY_STRATEGY"
SOURCE = "EXPERIMENT/DESIGN/LIBRARY_DESCRIPTOR/LIBRARY_SOURCE"
#: Words that mark a single-cell library, as the 2026-12-12 measurement defined bulk-looking.
SINGLE_CELL = (
    r"single[- ]?cell|single[- ]?nucle|\bscrna|\bsnrna|10x|chromium|drop[- ]?seq|smart[- ]?seq"
)
#: Shown on their own: strategies that name no molecule, so a reader may doubt the veto there.
NAMED_APART = ("AMPLICON", "Targeted-Capture")


def _field(name: str) -> str:
    return f"list_filter(fields, x -> x.name = '{name}')[1].value"


def _text(names: Sequence[str]) -> str:
    quoted = ", ".join(f"'{n}'" for n in names)
    return (
        "coalesce(array_to_string(list_transform(list_filter(fields, "
        f"x -> list_contains([{quoted}], x.name)), x -> x.value), ' | '), '')"
    )


def _sql_str(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _pct(x: int, n: int) -> str:
    return f"{x:,} of {n:,} ({100 * x / n:.2f}%)" if n else f"{x:,} of 0"


def main(argv: Sequence[str] | None = None) -> None:
    """Run both passes and print their tables."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--store", required=True, help="the root of a labdata GEO/SRA store")
    parser.add_argument("--limit", type=int, default=0, help="read only this many rows of each")
    args = parser.parse_args(argv)

    root = Path(args.store)
    build = tomllib.loads((root / "labdata-store.toml").read_text(encoding="utf-8"))["build"]
    records = root / "builds" / build / "records"
    limit = f"LIMIT {args.limit}" if args.limit else ""
    names = sample_pooled_methods()
    rna = ", ".join(_sql_str(s.casefold()) for s in sorted({*RNA_LIBRARY_STRATEGIES, "OTHER"}))
    con = duckdb.connect()
    con.sql(
        f"""
        CREATE TABLE exp AS
        SELECT accession, {_field("EXPERIMENT/STUDY_REF@accession")} AS study,
               trim({_field(STRATEGY)}) AS strategy, trim({_field(SOURCE)}) AS source,
               {_text(EXPERIMENT_TEXT)} AS text
        FROM (SELECT * FROM '{records}/sra-experiment.parquet' {limit})
        WHERE trim({_field(SOURCE)}) = 'TRANSCRIPTOMIC'
        """
    )
    con.sql(
        f"""
        CREATE TABLE st AS
        SELECT accession AS study, {_text(STUDY_TEXT)} AS text
        FROM (SELECT * FROM '{records}/sra-study.parquet' {limit})
        """
    )
    hit = ", ".join(
        f"regexp_matches(e.text, {_sql_str('(?i)' + p.pattern)}) "
        f"OR regexp_matches(coalesce(s.text, ''), {_sql_str('(?i)' + p.pattern)}) AS n{i}"
        for i, (_name, p) in enumerate(names)
    )
    con.sql(
        f"""
        CREATE TABLE flags AS
        SELECT e.accession, e.study, e.strategy, {hit},
               NOT (regexp_matches(e.text, '(?i){SINGLE_CELL}')
                    OR regexp_matches(coalesce(s.text, ''), '(?i){SINGLE_CELL}')) AS bulk_looking,
               e.strategy IS NOT NULL AND e.strategy <> ''
                   AND lower(e.strategy) NOT IN ({rna}) AS vetoed
        FROM exp e LEFT JOIN st s USING (study)
        """
    )
    any_name = " OR ".join(f"n{i}" for i in range(len(names)))
    print(f"Store build {build}{f', first {args.limit} rows' if args.limit else ''}.\n")
    # What the filter and the join leave out, so no row is dropped unseen.
    [(n_read,)] = con.sql(
        f"SELECT count(*) FROM (SELECT 1 FROM '{records}/sra-experiment.parquet' {limit})"
    ).fetchall()
    [(n_kept,)] = con.sql("SELECT count(*) FROM exp").fetchall()
    [(n_alone,)] = con.sql("SELECT count(*) FROM exp ANTI JOIN st USING (study)").fetchall()
    print(
        f"{n_read:,} experiment rows read, {n_kept:,} TRANSCRIPTOMIC, of which {n_alone:,} "
        "found no study row (their study text reads as empty).\n"
    )

    for scope, where in (("TRANSCRIPTOMIC", "TRUE"), ("bulk-looking", "bulk_looking")):
        n_exp, n_st, x_exp, x_st, v_exp, v_st = con.sql(
            f"""
            SELECT count(*), count(DISTINCT study),
                   count(*) FILTER ({any_name}), count(DISTINCT study) FILTER ({any_name}),
                   count(*) FILTER (vetoed), count(DISTINCT study) FILTER (vetoed)
            FROM flags WHERE {where}
            """
        ).fetchall()[0]
        print(f"## {scope} experiments\n")
        print("| check | experiments | studies |\n|---|---|---|")
        print(f"| method name | {_pct(x_exp, n_exp)} | {_pct(x_st, n_st)} |")
        print(f"| strategy veto | {_pct(v_exp, n_exp)} | {_pct(v_st, n_st)} |")
        print("\n| method name | experiments | studies |\n|---|---|---|")
        for i, (name, _p) in enumerate(names):
            e, s = con.sql(
                f"SELECT count(*), count(DISTINCT study) FROM flags WHERE {where} AND n{i}"
            ).fetchall()[0]
            print(f"| {name} | {e:,} | {s:,} |")
        print("\n| vetoed strategy | experiments | studies |\n|---|---|---|")
        rows = con.sql(
            f"""
            SELECT strategy, count(*) AS e, count(DISTINCT study)
            FROM flags WHERE {where} AND vetoed GROUP BY strategy ORDER BY e DESC, strategy
            """
        ).fetchall()
        for strategy, e, s in sorted(rows, key=lambda r: r[0] not in NAMED_APART):
            print(f"| {strategy} | {e:,} | {s:,} |")
        print()


if __name__ == "__main__":
    main()
