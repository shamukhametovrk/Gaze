import {createRequire} from "node:module";
import {execFileSync} from "node:child_process";
import {mkdtempSync, readFileSync, writeFileSync, rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {join, resolve} from "node:path";
import {setTimeout as wait} from "node:timers/promises";
import assert from "node:assert/strict";

const require = createRequire(import.meta.url);
const {chromium} = require(process.env.PLAYWRIGHT_PATH || "playwright");
const root = resolve("browser_extension");
const manualAccess = process.env.GAZE_MANUAL_ACCESS === "1";
const version = JSON.parse(readFileSync(join(root, "manifest.json"))).version;

async function until(check) {
  for (let i = 0; i < 110; i++) {
    if (await check()) return;
    await wait(100);
  }
  throw new Error("Timeout: " + check);
}

async function snapshot() {
  const settings = await chrome.storage.local.get(["collectorId", "serverUrl", "token", "paused", "consent", "collectorName"]);
  const events = await new Promise((resolve, reject) => {
    const db = indexedDB.open("gaze-activity-queue");
    db.onerror = () => reject(db.error);
    db.onsuccess = () => {
      const rows = db.result.transaction("events").objectStore("events").getAll();
      rows.onsuccess = () => { db.result.close(); resolve(rows.result); };
      rows.onerror = () => reject(rows.error);
    };
  });
  return {settings, events};
}

for (const channel of ["chrome", "msedge"]) {
  const browser = channel === "chrome" ? "chrome" : "edge";
  const temp = mkdtempSync(join(tmpdir(), "gaze-zip-"));
  const ext = join(temp, "unpacked");
  const unpack = () => execFileSync(process.env.PYTHON || "python",
    ["-m", "zipfile", "-e", join(root, `gaze-extension-${version}-${browser}.zip`), ext]);
  let ctx;
  try {
    unpack();
    // Only the old fixture has a synthetic version and pre-granted tabs.
    const file = join(ext, "manifest.json");
    const manifest = JSON.parse(readFileSync(file));
    manifest.version = "0.0.1";
    manifest.permissions.push("tabs");
    manifest.optional_permissions = [];
    writeFileSync(file, JSON.stringify(manifest));
    const launch = () => chromium.launchPersistentContext(join(temp, "profile"), {
      channel, headless: !manualAccess, locale: "en-US", ignoreDefaultArgs: ["--disable-extensions"],
      args: ["--enable-unsafe-extension-debugging", "--disable-background-networking"]
    });
    ctx = await launch();
    ctx.setDefaultTimeout(6000);
    const manage = ctx.pages()[0];
    await manage.goto("chrome://extensions");
    const toggle = browser === "chrome" ? manage.getByRole("switch", {name: "Developer mode"}) : manage.locator("#dev-switch").first();
    await toggle.click();
    const cdp = await ctx.browser().newBrowserCDPSession();
    const setupPage = ctx.waitForEvent("page");
    const {id} = await cdp.send("Extensions.loadUnpacked", {path: ext});
    const setup = await setupPage;
    await setup.locator("button").first().click();
    await setup.locator("input[type=password]").waitFor();
    await ctx.setOffline(true);
    await setup.evaluate(async () => {
      const serverUrl = "http://127.0.0.1:19899";
      await chrome.storage.local.set({serverUrl, token: "isolated-test", collectorName: "QA",
        healthServer: serverUrl, healthCheckedAt: Date.now(), revisionServer: serverUrl});
      await chrome.runtime.sendMessage({type: "stateChanged"});
    });
    for (const host of ["one", "two"]) {
      const tab = await ctx.newPage();
      await tab.route("**/*", route => route.fulfill({body: "test", contentType: "text/html"}));
      await tab.goto(`https://${host}.example.org/path?hidden`);
      await tab.bringToFront();
      await wait(500);
    }
    await setup.evaluate(() => chrome.runtime.sendMessage({type:"settings", patch:{paused:true}}));
    const before = await setup.evaluate(snapshot);
    assert.deepEqual(before.events.map(row => row.event.target_id), ["one.example.org", "two.example.org"]);
    assert.equal(before.settings.paused, true);
    unpack();
    await setup.evaluate(() => setTimeout(() => chrome.runtime.reload(), 50));
    await wait(1600);
    let popup = await ctx.newPage();
    await popup.goto(`chrome-extension://${id}/popup.html`);
    assert.deepEqual(await popup.evaluate(snapshot), before);
    assert.equal(await popup.evaluate(() => chrome.runtime.getManifest().version), version);
    console.log(channel, ctx.browser().version(), "offline upgrade passed");

    async function reopenOffline() {
      await ctx.close();
      ctx = await launch();
      ctx.setDefaultTimeout(6000);
      await ctx.setOffline(true);
      const restarted = await ctx.browser().newBrowserCDPSession();
      const extensions = await restarted.send("Extensions.getExtensions");
      if (!extensions.extensions.some(item => item.id === id && item.enabled)) {
        assert.equal((await restarted.send("Extensions.loadUnpacked", {path: ext})).id, id);
      }
      popup = await ctx.newPage();
      await popup.goto(`chrome-extension://${id}/popup.html`);
    }
    await reopenOffline();
    assert.deepEqual(await popup.evaluate(snapshot), before);
    assert.ok(await popup.evaluate(() => chrome.permissions.contains({permissions:["tabs"]})));
    console.log(channel, "restart passed");

    // Simulate GitHub and Gaze responses without publishing a release or sending activity.
    const worker = ctx.serviceWorkers().find(w => w.url().includes(id));
    await worker.evaluate(async () => {
      globalThis.sent = [];
      globalThis.fetch = async (url, init) => {
        if (url.startsWith("https://api.github.com/")) {
          const tag = "extension-v9.0.0";
          const assets = ["chrome","edge"].map(target => {
            const name = `gaze-extension-9.0.0-${target}.zip`;
            return {name, browser_download_url: `https://github.com/shamukhametovrk/Gaze/releases/download/${tag}/${name}`};
          });
          return Response.json([{tag_name: tag, draft:false, prerelease:false, assets,
            body:"<!-- gaze-extension api=1 queue=2 -->\nTest notes"}]);
        }
        if (url.endsWith("/activity-intervals/batch")) {
          globalThis.sent.push(...JSON.parse(init.body).events);
          return new Response(null, {status:204});
        }
        throw new Error("Unexpected request");
      };
      await chrome.storage.session.remove("releaseCheck");
      await chrome.alarms.create("gaze-activity", {when: Date.now()+500});
    });
    // A restart may still be completing an offline check (8 s fetch deadline).
    await until(() => popup.evaluate(async () => {
      if ((await chrome.storage.session.get("update")).update?.version === "9.0.0") return true;
      await chrome.runtime.sendMessage({type:"stateChanged"});
      return false;
    }));
    await popup.reload();
    await popup.getByText("Test notes").waitFor();
    assert.ok((await popup.locator("section a").getAttribute("href")).endsWith("-"+browser+".zip"));
    assert.equal(await worker.evaluate(() => chrome.action.getBadgeText({})), "↑");
    await until(async () => (await popup.evaluate(snapshot)).events.length === 0);
    assert.deepEqual(await worker.evaluate(() => globalThis.sent), before.events.map(row => row.event));
    console.log(channel, "badge, ZIP link and background delivery passed");
    assert.ok(await popup.evaluate(() => chrome.permissions.remove({permissions:["tabs"]})));
    await popup.reload();
    await popup.getByRole("button", {name: "Grant access"}).waitFor();
    assert.equal(await popup.evaluate(() => chrome.permissions.contains({permissions:["tabs"]})), false);
    assert.deepEqual((await popup.evaluate(snapshot)).settings, before.settings);
    console.log(channel, "tabs revoke passed");

    if (manualAccess) {
      await popup.bringToFront();
      console.log(channel, "Confirm tabs access in the browser dialog");
      await popup.getByRole("button", {name: "Grant access"}).click();
      const deadline = Date.now() + 150_000;
      while (!await popup.evaluate(() => chrome.permissions.contains({permissions: ["tabs"]}))) {
        assert.ok(Date.now() < deadline, "Tabs permission was not restored");
        await wait(500);
      }
      assert.deepEqual((await popup.evaluate(snapshot)).settings, before.settings);
      console.log(channel, "tabs restored, session and pause preserved");
    }

    // Exercise the same queue implementation against the browser's real IndexedDB.
    const bundle = createRequire(join(root, "package.json"))("esbuild").buildSync({
      entryPoints: [join(root, "src/queue.ts")], bundle: true, write: false, globalName: "queue"
    }).outputFiles[0].text;
    await popup.evaluate(bundle + ";globalThis.queue=queue;void 0");
    const cycles = Number(process.env.GAZE_QUEUE_CYCLES || 1);
    assert.ok(Number.isSafeInteger(cycles) && cycles > 0);
    const [stats, actual, expected] = await popup.evaluate(async ({sample, cycles}) => {
      const owner = JSON.stringify(["https://example.org", sample.collector_id]);
      const retained = [];
      for (let i = 0; i <= queue.MAX_RECORDS * cycles; i++) {
        const event = {...sample, interval_id: crypto.randomUUID(), target_id: i + ".example.org"};
        await queue.add(owner, event);
        retained.push(event);
        if (retained.length > queue.MAX_RECORDS) retained.shift();
      }
      const rows = await queue.pending(owner, queue.MAX_RECORDS);
      return [await queue.counts(), rows, retained];
    }, {sample: before.events[0].event, cycles});
    assert.deepEqual(stats, {pending: 1024, rejected: 0, lost: 1024 * (cycles - 1) + 1});
    assert.deepEqual(actual, expected);
    await reopenOffline();
    const reopened = await popup.evaluate(snapshot);
    assert.deepEqual(reopened.events.map(row => row.event), expected);
    console.log(channel, "FIFO and retained records verified after restart:", expected.length);
  } finally {
    await ctx?.close();
    rmSync(temp, {recursive: true, force: true, maxRetries: 5});
  }
}
