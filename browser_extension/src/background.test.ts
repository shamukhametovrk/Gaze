import {afterEach, beforeEach, expect, it, vi} from "vitest";

const mocks = vi.hoisted(() => ({
  settings: {token: "current", serverUrl: "https://gaze.example", healthServer: "https://gaze.example", paused: true, consent: true, collectorId: "id"},
  clear: vi.fn(), stop: vi.fn(), tick: vi.fn(), logout: vi.fn(), deliver: vi.fn(), update: vi.fn(), revision: vi.fn(),
  session: {} as Record<string, unknown>, badge: vi.fn(), alarm: vi.fn(),
}));
vi.mock("./updates", () => ({checkExtensionUpdate: mocks.update}));
vi.mock("./settings", () => ({
  getSettings: async () => ({...mocks.settings}),
  saveSettings: async (patch: object) => Object.assign(mocks.settings, patch),
}));
vi.mock("./queue", () => ({clear: mocks.clear, counts: async () => ({pending: 0})}));
vi.mock("./auth", () => ({logout: mocks.logout, revisionSupport: mocks.revision}));
vi.mock("./delivery", () => ({deliver: mocks.deliver}));
vi.mock("./capture", () => ({
  TabCapture: class {
    start() {}
    refresh() {}
    tick = mocks.tick;
    stop = mocks.stop;
  }
}));

let message: (data: object, sender: object, reply: (value: unknown) => void) => boolean;
const send = (data: object) => new Promise(resolve => message(data, {id: "test"}, resolve));
beforeEach(async () => {
  vi.resetModules();
  vi.resetAllMocks();
  mocks.deliver.mockImplementation((_s, signal) => new Promise(resolve => signal.addEventListener("abort", () => resolve("retry"))));
  mocks.settings.token = "current";
  mocks.session = {};
  mocks.update.mockReset();
  mocks.update.mockResolvedValue({version: "0.2.0"});
  mocks.badge.mockReset();
  const event = () => ({addListener: vi.fn()});
  vi.stubGlobal("chrome", {
    runtime: {id: "test", getManifest: () => ({version: "0.1.0"}), onStartup: event(), onInstalled: event(),
      onMessage: {addListener: (listener: typeof message) => { message = listener; }}},
    alarms: {onAlarm: event(), get: async () => ({}), create: mocks.alarm},
    storage: {session: {
      get: async (key: string) => ({[key]: mocks.session[key]}),
      set: async (values: Record<string, unknown>) => Object.assign(mocks.session, values),
      remove: async (keys: string[]) => keys.forEach(key => delete mocks.session[key]),
    }},
    action: {setBadgeText: mocks.badge},
    tabs: {create: vi.fn()},
  });
  mocks.revision.mockResolvedValue(true);
  await import("./background");
  await send({type: "status"});
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const tick = () => vi.mocked(chrome.alarms.onAlarm.addListener).mock.calls[0][0](
  {name: "gaze-activity", scheduledTime: Date.now()}
);

it("continues capture on a GitHub timeout and removes the badge on the next successful check", async () => {
  await vi.waitFor(() => expect(mocks.badge).toHaveBeenCalledWith({text: "↑"}));
  const now = Date.now();
  mocks.update.mockRejectedValueOnce(new DOMException("timeout", "TimeoutError"));
  vi.setSystemTime(now + 86_400_000);
  tick();
  await vi.waitFor(() => expect(mocks.tick).toHaveBeenCalledOnce());
  expect(mocks.update).toHaveBeenCalledTimes(2);
  expect(mocks.stop).not.toHaveBeenCalled();
  expect(mocks.session.update).toEqual({version: "0.2.0"});
  mocks.update.mockResolvedValueOnce(undefined);
  vi.setSystemTime(now + 2 * 86_400_000);
  tick();
  await vi.waitFor(() => expect(mocks.badge).toHaveBeenLastCalledWith({text: ""}));
  expect(mocks.session.update).toBeNull();
});

it("checks updates at startup and after each 24-hour boundary", async () => {
  const now = Date.now();
  vi.setSystemTime(now);
  await vi.waitFor(() => expect(mocks.update).toHaveBeenCalledTimes(1));
  vi.setSystemTime(now + 23 * 60 * 60 * 1000);
  tick();
  await vi.waitFor(() => expect(mocks.tick).toHaveBeenCalledOnce());
  expect(mocks.update).toHaveBeenCalledOnce();
  vi.setSystemTime(now + 24 * 60 * 60 * 1000);
  tick();
  await vi.waitFor(() => expect(mocks.update).toHaveBeenCalledTimes(2));
  vi.setSystemTime(now + 48 * 60 * 60 * 1000);
  tick();
  await vi.waitFor(() => expect(mocks.update).toHaveBeenCalledTimes(3));
});

it("cancels pending delivery and clears activity before remote logout even while paused", async () => {
  const signal = mocks.deliver.mock.calls[0][1] as AbortSignal;
  mocks.logout.mockRejectedValue(new Error("offline"));
  expect(await send({type: "logout"})).toEqual({ok: true});
  expect(signal.aborted).toBe(true);
  expect(mocks.stop).toHaveBeenCalledBefore(mocks.clear);
  expect(mocks.clear).toHaveBeenCalledBefore(mocks.logout);
  expect(mocks.logout.mock.calls[0][0].token).toBe("current");
  expect(mocks.settings).toMatchObject({token: "", paused: true, consent: true, collectorId: "id"});
  expect(mocks.session).toEqual({});
  expect(mocks.badge).toHaveBeenLastCalledWith({text: ""});
});

it("ignores stale revocations but clears the current session without another request", async () => {
  await send({type: "sessionInvalid", token: "old"});
  expect(mocks.clear).not.toHaveBeenCalled();
  await send({type: "sessionInvalid", token: "current"});
  expect(mocks.clear).toHaveBeenCalledOnce();
  expect(mocks.settings.token).toBe("");
  expect(mocks.logout).not.toHaveBeenCalled();
});
