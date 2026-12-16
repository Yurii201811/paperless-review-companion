# Compare saved reviews against human labels

A [Paperless user considering a model upgrade](https://www.reddit.com/r/Paperlessngx/comments/1ydn07h/is_qwen_4_worth_upgrading_to_for_paperlessai_or/) wanted to check existing tags and messy OCR before switching. A useful test starts with examples you have already checked. Which decisions get better? Which documents need a second look?

The `compare` command reads three local JSONL files. It needs neither a running model nor access to an archive. It never creates a write-back plan.

## Try the five-document example

From the repository root after [installation](../README.md#quick-demo), run the following commands.

```bash
paperless-review review --rules-only \
  --input sample_data/demo_documents.jsonl --output review/demo-review.jsonl

paperless-review compare review/demo-review.jsonl sample_data/demo_candidate.jsonl \
  --reference sample_data/demo_reference.jsonl
```

The first command runs the real classifier on [fictional documents](../sample_data/demo_documents.jsonl). The second compares it with a [handmade candidate](../sample_data/demo_candidate.jsonl) and a [separate answer key](../sample_data/demo_reference.jsonl). The candidate illustrates a trade-off. It does not measure any particular model.

| Document | Baseline | Candidate | What to investigate |
| --- | --- | --- | --- |
| 2 | Passport | Appointment confirmation | A letter about a passport appointment is different from the passport itself. The candidate fixes this. |
| 3 | Course material | Course material with an action flag | The notes have no task. The candidate adds an unnecessary alert. |
| 5 | Image, review requested | Image, review requested | Both match the label. The screenshot has no OCR text, so both still request review. |

Both runs get four documents exactly right. The gain on document 2 does not cancel the regression on document 3. The report therefore ends with **Regression check failed**. Without `--check` the command returns success when the report is produced.

## Review a comparison in the browser

Use the same inputs to create a single HTML file.

```bash
paperless-review compare review/demo-review.jsonl sample_data/demo_candidate.jsonl \
  --reference sample_data/demo_reference.jsonl \
  --format html --output review/comparison.html
```

Open the saved file directly in a browser. It has no scripts, remote fonts or other external dependencies. For up to twelve labelled documents, the marks follow document ID order. Larger batches and summaries show the fraction of all labelled documents that match exactly. Check **Run totals** for missing or unscored predictions.

Use **Tab** to reach the filters and the arrow keys to switch between them. **Regressed** shows new field errors. **Improved** shows corrections. One document can appear in both groups. **Manual review** includes flags from either run. If a paired document first needs review in the candidate, **New review** isolates it. **Unpaired** lists cases where a fair comparison was impossible.

For more than twelve documents, select **Jump to run totals** after the filters to skip the list. **Back to filters** returns to the selected group. The links stay inside the file and keep the filter in place.

Filters only change the screen. **Print includes every document.** To omit IDs and individual tag values from the file itself, add `--summary-only` and write to a separate filename. Keep even the summary private when a small sample might identify someone.

## Set up a private comparison

1. **Freeze one export.** Pick a representative sample from one archive. Include weak scans, similar document types and cases where an action is easy to miss. Check that pre-existing tags in the model input do not give away the answers you intend to test.
2. **Prepare the reference by hand.** Use one JSON object per line and one unique positive integer ID per document. Decide the expected labels before inspecting the two predictions. Use [the sample reference](../sample_data/demo_reference.jsonl) as a starting point.
3. **Keep the two runs separate.** Classify the same export under each configuration with `review --input`. Choose fresh output paths, set `--limit` to cover the whole sample and record the model versions and settings privately. The review command defaults to ten documents and appends to its output. Comparison uses the last row for each ID, even when it failed.
4. **Compare locally.** Investigate each lost match, failed prediction or change in manual-review workload before deciding whether to switch. Keep a separate set of unseen examples if you tune your prompt on these cases.

A reference row contains exactly these five fields.

```json
{"document_id": 1, "primary_category": "finance_tax", "document_type": "invoice", "sensitivity": "sensitive", "action_needed": true}
```

Use the [category and sensitivity labels](../src/paperless_review_companion/constants.py) from the project. Use a known lowercase document type of up to 64 characters with ASCII letters, digits, hyphens and internal underscores. Use a JSON boolean for `action_needed`. Exclude documents you cannot yet label reliably. The tool cannot verify who reviewed an answer key or whether an ID belongs to the right archive.

## What the report means

The [tag planner](../src/paperless_review_companion/writeback.py) derives controlled tags from category, type, sensitivity and the action flag. Comparison scores these four decisions. Fixed tags such as `ai_review:no_delete` would inflate agreement. Those markers and the manual-review flag are excluded from label matching. The report omits the common `ai_review:` prefix.

- **Scored** counts usable predictions on each side. **Exact** counts documents matching all four decisions. Read those counts alongside the number of labelled documents and the number of pairs.
- **Missed tags** were expected but absent. **Unexpected tags** were present but not expected. One wrong type can produce both a miss and an extra tag.
- **Gained** and **lost** name fields that became correct or incorrect on comparable documents. A document can register both. A field that stays wrong on both runs contributes to neither count.
- **Needs review** counts scored rows with confidence below 0.75, an explicit manual-review request, an unknown or missing type, or a recommendation against keeping the document. Exact matches can still need review.
- **Unlabelled** counts unique IDs outside the reference. They are excluded from scoring.
- **Missing**, **model error**, **parse error**, **invalid review** and **ID mismatch** prevent scoring on the affected side. The other side can still score. If the saved `document` objects differ for the same ID, **input changed** excludes both sides. JSON object key order can differ. Modified OCR text, metadata or tag lists count as changes.

The comparison evaluates the normalized manifest. It cannot recover raw model errors that normalization already replaced with defaults. It does not grade free-form `suggested_tags`, correspondents, OCR quality or summaries. Compare results only within the labelled sample. A passing check cannot establish that the model is generally accurate or authorize any archive changes.

## Use the check in a script

```bash
paperless-review compare review/baseline.jsonl review/candidate.jsonl \
  --reference review/reference.jsonl --format json --summary-only \
  --output review/comparison.json --check
```

| Exit code | Meaning |
| --- | --- |
| 0 | The report was produced. If `--check` was set, there was no new loss or new review flag and all labelled IDs were paired. |
| 1 | An input, schema or output error prevented comparison. |
| 2 | The command-line arguments were invalid. |
| 3 | With `--check`, at least one labelled ID could not be paired, a previously correct field became wrong, or a document now needs review. The report is still available. |

Markdown is the default. All three formats include document IDs and changed labels unless you use `--summary-only`. The exit codes are the same across formats. Keep all three inputs and outputs [private](privacy.md). Only use fictional data in public CI.

## Related tools

[Zettelrobbe Manual Tagging](https://zettelrob.be/features/manual-tagging/) lets you inspect a proposed classification for a document. [The paperless-ai benchmark](https://github.com/guillermo/paperless-ai#model-benchmark) compares live model runs on the same inputs. Use this command when you already have two Paperless Review Companion manifests and want to test their controlled tags against a reviewed answer key.
