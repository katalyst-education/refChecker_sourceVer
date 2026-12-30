# Merging duplicate library rows

Older versions derived the identity key of a library row inconsistently, so one
work can sit under several keys of `verified_reference_identity`. The
`library-dedupe` command merges the groups that are safe to merge. It never
runs on its own: not at startup and not as part of a schema migration.

## Order of steps

1. Deploy this code and start the app once, so that its own startup migrations
   have run.
2. Take a file backup of the database.
3. Run the command: preview first, then `--apply`.

Never the other way round: code that does not know the alias table does not
resolve the replaced keys.

Before a downgrade to such code, undo every merge with `--rollback --apply`,
newest first, or restore the file backup taken before the merge. Older code
would store a merged reference under its replaced key again, as a new row next
to the merged one, and that row then blocks the rollback.

## Usage

```bash
# 1. Preview. Writes nothing and prints counts only.
python -m backend library-dedupe --db /path/to/refchecker_history.db

# 2. Merge, in one transaction.
python -m backend library-dedupe --db /path/to/refchecker_history.db --apply

# 3. Undo. Preview first, then restore.
python -m backend library-dedupe --db /path/to/refchecker_history.db --rollback
python -m backend library-dedupe --db /path/to/refchecker_history.db --rollback --apply
```

`--rollback` undoes the latest merge that has not been rolled back. Pass a
`migration_id` from an earlier report to pick another one. An explicitly empty
ID is invalid, not a request for the latest merge. Undo several merges newest
first.

| Exit code | Meaning |
| --- | --- |
| 0 | Success, including a preview and a run that found nothing to do |
| 1 | Rollback refused: rows changed since the merge, or the given `migration_id` does not exist or was rolled back already |
| 2 | Database unusable: missing, not an SQLite file, without the library table, or locked by another process for more than five seconds |

In each failure case nothing was written. The database file must already
exist. The output contains counts, reason names and the migration ID only,
never titles, authors, identifiers or keys.

## What is merged

A group is merged only if every pair of its rows agrees. Agreement through a
third row is not enough.

- The same normalized primary DOI. Rows without any DOI are grouped by arXiv ID
  instead. The identifier must be present on every row outside the stored key
  (DOI or arXiv column, or the stored result).
- The same title after normalization (case, punctuation and brackets are
  ignored), the same year and the same author list.
- The same report number and series, including both being absent.
- The same edition, type and version, and the same kind of citation
  (publication or preprint). A value that only one row states counts as a
  difference; both rows stating none is fine.
- No row of a DOI group is stored under an arXiv key, and no two rows carry
  different arXiv IDs next to the DOI.
- The same checker status and the same user verdict. A user verdict also
  requires the same cited metadata on every row, so it never moves to a
  different citation.

Everything else stays as it is. The report counts skipped groups by reason:

| Reason | Meaning |
| --- | --- |
| `identifier_one_sided` | A row carries the identifier only in its key |
| `identifier_ambiguous` | A row carries more than one DOI or arXiv ID, or a DOI with a `?` or `#` part |
| `title_differs`, `year_differs`, `authors_differ` | Including subtitles and missing values |
| `report_designation_differs` | Report number or series differs or is missing on one side |
| `edition_type_version_differs` | Edition, type, version or arXiv version differs or is stated on one side only |
| `publication_vs_preprint` | One citation is the publication and the other the preprint, the kind is recognizable on one side only, or a row with a DOI is stored under an arXiv key |
| `secondary_identifier_differs` | Same DOI, but different arXiv IDs |
| `conflicting_verdicts` | Status or user verdict differs |
| `user_verdict_citation_differs` | Same user verdict on different cited metadata |
| `user_verdict_without_status` | A row has a user verdict that carries no status |
| `key_conflict` | A key of the group is already an alias, or the merged key belongs to a row outside the group |

Rows with different identifiers, or without a DOI and arXiv ID, never form a
group and are not counted. The preview and `--apply` use the same plan and
report the same groups.

## What a merge does

- The merged row gets the key `doi:<normalized DOI>` or `arxiv:<id>`.
- It keeps the most recently seen row unchanged. Only `times_seen` (the sum)
  and `first_seen` (the earliest) are combined. A check counts once per row; one
  known to have counted on several merged rows counts once in the sum. Counts
  from older versions can be higher.
- Each replaced key is stored in `verified_reference_identity_alias`. A row
  that is stored under the old key itself always wins over the alias. Only DOI
  and arXiv aliases reach their targets in lookup, upsert, removal or saved
  comparisons. A title or hash alias is not evidence that a new reference is
  the same work, even if the authors agree. Incoming references under those
  keys get an `unmerged:` key derived from the replaced key and their author
  list, independently of the merged row's metadata. The local row can be
  looked up or removed without changing the merged row or using up the key
  that rollback will restore. Without a strong key, fuzzy cache lookup also
  excludes targets of weak aliases; local rows require an exact lookup.
- Emptying the library removes the aliases as well. The journal stays, and a
  rollback of the emptied merges is refused.
- `verified_reference_identity_dedupe_journal` stores every row in full as it
  was before and after, with the migration ID, the identifier kind, the rule
  version and the time.

A second `--apply` finds nothing to merge and changes nothing.

## Rollback

The rollback deletes the merged rows, restores the journalled rows and removes
the aliases of that migration, in one transaction. It refuses to run, and
changes nothing, if a merged row was changed or removed since, if a replaced key
is in use again, or if an alias is missing. A later check that sees a merged
reference again updates its row and therefore blocks the rollback; restore the
file backup in that case.

## Limits

- Author names are compared as written; "A. Example" and "Example, A." differ.
- Titles are compared on the letters a to z and digits only. Accented and
  non-Latin characters are ignored, so two titles that differ only in those
  count as the same. Year, authors and identifier still have to agree.
- A percent-encoded DOI without a resolver URL is not decoded.
- A DOI stored with a `?` or `#` part is never merged, even when the part is
  only a tracking parameter. This covers raw DOI resolver entries in
  `authoritative_urls`, including when a clean resolver URL is also present.
- An arXiv DOI and the matching arXiv ID are treated as different identifiers.
- Rows where only one side states an edition, type, version or citation kind
  stay separate, although they may be the same work.
- The rollback is all or nothing per migration. One changed group blocks the
  rollback of every group of that migration.
- A new library column added between merge and rollback blocks the rollback.
- "Remove references from library" counts by check. After merging with a row from
  an older version, removing the same check again lowers "Seen" once more. After a
  rollback, a row can stay that only the removed check had seen. No row is deleted
  that another check needs.
- Saved checks are not rewritten. A stored weak key does not resolve through
  its alias; it can only name a row stored under that exact key.
- The warning that compares a reference with other library rows matches on the
  key as computed, not on the alias. A reference that arrives under a replaced
  key can therefore be compared against its own merged row.
- The one-time cleanup of old library rows that the app runs at its first start
  on an old database does not know about merges. Start the app once before
  merging (step 1 above), so that it cannot delete merged rows afterwards.
- Rows under `unmerged:` keys stay there after rollback and remain addressable
  by their exact keys. The restored row has priority for its original key.
  Formatting differences that change the computed old key, and different
  author lists (including abbreviated given names), do not imply identity.

## Two rows after a new match

If a new search, such as "Search all DBs", matches a reference to another
record than before, the library gets a second row for the work. The earlier
row is not replaced: nothing proves that it belongs to this reference only,
since other checks can have used it. This command does not merge the two rows
either, because their identifiers differ.

When a later reference has no identifier and both rows match it equally well,
the row seen last is used. A row that is no longer wanted can be deleted in the
library.
