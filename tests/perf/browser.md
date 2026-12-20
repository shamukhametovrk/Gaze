# Browser performance measurement

Run against an already running Gaze instance with activity yesterday. The script
uses an isolated temporary Chromium profile and signs in once. It measures five
clicks on Previous day through the rendered daily totals, and five history
searches through the first rendered page. History uses the default rolling
seven-day range. Navigation-to-history time is also reported. Times include two
animation frames after the result enters the DOM. The browser uses UTC.

PowerShell setup and run from the repository root

```powershell
$perfTools = Join-Path $env:TEMP 'gaze-perf-playwright'
npm install --prefix $perfTools playwright@1.65.1
node "$perfTools/node_modules/playwright/cli.js" install chromium
$env:PLAYWRIGHT_PATH = "$perfTools/node_modules/playwright"
# Set INITIAL_PASSWORD to the instance's password in the environment first.
node tests/perf/browser.mjs
```

The default URL is `http://127.0.0.1:19800`. Set `GAZE_URL` to override it.
Each run prints individual measurements and minimum, median (p50), p95, p99 and maximum in
milliseconds. Missing daily activity causes a timeout because there are no
totals to measure. No server is started by this script.
