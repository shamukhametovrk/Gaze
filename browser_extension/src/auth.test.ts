import {describe, it, expect, vi, afterEach} from "vitest";
import {normalizeServer, login, logout} from "./auth";
vi.mock("./settings", () => ({
  getSettings: vi.fn(async () => ({collectorId:"00000000-0000-4000-8000-000000000001"})),
  saveSettings: vi.fn()
}));
afterEach(() => vi.unstubAllGlobals());
describe("server addresses", () => {
  it("normalizes HTTPS and explicit local HTTP", () => {
    expect(normalizeServer("example.org/api/v1")).toBe("https://example.org");
    expect(normalizeServer("http://localhost:8000/")).toBe("http://localhost:8000");
    expect(normalizeServer("https://example.org/gaze/")).toBe("https://example.org/gaze");
  });
  it("rejects insecure, credential-bearing and ambiguous addresses", () => {
    for (const address of ["http://example.org", "https://user:pass@example.org", "https://example.org/?x=1", "https://example.org/#x", "https://example.org/a b"])
      expect(() => normalizeServer(address)).toThrow();
  });
});
describe("authentication", () => {
  it("never sends a password when API version is missing or incompatible", async () => {
    for (const version of [undefined, 2]) {
      const fetchMock = vi.fn(async (_url: string) => Response.json({api_version:version}));
      vi.stubGlobal("fetch", fetchMock);
      await expect(login("https://example.org", "secret")).rejects.toThrow("api_version_");
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(fetchMock.mock.calls[0]?.[0]).toBe("https://example.org/api/health");
    }
  });
  it("cancels logout using the provided signal", async () => {
    const controller = new AbortController(); controller.abort();
    const fetchMock = vi.fn(async (_url: string, init: RequestInit) => {
      expect(init.signal?.aborted).toBe(true);
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchMock);
    await logout({serverUrl:"https://example.org",token:"token"} as never, controller.signal);
    expect(fetchMock).toHaveBeenCalledOnce();
  });
});
