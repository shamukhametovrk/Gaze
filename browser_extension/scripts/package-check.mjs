import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {unzipSync, strFromU8} from "fflate";

const manifest = JSON.parse(readFileSync("manifest.json", "utf8"));
for (const browser of ["chrome", "edge"]) {
  const name = `gaze-extension-${manifest.version}-${browser}.zip`;
  const files = unzipSync(readFileSync(name));
  assert.deepEqual(JSON.parse(strFromU8(files["manifest.json"])), manifest);
  for (const path of [manifest.background.service_worker, manifest.action.default_popup, "setup.html"]) {
    assert.ok(files[path]?.length, `Missing ${path} in ${name}`);
  }
  for (const path of Object.keys(files)) {
    assert.ok(!path.includes("\\") && !path.includes("..") && !path.startsWith("/"));
    assert.deepEqual(Buffer.from(files[path]), readFileSync("dist/" + path));
  }
}
