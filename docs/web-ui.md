# SourceVerifier Web UI and API

## Overview

The Web UI provides real-time reference checks for single papers and batches. It includes history, evidence-rich reference cards, corrections, exports, document navigation, and optional team workflows.

**Share results** downloads a report in HTML, PDF, Markdown, or Word. Choose the full reference list or select custom lists. Each report includes the summary and verdict for the references it contains, with an option to include suggested corrections. Team sharing is available through the team controls.

PDF reports do not support every script. Thai, Devanagari, and other characters without a glyph in the bundled fonts appear as `�`. Arabic and Hebrew are printed from left to right, and Arabic letters are not joined, so running text in these scripts is not readable. Use the HTML report for them.

The FastAPI backend is an adapter over the shared `src/refchecker` core. It must not define separate extraction, verification, scoring, or reporting behavior.

## Run locally

```bash
pip install -e ".[webui]"
refchecker-webui
```

Open `http://localhost:8000`.

For frontend development:

```bash
cd web-ui
npm install
npm run dev
```

The development server listens on this computer only and passes API requests on to the
backend. `VITE_HOST=0.0.0.0` opens both to the network, where other devices
can use them without signing in unless accounts are set up.

## Inputs

The interface accepts arXiv identifiers and URLs, PDFs, LaTeX, BibTeX, BBL, plain text, and supported URLs. Batch mode accepts multiple papers and directories through the relevant runner.

Deleting a check removes its stored upload or pasted text, its saved source
bibliography, and the generated display files that SourceVerifier can locate. A file
that another check uses, such as a re-check, stays until that check is deleted too.

- Only the currently configured cache folder is considered. If you change the cache
  setting, display files in the former cache, including the default `cache` folder
  under the data folder, stay there. **Clear cached files** also acts only on the
  current cache. In a cache outside the data folder, deleting a check leaves display
  text and PDFs named by check ID. Use a separate cache per installation: check IDs
  can overlap.
- Moving the data folder does not rewrite the stored absolute paths. The uploads,
  pasted texts, and saved bibliographies of checks made before the move stay when
  such a check is deleted.
- Uploads that earlier versions stored under `backend/uploads` stay as well.

In the last two cases, images made from the document can also stay in the cache.

Deleting a check does not search other directories or clean up files left by checks
deleted in earlier versions. Extraction, LLM and source caches and debug run folders
are not touched.

## Extraction

If an extraction LLM is configured, it can parse complex bibliographies. Otherwise SourceVerifier uses deterministic parsers and available fallbacks such as GROBID. Extraction configuration is shared with the CLI and bulk paths.

Open **Source bibliography** on a reference to view the source entry, extraction
repairs, and any fields that need review. PDF references link to the original
page when the source entry can be located. **Re-extract** saves source evidence
for flagged references and searches all databases only when cited metadata changes.

In cascade mode, PDF extraction retries the affected pages when a numbered
bibliography has a short gap, repeated labels, joined entries, or signs of
damaged text. A recovered entry must agree with its source text or the
surrounding bibliography entries before it is included in verification.
Clean bibliographies take the normal extraction path.

SourceVerifier normalizes presentation ligatures, soft hyphens, accent artifacts,
and spacing around author initials for matching. When the PDF contains an
intact spelling that resolves an ambiguous line wrap in a citation, SourceVerifier
uses that spelling and records the repair alongside the original entry.

## Verification

Each extracted reference is checked through the shared source pipeline. The UI displays:

- verified matches and authoritative links;
- warnings for minor or style-dependent differences;
- errors for substantive metadata conflicts;
- unverified results when no reliable source match is available.

The initial check also checks inline citation numbering. The results show numbering
issues or explain when the paper or citation scheme prevents a reliable check.

After verification, retraction screening sends eligible DOIs to OpenAlex in
the background. **Search all DBs** screens a newly found or corrected DOI.
Retracted references appear as alerts in the results. Set `OPENALEX_API_KEY` in the environment
to use an authenticated OpenAlex account for these lookups.

DBLP and Springer Nature each have a request budget per reference. They retry
temporary failures within that budget. Three failed lookups without a successful
response pause the provider for 60 seconds across checks in the running app. After the pause,
one request tests recovery. A successful response resets the pause, and another
failure doubles the delay up to 15 minutes. Rate-limit responses use
`Retry-After` when the provider supplies it. Search all DBs shows a reason for a
skipped provider and continues with the other sources.

OpenAlex, Semantic Scholar and Crossref each have one pause shared by all checks
of the running process, in the WebUI, the CLI and bulk runs alike. After an HTTP
429 response the provider is not asked again before the time in `Retry-After`
has passed. Without that header the pause starts at about one second and doubles
while the provider keeps refusing, up to 30 seconds. A lookup asks again at most
twice and waits at most 5 seconds for a pause. When the provider asks for more,
the lookup ends as rate limited and the other sources continue. Other failures
are retried as before.

## Configuration

Provider credentials can be stored through Settings or supplied as environment variables. Local and hosted modes share the same request schema and core defaults. API keys are optional unless a selected provider requires one.

Settings includes separate model choices for extraction, chat, and summarization.

For a selected history result, unresolved references can use **Suggest alternative reference**. The References header controls the citation style used to render those candidates.

## API behavior

Long-running checks return progress over WebSockets. Completed records store the canonical reference list, summary counts, configuration, and timing information. Export endpoints consume the same stored results; they do not recompute an alternative verdict model.

Important result fields include `paper_title`, `paper_source`, `source_type`, `extraction_method`, `summary`, `references`, and `citation_order`. Optional analyses add their own namespaced fields.

## CLI parity

```bash
refchecker-webui check --paper 2406.01234
refchecker-webui check --paper ./paper.pdf --json
refchecker-webui check --paper ./refs.bib
```

Run `refchecker-webui check --help` for the current options. The same input and configuration should produce matching underlying results through CLI, bulk, and WebUI paths.

## Debug artifacts

Set `REFCHECKER_DEBUG_DIR` to keep the full evidence of each Web UI check run.
It is off by default; when unset or empty no run folders are written.

| Variable | Meaning |
| --- | --- |
| `REFCHECKER_DEBUG_DIR` | Parent folder for run folders. Relative paths resolve against the server's working directory. Created on first use. |
| `REFCHECKER_DEBUG_KEEP` | Number of run folders to keep. At the start of a run the oldest are deleted. Unset or `0` keeps all. Only folders matching the run-folder name pattern are ever removed. |

Each run gets one folder:

```text
debug-runs/
└── 20261203-141502_check-42_My-Paper-final.pdf/
    ├── backend.log      # log records of this check, tagged [check 42]
    ├── document.pdf     # copy of the upload (original extension)
    ├── ui.html          # the HTML report, same renderer as Share → Download
    ├── result.json      # the stored check: every reference with all fields
    ├── feedback.json    # blank sheet to record the correct verdict per reference
    ├── llm.jsonl        # every LLM call: prompts, answer, reasoning, finish reason
    ├── databases.jsonl  # every database attempt and provider answer
    └── meta.json        # ids, status, versions, git commit, options, hashes
```

- Uploaded files are copied as `document.<ext>`. Converted Office/markup uploads
  also get `document.extracted.txt`. Pasted text is stored as `document.txt`.
- URL and arXiv sources store `source.txt` with the URL (without credentials or
  query string) and `document.pdf` when the PDF is in the local cache.
- `result.json` is the check as stored in the database, so it can be compared
  across runs and with the CLI and bulk output. `feedback.json` lists every
  reference with the tool's status and empty `verdict_correct`,
  `expected_status` and `missed_issue` fields. Filling it in after a review turns
  the run folder into a labelled test case.
- `llm.jsonl` has one line per LLM call: system prompt, prompt, answer,
  reasoning text, finish reason, model, temperature, `max_tokens`, duration and
  `origin` (`live`, or `cache` with its cache key). An empty answer with
  `finish_reason=length` or long reasoning text shows why extraction produced
  nothing.
- `databases.jsonl` has three kinds of lines. `attempt` lines give each database
  attempt with the cited fields, the outcome, the failure detail and the full
  candidate. `rejected_candidate` lines give a candidate refused as a different
  work, with the reason. `api_response` lines give the raw provider answer for a
  lookup that goes through the API cache: `origin` `live` or `cache`, the cache
  key and, for cache hits, the entry's age. Use them to tell a gap in a catalogue
  from a matching bug, or to replay a run after the cache has changed. ACL
  Anthology, DataCite, Google Books and paperclip do not use the API cache, so
  only their `attempt` lines are recorded.
- `meta.json` adds the git commit (`REFCHECKER_GIT_SHA`, set when the Docker
  image is built, otherwise `git rev-parse HEAD` with `-dirty` for uncommitted
  changes), the execution path, the run options (LLM provider, model, endpoint
  without credentials, temperature, token limits, extraction mode, cache,
  whether each API key is present), SHA-256 hashes of the uploaded and checked
  files, the relevant environment variables (values of names that look like
  secrets are replaced by `<set>`) and the number of evidence records.
- `ui.html`, `result.json` and `meta.json` are also written for failed and
  cancelled runs where possible.
- Problems writing artifacts produce one warning; the check itself continues.
- Log lines of other checks running at the same time are left out of
  `backend.log`. Lines that cannot be attributed to a check, such as lines
  from shared background pools, are kept and tagged `[check -]`.
- Evidence files hold at most 20,000 records per file, and each text field at
  most 200,000 characters.

Without `REFCHECKER_DEBUG_DIR`, each Web UI check still writes its backend log
to `<log dir>/scan-logs/` (`REFCHECKER_LOG_DIR`, or `<data dir>/logs`).

In Docker the app runs as UID 10001 and only `/app/data` is writable. Use a
folder on the data volume:

```text
REFCHECKER_DEBUG_DIR=/app/data/debug-runs
REFCHECKER_DEBUG_KEEP=50
```

Release images record their commit. For a local build pass it explicitly:

```text
REFCHECKER_GIT_SHA=$(git rev-parse HEAD) docker compose build
```

The folders contain private documents and complete logs and can grow quickly.
Enable them only for debugging, restrict access and set `REFCHECKER_DEBUG_KEEP`.

## Troubleshooting

- If extraction returns no references, inspect the input format and extraction configuration.
- If references remain unverified, confirm network access, source availability, API keys, and local database paths.
- If a check stalls after a restart, inspect the backend log and reconciliation status.
- If the frontend is stale, rebuild it with `npm run build` and restart the backend.

