"""Unified session over the lab's data, paper, and ontology stores.

``liulab-data`` and ``liulab-paper`` are pixi dependencies and not wheel ones, so an installed copy
of seqforge can lack either. This module is the one seam that imports them, opens pinned handles,
translates missing-package and store errors into :class:`~seqforge.gateway.SetupRefused`, and
releases every handle together.

``labdata``'s record store shares one DuckDB connection that is not safe across concurrent threads,
so :class:`StoreSession` wraps record reads behind one lock while leaving :class:`labpaper.PaperReader`
completely lock-free. The ontology store keeps its own single-owner thread.
"""

from __future__ import annotations

import datetime
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, TypeVar

from .gateway import SetupRefused

if TYPE_CHECKING:
    from labdata.ontology import Candidate as OntologyCandidate
    from labdata.ontology import OntologyStore
    from labdata.ontology import Term as OntologyTerm
    from labpaper import PaperReader

#: What to do when liulab-data is not importable.
REMEDY_LABDATA = (
    "Run seqforge from liulab-runtime, which ships it, or install it: "
    "pip install git+https://github.com/liuhlab/liulab-data.git"
)
#: What to do when liulab-paper is not importable.
REMEDY_LABPAPER = (
    "Run seqforge from liulab-runtime, which ships it, or install it: "
    "pip install git+https://github.com/liuhlab/liulab-paper.git"
)
_REMEDIES = {
    "liulab-data": REMEDY_LABDATA,
    "liulab-paper": REMEDY_LABPAPER,
}

_T = TypeVar("_T")


class StorePackageMissing(SetupRefused):
    """A required lab store package is not importable.

    Inherits from :class:`~seqforge.gateway.SetupRefused` so pass commands turn it into exit 2
    automatically, while commands with custom degradation (such as ``report``) can catch it alone.
    """


@contextmanager
def needed(package: str = "liulab-data") -> Iterator[None]:
    """Raise :class:`StorePackageMissing` for an import inside the block that fails."""
    remedy = _REMEDIES.get(package, REMEDY_LABDATA)
    try:
        yield
    except ImportError as exc:
        raise StorePackageMissing(f"{package} is not importable ({exc}). {remedy}") from exc


def import_labdata() -> Any:
    """Import ``labdata`` lazily, raising :class:`StorePackageMissing` with the remedy if absent."""
    with needed("liulab-data"):
        import labdata

    return labdata


def import_labpaper() -> Any:
    """Import ``labpaper`` lazily, raising :class:`StorePackageMissing` with the remedy if absent."""
    with needed("liulab-paper"):
        import labpaper

    return labpaper


def labdata_exceptions() -> Any:
    """Import ``labdata.exceptions`` lazily through :func:`needed`."""
    with needed("liulab-data"):
        from labdata import exceptions

    return exceptions


def normalize_paper_key(text: str) -> str | None:
    """Canonical ``labpaper`` key for a PMID or DOI string, or ``None`` when invalid."""
    labpaper = import_labpaper()
    try:
        return str(labpaper.paper_key(text))
    except labpaper.InvalidKeyError:
        return None


def is_placeholder_paper(key: str, sources: Iterable[str]) -> bool:
    """Whether ``key`` is a small BioProject-XML-only placeholder PMID."""
    labpaper = import_labpaper()
    return bool(labpaper.is_placeholder(key, sources))


def ontology_prefixes() -> Mapping[str, tuple[str, ...]]:
    """The id prefixes of each ontology vocabulary, as liulab-data declares them.

    Raises :class:`StorePackageMissing` without liulab-data.
    """
    with needed("liulab-data"):
        from labdata.ontology.vocabularies import VOCABULARIES

    return {v.name: v.prefixes for v in VOCABULARIES}


def lookup_ontology_names(curies: set[str]) -> dict[str, str]:
    """Each ontology id's live name from liulab-data's ontology store, degrading cleanly to empty.

    Used by the report, where an ontology name is a courtesy to the reader and never a reason not
    to render.
    """
    if not curies:
        return {}
    try:
        with needed("liulab-data"):
            from labdata.exceptions import NotAStoreError, OntologyError, StoreNotConfiguredError
            from labdata.ontology import open_ontology_store
    except StorePackageMissing:
        return {}
    try:
        store = open_ontology_store()
    except (StoreNotConfiguredError, NotAStoreError, OntologyError):
        return {}
    try:
        names: dict[str, str] = {}
        for curie in sorted(curies):
            term = store.lookup(curie)
            if term is not None and term.name is not None and not term.obsolete:
                names[curie] = term.name
        return names
    finally:
        store.close()


class Ontology:
    """liulab-data's ontology store, opened once and pinned until :meth:`close`.

    The store is found through ``LABDATA_ONTOLOGIES`` or its per-user pointer; liulab-data's own
    error, which names the variable, is raised when none can be opened. ``date`` is the UTC day it
    was opened, because the store names its snapshots by UTC day, and ``snapshots`` maps each
    vocabulary it holds to its pinned snapshot.

    An open store answers only on the thread that opened it, and a pass reads several units at
    once on threads of its own, so one thread of this object's opens the store and asks it every
    question.
    """

    def __init__(self) -> None:
        with needed("liulab-data"):
            from labdata.ontology import open_ontology_store

        self.date = datetime.datetime.now(datetime.UTC).date()
        self._owner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ontology-store")
        self._closed = False
        try:
            self._store: OntologyStore = self._owner.submit(open_ontology_store).result()
        except BaseException:
            self._owner.shutdown()
            self._closed = True
            raise
        self.snapshots = self._store.snapshots

    def on_its_thread(self, ask: Callable[[OntologyStore], _T]) -> _T:
        """What ``ask`` returns when it asks the store, on the thread that opened it."""
        return self._owner.submit(ask, self._store).result()

    def search(self, text: str, vocab: str, *, limit: int) -> list[OntologyCandidate]:
        """Search ``vocab`` for ``text``; returns an empty list for an unheld vocabulary."""
        if vocab not in self.snapshots:
            return []
        return self.on_its_thread(lambda store: store.search(text, vocab, limit=limit))

    def lookup(self, term_id: str) -> OntologyTerm | None:
        """Look up one live term by id; returns ``None`` if absent or obsolete."""
        term = self.on_its_thread(lambda store: store.lookup(term_id))
        return None if term is None or term.name is None or term.obsolete else term

    def close(self) -> None:
        """Release the snapshots and the thread that read them (idempotent)."""
        if self._closed:
            return
        self._closed = True
        try:
            self.on_its_thread(lambda store: store.close())
        finally:
            self._owner.shutdown()


class _LockedStore:
    """Thread-safe proxy serializing reads against one ``labdata`` record store handle.

    ``labdata.Store`` shares a single DuckDB connection that cannot serve two threads at once.
    Wrapping only the record store keeps ``labpaper.PaperReader`` completely lock-free.
    """

    def __init__(self, store: Any) -> None:
        self._store = store
        self._lock = threading.Lock()
        self._closed = False

    @property
    def settings(self) -> Any:
        """The store's parsed marker settings."""
        return self._store.settings

    def links(self, *args: Any, **kwargs: Any) -> Any:
        """Read links from the underlying record store under the store lock."""
        with self._lock:
            return self._store.links(*args, **kwargs)

    def open_many(self, *args: Any, **kwargs: Any) -> Any:
        """Open multiple records from the underlying record store under the store lock."""
        with self._lock:
            return self._store.open_many(*args, **kwargs)

    def open(self, *args: Any, **kwargs: Any) -> Any:
        """Open one record from the underlying record store under the store lock."""
        with self._lock:
            return self._store.open(*args, **kwargs)

    def raw(self, *args: Any, **kwargs: Any) -> Any:
        """Read raw record texts under the store lock."""
        with self._lock:
            return self._store.raw(*args, **kwargs)

    def experiments_for(self, *args: Any, **kwargs: Any) -> Any:
        """Resolve SRA experiments under an accession under the store lock."""
        with self._lock:
            return self._store.experiments_for(*args, **kwargs)

    def close(self) -> None:
        """Close the underlying record store if it exposes ``close()`` (idempotent)."""
        if self._closed:
            return
        self._closed = True
        close_fn = getattr(self._store, "close", None)
        if callable(close_fn):
            with self._lock:
                close_fn()


def _close_quietly(handle: Any) -> None:
    if handle is None:
        return
    close_fn = getattr(handle, "close", None)
    if callable(close_fn):
        close_fn()


class StoreSession:
    """One pinned session over record, paper, and optional ontology stores.

    Opening pins the record store's build (``store_build``), the paper store's immutable release
    (``paper_release``), and the ontology store's snapshots together, so a store refreshed mid-pass
    cannot mix two revisions. Closing releases every handle opened by the session.
    """

    def __init__(
        self,
        *,
        store: _LockedStore,
        store_build: str | None,
        papers: PaperReader | None,
        paper_release: str | None,
        ontology: Ontology | None,
    ) -> None:
        self.store: Any = store
        self.store_build = store_build
        self.papers = papers
        self.paper_release = paper_release
        self.ontology = ontology
        self._closed = False

    @classmethod
    def open(
        cls,
        *,
        papers: bool = True,
        ontology: bool = False,
        kind_name: str | None = None,
    ) -> StoreSession:
        """Open pinned handles for a pass, mapping any setup failure to :class:`SetupRefused`.

        When ``papers`` is True, an unconfigured paper store degrades to ``papers=None`` so a study
        with no paper can still be read; a configured paper store that is missing, invalid, or
        corrupt raises :class:`SetupRefused`. Any handle opened before a later failure is closed
        before raising.
        """
        labdata = import_labdata()
        ld_exc = labdata_exceptions()
        try:
            raw_store = labdata.open_store()
        except (ld_exc.StoreNotConfiguredError, ld_exc.NotAStoreError, ld_exc.LabdataError) as exc:
            raise SetupRefused(f"cannot open liulab-data's record store: {exc}") from exc
        locked_store = _LockedStore(raw_store)
        build_val = raw_store.settings.get("build")
        store_build = None if build_val is None else str(build_val)

        paper_reader: PaperReader | None = None
        paper_release: str | None = None
        onto: Ontology | None = None
        try:
            if papers:
                labpaper = import_labpaper()
                try:
                    paper_reader = labpaper.open_paper_store()
                except labpaper.StoreNotConfiguredError:
                    paper_reader = None
                except (
                    labpaper.NotAStoreError,
                    labpaper.StoreCorruptError,
                    labpaper.LabPaperError,
                ) as exc:
                    raise SetupRefused(f"cannot open liulab-paper's paper store: {exc}") from exc
                if paper_reader is not None:
                    paper_release = paper_reader.release_id

            if ontology:
                try:
                    onto = Ontology()
                except (
                    ld_exc.StoreNotConfiguredError,
                    ld_exc.NotAStoreError,
                    ld_exc.OntologyError,
                ) as exc:
                    prefix = (
                        f"kind {kind_name!r} searches liulab-data's ontology store"
                        if kind_name
                        else "cannot open liulab-data's ontology store"
                    )
                    raise SetupRefused(f"{prefix}: {exc}") from exc
        except BaseException:
            _close_quietly(onto)
            _close_quietly(paper_reader)
            _close_quietly(locked_store)
            raise

        return cls(
            store=locked_store,
            store_build=store_build,
            papers=paper_reader,
            paper_release=paper_release,
            ontology=onto,
        )

    def close(self) -> None:
        """Close every handle opened by this session (idempotent)."""
        if self._closed:
            return
        self._closed = True
        try:
            _close_quietly(self.ontology)
        finally:
            try:
                _close_quietly(self.papers)
            finally:
                _close_quietly(self.store)

    def __enter__(self) -> StoreSession:
        """Enter the session context manager."""
        return self

    def __exit__(self, *exc: object) -> None:
        """Close all open store handles on context exit."""
        self.close()


__all__ = [
    "REMEDY_LABDATA",
    "REMEDY_LABPAPER",
    "Ontology",
    "OntologyCandidate",
    "OntologyTerm",
    "StorePackageMissing",
    "StoreSession",
    "import_labdata",
    "import_labpaper",
    "is_placeholder_paper",
    "labdata_exceptions",
    "lookup_ontology_names",
    "needed",
    "normalize_paper_key",
    "ontology_prefixes",
]
