# Merging duplicate library rows

Older versions derived the identity key of a library row inconsistently, so one
work can sit under several keys of `verified_reference_identity`. The
`library-dedupe` command merges the groups that are safe to merge. It never
runs on its own: not at startup and not as part of a schema migration.

Deploy the code first, then run the command. Older code does not resolve the
replaced keys. Take a file backup of the database before `--apply`.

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
`migration_id` from an earlier report to pick another one. Undo several merges
newest first.

Exit code 0 means success, 1 a refused rollback, 2 an unusable database. In
each failure case nothing was written. The database file must already exist.

## What is merged

A group is merged only if every pair of its rows agrees. Agreement through a
third row is not enough.

- The same normalized primary DOI. Rows without any DOI are grouped by arXiv ID
  instead. The identifier must be present on every row outside the stored key
  (DOI or arXiv column, or the stored result).
- The same title after normalization (case, punctuation and brackets are
  ignored), the same year and the same author list.
- The same report number and series, including both being absent.
- No differing edition, type or version, and no mix of publication and preprint.
- The same checker status and the same user verdict. A user verdict also
  requires the same cited metadata on every row, so it never moves to a
  different citation.

Everything else stays as it is. The report counts skipped groups by reason:

| Reason | Meaning |
| --- | --- |
| `identifier_one_sided` | A row carries the identifier only in its key |
| `identifier_ambiguous` | A row carries more than one DOI or arXiv ID |
| `title_differs`, `year_differs`, `authors_differ` | Including subtitles and missing values |
| `report_designation_differs` | Report number or series differs or is missing on one side |
| `edition_type_version_differs` | Both rows state a value and the values differ |
| `publication_vs_preprint` | One citation is the publication, the other the preprint |
| `conflicting_verdicts` | Status or user verdict differs |
| `user_verdict_citation_differs` | Same user verdict on different cited metadata |
| `key_conflict` | A key of the group is already an alias |

Rows with different identifiers, or without a DOI and arXiv ID, never form a
group and are not counted.

## What a merge does

- The merged row gets the key `doi:<normalized DOI>` or `arxiv:<id>`.
- It keeps the most recently seen row unchanged. Only `times_seen` (the sum)
  and `first_seen` (the earliest) are combined. `times_seen` counts sightings;
  one check can count more than once, so it is not a number of checks.
- Each replaced key is stored in `verified_reference_identity_alias`. Lookup,
  upsert and removal through an old key reach the merged row.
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
- A percent-encoded DOI without a resolver URL is not decoded.
- An arXiv DOI and the matching arXiv ID are treated as different identifiers.
- A new library column added between merge and rollback blocks the rollback.
- Saved checks are not rewritten. Their stored keys resolve through the aliases.
