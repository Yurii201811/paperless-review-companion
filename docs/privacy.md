# Privacy And Safety

This project assumes your Paperless archive is private.

## What May Contain Private Data

- exported document JSONL
- review manifests
- Markdown reports
- write-back plans
- comparison references and reports, including IDs and tag differences
- terminal logs containing document titles or summaries

Prefer `PAPERLESS_TOKEN` over `--paperless-token`; command-line arguments may be
visible in process listings or captured in shell history.

Keep private files in the ignored `review/`, `exports/`, `manifests/` or
`reports/` directories. The `sample_data/` directory is reserved for fictional
examples. Inspect staged changes before publishing.

The [comparison command](comparing-runs.md) reads saved files only. It omits
titles, OCR excerpts, model summaries and free-form suggestions. Use
`--summary-only` to omit document IDs and tag values too. Even aggregate
counts can reveal information about a small archive. Use fictional examples
when sharing a report.

The HTML comparison is one local file with embedded styles and no scripts or
external assets. Filtering leaves all rows in the file and in printed copies.
Generate a separate `--summary-only` file to remove individual results. Keep
reports out of shared folders and treat any PDF or screenshot as a new copy.

## Local Model Default

The default model path uses Ollama. Prompts are sent to `http://127.0.0.1:11434`
unless you override `--ollama-url`.

Non-loopback model endpoints are rejected before the tool reads an export or
fetches documents from Paperless. To use a remote Ollama-compatible endpoint,
you must add `--allow-remote-ollama` for that run. This explicit override means
document metadata and OCR excerpts leave your machine; review the endpoint's
transport security, logging, privacy, and retention policy first.

Loopback Ollama requests ignore `HTTP_PROXY`, `HTTPS_PROXY`, and system proxy
configuration so private prompt bodies cannot be forwarded through a proxy. An
explicitly allowed remote endpoint uses the normal proxy-aware network path;
treat that proxy as another recipient of the document data.

Rules-only mode does not contact Ollama, so the endpoint guard does not apply.

## Write-Back Rules

- [Checking saved tags](checking-tags.md) and a dry run read the tag catalog and planned documents from the configured archive. The client requests just the document ID and tags for these checks. Older servers may return additional fields. Use `check-tags --summary-only` to keep document IDs and tag names out of the result. A saved plan can contain private document titles.
- The apply command reads current tags again before each update and checks the saved result afterwards. Avoid concurrent edits. A stopped operation can leave partial changes.
- Write-back is tag-only.
- Generated tags use the `ai_review:` prefix by default.
- The tool refuses low-confidence, unknown-type, or unsafe rows.
- The tool does not delete documents.
- Apply revalidates plan field types and underlying safety evidence before any
  Paperless API request; string or numeric lookalikes do not satisfy boolean
  gates, malformed JSONL rows are not skipped, and controlled tags must match
  the reviewed evidence fields.
- The tool requires `--apply --yes` and `PAPERLESS_REVIEW_APPLY=YES` for live
  tag changes.

## Recommended Workflow

1. Start with `--limit 10`.
2. Review the generated manifest locally.
3. Render triage and focus reports.
4. Generate a write-back plan.
5. Read the plan before applying.
6. Back up Paperless before the first live write-back.
