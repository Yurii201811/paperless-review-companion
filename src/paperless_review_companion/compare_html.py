"""Self-contained comparison made solely from the scored report, never from raw documents."""
from __future__ import annotations

from collections import Counter
from html import escape
from importlib.resources import files

from .compare import STATES, Row

SIDES = ("baseline", "candidate")
COMPACT_LIMIT = 12
DESCRIPTIONS = {
    "missing": "Missing result",
    "model_error": "Model error",
    "parse_error": "Could not parse the response",
    "id_mismatch": "Document ID mismatch",
    "invalid_review": "Invalid review",
    "input_changed": "Input changed",
}
METRICS = {
    "exact": "All four labels match",
    "scored": "Scorable documents",
    "needs_review": "Needs manual review",
    "missed_tags": "Missing tags",
    "unexpected_tags": "Unexpected tags",
    "unlabelled": "Outside the reference",
}
FILTERS = [
    ("all", "All"),
    ("loss", "Regressed"),
    ("gain", "Improved"),
    ("new", "New review"),
    ("manual", "Manual review"),
    ("incomplete", "Unpaired"),
]


def _plural(n: int, singular: str, plural: str | None = None) -> str:
    word = singular if n == 1 else plural or singular + "s"
    return f"{n:,} {word}"


def _result(score: Row) -> str:
    if score["state"] != "scored":
        return "unscored"
    return "diff" if score["missed"] or score["unexpected"] else "match"


def _score_detail(score: Row) -> str:
    state = score["state"]
    if state != "scored":
        return f'<span class="muted">{DESCRIPTIONS[state]}</span>'
    parts = []
    for key, label in (("missed", "Missing"), ("unexpected", "Extra")):
        if tags := score[key]:
            values = " ".join(f"<code>{escape(tag)}</code>" for tag in tags)
            parts.append(f'<span>{label} {values}</span>')
    if not parts:
        parts.append('<span class="ok">Exact match</span>')
    if score["needs_review"]:
        parts.append('<span class="review">Manual review</span>')
    return "".join(parts)


def _flags(doc: Row) -> list[str]:
    flags = []
    if any(doc[side]["state"] != "scored" for side in SIDES):
        flags.append("incomplete")
    if doc["lost"]:
        flags.append("loss")
    if doc["gained"]:
        flags.append("gain")
    if doc["new_review"]:
        flags.append("new")
    if any(doc[side].get("needs_review") for side in SIDES):
        flags.append("manual")
    return flags


def _document(doc: Row, flags: list[str]) -> str:
    changes = []
    for key, label, style in (("lost", "Regressed", "loss"), ("gained", "Improved", "gain")):
        if doc[key]:
            values = ", ".join(escape(v.replace("action_needed", "action flag")) for v in doc[key])
            changes.append(f'<span class="badge {style}">{label} · {values}</span>')
    if doc["new_review"]:
        changes.append('<span class="badge loss">New manual review</span>')
    if "incomplete" in flags:
        changes.append('<span class="badge neutral">Unpaired</span>')
    if not changes and _result(doc["candidate"]) == "diff":
        changes.append('<span class="badge neutral">Still differs</span>')
    sides = "".join(
        f'<div><dt>{side.title()}</dt><dd>{_score_detail(doc[side])}</dd></div>' for side in SIDES
    )
    classes = " ".join(["entry", *flags])
    return (
        f'<li class="{classes}">'
        f'<div class="identity"><h3>Document {int(doc["document_id"])}</h3>{"".join(changes)}</div>'
        f'<dl>{sides}</dl></li>'
    )


def _documents(docs: list[Row]) -> str:
    counts = Counter(all=len(docs))
    rows = []
    for doc in docs:
        flags = _flags(doc)
        counts.update(flags)
        rows.append(_document(doc, flags))
    controls = []
    for name, label in FILTERS:
        if name == "new" and counts[name] == 0:
            continue
        state = " checked" if name == "all" else " disabled" if counts[name] == 0 else ""
        controls.append(
            f'<input type="radio" name="filter" id="filter-{name}"{state}>'
            f'<label for="filter-{name}">{label} <b>{counts[name]:,}</b></label>'
        )
    if len(docs) > COMPACT_LIMIT:
        controls.append('<a class="jump" href="#totals">Jump to run totals</a>')
    entries = "\n      ".join(rows)
    return f"""<section aria-labelledby="documents">
  <h2 id="documents" tabindex="-1">Documents</h2>
  <p>Manual review includes flags from either run. A document can appear in several groups.</p>
  <fieldset>
    <legend class="sr">Show documents</legend>
    {"".join(controls)}
    <ol class="entries">
      {entries}
    </ol>
  </fieldset>
  <p class="note">Printing includes all documents, even when a filter is selected.</p>
</section>"""


def _metrics(report: Row) -> str:
    fields = {**METRICS, **{k: DESCRIPTIONS[k] for k in STATES if any(report[s][k] for s in SIDES)}}
    rows = "".join(
        f'<tr><th scope="row">{name}</th><td>{report["baseline"][key]:,}</td>'
        f'<td>{report["candidate"][key]:,}</td></tr>' for key, name in fields.items()
    )
    back = ""
    if len(report.get("documents", ())) > COMPACT_LIMIT:
        back = '<a class="jump" href="#documents">Back to filters</a>'
    return f"""<section class="metrics" aria-labelledby="totals">
  <h2 id="totals" tabindex="-1">Run totals</h2>
  <table aria-labelledby="totals">
    <thead><tr><th scope="col">Metric</th><th scope="col">Baseline</th><th scope="col">Candidate</th></tr></thead>
    <tbody>{rows}</tbody>
  </table>
  <p class="note">Only comparable pairs count toward gains, losses and new review flags.
  An exact match can still need a manual check. Missing or invalid predictions stay outside the scored total.</p>{back}
</section>"""


def _scores(report: Row) -> str:
    total = report["reference_documents"]
    docs = report.get("documents")
    by_item = bool(docs) and total <= COMPACT_LIMIT
    lines = []
    for side in SIDES:
        exact = report[side]["exact"]
        if by_item:
            marks = "".join(
                f'<i class="{_result(doc[side])}"></i>' for doc in docs
            )
        else:
            percent = 100 * exact / total if total else 0
            marks = f'<i class="match" style="width:{percent:.3f}%"></i>'
        lines.append(
            f'<div class="line"><span>{side.title()}</span><b>{exact:,} <small>/ {total:,}</small></b>'
            f'<div aria-hidden="true" class="{"marks" if by_item else "bar"}">{marks}</div></div>'
        )
    key = ""
    if by_item:
        key = ('<div class="legend"><span class="yes">Exact match</span>'
               '<span class="no">Different tags</span>')
        if report["paired"] < total:
            key += '<span class="skip">Unscored</span>'
        key += '<span>In document ID order</span></div>'
    return f'<div class="scores">{"".join(lines)}{key}</div>'


def render_html(report: Row) -> str:
    """Use the same counts and outcomes as the JSON and Markdown renderers."""
    style = files(__package__).joinpath("comparison.css").read_text(encoding="utf-8")
    total = report["reference_documents"]
    paired = report["paired"]
    passed = report["check_passed"]
    status = "Regression check passed" if passed else "Regression check failed"
    icon = "✓" if passed else "!"
    explanation = (
        "Every pair was scored. No new field errors or manual review flags appeared."
        if passed else "Review the affected documents before switching to the candidate."
    )
    counts = (
        _plural(report["regressed"], "regression"),
        _plural(report["improved"], "improvement"),
        _plural(report["new_reviews"], "new review flag"),
        _plural(total - paired, "unpaired document"),
    )
    breakdown = "".join(f"<span>{value}</span>" for value in counts)
    details = _documents(report["documents"]) if "documents" in report else (
        '<p class="omitted">Summary only. Document IDs and individual tag values were omitted.</p>'
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:">
<link rel="icon" href="data:,">
<title>Tag comparison · Paperless Review Companion</title>
<style>
{style}</style>
</head>
<body>
<header>
  <div class="wrap brand">
    <svg width="30" height="30" viewBox="0 0 32 32" aria-hidden="true">
      <rect x="1" y="1" width="30" height="30" rx="7" fill="currentColor"/>
      <path d="M9 8h12v4M9 13v11h8M13 13h11v11H13z" stroke="white" fill="none" stroke-width="1.6"/>
      <path d="m16 18 2 2 4-4" fill="none" stroke="white" stroke-width="1.6"/>
    </svg>
    <span>Paperless Review Companion</span><span>Offline report</span>
  </div>
</header>
<main class="wrap">
  <div class="intro"><h1>Tag comparison</h1>
    <p>{_plural(total, "labelled document")} · {_plural(paired, "comparable pair")}</p>
  </div>
  <section class="comparison" aria-labelledby="scores">
    <h2 id="scores">Exact matches</h2>
    {_scores(report)}
    <div class="decision {"pass" if passed else "fail"}">
      <strong><span aria-hidden="true">{icon}</span>{status}</strong>
      <p class="counts">{breakdown}</p><p>{explanation}</p>
    </div>
  </section>
{details}
{_metrics(report)}
</main>
<footer class="wrap">
  This report compares category, document type, sensitivity and action against reference labels.
  It makes no archive changes. Keep this report on a trusted device.
</footer>
</body>
</html>
"""
