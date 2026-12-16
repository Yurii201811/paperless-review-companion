"""Offline comparison of two review manifests against independently labelled documents."""

from __future__ import annotations

import json
import re
from typing import Any

from .constants import CATEGORIES, CONTROLLED_TAG_PREFIX, SENSITIVITIES
from .writeback import tags_for_review

Row = dict[str, Any]
LABEL_FIELDS = {"primary_category", "document_type", "sensitivity", "action_needed"}
UNKNOWN_TYPES = {"unknown", "missing"}
STATES = ("missing", "input_changed", "model_error", "parse_error", "invalid_review", "id_mismatch")


def _valid_id(value: Any) -> bool:
    return type(value) is int and value > 0


def _valid_labels(fields: Row, *, normalized: bool = False) -> bool:
    category = fields.get("primary_category")
    sensitivity = fields.get("sensitivity")
    kind = fields.get("document_type")
    return (
        isinstance(category, str)
        and category in CATEGORIES
        and isinstance(sensitivity, str)
        and sensitivity in SENSITIVITIES
        and isinstance(kind, str)
        and re.fullmatch(r"[a-z0-9-][a-z0-9_-]{0,63}", kind) is not None
        # review.clean_label strips underscores before truncating at 64 characters.
        and (not kind.endswith("_") or (normalized and len(kind) == 64))
        and type(fields.get("action_needed")) is bool
    )


def _labels(review: Row) -> set[str]:
    # Use exactly the planner's classification tags. Its fixed markers and its
    # manual-review flag are not annotations of the underlying document.
    prefix = CONTROLLED_TAG_PREFIX + ":"
    tags = {tag.removeprefix(prefix) for tag in tags_for_review(review)}
    return tags - {"reviewed", "no_delete", "manual_review"}


def _reference(rows: list[Row]) -> dict[int, set[str]]:
    if not rows:
        raise ValueError("Reference must contain at least one labelled document.")
    expected = {}
    for number, row in enumerate(rows, 1):
        doc_id = row.get("document_id")
        if not _valid_id(doc_id):
            raise ValueError(f"Reference row {number} needs a positive integer document_id.")
        if doc_id in expected:
            raise ValueError(f"Duplicate reference document_id at row {number}.")
        if set(row) != LABEL_FIELDS | {"document_id"} or not _valid_labels(row):
            raise ValueError(
                f"Invalid reference row {number}. Supply document_id, primary_category, "
                "document_type, sensitivity and a boolean action_needed."
            )
        if row["document_type"] in UNKNOWN_TYPES:
            raise ValueError(f"Reference row {number} needs a known document_type.")
        expected[doc_id] = _labels(row)
    return expected


def _latest(rows: list[Row], side: str) -> dict[int, Row]:
    # Validate IDs before indexing. In Python True and 1 are the same key.
    latest = {}
    for number, row in enumerate(rows, 1):
        document = row.get("document")
        if not isinstance(document, dict) or not _valid_id(document.get("id")):
            raise ValueError(f"{side} row {number} needs a positive integer document.id.")
        latest[document["id"]] = row
    return latest


def _score(row: Row | None, expected: set[str]) -> Row:
    if row is None:
        return {"state": "missing"}
    if row.get("status") == "model_error":
        return {"state": "model_error"}
    review = row.get("review")
    if row.get("status") != "reviewed" or not isinstance(review, dict):
        return {"state": "invalid_review"}
    # The normalizer can populate fallback labels even after a parse error.
    if review.get("parse_error") is True:
        return {"state": "parse_error"}
    doc_id = review.get("document_id")
    if not _valid_id(doc_id) or doc_id != row["document"]["id"]:
        return {"state": "id_mismatch"}
    confidence = review.get("confidence")
    if (
        not _valid_labels(review, normalized=True)
        or type(confidence) not in (int, float)
        or not 0 <= confidence <= 1
        or type(review.get("needs_manual_review", False)) is not bool
        or type(review.get("keep_in_paperless")) is not bool
        or review.get("parse_error", False) is not False
    ):
        return {"state": "invalid_review"}
    tags = _labels(review)
    return {
        "state": "scored",
        "missed": sorted(expected - tags),
        "unexpected": sorted(tags - expected),
        "needs_review": (
            confidence < 0.75
            or review.get("needs_manual_review", False)
            or not review["keep_in_paperless"]
            or review["document_type"] in UNKNOWN_TYPES
        ),
    }


def _errors(score: Row) -> set[str]:
    return {tag.partition(":")[0] for tag in score["missed"] + score["unexpected"]}


def _summary(details: list[Row], side: str, unlabelled: int) -> Row:
    results = [item[side] for item in details]
    scored = [score for score in results if score["state"] == "scored"]
    return {
        "scored": len(scored),
        "exact": sum(not _errors(score) for score in scored),
        "needs_review": sum(score["needs_review"] for score in scored),
        "missed_tags": sum(len(score["missed"]) for score in scored),
        "unexpected_tags": sum(len(score["unexpected"]) for score in scored),
        "unlabelled": unlabelled,
        **{state: sum(score["state"] == state for score in results) for state in STATES},
    }


def compare_reviews(baseline: list[Row], candidate: list[Row], reference: list[Row]) -> Row:
    expected = _reference(reference)
    old = _latest(baseline, "Baseline")
    new = _latest(candidate, "Candidate")
    details = []
    paired = improved = regressed = new_reviews = 0
    for doc_id, labels in sorted(expected.items()):
        left, right = old.get(doc_id), new.get(doc_id)
        # JSON distinguishes booleans from integers even though True == 1.
        if left and right and json.dumps(left["document"], sort_keys=True, allow_nan=False) != json.dumps(
            right["document"], sort_keys=True, allow_nan=False
        ):
            before = after = {"state": "input_changed"}
        else:
            before, after = _score(left, labels), _score(right, labels)
        item = {
            "document_id": doc_id,
            "baseline": before,
            "candidate": after,
            "gained": [],
            "lost": [],
            "new_review": False,
        }
        if before["state"] == after["state"] == "scored":
            paired += 1
            was_wrong, now_wrong = _errors(before), _errors(after)
            item["gained"] = sorted(was_wrong - now_wrong)
            item["lost"] = sorted(now_wrong - was_wrong)
            item["new_review"] = after["needs_review"] and not before["needs_review"]
            improved += bool(item["gained"])
            regressed += bool(item["lost"])
            new_reviews += item["new_review"]
        details.append(item)

    return {
        "reference_documents": len(expected),
        "baseline": _summary(details, "baseline", len(old.keys() - expected.keys())),
        "candidate": _summary(details, "candidate", len(new.keys() - expected.keys())),
        "paired": paired,
        "improved": improved,
        "regressed": regressed,
        "new_reviews": new_reviews,
        "check_passed": paired == len(expected) and not regressed and not new_reviews,
        "documents": details,
    }


def _describe(score: Row) -> str:
    if score["state"] != "scored":
        return score["state"].replace("_", " ")
    changes = ["−" + tag for tag in score["missed"]] + ["+" + tag for tag in score["unexpected"]]
    result = ", ".join(changes) or "exact"
    return result + (" (review)" if score["needs_review"] else "")


def render_comparison(report: Row) -> str:
    lines = [
        "# Controlled tag comparison",
        "",
        f"Paired {report['paired']} of {report['reference_documents']} labelled documents. "
        f"{report['improved']} improved, {report['regressed']} regressed, "
        f"{report['new_reviews']} newly flagged for review.",
        "",
        "| Metric | Baseline | Candidate |",
        "| --- | ---: | ---: |",
    ]
    for field in report["baseline"]:
        values = [report[side][field] for side in ("baseline", "candidate")]
        if field in STATES and not any(values):
            continue
        title = field.replace("_", " ").capitalize()
        lines.append(f"| {title} | {values[0]} | {values[1]} |")
    if "documents" in report:
        lines.extend([
            "",
            "A minus marks a missed tag. A plus marks an unexpected tag.",
            "",
            "| Document | Baseline | Candidate | Gained | Lost |",
            "| --- | --- | --- | --- | --- |",
        ])
        for item in report["documents"]:
            lines.append(
                f"| {item['document_id']} | {_describe(item['baseline'])} | {_describe(item['candidate'])} "
                f"| {', '.join(item['gained']) or '—'} | {', '.join(item['lost']) or '—'} |"
            )
    lines.extend([
        "",
        "**Regression check passed.**" if report["check_passed"] else "**Regression check failed.**",
        "Only paired results count toward gains and losses. A pass does not authorize any archive changes.",
    ])
    return "\n".join(lines) + "\n"
