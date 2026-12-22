# SourceVerifier

SourceVerifier is an open-source tool for extracting bibliographic references from scholarly documents and verifying their metadata against independent academic sources.

It supports three equivalent execution paths:

- Web and desktop interface for interactive review.
- Command line for a single paper or scripted batches.
- Shared Python core for integrations and reproducible experiments.

All paths use the same extraction, verification, scoring, and reporting logic.

## What it checks

SourceVerifier extracts references and compares the cited metadata with records from sources such as Semantic Scholar, OpenAlex, Crossref, DBLP, ACL Anthology, arXiv, PubMed, and Google Books where applicable.

Results use four primary outcomes:

- **Verified** — an authoritative record supports the citation.
- **Warning** — the work was found, but a minor or style-dependent discrepancy needs review.
- **Error** — the work was found, but substantive cited metadata conflicts with the source.
- **Unverified** — no authoritative source resolved the citation with enough confidence.

An unverified result is an abstention, not a claim that a citation is fabricated.

## Core capabilities

- PDF, LaTeX, BibTeX, BBL, text, URL, and arXiv input.
- LLM-assisted or structural reference extraction.
- Multi-source metadata verification and identifier normalization.
- Database availability checks using known references, with saved observations for each run.
- Reference-level evidence, corrections, and authoritative links.
- Inline-citation numbering checks.
- Retraction screening.
- In-document citation context.
- Single-paper and batch processing.
- JSON, JSONL, CSV, text, Markdown, HTML, PDF, DOCX, BibTeX, and RIS output where supported.
- Local history, team workflows, and interactive document views in the Web UI.

## Installation

Python 3.10 or newer is recommended.

```bash
git clone <repository-url>
cd refchecker
python -m venv .venv
```

Activate the environment and install the package:

```bash
pip install -e ".[webui]"
```

For development:

```bash
pip install -r requirements-dev.txt
cd web-ui
npm install
```

### Docker

For the bundled web app and API, see [Docker setup](docs/docker.md) for the
GHCR image, Compose, digest pinning, and local builds.

## Quick start

Start the Web UI:

```bash
refchecker-webui
```

Then open `http://localhost:8000`. The server listens on this computer only; start it
with `--host 0.0.0.0` to reach it from other devices, which can then use it without
signing in unless accounts are set up.

As long as no sign-in is set up, the server answers only under `localhost`, an IP address,
or the host of `SITE_URL`, and refuses API requests of other websites. To open it under
another name, list that name in `REFCHECKER_ALLOWED_HOSTS` (comma-separated, no
wildcards), for example `REFCHECKER_ALLOWED_HOSTS=nas.local,refs.example.org`.
Behind a reverse proxy, set `SITE_URL` to the address in the browser, or have the
proxy pass on the original `Host` header including its port; `X-Forwarded-Host` is ignored.

Check one paper from the command line:

```bash
refchecker-webui check --paper 2406.01234
refchecker-webui check --paper ./paper.pdf --json
refchecker-webui check --paper ./references.bib
```

The legacy entry point remains available:

```bash
python run_refchecker.py --paper ./paper.pdf
```

Run `refchecker-webui check --help` for the authoritative option list.

Database availability appears above **Check References** on a new SourceVerify and
in the header indicator while a document is open. Expand a provider to see its
test reference, result, response time, and any cooldown. **Check again** requests
a fresh observation while respecting provider rate limits. Healthy checks
confirm the expected record; missing test records appear as inconclusive.

Availability checks run through the shared core in the Web UI, CLI, and bulk
paths. Recent observations are reused for 60 seconds. Local snapshots are opened
read-only, with their readability and snapshot freshness shown separately.
Verification continues through the usual sources when a health check reports a
problem. Each saved Web UI run and structured JSON report retains its database
availability observations alongside the reference results.

Older versions could record a local Semantic Scholar database as complete although
a connection error had left out part of the download. Such a database is not
detected, and its missing papers are reported as nonexistent. If a download was
interrupted that way, delete the database file and refresh to build it again.

## Configuration

LLM configuration is optional. Without an extraction model, SourceVerifier uses deterministic extraction and available parsing fallbacks. Supported provider integrations are configured through environment variables or the Web UI.

Useful optional keys include:

```text
SEMANTIC_SCHOLAR_API_KEY=
GOOGLE_BOOKS_API_KEY=
OPENAI_API_KEY=
ANTHROPIC_API_KEY=
GOOGLE_API_KEY=
AZURE_OPENAI_API_KEY=
```

Never commit real credentials. Use a local `.env` file or the settings interface.

To debug a Web UI check, set `REFCHECKER_DEBUG_DIR` (and optionally
`REFCHECKER_DEBUG_KEEP`); every run then stores its backend log, the checked
document, the HTML report, the full result, a feedback sheet, every LLM call and
database answer, and run metadata (git commit, options, input hashes) in its own
folder. See
[Debug artifacts](docs/web-ui.md#debug-artifacts).

## Reproducible use

For an evaluation or technical paper:

1. Pin the repository revision and dependency versions.
2. Record the input corpus and inclusion criteria.
3. Record the extraction mode, provider/model, source configuration, and thresholds.
4. Preserve the structured JSON or JSONL outputs.
5. Report unresolved citations as abstentions.
6. Separate extraction accuracy from verification accuracy.
7. Measure path parity by running identical inputs through CLI and API/WebUI adapters.
8. Document network-source availability, rate limits, cache state, and run date.

For an OpenReview conference evaluation, collect a paper list from the repository root and pass it to the standard bulk checker.

```bash
python -m refchecker.scripts.collect_openreview_papers iclr2024 --output output/iclr2024.txt
python run_refchecker.py --paper-list output/iclr2024.txt
```

The shared result model and report builders are intended to make those experiments auditable.

## Repository layout

```text
src/refchecker/     shared extraction and verification core
backend/            FastAPI transport, persistence, exports, and WebUI adapter
web-ui/             React interface
tests/              unit and integration tests
paper/              technical-paper sources
scripts/            database and operational utilities
tauri-app/          desktop packaging
```

## Development checks

```bash
pytest
cd web-ui
npm test -- --run
npm run build
```

When changing behavior, verify that bulk, CLI, and WebUI paths produce the same underlying reference results for the same configuration.

### Extraction probe

`scripts/extraction_probe.py` shows what the numbered PDF text path reads per bibliography entry, without verification. It reuses PDF text extraction, bibliography detection, parsing, and source grounding against the PDF layout. It does not reproduce GROBID or the full-bibliography parse of a normal check.

```bash
python scripts/extraction_probe.py paper.pdf --refs 1,7,12 --out probe.json
```

Each row contains the entry number, PDF page, `source_text` from provenance, parser `raw_text` before layout repair, available `layout_text` and `layout_recovered`, extracted fields, and parser/review/change provenance. The paper title uses the normal title extractor. `bibliography_found` reports whether a bibliography was detected; `missing_refs` lists requested numbers for which no row was produced. With `--refs`, ambiguous text that may include an unrequested entry is not passed to the parser. Unreadable PDFs or PDFs without extractable text fail with a diagnostic on stderr. Without `--out`, stdout contains only the JSON result.

The probe runs offline by default. `--llm` can contact the configured LLM provider; it uses the sole stored web-backend default or an explicit `--llm-config ID`. If multiple defaults exist, select an ID explicitly. The probe disables the parser's arXiv year lookup even with `--llm`.

## Documentation

- [Feature overview](docs/FEATURES.md)
- [Web UI and API guide](docs/web-ui.md)
- [Design system](docs/design.md)
- [Technical paper](paper/paper.md)
- [Contributing](CONTRIBUTING.md)

## License

See [LICENSE](LICENSE).

