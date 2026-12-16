# Architecture

Paperless Review Companion is intentionally small:

```mermaid
flowchart TD
  A[Paperless REST API or JSONL export] --> B[Document records]
  B --> C[Local classifier]
  C --> D[Append-only JSONL manifest]
  D --> E[Full report]
  D --> F[Executive triage]
  D --> G[Focus queue]
  D --> H[Write-back dry-run plan]
  H --> I[Optional guarded tag write-back]
  H --> M[Read-only tag verification]
  A --> M
  D --> J[Offline controlled tag comparison]
  K[Second manifest] --> J
  L[Human-reviewed labels] --> J
  J --> N[Markdown, JSON or offline HTML]
```

## Components

- `client.py`: Paperless REST API client using only the Python standard library.
- `review.py`: prompt construction, Ollama calls, rules-only fallback, and result
  normalization.
- `compare.py` scores paired runs against [human-reviewed labels](comparing-runs.md) offline.
- `compare_html.py` turns the scored report into one file using the packaged `comparison.css`. The CLI removes individual results before rendering a summary. The renderer never receives raw manifests.
- `resume.py` validates a local export and its manifest, then saves [per-document checkpoints](resuming-reviews.md).
- `manifest.py`: JSONL loading, writing, and latest-row selection.
- `renderers.py`: Markdown report generation.
- `writeback.py` checks a whole plan, reads existing links for the dry run, applies only missing additions when explicitly enabled, and verifies saved tags. The separate [check-tags](checking-tags.md) path performs reads only.
- `cli.py`: command-line interface.

## Manifest Shape

Each review row contains:

- `status` can be `reviewed`, `model_error` or, in resume mode, `incomplete`
- `document`: metadata and optional OCR excerpt
- `review`: normalized model or rules-only classification
- Successful resumable rows also include `checkpoint.version` and `checkpoint.sha256`.

In resume mode the classifier checks the raw response before normalizing
it. This prevents default values from making a partial result look complete.
The checkpoint hashes the schema version, package version, classifier settings
and row without the checkpoint itself. Bump `CHECKPOINT_VERSION` when the
prompt, model options, rules or normalization change within a package version.

Rendering functions deduplicate by `document.id`, so resumed manifests can stay
append-only while reports show the latest row for each document.

## Why REST API Instead Of Docker Exec

The original prototype was built for one local machine and called a fixed Docker
container. The public version uses the Paperless REST API so it can work with
Docker, bare-metal, NAS, or remote self-hosted Paperless instances.

