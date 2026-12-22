# SourceVerifier with Docker

The image bundles the React frontend and Python API. The Carbon image is
`ghcr.io/katalyst-education/refchecker_sourcever:feat-sourceverifier-carbon`
(linux/amd64). The branch tag becomes available after the first successful
GHCR publication; it is not an alias for the upstream or `latest` image.

## Run with Compose

```sh
docker compose pull
docker compose up -d
docker compose ps
```

Open <http://127.0.0.1:8000/help>. Compose only publishes the app on loopback.
Use Docker Engine 28 or newer: older versions can expose loopback-published
ports to hosts on the same L2 network. Set `REFCHECKER_PORT` to change the host port. Use the same
`REFCHECKER_IMAGE` setting for pull and up to pin a release, for example put
`REFCHECKER_IMAGE=ghcr.io/katalyst-education/refchecker_sourcever@sha256:<digest>`
in the Compose `.env` file using the digest from the workflow summary. A Git
SHA tag is useful for lookup; a digest is the immutable pin. If the GHCR
package is private, pulls require separately authorized GHCR read access.

`/app/data` holds SQLite, saved uploads, thumbnails and other app data. It is
owned by the non-root runtime user (UID/GID 1000). The default named volume is
`refchecker-data`; use `REFCHECKER_VOLUME` for isolated instances. Back up the
volume before upgrades; `docker compose down` retains it, but `down -v` deletes
it. For an existing bind-mounted data directory, grant UID 1000 write access
rather than running the image as root. The old `./uploads` mount is no longer
mounted by default; keep legacy files backed up and check them before changing
an existing installation.

GROBID (`lfoppiano/grobid:0.8.2`) is an optional PDF reference extraction
fallback. To include it, run `docker compose --profile grobid up -d`. Compose
uses `http://grobid:8070` on the project network without publishing a host
port. Check `docker compose logs grobid` for readiness before relying on PDF
extraction. For a standalone container or an external GROBID service, set
`GROBID_URL` to its internal address. App health does not imply GROBID or
third-party provider availability.

| Setting | Purpose |
| --- | --- |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GOOGLE_API_KEY` | Optional LLM API providers (no local GPU/vLLM in this image). |
| `SEMANTIC_SCHOLAR_API_KEY`, `PAPERCLIP_API_KEY` | Optional shared verification credentials; apply to all sessions in a multi-user instance. |
| `REFCHECKER_ALLOWED_HOSTS` | Names besides `localhost` and IP addresses under which the app is opened as long as no sign-in is set up, comma-separated without wildcards. The host of `SITE_URL` is included. |
| `REFCHECKER_MULTIUSER`, `JWT_SECRET_KEY`, `SITE_URL`, `HTTPS_ONLY` | Defaults are for local single-user operation, not public hosting. For a shared service configure authentication, a strong persistent JWT secret and HTTPS at a reverse proxy before exposing it. |
| `GOOGLE_*`, `GITHUB_*`, `MS_*` OAuth settings | Configure client ID, secret and redirect URI for the chosen login provider. See the Compose environment for exact names. |
| `REFCHECKER_ADMINS`, `MAX_CHECKS_PER_USER` | Multi-user access policy and concurrency limit. |
| `REFCHECKER_DEBUG_DIR`, `REFCHECKER_DEBUG_KEEP` | Optional debug artifacts; off by default. They can contain source data. If enabled, keep them on the data volume with restricted access and bounded retention. |

Supply credentials via a local, access-restricted environment or `.env`; do not
commit them. The default configuration is not a hardened public deployment.

## Local build and smoke

```sh
docker build --platform linux/amd64 --build-arg "REFCHECKER_GIT_SHA=$(git rev-parse HEAD)" -t sourceverifier:local .
python3 scripts/docker_smoke.py sourceverifier:local
REFCHECKER_IMAGE=sourceverifier:local docker compose up -d --pull missing
```

The smoke test needs a local Docker daemon and Python 3. It uses no secrets,
GROBID, live provider, existing data or deployment host. It checks Docker's
HEALTHCHECK, `/help` and its production entrypoint and linked assets over HTTP,
the empty SQLite history API, a non-root server process and persistent volume
writes across recreation. A fresh named volume and dynamic loopback port keep
it separate from existing containers. The test fetches assets; it does not
execute JavaScript in a browser.

## CI and publication

- PRs to `main`: **Docker smoke (linux/amd64)** in `test.yml` is blocking in
  the workflow. It runs on a GitHub-hosted runner, builds locally and has no
  package write permission or registry login. Making the check mandatory for
  merging requires the repository's ruleset or branch-protection settings.
- Push to `feat/sourceverifier-carbon` in this repository: `release.yml`
  builds a local OCI archive, tests its amd64 image and publishes the same
  archive as `sha-<12 hex chars>` and `feat-sourceverifier-carbon`. It never
  updates `latest` or runs PyPI on the feature branch.
- Manual dispatch is gated to that same trusted feature branch. GitHub only
  dispatches workflows whose file exists on the default branch. The current
  `main` copy of `release.yml` is push-only; the UI may not offer **Run
  workflow**, and dispatch availability is not assumed until the default
  workflow supports it. A reviewed feature-branch push is the rollout path;
  no merge to `main` is needed for it.
- On `main`, the existing tests and version bump still prepare a versioned
  release. The Docker build and smoke check can run alongside PyPI, but the
  `main` publication still waits for the PyPI and GitHub release before
  updating the version and `latest` tags. Main builds amd64 and arm64; runtime
  smoke is amd64 only.
- Only the publish job has `packages: write`. If GHCR denies its
  `GITHUB_TOKEN`, a repository/package administrator must check the package's
  **Manage Actions access** for this repository. Do not work around the grant
  using a broader token. The publish job verifies the smoke-tested archive
  before pushing and writes the pushed digest(s) in its workflow summary.
