"""Read a fictional, page-numbered Paperless archive without contacting a server."""

from __future__ import annotations

from typing import Any

import pytest

from paperless_review_companion.client import PaperlessApiError, PaperlessClient


class Archive(PaperlessClient):
    def __init__(self, total=130, cap=1000):
        self.total = total
        self.cap = cap
        self.queries = []
        self.details = []

    def request(self, method: str, path: str, *, query=None, **kwargs: Any) -> dict:
        assert method == "GET"
        if query is None:
            doc_id = int(path.split("/")[-2])
            self.details.append(doc_id)
            return {"id": doc_id, "tags": []}
        page = query["page"]
        size = min(self.cap, query["page_size"])
        self.queries.append((page, query["page_size"]))
        assert path in ("/api/documents/", "/api/tags/")
        if path == "/api/documents/":
            assert query["ordering"] == "id"
            assert query["fields"] == "id"
        start = (page - 1) * size
        if page > 1 and start >= self.total:
            raise AssertionError("requested a page after the last")
        end = min(self.total, start + size)
        return {
            "count": self.total,
            "next": "/next" if end < self.total else None,
            "results": [{"id": i, "name": f"Label {i}"} for i in range(start + 1, end + 1)],
        }


@pytest.mark.parametrize(
    ("total", "limit", "size", "cap"),
    [
        (250, 51, 50, 500),
        (250, 60, 50, 500),
        (250, 107, 50, 500),
        (53, 70, 50, 500),
        (0, 4, 50, 500),
        (9, 300, 50, 500),
        (200, 100, 50, 500),
        (200, 60, 50, 9),
        (200, 10, 50, 4),
        (101, 51, 1, 1),
    ],
)
def test_review_has_distinct_ids_and_never_fetches_past_the_last_page(total, limit, size, cap):
    archive = Archive(total, cap)
    ids = [item["id"] for item in archive.iter_documents(limit=limit, page_size=size)]
    assert archive.details == ids == list(range(1, min(total, limit) + 1))
    assert {n for _, n in archive.queries} == {min(size, limit)}


def test_all_tag_pages_are_read_once():
    archive = Archive(207)
    assert archive.list_tags() == {f"Label {i}": i for i in range(1, 208)}
    assert archive.queries == [(1, 100), (2, 100), (3, 100)]
    assert not archive.details


@pytest.mark.parametrize("kind", ["documents", "tags"])
@pytest.mark.parametrize("problem", ["duplicate", "empty", "skipped", "bad-id", "changed", "missing-count"])
def test_reject_incomplete_or_inconsistent_page_sequences(kind, problem):
    class Broken(Archive):
        def request(self, method, path, *, query=None, **kwargs):
            response = super().request(method, path, query=query)
            if query is None or query["page"] != 2:
                return response
            if problem == "duplicate":
                response["results"][0]["id"] = 1
            elif problem == "empty":
                response["results"] = []
            elif problem == "skipped":
                response["next"] = None
            elif problem == "bad-id":
                response["results"][0]["id"] = True
            elif problem == "changed":
                response["count"] += 3
            elif problem == "missing-count":
                del response["count"]
            return response

    archive = Broken(total=201)
    with pytest.raises(PaperlessApiError):
        if kind == "documents":
            list(archive.iter_documents(limit=201, page_size=100))
        else:
            archive.list_tags()


@pytest.mark.parametrize("kind", ["wrong-document", "ambiguous-name", "wrong-order"])
def test_mismatched_details_and_ambiguous_tag_names_are_rejected(kind):
    class Wrong(Archive):
        def request(self, method, path, *, query=None, **kwargs):
            response = super().request(method, path, query=query)
            if query is None:
                if kind == "wrong-document":
                    response["id"] = 999
            elif kind == "ambiguous-name":
                response["results"][1]["name"] = "Label 1"
            elif kind == "wrong-order":
                response["results"].reverse()
            return response

    archive = Wrong(3)
    with pytest.raises(PaperlessApiError):
        if kind == "ambiguous-name":
            archive.list_tags()
        else:
            list(archive.iter_documents(limit=3))


def test_a_failed_second_page_cannot_append_a_partial_batch(monkeypatch, tmp_path, capsys):
    from paperless_review_companion import cli

    class MovingArchive(Archive):
        def request(self, method, path, *, query=None, **kwargs):
            response = super().request(method, path, query=query)
            if query and query["page"] == 2:
                response["count"] += 1
            return response

    archive = MovingArchive()
    monkeypatch.setattr(cli, "PaperlessClient", lambda *args, **kwargs: archive)
    monkeypatch.setattr(cli, "review_document", lambda *args, **kwargs: pytest.fail("unexpected classification"))
    out = tmp_path / "review.jsonl"
    before = b'{"earlier":true}\n'
    out.write_bytes(before)
    status = cli.main(
        [
            "review",
            "--rules-only",
            "--limit",
            "51",
            "--output",
            str(out),
            "--paperless-url",
            "http://127.0.0.1",
            "--paperless-token",
            "fixture",
        ]
    )
    assert status == 1 and "count changed" in capsys.readouterr().err
    assert archive.details == list(range(1, 51))
    assert out.read_bytes() == before
