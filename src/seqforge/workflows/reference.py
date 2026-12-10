"""The genome a mapping module looks its index up in, opened only once this machine has registered it.

A module consumes liulab-genome's prebuilt index and never prepares one. Opening a ``Genome`` does
prepare one: it fetches and registers an assembly it does not hold, so a dry run that only looked an
index up downloaded a whole assembly. :func:`registered_genome` asks first, through ``is_prepared``,
which reads the assembly's completion record and fetches nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from genome import Genome


def registered_genome(assembly: str, annotation: str | None = None) -> Genome:
    """liulab-genome's ``Genome`` for ``assembly``, refused unless this machine has registered it.

    A directory with no completion record is not registered, so a tree a failed download left behind
    is refused here rather than read. ``annotation`` only names the recipe's annotation in the
    refusal, for the modules that look an index up under one.
    """
    from genome import Genome
    from genome.assembly.source import is_prepared

    if not is_prepared(assembly):
        named = f"assembly {assembly!r}" + (f", annotation {annotation!r}" if annotation else "")
        raise LookupError(
            f"{named}: {assembly!r} is not registered on this machine (a registration that never "
            "finished counts as none), and planning does not download one. Prepare it and its "
            "index with liulab-genome, then plan again."
        )
    return Genome(assembly)
