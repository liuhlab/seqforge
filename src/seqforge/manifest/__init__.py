"""``manifest`` — assemble, validate, and hash the two artifacts.

Operations live here; the *schemas* are :mod:`seqforge.models.dataset` (the IR: what the data is) and
:mod:`seqforge.models.processing` (the flags: what to do with it). ``fill`` assembles a Decision into
a dataset manifest — each section keeping its own authority — and ``fill_processing`` builds one of
the many processing manifests a dataset may be paired with. ``validate`` is the refusal contract
(structured ``Blocker``s + a nonzero exit), ``file`` is ``manifest.yaml`` itself (its layout, its
format check and its loader), and ``hash`` gives each artifact a content-addressed
identity plus the ``run_id`` that records their pairing — and, since that pairing is keyed on the
knowledge base too, the hash of the one spec that decided it.
"""

from __future__ import annotations

from .file import (
    ManifestCheck,
    ManifestRefused,
    check_manifest,
    load_manifest,
    manifest_text,
    part_problems,
)
from .fill import (
    ExperimentInputs,
    FillError,
    ProcessingInputs,
    dataset_uris,
    experiment_from_metadata,
    fill_manifest,
    fill_processing,
)
from .hash import dataset_content_hash, processing_content_hash, run_id, spec_content_hash
from .instruct import INSTRUCTABLE_FIELDS, Instruction, instructions_from_assertions
from .policy import (
    DEFAULT_SOLO_FEATURES,
    PolicyError,
    ProcessingDefaults,
    ProcessingOverrides,
    intron_length_cap,
    prep_type_from_assertions,
    prep_type_from_assertions_file,
    processing_defaults,
    resolve_features,
    resolve_processing,
)
from .validate import exit_code_for_report, validate_manifest, validate_processing

__all__ = [
    "DEFAULT_SOLO_FEATURES",
    "INSTRUCTABLE_FIELDS",
    "ExperimentInputs",
    "FillError",
    "Instruction",
    "ManifestCheck",
    "ManifestRefused",
    "PolicyError",
    "ProcessingDefaults",
    "ProcessingInputs",
    "ProcessingOverrides",
    "check_manifest",
    "dataset_content_hash",
    "dataset_uris",
    "exit_code_for_report",
    "experiment_from_metadata",
    "fill_manifest",
    "fill_processing",
    "instructions_from_assertions",
    "intron_length_cap",
    "load_manifest",
    "manifest_text",
    "part_problems",
    "prep_type_from_assertions",
    "prep_type_from_assertions_file",
    "processing_content_hash",
    "processing_defaults",
    "resolve_features",
    "resolve_processing",
    "run_id",
    "spec_content_hash",
    "validate_manifest",
    "validate_processing",
]
