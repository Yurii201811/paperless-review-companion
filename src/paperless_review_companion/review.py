from __future__ import annotations

import datetime as dt
import ipaddress
import json
import re
import urllib.parse
import urllib.request
from typing import Any

from .constants import CATEGORIES, PROTECTED_CATEGORIES, REQUIRED_REVIEW_FIELDS, SENSITIVITIES
from .manifest import strict_json

RULES_VERSION = "2"
DEFAULT_MODEL = "gemma3:4b"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434/api/generate"


def is_loopback_ollama_url(ollama_url: str) -> bool:
    """Return whether an HTTP(S) model endpoint is bound to loopback."""
    try:
        parsed = urllib.parse.urlsplit(ollama_url)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    hostname = parsed.hostname.rstrip(".").lower()
    if hostname == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def validate_ollama_endpoint(ollama_url: str, *, allow_remote: bool = False) -> None:
    """Fail closed before private OCR is sent to a model endpoint."""
    try:
        parsed = urllib.parse.urlsplit(ollama_url)
    except ValueError:
        raise ValueError("Ollama URL must be an http(s) URL with a hostname") from None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Ollama URL must be an http(s) URL with a hostname")
    if not allow_remote and not is_loopback_ollama_url(ollama_url):
        raise ValueError(
            "Refusing a non-loopback Ollama endpoint because document metadata and OCR excerpts "
            "would leave this machine. Pass --allow-remote-ollama only after reviewing the "
            "endpoint's privacy and retention policy."
        )


def _open_ollama_request(
    request: urllib.request.Request,
    *,
    ollama_url: str,
    timeout: int,
) -> Any:
    if is_loopback_ollama_url(ollama_url):
        # A validated loopback URL is not private if urllib forwards its body to
        # HTTP(S)_PROXY. Supplying an explicit empty handler suppresses all
        # environment and system proxy discovery for local model requests.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return opener.open(request, timeout=timeout)
    return urllib.request.urlopen(request, timeout=timeout)


def compact_text(value: Any, limit: int = 3500) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def searchable(document: dict[str, Any]) -> str:
    keys = ("title", "original_filename", "archive_filename", "mime_type", "content_excerpt")
    # Underscores separate words in filenames. Keep each field on its own line.
    return "\n".join(re.sub(r"[\s_]+", " ", str(document.get(key) or "")) for key in keys).lower()


def build_prompt(document: dict[str, Any]) -> str:
    payload = {
        "id": document.get("id"),
        "title": document.get("title"),
        "original_filename": document.get("original_filename"),
        "created": document.get("created"),
        "mime_type": document.get("mime_type"),
        "page_count": document.get("page_count"),
        "existing_tags": document.get("tags") or [],
        "content_excerpt": compact_text(document.get("content_excerpt"), 3500),
    }
    return f"""You classify a private Paperless-ngx document from metadata and a bounded OCR excerpt.
Do not invent facts. If OCR is empty or weak, lower confidence and request manual review.

Return one compact JSON object with exactly these keys:
- document_id: number
- source: one of paperless, import, email, scanner, unknown
- primary_category: one of legal, finance_tax, housing_travel, health_personal, identity, learning_books, work_product, media, personal_strategy, other
- sensitivity: one of public, internal, sensitive, highly_sensitive
- document_type: short lowercase label such as invoice, bank_statement, tax_document, court_document, passport, lease, book, course_material, photo, certificate, note, unknown
- correspondent_or_source: organization/person if clear, otherwise null
- summary: one or two plain sentences
- key_dates: array of visible dates or empty array
- suggested_tags: array of 3 to 8 short tags
- action_needed: boolean
- action_reason: short reason or null
- keep_in_paperless: boolean
- confidence: number from 0 to 1
- rationale: short explanation

Safety rules:
- Never set keep_in_paperless=false for legal, finance_tax, health_personal, identity, or personal_strategy.
- action_needed means likely human attention is needed, not simply that the document exists.
- Prefer manual review over confident guessing.

Document JSON:
{json.dumps(payload, ensure_ascii=False)}
"""


def ollama_review(
    document: dict[str, Any],
    *,
    model: str,
    ollama_url: str,
    timeout: int,
    allow_remote: bool = False,
    require_complete: bool = False,
) -> dict[str, Any]:
    validate_ollama_endpoint(ollama_url, allow_remote=allow_remote)
    body = json.dumps(
        {
            "model": model,
            "prompt": build_prompt(document),
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.1},
        }
    ).encode("utf-8")
    request = urllib.request.Request(ollama_url, data=body, headers={"Content-Type": "application/json"})
    decode = strict_json if require_complete else json.loads
    with _open_ollama_request(request, ollama_url=ollama_url, timeout=timeout) as response:
        payload = decode(response.read().decode("utf-8"))
    if require_complete and (
        not isinstance(payload, dict)
        or payload.get("done") is not True
        or payload.get("done_reason", "stop") != "stop"
        or "error" in payload
    ):
        raise ValueError("Ollama did not confirm a finished response.")
    raw = payload.get("response", "")
    if not isinstance(raw, str):
        return {"parse_error": True, "raw_model_response": raw}
    try:
        value = decode(raw)
    except json.JSONDecodeError:
        return {"parse_error": True, "raw_model_response": raw}
    return value if isinstance(value, dict) else {"parse_error": True, "raw_model_response": raw}


def _word_rule(pattern: str) -> re.Pattern[str]:
    # A space in a phrase accepts filename punctuation but not a field break.
    pattern = pattern.replace(" ", r"[^\w\n]+")
    return re.compile(rf"\b(?:{pattern})\b")


_RULES = (
    ("identity", "passport", _word_rule("passports?|national ids?|identity cards?|visas?|residence permits?")),
    ("finance_tax", "invoice", _word_rule("invoices?|amount due|payment due|receipts?")),
    ("finance_tax", "bank_statement", _word_rule("bank statements?|account statements?|transaction histor(?:y|ies)")),
    ("finance_tax", "tax_document", _word_rule("tax(?:es)?|vat|income declarations?")),
    ("housing_travel", "lease", _word_rule("leases?|rents?|landlords?|tenants?|mortgages?|bookings?")),
    ("legal", "legal_document", _word_rule("courts?|lawsuits?|claims?|contracts?|agreements?|lawyers?")),
    ("health_personal", "medical_document", _word_rule("medical|patients?|diagnos(?:is|es)|health")),
    ("learning_books", "course_material", _word_rule("courses?|lessons?|exercises?|study notes?|books?")),
    ("media", "image", re.compile(r"\b(?:image/png|image/jpeg|screenshots?)\b|\.(?:png|jpe?g)\b")),
    ("work_product", "work_document", _word_rule("projects?|proposals?|meeting notes?|research reports?")),
    ("personal_strategy", "note", _word_rule("goals?|strateg(?:y|ies)|journals?|personal plans?")),
)
_URGENT = _word_rule("due|deadlines?|expires|expired|overdue|courts?|claims?|appointments?")


def rules_review(document: dict[str, Any]) -> dict[str, Any]:
    text = searchable(document)
    category = "other"
    document_type = "unknown"
    sensitivity = "internal"
    action_needed = False
    action_reason = None

    for found_category, found_type, pattern in _RULES:
        if pattern.search(text):
            category = found_category
            document_type = found_type
            break

    if category in {"identity", "legal", "health_personal"}:
        sensitivity = "highly_sensitive" if category == "identity" else "sensitive"
    elif category in {"finance_tax", "housing_travel", "personal_strategy"}:
        sensitivity = "sensitive"
    elif category in {"learning_books", "media"}:
        sensitivity = "internal"

    if category in {"legal", "finance_tax", "identity", "housing_travel"} and _URGENT.search(text):
        action_needed = True
        action_reason = "Contains a deadline, official process, payment, or legal/identity signal."

    title = document.get("title") or document.get("original_filename") or f"Document {document.get('id')}"
    confidence = 0.86 if document_type != "unknown" else 0.45
    if not compact_text(document.get("content_excerpt")):
        confidence = min(confidence, 0.65)

    return {
        "document_id": document.get("id"),
        "source": "paperless",
        "primary_category": category,
        "sensitivity": sensitivity,
        "document_type": document_type,
        "correspondent_or_source": None,
        "summary": f"Likely {document_type.replace('_', ' ')} in {category.replace('_', ' ')}. Title: {title}.",
        "key_dates": [],
        "suggested_tags": suggested_tags(category, document_type, sensitivity, action_needed),
        "action_needed": action_needed,
        "action_reason": action_reason,
        "keep_in_paperless": True,
        "confidence": confidence,
        "rationale": "Rules-only classification from title, filename, MIME type, and OCR excerpt.",
    }


def suggested_tags(category: str, document_type: str, sensitivity: str, action_needed: bool) -> list[str]:
    tags = [f"category:{category}", f"type:{document_type}", f"sensitivity:{sensitivity}"]
    if action_needed:
        tags.append("action_needed")
    return tags


def clean_label(value: Any, fallback: str) -> str:
    text = str(value or fallback).strip().lower()
    text = re.sub(r"[^a-z0-9_-]+", "_", text).strip("_")
    return text[:64] or fallback


def normalize_review(review: dict[str, Any], document: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(review)
    normalized.setdefault("document_id", document.get("id"))
    normalized["source"] = clean_label(normalized.get("source"), "unknown")
    normalized["primary_category"] = clean_label(normalized.get("primary_category"), "other")
    if normalized["primary_category"] not in CATEGORIES:
        normalized["primary_category"] = "other"
    normalized["sensitivity"] = clean_label(normalized.get("sensitivity"), "internal")
    if normalized["sensitivity"] not in SENSITIVITIES:
        normalized["sensitivity"] = "internal"
    normalized["document_type"] = clean_label(normalized.get("document_type"), "unknown")
    normalized["summary"] = compact_text(normalized.get("summary") or "Needs manual review.", 300)
    normalized["rationale"] = compact_text(normalized.get("rationale") or "No rationale provided.", 300)
    normalized["key_dates"] = normalized.get("key_dates") if isinstance(normalized.get("key_dates"), list) else []
    tags = normalized.get("suggested_tags")
    if not isinstance(tags, list) or not tags:
        tags = suggested_tags(
            normalized["primary_category"],
            normalized["document_type"],
            normalized["sensitivity"],
            bool(normalized.get("action_needed")),
        )
    normalized["suggested_tags"] = [clean_label(tag, "reviewed") for tag in tags[:10]]
    normalized["action_needed"] = bool(normalized.get("action_needed"))
    if not normalized["action_needed"]:
        normalized["action_reason"] = None
    else:
        normalized["action_reason"] = compact_text(normalized.get("action_reason") or "Review suggested.", 180)
    normalized["keep_in_paperless"] = bool(normalized.get("keep_in_paperless", True))
    try:
        normalized["confidence"] = max(0.0, min(1.0, float(normalized.get("confidence", 0.0))))
    except (TypeError, ValueError):
        normalized["confidence"] = 0.0
    if normalized["primary_category"] in PROTECTED_CATEGORIES:
        normalized["keep_in_paperless"] = True
    if any(normalized.get(key) is None for key in REQUIRED_REVIEW_FIELDS):
        normalized["needs_manual_review"] = True
    if normalized["confidence"] < 0.75:
        normalized["needs_manual_review"] = True
    return normalized


def complete_review(review: dict[str, Any], document_id: int) -> bool:
    """Check the original response before normalization can fill in missing fields."""
    if any(review.get(key) is None for key in REQUIRED_REVIEW_FIELDS):
        return False
    for key in ("source", "primary_category", "sensitivity", "document_type", "summary", "rationale"):
        if not isinstance(review[key], str) or not review[key].strip():
            return False
    for key in ("action_reason", "correspondent_or_source"):
        if key not in review or (review[key] is not None and not isinstance(review[key], str)):
            return False
    tags = review["suggested_tags"]
    dates = review.get("key_dates")
    return (
        type(review["document_id"]) is int and review["document_id"] == document_id
        and review.get("parse_error", False) is False
        and "error" not in review and review.get("status", "reviewed") == "reviewed"
        and review["source"] in {"paperless", "import", "email", "scanner", "unknown"}
        and review["primary_category"] in CATEGORIES
        and review["sensitivity"] in SENSITIVITIES
        and bool(clean_label(review["document_type"], ""))
        and type(review["confidence"]) in (int, float) and 0 <= review["confidence"] <= 1
        and type(review["action_needed"]) is bool
        and type(review["keep_in_paperless"]) is bool
        and type(review.get("needs_manual_review", False)) is bool
        and isinstance(dates, list) and all(isinstance(date, str) and date.strip() for date in dates)
        and isinstance(tags, list) and 3 <= len(tags) <= 8
        and all(isinstance(tag, str) and clean_label(tag, "") for tag in tags)
    )


def review_document(
    document: dict[str, Any],
    *,
    rules_only: bool,
    model: str = DEFAULT_MODEL,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    timeout: int = 120,
    allow_remote_ollama: bool = False,
    require_complete: bool = False,
) -> dict[str, Any]:
    if not rules_only:
        validate_ollama_endpoint(ollama_url, allow_remote=allow_remote_ollama)
    reviewed_at = dt.datetime.now(dt.timezone.utc).isoformat()
    try:
        raw = (
            rules_review(document)
            if rules_only
            else ollama_review(
                document,
                model=model,
                ollama_url=ollama_url,
                timeout=timeout,
                allow_remote=allow_remote_ollama,
                require_complete=require_complete,
            )
        )
        complete = not require_complete or complete_review(raw, document["id"])
        review = normalize_review(raw, document)
        if not complete:
            review["needs_manual_review"] = True
        return {
            "status": "reviewed" if complete else "incomplete",
            "reviewed_at": reviewed_at,
            "document": document,
            "review": review,
        }
    except Exception as exc:  # noqa: BLE001 - CLI should preserve failed rows in the manifest.
        fallback = normalize_review(
            {
                "document_id": document.get("id"),
                "source": "unknown",
                "primary_category": "other",
                "sensitivity": "internal",
                "document_type": "unknown",
                "summary": "Model review failed; manual review required.",
                "suggested_tags": ["review_failed", "manual_review"],
                "action_needed": False,
                "keep_in_paperless": True,
                "confidence": 0,
                "rationale": str(exc),
            },
            document,
        )
        fallback["needs_manual_review"] = True
        return {"status": "model_error", "reviewed_at": reviewed_at, "document": document, "review": fallback}
