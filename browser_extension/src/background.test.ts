import {beforeEach, expect, it, vi} from "vitest";

const mocks = vi.hoisted(() => ({
  settings: {token: "current", paused: true, consent: true, collectorId: "id"},
  clear: vi.fn(), stop: vi.fn(), logout: vi.fn(), deliver: vi.fn(),
}));
vi.mock("./settings", () => ({
  getSettings: async () => ({...mocks.settings}),
  saveSettings: async (patch: object) => Object.assign(mocks.settings, patch),
}));
vi.mock("./queue", () => ({clear: mocks.clear, counts: async () => ({pending: 0})}));
vi.mock("./auth", () => ({logout: mocks.logout}));
vi.mock("./delivery", () => ({deliver: mocks.deliver}));
vi.mock("./capture", () => ({
  TabCapture: class {
    start() {}
    refresh() {}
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
  const event = {addListener: vi.fn()};
  vi.stubGlobal("chrome", {
    runtime: {id: "test", onStartup: event, onInstalled: event,
      onMessage: {addListener: (listener: typeof message) => { message = listener; }}},
    alarms: {onAlarm: event, get: async () => ({})}
  });
  await import("./background");
  await send({type: "status"});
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
});

it("ignores stale revocations but clears the current session without another request", async () => {
  await send({type: "sessionInvalid", token: "old"});
  expect(mocks.clear).not.toHaveBeenCalled();
  await send({type: "sessionInvalid", token: "current"});
  expect(mocks.clear).toHaveBeenCalledOnce();
  expect(mocks.settings.token).toBe("");
  expect(mocks.logout).not.toHaveBeenCalled();
});
