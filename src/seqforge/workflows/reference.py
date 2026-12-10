"""The genome a mapping module looks its index up in, opened only once this machine has registered it.

A module consumes liulab-genome's prebuilt index and never prepares one. Opening a ``Genome`` does
prepare one: it fetches and registers an assembly it does not hold, so a dry run that only looked an
index up downloaded a whole assembly. :func:`registered_genome` asks first, through
``assembly_status``, which reads the assembly tree and fetches nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from genome import Genome


def registered_genome(assembly: str, annotation: str | None = None) -> Genome:
    """liulab-genome's ``Genome`` for ``assembly``, refused unless this machine has registered it.

    An assembly whose registration never finished is not registered either, so a tree a failed
    download left behind is refused here rather than read. ``annotation`` only names the recipe's
    annotation in the refusal, for the modules that look an index up under one.
    """
    from genome import Genome
    from genome.assembly.status import assembly_status

    if assembly not in assembly_status().registered:
        recipe = f"assembly {assembly!r}" + (f", annotation {annotation!r}" if annotation else "")
        raise LookupError(
            f"{recipe}: {assembly!r} is not registered on this machine, and planning does not "
            f"download one. Prepare it with liulab-genome first (`genome assembly register "
            f"{assembly}`, then register the annotation and build the index), and plan again."
        )
    return Genome(assembly)
