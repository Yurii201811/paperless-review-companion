# Check whether the planned tags are present

If a document looks untagged after a batch, read the saved state before you submit the batch again. The [December 2 report about a missing tag](https://www.reddit.com/r/Paperlessngx/comments/1yayw3c/troubleshooting_most_recent_tags_are_removed_when/) and [December 5 report about a selection that stopped at one page](https://www.reddit.com/r/Paperlessngx/comments/1yddffy/paperlessngx_351_select_all_only_selects_tags_on/) describe situations where the visible result was hard to trust. They concern the Paperless interface. This companion checks its own plans through the API and leaves the interface unchanged.

## Check a saved plan without writing

Use the [Paperless connection](paperless-setup.md) for the same archive that produced your reviewed plan. A numeric ID is meaningful only within that archive. The command validates the whole plan before making any request. It reads the tag catalog and the tag IDs on each planned document. It sends no changes, never calls a model and leaves the plan unchanged. It cannot be switched into apply mode.

```sh
paperless-review check-tags review/writeback-plan.jsonl --summary-only
```

Here is an example where one of 60 documents is missing a planned link.

```json
{
  "blocked": false,
  "check_passed": false,
  "documents_checked": 60,
  "documents_with_missing_tags": 1,
  "missing_tag_links": 1
}
```

Remove `--summary-only` to see `missing`, a list of document IDs and the planned tag names that are absent. Keep that output private. Include the same `--tag-prefix` used to make the plan if you customized it. Existing unrelated tags are allowed. The check cannot tell whether an unrelated tag has disappeared since the plan was created.

| Exit | Meaning |
| --- | --- |
| 0 | All requested links were present when checked. |
| 1 | The plan was blocked or the archive could not be checked in full. Investigate before proceeding. |
| 2 | The command-line arguments were invalid. |
| 3 | At least one planned tag was missing. Look at the individual documents. |

The same plan validation applies to `check-tags` and `apply-writeback`. An empty plan, repeated document ID or unresolved review stops the check. The five-document demo contains a deliberately unresolved row. Never apply that fictional plan to your archive.

## What the dry run and apply counts mean

A dry run reads the tag catalog and every planned document before counting the missing links. It makes no changes. If you already see the right tags, a rerun should show zero links to add.

| Field | What it measures |
| --- | --- |
| `tags_to_create` | Distinct planned names absent from the catalog on the first read |
| `tag_links_to_add` | Missing document and tag pairs on the first read |
| `unchanged_documents` | Planned documents that already had all requested tags |
| `created_tags` | New names whose creation the server confirmed |
| `patched_documents` | Documents updated and checked again successfully |
| `verified_documents` | Documents already complete plus confirmed updates |

If you explicitly opt into the [separate apply operation](../README.md#write-back), it reads a document a second time before updating it. If the tags have changed, the batch stops. After a change, the companion checks that the previous tags and requested additions are present. It skips complete documents.

### If a batch stops

1. Keep the plan and error output private. Earlier writes may already have taken effect. The last request might also have reached the server before a connection failed.
2. Inspect the affected document in Paperless. Check its earlier tags against your own records or backup. Run `check-tags` to find any missing planned links across the batch.
3. Resolve unexpected changes before continuing. If the archive or intended tags changed, review again and prepare a new plan. Run a fresh dry run before deciding whether to apply.

The API operations are separate requests. Another writer can still edit between a check and a save. There is no atomic batch, automatic rollback or automatic retry. Pause competing tag edits during a batch and keep a backup. A successful read confirms what the server returned at that time.

## How the client handles pages

[Paperless uses page numbers](https://github.com/paperless-ngx/paperless-ngx/blob/main/src/paperless/views.py#L62-L84). With 50 rows per page, page two starts at row 51. Changing page two to ten rows moves the start back to row 11. The client keeps the requested size constant and stops fetching document details at the requested limit, even when the server caps each page.

The client checks for incomplete pages, repeated IDs and a changing total. Document IDs must increase in the requested order. The catalog can span many pages. Ambiguous names or an unreadable list of existing tags prevent an update. Use a [fixed local export](resuming-reviews.md) when a changing archive makes it hard to repeat the same review. Matching counts alone cannot guarantee a consistent snapshot.

The [pagination tests](../tests/test_client.py) and [tag tests](../tests/test_tag_roundtrip.py) use fictional archives. They cover a missing original tag, a missing planned tag, an interrupted read-back, concurrent edits, a multi-page catalog and repeated application.
