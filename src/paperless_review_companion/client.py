from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from itertools import islice
from typing import Any, Iterator


class PaperlessApiError(RuntimeError):
    pass


@dataclass(frozen=True)
class PaperlessClient:
    base_url: str
    token: str
    timeout: int = 30

    def __post_init__(self) -> None:
        if not self.base_url:
            raise ValueError("base_url is required")
        if not self.token:
            raise ValueError("token is required")

    @property
    def root(self) -> str:
        return self.base_url.rstrip("/")

    def request(
        self,
        method: str,
        path: str,
        *,
        query: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.root}{path}"
        if query:
            url += "?" + urllib.parse.urlencode({key: value for key, value in query.items() if value is not None})
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Authorization": f"Token {self.token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise PaperlessApiError(f"{method} {url} failed: HTTP {exc.code}: {detail[:400]}") from exc
        except urllib.error.URLError as exc:
            raise PaperlessApiError(f"{method} {url} failed: {exc}") from exc
        if not raw.strip():
            return {}
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise PaperlessApiError(f"{method} {url} returned non-object JSON")
        return value

    def iter_documents(
        self, *, limit: int, page_size: int = 50, content_chars: int = 3500
    ) -> Iterator[dict[str, Any]]:
        # Page numbers are relative to page size. Shrinking the last page
        # would move its starting offset back into the previous results.
        rows = _collection(self, "documents", min(page_size, limit))
        for item in islice(rows, limit):
            detail = self.get_document(item["id"], content_chars=content_chars)
            if _positive_id(detail.get("id")) != item["id"]:
                raise PaperlessApiError("Document detail does not match its listing. Retry the review.")
            yield detail

    def get_document(self, document_id: int, *, content_chars: int = 3500) -> dict[str, Any]:
        detail = self.request("GET", f"/api/documents/{document_id}/")
        content = " ".join(str(detail.get("content") or "").split())
        return {
            "id": detail.get("id"),
            "title": detail.get("title"),
            "original_filename": detail.get("original_file_name") or detail.get("original_filename"),
            "archive_filename": detail.get("archive_filename"),
            "created": detail.get("created"),
            "modified": detail.get("modified"),
            "mime_type": detail.get("mime_type"),
            "page_count": detail.get("page_count"),
            "tags": detail.get("tags") or [],
            "document_type": detail.get("document_type"),
            "correspondent": detail.get("correspondent"),
            "content_excerpt": content[:content_chars],
        }

    def document_tag_ids(self, document_id: int) -> list[int]:
        detail = self.request("GET", f"/api/documents/{document_id}/", query={"fields": "id,tags"})
        if _positive_id(detail.get("id")) != document_id:
            raise PaperlessApiError("Tag response refers to a different document. Check the plan and archive.")
        return extract_tag_ids(detail.get("tags"))

    def list_tags(self) -> dict[str, int]:
        tags: dict[str, int] = {}
        for item in _collection(self, "tags", 100):
            name = item.get("name")
            if not isinstance(name, str) or not name.strip() or name in tags:
                raise PaperlessApiError("Missing or ambiguous tag name. Check the tag list before retrying.")
            tags[name] = item["id"]
        return tags

    def create_tag(self, name: str) -> int:
        payload = self.request("POST", "/api/tags/", body={"name": name})
        if payload.get("name", name) != name:
            raise PaperlessApiError("Paperless returned a different tag name. Check the created tag.")
        return _positive_id(payload.get("id"))

    def patch_document_tags(self, document_id: int, tag_ids: list[int]) -> None:
        self.request("PATCH", f"/api/documents/{document_id}/", body={"tags": tag_ids})


def _positive_id(value: Any) -> int:
    if type(value) is not int or value <= 0:
        raise PaperlessApiError("Paperless returned a missing or invalid object ID.")
    return value


def _collection(client: PaperlessClient, resource: str, page_size: int) -> Iterator[dict[str, Any]]:
    """Walk Paperless page numbers, checking coverage before yielding each page."""
    seen: set[int] = set()
    last_id = 0
    expected = None
    page = 1
    while True:
        query: dict[str, Any] = {"page": page, "page_size": page_size}
        if resource == "documents":
            query["ordering"] = "id"
            query["fields"] = "id"
        payload = client.request("GET", f"/api/{resource}/", query=query)
        count, rows = payload.get("count"), payload.get("results")
        if type(count) is not int or count < 0 or not isinstance(rows, list) or "next" not in payload:
            raise PaperlessApiError(f"Incomplete {resource} page {page}. Check the Paperless API response.")
        if expected is not None and count != expected:
            raise PaperlessApiError(f"The {resource} count changed during pagination. Retry on a stable archive.")
        expected = count
        for item in rows:
            if not isinstance(item, dict):
                raise PaperlessApiError(f"Invalid item on {resource} page {page}.")
            item_id = _positive_id(item.get("id"))
            if item_id in seen or (resource == "documents" and item_id <= last_id):
                raise PaperlessApiError(f"Repeated or out-of-order {resource} on page {page}. Retry the request.")
            seen.add(item_id)
            last_id = item_id
        more = payload["next"] is not None
        if (not rows and count) or len(seen) > count or more != (len(seen) < count):
            raise PaperlessApiError(f"Inconsistent coverage on {resource} page {page}. Retry the request.")
        yield from rows
        if not more:
            return
        page += 1


def extract_tag_ids(value: Any) -> list[int]:
    # Missing information must never be interpreted as an empty set. A tag
    # update supplies the entire list, including tags created by other users.
    if not isinstance(value, list):
        raise PaperlessApiError("Paperless did not return a complete document tag list.")
    return [_positive_id(item.get("id") if isinstance(item, dict) else item) for item in value]
