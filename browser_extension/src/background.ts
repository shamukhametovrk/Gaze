import { checkExtensionUpdate } from "./updates";
import { TabCapture } from "./capture";
import { getSettings, saveSettings } from "./settings";
import { logout, revisionSupport } from "./auth";
import { add, clear, counts } from "./queue";
import { deliver, owner } from "./delivery";
import type { CapturedInterval } from "./capture";

// Serialize local state transitions only. A stalled server must not delay pause or logout.
let state = Promise.resolve();
function serialize<T>(task: () => Promise<T>): Promise<T> {
  const result = state.then(task);
  state = result.then(() => {}, () => {});
  return result;
}
function enqueue(task: () => Promise<void>) {
  void serialize(task).catch(() => console.warn("Gaze: local operation failed"));
}

const capture = new TabCapture(recordInterval, enqueue);
async function refresh() {
  const { token, consent, paused, serverUrl, revisionServer } = await getSettings();
  await capture.refresh(Boolean(token && consent && !paused), Boolean(serverUrl && revisionServer === serverUrl));
}

// Session storage survives MV3 worker suspension but resets on browser restart or reload.
let checkingUpdates = false;
async function checkUpdate() {
  if (checkingUpdates) return;
  checkingUpdates = true;
  try {
    const s = await getSettings();
    if (!s.token || !s.serverUrl || s.healthServer !== s.serverUrl) return;
    const {releaseCheck} = await chrome.storage.session.get("releaseCheck");
    const now = Date.now();
    if (releaseCheck?.server === s.serverUrl && now >= releaseCheck.at &&
        now - releaseCheck.at < 86_400_000) return;
    await chrome.storage.session.set({releaseCheck: {server: s.serverUrl, at: now}});
    // A login is accepted only after checking API version 1.
    const browser = /Edg\//.test(navigator.userAgent) ? "edge" : "chrome";
    const found = await checkExtensionUpdate(chrome.runtime.getManifest().version, browser, 1);
    await serialize(async () => {
      const current = await getSettings();
      if (current.token !== s.token || current.serverUrl !== s.serverUrl) return;
      await chrome.storage.session.set({update: found ?? null});
      await chrome.action.setBadgeText({text: found ? "↑" : ""});
    });
  } catch { /* An offline check must never block capture or delivery. */ }
  finally { checkingUpdates = false; }
}

let checkingHealth = false;
function checkRevisions() {
  if (checkingHealth) return;
  checkingHealth = true;
  void serialize(async () => {
    const s = await getSettings();
    if (!s.token || !s.serverUrl) return;
    const now = Date.now();
    if (s.healthServer === s.serverUrl && s.healthCheckedAt !== undefined &&
        now >= s.healthCheckedAt && now - s.healthCheckedAt < 86_400_000) return;
    await saveSettings({healthServer: s.serverUrl, healthCheckedAt: now});
    return s;
  }).then(async s => {
    if (!s) return;
    const supported = await revisionSupport(s.serverUrl);
    await serialize(async () => {
      const current = await getSettings();
      if (current.token !== s.token || current.serverUrl !== s.serverUrl) return;
      const revisionServer = supported ? s.serverUrl : "";
      if (current.revisionServer !== revisionServer) {
        await saveSettings({revisionServer});
        await refresh();
      }
    });
    sendPending();
  }).catch(() => {}).finally(() => { checkingHealth = false; }); // Preserve capability while offline.
}

async function handle(type: string, patch: {paused?: boolean; consent?: boolean} = {}, token?: string) {
  switch (type) {
    case "sessionInvalid":
      if (token && token === (await getSettings()).token) await clearSession();
      break;
    case "settings":
      if (typeof patch.paused === "boolean") await saveSettings({paused: patch.paused});
      if (typeof patch.consent === "boolean") await saveSettings({consent: patch.consent});
      await refresh();
      break;
    case "stateChanged":
      void checkUpdate();
      await refresh();
      break;
    case "status":
      return {ok: true, active: capture.active, ...await counts()};
    default:
      return {ok: false};
  }
  return {ok: true};
}

chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.id !== chrome.runtime.id) return;
  const result = message.type === "logout" ? signOut() : serialize(() => handle(message.type, message.patch, message.token));
  result.then(respond, () => respond({ok: false}));
  return true;
});

capture.start();
void checkUpdate();
const alarmName = "gaze-activity";
chrome.alarms.onAlarm.addListener(alarm => {
  if (alarm.name !== alarmName) return;
  void checkUpdate();
  enqueue(async () => {
    await capture.tick();
    checkRevisions();
    sendPending();
  });
});
chrome.runtime.onStartup.addListener(() => enqueue(refresh));
chrome.runtime.onInstalled.addListener(({reason}) => {
  if (reason === "install") void chrome.tabs.create({url: chrome.runtime.getURL("setup.html")});
});
enqueue(async () => {
  if (!await chrome.alarms.get(alarmName)) {
    await chrome.alarms.create(alarmName, {periodInMinutes: 0.5});
  }
  await refresh();
  checkRevisions();
  sendPending();
});


let sending: AbortController | undefined;
let leaving = false;

async function recordInterval(interval: CapturedInterval) {
  const s = await getSettings();
  if (!s.token || leaving) return;
  await add(owner(s), {
    ...interval, interval_id: interval.interval_id ?? crypto.randomUUID(), collector_id: s.collectorId,
    source: "browser_extension", target_type: "website", measurement_basis: "active_tab_in_focused_window"
  });
  sendPending();
}

function sendPending() {
  if (sending || leaving) return;
  const controller = new AbortController();
  sending = controller;
  void getSettings().then(async s => {
    if (!s.token || controller.signal.aborted) return;
    if (await deliver(s, controller.signal) === "revoked") {
      await serialize(async () => {
        if ((await getSettings()).token === s.token) await clearSession();
      });
    }
  }).catch(() => console.warn("Gaze: delivery interrupted")).finally(() => {
    if (sending === controller) sending = undefined;
  });
}

async function clearSession() {
  sending?.abort();
  sending = undefined;
  await saveSettings({token: "", collectorName: "", namePrompt: false});
  await capture.stop();
  await clear();
  await chrome.storage.session.remove(["releaseCheck", "update"]);
  await chrome.action.setBadgeText({text: ""});
}

async function signOut() {
  const deadline = AbortSignal.timeout(2700);
  leaving = true;
  sending?.abort();
  try {
    const previous = await serialize(async () => {
      const s = await getSettings();
      await clearSession();
      return s;
    });
    leaving = false;
    if (!deadline.aborted) await logout(previous, deadline).catch(() => {});
    return {ok: true};
  } finally { leaving = false; }
}
