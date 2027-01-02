"""Package bulk STAR ``ReadsPerGene.out.tab`` tables into one dataset-wide ``combined.h5ad``.

Bulk ``--quantMode GeneCounts`` emits one four-column table per sample: the four ``N_*`` read-fate
summary rows followed by every gene in STAR's index order across ``unstranded``, ``forward`` and
``reverse`` strand counts. Packaging stacks all samples in sorted sample order after verifying from
bytes that every sample carries all four summary rows and an identical gene identifier column.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np

from ..study.join import READING_HASH


class BulkH5adError(RuntimeError):
    """Bulk ``ReadsPerGene.out.tab`` tables cannot be packaged (missing summary row or gene mismatch)."""


#: STAR's four leading ``ReadsPerGene.out.tab`` summary rows paired with their ``obs`` column prefixes.
_SUMMARY_ROWS: tuple[tuple[str, str], ...] = (
    ("N_unmapped", "unmapped"),
    ("N_multimapping", "multimapping"),
    ("N_noFeature", "no_feature"),
    ("N_ambiguous", "ambiguous"),
)

_STRANDS: tuple[str, str, str] = ("unstranded", "forward", "reverse")

SUMMARY_OBS_COLUMNS: tuple[str, ...] = tuple(
    f"{prefix}_{strand}" for _, prefix in _SUMMARY_ROWS for strand in _STRANDS
)

_INT32_MIN = int(np.iinfo(np.int32).min)
_INT32_MAX = int(np.iinfo(np.int32).max)


def parse_samples(pairs: Sequence[str]) -> list[tuple[str, Path]]:
    """Parse ``sample_id=/path/to/ReadsPerGene.out.tab`` arguments, sorted by ``sample_id``."""
    if not pairs:
        raise ValueError("at least one `sample_id=path` pair is required")
    parsed: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for pair in pairs:
        sample, sep, path = pair.partition("=")
        if not sep or not sample or not path:
            raise ValueError(
                f"{pair!r} is not a `sample_id=path` pair; each ReadsPerGene.out.tab must arrive "
                f"with the sample id that names its h5ad row"
            )
        if sample in seen:
            raise ValueError(f"duplicate sample id {sample!r} in bulk-h5ad inputs")
        seen.add(sample)
        parsed.append((sample, Path(path)))
    return sorted(parsed, key=lambda item: item[0])


def _read_counts_table(
    sample: str, path: Path
) -> tuple[bytes, list[str], dict[str, int], np.ndarray]:
    """Read one ``ReadsPerGene.out.tab`` into ``(gene_axis_bytes, gene_ids, summary_obs, counts)``."""
    if not path.is_file():
        raise BulkH5adError(f"{sample}: {path} is missing")
    raw_lines = [ln for ln in path.read_bytes().splitlines() if ln]
    expected_headers = tuple(tag.encode("ascii") for tag, _ in _SUMMARY_ROWS)
    if len(raw_lines) <= len(_SUMMARY_ROWS):
        raise BulkH5adError(
            f"{sample}: {path} has {len(raw_lines)} row(s); expected the 4 N_* summary rows "
            f"plus at least one gene row"
        )

    parsed_rows: list[tuple[bytes, int, int, int]] = []
    for idx, raw in enumerate(raw_lines, start=1):
        parts = raw.split(b"\t")
        if len(parts) != 4:
            raise BulkH5adError(
                f"{sample}: {path}:{idx} has {len(parts)} tab-separated column(s), expected 4"
            )
        try:
            c_unstranded = int(parts[1])
            c_forward = int(parts[2])
            c_reverse = int(parts[3])
        except ValueError as exc:
            raise BulkH5adError(
                f"{sample}: {path}:{idx} carries a non-integer count in {raw!r}"
            ) from exc
        parsed_rows.append((parts[0], c_unstranded, c_forward, c_reverse))

    actual_headers = tuple(row[0] for row in parsed_rows[: len(_SUMMARY_ROWS)])
    if actual_headers != expected_headers:
        missing = [
            tag
            for tag, raw_tag in zip((t for t, _ in _SUMMARY_ROWS), expected_headers, strict=True)
            if raw_tag not in {r[0] for r in parsed_rows}
        ]
        if missing:
            raise BulkH5adError(f"{sample}: {path} is missing STAR summary row(s) {missing}")
        raise BulkH5adError(
            f"{sample}: {path} must open with {[t for t, _ in _SUMMARY_ROWS]} in STAR order, "
            f"found {[h.decode('utf-8', errors='replace') for h in actual_headers]}"
        )

    summary_set = set(expected_headers)
    summary: dict[str, int] = {}
    for (_, prefix), (_, u_val, f_val, r_val) in zip(
        _SUMMARY_ROWS, parsed_rows[: len(_SUMMARY_ROWS)], strict=True
    ):
        summary[f"{prefix}_unstranded"] = u_val
        summary[f"{prefix}_forward"] = f_val
        summary[f"{prefix}_reverse"] = r_val

    gene_rows = parsed_rows[len(_SUMMARY_ROWS) :]
    gene_bytes_list: list[bytes] = []
    gene_ids: list[str] = []
    seen_genes: set[bytes] = set()
    matrix = np.empty((len(gene_rows), 3), dtype=np.int64)
    for g_idx, (raw_id, u_val, f_val, r_val) in enumerate(gene_rows):
        if raw_id in summary_set:
            raise BulkH5adError(
                f"{sample}: {path} repeats summary row {raw_id.decode('ascii')} inside the gene body"
            )
        if raw_id in seen_genes:
            raise BulkH5adError(
                f"{sample}: {path} contains duplicate gene identifier "
                f"{raw_id.decode('utf-8', errors='replace')!r}"
            )
        seen_genes.add(raw_id)
        try:
            gene_id = raw_id.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise BulkH5adError(
                f"{sample}: {path} has non-UTF-8 gene identifier {raw_id!r}"
            ) from exc
        gene_bytes_list.append(raw_id)
        gene_ids.append(gene_id)
        matrix[g_idx, 0] = u_val
        matrix[g_idx, 1] = f_val
        matrix[g_idx, 2] = r_val

    return b"\0".join(gene_bytes_list), gene_ids, summary, matrix


def _narrow_integer_matrix(matrix: np.ndarray) -> np.ndarray:
    """Store counts as ``int32``, widening to ``int64`` only when an entry exceeds ``int32`` bounds."""
    if matrix.size == 0 or (int(matrix.max()) <= _INT32_MAX and int(matrix.min()) >= _INT32_MIN):
        return matrix.astype(np.int32)
    return matrix.astype(np.int64, copy=False)


def write_bulk_h5ad(
    samples: Sequence[tuple[str, Path]],
    out: Path,
    *,
    labels: Mapping[str, Sequence[str | None]] | None = None,
    reading_hash: str | None = None,
) -> Path:
    """Write ``combined.h5ad`` from per-sample ``ReadsPerGene.out.tab`` tables and optional labels."""
    import anndata as ad

    if not samples:
        raise BulkH5adError("no samples given to write_bulk_h5ad")

    ordered = sorted(samples, key=lambda item: item[0])
    sample_ids = [sid for sid, _ in ordered]

    ref_sample, _ = ordered[0]
    ref_axis_bytes: bytes | None = None
    gene_ids: list[str] = []
    summaries: list[dict[str, int]] = []
    per_sample_counts: list[np.ndarray] = []

    for sample_id, table_path in ordered:
        axis_bytes, sample_genes, sample_summary, counts = _read_counts_table(sample_id, table_path)
        if ref_axis_bytes is None:
            ref_axis_bytes = axis_bytes
            gene_ids = sample_genes
        elif axis_bytes != ref_axis_bytes:
            raise BulkH5adError(
                f"gene identifiers in {sample_id} ({table_path}) do not match {ref_sample}; "
                f"refusing to stack misaligned bulk gene tables"
            )
        summaries.append(sample_summary)
        per_sample_counts.append(counts)

    # Shape: (n_samples, n_genes, 3) across (unstranded, forward, reverse).
    stacked = np.stack(per_sample_counts, axis=0)
    unstranded = _narrow_integer_matrix(stacked[:, :, 0])
    forward = _narrow_integer_matrix(stacked[:, :, 1])
    reverse = _narrow_integer_matrix(stacked[:, :, 2])

    adata = ad.AnnData(X=unstranded)
    adata.obs_names = sample_ids
    adata.var_names = gene_ids
    adata.layers["forward"] = forward
    adata.layers["reverse"] = reverse

    for col in SUMMARY_OBS_COLUMNS:
        adata.obs[col] = np.array([row[col] for row in summaries], dtype=np.int64)

    adata.uns["primary_strand"] = "unstranded"
    if reading_hash is not None:
        for col, values in (labels or {}).items():
            if len(values) != len(sample_ids):
                raise BulkH5adError(
                    f"label column {col!r} has {len(values)} row(s) for {len(sample_ids)} sample(s)"
                )
            adata.obs[col] = list(values)
            adata.obs[col] = adata.obs[col].astype("category")
        adata.uns[READING_HASH] = reading_hash

    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(f".{out.name}.partial")
    try:
        adata.write_h5ad(partial)
        partial.replace(out)
    finally:
        partial.unlink(missing_ok=True)
    return out


__all__ = [
    "SUMMARY_OBS_COLUMNS",
    "BulkH5adError",
    "parse_samples",
    "write_bulk_h5ad",
]
