"""The root Typer app and every command group's sub-Typer, wired together.

Defined in one place so a command module can import exactly the group it registers onto without
pulling in its siblings. The ``add_typer`` wiring here fixes the CLI's shape; the verbs attach when
each command module is imported (see this package's ``__init__``). Introspected by
``test_skills.py`` -- a renamed verb goes red there, not here.
"""

from __future__ import annotations

import typer

from .. import __version__

app = typer.Typer(
    name="seqforge",
    help="Compile FASTQ + metadata into a validated library manifest and a Snakemake config.",
    no_args_is_help=True,
    add_completion=False,
)

schema_app = typer.Typer(help="Export JSON Schema from the Pydantic models (the source of truth).")
app.add_typer(schema_app, name="schema")

kb_app = typer.Typer(help="The executable, self-testing knowledge base.")
app.add_typer(kb_app, name="kb")

io_app = typer.Typer(
    help="The network + onlist surface (pooch-cached, sha256-verified), and the steps a compiled "
    "pipeline runs after alignment: h5ad, h5ad-labels, qc-bundle, fragments, fragments-qc, cram, "
    "umi-extract, umi-count, split-chimera."
)
app.add_typer(io_app, name="io")

onlist_app = typer.Typer(help="Barcode-whitelist (onlist) registry.")
io_app.add_typer(onlist_app, name="onlist")

resolve_app = typer.Typer(help="Score bytes + KB into a ranked, escalated chemistry decision.")
app.add_typer(resolve_app, name="resolve")

records_app = typer.Typer(
    help="The record set: which files compile together. A local file, never a fetch."
)
app.add_typer(records_app, name="records")

manifest_app = typer.Typer(
    help="The DATASET manifest: what the data IS. Immutable, one per dataset."
)
app.add_typer(manifest_app, name="manifest")
processing_app = typer.Typer(
    help="The PROCESSING manifest: what to DO with a dataset. Many per dataset."
)
app.add_typer(processing_app, name="processing")

harvest_app = typer.Typer(
    help="Prose/metadata -> span-verified Assertions (the one LLM touchpoint)."
)
app.add_typer(harvest_app, name="harvest")

eval_app = typer.Typer(help="The evals harness: measure what unit tests cannot.")
app.add_typer(eval_app, name="eval")

standard_set_app = typer.Typer(help="The standard set of studies under evals/: list them.")
app.add_typer(standard_set_app, name="standard-set")

study_app = typer.Typer(
    help=(
        "A study's files: write the bounding and reading passes' files, check a file against its "
        "written format, and print a reading's relations."
    )
)
app.add_typer(study_app, name="study")

verdicts_app = typer.Typer(
    help="The verdict file: which libraries to process, ask about or refuse, and why."
)
app.add_typer(verdicts_app, name="verdicts")

hook_app = typer.Typer(help="Agent hooks: the rules as mechanism, not aspiration.")
app.add_typer(hook_app, name="hook")

project_app = typer.Typer(
    help="Project-level views over a multi-assay compile (sample_metadata.tsv + project.yaml)."
)
app.add_typer(project_app, name="project")

# `pass` is a Python keyword, so the group's variable and its module (`cli/passes.py`) say `passes`.
pass_app = typer.Typer(
    help="Passes of a seqforge unit kind over its units, through the lab gateway (liulab-llms)."
)
app.add_typer(pass_app, name="pass")


@app.command()
def version() -> None:
    """Print the seqforge version."""
    typer.echo(__version__)
