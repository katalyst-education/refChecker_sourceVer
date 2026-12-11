# Carbon / Tailwind spike

The harness is not a production entry and is excluded from the app Tailwind scan.
From `web-ui`, run a dev server on loopback and then exercise it in Chromium:

```sh
npm run dev -- --host 127.0.0.1 --port 4174 --strictPort
# In a separate shell:
node src/spikes/verify-carbon-spike.mjs
```

Playwright needs Chromium and its OS dependencies. Set `CHROMIUM_EXECUTABLE` only
if using a separately installed Chromium. Build the production-form harness with:

```sh
node --input-type=module -e 'import {build} from "vite"; await build({css:{preprocessorMaxWorkers:0},build:{outDir:"/tmp/sourceverifier-carbon-spike",rollupOptions:{input:"carbon-spike.html"}}})'
```

Use a new output directory if the example path already exists. Serve that directory
on loopback and point the smoke script at it. Verify the app separately with
`npm run build`; `carbon-spike.html` must not appear in the app output.
