"""Unified store session: pinned opening, SetupRefused error translation, and teardown."""

from __future__ import annotations

import gc
import sys
from pathlib import Path
from typing import Any

import pytest
from labdata.ontology import SnapshotData, SourceTerm
from labdata.ontology import build_tiny_store as build_tiny_ontology
from labpaper import TinyPaper, build_tiny_store

from seqforge.gateway import SetupRefused
from seqforge.store_session import StorePackageMissing, StoreSession


class _FakeRecordStore:
    """Minimal record store recording whether ``close()`` was called."""

    def __init__(self, build: str | None = "rec-2026") -> None:
        self.settings: dict[str, Any] = {} if build is None else {"build": build}
        self.closed = False

    def close(self) -> None:
        self.closed = True


def test_store_session_pins_revisions_and_closes_all_handles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Opening one session pins both record build and paper release and closes every handle."""
    import labdata

    record_store = _FakeRecordStore("rec-42")
    monkeypatch.setattr(labdata, "open_store", lambda root=None: record_store)
    paper_root = build_tiny_store(
        tmp_path / "papers",
        [TinyPaper(key="100", title="Test paper", abstract="Summary.")],
        release_id="rel-2026-01",
    )
    onto_root = build_tiny_ontology(
        tmp_path / "ontologies",
        [SnapshotData("efo", "3.96.0", [SourceTerm("EFO:0008896", "RNA-seq")])],
    )
    monkeypatch.setenv("LABPAPER_ROOT", str(paper_root))
    monkeypatch.setenv("LABDATA_ONTOLOGIES", str(onto_root))

    with StoreSession.open(ontology=True) as session:
        assert session.store_build == "rec-42"
        assert session.paper_release == "rel-2026-01"
        assert session.papers is not None
        assert session.papers.paper("100") is not None
        assert session.ontology is not None
        assert "efo" in session.ontology.snapshots

    gc.collect()
    assert record_store.closed is True


def test_store_session_allows_unconfigured_papers_and_refuses_corrupt_or_missing_stores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unconfigured paper store degrades to None; a corrupt or bad store refuses and closes."""
    import labdata

    record_store = _FakeRecordStore("rec-1")
    monkeypatch.setattr(labdata, "open_store", lambda root=None: record_store)
    monkeypatch.delenv("LABPAPER_ROOT", raising=False)

    with StoreSession.open() as session:
        assert session.store_build == "rec-1"
        assert session.papers is None
        assert session.paper_release is None
    assert record_store.closed is True

    # A non-store directory configured as LABPAPER_ROOT refuses and closes the record store.
    bad_dir = tmp_path / "not-a-store"
    bad_dir.mkdir()
    monkeypatch.setenv("LABPAPER_ROOT", str(bad_dir))
    record_store_2 = _FakeRecordStore("rec-2")
    monkeypatch.setattr(labdata, "open_store", lambda root=None: record_store_2)
    with pytest.raises(SetupRefused, match="paper store"):
        StoreSession.open()
    assert record_store_2.closed is True

    # A store whose current/head.json is corrupt refuses with SetupRefused too.
    corrupt_root = build_tiny_store(tmp_path / "corrupt", [TinyPaper(key="100", title="T")])
    (corrupt_root / "current" / "head.json").write_text("{not json")
    monkeypatch.setenv("LABPAPER_ROOT", str(corrupt_root))
    record_store_3 = _FakeRecordStore("rec-3")
    monkeypatch.setattr(labdata, "open_store", lambda root=None: record_store_3)
    with pytest.raises(SetupRefused, match="paper store"):
        StoreSession.open()
    assert record_store_3.closed is True


def test_store_session_maps_missing_packages_and_closes_on_ontology_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing lab packages raise StorePackageMissing (a SetupRefused); ontology failure cleans up."""
    import labdata

    monkeypatch.setitem(sys.modules, "labpaper", None)
    record_store = _FakeRecordStore("rec-1")
    monkeypatch.setattr(labdata, "open_store", lambda root=None: record_store)
    with pytest.raises(StorePackageMissing, match="liulab-runtime"):
        StoreSession.open()
    assert record_store.closed is True

    # Restore labpaper; fail ontology open after both record and paper stores succeeded.
    monkeypatch.undo()
    paper_root = build_tiny_store(tmp_path / "papers", [TinyPaper(key="100", title="T")])
    monkeypatch.setenv("LABPAPER_ROOT", str(paper_root))
    bad_onto = tmp_path / "no-onto"
    bad_onto.mkdir()
    monkeypatch.setenv("LABDATA_ONTOLOGIES", str(bad_onto))
    record_store_2 = _FakeRecordStore("rec-2")
    monkeypatch.setattr(labdata, "open_store", lambda root=None: record_store_2)

    with pytest.raises(SetupRefused, match="LABDATA_ONTOLOGIES"):
        StoreSession.open(ontology=True)
    gc.collect()
    assert record_store_2.closed is True
