# Resume reviews of a local export

Use one full export, one separate output file and one writer at a time.
Keep both files private. The manifest contains document metadata and can
include OCR text. Resume works with `--input` only and never queries Paperless.

## Run a batch

Try the [rules-only example](../README.md#resume-a-batch) without a model.
With an installed local Ollama model, the equivalent command from the
repository root is

```bash
paperless-review review --input sample_data/demo_documents.jsonl \
  --output review/ollama-review.jsonl --model gemma3:4b --resume --limit 2
```

Repeat it after a break or Ctrl+C. The command flushes each result to disk
before starting the next document. The default limit is 10 **attempts**.
Skipped documents cost no model calls. New IDs go first in input order,
then outstanding IDs in order of their last attempt. A repeatedly failing
document cannot block the rest of a fixed export.

```text
completed 2, skipped 2, failed or incomplete 0, remaining 1
```

Here two classifications finished in this batch, two were already saved
and one still needs work. `remaining` includes failed attempts. Exit code 0
means this batch had no errors. Code 1 signals an input, file or review
error. Ctrl+C returns 130. Check the latest failed rows before retrying.

Wait for `remaining 0` before comparing results or making a plan. Until
then a report may mix old and new classifications or omit unseen IDs.
Low-confidence and other manual-review decisions stay visible even after
classification finishes. Resume never approves or applies tags.

## What can be skipped

Only the latest row for a document ID counts. The row must be complete,
have status `reviewed` and match the saved `review-v1` checkpoint.

- The entire document must still match, including its OCR, title, tags and
  other metadata. JSON object key order and formatting can change.
- The package version and classifier must match. Ollama uses the exact
  model name and endpoint URL. Changing the timeout or batch size is fine.
  If the model weights change behind the same name, use a fresh output
  file. For a [model comparison](comparing-runs.md) keep separate manifests.
- The SHA-256 digest also covers the saved result. It can detect accidental
  edits but cannot establish who wrote a file. Use trusted local files.
- Older or ordinary rows lack a checkpoint. They stay in the history and
  are processed again. A newer failure takes precedence over older success.

Ollama must return `done: true` and, when present, a `done_reason` of
`stop`. The raw result must include the requested fields, a matching ID,
valid categories and confidence, boolean decisions and 3–8 usable tags.
Failures and incomplete responses are saved for inspection and retried.
A [remote model](privacy.md#local-model-default) requires explicit permission
on every invocation.

## If a file is damaged

The whole export and manifest are read before classification, even with
a small limit. Use one UTF-8 JSON object per line, with a unique positive
integer `id` per input document. A document can also be nested under
`document`. Every historical ID must still appear in the export. If you
filtered the archive, choose a new output.

Duplicate keys, malformed JSON and a truncated last row stop processing
without discarding history. Preserve the original. Inspect a copy at the
reported line and recover the complete rows into a separate file, then
point `--output` there. If unsure, start a new output with the full export.
A valid final object without a newline needs no repair.
