# SourceVerifier Web UI

Canonical Web UI documentation now lives in [docs/web-ui.md](../docs/web-ui.md).

Use that guide for setup, extraction modes, configuration, API routes, and troubleshooting.
### Dependency installs and Carbon

Set `IBM_TELEMETRY_DISABLED=true` before running `npm ci` or `npm install` in `web-ui`. The repository Docker build and CI workflows set this explicitly, because Carbon dependencies include IBM install telemetry.
