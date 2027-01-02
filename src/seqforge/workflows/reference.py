"""Shared reference lookup and shared-genome release hook forwarding for mapping modules.

A module consumes liulab-genome's prebuilt index and never prepares one. Opening a ``Genome`` does
prepare one: it fetches and registers an assembly it does not hold, so a dry run that only looked an
index up downloaded a whole assembly. :func:`registered_genome` asks first, through ``is_prepared``,
which reads the assembly's completion record and fetches nothing.

STAR mapping modules also load that index into System V shared memory once per run and free it from
``onsuccess:`` and ``onerror:``. :func:`attach_release_hooks` forwards those handlers onto the root
Snakemake workflow when the module is imported through ``compose``'s ``module ... / use rule *``
wrapper, where Snakemake leaves sub-module hooks off the root workflow.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from genome import Genome

_ATTACHED_ATTR = "_seqforge_release_hooks_attached"


def attach_release_hooks(workflow: Any, release: Callable[[], None]) -> None:
    """Forward ``release`` onto ``workflow``'s root completion hooks when loaded as a ``module``.

    Snakemake's ``onsuccess:`` and ``onerror:`` blocks register onto ``workflow._onsuccess`` and
    ``workflow._onerror`` only when ``workflow.modifier.is_main_snakefile()`` is true. Under the
    composed wrapper's ``module ... / use rule *`` import, the ``.smk`` file is not the main
    Snakefile, so Snakemake stores both handlers on the module namespace alone and leaves the root
    workflow hooks as no-ops. Wiring ``release`` onto the root workflow when imported as a module
    frees the shared genome segment under composed runs without firing twice under ``snakemake -s``
    or running at all under ``snakemake -n``.
    """
    modifier = getattr(workflow, "modifier", None)
    if modifier is None or modifier.is_main_snakefile():
        return
    attached: set[tuple[object, object, object]] | None = getattr(workflow, _ATTACHED_ATTR, None)
    if attached is None:
        attached = set()
        setattr(workflow, _ATTACHED_ATTR, attached)
    key = (
        getattr(modifier, "namespace", None),
        getattr(modifier, "base_snakefile", None),
        getattr(release, "__qualname__", release),
    )
    if key in attached:
        return
    attached.add(key)

    def _chain(prior: Callable[[Any], None]) -> Callable[[Any], None]:
        def _wrapped(log: Any) -> None:
            try:
                prior(log)
            finally:
                release()

        return _wrapped

    workflow._onsuccess = _chain(workflow._onsuccess)
    workflow._onerror = _chain(workflow._onerror)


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
