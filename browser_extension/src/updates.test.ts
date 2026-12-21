import {afterEach, expect, it, vi} from "vitest";
import {checkExtensionUpdate} from "./updates";

function release(version: string) {
  const tag = "extension-v" + version;
  return {
    draft: false, prerelease: false, tag_name: tag,
    body: "<!-- gaze-extension api=1 queue=2 -->\nChanges",
    assets: ["chrome", "edge"].map(browser => {
      const name = `gaze-extension-${version}-${browser}.zip`;
      return {name, browser_download_url: `https://github.com/shamukhametovrk/Gaze/releases/download/${tag}/${name}`};
    })
  };
}
function respond(...releases: object[]) {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json(releases)));
}
afterEach(() => vi.unstubAllGlobals());

it("selects the newest compatible stable ZIP for each browser", async () => {
  const best = release("0.10.0");
  respond(release("0.9.9"), best, release("0.8.0"));
  for (const browser of ["edge", "chrome"] as const) {
    expect(await checkExtensionUpdate("0.1.0", browser, 1)).toEqual({
      version: "0.10.0", notes: "Changes",
      url: best.assets.find(a => a.name.endsWith(browser + ".zip"))!.browser_download_url
    });
  }
});

it("skips current, foreign, unfinished, incompatible or untrusted releases", async () => {
  const next = release("1.0.0");
  respond(release("0.1.0"), release("0.0.9"), {...next, tag_name:"agent-v1.0.0"},
    {...next, draft:true}, {...next, prerelease:true}, {...next, body:"unknown"},
    {...next, body:"<!-- gaze-extension api=1 queue=3 -->"},
    {...next, assets:[next.assets[1]]},
    {...next, assets:[{...next.assets[0], browser_download_url:"https://example.org/file.zip"}]});
  expect(await checkExtensionUpdate("0.1.0", "chrome", 1)).toBeUndefined();
  respond(next);
  expect(await checkExtensionUpdate("0.1.0", "chrome", undefined)).toBeUndefined();
  expect(await checkExtensionUpdate("0.1.0", "chrome", 2)).toBeUndefined();
});
