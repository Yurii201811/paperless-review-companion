"""The in-memory archive records every API call. No Paperless server is used."""

from __future__ import annotations

import json
from copy import deepcopy

import pytest

from paperless_review_companion import cli
from paperless_review_companion.client import PaperlessApiError, PaperlessClient
from paperless_review_companion.writeback import apply_tag_plan, plan_rows


def plan(*ids):
    return plan_rows(
        [
            {
                "status": "reviewed",
                "document": {"id": doc_id, "title": "Private example"},
                "review": {
                    "primary_category": "finance_tax",
                    "sensitivity": "sensitive",
                    "document_type": "invoice",
                    "confidence": 0.91,
                    "action_needed": True,
                    "keep_in_paperless": True,
                },
            }
            for doc_id in ids
        ]
    )


class MemoryArchive(PaperlessClient):
    def __init__(self):
        self.calls = []
        self.names = {}
        self.links = {8: [77, {"id": 78}], 9: []}
        self.drop = None
        self.fail_readback = False
        self.wrong_id = False

    def request(self, method, path, *, query=None, body=None):
        self.calls.append((method, path, body))
        if path == "/api/tags/":
            if method == "GET":
                items = [{"name": k, "id": v} for k, v in self.names.items()]
                size = query["page_size"]
                end = query["page"] * size
                return {
                    "count": len(items),
                    "next": "/next" if end < len(items) else None,
                    "results": items[end - size : end],
                }
            assert method == "POST"
            name = body["name"]
            self.names[name] = len(self.names) + 101
            return {"name": name, "id": self.names[name]}
        doc_id = int(path.split("/")[-2])
        if method == "GET":
            assert query == {"fields": "id,tags"}
            if self.fail_readback and any(call[0] == "PATCH" for call in self.calls):
                raise PaperlessApiError("temporary failure")
            return {"id": 999 if self.wrong_id else doc_id, "tags": self.links[doc_id]}
        assert method == "PATCH"
        assert set(body) == {"tags"}
        self.links[doc_id] = [n for n in body["tags"] if n != self.drop]
        return {"id": doc_id, "tags": body["tags"]}


@pytest.fixture
def archive(monkeypatch):
    monkeypatch.setenv("PAPERLESS_REVIEW_APPLY", "YES")
    return MemoryArchive()


def test_apply_preserves_existing_tags_and_rerun_makes_no_changes(archive):
    proposed = plan(8, 9)
    first = apply_tag_plan(archive, proposed, apply=True, yes=True)
    assert not first["blocked"]
    assert first["patched_documents"] == first["verified_documents"] == 2
    assert sorted(archive.links[8]) == [77, 78, *sorted(archive.names.values())]
    assert set(archive.links[9]) == set(archive.names.values())
    archive.calls.clear()
    second = apply_tag_plan(archive, proposed, apply=True, yes=True)
    assert not second["blocked"]
    assert second["patched_documents"] == second["created_tags"] == 0
    assert second["verified_documents"] == second["unchanged_documents"] == 2
    assert all(method == "GET" for method, *_ in archive.calls)


@pytest.mark.parametrize("drop", [77, 101])
def test_disappearing_original_or_new_link_stops_before_the_next_document(archive, drop):
    archive.drop = drop
    result = apply_tag_plan(archive, plan(8, 9), apply=True, yes=True)
    assert result["blocked"]
    assert result["patched_documents"] == result["verified_documents"] == 0
    assert result["created_tags"] > 0
    assert "document 8" in result["failures"][0]
    assert "check-tags" in result["failures"][0]
    assert not archive.links[9]
    assert sum(method == "PATCH" for method, *_ in archive.calls) == 1


def test_interrupted_readback_does_not_claim_success_or_retry_the_patch(archive):
    archive.fail_readback = True
    result = apply_tag_plan(archive, plan(8, 9), apply=True, yes=True)
    assert result["blocked"]
    assert "document 8" in result["failures"][0]
    assert result["patched_documents"] == 0
    assert sum(method == "PATCH" for method, *_ in archive.calls) == 1
    assert archive.links[9] == []


@pytest.mark.parametrize("tags", [None, False, {}, [False], [77, "78"], [0], [-1], [{}], [{"id": "78"}]])
def test_incomplete_tags_are_never_treated_as_empty(archive, tags):
    archive.links[9] = tags
    result = apply_tag_plan(archive, plan(8, 9), apply=True, yes=True)
    assert result["blocked"]
    assert all(method == "GET" for method, *_ in archive.calls)


def test_mismatched_document_is_refused_before_writing(archive):
    archive.wrong_id = True
    assert apply_tag_plan(archive, plan(8), apply=True, yes=True)["blocked"]
    assert all(method == "GET" for method, *_ in archive.calls)


def test_dry_run_and_missing_confirmation_stay_read_only(archive):
    assert apply_tag_plan(archive, plan(8), apply=True, yes=False)["blocked"]
    assert not archive.calls
    assert not apply_tag_plan(archive, plan(8), apply=False, yes=True)["blocked"]
    assert all(method == "GET" for method, *_ in archive.calls)


def test_repeated_document_ids_do_not_lead_to_two_applications(archive):
    r = apply_tag_plan(archive, plan(8, 8), apply=True, yes=True)
    assert r["blocked"] and "duplicate" in r["failures"][0]
    assert archive.calls == []


def test_tag_added_between_reads_stops_this_document(archive, monkeypatch):
    original = MemoryArchive.document_tag_ids
    calls = 0

    def changed(client, doc_id):
        nonlocal calls
        calls += 1
        if calls == 2:
            client.links[doc_id].append(999)
        return original(client, doc_id)

    monkeypatch.setattr(MemoryArchive, "document_tag_ids", changed)
    result = apply_tag_plan(archive, plan(8), apply=True, yes=True)
    assert result["blocked"]
    assert "Tags changed" in result["failures"][0]
    assert all(call[0] != "PATCH" for call in archive.calls)
    assert 999 in archive.links[8]


def test_dry_run_counts_only_missing_links(archive):
    proposed = plan(8, 9)
    wanted = proposed[0]["tags_to_add"]
    archive.names.update({name: i for i, name in enumerate(wanted, 100)})
    archive.links[8] = list(archive.names.values())
    archive.links[9] = archive.links[8][:-1]
    before = deepcopy(archive.links)
    result = apply_tag_plan(archive, proposed, apply=False, yes=False)
    assert not result["blocked"]
    assert result["tags_to_create"] == 0
    assert result["tag_links_to_add"] == 1
    assert result["unchanged_documents"] == 1
    assert result["verified_documents"] == 1
    assert result["patched_documents"] == 0
    assert archive.links == before
    assert all(method == "GET" for method, *_ in archive.calls)


@pytest.fixture
def run_check(archive, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cli, "_archive_client", lambda args: archive)
    source = tmp_path / "approved.jsonl"

    def run(proposed, *extra):
        source.write_text("".join(json.dumps(row) + "\n" for row in proposed), encoding="utf-8")
        before = source.read_bytes()
        saved = deepcopy(archive.links)
        archive.calls.clear()
        code = cli.main(["check-tags", str(source), *extra])
        assert source.read_bytes() == before
        assert archive.links == saved
        assert all(method == "GET" for method, *_ in archive.calls)
        return code, capsys.readouterr()

    return run


def test_check_tags_reports_missing_required_tags_but_allows_unrelated_tags(archive, run_check):
    proposed = plan(8, 9)
    tags = proposed[0]["tags_to_add"]
    # A planned name may occur only on a later page.
    archive.names.update({f"Other {i}": i for i in range(1, 101)})
    archive.names.update({name: i for i, name in enumerate(tags, 101)})
    code, full = run_check(proposed)
    assert code == 3
    assert "Private example" not in full.out
    assert json.loads(full.out)["missing"] == [{"document_id": 8, "tags": tags}, {"document_id": 9, "tags": tags}]
    assert len([c for c in archive.calls if c[1] == "/api/tags/"]) == 2
    required = [archive.names[name] for name in tags]
    archive.links[8].extend(required)
    archive.links[9] = required[:-1]
    code, full = run_check(proposed)
    report = json.loads(full.out)
    assert code == 3 and report["documents_checked"] == 2
    assert report["missing"] == [{"document_id": 9, "tags": [tags[-1]]}]
    code, summary = run_check(proposed, "--summary-only")
    assert code == 3
    assert json.loads(summary.out) == {
        "blocked": False,
        "check_passed": False,
        "documents_checked": 2,
        "documents_with_missing_tags": 1,
        "missing_tag_links": 1,
    }
    assert not summary.err
    archive.links[9] = required
    code, full = run_check(proposed)
    assert code == 0 and json.loads(full.out)["missing"] == []
    assert json.loads(full.out)["check_passed"]


def test_check_tags_uncreated_names_are_reported_without_creation(archive, run_check):
    proposed = plan(8)
    code, result = run_check(proposed)
    assert code == 3
    assert json.loads(result.out)["missing"][0]["tags"] == proposed[0]["tags_to_add"]
    assert archive.names == {}


def test_check_tags_never_probes_a_malformed_plan(archive, run_check):
    proposed = plan(8)
    proposed[0]["tags_to_add"] = ["private label"]
    code, result = run_check(proposed, "--summary-only")
    assert code == 1 and not archive.calls
    assert json.loads(result.out)["blocked"]
    assert "private label" not in result.out and "document 8" not in result.out


def test_check_tags_read_failure_is_not_a_clean_or_missing_result(archive, run_check):
    archive.links[9] = None
    code, result = run_check(plan(8, 9), "--summary-only")
    assert code == 1 and not result.out
    assert "Could not verify" in result.err


def test_check_tags_does_not_accept_mutating_options(archive, run_check):
    with pytest.raises(SystemExit) as err:
        run_check(plan(8), "--apply", "--yes")
    assert err.value.code == 2 and not archive.calls
