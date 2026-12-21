import {getSettings, saveSettings, type Settings} from "./settings";
export function normalizeServer(value: string): string {
  let raw = value.trim();
  if (!raw || /[\s\\?#]/.test(raw)) throw new Error("invalid_server");
  if (!raw.includes("://")) {
    if (/^https?:/i.test(raw)) throw new Error("invalid_server");
    raw = "https://" + raw;
  }
  const authority = raw.match(/^https?:\/\/([^/]+)/i)?.[1];
  if (!authority || (raw.toLowerCase().startsWith("http://") &&
      !/^(localhost|127\.0\.0\.1)(:\d+)?$/i.test(authority))) throw new Error("invalid_server");
  if (/\/\.{1,2}(?:\/|$)/.test(raw)) throw new Error("invalid_server");
  let url: URL;
  try { url = new URL(raw); } catch { throw new Error("invalid_server"); }
  if (url.username || url.password || !["https:", "http:"].includes(url.protocol) ||
      (url.protocol === "http:" && !["localhost", "127.0.0.1"].includes(url.hostname))) throw new Error("invalid_server");
  let path = url.pathname.replace(/\/+$/, "").replace(/\/api(?:\/v1)?$/, "");
  if (path && path.slice(1).split("/").some(s => !/^[A-Za-z0-9._~-]+$/.test(s) || s === "api" || s === "." || s === "..")) throw new Error("invalid_server");
  const base = url.origin + path;
  if (base.length > 2048) throw new Error("invalid_server");
  return base;
}
export class ApiError extends Error {
  constructor(public status: number, public code: string) { super(code); }
}
async function request(base: string, path: string, method: string, body?: unknown, token?: string, signal?: AbortSignal) {
  const headers: Record<string,string> = {Accept:"application/json"};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (token) headers.Authorization = "Bearer " + token;
  const response = await fetch(base + "/api" + path, {
    method, headers, body: body === undefined ? undefined : JSON.stringify(body),
    redirect: "error", signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(10000)]) : AbortSignal.timeout(10000), credentials: "omit"
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new ApiError(response.status, result.code || "request_failed");
  return result;
}
export async function login(serverUrl: string, password: string) {
  const base = normalizeServer(serverUrl);
  const health = await request(base, "/health", "GET");
  if (health.api_version !== 1) throw new Error(health.api_version == null ? "api_version_missing" : "api_version_unsupported");
  const settings = await getSettings();
  if (settings.token || !settings.consent) throw new Error("settings_changed");
  const result = await request(base, "/auth/sessions", "POST", {
    password, client_type:"browser_extension", client_variant: /Edg\//.test(navigator.userAgent) ? "edge" : "chrome",
    collector_id: settings.collectorId
  });
  if (typeof result.session_token !== "string" || !result.session_token) throw new Error("invalid_session");
  await saveSettings({serverUrl:base, token:result.session_token, collectorName:result.collector_name || "", namePrompt:!!result.collector_name_prompt,
    revisionServer: health.interval_revisions === true ? base : "", healthServer: base, healthCheckedAt: Date.now()});
  return {prompt: !!result.collector_name_prompt};
}
export async function revisionSupport(base: string): Promise<boolean> {
  const health = await request(base, "/health", "GET");
  return health.api_version === 1 && health.interval_revisions === true;
}
export async function rename(name: string) {
  const s = await getSettings();
  let result;
  try {
    result = await request(s.serverUrl, "/auth/collectors/" + s.collectorId, "PUT", {name: name.trim()}, s.token);
  } catch (error) {
    if (error instanceof ApiError && error.status === 401 && error.code === "session_invalid") {
      await chrome.runtime.sendMessage({type:"sessionInvalid", token:s.token});
    }
    throw error;
  }
  if ((await getSettings()).token === s.token) {
    await saveSettings({collectorName: result.name, namePrompt:false});
  }
}
export async function logout(s: Settings, signal: AbortSignal) {
  if (s.token) await request(s.serverUrl, "/auth/sessions/current", "DELETE", undefined, s.token, signal);
}
