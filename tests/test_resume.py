from __future__ import annotations

import io
import json
import socket
from pathlib import Path

import pytest

from paperless_review_companion import cli, resume, review
from paperless_review_companion.manifest import append_jsonl, latest_by_document, load_jsonl, write_jsonl
from paperless_review_companion.writeback import plan_rows


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def reject(*args, **kwargs):
        pytest.fail("Resume tests must never access an external service")

    monkeypatch.setattr(cli, "PaperlessClient", reject)
    monkeypatch.setattr(socket, "create_connection", reject)
    monkeypatch.setattr(review, "_open_ollama_request", reject)


@pytest.fixture
def batch(tmp_path):
    source, output = tmp_path / "input.jsonl", tmp_path / "review" / "results.jsonl"
    write_jsonl(source, [
        {"id": i, "title": f"Invoice {i}", "content_excerpt": "Amount due.", "tags": [1]}
        for i in (1, 2, 3)
    ])
    args = ["review", "--input", str(source), "--output", str(output), "--resume"]
    return source, output, args


def ids(path):
    return [row["document"]["id"] for row in load_jsonl(path)]


def test_resume_saves_every_result_and_skips_completed_work_after_ctrl_c(batch, monkeypatch, capsys):
    source, output, args = batch
    calls = []

    def interrupt(document, **kwargs):
        calls.append(document["id"])
        if calls == [1, 2]:
            assert ids(output) == [1]
            raise KeyboardInterrupt
        return review.rules_review(document)

    monkeypatch.setattr(review, "ollama_review", interrupt)
    assert cli.main(args) == 130
    prefix = output.read_bytes()
    assert cli.main([*args, "--limit", "1"]) == 0
    assert ids(output) == [1, 2]
    assert cli.main(args) == 0
    assert calls == [1, 2, 2, 3]
    assert ids(output) == [1, 2, 3]
    assert output.read_bytes().startswith(prefix)
    before = output.read_bytes()
    capsys.readouterr()
    assert cli.main(args) == 0
    assert "completed 0, skipped 3, failed or incomplete 0, remaining 0" in capsys.readouterr().out
    assert calls == [1, 2, 2, 3]
    assert output.read_bytes() == before
    assert ids(output) == [doc["id"] for doc in load_jsonl(source)]


def test_plain_review_preserves_append_behavior_and_old_rows_are_reprocessed_once(batch):
    _, output, args = batch
    plain = [*args[:-1], "--rules-only", "--limit", "2"]
    assert cli.main(plain) == cli.main(plain) == 0
    assert ids(output) == [1, 2, 1, 2]
    assert all("checkpoint" not in row for row in load_jsonl(output))
    prefix = output.read_bytes()
    assert cli.main([*args, "--rules-only"]) == 0
    assert output.read_bytes().startswith(prefix)
    assert sorted(ids(output)[4:]) == [1, 2, 3]
    assert cli.main([*args, "--rules-only"]) == 0
    assert len(load_jsonl(output)) == 7
    assert len(plan_rows(latest_by_document(load_jsonl(output)))) == 3


def test_resume_rechecks_legacy_rules_once(batch):
    source, output, args = batch
    document = {"id": 1, "title": "Private meeting notes"}
    write_jsonl(source, [document])
    legacy = review.review_document(document, rules_only=True)
    legacy["checkpoint"] = resume._checkpoint(legacy, ("rules",))
    write_jsonl(output, [legacy])

    assert cli.main([*args, "--rules-only"]) == 0
    assert cli.main([*args, "--rules-only"]) == 0
    original, corrected = load_jsonl(output)
    assert original == legacy
    assert corrected["review"]["primary_category"] == "work_product"


def test_rules_only_demo_checkpoints_a_complete_low_confidence_review(tmp_path, capsys):
    source = Path(__file__).resolve().parents[1] / "sample_data" / "demo_documents.jsonl"
    output = tmp_path / "demo.jsonl"
    args = ["review", "--input", str(source), "--resume", "--rules-only", "--output", str(output), "--limit", "2"]
    for pending in (3, 1, 0, 0):
        assert cli.main(args) == 0
        assert f"remaining {pending}" in capsys.readouterr().out
    assert ids(output) == [1, 2, 3, 4, 5]
    assert load_jsonl(output)[-1]["review"]["needs_manual_review"]
    assert not plan_rows(load_jsonl(output))[-1]["safe_to_apply"]


def test_recheck_changed_document_and_changed_result_even_with_same_id(batch):
    source, output, args = batch
    rules = [*args, "--rules-only"]
    assert cli.main(rules) == 0
    documents = load_jsonl(source)
    documents[0]["content_excerpt"] = "Updated OCR"
    documents[1]["tags"] = [True]  # Python equality would silently treat True as 1.
    documents[2] = {"document": dict(reversed(list(documents[2].items())))}
    source.write_text("".join(json.dumps(doc) + "\n" for doc in documents))
    assert cli.main(rules) == 0
    assert ids(output) == [1, 2, 3, 1, 2]
    edited = load_jsonl(output)[-1]
    edited["review"]["summary"] = "Manually altered result"
    append_jsonl(output, [edited])
    assert cli.main(rules) == 0
    assert ids(output)[-2:] == [2, 2]
    assert load_jsonl(output)[-1]["review"]["summary"] != edited["review"]["summary"]


def test_version_mode_model_and_endpoint_are_bound_to_the_saved_review(batch, monkeypatch):
    _, output, args = batch
    calls = []

    def model(document, **kwargs):
        calls.append(document["id"])
        return review.rules_review(document)

    monkeypatch.setattr(review, "ollama_review", model)
    assert cli.main([*args, "--rules-only"]) == 0
    assert not calls
    assert cli.main(args) == 0
    assert cli.main([*args, "--timeout", "500"]) == 0
    assert len(calls) == 3
    args += ["--model", "other-model"]
    assert cli.main(args) == 0
    assert len(calls) == 6
    args += ["--ollama-url", "http://localhost:1234/other-endpoint"]
    assert cli.main(args) == cli.main(args) == 0
    assert len(calls) == 9
    assert "other-endpoint" not in output.read_text()
    monkeypatch.setattr(resume, "CHECKPOINT_VERSION", "future")
    assert cli.main(args) == 0
    assert len(calls) == 12
    assert cli.main([*args, "--rules-only"]) == 0
    assert len(load_jsonl(output)) == 18


@pytest.mark.parametrize("broken", [
    {"document_id": True}, {"document_id": 999}, {"parse_error": True},
    {"status": "failed"}, {"error": "synthetic model failure"},
    {"summary": None}, {"suggested_tags": []}, {"action_needed": "false"},
    {"confidence": True}, {"confidence": 1.1}, {"primary_category": "invented"},
    {"sensitivity": "invalid"}, {"document_type": " "}, {"keep_in_paperless": 1},
    {"key_dates": "2027-01-01"}, {"correspondent_or_source": []}, {"action_reason": True},
    {"suggested_tags": ["???", "a", "b"]},
])
def test_incomplete_raw_result_cannot_be_hidden_by_normalization(batch, monkeypatch, broken):
    _, output, args = batch

    def partial(document, **kwargs):
        valid = review.rules_review(document)
        return {**valid, **broken} if document["id"] == 1 else valid

    monkeypatch.setattr(review, "ollama_review", partial)
    assert cli.main(args) == 1
    first = load_jsonl(output)[0]
    assert first["status"] == "incomplete" and "checkpoint" not in first
    assert first["review"]["needs_manual_review"]
    assert not plan_rows([first])[0]["safe_to_apply"]
    monkeypatch.setattr(review, "ollama_review", lambda doc, **kw: review.rules_review(doc))
    assert cli.main(args) == 0
    assert ids(output) == [1, 2, 3, 1]


@pytest.mark.parametrize("failure", [
    "missing_done", "partial", "length", "error", "duplicate", "missing_field", "invalid_json",
])
def test_model_response_must_be_complete_before_checkpointing(batch, monkeypatch, failure):
    source, output, args = batch
    document = load_jsonl(source)[0]
    write_jsonl(source, [document])
    valid = review.rules_review(document)
    raw = json.dumps(valid)
    success = {"done": True, "done_reason": "stop", "response": raw}
    broken = {
        "missing_done": {"response": raw},
        "partial": {**success, "done": False},
        "length": {**success, "done_reason": "length"},
        "error": {**success, "error": "synthetic failure"},
        "duplicate": {**success, "response": '{"document_id":2,' + raw[1:]},
        "missing_field": {**success, "response": json.dumps({k: v for k, v in valid.items() if k != "key_dates"})},
        "invalid_json": {**success, "response": raw[:-1]},
    }[failure]
    responses = iter([broken, success])

    def fake_ollama(request, **kwargs):
        return io.BytesIO(json.dumps(next(responses)).encode())

    monkeypatch.setattr(review, "_open_ollama_request", fake_ollama)
    assert cli.main(args) == 1
    assert cli.main(args) == cli.main(args) == 0
    failed, complete = load_jsonl(output)
    assert failed["status"] != "reviewed" and "checkpoint" not in failed
    assert not plan_rows([failed])[0]["safe_to_apply"]
    assert complete["status"] == "reviewed" and "checkpoint" in complete


def test_manifest_change_during_inference_preserves_other_writers_data(batch, monkeypatch, capsys):
    _, output, args = batch
    other = {"document": {"id": 3}, "status": "model_error"}

    def competing_writer(document, **kwargs):
        append_jsonl(output, [other])
        return review.rules_review(document)

    monkeypatch.setattr(review, "ollama_review", competing_writer)
    assert cli.main(args) == 1
    assert "Manifest changed" in capsys.readouterr().err
    assert load_jsonl(output) == [other]


def test_new_documents_progress_before_retries_and_latest_failure_wins(batch, monkeypatch):
    source, output, args = batch

    def fail_first(doc, **kwargs):
        if doc["id"] == 1:
            raise TimeoutError("Synthetic timeout")
        return review.rules_review(doc)

    monkeypatch.setattr(review, "ollama_review", fail_first)
    for status in (1, 0, 0, 1):
        assert cli.main([*args, "--limit", "1"]) == status
    assert ids(output) == [1, 2, 3, 1]
    rows = load_jsonl(output)
    assert rows[0]["status"] == "model_error" and "checkpoint" not in rows[0]
    # A legacy failed attempt must override a valid earlier checkpoint.
    append_jsonl(output, [{"document": load_jsonl(source)[1], "status": "model_error"}])
    monkeypatch.setattr(review, "ollama_review", lambda doc, **kw: review.rules_review(doc))
    assert cli.main(args) == 0
    assert ids(output)[-2:] == [1, 2]
    assert cli.main(args) == 0
    assert len(ids(output)) == 7


@pytest.mark.parametrize("bad", [
    b'{"id":true}', b'{"id":0}', b'{"id":"1"}', b'{"id":-1}', b'{"id":2.0}', b'[]',
    b'{"id":12,"id":13}', b'{"id":12,"tags":{"a":1,"a":2}}', b'{"id":1,"x":NaN}',
    b'{"id":22,"x":1e500}', b'{"id":1,"document":{"id":2}}', b'{"id":', b'\xff',
    b'{"id":4,"document_id":2}', b'{"document":{"id":4},"document_id":true}',
])
def test_invalid_input_outside_limit_stops_before_processing(batch, bad):
    source, output, args = batch
    source.write_bytes(source.read_bytes() + bad)
    assert cli.main([*args, "--limit", "1"]) == 1
    assert not output.exists()


@pytest.mark.parametrize("tail", [
    b'{"document":{"id":4}}', b'{"document":{"id":true}}', b'{"document":{"id":3,"id":1}}',
    b'{"document":{"id":', b'{"review":"\xc3', b'null', b'{}',
    b'{"document":{"id":3},"document_id":2}',
])
def test_bad_or_unrelated_manifest_tail_is_preserved_before_any_calls(batch, tail):
    _, output, args = batch
    assert cli.main([*args, "--rules-only", "--limit", "1"]) == 0
    for_retry = output.read_bytes() + tail
    output.write_bytes(for_retry)
    assert cli.main(args) == 1
    assert output.read_bytes() == for_retry


def test_complete_final_row_without_line_break_stays_intact(batch):
    _, output, args = batch
    args += ["--rules-only"]
    assert cli.main([*args, "--limit", "1"]) == 0
    first = output.read_bytes().rstrip(b"\n")
    output.write_bytes(first)
    assert cli.main(args) == 0
    assert output.read_bytes().startswith(first + b"\n")
    assert ids(output) == [1, 2, 3]


def test_reject_duplicate_export_ids_and_output_aliases(batch):
    source, _, args = batch
    alias = source.parent / "alias"
    alias.hardlink_to(source)
    before = source.read_bytes()
    for target in (source, alias, source.parent / "new" / ".." / source.name):
        assert cli.main([*args, "--output", str(target), "--rules-only"]) == 1
        assert source.read_bytes() == before
    append_jsonl(source, [{"document": {"id": 2, "title": "another"}}])
    assert cli.main([*args, "--rules-only"]) == 1


def test_resume_rejects_live_input_or_missing_endpoint_consent(batch, capsys):
    source, output, args = batch
    assert cli.main(["review", "--resume", "--output", str(output)]) == 1
    assert cli.main([*args, "--paperless-url", "http://localhost:8000"]) == 1
    source.unlink()
    assert cli.main([*args, "--ollama-url", "https://example.test"]) == 1
    assert "Refusing a non-loopback" in capsys.readouterr().err
    assert not output.exists()
