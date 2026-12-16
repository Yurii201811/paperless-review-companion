# Paperless Review Companion

[![CI](https://github.com/Yurii201811/paperless-review-companion/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Yurii201811/paperless-review-companion/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-2563eb.svg)](pyproject.toml)
[![License MIT](https://img.shields.io/badge/license-MIT-287a50.svg)](LICENSE)

Preview suggested tags for Paperless-ngx documents before changing your archive.
Start with five sample documents. The rules-only demo runs locally without a Paperless server or a model download.

[Open the sample report](https://yurii201811.github.io/demos/paperless/) · [Run locally](#quick-demo) · [Resume a batch](#resume-a-batch) · [Compare runs](#compare-two-runs) · [Connect Paperless](#paperless-api-review) · [Check saved tags](docs/checking-tags.md) · [Privacy](docs/privacy.md)

| Review step | What the sample shows |
| --- | --- |
| Classify | 5 documents reviewed |
| Prioritize | 3 documents in the focus queue |
| Check proposed tags | 4 of 5 rows pass the checks |
| Investigate | 1 low-confidence result and 0 proposed deletions |

## Quick demo

Use Python 3.11 or later. The commands below use a macOS or Linux shell.

```bash
git clone https://github.com/Yurii201811/paperless-review-companion.git
cd paperless-review-companion
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

```bash
paperless-review review \
  --input sample_data/demo_documents.jsonl \
  --output review/demo-review.jsonl \
  --rules-only

paperless-review report review/demo-review.jsonl --output review/demo-report.md
paperless-review triage review/demo-review.jsonl --output review/demo-triage.md
paperless-review focus review/demo-review.jsonl --output review/demo-focus.md
paperless-review plan-writeback review/demo-review.jsonl --output review/demo-plan.jsonl --report review/demo-plan.md
```

Open [the sample input](sample_data/demo_documents.jsonl) beside the generated
`review/demo-focus.md` and `review/demo-plan.md`. The plan flags document 5,
a screenshot with a confidence score of 0.65. Its classification needs review.
**The sample plan cannot be applied as a batch.** No archive changes occur during this demo.

## Resume a batch

For a local export, add `--resume` from the first run. Each result is saved
before the next document starts. After an interruption, repeat the same command.

```bash
paperless-review review --input sample_data/demo_documents.jsonl \
  --output review/resume-demo.jsonl --rules-only --resume --limit 2
```

With a fresh output, three runs finish **2, 2 and 1** documents. A fourth
skips all five. Changed OCR, a different classifier or an incomplete response
put a document back in the queue. Check for `remaining 0` before using the
final report. A finished classification can still need human review.

See [resuming reviews](docs/resuming-reviews.md) for Ollama, older manifests
and recovery from an interrupted write.

## Compare two runs

Before switching models or changing the rules, compare the controlled tags from two saved reviews against labels you checked yourself. The comparison runs offline.

In the [interactive example](https://yurii201811.github.io/demos/paperless/), both runs match **four of five documents**. To reproduce it locally, run the quick demo above and compare its result with the sample candidate.

```bash
paperless-review compare review/demo-review.jsonl sample_data/demo_candidate.jsonl \
  --reference sample_data/demo_reference.jsonl \
  --format html --output review/comparison.html
```

Open `review/comparison.html` in a browser.
Choose **Regressed** to find the unnecessary action flag on the course notes.
Choose **Improved** to see the corrected passport appointment confirmation.
The example uses a handmade candidate. It does not measure a model.

![A five-document comparison shows four matches in each run. The candidate fixes document 2 and makes a new mistake on document 3.](docs/images/comparison.png)

The report works offline without scripts. For aggregate counts without IDs or individual tag values, add `--summary-only`. The optional `--check` returns exit code 3 for this example. [Read the comparison guide](docs/comparing-runs.md) for the answer key format, missing results and JSON output.

## How review works

- **Read** an exported JSONL file or fetch metadata and OCR excerpts from Paperless.
- **Classify** with rules or a local Ollama model. Each review appends a record to a JSONL manifest. Reports use the latest review for each document.
- **Inspect** the full report, triage summary or shorter focus queue. The plan lists the controlled tags and any reasons to stop.
- **Decide** whether to apply tags. The separate write-back command checks the entire plan. It never proposes document deletion.

[Architecture](docs/architecture.md) · [Document categories](#categories) · [Roadmap](docs/roadmap.md)

## Paperless API review

The steps below read your own documents. Start with a small batch and keep the reports private.
Follow the [Paperless setup guide](docs/paperless-setup.md) to set `PAPERLESS_URL` and `PAPERLESS_TOKEN`
in your shell. The CLI does not load a `.env` file automatically.

For model-assisted review, install Ollama and download the model first.

```bash
ollama pull gemma3:4b
```

Review the first 25 documents with Ollama:

```bash
paperless-review review \
  --limit 25 \
  --model gemma3:4b \
  --output review/paperless-review.jsonl
```

The CLI validates the model endpoint before it reads an export or fetches
documents. `localhost`, `127.0.0.0/8`, and `::1` are allowed by default. A
non-loopback Ollama-compatible endpoint is blocked unless you add
`--allow-remote-ollama`; that flag means document metadata and OCR excerpts may
leave your machine and must be supplied again on each intentional remote run.

Repeating an ordinary review with the same `--output` appends the results again.
Reports show the latest row for each document. Only local JSONL exports
support [resuming a batch](#resume-a-batch).

API reviews use a fixed page size. For example, `--limit 60 --page-size 50` reads the first 60 distinct IDs if available. A changing count or a repeated ID stops that batch before any results are appended. [See how pagination works](docs/checking-tags.md#how-the-client-handles-pages).

## Write-back

**Only use this section with a reviewed plan from your own archive.** A dry run checks the
plan before you decide whether to change document tags. Keep raw exports, manifests and
reports out of version control.

Create a proposed tag plan from the manifest.

```bash
paperless-review plan-writeback review/paperless-review.jsonl \
  --output review/writeback-plan.jsonl \
  --report review/writeback-plan.md
```

Preview the missing links with a dry run. This reads the tag catalog and the current tags on each planned document.

```bash
paperless-review apply-writeback review/writeback-plan.jsonl \
  --dry-run
```

To check a previous batch **without changing anything**, run the read-only command against the same archive.

```bash
paperless-review check-tags review/writeback-plan.jsonl --summary-only
```

Exit code 3 means at least one planned tag is missing. Omit `--summary-only` to see the affected IDs and tag names. [Read the results and recover an interrupted batch](docs/checking-tags.md).

<details>
<summary>Apply reviewed tags to a live Paperless archive</summary>

The following command changes tags. Run it only after checking the entire plan.

```bash
PAPERLESS_REVIEW_APPLY=YES paperless-review apply-writeback review/writeback-plan.jsonl \
  --apply --yes
```

The tool refuses live apply unless all safety gates pass.
Apply also revalidates the plan schema before contacting Paperless: safety flags
must be literal JSON booleans, document IDs must be positive integers, and the
underlying review status, confidence, issues, and keep recommendation must
remain safe. The document type must be a canonical lowercase label other than
`unknown` or `missing`, and the exact controlled tag set must still match the
reviewed category, type, sensitivity, and action fields. Every JSONL line must
be an object. Regenerate older plans after upgrading instead of editing them
into the new schema.

Apply skips complete documents and reads each update back. A mismatch stops the batch. Earlier changes may persist. Inspect the affected document before retrying.

</details>

## Categories

The [classification rules](src/paperless_review_companion/review.py) use ten categories.
They cover legal, finance and tax, housing and travel, personal health, identity,
learning, work, media, personal strategy and other documents.

## Development

From the repository root with the virtual environment active, run the same checks as [CI](.github/workflows/ci.yml) on Python 3.11–3.14.

```bash
python -m pytest
python -m compileall -q src tests
```

[Contributing](CONTRIBUTING.md) · [Report a security issue](SECURITY.md) · [Changelog](CHANGELOG.md) · [MIT license](LICENSE)
