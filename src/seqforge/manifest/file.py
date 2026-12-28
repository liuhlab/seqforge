"""The manifest as a file: how it is written, what its format check rejects, and its one loader.

:func:`check_manifest` reads a file and says what is wrong with it: a shape that is not the format's,
a content that is not the one its own dataset hash records, parts that disagree with each other, and
the blockers of :func:`~seqforge.manifest.validate.validate_manifest`. It never raises over what the
file holds. :func:`load_manifest` is that check for a caller that needs the manifest and nothing else.

Nobody corrects a manifest by hand: it is content-addressed, and an edit leaves no trace of who
changed what. So each problem names the ``manifest fill`` that writes the value again.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Hashable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import ValidationError

from ..kb import list_spec_ids
from ..models.dataset import MANIFEST_FORMAT, DatasetManifest
from ..models.resolve import ValidationReport
from ..study.claims import field_path, format_problems, load, validation_problems
from .hash import dataset_content_hash
from .validate import validate_manifest

#: What to give ``manifest fill`` to correct a part of the file, by the start of the field's name.
#: It works out every other part from the FASTQ files, and no flag sets one.
_CORRECTS = {
    "experiment.organism": "--organism sets the organism",
    "experiment.accessions": "--accession or --records sets the accessions",
    "experiment.project": "--accession or --records sets the project",
    "experiment.samples": "--accession or --records sets the samples",
    "library.files": "give it each data file once",
    "library.chemistry.value": "--assert-chemistry settles a tie between two chemistries",
    "provenance.dataset_hash": "--organism, --accession or --records, and --assert-chemistry each "
    "correct a value",
}


class ManifestRefused(ValueError):
    """A manifest file that no command may use: ``said`` is what to print, and ``code`` the exit."""

    def __init__(self, said: dict[str, object] | str, code: int) -> None:
        super().__init__(said)
        self.said = said
        self.code = code


@dataclass(frozen=True)
class ManifestCheck:
    """What the check found in one file. ``manifest`` and ``report`` need the right shape."""

    file: Path
    problems: list[dict[str, str]]
    manifest: DatasetManifest | None = None
    report: ValidationReport | None = None

    @property
    def valid(self) -> bool:
        """Whether a command may use the file: nothing is wrong with it, and it has no blocker."""
        return self.report is not None and self.report.ok and not self.problems

    def answer(self) -> dict[str, object]:
        """The check's answer as ``manifest validate`` prints it."""
        said: dict[str, object] = {
            "file": str(self.file),
            "format": MANIFEST_FORMAT,
            "valid": self.valid,
            "problems": self.problems,
        }
        if self.report is not None:
            found = self.report.model_dump(mode="json")
            said |= {"blockers": found["blockers"], "warnings": found["warnings"]}
        return said


def manifest_text(manifest: DatasetManifest) -> str:
    """The manifest as its file holds it: the format's number first, then the parts by name.

    Each innermost list or mapping takes one line, or a few when it is long, so a data file mostly
    takes one line and not five.
    """
    parts = manifest.model_dump(mode="json", exclude={"format"})
    body = yaml.safe_dump(parts, sort_keys=True, default_flow_style=None, width=160)
    return f"format: {manifest.format}\n{body}"


def check_manifest(file: Path) -> ManifestCheck:
    """Check one manifest file. Raises :class:`ManifestRefused` only for one that cannot be read."""
    try:
        text = file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ManifestRefused(f"cannot read manifest {file}: {exc}", 2) from exc
    data, problems = load(text)
    if problems := problems or format_problems(data, MANIFEST_FORMAT):
        if isinstance(data, Mapping) and "format" not in data:
            problems = [{"field": "format", "reason": f"{problems[0]['reason']}: the file is old"}]
        return ManifestCheck(file, _with_the_way_out(problems))
    try:
        manifest = DatasetManifest.model_validate(data, strict=True)
    except ValidationError as exc:
        return ManifestCheck(file, _with_the_way_out(validation_problems(exc)))
    if fields := list(_field_problems(data, manifest.model_dump())):
        return ManifestCheck(file, _with_the_way_out(fields))
    return ManifestCheck(file, part_problems(manifest), manifest, validate_manifest(manifest))


def load_manifest(file: Path) -> DatasetManifest:
    """The manifest in ``file``, or :class:`ManifestRefused` when the check rejects it."""
    check = check_manifest(file)
    if check.manifest is None or not check.valid:
        raise ManifestRefused(check.answer(), 3)
    return check.manifest


def part_problems(manifest: DatasetManifest) -> list[dict[str, str]]:
    """Where a manifest of the right shape disagrees with its own hash, or one part with another."""
    found = [{"field": field, "reason": reason} for field, reason in _disagreements(manifest)]
    return _with_the_way_out(found)


def _with_the_way_out(problems: list[dict[str, str]]) -> list[dict[str, str]]:
    """The problems, each reason ending in the ``manifest fill`` that writes the value again."""

    def way_out(field: str) -> str:
        how = next((said for part, said in _CORRECTS.items() if field.startswith(part)), None)
        return "Run `seqforge manifest fill` again" + (f": {how}" if how else "")

    return [{**p, "reason": f"{p['reason']}. {way_out(p['field'])}."} for p in problems]


def _field_problems(
    given: object, known: object, path: tuple[int | str, ...] = ()
) -> Iterator[dict[str, str]]:
    """Each field that only the file has, or only the model's own dump of it.

    The models drop a field they do not name, which would hide a misspelled one, and they fill in a
    field that is missing when it has a default. They say nothing of either.
    """
    if isinstance(given, Mapping) and isinstance(known, Mapping):
        for name, value in given.items():
            if name in known:
                yield from _field_problems(value, known[name], (*path, name))
            else:
                yield {"field": field_path((*path, name)), "reason": "not a field of the format"}
        for name in known:
            if name not in given:
                yield {"field": field_path((*path, name)), "reason": "missing"}
    elif isinstance(given, list) and isinstance(known, list):
        for at, (value, kept) in enumerate(zip(given, known, strict=True)):
            yield from _field_problems(value, kept, (*path, at))


def _disagreements(manifest: DatasetManifest) -> Iterator[tuple[str, str]]:
    library, samples, provenance = (
        manifest.library,
        manifest.experiment.samples,
        manifest.provenance,
    )
    files, chemistry = library.files, library.chemistry
    if provenance.dataset_hash != dataset_content_hash(manifest):
        yield (
            "provenance.dataset_hash",
            "not the hash of library and experiment: they changed after `manifest fill` wrote them",
        )
    if not files:
        yield "library.files", "no data file"
    if not samples:
        yield "experiment.samples", "no sample"
    yield from _repeated("library.files", "uri", (f.uri for f in files))
    yield from _repeated("library.files", "sha256", (f.sha256 for f in files))
    yield from _repeated("experiment.samples", "sample_id", (s.sample_id for s in samples))

    listed = Counter(uri for sample in samples for uri in sample.file_uris)
    for uri in dict.fromkeys(file.uri for file in files) if samples else ():
        if (times := listed[uri]) != 1:
            said = f"{uri!r} is listed {times} times" if times else f"no sample lists {uri!r}"
            yield "experiment.samples", f"{said}, and each data file belongs to exactly one sample"
    for at, sample in enumerate(samples):
        if not sample.file_uris:
            yield f"experiment.samples[{at}].file_uris", "a sample has at least one data file"

    names = {file.sha256: file.basename for file in files}
    for field, given in (
        ("provenance.estimated_reads", provenance.estimated_reads),
        ("library.chemistry.evidence", chemistry.evidence),
    ):
        listed_shas = dict.fromkeys(given)
        for sha, name in names.items():
            if sha not in listed_shas:
                yield field, f"nothing for the data file {name}"
        for sha in listed_shas:
            if sha not in names:
                yield field, f"{sha[:12]!r} is the sha256 of no data file"

    known = set(list_spec_ids())
    for at, tech in enumerate(chemistry.value):
        if tech not in known:
            yield f"library.chemistry.value[{at}]", f"{tech!r} is not in the knowledge base"
    # Not compared with the assay ids that the knowledge base has today: a new id there would reject
    # every manifest from before it.
    in_order = iter(chemistry.value)
    if not all(label.chemistry in in_order for label in library.assay):
        yield "library.assay", f"expected chemistries of {chemistry.value} only, in this order"
    for at, read in enumerate(library.read_layout.reads):
        if read.min_len > read.max_len:
            yield (
                f"library.read_layout.reads[{at}].min_len",
                f"{read.min_len} is above the max_len {read.max_len}",
            )


def _repeated(where: str, name: str, values: Iterable[Hashable]) -> Iterator[tuple[str, str]]:
    first: dict[Hashable, int] = {}
    for at, value in enumerate(values):
        if (seen := first.setdefault(value, at)) != at:
            yield f"{where}[{at}].{name}", f"the same {name} as {where}[{seen}]"


__all__ = [
    "ManifestCheck",
    "ManifestRefused",
    "check_manifest",
    "load_manifest",
    "manifest_text",
    "part_problems",
]
