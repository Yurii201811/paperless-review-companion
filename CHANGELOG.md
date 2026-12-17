# Changelog

All notable changes to this project are documented here.

## Unreleased

- Match whole words and phrases in rules-only reviews. “Private meeting notes” and “Current project proposal” no longer trigger tax or lease labels. Resuming an older rules-only run rechecks each document once; Ollama checkpoints are unaffected.

- Export a [single offline HTML comparison](docs/comparing-runs.md#review-a-comparison-in-the-browser) with keyboard filters, shortcuts to the totals and back in long reports, print support and a summary that omits individual results. Source distributions now include the three fictional examples used in the tests.
- Keep page sizes stable during API reviews and stop at the last available page. A limit of 60 with a page size of 50 used to fetch documents 11 through 20 twice.
- Use [`check-tags`](docs/checking-tags.md) to find missing planned tags with read-only requests. Dry runs now count only missing links. An explicitly confirmed apply skips complete documents, checks current tags again before each change and verifies the saved result. A mismatch stops the batch without undoing earlier changes.
- Resume local JSONL reviews with `review --input ... --resume`. Each result is saved immediately. A later run skips matching completed work and retries changed, failed or incomplete reviews. Ordinary reviews keep their existing append behavior.
- Compare two saved reviews against human-labelled examples without accessing Paperless or a model. See which classification fields improved or regressed, find incomplete pairs and check for new manual reviews. Use Markdown, JSON or HTML and an optional exit code for scripts.

## 0.2.0 - 2026-11-21

- Hardened write-back plan validation so malformed or manually altered safety
  fields, non-object JSONL rows, and mismatched controlled tags fail closed
  before Paperless is contacted.
- Enforced the local-model privacy boundary by blocking non-loopback Ollama
  endpoints unless `--allow-remote-ollama` is supplied for that run, and by
  bypassing environment/system proxies for loopback model requests.
- Added public repository polish: README quality signals, package project URLs,
  GitHub issue templates, and a pull request template.
- Expanded CI coverage to Python 3.11 and 3.12.

## 0.1.0 - 2026-05-31

- Initial public MVP for local-first Paperless-ngx document review, rules-only
  fixture classification, report rendering, and guarded tag write-back planning.
- Added fake sample data, privacy documentation, security policy, setup docs, and
  tests for the core CLI behavior.
