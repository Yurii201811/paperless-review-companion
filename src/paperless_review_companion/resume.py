"""Append durable, verifiable checkpoints for a single local export."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, BinaryIO

from . import __version__
from .manifest import strict_json
from .review import complete_review

Row = dict[str, Any]
# Bump when changing the prompt, model options, rules or normalization in a release.
CHECKPOINT_VERSION = "review-v1"


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _checkpoint(row: Row, classifier: tuple[str, ...]) -> dict[str, str]:
    # Bind the full document and review to the classifier without storing its URL.
    body = {key: value for key, value in row.items() if key != "checkpoint"}
    material = _canonical([CHECKPOINT_VERSION, __version__, classifier, body])
    return {"version": CHECKPOINT_VERSION, "sha256": hashlib.sha256(material).hexdigest()}


def _rows(stream: BinaryIO, label: str) -> Iterator[tuple[int, Row]]:
    for number, line in enumerate(stream, 1):
        if not line.strip():
            continue
        try:
            row = strict_json(line.decode("utf-8"))
            if not isinstance(row, dict):
                raise ValueError
        except ValueError:
            raise ValueError(
                f"Invalid or incomplete {label} at line {number}. "
                "Keep the original files and check a copy before retrying."
            ) from None
        yield number, row


def _document(row: Row, label: str, number: int) -> Row:
    document = row.get("document", row if label == "input" else None)
    if (
        not isinstance(document, dict)
        or type(document.get("id")) is not int
        or document["id"] <= 0
        or ("document" in row and "id" in row)
        or (
            "document_id" in row
            and (type(row["document_id"]) is not int or row["document_id"] != document["id"])
        )
    ):
        raise ValueError(f"Expected one positive integer document ID in {label} at line {number}.")
    return document


def _reusable(row: Row, document: Row, classifier: tuple[str, ...]) -> bool:
    # Canonical JSON distinguishes true from 1, while ignoring object key order.
    return (
        row.get("status") == "reviewed"
        and isinstance(row.get("review"), dict)
        and complete_review(row["review"], document["id"])
        and _canonical(row["document"]) == _canonical(document)
        and row.get("checkpoint") == _checkpoint(row, classifier)
    )


def resume_export(
    source: Path,
    output: Path,
    limit: int,
    classifier: tuple[str, ...],
    classify: Callable[[Row], Row],
) -> tuple[int, int, int, int]:
    """Return completed, skipped, failed and outstanding counts. One writer per file."""
    documents = {}
    with source.open("rb") as stream:
        for number, row in _rows(stream, "input"):
            document = _document(row, "input", number)
            if document["id"] in documents:
                raise ValueError(f"Duplicate document ID in input at line {number}.")
            documents[document["id"]] = document

    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("a+b") as manifest:
        if os.path.samefile(source, manifest.fileno()):
            raise ValueError("Resume output must be separate from the input file.")
        previous = os.fstat(manifest.fileno())
        manifest.seek(0)
        latest = {}
        positions = {}
        for number, row in _rows(manifest, "manifest"):
            doc_id = _document(row, "manifest", number)["id"]
            if doc_id not in documents:
                raise ValueError(f"Manifest line {number} is outside this export. Choose a separate output file.")
            latest[doc_id] = row
            positions[doc_id] = number

        pending = [
            key for key, document in documents.items()
            if key not in latest or not _reusable(latest[key], document, classifier)
        ]
        # New IDs in input order, then the least recently attempted first. A
        # failing first document must not consume every small batch forever.
        pending.sort(key=lambda key: positions.get(key, 0))
        skipped = len(documents) - len(pending)
        completed = failed = 0
        separator = b""
        if previous.st_size:
            manifest.seek(-1, os.SEEK_END)
            if manifest.read(1) != b"\n":
                separator = b"\n"  # A valid last object can lack the final LF.

        for key in pending[:limit]:
            row = classify(documents[key])
            if row["status"] == "reviewed":
                row["checkpoint"] = _checkpoint(row, classifier)
                completed += 1
            else:
                failed += 1
            current = os.fstat(manifest.fileno())
            if (
                current.st_size != previous.st_size
                or current.st_mtime_ns != previous.st_mtime_ns
                or not os.path.samefile(output, manifest.fileno())
            ):
                raise ValueError("Manifest changed during review. Stop other writers and resume again.")
            data = separator + json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8") + b"\n"
            manifest.write(data)
            manifest.flush()
            os.fsync(manifest.fileno())
            previous = os.fstat(manifest.fileno())
            if previous.st_size != current.st_size + len(data):
                raise ValueError("Unexpected manifest size after writing. Check a copy before retrying.")
            separator = b""
    return completed, skipped, failed, len(pending) - completed
