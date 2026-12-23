# Browser walk-through

`walk.mjs` drives the real web pages (bundled with esbuild) inside jsdom against a running Stowline with the
demo data. It signs in, creates a product, receives by scanning a GS1 case label, moves, issues, counts, checks
reports, CSV, people, roles and currency.

```sh
cd tests-e2e
npm install jsdom@26 esbuild
npx esbuild ../frontend/js/main.js --bundle --format=iife --outfile=bundle.js
BASE=http://localhost:8080 node walk.mjs
```

Run it against a demo database (`STOWLINE_DEMO=true`). It adds a test product and a test person each run.
