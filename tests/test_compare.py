from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest

from paperless_review_companion import cli
from paperless_review_companion.compare import compare_reviews, render_comparison
from paperless_review_companion.compare_html import render_html
from paperless_review_companion.manifest import load_jsonl, write_jsonl
from paperless_review_companion.review import normalize_review

SAMPLES = Path(__file__).resolve().parents[1] / "sample_data"


def label(doc_id=1, **overrides):
    return {
        "document_id": doc_id,
        "primary_category": "finance_tax",
        "document_type": "invoice",
        "sensitivity": "sensitive",
        "action_needed": True,
        **overrides,
    }


def prediction(doc_id=1, **overrides):
    return {
        "status": "reviewed",
        "document": {"id": doc_id, "title": "Private title", "content_excerpt": "Private OCR"},
        "review": {
            **label(doc_id),
            "confidence": 0.9,
            "keep_in_paperless": True,
            "summary": "Private summary",
            "suggested_tags": ["private_suggestion"],
            **overrides,
        },
    }


def test_demo_exposes_regression_hidden_by_equal_totals(tmp_path, monkeypatch, capsys):
    def offline(*args, **kwargs):
        pytest.fail("No service or network access expected")

    monkeypatch.setattr(socket, "create_connection", offline)
    monkeypatch.setattr(cli, "PaperlessClient", offline)
    baseline = str(tmp_path / "baseline.jsonl")
    source = str(SAMPLES / "demo_documents.jsonl")
    assert cli.main(["review", "--input", source, "--output", baseline, "--rules-only"]) == 0
    monkeypatch.setattr(cli, "review_document", offline)
    args = [
        "compare", baseline, str(SAMPLES / "demo_candidate.jsonl"),
        "--reference", str(SAMPLES / "demo_reference.jsonl"),
    ]
    capsys.readouterr()
    assert cli.main(args) == 0
    text = capsys.readouterr().out
    assert "Paired 5 of 5" in text and "| Exact | 4 | 4 |" in text
    assert "| 2 | −type:appointment_confirmation, +type:passport | exact | type | — |" in text
    assert "| 3 | exact | +action_needed | — | action_needed |" in text
    assert "| 5 | exact (review) | exact (review)" in text
    assert "Regression check failed" in text
    assert cli.main([*args, "--check", "--format", "json", "--summary-only"]) == 3
    summary = json.loads(capsys.readouterr().out)
    assert "documents" not in summary and "appointment_confirmation" not in str(summary)
    assert summary["improved"] == summary["regressed"] == 1
    assert summary["baseline"]["scored"] == summary["candidate"]["scored"] == 5

    output = tmp_path / "nested" / "comparison.json"
    assert cli.main([*args, "--output", str(output), "--format", "json", "--check"]) == 3
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["documents"][1]["gained"] == ["type"]
    assert report["documents"][2]["lost"] == ["action_needed"]
    html = tmp_path / "comparison.html"
    assert cli.main([*args, "--output", str(html), "--format", "html", "--check"]) == 3
    page = html.read_text(encoding="utf-8")
    assert page == render_html(report)
    assert "Regression check failed" in page
    assert "Improved · type" in page and "Regressed · action flag" in page
    assert page.count('<i class="match">') == 8
    assert page.count('<i class="diff">') == 2
    del report["documents"]
    assert report == summary


def test_ignore_free_form_tags_and_never_echo_document_text():
    result = compare_reviews([prediction()], [prediction(suggested_tags=["not_a_controlled_tag"])], [label()])
    assert result["check_passed"]
    assert result["candidate"]["exact"] == 1
    for output in [json.dumps(result), render_comparison(result), render_html(result)]:
        assert "private" not in output.lower()
        assert "not_a_controlled_tag" not in output


def test_changed_and_missing_sources_stay_visible_without_credit_for_an_unpaired_result():
    changed = prediction(2)
    changed["document"]["content_excerpt"] = "Different OCR"
    result = compare_reviews(
        [prediction(1), prediction(2), prediction(8)],
        [changed, prediction(3), prediction(9), prediction(9)],
        [label(3), label(2), label(1)],
    )
    assert not result["check_passed"]
    assert result["paired"] == result["improved"] == result["regressed"] == 0
    for side in ["baseline", "candidate"]:
        stats = result[side]
        assert stats["exact"] == stats["scored"] == 1
        assert stats["missing"] == stats["input_changed"] == stats["unlabelled"] == 1
    assert [row["document_id"] for row in result["documents"]] == [1, 2, 3]
    assert "input changed" in render_comparison(result)
    assert "Different OCR" not in json.dumps(result)


def test_same_document_with_reordered_keys_is_paired_but_boolean_differs_from_one():
    original = prediction()
    original["document"]["page_count"] = 1
    changed = prediction()
    changed["document"] = dict(reversed(list(original["document"].items())))
    assert compare_reviews([original], [changed], [label()])["check_passed"]
    changed["document"]["page_count"] = True
    assert compare_reviews([original], [changed], [label()])["paired"] == 0


def test_latest_attempt_wins_even_when_it_fails():
    failed = prediction()
    failed["status"] = "model_error"
    result = compare_reviews([prediction()], [prediction(), failed], [label()])
    assert result["candidate"]["model_error"] == 1
    assert result["candidate"]["exact"] == 0
    assert result["paired"] == 0
    assert not result["check_passed"]


def test_gains_do_not_cancel_losses_in_one_document():
    result = compare_reviews(
        [prediction(document_type="note", action_needed=False)],
        [prediction(primary_category="other", sensitivity="internal")],
        [label()],
    )
    item = result["documents"][0]
    assert item["gained"] == ["action_needed", "type"]
    assert item["lost"] == ["category", "sensitivity"]
    assert item["candidate"]["missed"] == ["category:finance_tax", "sensitivity:sensitive"]
    assert item["candidate"]["unexpected"] == ["category:other", "sensitivity:internal"]
    assert result["improved"] == result["regressed"] == 1
    assert result["baseline"]["exact"] == result["candidate"]["exact"] == 0
    assert not result["check_passed"]


def test_normalized_parse_failure_is_not_scored_as_a_real_label():
    bad = prediction()
    bad["review"] = normalize_review({"parse_error": True, "raw_model_response": "private"}, bad["document"])
    result = compare_reviews([prediction()], [bad], [label()])
    assert result["candidate"]["parse_error"] == 1
    assert result["candidate"]["scored"] == 0
    assert "private" not in json.dumps(result)


def test_truncation_at_a_word_boundary_produces_a_valid_prediction():
    candidate = prediction(document_type="a" * 63 + " statement")
    candidate["review"] = normalize_review(candidate["review"], candidate["document"])
    truncated = "a" * 63 + "_"
    assert candidate["review"]["document_type"] == truncated
    result = compare_reviews([prediction()], [candidate], [label()])
    assert result["candidate"]["scored"] == 1
    assert result["documents"][0]["candidate"]["unexpected"] == [f"type:{truncated}"]
    with pytest.raises(ValueError, match="Invalid reference"):
        compare_reviews([], [], [label(document_type=truncated)])


@pytest.mark.parametrize("bad_id", [True, False, 0, -1, "1", 1.0, None])
def test_no_coercion_of_document_identifiers(bad_id):
    with pytest.raises(ValueError, match="document.id"):
        compare_reviews([prediction(bad_id), prediction()], [], [label()])
    with pytest.raises(ValueError, match="document_id"):
        compare_reviews([], [], [label(bad_id)])
    result = compare_reviews([prediction()], [prediction(document_id=bad_id)], [label()])
    assert result["candidate"]["id_mismatch"] == 1
    assert not result["check_passed"]


@pytest.mark.parametrize("bad_label", [
    {"primary_category": "invented"}, {"primary_category": []}, {"sensitivity": "Secret"},
    {"action_needed": "false"}, {"action_needed": 1}, {"document_type": "A note"},
    {"document_type": "note_"}, {"document_type": "a" * 65}, {"document_type": None},
])
def test_invalid_labels_are_rejected_for_references_and_counted_for_predictions(bad_label):
    with pytest.raises(ValueError, match="Invalid reference"):
        compare_reviews([], [], [label(**bad_label)])
    result = compare_reviews([prediction()], [prediction(**bad_label)], [label()])
    assert result["candidate"]["invalid_review"] == 1
    assert not result["check_passed"]


@pytest.mark.parametrize("bad_field", [
    {"confidence": "0.99"}, {"confidence": True}, {"confidence": float("nan")},
    {"confidence": -1}, {"confidence": 2}, {"keep_in_paperless": "true"},
    {"needs_manual_review": "false"}, {"parse_error": 0},
])
def test_malformed_reviews_do_not_pass_the_check(bad_field):
    result = compare_reviews([prediction()], [prediction(**bad_field)], [label()])
    assert result["candidate"]["invalid_review"] == 1
    assert not result["check_passed"]


@pytest.mark.parametrize("reference", [
    [], [label(), label()], [label(document_type="unknown")], [label(document_type="missing")],
    [label(extra=True)], [prediction()],
])
def test_reference_is_explicit_nonempty_and_unique(reference):
    with pytest.raises(ValueError, match="[Rr]eference"):
        compare_reviews([], [], reference)


@pytest.mark.parametrize("hold", [
    {"confidence": 0.74}, {"needs_manual_review": True}, {"keep_in_paperless": False},
])
def test_new_review_holds_are_separate_from_classification_quality(hold):
    previously = prediction(confidence=0.75)
    candidate = prediction(**hold)
    result = compare_reviews([previously], [candidate], [label()])
    assert result["candidate"]["exact"] == 1
    assert result["new_reviews"] == 1
    assert result["regressed"] == 0
    assert not result["check_passed"]
    assert compare_reviews([candidate], [candidate], [label()])["check_passed"]


def test_no_credit_for_missing_or_unknown_document_type():
    result = compare_reviews([prediction()], [prediction(document_type="unknown")], [label()])
    assert result["regressed"] == result["new_reviews"] == 1
    assert result["candidate"]["exact"] == 0


def test_duplicate_reference_error_does_not_disclose_an_id(tmp_path, capsys):
    manifest, reference = tmp_path / "reviews.jsonl", tmp_path / "labels.jsonl"
    write_jsonl(manifest, [prediction(894521)])
    write_jsonl(reference, [label(894521), label(894521)])
    args = ["compare", str(manifest), str(manifest), "--reference", str(reference), "--summary-only"]
    assert cli.main(args) == 1
    captured = capsys.readouterr()
    assert "894521" not in captured.out + captured.err
    assert "row 2" in captured.err


def test_cli_exit_status_and_input_protection(tmp_path, capsys):
    baseline, candidate, reference = [tmp_path / f"{p}.jsonl" for p in ("base", "new", "labels")]
    write_jsonl(baseline, [prediction(document_type="other")])
    write_jsonl(candidate, [prediction()])
    write_jsonl(reference, [label()])
    args = ["compare", str(baseline), str(candidate), "--reference", str(reference)]
    assert cli.main([*args, "--check", "--summary-only"]) == 0
    summary = capsys.readouterr().out
    assert "1 improved" in summary and "Document | Baseline" not in summary
    alias = tmp_path / "alias"
    alias.hardlink_to(candidate)
    indirect = tmp_path / "new" / ".." / candidate.name
    for path in [baseline, candidate, reference, alias, indirect]:
        assert cli.main([*args, "--output", str(path)]) == 1
        assert "separate" in capsys.readouterr().err
        assert cli.main([*args, "--format", "html", "--output", str(path)]) == 1
        assert "separate" in capsys.readouterr().err
    assert load_jsonl(candidate) == [prediction()]
    candidate.write_text("[]\n", encoding="utf-8")
    assert cli.main([*args, "--check"]) == 1
    assert "Expected a JSON object" in capsys.readouterr().err
    candidate.write_text("", encoding="utf-8")
    assert cli.main([*args, "--check"]) == 3
    assert "Paired 0 of 1" in capsys.readouterr().out


def test_html_summary_omits_rows_and_order_even_in_source(tmp_path, capsys):
    base, new, key = [tmp_path / f"private-{x}.jsonl" for x in ("base", "new", "key")]
    write_jsonl(base, [prediction(851009121, document_type="private_memo")])
    write_jsonl(new, [prediction(851009121, document_type="answer_key_type")])
    write_jsonl(key, [label(851009121, document_type="answer_key_type")])
    args = ["compare", str(base), str(new), "--reference", str(key), "--format", "html", "--check"]
    assert cli.main(args) == 0
    page = capsys.readouterr().out
    assert "Regression check passed" in page and "1 improvement" in page
    assert "Document 851009121" in page
    assert "type:private_memo" in page and "type:answer_key_type" in page
    assert "private-base" not in page and "Private OCR" not in page
    assert cli.main([*args, "--summary-only"]) == 0
    summary = capsys.readouterr().out
    assert "Summary only" in summary and "Regression check passed" in summary
    assert 'width:100.000%' in summary
    for value in ("851009121", "private_memo", "answer_key_type", "private-", "private ocr", "<fieldset", "<li ", 'class="marks"'):
        assert value not in summary.lower()


def test_html_mixed_outcome_survives_each_filter():
    page = render_html(compare_reviews(
        [prediction(document_type="note")],
        [prediction(action_needed=False, confidence=0.4)],
        [label()],
    ))
    assert '<li class="entry loss gain new manual">' in page
    assert "New manual review" in page
    assert "1 new review flag" in page
    assert "Regressed · action flag" in page and "Improved · type" in page
    assert '<label for="filter-new">New review <b>1</b>' in page
    assert 'id="filter-incomplete" disabled' in page
    assert "Regression check failed" in page


def test_html_unpaired_errors_remain_visible_without_raw_failure_details():
    before = [prediction(i) for i in range(1, 7)]
    after = [prediction(i) for i in range(1, 6)]
    after[0].update(status="model_error", error="private error text")
    after[1]["review"]["parse_error"] = True
    after[2]["review"]["document_id"] = 42
    after[3]["review"]["confidence"] = -1
    after[4]["document"]["title"] = "unrelated file"
    page = render_html(compare_reviews(before, after, [label(i) for i in range(1, 7)]))
    assert "6 unpaired documents" in page and "0 comparable pairs" in page
    assert page.count('class="entry incomplete"') == 6
    assert page.count('<i class="unscored">') == 7
    for reason in (
        "Model error", "Could not parse the response", "Document ID mismatch",
        "Invalid review", "Input changed", "Missing result",
    ):
        assert f'<th scope="row">{reason}</th>' in page
        assert f'<span class="muted">{reason}</span>' in page
    assert "private error text" not in page and "unrelated file" not in page


def test_html_is_standalone_and_escapes_display_values():
    report = compare_reviews([prediction()], [prediction()], [label()])
    # Exercise the output boundary even if a future taxonomy permits markup.
    report["documents"][0]["candidate"]["unexpected"] = ['type:<img src=x>&"']
    report["documents"][0]["lost"] = ["<script>"]
    page = render_html(report)
    assert "&lt;img src=x&gt;&amp;&quot;" in page
    assert "&lt;script&gt;" in page
    assert "default-src 'none'" in page and "@media print" in page
    for content in ("<script", "<img", "<iframe", "<form", "https:", "http:", "@import", "url("):
        assert content not in page.lower()


def test_html_large_batch_uses_aggregate_bars_and_keeps_details():
    labels = [label(i) for i in range(1, 21)]
    left = [prediction(row["document_id"]) for row in labels]
    page = render_html(compare_reviews(left, left[:-1], labels))
    assert 'class="marks"' not in page
    assert 'width:95.000%' in page and 'width:100.000%' in page
    assert "19 comparable pairs" in page and "1 unpaired document" in page
    assert page.count("<h3>Document ") == 20


def test_long_report_links_totals_and_filters_only_when_details_are_present():
    labels = [label(i) for i in range(1, 14)]
    rows = [prediction(key["document_id"]) for key in labels]
    report = compare_reviews(rows, rows, labels)
    detailed = render_html(report)
    assert detailed.count('href="#totals"') == detailed.count('href="#documents"') == 1
    assert detailed.index('id="filter-all"') < detailed.index('href="#totals"') < detailed.index('<ol ')
    assert detailed.index("Document 13") < detailed.index('id="totals"') < detailed.index('href="#documents"')
    for key in ("documents", "totals"):
        assert f'id="{key}" tabindex="-1"' in detailed
    short = render_html(compare_reviews(rows[:12], rows[:12], labels[:12]))
    del report["documents"]
    summary = render_html(report)
    for page in (summary, short):
        assert 'href="#totals"' not in page and 'href="#documents"' not in page
    for page in (detailed, summary, short):
        assert page.endswith("\n") and all(s == s.rstrip() for s in page.splitlines())
