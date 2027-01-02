"""Compare two run bundles across compile hashes, count matrices, raw tables, and QC bundles."""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import re
import zlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import numpy as np
from pydantic import ValidationError
from scipy.sparse import csr_matrix, issparse

from ..compose.admission import admit
from ..kb import load_spec
from ..manifest import (
    dataset_content_hash,
    load_manifest,
    processing_content_hash,
    run_id,
    spec_content_hash,
)
from ..models.dataset import DatasetManifest
from ..models.processing import ProcessingManifest, SoloFeature, SoloQuant
from ..pipeline import DEFAULT_OUTDIR, CompiledPipeline
from ..study.claims import load as load_yaml
from ..study.join import READING_HASH
from ..workspace import SAMPLE_METADATA_TSV, STATE_DIRNAME, pipeline_dir, readable
from . import PLATE_H5AD, resolve_pipeline
from .bulk_h5ad import SUMMARY_OBS_COLUMNS
from .h5ad import STAR_COUNTS, STAR_JUNCTIONS, _stackable, h5ad_suffixes
from .qc import QC_SUFFIX

#: Maximum mismatch entries emitted so a large matrix difference stays readable and deterministic.
MAX_MISMATCHES = 32

_RETURN_CHECKSUMS = "return-sha256.txt"
_CHECKSUM_LINE = re.compile(r"^([0-9a-fA-F]{64}) [ *](.+)$")
_ABSENT = "<absent>"
_STAR_LOG_TIMING_KEYS: frozenset[str] = frozenset(
    {
        "Started job on",
        "Started mapping on",
        "Finished on",
        "Mapping speed, Million of reads per hour",
    }
)
_REQUIRED_STAR_LOG_FINAL_KEYS: tuple[str, ...] = (
    "Number of input reads",
    "Average input read length",
    "Uniquely mapped reads number",
    "Uniquely mapped reads %",
    "Average mapped length",
    "Number of splices: Total",
    "Number of splices: Annotated (sjdb)",
    "Number of splices: GT/AG",
    "Number of splices: GC/AG",
    "Number of splices: AT/AC",
    "Number of splices: Non-canonical",
    "Mismatch rate per base, %",
    "Deletion rate per base",
    "Deletion average length",
    "Insertion rate per base",
    "Insertion average length",
    "Number of reads mapped to multiple loci",
    "% of reads mapped to multiple loci",
    "Number of reads mapped to too many loci",
    "% of reads mapped to too many loci",
    "Number of reads unmapped: too many mismatches",
    "% of reads unmapped: too many mismatches",
    "Number of reads unmapped: too short",
    "% of reads unmapped: too short",
    "Number of reads unmapped: other",
    "% of reads unmapped: other",
)
_BULK_REQUIRED_LAYERS: tuple[str, ...] = ("forward", "reverse")
_BULK_REQUIRED_UNS: tuple[str, ...] = ("primary_strand",)
_STARSOLO_MAIN_REQUIRED_UNS: tuple[str, ...] = (
    "primary_feature",
    "soloFeatures",
    "n_barcodes_whitelist",
    "n_barcodes_retained",
)
_STARSOLO_VELOCYTO_REQUIRED_LAYERS: tuple[str, ...] = ("ambiguous", "spliced", "unspliced")
_STARSOLO_VELOCYTO_REQUIRED_UNS: tuple[str, ...] = (
    "primary_feature",
    "n_barcodes_whitelist",
    "n_barcodes_retained",
)
_COMMON_QC_KEYS: tuple[str, ...] = ("sample", "assembly", "log_final")
_STARSOLO_QC_KEYS: tuple[str, ...] = (
    *_COMMON_QC_KEYS,
    "soloFeatures",
    "barcodes_stats",
    "summary",
    "features_stats",
    "umi_per_cell",
    "default_filtered_barcodes",
    "splice_junctions",
)


class CompareBundleError(RuntimeError):
    """A run bundle is missing a required file, carries unreadable data, or fails checksum checks."""


@dataclass(frozen=True)
class _CompareSpec:
    sparse_matrices: bool
    fan_in_h5ad: str | None
    raw_tables: tuple[str, ...]
    required_qc_keys: tuple[str, ...]
    required_int_obs: tuple[str, ...] = ()


_COMPARE_SPECS: dict[str, _CompareSpec] = {
    "map/star": _CompareSpec(
        sparse_matrices=False,
        fan_in_h5ad=PLATE_H5AD,
        raw_tables=(STAR_COUNTS, STAR_JUNCTIONS),
        required_qc_keys=_COMMON_QC_KEYS,
        required_int_obs=SUMMARY_OBS_COLUMNS,
    ),
    "map/starsolo": _CompareSpec(
        sparse_matrices=True,
        fan_in_h5ad=None,
        raw_tables=(),
        required_qc_keys=_STARSOLO_QC_KEYS,
    ),
}


@dataclass(frozen=True)
class _BundleIdentity:
    root: Path
    results_dir: Path
    manifest: DatasetManifest
    processing: ProcessingManifest
    module: str
    dataset_hash: str
    processing_hash: str
    run_id: str
    samples: list[str]
    sample_table_bytes: bytes


def _record_mismatch(
    mismatches: list[dict[str, object]],
    *,
    artifact: str,
    field: str,
    left: object,
    right: object,
) -> None:
    if len(mismatches) < MAX_MISMATCHES:
        mismatches.append(
            {
                "artifact": artifact,
                "field": field,
                "left": left,
                "right": right,
            }
        )


def _read_bytes(path: Path, rel_artifact: str) -> bytes:
    if not path.is_file():
        raise CompareBundleError(f"missing required file: {rel_artifact}")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise CompareBundleError(f"unreadable file: {rel_artifact}") from exc


def _sha256_file(path: Path, rel_artifact: str) -> str:
    if not path.is_file():
        raise CompareBundleError(f"missing required file: {rel_artifact}")
    try:
        with path.open("rb") as fh:
            return hashlib.file_digest(fh, "sha256").hexdigest()
    except OSError as exc:
        raise CompareBundleError(f"unreadable file: {rel_artifact}") from exc


def _load_bundle_manifest(root: Path) -> DatasetManifest:
    return load_manifest(root / STATE_DIRNAME / "manifest.yaml")


def _load_bundle_processing(root: Path) -> ProcessingManifest:
    rel = f"{STATE_DIRNAME}/processing.yaml"
    path = root / STATE_DIRNAME / "processing.yaml"
    if not path.is_file():
        raise CompareBundleError(f"missing required file: {rel}")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise CompareBundleError(f"unreadable recipe: {rel}") from exc
    data, problems = load_yaml(text)
    if problems or not isinstance(data, Mapping):
        raise CompareBundleError(f"malformed YAML in recipe: {rel}")
    try:
        return ProcessingManifest.model_validate(dict(data))
    except ValidationError as exc:
        raise CompareBundleError(f"invalid recipe: {rel}") from exc


def _verify_return_checksums(root: Path) -> None:
    checksum_path = root / _RETURN_CHECKSUMS
    if not checksum_path.exists():
        return
    if not checksum_path.is_file():
        raise CompareBundleError(f"unreadable {_RETURN_CHECKSUMS} checksum file")
    try:
        lines = [ln for ln in checksum_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except (OSError, UnicodeDecodeError) as exc:
        raise CompareBundleError(f"unreadable {_RETURN_CHECKSUMS} checksum file") from exc
    if not lines:
        raise CompareBundleError(f"empty {_RETURN_CHECKSUMS} checksum file")
    resolved_root = root.resolve()
    for line in lines:
        matched = _CHECKSUM_LINE.match(line)
        if matched is None:
            raise CompareBundleError(f"malformed {_RETURN_CHECKSUMS} checksum file")
        expected_hex, raw_rel = matched.group(1).lower(), matched.group(2)
        if raw_rel.startswith("./"):
            raw_rel = raw_rel[2:]
        rel_posix = PurePosixPath(raw_rel)
        if (
            not raw_rel
            or raw_rel.startswith("/")
            or ".." in rel_posix.parts
            or "." in rel_posix.parts
        ):
            raise CompareBundleError(f"invalid path in {_RETURN_CHECKSUMS}")
        target = root.joinpath(*rel_posix.parts)
        rel_str = rel_posix.as_posix()
        try:
            target_resolved = target.resolve()
            target_resolved.relative_to(resolved_root)
        except (OSError, ValueError) as exc:
            raise CompareBundleError(f"invalid path in {_RETURN_CHECKSUMS}: {rel_str}") from exc
        actual_hex = _sha256_file(target, rel_str)
        if actual_hex != expected_hex:
            raise CompareBundleError(f"checksum mismatch in {_RETURN_CHECKSUMS}: {rel_str}")


def _resolve_results_dir(root: Path, processing_id: str, rid: str) -> Path:
    top_results = root / DEFAULT_OUTDIR
    if top_results.is_dir():
        return top_results
    exact = CompiledPipeline(pipeline_dir(root, readable(processing_id, rid)))
    if exact.snakefile.is_file():
        return exact.results_dir
    raise CompareBundleError("workspace holds no compiled pipeline matching run_id")


def _resolve_bundle(root: Path) -> _BundleIdentity:
    if not root.is_dir():
        raise CompareBundleError("bundle directory does not exist")
    _verify_return_checksums(root)
    manifest = _load_bundle_manifest(root)
    processing = _load_bundle_processing(root)
    table_rel = f"{STATE_DIRNAME}/{SAMPLE_METADATA_TSV}"
    table_bytes = _read_bytes(root / STATE_DIRNAME / SAMPLE_METADATA_TSV, table_rel)

    chemistry = manifest.library.chemistry.value
    if not chemistry:
        raise CompareBundleError("manifest declares no chemistry")
    spec = load_spec(chemistry[0])
    try:
        module = resolve_pipeline(spec)
    except KeyError as exc:
        raise CompareBundleError("manifest chemistry resolves to no workflow module") from exc

    admission = admit(manifest, spec)
    samples = sorted(
        s.sample_id
        for s in (admission.admitted if admission is not None else manifest.experiment.samples)
    )
    d_hash = dataset_content_hash(manifest)
    p_hash = processing_content_hash(processing)
    rid = run_id(
        dataset_hash=d_hash,
        processing_hash=p_hash,
        spec_hash=spec_content_hash(spec),
        workflow_version=processing.provenance.workflow_version,
    )
    return _BundleIdentity(
        root=root,
        results_dir=_resolve_results_dir(root, processing.processing_id, rid),
        manifest=manifest,
        processing=processing,
        module=module.name,
        dataset_hash=d_hash,
        processing_hash=p_hash,
        run_id=rid,
        samples=samples,
        sample_table_bytes=table_bytes,
    )


def _to_json_value(value: Any) -> object:
    if value is None or isinstance(value, str | bool | int | float):
        return value
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return None if np.isnan(value) else float(value)
    if isinstance(value, np.ndarray):
        return [_to_json_value(item) for item in value.tolist()]
    if isinstance(value, list | tuple):
        return [_to_json_value(item) for item in value]
    if isinstance(value, Mapping):
        return {str(k): _to_json_value(v) for k, v in value.items()}
    return str(value)


def _is_missing_scalar(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, float | np.floating):
        return math.isnan(float(value))
    return type(value).__name__ == "NAType"


def _series_values(series: Any) -> list[object]:
    return [None if _is_missing_scalar(item) else _to_json_value(item) for item in series.tolist()]


def _column_dtype_kind(dtype: Any) -> str:
    dtype_name = str(getattr(dtype, "name", dtype))
    if dtype_name == "category" or type(dtype).__name__ == "CategoricalDtype":
        return "category"
    kind = getattr(dtype, "kind", None)
    if (isinstance(dtype, np.dtype) and np.issubdtype(dtype, np.integer)) or kind in ("i", "u"):
        return "integer"
    if kind == "f":
        return "float"
    if kind == "b":
        return "bool"
    if dtype_name in ("object", "string", "str") or kind in ("U", "S", "T"):
        return "string"
    return dtype_name


def _compare_dataframe(
    df_a: Any,
    df_b: Any,
    *,
    artifact: str,
    name: str,
    mismatches: list[dict[str, object]],
) -> bool:
    equal = True
    cols_a = [str(c) for c in df_a.columns]
    cols_b = [str(c) for c in df_b.columns]
    if cols_a != cols_b:
        equal = False
        _record_mismatch(
            mismatches,
            artifact=artifact,
            field=f"{name}.columns",
            left=cols_a,
            right=cols_b,
        )
    shared = [c for c in cols_a if c in set(cols_b)]
    for col in shared:
        s_a = df_a[col]
        s_b = df_b[col]
        if len(s_a) != len(s_b):
            equal = False
            _record_mismatch(
                mismatches,
                artifact=artifact,
                field=f"{name}.{col}.length",
                left=len(s_a),
                right=len(s_b),
            )
            continue
        if _column_dtype_kind(s_a.dtype) != _column_dtype_kind(s_b.dtype):
            equal = False
            _record_mismatch(
                mismatches,
                artifact=artifact,
                field=f"{name}.{col}.dtype",
                left=str(getattr(s_a.dtype, "name", s_a.dtype)),
                right=str(getattr(s_b.dtype, "name", s_b.dtype)),
            )
            continue
        if s_a.equals(s_b):
            continue
        vals_a = _series_values(s_a)
        vals_b = _series_values(s_b)
        for idx, (va, vb) in enumerate(zip(vals_a, vals_b, strict=True)):
            if type(va) is not type(vb) or va != vb:
                equal = False
                _record_mismatch(
                    mismatches,
                    artifact=artifact,
                    field=f"{name}.{col}[{idx}]",
                    left=va,
                    right=vb,
                )
                break
    return equal


def _compare_dense_matrix(
    raw_a: Any,
    raw_b: Any,
    *,
    artifact: str,
    field_name: str,
    obs_names: Sequence[str],
    var_names: Sequence[str],
    axes_equal: bool,
    mismatches: list[dict[str, object]],
) -> bool:
    if issparse(raw_a) or issparse(raw_b):
        _record_mismatch(
            mismatches,
            artifact=artifact,
            field=f"{field_name}.format",
            left="sparse" if issparse(raw_a) else "dense",
            right="sparse" if issparse(raw_b) else "dense",
        )
        return False
    arr_a = np.asarray(raw_a)
    arr_b = np.asarray(raw_b)
    equal = True
    if not np.issubdtype(arr_a.dtype, np.integer) or not np.issubdtype(arr_b.dtype, np.integer):
        equal = False
        _record_mismatch(
            mismatches,
            artifact=artifact,
            field=f"{field_name}.dtype",
            left=str(arr_a.dtype),
            right=str(arr_b.dtype),
        )
        return False
    if arr_a.shape != arr_b.shape:
        _record_mismatch(
            mismatches,
            artifact=artifact,
            field=f"{field_name}.shape",
            left=list(arr_a.shape),
            right=list(arr_b.shape),
        )
        return False
    if np.array_equal(arr_a, arr_b):
        return equal
    diff_rows, diff_cols = np.nonzero(arr_a != arr_b)
    for r_idx, c_idx in zip(diff_rows.tolist(), diff_cols.tolist(), strict=False):
        if len(mismatches) >= MAX_MISMATCHES:
            break
        coord = f"{obs_names[r_idx]},{var_names[c_idx]}" if axes_equal else f"{r_idx},{c_idx}"
        _record_mismatch(
            mismatches,
            artifact=artifact,
            field=f"{field_name}[{coord}]",
            left=int(arr_a[r_idx, c_idx]),
            right=int(arr_b[r_idx, c_idx]),
        )
    return False


def _canonical_csr(raw: Any) -> csr_matrix:
    mat = csr_matrix(raw, copy=True)
    mat.sum_duplicates()
    mat.eliminate_zeros()
    mat.sort_indices()
    return mat


def _compare_sparse_matrix(
    raw_a: Any,
    raw_b: Any,
    *,
    artifact: str,
    field_name: str,
    obs_names: Sequence[str],
    var_names: Sequence[str],
    axes_equal: bool,
    mismatches: list[dict[str, object]],
) -> bool:
    if not issparse(raw_a) or not issparse(raw_b):
        _record_mismatch(
            mismatches,
            artifact=artifact,
            field=f"{field_name}.format",
            left="sparse" if issparse(raw_a) else "dense",
            right="sparse" if issparse(raw_b) else "dense",
        )
        return False
    if not np.issubdtype(raw_a.dtype, np.integer) or not np.issubdtype(raw_b.dtype, np.integer):
        _record_mismatch(
            mismatches,
            artifact=artifact,
            field=f"{field_name}.dtype",
            left=str(raw_a.dtype),
            right=str(raw_b.dtype),
        )
        return False
    if raw_a.shape != raw_b.shape:
        _record_mismatch(
            mismatches,
            artifact=artifact,
            field=f"{field_name}.shape",
            left=list(raw_a.shape),
            right=list(raw_b.shape),
        )
        return False
    csr_a = _canonical_csr(raw_a)
    csr_b = _canonical_csr(raw_b)
    if (
        csr_a.nnz == csr_b.nnz
        and np.array_equal(csr_a.indptr, csr_b.indptr)
        and np.array_equal(csr_a.indices, csr_b.indices)
        and np.array_equal(csr_a.data, csr_b.data)
    ):
        return True
    diff = (csr_a.astype(np.int64) - csr_b.astype(np.int64)).tocoo()
    order = np.lexsort((diff.col, diff.row))
    for pos in order.tolist():
        if len(mismatches) >= MAX_MISMATCHES:
            break
        r_idx = int(diff.row[pos])
        c_idx = int(diff.col[pos])
        coord = f"{obs_names[r_idx]},{var_names[c_idx]}" if axes_equal else f"{r_idx},{c_idx}"
        _record_mismatch(
            mismatches,
            artifact=artifact,
            field=f"{field_name}[{coord}]",
            left=int(csr_a[r_idx, c_idx]),
            right=int(csr_b[r_idx, c_idx]),
        )
    return False


def _matrix_stats(raw: Any) -> tuple[int, int]:
    if issparse(raw):
        data = np.asarray(raw.data)
        return int(np.count_nonzero(data)), int(data.sum(dtype=np.int64))
    arr = np.asarray(raw)
    return int(np.count_nonzero(arr)), int(arr.sum(dtype=np.int64))


def _read_h5ad(path: Path, rel_artifact: str) -> Any:
    import anndata as ad

    if not path.is_file():
        raise CompareBundleError(f"missing required file: {rel_artifact}")
    try:
        adata = ad.read_h5ad(path)
    except Exception as exc:
        raise CompareBundleError(f"unreadable h5ad deliverable: {rel_artifact}") from exc
    if adata.X is None:
        raise CompareBundleError(f"missing count matrix X: {rel_artifact}")
    return adata


def _layer_names(adata: Any) -> list[str]:
    return sorted(str(k) for k in adata.layers.keys() if k is not None)  # noqa: SIM118


def _expected_starsolo_main_layers(features: Sequence[SoloFeature]) -> tuple[str, ...]:
    stackable = _stackable(features)
    if not stackable:
        return ()
    primary = features[0] if features and features[0] in stackable else stackable[0]
    return tuple(sorted(feat for feat in stackable if feat != primary))


def _compare_h5ad(
    path_a: Path,
    path_b: Path,
    *,
    artifact: str,
    sparse: bool,
    required_layers: Sequence[str],
    required_int_obs: Sequence[str],
    required_uns_keys: Sequence[str],
    optional_uns_keys: Sequence[str],
    mismatches: list[dict[str, object]],
) -> dict[str, object]:
    adata_a = _read_h5ad(path_a, artifact)
    adata_b = _read_h5ad(path_b, artifact)

    equal = True
    obs_a = [str(x) for x in adata_a.obs_names]
    obs_b = [str(x) for x in adata_b.obs_names]
    if obs_a != obs_b:
        equal = False
        if len(obs_a) != len(obs_b):
            _record_mismatch(
                mismatches,
                artifact=artifact,
                field="obs_names.length",
                left=len(obs_a),
                right=len(obs_b),
            )
        else:
            for idx, (oa, ob) in enumerate(zip(obs_a, obs_b, strict=True)):
                if oa != ob:
                    _record_mismatch(
                        mismatches,
                        artifact=artifact,
                        field=f"obs_names[{idx}]",
                        left=oa,
                        right=ob,
                    )
                    break

    var_a = [str(x) for x in adata_a.var_names]
    var_b = [str(x) for x in adata_b.var_names]
    if var_a != var_b:
        equal = False
        if len(var_a) != len(var_b):
            _record_mismatch(
                mismatches,
                artifact=artifact,
                field="var_names.length",
                left=len(var_a),
                right=len(var_b),
            )
        else:
            for idx, (va, vb) in enumerate(zip(var_a, var_b, strict=True)):
                if va != vb:
                    _record_mismatch(
                        mismatches,
                        artifact=artifact,
                        field=f"var_names[{idx}]",
                        left=va,
                        right=vb,
                    )
                    break

    axes_equal = (obs_a == obs_b) and (var_a == var_b)
    if not _compare_dataframe(
        adata_a.var, adata_b.var, artifact=artifact, name="var", mismatches=mismatches
    ):
        equal = False
    if not _compare_dataframe(
        adata_a.obs, adata_b.obs, artifact=artifact, name="obs", mismatches=mismatches
    ):
        equal = False

    cols_a_set = {str(c) for c in adata_a.obs.columns}
    cols_b_set = {str(c) for c in adata_b.obs.columns}
    for col in required_int_obs:
        in_a = col in cols_a_set
        in_b = col in cols_b_set
        if not in_a or not in_b:
            equal = False
            if not in_a and not in_b:
                _record_mismatch(
                    mismatches,
                    artifact=artifact,
                    field=f"obs.{col}",
                    left=_ABSENT,
                    right=_ABSENT,
                )
        else:
            dt_a = adata_a.obs[col].dtype
            dt_b = adata_b.obs[col].dtype
            kind_a = _column_dtype_kind(dt_a)
            kind_b = _column_dtype_kind(dt_b)
            if kind_a != "integer" or kind_b != "integer":
                equal = False
                if kind_a == kind_b:
                    _record_mismatch(
                        mismatches,
                        artifact=artifact,
                        field=f"obs.{col}.dtype",
                        left=str(getattr(dt_a, "name", dt_a)),
                        right=str(getattr(dt_b, "name", dt_b)),
                    )

    for key in required_uns_keys:
        in_a = key in adata_a.uns
        in_b = key in adata_b.uns
        val_a = _to_json_value(adata_a.uns[key]) if in_a else _ABSENT
        val_b = _to_json_value(adata_b.uns[key]) if in_b else _ABSENT
        if not in_a or not in_b or val_a != val_b:
            equal = False
            _record_mismatch(
                mismatches,
                artifact=artifact,
                field=f"uns.{key}",
                left=val_a,
                right=val_b,
            )
    for key in optional_uns_keys:
        in_a = key in adata_a.uns
        in_b = key in adata_b.uns
        val_a = _to_json_value(adata_a.uns[key]) if in_a else _ABSENT
        val_b = _to_json_value(adata_b.uns[key]) if in_b else _ABSENT
        if val_a != val_b:
            equal = False
            _record_mismatch(
                mismatches,
                artifact=artifact,
                field=f"uns.{key}",
                left=val_a,
                right=val_b,
            )

    compare_matrix = _compare_sparse_matrix if sparse else _compare_dense_matrix
    if not compare_matrix(
        adata_a.X,
        adata_b.X,
        artifact=artifact,
        field_name="X",
        obs_names=obs_a,
        var_names=var_a,
        axes_equal=axes_equal,
        mismatches=mismatches,
    ):
        equal = False

    layers_a = _layer_names(adata_a)
    layers_b = _layer_names(adata_b)
    if layers_a != layers_b:
        equal = False
        _record_mismatch(
            mismatches,
            artifact=artifact,
            field="layers",
            left=layers_a,
            right=layers_b,
        )
    layers_a_set = set(layers_a)
    layers_b_set = set(layers_b)
    for req_layer in required_layers:
        if req_layer not in layers_a_set or req_layer not in layers_b_set:
            equal = False
            if layers_a == layers_b:
                _record_mismatch(
                    mismatches,
                    artifact=artifact,
                    field=f"layers.{req_layer}",
                    left=_ABSENT,
                    right=_ABSENT,
                )
    for layer in [name for name in layers_a if name in layers_b_set]:
        if not compare_matrix(
            adata_a.layers[layer],
            adata_b.layers[layer],
            artifact=artifact,
            field_name=f"layers.{layer}",
            obs_names=obs_a,
            var_names=var_a,
            axes_equal=axes_equal,
            mismatches=mismatches,
        ):
            equal = False

    nnz, total_count = _matrix_stats(adata_a.X)
    return {
        "artifact": artifact,
        "shape": [int(adata_a.n_obs), int(adata_a.n_vars)],
        "layers": layers_a,
        "nnz": nnz,
        "total_count": total_count,
        "equal": equal,
    }


def _load_stripped_qc_bundle(path: Path, rel_artifact: str) -> dict[str, object]:
    if not path.is_file():
        raise CompareBundleError(f"missing required file: {rel_artifact}")
    try:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (
        OSError,
        EOFError,
        gzip.BadGzipFile,
        zlib.error,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ) as exc:
        raise CompareBundleError(f"unreadable QC bundle: {rel_artifact}") from exc
    if not isinstance(raw, dict):
        raise CompareBundleError(f"QC bundle is not a JSON object: {rel_artifact}")
    cleaned: dict[str, object] = {
        str(k): v for k, v in raw.items() if k not in ("log_out", "log_progress")
    }
    log_final = cleaned.get("log_final")
    if isinstance(log_final, Mapping):
        cleaned["log_final"] = {
            str(k): v for k, v in log_final.items() if k not in _STAR_LOG_TIMING_KEYS
        }
    return cleaned


def _diff_json(
    left: object,
    right: object,
    *,
    artifact: str,
    prefix: str,
    mismatches: list[dict[str, object]],
) -> bool:
    if isinstance(left, dict) and isinstance(right, dict):
        equal = True
        for key in sorted(set(left) | set(right)):
            field = f"{prefix}.{key}" if prefix else str(key)
            if key not in left:
                equal = False
                _record_mismatch(
                    mismatches, artifact=artifact, field=field, left=_ABSENT, right=right[key]
                )
            elif key not in right:
                equal = False
                _record_mismatch(
                    mismatches, artifact=artifact, field=field, left=left[key], right=_ABSENT
                )
            elif not _diff_json(
                left[key], right[key], artifact=artifact, prefix=field, mismatches=mismatches
            ):
                equal = False
        return equal
    if isinstance(left, list) and isinstance(right, list):
        equal = True
        if len(left) != len(right):
            equal = False
            _record_mismatch(
                mismatches,
                artifact=artifact,
                field=f"{prefix}.length",
                left=len(left),
                right=len(right),
            )
        for idx, (la, rb) in enumerate(zip(left, right, strict=False)):
            if not _diff_json(
                la, rb, artifact=artifact, prefix=f"{prefix}[{idx}]", mismatches=mismatches
            ):
                equal = False
                if len(mismatches) >= MAX_MISMATCHES:
                    break
        return equal
    if type(left) is not type(right) or left != right:
        _record_mismatch(mismatches, artifact=artifact, field=prefix, left=left, right=right)
        return False
    return True


def _check_required_qc_structure(
    left_qc: Mapping[str, object],
    right_qc: Mapping[str, object],
    *,
    required_keys: Sequence[str],
    artifact: str,
    mismatches: list[dict[str, object]],
) -> bool:
    ok = True
    for key in required_keys:
        in_a = key in left_qc
        in_b = key in right_qc
        if not in_a or not in_b:
            ok = False
            if not in_a and not in_b:
                _record_mismatch(
                    mismatches,
                    artifact=artifact,
                    field=key,
                    left=_ABSENT,
                    right=_ABSENT,
                )

    lf_a = left_qc.get("log_final")
    lf_b = right_qc.get("log_final")
    if "log_final" in left_qc or "log_final" in right_qc:
        if not isinstance(lf_a, dict) or not isinstance(lf_b, dict):
            ok = False
            if "log_final" in left_qc and "log_final" in right_qc and lf_a == lf_b:
                _record_mismatch(
                    mismatches,
                    artifact=artifact,
                    field="log_final",
                    left=lf_a,
                    right=lf_b,
                )
        else:
            for metric_key in _REQUIRED_STAR_LOG_FINAL_KEYS:
                in_a = metric_key in lf_a
                in_b = metric_key in lf_b
                if not in_a or not in_b:
                    ok = False
                    if not in_a and not in_b:
                        _record_mismatch(
                            mismatches,
                            artifact=artifact,
                            field=f"log_final.{metric_key}",
                            left=_ABSENT,
                            right=_ABSENT,
                        )
    return ok


def _validate_side_deliverables(
    side: _BundleIdentity,
    spec: _CompareSpec,
) -> tuple[list[str], dict[tuple[str, str], bytes], dict[str, dict[str, object]]]:
    raw_tables: dict[tuple[str, str], bytes] = {}
    qc_bundles: dict[str, dict[str, object]] = {}
    suffixes: list[str] = []
    if spec.fan_in_h5ad is not None:
        combined_rel = f"{DEFAULT_OUTDIR}/{spec.fan_in_h5ad}"
        if not (side.results_dir / spec.fan_in_h5ad).is_file():
            raise CompareBundleError(f"missing required file: {combined_rel}")
        for sample in side.samples:
            for table_name in spec.raw_tables:
                rel = f"{DEFAULT_OUTDIR}/{sample}/{table_name}"
                raw_tables[(sample, table_name)] = _read_bytes(
                    side.results_dir / sample / table_name, rel
                )
    else:
        quant = side.processing.processing.quantification.value
        if not isinstance(quant, SoloQuant):
            raise CompareBundleError("starsolo recipe does not declare solo quantification")
        suffixes = h5ad_suffixes(quant.features)
        for sample in side.samples:
            for suffix in suffixes:
                rel = f"{DEFAULT_OUTDIR}/{sample}/{sample}{suffix}"
                if not (side.results_dir / sample / f"{sample}{suffix}").is_file():
                    raise CompareBundleError(f"missing required file: {rel}")
    for sample in side.samples:
        rel = f"{DEFAULT_OUTDIR}/{sample}/{sample}{QC_SUFFIX}"
        qc_bundles[sample] = _load_stripped_qc_bundle(
            side.results_dir / sample / f"{sample}{QC_SUFFIX}", rel
        )
    return suffixes, raw_tables, qc_bundles


def _verify_all_h5ads_readable(
    side: _BundleIdentity, spec: _CompareSpec, suffixes: Sequence[str]
) -> None:
    if spec.fan_in_h5ad is not None:
        _read_h5ad(side.results_dir / spec.fan_in_h5ad, f"{DEFAULT_OUTDIR}/{spec.fan_in_h5ad}")
        return
    for sample in side.samples:
        for suffix in suffixes:
            _read_h5ad(
                side.results_dir / sample / f"{sample}{suffix}",
                f"{DEFAULT_OUTDIR}/{sample}/{sample}{suffix}",
            )


def compare_runs(bundle_a: Path, bundle_b: Path) -> dict[str, object]:
    """Compare two run bundles and return a path-free JSON-serialisable summary."""
    left = _resolve_bundle(bundle_a)
    right = _resolve_bundle(bundle_b)
    spec_left = _COMPARE_SPECS.get(left.module)
    if spec_left is None:
        raise CompareBundleError(f"unsupported workflow module: {left.module}")
    spec_right = _COMPARE_SPECS.get(right.module)
    if spec_right is None:
        raise CompareBundleError(f"unsupported workflow module: {right.module}")

    suffixes_left, raw_left, qc_left = _validate_side_deliverables(left, spec_left)
    suffixes_right, raw_right, qc_right = _validate_side_deliverables(right, spec_right)

    mismatches: list[dict[str, object]] = []
    if left.module != right.module:
        _verify_all_h5ads_readable(left, spec_left, suffixes_left)
        _verify_all_h5ads_readable(right, spec_right, suffixes_right)
        _record_mismatch(
            mismatches,
            artifact=f"{STATE_DIRNAME}/manifest.yaml",
            field="module",
            left=left.module,
            right=right.module,
        )
    if left.dataset_hash != right.dataset_hash:
        _record_mismatch(
            mismatches,
            artifact=f"{STATE_DIRNAME}/manifest.yaml",
            field="dataset_hash",
            left=left.dataset_hash,
            right=right.dataset_hash,
        )
    if (
        left.processing_hash != right.processing_hash
        or left.processing.provenance.processing_hash != left.processing_hash
        or right.processing.provenance.processing_hash != right.processing_hash
    ):
        left_p = (
            left.processing.provenance.processing_hash
            if left.processing.provenance.processing_hash != left.processing_hash
            else left.processing_hash
        )
        right_p = (
            right.processing.provenance.processing_hash
            if right.processing.provenance.processing_hash != right.processing_hash
            else right.processing_hash
        )
        _record_mismatch(
            mismatches,
            artifact=f"{STATE_DIRNAME}/processing.yaml",
            field="processing_hash",
            left=left_p if left_p != right_p else left.processing_hash,
            right=right_p if left_p != right_p else "tampered",
        )
    for side_label, side in (("left", left), ("right", right)):
        if (
            side.processing.dataset is not None
            and side.processing.dataset.dataset_hash != side.dataset_hash
        ):
            _record_mismatch(
                mismatches,
                artifact=f"{STATE_DIRNAME}/processing.yaml",
                field="dataset.dataset_hash",
                left=side.dataset_hash
                if side_label == "right"
                else side.processing.dataset.dataset_hash,
                right=side.processing.dataset.dataset_hash
                if side_label == "right"
                else side.dataset_hash,
            )
    if left.run_id != right.run_id:
        _record_mismatch(
            mismatches,
            artifact=f"{STATE_DIRNAME}/processing.yaml",
            field="run_id",
            left=left.run_id,
            right=right.run_id,
        )
    if left.samples != right.samples:
        _record_mismatch(
            mismatches,
            artifact=f"{STATE_DIRNAME}/manifest.yaml",
            field="samples",
            left=left.samples,
            right=right.samples,
        )
    if left.sample_table_bytes != right.sample_table_bytes:
        _record_mismatch(
            mismatches,
            artifact=f"{STATE_DIRNAME}/{SAMPLE_METADATA_TSV}",
            field="sha256",
            left=hashlib.sha256(left.sample_table_bytes).hexdigest(),
            right=hashlib.sha256(right.sample_table_bytes).hexdigest(),
        )

    matrices: list[dict[str, object]] = []
    raw_tables_equal: bool | None = True if spec_left.raw_tables else None
    if left.module != right.module:
        return {
            "passed": False,
            "module": left.module,
            "dataset_hash": left.dataset_hash,
            "processing_hash": left.processing_hash,
            "run_id": left.run_id,
            "n_samples": len(left.samples),
            "matrices": matrices,
            "raw_tables_equal": False if spec_left.raw_tables else None,
            "qc_bundles_equal": False,
            "mismatches": mismatches,
        }

    shared_samples = [s for s in left.samples if s in set(right.samples)]
    if spec_left.fan_in_h5ad is not None:
        combined_rel = f"{DEFAULT_OUTDIR}/{spec_left.fan_in_h5ad}"
        matrices.append(
            _compare_h5ad(
                left.results_dir / spec_left.fan_in_h5ad,
                right.results_dir / spec_left.fan_in_h5ad,
                artifact=combined_rel,
                sparse=spec_left.sparse_matrices,
                required_layers=_BULK_REQUIRED_LAYERS,
                required_int_obs=spec_left.required_int_obs,
                required_uns_keys=_BULK_REQUIRED_UNS,
                optional_uns_keys=(READING_HASH,),
                mismatches=mismatches,
            )
        )
        raw_tables_equal = left.samples == right.samples
        for sample in shared_samples:
            for table_name in spec_left.raw_tables:
                rel = f"{DEFAULT_OUTDIR}/{sample}/{table_name}"
                bytes_a = raw_left[(sample, table_name)]
                bytes_b = raw_right[(sample, table_name)]
                if bytes_a != bytes_b:
                    raw_tables_equal = False
                    _record_mismatch(
                        mismatches,
                        artifact=rel,
                        field="sha256",
                        left=hashlib.sha256(bytes_a).hexdigest(),
                        right=hashlib.sha256(bytes_b).hexdigest(),
                    )
    else:
        if suffixes_left != suffixes_right:
            _record_mismatch(
                mismatches,
                artifact=f"{STATE_DIRNAME}/processing.yaml",
                field="h5ad_suffixes",
                left=suffixes_left,
                right=suffixes_right,
            )
        quant_left = left.processing.processing.quantification.value
        quant_right = right.processing.processing.quantification.value
        assert isinstance(quant_left, SoloQuant)
        assert isinstance(quant_right, SoloQuant)
        main_layers_required = tuple(
            sorted(
                set(_expected_starsolo_main_layers(quant_left.features))
                | set(_expected_starsolo_main_layers(quant_right.features))
            )
        )
        shared_suffixes = [s for s in suffixes_left if s in set(suffixes_right)]
        compared_pairs = {
            (sample, suffix) for sample in shared_samples for suffix in shared_suffixes
        }
        for sample in left.samples:
            for suffix in suffixes_left:
                if (sample, suffix) not in compared_pairs:
                    _read_h5ad(
                        left.results_dir / sample / f"{sample}{suffix}",
                        f"{DEFAULT_OUTDIR}/{sample}/{sample}{suffix}",
                    )
        for sample in right.samples:
            for suffix in suffixes_right:
                if (sample, suffix) not in compared_pairs:
                    _read_h5ad(
                        right.results_dir / sample / f"{sample}{suffix}",
                        f"{DEFAULT_OUTDIR}/{sample}/{sample}{suffix}",
                    )
        for sample in shared_samples:
            for suffix in shared_suffixes:
                rel = f"{DEFAULT_OUTDIR}/{sample}/{sample}{suffix}"
                is_velocyto = suffix == ".velocyto.h5ad"
                matrices.append(
                    _compare_h5ad(
                        left.results_dir / sample / f"{sample}{suffix}",
                        right.results_dir / sample / f"{sample}{suffix}",
                        artifact=rel,
                        sparse=True,
                        required_layers=(
                            _STARSOLO_VELOCYTO_REQUIRED_LAYERS
                            if is_velocyto
                            else main_layers_required
                        ),
                        required_int_obs=(),
                        required_uns_keys=(
                            _STARSOLO_VELOCYTO_REQUIRED_UNS
                            if is_velocyto
                            else _STARSOLO_MAIN_REQUIRED_UNS
                        ),
                        optional_uns_keys=(READING_HASH,),
                        mismatches=mismatches,
                    )
                )
        matrices.sort(key=lambda item: str(item["artifact"]))

    matrices_equal = (
        left.samples == right.samples
        and suffixes_left == suffixes_right
        and bool(matrices)
        and all(bool(m["equal"]) for m in matrices)
    )
    qc_bundles_equal = left.samples == right.samples
    for sample in shared_samples:
        rel = f"{DEFAULT_OUTDIR}/{sample}/{sample}{QC_SUFFIX}"
        diff_ok = _diff_json(
            qc_left[sample], qc_right[sample], artifact=rel, prefix="", mismatches=mismatches
        )
        struct_ok = _check_required_qc_structure(
            qc_left[sample],
            qc_right[sample],
            required_keys=spec_left.required_qc_keys,
            artifact=rel,
            mismatches=mismatches,
        )
        if not diff_ok or not struct_ok:
            qc_bundles_equal = False

    raw_ok = raw_tables_equal is None or raw_tables_equal
    passed = not mismatches and matrices_equal and raw_ok and qc_bundles_equal
    return {
        "passed": passed,
        "module": left.module,
        "dataset_hash": left.dataset_hash,
        "processing_hash": left.processing_hash,
        "run_id": left.run_id,
        "n_samples": len(left.samples),
        "matrices": matrices,
        "raw_tables_equal": raw_tables_equal,
        "qc_bundles_equal": qc_bundles_equal,
        "mismatches": mismatches,
    }


__all__ = ["MAX_MISMATCHES", "CompareBundleError", "compare_runs"]
