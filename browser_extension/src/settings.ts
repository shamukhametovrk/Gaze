export interface Settings {
  serverUrl: string;
  token: string;
  collectorId: string;
  collectorName: string;
  namePrompt?: boolean;
  consent: boolean;
  paused: boolean;
  revisionServer?: string;
  healthServer?: string;
  healthCheckedAt?: number;
  language: "ru" | "en";
}
const keys = ["serverUrl","token","collectorId","collectorName","namePrompt","consent","paused","language","revisionServer","healthServer","healthCheckedAt"];
export async function getSettings(): Promise<Settings> {
  return navigator.locks.request("gaze-settings-init", async () => {
    const stored = await chrome.storage.local.get(keys);
    const defaults: Settings = {
      serverUrl:"", token:"", collectorId:crypto.randomUUID(), collectorName:"", namePrompt:false,
      consent:false, paused:false, language:navigator.language.startsWith("ru") ? "ru" : "en"
    };
    const missing = Object.fromEntries(Object.entries(defaults).filter(([key]) => !(key in stored)));
    if (Object.keys(missing).length) await chrome.storage.local.set(missing);
    return {...defaults, ...stored} as Settings;
  });
}
export async function saveSettings(patch: Partial<Settings>): Promise<Settings> {
  await chrome.storage.local.set(patch);
  return getSettings();
}
