"""HTML fragments — small typed helpers plus one function per tab.

Hand-rolled rather than templated: one self-contained page does not earn a templating dependency, and
keeping the fragments as functions means the types flow (an :class:`AssayReport` in, a string out) and
mypy checks the projection is used the way it was built. Every dynamic value goes through :func:`esc`;
the only structured untrusted inputs (a project title, a forbidden reason, a metadata value) are escaped
at the point they enter the string.

The audience is a wet-lab reader, so the surface is de-jargoned: the Overview leads with the project's
own words, the Flow narrates in plain language, and Samples is a metadata table with provenance on
hover. The technical artifacts (the recipe, the Snakefile, the config) live on the Pipeline tab,
embedded so the page stays self-contained. A later LLM-written summary would be one more function here.
"""

from __future__ import annotations

import base64
from html import escape
from math import ceil, log10

from ..workflows.metrics import (
    SEVERITY_PHRASE,
    Alert,
    Level,
    Metric,
    MetricGroup,
    PipelineStats,
    SampleStats,
    Severity,
)
from .flow import FlowStep, flow_steps
from .model import (
    SAMPLE_ROWS_CAP,
    TEXT_CAP,
    ArtifactEmbed,
    AssayReport,
    BoundsRecord,
    DecisionField,
    DesignGroup,
    MatrixCellView,
    MatrixView,
    PassageView,
    PipelineStage,
    PlanView,
    ProjectReport,
    ReadView,
    SampleView,
    StudyCell,
    StudyFactor,
    StudyReport,
    TopicTable,
)

#: Role/region ids the read layout uses → plain words a wet-lab reader recognises. A read is described
#: by what it *contains* (a cell barcode, a molecule tag, the cDNA), which is always known from the
#: manifest — unlike a FASTQ's byte size, which is meaningless when the manifest came from head-slices.
_ROLE_NAME: dict[str, str] = {
    "cb": "cell barcode",
    "cell_barcode": "cell barcode",
    "barcode": "cell barcode",
    "umi": "UMI (molecule tag)",
    "cdna": "cDNA (gene reads)",
    "cdna_read": "cDNA (gene reads)",
    "gdna": "genomic DNA (open-chromatin reads)",
    "index": "sample index",
}

#: Results goes LAST, after Pipeline. Two reasons, both about not moving what a reader already knows:
#: the tabs read as the compiler's own order in time (what the data is → how we read it → what we will
#: run → what came out), and appending leaves every existing tab at the index a returning reader's
#: cursor already learned. Inserting Results earlier — where its importance might argue it belongs —
#: would shift Evidence and Pipeline sideways on every page, including the pages that have no results.
_TABS: list[tuple[str, str]] = [
    ("overview", "Overview"),
    ("flow", "Flow"),
    ("samples", "Samples"),
    ("evidence", "Evidence"),
    ("pipeline", "Pipeline"),
    ("results", "Results"),
]

#: The four provenance bases in the **who decided** voice, for a *recipe* field, where that is the
#: question ``basis`` answers: the "Processing choices" table's third column is headed *who decided*.
#:
#: Each entry is the recipe ladder's own actor: a policy default is us, a flag or an instruction
#: document is you, reference prose is the paper. ``observed`` has no writer on a recipe today and is
#: still here, because a map that is total over the ``Basis`` literal cannot render a raw token — and
#: an exhaustiveness test derives the members from that literal, so a fifth basis goes red here rather
#: than shipping ``user confirmed`` onto a page.
_WHO_PHRASE: dict[str, str] = {
    "observed": "the files themselves",
    "asserted": "the records / paper",
    "inferred": "our default",
    "user_confirmed": "you specified",
}

# ---- helpers ------------------------------------------------------------------------------------


def esc(value: object) -> str:
    """Escape one value for HTML text or an attribute — and render a missing one as **nothing**.

    The display model is optional-heavy (a project's centre, an element's ``onlist_ref``, a sample's
    note), so ``None`` reaches here routinely. ``str(None)`` puts the five-letter English word
    ``None`` on the page, which a reader cannot tell apart from a value that was genuinely recorded —
    the one failure this page must never have. Guarding at every call site was the alternative and is
    the same fix written thirty times, each of which can be forgotten once. The eval report's sibling
    escaper (``evals/report.py``) has always mapped ``None`` to empty; this is that, here.

    Only ``None`` is blanked. ``0`` and ``False`` are answers, and a falsey test would erase them.
    """
    return escape("" if value is None else str(value), quote=True)


def _human_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


def _panel(title: str, body: str, *, sub: str = "") -> str:
    """The one box every tab composes into: a title, an optional lead sentence, and a body.

    A ``<section>`` and not a ``<div>``, because six panes of unlabelled ``div``s is what a screen
    reader currently gets and the heading is right there to name each one. The panel carries the
    page's only shadow (``.sf-panel``); everything nested inside it is flat and separated by a
    hairline, since a second shadow inside a box that already has one reads as a bug.

    Every panel is the same box. There used to be a ``cls`` hook for a caller that wanted a narrower
    one, and its last user went with the Evidence tab's redesign: a panel narrower than the panel
    above it is the loudest way a page reads as two products. The measure that outlived it is
    ``.sf-panel-sub``'s own ``max-width: 82ch``, stated in ``ch``, on the prose, by the component that
    owns the prose — never as a pixel cap on a column that holds a grid.
    """
    sub_html = f'<p class="sf-panel-sub">{esc(sub)}</p>' if sub else ""
    return f'<section class="sf-panel"><h2 class="sf-panel-h">{esc(title)}</h2>{sub_html}{body}</section>'


#: The page sizes a table of samples offers, smallest first — and the first one is the default, so
#: there is one number here and not two. Twenty-five dense rows is about a screen and a half at the
#: viewport this page is written for; a plate of ninety-six is five thousand pixels of scroll, which
#: is the length that made the reader who wants sample 40 travel past thirty-nine.
#:
#: **Why a threshold over the sample count is admissible here** when ``_STRIP_MAX_SAMPLES`` was not,
#: which is the same question :data:`_FOLD_MIN_COLUMNS` answers for its own: paging is a **view**,
#: never a truncation. Every row still ships in the HTML, the script hides the ones that are not on
#: the current page, and ``All`` puts the table back the way it was. The threshold that had to go
#: chose between two *different renderings* of the same data depending on how much of a pipeline had
#: finished, so the same page reread an hour later said something else; a bar that appears once there
#: is more than a screenful under it is a control over rows the reader can already see. That is also
#: why the Results table may use it while its row count still moves: the rows it pages are the rows
#: it has, and none of them is ever dropped.
_SAMPLE_PAGE_SIZES = (25, 50, 100)


def _sample_pager(
    body_id: str,
    n_samples: int,
    *,
    sizes: tuple[int, ...] = _SAMPLE_PAGE_SIZES,
    unit: str = "samples",
) -> str:
    """The bar under a table of samples: which rows are showing, how many at a time, and prev/next.

    Both grids that hold one row per sample use it — Samples and Results — off the one ``data-smp``
    marker that says where a sample starts, so paging a second table cost the script nothing. The
    Study tab's sample tables page by their cap alone, ``sizes``, and count their rows as ``unit``,
    because a row there can hold several samples.

    Rendered **hidden**, and ``report.js`` is what unhides it. A control that pages a table is a lie
    without the script that pages it, so a page opened with JS off shows every row and no bar — which
    is the page exactly as it was before paging existed. Nothing here is a fallback; it is the same
    contract ``.tab``/``.pane`` already have with that file.

    No new component: the two steppers are the header's own ``.sf-icon-btn`` and the size picker its
    ``.sf-select``, so the table's chrome is drawn in the vocabulary the page's chrome already uses.
    The script finds every part by ``data-*`` and never by a class, so restyling the bar cannot
    silently unhook it.
    """
    if n_samples <= sizes[0]:
        return ""
    options = "".join(f'<option value="{n}">{n}</option>' for n in sizes if n < n_samples)
    return (
        '<nav class="mt-3 flex flex-wrap items-center gap-3 text-sm text-dim" hidden '
        f'data-pager="{esc(body_id)}" data-pager-unit="{esc(unit)}" '
        'aria-label="Sample table pages">'
        # `role="status"` and not `aria-live` alone: a reader who cannot see the table change still
        # hears which rows are now under them.
        '<span role="status" data-pager-status></span>'
        '<span class="flex-1"></span>'
        '<label class="flex items-center gap-2">Rows'
        f'<select class="sf-select" data-pager-size>{options}'
        f'<option value="0">All {n_samples}</option></select></label>'
        '<span class="flex items-center gap-2" data-pager-nav>'
        '<button type="button" class="sf-icon-btn disabled:cursor-default disabled:opacity-40" '
        'data-pager-step="-1" '
        'aria-label="Previous page of samples">‹</button>'
        '<span class="tabular-nums" data-pager-at></span>'
        '<button type="button" class="sf-icon-btn disabled:cursor-default disabled:opacity-40" '
        'data-pager-step="1" '
        'aria-label="Next page of samples">›</button>'
        "</span></nav>"
    )


# ---- overview -----------------------------------------------------------------------------------


def _assay_kind(assay: AssayReport) -> str:
    """A plain phrase for what kind of experiment this is, without exposing 'modality'."""
    modality = assay.chemistry.modality.lower()
    if assay.onlists:
        return "single-cell RNA-seq" if modality == "rna" else f"single-cell {modality.upper()}"
    if modality == "rna":
        return "bulk RNA-seq"
    return f"{modality.upper()}-seq"


def overview_pane(assay: AssayReport) -> str:
    chem = assay.chemistry
    project = assay.project
    title = (project.title if project and project.title else None) or assay.label
    project_acc = project.accession if project and project.accession else ""
    center = project.center if project and project.center else ""
    organism_name = assay.organism_name
    organism = organism_name or (
        f"taxid {assay.organism_taxid}" if assay.organism_taxid else "organism not declared"
    )
    org_html = f"<em>{esc(organism)}</em>" if organism_name else esc(organism)

    # chemistry, spelled human-first with the code as a quiet chip. The kit's name is the page's
    # second-biggest fact, so it is given weight and a hairline — never a hue: the colour law reserves
    # colour for exceptions, and the winning kit is the norm. With no ontology store to name the
    # assay, its ontology id stands in the name's place.
    chem_name = chem.assay_labels[0].name if chem.assay_labels and chem.assay_labels[0].name else ""
    chem_id = chem.value[0] if chem.value else ""
    chem_line = ""
    if chem_id:
        if chem_name:
            name_html = (
                f'<span class="rounded border border-line px-2 py-0.5 text-sm font-bold">'
                f"{esc(chem_name)}</span>"
            )
        elif chem.assay_labels:
            name_html = (
                f'<code class="font-mono text-xs text-dim">{esc(chem.assay_labels[0].curie)}</code>'
            )
        else:
            name_html = ""
        more = (
            f'<span class="text-xs text-faint">+{len(chem.value) - 1} equivalent</span>'
            if len(chem.value) > 1
            else ""
        )
        chem_line = (
            '<div class="mt-3 flex flex-wrap items-center gap-2">'
            f'{name_html}<code class="font-mono text-xs text-dim">{esc(chem_id)}</code>{more}</div>'
        )

    eyebrow = " · ".join(x for x in (project_acc, center) if x)
    hero = (
        '<div class="flex flex-wrap items-start gap-6">'
        '<div class="min-w-0 flex-1 basis-80">'
        + (f'<div class="sf-sub-h mb-2">{esc(eyebrow)}</div>' if eyebrow else "")
        + f'<h1 class="mt-0 mb-2 text-2xl font-bold tracking-tight">{esc(title)}</h1>'
        + f'<p class="m-0 text-dim">{org_html} · {esc(_assay_kind(assay))}</p>'
        + chem_line
        + "</div>"
        + _verdict_card(assay)
        + "</div>"
    )

    # abstract — first-class, shown by default (only when a record actually carried one). Capped at
    # 70ch because a 1080px-wide paragraph is not a paragraph anyone finishes.
    if project and project.abstract:
        abstract = (
            '<div class="mt-6 border-t border-line pt-6"><div class="sf-sub-h mb-2">'
            "About the archive project</div>"
            '<p class="m-0 max-w-[70ch] border-l-2 border-line pl-4">'
            f"{esc(project.abstract)}</p></div>"
        )
    else:
        abstract = ""

    tiles = (
        '<dl class="mt-6 mb-0 grid grid-cols-2 gap-3 border-t border-line pt-6 '
        'sm:grid-cols-3 lg:grid-cols-5">'
        + _tile("Samples", str(assay.n_samples))
        + _tile("FASTQ files", str(assay.n_files))
        + _tile("Kit", esc(chem_name or chem_id or "—"), numeric=False)
        + _tile("Organism", org_html, numeric=False)
        + _confidence_tile(chem.confidence)
        + "</dl>"
    )

    return _panel("Overview", hero + abstract + tiles)


def _verdict_card(assay: AssayReport) -> str:
    """The compile verdict, restated in the header pill's own badge — and never in the run state's.

    Deliberately the *same* component as the header's (``sf-verdict``/``sf-v-{kind}``): this and the
    pill answer one question — did the compiler produce a Snakefile — so they are one badge shown
    twice, and a reader who learns the shape up top reads it again here for free. What must never
    look like either is the Results tab's pipeline-run state (``.lvl-state``): a left-ruled,
    tinted banner answering "did that Snakefile *finish*", which disagrees with this exactly when it
    matters. Two facts, two forms — the word in the badge, not a glyph, is the non-colour channel.
    """
    c = assay.conclusion
    return (
        '<div class="w-full shrink-0 rounded-lg border border-line p-4 sm:w-72">'
        f'<span class="sf-verdict sf-v-{esc(c.kind)}">'
        '<span class="size-2 rounded-full bg-current"></span>'
        f"{esc(c.headline)}</span>"
        f'<p class="mt-3 mb-0 text-sm text-dim">{esc(c.detail)}</p></div>'
    )


def _tile(key: str, value_html: str, *, numeric: bool = True) -> str:
    """One headline figure. ``value_html`` is pre-escaped — ``Organism`` carries an ``<em>``."""
    size = "text-2xl tabular-nums" if numeric else "text-lg"
    return (
        f'<div class="rounded-lg border border-line p-3"><dt class="sf-sub-h">{esc(key)}</dt>'
        f'<dd class="mt-2 mb-0 ms-0 {size} font-bold tracking-tight">{value_html}</dd></div>'
    )


def _confidence_tile(conf: float | None) -> str:
    """How strongly the bytes point at the winning kit: a single-ink bar and the number beside it.

    The bar is drawn in the text ink, not in the accent and not in a verdict hue. 0.94 is not a pass
    and 0.61 is not a failure — the Evidence tab is where that judgement lives — so a green bar here
    would be the page asserting a verdict it has not made.
    """
    if conf is None:
        value = '<dd class="mt-2 mb-0 ms-0 text-lg font-bold text-faint">n/a</dd>'
    else:
        pct = round(max(0.0, min(1.0, conf)) * 100)
        value = (
            '<dd class="mt-2 mb-0 ms-0 flex items-center gap-2 text-2xl font-bold '
            'tracking-tight tabular-nums">'
            '<span class="inline-block h-1.5 w-12 shrink-0 overflow-hidden rounded-full bg-line">'
            f'<span class="block h-full rounded-full bg-dim" style="width:{pct}%"></span></span>'
            f"{conf:.2f}</dd>"
        )
    return (
        '<div class="rounded-lg border border-line p-3"><dt class="sf-sub-h">Confidence '
        '<span class="cursor-help text-faint" title="How strongly the files’ own bytes point to '
        'this kit — 1.00 means certain.">ⓘ</span></dt>'
        f"{value}</div>"
    )


# ---- flow ---------------------------------------------------------------------------------------


def flow_pane(assay: AssayReport) -> str:
    """The narrative, as cards that reflow — a grid whose column count follows the viewport.

    Reflowing is the whole reason this tab is HTML and not a diagram: a scaled SVG cannot, and its
    text shrank to nothing on a wide dataset (``render.py``, ``VENDOR.md``). So the layout is a plain
    CSS grid and the ordinal badge carries the sequence. The absolutely-positioned arrow that used to
    sit in the gutter is gone: it was already wrong on every wrapped row, and pointing at a card that
    is somewhere else is worse than not pointing.

    There is no legend any more. It named four saturated fills that no longer exist, and what is left
    needs none — a card is tinted only when it is asking for a human, and it says so in words.
    """
    cards = "".join(_flow_card(s, i) for i, s in enumerate(flow_steps(assay)))
    return _panel(
        "How seqforge read this dataset",
        f'<ol class="m-0 grid list-none gap-4 p-0 sm:grid-cols-2 lg:grid-cols-3">{cards}</ol>',
        sub="Read the steps in order: the guess we started from, what your files actually contain, and "
        "how it ends. Every step is decided from the sequence itself, not from what the paper claimed.",
    )


def _flow_card(step: FlowStep, index: int) -> str:
    """One step.

    ``flow-{kind}`` is computed from :data:`~seqforge.report.flow.StepKind`, so all five members are
    declared components — and only two of them paint anything.

    ``desc`` joins on a **space**, not on ``<br>``. Its lines are sentence fragments written to read
    as one sentence ("…and measure read" + "lengths and which short barcodes repeat"); the break was
    there to steer a fixed-width strip's wrapping, and inside a card that reflows it is a hard break
    landing wherever the author happened to split the string.
    """
    desc = " ".join(esc(d) for d in step.desc if d)
    note = f'<p class="mt-2 mb-0 text-xs text-dim italic">{esc(step.note)}</p>' if step.note else ""
    return (
        f'<li class="flow-{esc(step.kind)}">'
        '<div class="mb-2 flex items-start gap-2">'
        '<span class="inline-grid size-5 shrink-0 place-items-center rounded-full border '
        f'border-line text-xs font-bold text-dim" aria-hidden="true">{index + 1}</span>'
        f'<span class="text-sm leading-5 font-bold">{esc(step.title)}</span></div>'
        f'<p class="m-0 text-sm">{desc}</p>{note}</li>'
    )


# ---- samples ------------------------------------------------------------------------------------


def samples_pane(assay: AssayReport, index: int) -> str:
    if not assay.samples:
        return _panel("Samples", '<p class="sf-empty">no samples resolved for this assay.</p>')

    read_map = {r.read_id: _read_structure(r) for r in assay.reads}
    file_read = {f.basename: f.read_id for f in assay.files if f.read_id}

    header = (
        '<thead><tr><th scope="col" class="sf-col-sticky">Sample</th>'
        '<th scope="col" class="text-right">Files</th></tr></thead>'
    )
    rows = "".join(
        _sample_rows(s, read_map, file_read, index, i) for i, s in enumerate(assay.samples)
    )
    body_id = f"samples-{index}"
    table = (
        '<div class="sf-scroll-x"><table class="w-auto min-w-full text-sm">'
        f'{header}<tbody id="{esc(body_id)}">{rows}</tbody></table></div>'
    )
    return _panel(
        "Samples",
        table + _sample_pager(body_id, assay.n_samples),
        sub=f"{assay.n_samples} sample(s). Open a row (▸) for its files and their read structure.",
    )


def _sample_rows(
    sample: SampleView,
    read_map: dict[str, str],
    file_read: dict[str, str],
    assay_index: int,
    row_index: int,
) -> str:
    detail_id = f"detail-{assay_index}-{row_index}"

    show_acc = sample.accession and sample.accession != sample.sample_id
    acc = (
        f'<span class="ml-2 font-mono text-xs text-dim">{esc(sample.accession)}</span>'
        if show_acc
        else ""
    )
    # The whole first cell is the toggle — a big, easy click target — not just the little caret.
    # `whitespace-nowrap` because this cell is three tokens of one identifier — caret, id, accession —
    # and a row header wraps by default: without it the caret took a line of its own above the id it
    # belongs to. Neither sticky column on this page carries a sentence any more (see
    # `_counting_notes`), so wrapping there has nothing left to be right about.
    sample_cell = (
        f'<th scope="row" class="sf-col-sticky smp-toggle whitespace-nowrap" '
        f'data-target="{esc(detail_id)}" '
        'role="button" tabindex="0" aria-expanded="false" aria-label="Show this sample\'s files">'
        '<span class="smp-caret" aria-hidden="true">▸</span>'
        f'<span class="smp-sid">{esc(sample.sample_id)}</span>{acc}</th>'
    )

    # `data-smp` marks where a sample STARTS, which is all the pager needs to know: it takes the
    # marked row plus every row after it up to the next mark, so a sample that one day renders three
    # rows pages as one thing without the pager learning a second number.
    summary = (
        f'<tr data-smp>{sample_cell}<td class="text-right tabular-nums">{sample.n_files}</td></tr>'
    )

    detail = (
        f'<tr id="{esc(detail_id)}" hidden><td colspan="2">'
        f"{_sample_detail(sample, read_map, file_read)}</td></tr>"
    )
    return summary + detail


def _role_human(role: str, region_type: str) -> str:
    for key in (role.lower(), (region_type or "").lower()):
        if key in _ROLE_NAME:
            return _ROLE_NAME[key]
    return role


def _read_structure(read: ReadView) -> str:
    """A plain description of what one sequencing read holds — cell barcode, UMI, cDNA — with lengths.

    This is what belongs in the sample drawer instead of a byte count: it is always known (it is the
    manifest's read layout) and it is the thing a biologist actually wants to confirm about a FASTQ.
    """
    if not read.elements:
        return "sequence reads"
    parts: list[str] = []
    for el in read.elements:
        name = _role_human(el.role, el.region_type)
        parts.append(f"{name} {el.length} bp" if el.length else name)
    return " · ".join(parts)


def _sample_detail(sample: SampleView, read_map: dict[str, str], file_read: dict[str, str]) -> str:
    # Just the files + their read structure.
    head = '<h4 class="sf-sub-h mb-2">FASTQ files &amp; read structure</h4>'
    if not sample.file_names:
        return f'<div class="border-l-2 border-line py-1 pl-4">{head}<p class="sf-empty">none listed</p></div>'
    items = ""
    for name in sample.file_names:
        role_id = file_read.get(name)
        struct = read_map.get(role_id, "") if role_id else ""
        desc = (
            f'<span class="text-xs text-dim">{esc(role_id)} · {esc(struct)}</span>'
            if role_id and struct
            else ""
        )
        items += (
            '<li class="flex flex-wrap items-baseline gap-3 py-0.5">'
            f'<code class="break-words">{esc(name)}</code>{desc}</li>'
        )
    return (
        '<div class="border-l-2 border-line py-1 pl-4">'
        f'{head}<ul class="m-0 list-none p-0 text-sm">{items}</ul></div>'
    )


# ---- evidence -----------------------------------------------------------------------------------


def evidence_pane(assay: AssayReport) -> str:
    chem = assay.chemistry
    chem_name = chem.assay_labels[0].name if chem.assay_labels and chem.assay_labels[0].name else ""
    winner_label = chem_name or (chem.value[0] if chem.value else "—")
    conf = f"{chem.confidence:.2f}" if chem.confidence is not None else "no single number"
    confirmed = "confirmed against the kit's published barcode list · " if assay.onlists else ""
    # Outline and a hairline, no fill. This is the page's good news, and good news gets no tint: a
    # page whose "it worked" is as loud as its "it did not" has stopped using colour to say anything.
    verdict_strip = (
        '<p class="mt-0 mb-5 flex flex-wrap items-baseline gap-x-3 gap-y-1 rounded-lg '
        'border border-line px-4 py-3 text-sm">'
        f'<span class="font-bold">✓ {esc(winner_label)}</span>'
        f'<span class="text-dim">{esc(confirmed)}{esc(conf)} confidence</span></p>'
    )

    if assay.matrices or assay.ruled_out:
        # One full grid for the winner; every other member of the family — including a
        # processing-equivalent co-winner (v3 vs v3.1, identical scores) — collapses to a score bar,
        # so the reader sees one grid, not two identical ones.
        winners = [m for m in assay.matrices if m.is_winner]
        non_winners = [m for m in assay.matrices if not m.is_winner]
        primary = winners[0] if winners else (assay.matrices[0] if assay.matrices else None)
        winner_score = primary.score if primary and primary.score is not None else None
        winner_card = _matrix_card(primary) if primary else ""
        sib_models = [(m, True) for m in winners[1:]] + [(m, False) for m in non_winners]
        siblings = "".join(_sibling(m, winner_score, equivalent=eq) for m, eq in sib_models)
        focus = ""
        if winner_card or siblings:
            focus = (
                '<section class="mb-6"><h3 class="sf-sub-h mb-3">The winning kit — and its close '
                f"variants</h3>{winner_card}{siblings}</section>"
            )
        body = verdict_strip + focus + _ruled_out(assay)
    else:
        body = (
            verdict_strip
            + '<p class="sf-notice">The scored side-by-side comparison was <b>not persisted</b> for '
            "this workspace (an older cache, or a resumed run). The winning kit above still holds — "
            "it is recorded in the manifest.</p>"
        )

    # No width cap on the body: this pane is as wide as every other panel on the page. The 768px
    # column it used to sit in was meant as a reading measure and was never doing that job — the only
    # paragraph on this tab is the lead sentence below, which `.sf-panel-sub` already holds to 82ch,
    # narrower than the cap was and outside it. What the cap actually narrowed was a bordered verdict
    # strip, a role x file grid that starts scrolling as soon as it is denied width, and the score
    # bars a reader compares by LENGTH — and it left ~300px of gutter that reads as a layout bug
    # rather than as anyone's decision.
    return _panel(
        "How the chemistry was decided",
        body,
        sub="Every kit whose read layout could plausibly fit was scored against your actual reads. "
        "One family fit; the rest were ruled out by the sequence itself.",
    )


def _matrix_card(m: MatrixView) -> str:
    """The winner's grid: a hairline card, a caption, and the scores. No border colour, no shadow.

    "Winner" is said in the section heading, in the caption and by the ✓ in the strip above; saying it
    a fourth time in green would spend the verdict palette on a fact that is not a verdict.
    """
    win = (
        '<span class="rounded-full border border-line px-2 py-0.5 text-xs font-bold '
        'tracking-[0.07em] text-dim uppercase">winner</span>'
        if m.is_winner
        else ""
    )
    score = (
        f'<span class="ml-auto tabular-nums text-dim">score {m.score:.2f}</span>'
        if m.score is not None
        else ""
    )
    caption = (
        '<figcaption class="flex flex-wrap items-center gap-2 border-b border-line px-3 py-2 '
        f'text-sm"><span class="font-mono font-semibold">{esc(m.tech)}</span>{win}{score}'
        "</figcaption>"
    )
    return f'<figure class="sf-card m-0 mb-3 overflow-hidden">{caption}{_matrix_table(m)}</figure>'


def _sibling(m: MatrixView, winner_score: float | None, *, equivalent: bool = False) -> str:
    pct = round(max(0.0, min(1.0, m.score)) * 100) if m.score is not None else 0
    score = (
        f'<span class="tabular-nums text-dim">{m.score:.2f}</span>' if m.score is not None else ""
    )
    why = (
        "processing-equivalent — identical result" if equivalent else _sibling_why(m, winner_score)
    )
    summary = (
        '<summary class="flex flex-wrap items-center gap-3 px-3 py-2 text-sm">'
        f'<span class="min-w-32 font-mono font-semibold">{esc(m.tech)}</span>'
        f'<span class="mx-bar" style="--mx-w:{pct}%"></span>{score}'
        f'<span class="text-xs text-faint">{esc(why)}</span></summary>'
    )
    return f'<details class="mx-sib">{summary}{_matrix_table(m)}</details>'


def _sibling_why(m: MatrixView, winner_score: float | None) -> str:
    has_forbidden = any(c.status == "forbidden" for r in m.roles for c in r.cells)
    if has_forbidden:
        return "some reads don't fit this variant's barcode list"
    if m.score is not None and winner_score is not None and abs(m.score - winner_score) < 1e-6:
        return "processing-equivalent — same result"
    if m.score is not None:
        return f"scored {m.score:.2f}, below the winner"
    return "a close variant"


def _matrix_table(m: MatrixView) -> str:
    """One technology's role × file grid, inside its own scroll region.

    The card is already a box, so the region loses its border and its radius rather than drawing a
    second one inside the first — the whole page separates with a hairline and nests nothing.
    """
    cols = "".join(f'<th scope="col">{esc(label)}</th>' for label in m.file_labels)
    labels = list(m.file_labels)
    rows = ""
    for role in m.roles:
        # A row wider than `file_labels` is not a reason to drop a cell: the cell still renders, it
        # just cannot name its column.
        cells = "".join(
            _matrix_cell(cell, role.role, labels[i] if i < len(labels) else "")
            for i, cell in enumerate(role.cells)
        )
        rows += (
            '<tr><td class="font-semibold whitespace-nowrap text-dim">'
            f"{esc(role.role)}</td>{cells}</tr>"
        )
    return (
        '<div class="sf-scroll-x rounded-none border-0"><table class="text-sm">'
        f'<thead><tr><th scope="col">read role</th>{cols}</tr></thead>'
        f"<tbody>{rows}</tbody></table></div>"
    )


def _matrix_cell(cell: MatrixCellView, role: str, file_label: str) -> str:
    """One matrix cell, and every one of the three states it can be in says which it is.

    A forbidden cell used to render as an empty ``<td>`` whose ``✕`` was drawn by the stylesheet and
    whose reason was a native ``title=`` — so on a page with no stylesheet it was blank, and its
    reason could be neither selected nor copied. Worse, a cell that was *scored* but carried no number
    fell down the same branch and was labelled forbidden, which is a different claim: "this kit
    forbids that" and "nobody scored that" are not the same sentence. Three branches, three tagged
    statuses, and the reason rides the same pinnable popover the Samples grid uses.
    """
    if cell.status == "scored" and cell.value is not None:
        pct = round(max(0.0, min(1.0, cell.value)) * 100)
        # Single ink, alpha ramp — the same cyan the provenance marks use, because a matrix cell and
        # an `observed` mark are the same claim: the bytes support this. Written as an inline style
        # because a per-cell percentage cannot be a class the purge could ever see.
        bg = f"color-mix(in srgb, var(--mx-heat) {pct}%, transparent)"
        return f'<td class="mx-cell mx-scored" style="background:{bg}">{cell.value:.2f}</td>'
    if cell.status == "forbidden":
        reason = cell.reason or "this read cannot carry this role for this kit"
        return (
            '<td class="mx-cell mx-forbidden" role="button" tabindex="0" '
            f'data-key="{esc(role)}" data-value="{esc(file_label) or "ruled out"}" '
            f'data-basis="{esc(reason)}" data-source="" data-quote="">✕</td>'
        )
    reason = cell.reason or "no score was recorded for this read and this role"
    return (
        '<td class="mx-cell mx-absent" role="button" tabindex="0" '
        f'data-key="{esc(role)}" data-value="{esc(file_label) or "not scored"}" '
        f'data-basis="{esc(reason)}" data-source="" data-quote="">not scored</td>'
    )


def _ruled_out(assay: AssayReport) -> str:
    if not assay.ruled_out:
        return ""
    # The ✕ is text, not a hue. Ruling a kit out is this check working, and the paragraph below says
    # so — tinting it red would make the page's normal, healthy behaviour look like a wall of errors.
    items = "".join(
        '<li class="flex flex-wrap items-baseline gap-3 border-b border-line py-2 last:border-b-0">'
        f'<span class="text-faint" aria-hidden="true">✕</span>'
        f'<span class="font-semibold">{esc(r.tech)}</span>'
        f'<span class="text-dim">{esc(r.reason)}</span></li>'
        for r in assay.ruled_out
    )
    return (
        '<section class="mt-6 border-t border-line pt-5">'
        '<h3 class="sf-sub-h mb-3">Other kits considered — ruled out by the reads</h3>'
        f'<ul class="m-0 list-none p-0 text-sm">{items}</ul>'
        '<p class="mt-3 mb-0 text-xs text-faint italic">Scoring every kit that could plausibly fit '
        "and rejecting the wrong ones is the check doing its job — not noise.</p></section>"
    )


# ---- pipeline -----------------------------------------------------------------------------------


def pipeline_pane(assay: AssayReport) -> str:
    plan = assay.plan
    if plan is None:
        return _panel(
            "Pipeline",
            '<p class="sf-notice">No processing recipe '
            "has been composed for this assay yet — it resolved to a validated manifest but was not "
            "planned.</p>",
        )

    stages_panel = _stages_panel(assay)
    recipe_panel = _recipe_panel(plan)
    files_panel = _artifacts_panel(assay)
    return stages_panel + recipe_panel + files_panel


def _stages_panel(assay: AssayReport) -> str:
    """What will run, in order — as boxes that share the width rather than a strip with arrows.

    The arrows were `<div>`s *between* the boxes in a wrapping flex row, so on any width where the
    row wrapped one of them ended a line pointing at nothing. The ordinal carries the order instead,
    exactly as the Flow tab's cards do: one ornament vocabulary for "these happen in this sequence",
    used twice, rather than two. It also retires `_STAGE_ICON`, which drew `count` and `package` with
    the same glyph — two boxes claiming to be the same kind of step.
    """
    stages = assay.pipeline_stages
    if not stages:
        return ""
    first_sample = assay.samples[0].sample_id if assay.samples else "each sample"
    boxes = "".join(_stage_box(st, i) for i, st in enumerate(stages))
    # The deliverable depends on the modality: scATAC ends in a fragments file, not a count matrix.
    deliverable = (
        "a tabix-indexed fragments file (fragments.tsv.gz)"
        if assay.chemistry.modality.lower() == "atac"
        else "an .h5ad count matrix"
    )
    return _panel(
        "What the pipeline will run",
        f'<ol class="m-0 flex list-none flex-wrap gap-3 p-0">{boxes}</ol>',
        sub=f"The same stages run for every sample — shown here for {first_sample}. Running the "
        f"composed Snakefile below ends in {deliverable}.",
    )


def _stage_box(stage: PipelineStage, index: int) -> str:
    """One stage.

    ``flex-1 basis-48`` is why two stages fill the row and four quarter it, and why a narrow
    viewport stacks them instead of scrolling.
    """
    return (
        '<li class="flex-1 basis-48 rounded-lg border border-line p-4">'
        '<span class="inline-grid size-5 place-items-center rounded-full border border-line '
        f'text-xs font-bold text-dim" aria-hidden="true">{index + 1}</span>'
        f'<b class="mt-2 mb-1 block text-sm font-bold">{esc(stage.title)}</b>'
        f'<span class="block text-xs text-dim">{esc(stage.detail)}</span></li>'
    )


def _recipe_panel(plan: PlanView) -> str:
    """The recipe, one row per decision, with *who decided* as a plain phrase and nothing else.

    The phrase used to be preceded by a basis-coloured dot, and the two could disagree: :func:`_who`
    prefers the field's evidence token over its basis, so a field with ``basis="inferred"`` and a
    ``cli:`` token rendered "you specified" beside the grey dot that means inferred. A hue that
    restates a phrase adds nothing when it agrees and lies when it does not — and four provenance
    hues on a tab that otherwise carries none is exactly what the colour law calls noise. The dot
    stays where it earns its place: the Samples table, where the phrase is not shown.
    """
    rows = ""
    for f in plan.fields:
        rows += (
            f'<tr><td class="whitespace-nowrap text-dim">{esc(f.label)}</td>'
            f'<td class="font-semibold">{esc(f.value)}</td>'
            f'<td class="text-dim">{esc(_who(f))}</td></tr>'
        )
    table = (
        '<div class="sf-scroll-x"><table class="text-sm"><thead><tr><th>choice</th><th>value</th>'
        f"<th>who decided</th></tr></thead><tbody>{rows}</tbody></table></div>"
    )
    if plan.primary_feature:
        table += (
            '<p class="mt-3 mb-0 text-sm">Main count matrix: '
            f'<b class="font-bold">{esc(plan.primary_feature)}</b></p>'
        )
    res = ", ".join(f"{esc(k)} {esc(v)}" for k, v in plan.resources)
    if res:
        table += f'<p class="mt-2 mb-0 text-sm text-dim">Requested resources: {res}.</p>'
    return _panel(
        "Processing choices",
        table,
        sub="What to DO with this data — separate from what the data IS. Change any of these without "
        "touching the manifest.",
    )


def _who(field: DecisionField) -> str:
    """Who decided this recipe field: its evidence token when there is one, its basis otherwise.

    The token is the sharper answer — it distinguishes a policy rule from a flag from a quoted paper,
    which the basis alone cannot — so it wins; the basis is the fallback for a field carrying no
    evidence. That fallback was an inline three-entry dict missing ``user_confirmed``, which is the
    basis a recipe almost always carries, so the commonest answer in this column rendered as the raw
    token "user confirmed" beside "our default" and "you specified".
    """
    for ref in field.evidence:
        if ref.kind == "policy":
            return "our default"
        if ref.kind == "cli":
            return "you specified"
        if ref.kind == "assertion":
            return "from the paper / records"
        if ref.kind == "accession":
            return "from the records"
    return _WHO_PHRASE.get(field.basis, field.basis.replace("_", " "))


def _artifacts_panel(assay: AssayReport) -> str:
    if not assay.artifacts:
        return _panel(
            "Files",
            '<p class="sf-empty">no text artifacts found on disk for this assay.</p>',
        )
    blocks = "".join(_artifact_block(a) for a in assay.artifacts)
    return _panel(
        "Files",
        blocks,
        sub="Everything needed to run, embedded in this page — view inline or download. No other "
        "files required; this report is self-contained.",
    )


def _artifact_block(a: ArtifactEmbed) -> str:
    """One compiled artifact, carried *in* the page rather than linked out of it.

    The download is a ``data:`` URI of the artifact's own bytes: a relative ``href`` to
    ``pipeline/.../Snakefile`` breaks the moment the HTML is moved off the workspace, which is the
    whole point of a one-file report (``model.ArtifactEmbed``). The inline view scrolls inside its
    own box — capped, so a 2000-line Snakefile cannot turn this panel into the page.
    """
    n_lines = a.text.count("\n") + (1 if a.text and not a.text.endswith("\n") else 0)
    b64 = base64.b64encode(a.text.encode()).decode()
    href = f"data:{a.mime};base64,{b64}"
    head = (
        '<div class="flex flex-wrap items-center gap-3 border-b border-line px-3 py-2">'
        f'<code class="font-mono text-xs font-bold">{esc(a.name)}</code>'
        f'<span class="text-xs text-dim tabular-nums">{n_lines} lines · '
        f"{esc(_human_size(a.size_bytes))}</span>"
        '<a class="ms-auto rounded border border-line px-3 py-1 text-xs font-semibold text-accent" '
        f'download="{esc(a.name)}" href="{href}">⭳ Download</a></div>'
    )
    view = (
        '<details><summary class="px-3 py-2 text-sm text-accent">View</summary>'
        '<pre class="m-0 max-h-96 overflow-auto border-t border-line bg-sunk p-4 font-mono '
        f'text-xs">{esc(a.text)}</pre></details>'
    )
    return f'<div class="mb-3 rounded-lg border border-line last:mb-0">{head}{view}</div>'


# ---- results ------------------------------------------------------------------------------------

#: How the four :data:`~seqforge.workflows.metrics.Level` verdicts read in words, and the mark that
#: carries each one **without colour** — a tint is invisible to a colour-blind reader and gone in a
#: printout, so a graded cell is marked as well as tinted and the legend spells both out. ``ok`` and
#: ``none`` get no mark on purpose: marking the majority of cells is the same as marking none of them.
_LEVEL_PHRASE: dict[str, str] = {
    "ok": "within the expected range",
    "warn": "outside the expected range — worth a look",
    "bad": "far outside the expected range",
    "none": "no defensible threshold exists for this number — reported as-is",
}
_LEVEL_FLAG: dict[str, str] = {"warn": "!", "bad": "!!"}


def _level_mark(level: str) -> str:
    """The non-colour mark for a graded value, carrying its verdict as an accessible name."""
    flag = _LEVEL_FLAG.get(level)
    if not flag:
        return ""
    return (
        f'<span class="lvl-flag ml-1" role="img" '
        f'aria-label="{esc(_LEVEL_PHRASE[level])}">{flag}</span>'
    )


#: The band each :data:`~seqforge.workflows.metrics.MetricGroup` renders as, and — because insertion
#: order **is** display order — the order the bands appear in. That order is the pipeline's own order
#: in time: what went in, whether the barcodes worked, where the reads landed, what they were counted
#: into, how much of it was a repeat, what cell-calling produced. The same argument :data:`_TABS`
#: makes for tab order, one level down.
#:
#: Total over the literal, and an exhaustiveness test derived from ``get_args`` holds it there: a
#: seventh group otherwise reaches the page as a span of columns under no heading at all, which is
#: worse than no grouping. The labels are one wet-lab word each for the same reason this whole module
#: is de-jargoned — *Counts*, not *quantification*.
_GROUP_LABEL: dict[MetricGroup, str] = {
    "input": "Input",
    "barcode": "Barcodes",
    "alignment": "Alignment",
    "counts": "Counts",
    "duplication": "Duplication",
    "cells": "Cells",
}

#: Where a column with no metric behind it in any sample would land. Unreachable while
#: ``PipelineStats.columns`` is the union across ``samples`` its own docstring says it is — but a
#: fallback and not an assertion, because such a column is a column of gaps and a reader is still
#: entitled to see its header. Losing one band assignment beats dropping a column silently.
_ORPHAN_GROUP: MetricGroup = "input"

#: At or above this many metric columns the table folds to its headline set behind one control.
#: Sample id plus seven columns is a table a human reads; sample id plus sixteen is a spreadsheet. So
#: the fold engages where there is something to fold and nowhere else: ``map/starsolo`` (16 columns)
#: folds to 7 and ``map/star-umi`` (10) to 4, while ``map/star`` (5) and ``map/chromap`` (6) show
#: everything and render no disclosure at all — which is the fix for a bulk page whose two headline
#: metrics would otherwise have hidden its own read count behind a click.
#:
#: ``map/star-umi`` crossed this threshold when the plate's four read fates joined STAR's own per-cell
#: metrics on one row (#333). It is the case this number was chosen for rather than an exception to
#: it: a plate page is the one a reader scans 1440 rows of, and the counts that decide whether the
#: annotation was right belong in the headline set while STAR's finer statistics fold.
#:
#: **Why a threshold is admissible here when the sample-count threshold this replaces was not**, and
#: it is the whole reason this number is allowed to exist: ``columns`` is the *module's* declared
#: column set, a static property of which Workflow module ran — identical on the first sample and on
#: the ninety-sixth, and known before a single artifact lands. ``_STRIP_MAX_SAMPLES`` keyed off how
#: many samples were *found*, so one dataset changed layout depending on how much of its pipeline had
#: finished and the same page reread an hour later was a different page. A threshold over a run's
#: outcome is a bug; a threshold over a module's shape is a design.
_FOLD_MIN_COLUMNS = 8

#: How many knee panels reach the page. Two dozen is already past what anyone compares by eye, and
#: past it the cost is real rather than nominal: each panel is ~3.5 KB of polyline (200 points, capped
#: upstream by ``knee_points``), so a 96-well plate would spend 340 KB drawing curves nobody reads.
#: Truncation is stated on the page, never silent.
_KNEE_MAX_FIGURES = 24

#: The knee figure's drawing box in SVG user units. The page never sets a pixel width — the CSS grid
#: sizes each figure and the ``viewBox`` scales it — but the aspect and the label margins are fixed
#: here so every small multiple has identical geometry and the panels compare by eye.
_KNEE_W, _KNEE_H = 320.0, 190.0
#: The right margin is wide enough for HALF the last x tick label ("100K"), because that label is
#: centred on the last gridline and the browser clips an ``<svg>``'s overflow by default.
_KNEE_L, _KNEE_R, _KNEE_T, _KNEE_B = 42.0, 16.0, 10.0, 34.0


def results_pane(assay: AssayReport, index: int) -> str:
    """What the composed pipeline actually produced — or an honest note that it has not run.

    Every assay gets one of these even when there is nothing to show, so switching tabs in a
    multi-assay report never lands on a section that silently does not exist for assay 2.

    **The table leads, always.** Sample-by-metric was always a grid, and it used to sit one
    disclosure below a wall of per-sample tiles — so the view that answers the reader's first
    question ("how do my samples compare?") was the one view they had to ask for.

    The one thing that leads it is an **alert**, when there is one: it is a claim about the numbers
    in that table, so it sits directly under the run state and directly above the legend that says
    how those numbers grade. On a healthy run there is nothing there at all.
    """
    stats = assay.pipeline_stats
    if stats is None:
        return _panel(
            "Results",
            '<p class="sf-notice">This assay\'s '
            "pipeline has <b>not been run yet</b> — no per-sample QC artifact has been written for "
            "it. Submit the composed Snakefile from the Pipeline tab; this section fills itself in "
            "from what that pipeline writes, and nothing here is computed by "
            '<span class="font-mono">seqforge report</span> itself.</p>',
        )

    if not stats.samples:
        # Every artifact that landed was unreadable, so the state block's notes ARE the section, and
        # the caption may not invite a click on a number that does not exist.
        body = ""
        sub = (
            f"{stats.module} wrote a QC artifact for every sample below and none of them could be "
            "read. The pipeline ran; what it produced is unparseable."
        )
    else:
        body = _stats_table(stats, index)
        sub = (
            f"Read back from the finished pipeline's own QC artifacts by {stats.module} — one row "
            "per sample, one column per metric. Click a column header for what that metric measures "
            "and what a bad value would mean."
        )

    head = _pipeline_state(stats) + _alerts_block(assay.alerts)
    return _panel("Results", head + body, sub=sub) + _knee_panel(stats)


def _pipeline_state(stats: PipelineStats) -> str:
    """Did the *pipeline* finish — deliberately not the header's compile verdict, and never as it.

    The pill up top answers "did the compiler produce a Snakefile". This answers "did that Snakefile
    finish", and the two disagree exactly when it matters: a workspace stays ``compiled`` and green
    while three of twenty samples are still missing. One badge for both facts is how that goes unseen.

    **Two states and no third**, because a run that did not produce what was demanded is a failure
    and not a limbo a reader has to grade for themselves. What used to be an amber middle — some
    samples landed, some did not — is a failed run that says how far it got; the run's state and the
    account of what went wrong are one block, and the state leads it.

    A finished run is drawn in **no colour at all**, like an ``ok`` cell: the page tints what wants
    looking at, and "everything worked" does not. So the only tint this block can wear is the failed
    one, which is what makes it mean something when it is there.
    """
    if stats.state == "finished":
        level, icon, text = "ok", "✓", f"<b>Finished.</b> All {stats.n_found} sample(s) finished."
    else:
        why = []
        if not stats.samples:
            why.append(
                f"No readable result for any of the {stats.n_expected} contracted samples. "
                "The artifacts below were written and could not be parsed."
            )
        elif not stats.complete:
            why.append(
                f"{stats.n_found} of {stats.n_expected} samples finished. What landed is below; "
                "the rest were contracted by the composed config and have not been written."
            )
        if stats.missing_deliverables:
            # Named, and each name is what the pipeline's own `rule all` demanded — so a reader
            # re-runs the thing that is missing rather than the plate that already finished.
            named = ", ".join(
                f'<code class="font-mono">{esc(name)}</code>' for name in stats.missing_deliverables
            )
            why.append(f"Demanded and not produced: {named}.")
        level, icon, text = "bad", "✗", "<b>Failed.</b> " + " ".join(why)
    state = (
        f'<div class="lvl-{level} lvl-state mb-4 flex items-start gap-3 rounded-lg py-3 pr-4 pl-3 '
        f'text-sm"><span class="lvl-flag" aria-hidden="true">{icon}</span>'
        f"<span>{text}</span></div>"
    )
    # Only what could not be READ, and that is now true of `notes` itself rather than something this
    # function filters for. A sample that WAS parsed carries its caption on the sample, and it prints
    # under the table with the samples it holds for (:func:`_counting_notes`); printing it here too
    # would be one fact twice — once attributed and once not, with the weaker of the two sitting where
    # a reader looks for failures.
    if not stats.notes:
        return state
    notes = "".join(f"<li>{esc(n)}</li>" for n in stats.notes)
    return f'{state}<ul class="mt-0 mb-4 list-disc pl-5 text-xs text-dim">{notes}</ul>'


# ---- the cross-check's alerts -------------------------------------------------------------------

#: Which verdict a severity wears, and the whole reason this PR adds **no hue, no token and no
#: component**. An alert exists only because something looks wrong, so it is an exception by
#: construction — the verdict palette is not being borrowed for a second meaning here, it is being
#: used for its own, and ``lvl-state`` already draws exactly this shape for the run-state block.
#:
#: Total over :data:`~seqforge.workflows.metrics.Severity`, and an exhaustiveness test derived from
#: ``get_args`` holds it there: a third severity would otherwise render an untinted, unmarked box
#: whose only difference from the two real ones is that nobody can see it.
_SEVERITY_LEVEL: dict[Severity, Level] = {"likely": "bad", "possible": "warn"}

#: How many firing samples an alert spells out before it summarises the rest. The count is already
#: stated in words above the list ("14 of 96"), so what the list adds is the *shape of the numbers* —
#: enough rows to judge the claim rather than trust it. Ninety-six of them would be a wall, and a
#: wall inside a box whose job is to be read first is the fastest way to stop being read.
_ALERT_MAX_SAMPLES = 6


def _alerts_block(alerts: list[Alert]) -> str:
    """Every alert this assay's cross-checks raised, directly under the pipeline's own state.

    Here, on Results, and nowhere else: an alert is a claim about the numbers in the table below it,
    and a reader has to be able to check the claim against the evidence without navigating away. It
    is above the table rather than beside a cell because the claim is about a *decision*, and the
    decision is not in any one column.

    **A healthy run renders nothing at all** — not an empty block, not "no alerts". Seeing one has to
    mean something, and a section that is present on every page is a section the eye stops reading.
    """
    if not alerts:
        return ""
    return (
        '<div class="mb-4"><h3 class="sf-sub-h mb-2">What looks wrong — and which decision it '
        f"points at</h3>{''.join(_alert_card(a) for a in alerts)}</div>"
    )


def _alert_card(alert: Alert) -> str:
    """One alert: the claim, who it fired on with their numbers, the decisions, and what to change.

    The severity mark (``!``/``!!``) carries the same grade as the tint, for the reason every graded
    cell on this tab carries one: a hue is invisible to a colour-blind reader and gone in a greyscale
    printout, and this box is the one thing on the page that must never be missed.

    The **stable id is on the page**, quietly, in the last line. A reader who wants to suppress or
    track one across runs needs to be able to read it off — it is the identifier the JSON payload
    carries, and a page that showed only the sentence would leave them grepping for prose.
    """
    level = _SEVERITY_LEVEL[alert.severity]
    scope = (
        f"every sample that finished ({alert.n_samples} of {alert.n_samples})"
        if alert.scope == "systematic"
        else f"{len(alert.samples)} of {alert.n_samples} samples that finished"
    )
    # `strict=True` because the pairing is guaranteed upstream: `Alert` refuses to exist with the two
    # lists out of step, so there is nothing here to be lenient about. `strict=False` would have this
    # renderer silently absorb a defect the model already makes unconstructable.
    shown = list(zip(alert.samples, alert.measured, strict=True))[:_ALERT_MAX_SAMPLES]
    measured = "".join(
        f'<li><span class="font-mono">{esc(sample)}</span> — {esc(text)}</li>'
        for sample, text in shown
    )
    if len(alert.samples) > len(shown):
        measured += f"<li>and {len(alert.samples) - len(shown)} more, measured the same way</li>"

    # Dropped entirely when nothing resolved, rather than rendered as a heading over an empty list:
    # a field name with no value beside it reads as a value of nothing.
    points = "".join(
        f"<li>{esc(ref.label)} — currently <b>{esc(ref.value)}</b>"
        + (f"; the alternative is <b>{esc(ref.change_to)}</b>" if ref.change_to else "")
        + "</li>"
        for ref in alert.implicates
    )
    implicates = (
        '<div class="sf-sub-h mt-3 mb-1">Points at</div>'
        f'<ul class="mt-0 mb-0 list-disc pl-5 text-xs">{points}</ul>'
        if points
        else ""
    )
    return (
        f'<div class="lvl-{level} lvl-state mb-3 flex items-start gap-3 rounded-lg py-3 pr-4 pl-3 '
        f'text-sm last:mb-0"><span class="lvl-flag" role="img" '
        f'aria-label="{esc(SEVERITY_PHRASE[alert.severity])}">{esc(_LEVEL_FLAG[level])}</span><div>'
        f'<div class="flex flex-wrap items-baseline gap-2"><b>{esc(alert.title)}</b>'
        f'<span class="text-xs text-dim">{esc(SEVERITY_PHRASE[alert.severity])} · {esc(scope)}'
        "</span></div>"
        f'<ul class="mt-1 mb-0 list-disc pl-5 text-xs text-dim">{measured}</ul>'
        f'{implicates}<div class="mt-2 text-xs">{esc(alert.remedy)}</div>'
        f'<div class="mt-1 font-mono text-xs text-faint">{esc(alert.id)}</div></div></div>'
    )


#: The level legend, once per table. It is what makes the per-cell mark and the tint mean something,
#: and it is the reason neither has to be repeated as prose in every cell.
_LEVEL_LEGEND = (
    '<div class="mb-3 flex flex-wrap items-center gap-x-5 gap-y-2 text-xs text-dim">'
    "How each number reads against its own thresholds:"
    + "".join(
        f'<span class="lvl-{key} inline-flex items-center gap-2">'
        f'<span class="lvl-chip">{_LEVEL_FLAG.get(key, "")}</span>'
        f"{escape(phrase.split(' — ')[0])}</span>"
        # Over the map, not over a hand-listed tuple: a fifth verdict would otherwise be graded by an
        # adapter, tinted by the stylesheet and silently absent from the key that says what the tint
        # means. Insertion order IS the display order, which is why the map is written worst-last.
        for key, phrase in _LEVEL_PHRASE.items()
    )
    + "</div>"
)

#: One column of the metrics table, as the header and the body both need it: ``(key, label, headline,
#: hint)``. ``PipelineStats.columns`` carries only the first two, because it is a union across
#: samples; the rest are properties of the metric and are byte-identical the whole way down.
_Column = tuple[str, str, bool, str]


def _column_metrics(stats: PipelineStats) -> dict[str, Metric]:
    """The first :class:`Metric` seen under each column key — one pass, first-seen wins.

    A column's group, headline flag and hint describe the *metric*, so they are identical in every
    row and there is exactly one answer to look up. Collected once here rather than re-scanned per
    header, which was columns × samples × metrics: quadratic work on a plate for a constant.
    """
    found: dict[str, Metric] = {}
    for sample in stats.samples:
        for metric in sample.metrics:
            found.setdefault(metric.key, metric)
    return found


def _banded_columns(stats: PipelineStats) -> list[tuple[MetricGroup, list[_Column]]]:
    """``stats.columns`` regrouped into the bands the header row draws, in :data:`_GROUP_LABEL` order.

    Two stable orders composed: the groups in the order the pipeline reaches them in time, and inside
    each band the adapter's own declared column order, untouched. Reordering for display is a
    presentation decision and it is taken here — the model still hands over exactly what the adapter
    declared.

    A band with no columns on this module is not rendered at all. That is the point rather than an
    optimisation: an scATAC page must have no heading reading *Cells* over metrics that were never
    about cells, and a bulk page none reading *Barcodes*.
    """
    grouped: dict[MetricGroup, list[_Column]] = {group: [] for group in _GROUP_LABEL}
    exemplar = _column_metrics(stats)
    for key, label in stats.columns:
        metric = exemplar.get(key)
        group = metric.group if metric is not None else _ORPHAN_GROUP
        headline = metric is not None and metric.headline
        grouped[group].append((key, label, headline, metric.hint if metric is not None else ""))
    return [(group, columns) for group, columns in grouped.items() if columns]


def _stats_table(stats: PipelineStats, index: int) -> str:
    """Rows are samples, columns are ``columns`` grouped into bands, verdict is on the cell.

    The column set is a union across samples, so the lookup is by key and a sample that never reported
    one leaves that cell blank. Never a zero: a zero here is a number a reader would act on, and the
    tool did not write it.

    One row is one sample, which is exactly what ``data-smp`` means on the Samples grid — so marking
    the rows and naming the body is the whole of paging here, and :func:`_sample_pager` and the script
    are shared verbatim rather than reimplemented. ``index`` is what keeps the body's id unique: two
    assays each carrying a ``results-0`` would bind one assay's bar to the other assay's rows, and the
    only symptom would be a page that pages the table nobody is looking at.

    **The sort key rides on the row, not on the cell**: one ``data-sort`` holding this row's
    :attr:`~seqforge.workflows.metrics.Metric.value` floats in the order the cells are emitted,
    comma-separated, trimmed by :func:`_sort_key` to what the cells beside them can show, with an
    empty slot where the sample has a gap. Per cell it would be the same number twice in each of a
    plate's thirty thousand cells, on a ``<td>`` that is deliberately lean — measured at +418–657 KB
    on the aging plate against +254 KB here. Read back off the rendered text it would be wrong rather
    than merely fat: ``fmt_count`` writes 207 852 331 as ``207.9M``, and the precision a sort needs is
    gone by the time a number reaches a cell. The fold only *hides* columns, so a slot's position is
    the same folded and unfolded and the header's ``data-sort-col`` can be a plain index into it.

    **Group structure is rule and label, never a second hue.** The bands are a header row of
    ``colspan`` cells separated by a hairline; the group also rides on ``data-group`` so the page
    carries it verbatim, as an attribute rather than as a ``grp-{group}`` class. A computed class
    that styles nothing would be six empty rules whose only job is to satisfy the class-coverage
    guard, and a standing invitation to tint one later — at which point a coloured cell would mean
    "this is a barcode metric" instead of "this number is wrong".

    **The fold is one control for the whole table, not one per band** (:data:`_FOLD_MIN_COLUMNS`),
    and it is a checkbox and its label rather than a ``<details>`` or a script: ``<details>`` cannot
    wrap a subset of a row's ``<td>``s, two tables would duplicate every headline column, and a script
    would leave the hidden columns behind a control that a page opened with JS off cannot work —
    where the pager under the table is free to simply not appear. The header's band cells are emitted
    twice when the table folds — once at the headline ``colspan`` and once at the full one — because a
    ``colspan`` is a count and a band cannot span columns that are not being shown.
    """
    bands = _banded_columns(stats)
    # The bands flattened back out, once: this is the order the header cells, the body cells and every
    # row's sort payload are all emitted in, and reading it from one list is what makes "slot 12 of
    # `data-sort` is the column `data-sort-col="12"` heads" true by construction rather than by care.
    flat = [column for _group, columns in bands for column in columns]
    n_columns = len(flat)
    n_headline = sum(1 for _key, _label, headline, _hint in flat if headline)
    folds = n_columns >= _FOLD_MIN_COLUMNS and 0 < n_headline < n_columns

    band_row, first_folded = "", True
    for band, (group, columns) in enumerate(bands):
        rule = "" if band == 0 else " border-l border-line"
        heads = sum(1 for column in columns if column[2])
        if folds and heads:
            band_row += _band_cell(
                group, heads, "grp-folded" + ("" if first_folded else " border-l border-line")
            )
            first_folded = False
        band_row += _band_cell(group, len(columns), ("grp-extra" if folds else "") + rule)

    head_row = "".join(
        _metric_head(label, hint, slot=slot, extra=folds and not headline)
        for slot, (_key, label, headline, hint) in enumerate(flat)
    )
    rows = ""
    for sample in stats.samples:
        by_key = {m.key: m for m in sample.metrics}
        found = [(by_key.get(key), headline) for key, _label, headline, _hint in flat]
        cells = "".join(
            _metric_cell(metric, extra=folds and not headline) for metric, headline in found
        )
        # Nothing but the sticky column, and nothing in the sticky column but the identifier. The
        # seven undo-utilities that used to sit here — left, ink, 14px, normal case, normal tracking,
        # wrapping — were all arguing with a `.sf-scroll-x th` that meant to style column heads; that
        # rule now says `thead`. The per-sample note that used to ride beside the id is
        # `_counting_notes`, under the table.
        keys = ",".join(_sort_key(metric) for metric, _headline in found)
        rows += (
            f'<tr data-smp data-sort="{esc(keys)}">'
            f'<th scope="row" class="sf-col-sticky">{esc(sample.sample_id)}</th>{cells}</tr>'
        )

    body_id = f"results-{index}"
    table = (
        '<div class="sf-scroll-x"><table class="w-full text-sm tabular-nums">'
        '<thead><tr><th scope="col" rowspan="2" class="sf-col-sticky align-bottom" '
        f'aria-sort="none">Sample{_sort_caret("sample name", _SORT_BY_ID)}</th>'
        f"{band_row}</tr><tr>{head_row}</tr></thead>"
        f'<tbody id="{esc(body_id)}">{rows}</tbody></table></div>'
    )
    pager = _sample_pager(body_id, len(stats.samples))
    if not folds:
        return _LEVEL_LEGEND + table + pager + _counting_notes(stats)
    control = (
        '<label class="grp-btn mt-3 inline-flex cursor-pointer items-center gap-2 text-sm '
        'font-semibold text-accent"><input type="checkbox" class="grp-fold sr-only">'
        f'<span class="grp-folded"><span aria-hidden="true">▸ </span>Show all {n_columns} '
        f'metrics</span><span class="grp-extra"><span aria-hidden="true">▾ </span>Show the '
        f"{n_headline} headline metrics</span></label>"
    )
    # The bar goes directly under the table it pages, inside the fold's scope: the `:has()` selector
    # is on the scope div and every fold target is inside the table, so nothing in the bar can be
    # caught by it and the order within the scope is free.
    return (
        f'{_LEVEL_LEGEND}<div class="grp-scope">{table}{pager}{control}</div>'
        f"{_counting_notes(stats)}"
    )


def _counting_notes(stats: PipelineStats) -> str:
    """What the numbers above were read off — under the table, grouped by the samples that share it.

    This used to ride inside the sticky ``<th>``, beside the sample id, which is where it did its
    damage: a note the length of a sentence wrapped to three lines, took the identifier column down to
    about 115px and inflated every row it touched, tinted verdict cells included. A ``min-width``
    floor was tried and **reverted on measurement** — past 7rem the table is forced to scroll sideways
    and the verdict cell is the first thing cut, so the floor bought a cosmetic fix with a functional
    one. The identifier column carries the identifier; this carries the rest.

    **Still per note, and still never one footnote for the table**: two samples can be counted off
    different features, and a single line would silently claim they were counted the same way. So it
    is one line per DISTINCT note, naming the samples that hold it — the attribution is the half worth
    keeping, the wrapping is the half that was not. Lines run in first-seen order, which is the order
    the table's own rows introduce them. A note every sample shares says so in words instead of
    reading the whole plate back, and that is also the one case where "counted the same way" is a
    claim the data actually supports.

    Below the table where the legend is above it, because the two are read at different moments: a
    legend says how a tint grades and is wanted before the numbers, this is wanted after one of them
    surprises you. Each sample id appears at most once across the whole block, so it grows with the
    number of ways the run was counted and never with the plate.
    """
    groups: dict[str, list[str]] = {}
    for sample in stats.samples:
        if sample.note:
            groups.setdefault(sample.note, []).append(sample.sample_id)
    if not groups:
        return ""

    n_samples = len(stats.samples)
    items = ""
    for note, ids in groups.items():
        # "all N samples" only where N is more than one: on a run with a single well, "all 1 samples"
        # is a sentence about a plate, and the id it declines to print is one word long.
        #
        # N counts the samples that PARSED, not the ones the config contracted, because those are the
        # rows this block sits under and a caption can only speak for an artifact somebody read. On a
        # partial run that makes "all" narrower than the banner above it ("50 of 96 finished"), so it
        # says *shown* out loud rather than leaving a reader to decide which of the two numbers "all"
        # ranges over.
        every = n_samples > 1 and len(ids) == n_samples
        shown = "" if stats.complete else " shown"
        who = f"all {n_samples} samples{shown}" if every else ", ".join(ids)
        items += (
            f'<li class="mt-1"><span class="italic">{esc(note)}</span> — '
            f'<span class="font-mono">{esc(who)}</span></li>'
        )
    return (
        '<div class="mt-3 text-xs text-faint">'
        '<h3 class="sf-sub-h mb-1">Where these numbers came from</h3>'
        f'<ul class="m-0 list-none p-0">{items}</ul></div>'
    )


def _band_cell(group: MetricGroup, span: int, cls: str) -> str:
    """One group's header band: a label over its own columns, and never a fill."""
    return (
        f'<th scope="colgroup" colspan="{span}" data-group="{esc(group)}" '
        f'class="text-center {cls}">{esc(_GROUP_LABEL[group])}</th>'
    )


#: The one ``data-sort-col`` that is not an index into a row's payload. The sticky column holds an
#: identifier and not a number, so its key is the row's own name and its comparator is the digit-aware
#: one — ``day3`` before ``day9`` before ``day11``, which is the order the plate was pipetted in and
#: the one a plain string sort destroys.
_SORT_BY_ID = "id"


def _sort_caret(label: str, slot: str) -> str:
    """The handle that sorts a column: a button **beside** the header's label, never the label itself.

    Clicking a ``.metric-head`` already pins that metric's hint, and one gesture cannot mean two
    things — a reader asking what "Reads in genes" measures would have reordered the plate under
    themselves. So the control is its own element, and a real ``<button>`` rather than a span wearing
    a role, because Enter and Space are then the browser's job and not this page's.

    ``role="button"`` still never reaches the ``<th>``, for the reason :func:`_metric_head` gives: a
    column header that announces itself as a button has stopped being a column header. The sort state
    rides on the ``<th>`` as ``aria-sort``, which is the attribute a screen reader already reads
    there, so the state is announced where it belongs and is not stored a second time.

    Ships **hidden**, like the pager bar and for the same reason: a caret that cannot sort is a lie,
    and a page opened with JS off is the page as it was before sorting existed. ``report.js`` unhides
    it and owns all three glyphs; the name it keeps is the same in every state, because which way the
    column is pointing is what ``aria-sort`` says.
    """
    return (
        f'<button type="button" class="sf-sort" hidden data-sort-col="{esc(slot)}" '
        f'aria-label="Sort by {esc(label)}">⇅</button>'
    )


def _sort_key(metric: Metric | None) -> str:
    """One slot of a row's sort payload: the metric's value, trimmed, or **nothing** for a gap.

    The payload only has to order rows a reader can tell apart, so it carries the precision the
    **cell** can show and not the precision the float happens to have. ``fmt_pct`` renders one
    decimal place and ``fmt_ratio`` one, so a rate that arrives as ``0.33091441877461514`` — nineteen
    characters beside a cell reading ``33.1%`` — goes out at six significant digits, as ``0.330914``.
    That is orders of magnitude finer than any tie a reader could ever see, and at the aging plate's
    shape — 784 rows by 40 columns — it takes a little under half the payload off the page, ~220 KB.

    **An integral value keeps every digit** and loses only its decimal point, because ``fmt_int``
    writes an exact count in full: two wells reading ``10,366,082`` and ``10,366,083`` are told apart
    in the cell, and a sort that tied them would contradict what the reader is looking at. Which is
    also why the trim is not a uniform ``%g``: ``f"{10366082.0:.6g}"`` is ``1.03661e+07``, *longer*
    than the exact integer and lossy on precisely the numbers that have to stay exact.

    The cell beside it could stand in for neither — ``display`` is what a human reads, and by then
    207 852 331 says ``207.9M``. An empty slot means the sample never reported this metric, which is
    neither a large number nor a small one, and the script sends it to the end whichever way the
    column is sorted.
    """
    if metric is None:
        return ""
    value = metric.value
    if not value.is_integer():
        value = float(f"{value:.6g}")
    return f"{value:.0f}" if value.is_integer() else repr(value)


def _metric_head(label: str, hint: str, *, slot: int, extra: bool) -> str:
    """A column header that reaches its metric's ``hint`` through the samples table's own popover.

    Not a native ``title=``: a hint is a whole sentence of domain knowledge ("a near-zero valid-barcode
    rate means the wrong kit was identified") that a reader wants to select, copy and paste into an
    email — which a transient tooltip can be neither, and which never appears at all on touch. Sharing
    the popover costs one selector in ``report.js`` and gives both tables one behaviour.

    The hint hangs off the header and not the cell because it describes the **metric**: it is
    byte-identical down the whole column, so storing it per cell is a lie about where the information
    lives — the same sentence claiming to be a fact about each of ninety-six samples, none of which
    it mentions. It is stored once because there is one of it.

    ``role="button"`` sits on a span *inside* the ``<th>``, never on the ``<th>``: a column header that
    announces itself as a button has stopped being a column header, and screen-reader table navigation
    is the thing a wide metrics table needs most.

    Every column sorts, including the few an adapter declares with no hint at all — those render a
    bare label and would otherwise be the one column in the band a reader could not reorder, for a
    reason ("nobody wrote a sentence about it") that has nothing to do with sorting. So the caret is
    emitted on both branches and the label's span on only one of them.
    """
    cls = "align-bottom text-right" + (" grp-extra" if extra else "")
    caret = _sort_caret(label, str(slot))
    if not hint:
        return f'<th scope="col" class="{cls}" aria-sort="none">{esc(label)}{caret}</th>'
    return (
        f'<th scope="col" class="{cls}" aria-sort="none">'
        f'<span class="metric-head" role="button" tabindex="0" '
        f'data-key="{esc(label)}" data-value="" data-basis="{esc(hint)}" '
        f'data-source="" data-quote="">{esc(label)}</span>{caret}</th>'
    )


def _metric_cell(metric: Metric | None, *, extra: bool) -> str:
    """One graded number: the value, tinted **only** when its verdict is an exception, and marked.

    ``ok`` and ``none`` get no tint whatever — not a pale green, nothing — so that the few cells that
    do carry one are the ones the eye lands on, and so that a metric which is fine is indistinguishable
    from one nobody could set a defensible bar for. Colour is never the whole signal: the ``!``/``!!``
    mark carries the same verdict for a colour-blind reader, a greyscale printout and a bad projector.

    Deliberately lean — no ``data-*``, no handler. What a reader needs *per cell* is the number and
    whether it is off; what the metric MEANS is one click away on the column header, where it is
    stored once instead of once per sample. A missing metric is a gap and never a zero.
    """
    fold = " grp-extra" if extra else ""
    if metric is None:
        return f'<td class="text-right whitespace-nowrap text-faint{fold}">—</td>'
    return (
        f'<td class="lvl-{esc(metric.level)} lvl-cell text-right whitespace-nowrap{fold}">'
        f"{esc(metric.display)}{_level_mark(metric.level)}</td>"
    )


def _knee_panel(stats: PipelineStats) -> str:
    """Barcode-rank curves as **small multiples over one shared axis range**, not an overlay.

    An overlay needs one distinguishable colour per sample plus a legend, and past about six series a
    legend stops being a key and becomes a lookup table — the reader is matching hues instead of
    reading curves. Small multiples tile instead, and the thing that makes them comparable is that
    every panel is drawn on the same log domain, computed once across the whole pipeline here.
    """
    kneed = [s for s in stats.samples if s.knee]
    if not kneed:
        return ""
    shown = kneed[:_KNEE_MAX_FIGURES]
    # ceil() to the enclosing decade so the gridlines land on the panel edge, and max(1.0, …) so a
    # degenerate one-barcode vector cannot divide by zero.
    x_max = max(1.0, ceil(log10(max(r for s in shown for r, _v in s.knee))))
    y_max = max(1.0, ceil(log10(max((v for s in shown for _r, v in s.knee if v >= 1), default=1))))
    figures = "".join(_knee_figure(s, x_max, y_max) for s in shown)
    if not figures:
        return ""
    trunc = (
        f" Showing {len(shown)} of {len(kneed)} samples — two dozen panels is already past what "
        "anyone compares by eye, and each one is drawn inline into this page."
        if len(shown) < len(kneed)
        else ""
    )
    return _panel(
        "Barcode rank ('knee') plot",
        f'<div class="grid gap-4 grid-cols-[repeat(auto-fill,minmax(240px,1fr))]">{figures}</div>',
        sub="Every barcode ranked by how many molecules it captured, on log axes. A real cell "
        "population shows a plateau and then a cliff — the cliff is where cells stop and empty "
        f"droplets start. All panels share one axis range, so they compare directly.{trunc}",
    )


def _knee_figure(sample: SampleStats, x_max: float, y_max: float) -> str:
    """One sample's curve as hand-built inline SVG — no plotting library, so no network request.

    Single-ink on purpose (see :func:`_knee_panel`), and the ink is the accent, which on this page
    means *chrome* and never a verdict — a curve drawn in the warn or the critical hue would be the
    one thing on the tab claiming a judgement nobody made.

    Geometry rides in **presentation attributes** and colour in utility classes: a literal
    ``stroke-width`` on the element is what a browser needs before any stylesheet loads, and it is the
    lowest-priority styling there is, so it can never fight a rule. ``<title>`` rather than
    ``aria-labelledby``: an id would have to be unique across every figure on the page, and a
    generated id is one more thing that has to stay deterministic across two renders for the
    byte-identity test to hold.
    """
    points = [(r, v) for r, v in sample.knee if r >= 1 and v >= 1]
    if not points:
        return ""
    plot_w = _KNEE_W - _KNEE_L - _KNEE_R
    plot_h = _KNEE_H - _KNEE_T - _KNEE_B
    base = _KNEE_T + plot_h

    def px(rank: int) -> float:
        return _KNEE_L + (log10(rank) / x_max) * plot_w

    def py(value: int) -> float:
        return base - (log10(value) / y_max) * plot_h

    grid, ticks = "", ""
    for e in range(int(x_max) + 1):
        x = px(10**e)
        grid += (
            f'<line class="stroke-line" stroke-width="0.5" x1="{x:.1f}" y1="{_KNEE_T:.1f}" '
            f'x2="{x:.1f}" y2="{base:.1f}"/>'
        )
        ticks += (
            f'<text class="fill-faint font-sans" font-size="9" x="{x:.1f}" y="{base + 12:.1f}" '
            f'text-anchor="middle">{_decade(e)}</text>'
        )
    for e in range(int(y_max) + 1):
        y = py(10**e)
        grid += (
            f'<line class="stroke-line" stroke-width="0.5" x1="{_KNEE_L:.1f}" y1="{y:.1f}" '
            f'x2="{_KNEE_L + plot_w:.1f}" y2="{y:.1f}"/>'
        )
        ticks += (
            f'<text class="fill-faint font-sans" font-size="9" x="{_KNEE_L - 5:.1f}" '
            f'y="{y + 3:.1f}" text-anchor="end">{_decade(e)}</text>'
        )
    poly = " ".join(f"{px(r):.1f},{py(v):.1f}" for r, v in points)
    mid_y = _KNEE_T + plot_h / 2
    axis = (
        f'<line class="stroke-faint" stroke-width="1" x1="{_KNEE_L:.1f}" y1="{_KNEE_T:.1f}" '
        f'x2="{_KNEE_L:.1f}" y2="{base:.1f}"/>'
        f'<line class="stroke-faint" stroke-width="1" x1="{_KNEE_L:.1f}" y1="{base:.1f}" '
        f'x2="{_KNEE_L + plot_w:.1f}" y2="{base:.1f}"/>'
    )
    return (
        f'<figure class="sf-card m-0 p-2"><svg class="block h-auto w-full" '
        f'viewBox="0 0 {_KNEE_W:.0f} {_KNEE_H:.0f}" role="img" preserveAspectRatio="xMidYMid meet">'
        f"<title>{esc(sample.sample_id)}: barcodes ranked by molecule count, log-log</title>"
        f"<g>{grid}</g>"
        f'<polyline class="fill-none stroke-accent" stroke-width="1.8" stroke-linejoin="round" '
        f'points="{poly}"/>'
        f"{axis}{ticks}"
        f'<text class="fill-dim font-sans" font-size="9" x="{_KNEE_L + plot_w / 2:.1f}" '
        f'y="{_KNEE_H - 4:.1f}" text-anchor="middle">barcodes, ranked</text>'
        f'<text class="fill-dim font-sans" font-size="9" x="11" y="{mid_y:.1f}" '
        f'text-anchor="middle" transform="rotate(-90 11 {mid_y:.1f})">molecules</text>'
        f'</svg><figcaption class="pt-2 text-center text-xs break-words">'
        f"{esc(sample.sample_id)}</figcaption></figure>"
    )


def _decade(exponent: int) -> str:
    """``10**exponent`` as a tick label a human reads: 1, 10, 100, 1K, 10K, 1M."""
    if exponent >= 6:
        return f"{10 ** (exponent - 6)}M"
    if exponent >= 3:
        return f"{10 ** (exponent - 3)}K"
    return str(10**exponent)


# ---- the Study tab ------------------------------------------------------------------------------

#: The bounds graph's drawing box, in SVG user units, which are pixels here: the graph is drawn at
#: its own size and scrolls in its own region on a narrow viewport, because a scaled-down SVG's
#: text shrinks with it. Series sit in the left column, papers in the right, the study between.
_GRAPH_W, _GRAPH_ROW, _GRAPH_TOP = 760, 56, 28
_GRAPH_SIDE_X = 120
_NODE_W, _NODE_H = 132, 30
#: The width of one character of a record id at the graph's 12-unit monospace size, which is how
#: long the line striking a left-out id through is drawn.
_GRAPH_CHAR_W = 7.3


def study_section(report: ProjectReport) -> str:
    """The Study tab's one pane, outside every assay section: a study is not one assay's.

    ``data-study`` is the hook ``report.js`` toggles the pane by, as it does an assay's panes.
    """
    study = report.study
    if study is None:
        return ""
    active = " active" if not report.assays else ""
    stale = "".join(
        f'<p class="sf-notice mb-4"><b>Stale reading:</b> {esc(w.message)}</p>'
        for w in report.warnings
        if w.code == "READING_STALE"
    )
    named = {ws.path: ws.name for ws in report.workspaces}
    return (
        f'<section data-study><div class="pane{active}" data-tab="study">'
        f"{stale}{study_pane(study, named)}</div></section>"
    )


def study_pane(study: StudyReport, workspaces: dict[str, str] | None = None) -> str:
    """The bounds graph, and a notice when the study has no reading yet.

    ``workspaces`` names each workspace the report read by its path; with any, each sample table
    marks which of them compiled each sample, and which none did.
    """
    graph = _bounds_graph(study)
    reason = (
        '<p class="m-0 mt-3 max-w-[70ch] text-sm text-dim">'
        f"<b>Why these are one study:</b> {esc(study.reason)}</p>"
    )
    drawn = {r.id for r in study.records if r.drawn}
    joined = any(r.drawn and r.superseries in drawn for r in study.records)
    legend = (
        '<p class="m-0 mb-3 text-xs text-dim">Solid: kept. Dashed and struck through: left out. '
        + ("A thin line joins a SuperSeries to its sub-Series. " if joined else "")
        + "Hover a record for why.</p>"
    )
    pane = _panel(
        "Bounds",
        legend + graph + reason,
        sub=f"The GEO Series and papers that make up study {study.study}, and the records left out.",
    )
    if not study.has_reading:
        pane += (
            '<p class="sf-notice mt-4">No reading yet: the study has bounds, and the reading job '
            "has not written what each sample is.</p>"
        )
    return (
        pane
        + _design_panel(study)
        + _coverage_panel(study, workspaces or {})
        + _samples_panel(study, workspaces or {})
    )


def _coverage_panel(study: StudyReport, workspaces: dict[str, str]) -> str:
    """One line per workspace read: how many of the reading's samples it compiled, them on hover.

    A sample table marks each row with where it was compiled, but a study whose labels do not vary
    has no rows to mark, so the count is said here, apart from the tables.
    """
    if not workspaces or not study.samples:
        return ""
    n = len(study.samples)
    groups = [
        (f"Compiled in {name}", [s.sample for s in study.samples if path in s.compiled_in])
        for path, name in workspaces.items()
    ]
    groups.append(("In no workspace read", [s.sample for s in study.samples if not s.compiled_in]))
    lines, tips = "", ""
    for k, (said, members) in enumerate(groups):
        if not members and k == len(groups) - 1:
            continue
        tip = f"coverage-tip-{k}"
        lines += (
            f'<p class="m-0 mt-1 text-sm" data-coverage>{esc(said)}: '
            f'<b class="tabular-nums" data-hover-card="{tip}" tabindex="0">{len(members)}</b> '
            f"of {n} samples</p>"
        )
        tips += (
            f'<div class="prov-pop" id="{tip}" role="tooltip" hidden>'
            f'<div class="pp-head">{esc(said)}</div>'
            f'<p class="m-0 mt-2 font-mono text-xs">{esc(", ".join(members) or "none")}</p></div>'
        )
    return _panel(
        "Compiled",
        lines + tips,
        sub="How many of the reading's samples each workspace compiled. Hover a count for them.",
    )


def _bounds_graph(study: StudyReport) -> str:
    """The bounds as hand-built inline SVG: Series left, the study centre, papers right.

    Each record is a box joined to the study. A kept record is drawn solid and a left-out one
    dashed, its id struck through. Each box is focusable and names a hover card, rendered here
    beside the figure with every value escaped, which the script shows while the pointer or the
    focus is on the box, and pins on a click. A side past its cap draws one "+k more" box last,
    whose card lists the side's records it does not draw.
    """
    drawn = [(i, r) for i, r in enumerate(study.records) if r.drawn]
    series = [(i, r) for i, r in drawn if r.kind == "series"]
    papers = [(i, r) for i, r in drawn if r.kind == "paper"]
    more = {kind: cut.hidden for kind, cut in study.graph.items() if cut.hidden}
    n_series = len(series) + (1 if "series" in more else 0)
    n_papers = len(papers) + (1 if "paper" in more else 0)
    rows = max(n_series, n_papers, 1)
    height = _GRAPH_TOP + rows * _GRAPH_ROW
    cy = _GRAPH_TOP + rows * _GRAPH_ROW / 2
    cx = _GRAPH_W / 2

    def ys(n: int) -> list[float]:
        step = rows * _GRAPH_ROW / max(n, 1)
        return [_GRAPH_TOP + (k + 0.5) * step for k in range(n)]

    at: dict[int, tuple[float, float]] = {}
    series_ys, papers_ys = ys(n_series), ys(n_papers)
    for (i, _r), y in zip(series, series_ys, strict=False):
        at[i] = (_GRAPH_SIDE_X, y)
    for (i, _r), y in zip(papers, papers_ys, strict=False):
        at[i] = (_GRAPH_W - _GRAPH_SIDE_X, y)

    edges, boxes, joins = "", "", ""
    half = _NODE_W / 2
    if "series" in more:
        boxes += _more_node("series", more["series"], _GRAPH_SIDE_X, series_ys[-1])
    if "paper" in more:
        boxes += _more_node("paper", more["paper"], _GRAPH_W - _GRAPH_SIDE_X, papers_ys[-1])
    for i, record in drawn:
        x, y = at[i]
        side = -1 if record.kind == "series" else 1  # which side of the study the record is on
        x0, bend, x1 = x - side * half, cx + side * 120, cx + side * 60
        line = "stroke-accent" if record.kept else "stroke-faint"
        dash = "" if record.kept else ' stroke-dasharray="4 3"'
        width = 2 if record.kept else 1.2
        edges += (
            f'<path class="fill-none {line}" stroke-width="{width}"{dash} '
            f'd="M{x0:.1f},{y:.1f} C{bend:.1f},{y:.1f} {bend:.1f},{cy:.1f} {x1:.1f},{cy:.1f}"/>'
        )
        boxes += _graph_node(i, record, x, y)
    for i, record in drawn:
        parent = next((j for j, r in drawn if r.id == record.superseries), None)
        if parent is None:
            continue
        (px, py), (_x, y) = at[parent], at[i]
        left = px - half
        joins += (
            f'<path class="fill-none stroke-faint" stroke-width="1" '
            f'd="M{left:.1f},{py:.1f} C{left - 34:.1f},{py:.1f} {left - 34:.1f},{y:.1f} '
            f'{left:.1f},{y:.1f}"/>'
        )
    centre = (
        f'<rect class="fill-surface stroke-accent" stroke-width="2" x="{cx - 60:.1f}" '
        f'y="{cy - 22:.1f}" width="120" height="44" rx="22"/>'
        f'<text class="fill-ink font-sans" font-size="12" font-weight="700" x="{cx:.1f}" '
        f'y="{cy - 2:.1f}" text-anchor="middle">study</text>'
        f'<text class="fill-dim font-mono" font-size="11" x="{cx:.1f}" y="{cy + 13:.1f}" '
        f'text-anchor="middle">{esc(study.study)}</text>'
    )
    heads = "".join(
        f'<text class="fill-faint font-sans" font-size="10" letter-spacing="1" x="{x}" y="14" '
        f'text-anchor="middle">{label}</text>'
        for x, label in ((_GRAPH_SIDE_X, "GEO SERIES"), (_GRAPH_W - _GRAPH_SIDE_X, "PAPERS"))
    )
    svg = (
        f'<svg class="mx-auto block" width="{_GRAPH_W}" height="{height:.0f}" '
        f'viewBox="0 0 {_GRAPH_W} {height:.0f}" role="img">'
        f"<title>The records of study {esc(study.study)}, kept and left out</title>"
        f"{heads}{joins}{edges}{centre}{boxes}</svg>"
    )
    tips = "".join(_graph_tip(i, r, study) for i, r in drawn)
    tips += "".join(_more_tip(kind, study) for kind in more)
    return f'<div class="sf-scroll-x p-2">{svg}</div>{tips}'


def _more_node(kind: str, hidden: int, x: float, y: float) -> str:
    """The "+k more" box a side past its cap draws last, naming its card of the rest."""
    return (
        f'<g data-bounds-node="bounds-more-{kind}" tabindex="0" '
        f'aria-label="{hidden} more records not drawn">'
        f'<rect class="fill-surface stroke-faint" stroke-width="1.5" x="{x - _NODE_W / 2:.1f}" '
        f'y="{y - _NODE_H / 2:.1f}" width="{_NODE_W}" height="{_NODE_H}" rx="8"/>'
        f'<text class="fill-dim font-sans" font-size="12" x="{x:.1f}" y="{y + 4:.1f}" '
        f'text-anchor="middle">+{hidden} more</text></g>'
    )


def _more_tip(kind: str, study: StudyReport) -> str:
    """The card of a side's "+k more" box: each record it does not draw, kept or left out."""
    rest = [r for r in study.records if r.kind == kind and not r.drawn]
    items = "".join(
        f'<li><span class="font-mono">{esc(r.id)}</span> · {"kept" if r.kept else "left out"}'
        + (f" · {esc(r.title)}" if r.title else "")
        + "</li>"
        for r in rest
    )
    side = "Series" if kind == "series" else "papers"
    return (
        f'<div class="prov-pop" id="bounds-more-{kind}" role="tooltip" hidden>'
        f'<div class="pp-head">{len(rest)} more {side}</div>'
        f'<ul class="m-0 mt-2 list-none p-0 text-xs">{items}</ul></div>'
    )


def _graph_node(i: int, record: BoundsRecord, x: float, y: float) -> str:
    """One record's box: solid when kept, dashed with its id struck through when left out."""
    half_w, half_h = _NODE_W / 2, _NODE_H / 2
    line = "stroke-accent" if record.kept else "stroke-faint"
    dash = "" if record.kept else ' stroke-dasharray="4 3"'
    ink = "fill-ink" if record.kept else "fill-dim"
    strike = ""
    if not record.kept:
        half = len(record.id) * _GRAPH_CHAR_W / 2
        strike = (
            f'<line class="stroke-dim" stroke-width="1" x1="{x - half:.1f}" y1="{y:.1f}" '
            f'x2="{x + half:.1f}" y2="{y:.1f}"/>'
        )
    said = "kept" if record.kept else "left out"
    return (
        f'<g data-bounds-node="bounds-tip-{i}" tabindex="0" aria-label="{esc(record.id)}, {said}">'
        f'<rect class="fill-surface {line}" stroke-width="1.5"{dash} x="{x - half_w:.1f}" '
        f'y="{y - half_h:.1f}" width="{_NODE_W}" height="{_NODE_H}" rx="8"/>'
        f'<text class="{ink} font-mono" font-size="12" x="{x:.1f}" y="{y + 4:.1f}" '
        f'text-anchor="middle">{esc(record.id)}</text>{strike}</g>'
    )


def _graph_tip(i: int, record: BoundsRecord, study: StudyReport) -> str:
    """One record's hover card: kept or left out, the reason, p, and the passages quoted from it."""
    parents = {r.superseries for r in study.records if r.superseries}
    kind = "paper" if record.kind == "paper" else "Series"
    if record.id in parents:
        kind = "SuperSeries"
    elif record.superseries:
        kind = f"sub-Series of {record.superseries}"
    said = ["kept" if record.kept else "left out", kind]
    if record.backing is not None:
        said.append(record.backing)
    if record.p is not None:
        said.append(f"p {record.p:g}")
    body = f'<div class="pp-head font-mono">{esc(record.id)}</div>'
    if record.title:
        body += f'<div class="text-sm font-bold">{esc(record.title)}</div>'
    body += f'<div class="pp-basis">{esc(" · ".join(said))}</div>'
    if record.reason:
        body += f'<p class="m-0 mt-2">{esc(record.reason)}</p>'
    body += "".join(_tip_quote(q) for q in record.reason_passages)
    if record.passages:
        body += f'<div class="sf-sub-h mt-3">Quoted in the reading ({len(record.passages)})</div>'
        body += "".join(_tip_quote(q) for q in record.passages)
    elif study.has_reading:
        body += '<p class="sf-empty">The reading quotes no passage from it.</p>'
    return f'<div class="prov-pop" id="bounds-tip-{i}" role="tooltip" hidden>{body}</div>'


def _tip_quote(passage: PassageView) -> str:
    """One passage in a hover card: where it was read, then the quote."""
    return (
        f'<blockquote class="pp-quote"><div class="text-xs not-italic text-faint">'
        f"[{passage.number}] {esc(passage.source)}</div>"
        f"{_cut_text(passage.quote, passage.hidden_chars)}</blockquote>"
    )


def _cut_text(text: str, hidden: int) -> str:
    """``text`` cut at its cap, saying how many characters it hides, with the full text beside it.

    Both are rendered, the full text ``hidden``: a click that pins a hover card swaps them, and a
    cell's own click opens its full value in the popover, so the cut text is all a row shows.
    """
    if not hidden:
        return esc(text)
    return (
        f"<span data-cut>{esc(text[:TEXT_CAP])}…"
        f'<span class="text-xs text-faint"> +{hidden} characters</span></span>'
        f"<span data-full hidden>{esc(text)}</span>"
    )


# ---- the design table and the sample tables ----

#: The colours of an unordered factor's levels, in turn: distinct hues, each dark enough for white
#: text on it to read at a small size in either theme.
_LEVEL_HUES = (
    "#1d4ed8",
    "#b45309",
    "#047857",
    "#be185d",
    "#6d28d9",
    "#0e7490",
    "#4d7c0f",
    "#b91c1c",
    "#4b5563",
    "#a16207",
)
#: An ordered factor's levels go from this lightness to the darker one, in one hue.
_ORDERED_LIGHT, _ORDERED_DARK = 88, 32
#: Above this lightness a level's text is ink, and below it white.
_ORDERED_INK_ABOVE = 57


def _level_chip(factor: StudyFactor, level: str | None) -> str:
    """A factor level as a coloured chip: one hue light to dark when ordered, a hue each when not.

    The baseline is marked with a diamond. A sample at no level of the factor is "not a level".
    """
    if level is None:
        return '<span class="st-lvl st-nolvl">not a level</span>'
    at = factor.levels.index(level)
    if factor.ordered:
        step = at / (len(factor.levels) - 1) if len(factor.levels) > 1 else 1.0
        light = _ORDERED_LIGHT - (_ORDERED_LIGHT - _ORDERED_DARK) * step
        ink = "#14181f" if light > _ORDERED_INK_ABOVE else "#ffffff"
        style = f"background:hsl(222 62% {light:.0f}%);color:{ink}"
    else:
        style = f"background:{_LEVEL_HUES[at % len(_LEVEL_HUES)]};color:#ffffff"
    mark = " ◆" if level == factor.baseline else ""
    return f'<span class="st-lvl" style="{style}">{esc(level)}{mark}</span>'


def _design_panel(study: StudyReport) -> str:
    """The minimum design table: a cross-table for two factors, a grouped list otherwise."""
    design = study.design
    if design is None:
        return ""
    tips: list[str] = []

    def count(group: DesignGroup) -> str:
        """One cell's count, a line per assay when the study has two, its samples on hover."""
        members = [s for c in group.counts for s in c.samples]
        if not members:
            return '<td class="text-center text-faint">·</td>'
        tip = f"design-tip-{len(tips)}"
        names = ["not a level" if level is None else level for level in group.levels]
        head = " · ".join(names) or "every sample"
        tips.append(
            f'<div class="prov-pop" id="{tip}" role="tooltip" hidden>'
            f'<div class="pp-head">{esc(head)}</div>'
            f'<div class="pp-basis">{len(members)} sample(s)</div>'
            f'<p class="m-0 mt-2 font-mono text-xs">{esc(", ".join(members))}</p></div>'
        )
        lines = "<br>".join(
            f"{len(c.samples)}"
            + (
                f' <span class="text-xs font-normal text-faint">{esc(c.assay)}</span>'
                if c.assay
                else ""
            )
            for c in group.counts
        )
        return (
            f'<td class="text-center font-bold tabular-nums" data-hover-card="{tip}" '
            f'tabindex="0">{lines}</td>'
        )

    if design.kind == "cross":
        first, second = study.factors
        head = (
            f'<th class="text-xs">{esc(first.label)} ↓ · {esc(second.label)} →</th>'
            + "".join(f"<th>{_level_chip(second, c)}</th>" for c in design.columns)
            + '<th class="text-xs">total</th>'
        )
        body = ""
        width = len(design.columns)
        for r, row in enumerate(design.rows):
            groups = design.groups[r * width : (r + 1) * width]
            total = sum(len(c.samples) for g in groups for c in g.counts)
            body += (
                f"<tr><th>{_level_chip(first, row)}</th>"
                + "".join(count(g) for g in groups)
                + f'<td class="text-center tabular-nums text-dim">{total}</td></tr>'
            )
    else:
        head = "".join(f"<th>{esc(f.label)}</th>" for f in study.factors) + "<th>n</th>"
        shown = design.cut.shown if design.cut is not None else len(design.groups)
        body = "".join(
            # Past the cap a row is marked, and the script hides it until "show all".
            ("<tr>" if k < shown else "<tr data-over-cap>")
            + "".join(
                f"<td>{_level_chip(f, level)}</td>"
                for f, level in zip(study.factors, g.levels, strict=True)
            )
            + count(g)
            + "</tr>"
            for k, g in enumerate(design.groups)
        )
    said = [
        f"{f.label}{' (ordered)' if f.ordered else ''}" + (f" p {f.p:g}" if f.p is not None else "")
        for f in study.factors
    ]
    foot = (
        f'<p class="m-0 mt-2 text-xs text-dim">{len(study.samples)} samples'
        + "".join(f" · {esc(s)}" for s in said)
        + " · ◆ baseline</p>"
    )
    split = ", split by assay" if design.assays else ""
    table = (
        f'<div class="sf-scroll-x" id="design-list"><table><thead><tr>{head}</tr></thead>'
        f"<tbody>{body}</tbody></table></div>"
    )
    if design.cut is not None and design.cut.hidden:
        n = len(design.groups)
        # Hidden, as the pager is: without the script every row shows and the line would be false.
        table += (
            '<p class="m-0 mt-2 text-xs text-dim" hidden data-show-all="design-list">'
            f'Showing {design.cut.shown} of {n} groups. <button type="button" class="st-subtab">'
            f"Show all {n}</button></p>"
        )
    if design.cross_columns is not None:
        table = (
            f'<p class="sf-empty">{esc(study.factors[1].label)} has {design.cross_columns} '
            "columns, too many for a cross-table, so each group of levels is one row.</p>" + table
        )
    if not study.factors:
        table = (
            '<p class="sf-empty">The reading names no factor, so every sample is one group.</p>'
            + table
        )
    return _panel(
        "Design",
        table + foot + "".join(tips),
        sub=f"How many samples are in each group of the factors{split}. Hover a count for its samples.",
    )


def _cell_attrs(sample: str, label: str, cell: StudyCell) -> str:
    """What a click on a cell opens: the label, the value, its backing, the note and the passages.

    The passages are named by number; the script reads them from the page's own data.
    """
    value = _cell_text(cell)
    # A value that opens with its word, such as `nuclear: sorted nuclei`, names it already.
    if cell.term and not value.startswith(cell.term[0]):
        value += f" ({', '.join(cell.term)})"
    if cell.level is not None:
        value += f" · level {cell.level}"
    basis: list[str] = [cell.backing]
    if cell.p is not None:
        basis.append(f"p {cell.p:g}")
    if cell.inherited:
        basis.append("from shared")
    title = "quoted from" if cell.backing == "quoted" else "rests on"
    return (
        f'role="button" tabindex="0" data-key="{esc(label)}" data-value="{esc(value)}" '
        f'data-basis="{esc(" · ".join(basis))}" data-source="{esc(sample)}" '
        f'data-note="{esc(cell.note)}" data-passages="{",".join(map(str, cell.passages))}" '
        f'data-passages-title="{title}" data-against="{",".join(map(str, cell.against))}"'
    )


def _cell_text(cell: StudyCell) -> str:
    """What a cell shows: the claim's value, or the gap it marks."""
    if cell.value is not None:
        return cell.value
    return "n/a" if cell.backing == "na" else "?"


def _cell_shown(cell: StudyCell) -> str:
    """A cell's text as its row shows it: cut at the cap, saying how much it hides.

    The click that opens the cell's popover shows its full value, so the row carries no second copy.
    """
    text = _cell_text(cell)
    if not cell.hidden_chars:
        return esc(text)
    return (
        f"{esc(text[:TEXT_CAP])}…"
        f'<span class="text-xs text-faint"> +{cell.hidden_chars} characters</span>'
    )


def _cell_class(cell: StudyCell) -> str:
    return f"st-cell st-{cell.backing}" + (" st-inh" if cell.inherited else "")


def _cell_style(cell: StudyCell) -> str:
    """How strongly a cell is tinted: paler for a lower p, full for a claim no model gave p to."""
    if cell.p is None:
        return f"--st-a:{_TINT_FULL}%"
    share = min(max((cell.p - 0.5) * 2, 0.0), 1.0)
    return f"--st-a:{_TINT_PALE + (_TINT_FULL - _TINT_PALE) * share:.0f}%"


#: A cell's tint, in percent of its backing's colour: at p 0.5 or below, and at p 1.
_TINT_PALE, _TINT_FULL = 8, 34


def _samples_panel(study: StudyReport, workspaces: dict[str, str]) -> str:
    """One sample table per topic, as sub-tabs, with the factor columns repeated at the left."""
    if not study.topics:
        return ""
    legend = (
        '<p class="m-0 mb-3 flex flex-wrap items-center gap-3 text-xs text-dim">'
        + "".join(
            f'<span class="st-cell st-{b}" style="--st-a:{_TINT_FULL}%">{b}</span>'
            for b in ("quoted", "inferred", "unknown", "na")
        )
        + "<span>Paler: lower p. <i>Italic</i>: from shared. ★ a factor. "
        "Click a cell for the passages behind it.</span></p>"
    )
    bar = "".join(
        f'<button type="button" class="st-subtab{" active" if i == 0 else ""}" '
        f'data-topic-tab="{i}">{esc(t.topic)} '
        f'<span class="text-faint">{len(t.varying)}/{len(t.labels)}</span></button>'
        for i, t in enumerate(study.topics)
    )
    panes = "".join(
        f'<div data-topic-pane="{i}">{_topic_table(study, t, workspaces, i)}</div>'
        for i, t in enumerate(study.topics)
    )
    return _panel(
        "Samples",
        legend + f'<nav class="mb-3 flex gap-1 overflow-x-auto border-b border-line" hidden '
        f'data-topic-tabs aria-label="Sample tables by topic">{bar}</nav>' + panes,
        sub="What each sample was, one table per topic. A count on a tab is how many of its "
        "labels vary between samples.",
    )


def _topic_table(
    study: StudyReport, table: TopicTable, workspaces: dict[str, str], index: int
) -> str:
    """One topic's table: the labels the same for every sample on one line, then the rest.

    With any workspace read, a column after the sample names the workspaces that compiled it, or
    says none did. Past the cap, the rows the same on every label are one row "× n", which names
    its samples on hover, and the rows are paged by the cap.
    """
    n = len(study.samples)
    head = (
        f'<h3 class="sf-sub-h">{esc(table.topic)}: {len(table.varying)} of '
        f"{len(table.labels)} labels vary</h3>"
    )
    line = ""
    if table.same:
        line = (
            '<p class="m-0 mb-2 flex flex-wrap items-center gap-1 text-sm">'
            f'<span class="text-faint">Same for all {n}:</span>'
            + "".join(
                f'<span class="{_cell_class(s.cell)}" style="{_cell_style(s.cell)}" '
                f"{_cell_attrs(f'all {n} samples', s.label, s.cell)}>"
                f"<b>{esc(s.label)}</b> {_cell_shown(s.cell)}</span>"
                for s in table.same
            )
            + "</p>"
        )
    if not table.varying:
        return (
            head + line + '<p class="sf-empty">No label in this topic varies between samples.</p>'
        )
    cols = (
        "<th>sample</th>"
        + ("<th>compiled in</th>" if workspaces else "")
        + "".join(f"<th>{esc(f.label)} ★</th>" for f in study.factors)
        + "".join(f"<th>{esc(label)}</th>" for label in table.varying)
    )
    by_id = {s.sample: s for s in study.samples}
    body_id = f"topic-rows-{index}"
    rows, tips = "", ""
    for r, members in enumerate(table.rows):
        sample = by_id[members[0]]
        ident = esc(sample.sample)
        if len(members) > 1:
            tip = f"topic-fold-{index}-{r}"
            ident += (
                f' <span class="text-xs font-normal text-faint" data-hover-card="{tip}" '
                f'tabindex="0">× {len(members)}</span>'
            )
            tips += (
                f'<div class="prov-pop" id="{tip}" role="tooltip" hidden>'
                f'<div class="pp-head">{len(members)} samples, one row</div>'
                f'<p class="m-0 mt-2 font-mono text-xs">{esc(", ".join(members))}</p></div>'
            )
        cells = ""
        if workspaces:
            where = ", ".join(workspaces.get(p, p) for p in sample.compiled_in)
            cells += (
                f'<td class="font-mono">{esc(where)}</td>'
                if where
                else '<td class="text-faint">none</td>'
            )
        for f in study.factors:
            claim = sample.cells.get(f.label)
            if claim is None:
                cells += "<td></td>"
                continue
            cells += (
                f'<td class="st-fcell" {_cell_attrs(sample.sample, f.label, claim)}>'
                f"{_level_chip(f, claim.level)}</td>"
            )
        for label in table.varying:
            claim = sample.cells.get(label)
            if claim is None:
                cells += '<td class="text-faint">no claim</td>'
                continue
            cells += (
                f'<td class="{_cell_class(claim)}" style="{_cell_style(claim)}" '
                f"{_cell_attrs(sample.sample, label, claim)}>{_cell_shown(claim)}</td>"
            )
        rows += f'<tr data-smp><th class="font-mono">{ident}</th>{cells}</tr>'
    if table.folded:
        head += (
            f'<p class="m-0 mb-2 text-xs text-dim">{n} samples in {len(table.rows)} rows: the '
            "samples the same on every label of this table are one row, × how many.</p>"
        )
    pager = _sample_pager(body_id, len(table.rows), sizes=(SAMPLE_ROWS_CAP,), unit="rows")
    return (
        head + line + f'<div class="sf-scroll-x"><table><thead><tr>{cols}</tr></thead>'
        f'<tbody id="{body_id}">{rows}</tbody></table></div>{pager}{tips}'
    )


# ---- assay section + tab bar --------------------------------------------------------------------


def assay_section(assay: AssayReport, index: int) -> str:
    """One assay's six panes, of which the script shows one.

    ``assay``, ``pane`` and ``active`` are not styling classes and must not become utilities:
    ``report.js`` selects on the first two and toggles the third, and there is no markup for a
    toggled state to hang a utility off. ``.pane``/``.pane.active`` are declared components for that
    reason, and the section's own visibility is an inline ``style`` the script writes — which is also
    why swapping it for ``hidden`` would break it, an inline style beating any class.
    """
    panes = [
        ("overview", overview_pane(assay)),
        ("flow", flow_pane(assay)),
        ("samples", samples_pane(assay, index)),
        ("evidence", evidence_pane(assay)),
        ("pipeline", pipeline_pane(assay)),
        ("results", results_pane(assay, index)),
    ]
    body = "".join(
        f'<div class="pane{" active" if name == "overview" else ""}" data-tab="{name}">{html}</div>'
        for name, html in panes
    )
    return f'<section class="assay" data-assay="{index}">{body}</section>'


def tab_bar(report: ProjectReport) -> str:
    """The tab strip, minus any tab this report has nothing behind.

    Results is dropped entirely when no assay has pipeline stats, rather than rendered as a tab
    leading to "not run yet". A workspace that has only been compiled then renders exactly the page it
    rendered before this tab existed — the reader is never offered a door into an empty room, and the
    tab's presence becomes the signal that *something* here has results.

    Study comes first, as the study chain comes before the compile, and only when the report read a
    study folder; a report on a study folder alone has no compile tab at all. Overview opens the page
    whenever there is a compile, so a compile's reader lands where they always did.
    """
    has_results = any(a.pipeline_stats is not None for a in report.assays)
    keys = [("study", "Study")] if report.study is not None else []
    if report.assays:
        keys += [(k, label) for k, label in _TABS if k != "results" or has_results]
    opens = "overview" if report.assays else "study"
    tabs = "".join(
        f'<button class="tab{" active" if key == opens else ""}" data-tab="{key}">{esc(label)}</button>'
        for key, label in keys
    )
    # `overflow-x-auto` on the strip and not on the page: at a narrow viewport the tabs scroll
    # sideways, which is the one horizontal scroll this page is allowed to have.
    return f'<nav><div class="sf-page flex gap-1 overflow-x-auto">{tabs}</div></nav>'


def assay_switcher(report: ProjectReport) -> str:
    """The assay picker, or nothing when the report holds a single assay.

    Each workspace keeps its own compile tabs, so with several each option names its workspace.
    """
    if not report.is_multi_assay:
        return ""
    several = len(report.workspaces) > 1
    labels = [
        f"{ws.name} · {a.label}" if several else a.label
        for ws in report.workspaces
        for a in ws.assays
    ]
    opts = "".join(
        f'<option value="{i}">{esc(label)} · {a.n_samples} sample(s)</option>'
        for i, (label, a) in enumerate(zip(labels, report.assays, strict=True))
    )
    return (
        '<div class="flex shrink-0 items-center gap-2">'
        '<label for="assay-select" class="text-xs font-bold uppercase tracking-[0.07em] text-faint">'
        "assay</label>"
        f'<select id="assay-select" class="sf-select">{opts}</select></div>'
    )


__all__ = ["assay_section", "assay_switcher", "esc", "study_section", "tab_bar"]
