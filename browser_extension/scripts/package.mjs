import {readFileSync, readdirSync, writeFileSync} from "node:fs";
import {join, relative, sep} from "node:path";
import {zipSync} from "fflate";

const manifest = JSON.parse(readFileSync("manifest.json", "utf8"));
const targets = process.argv.length > 2 ? process.argv.slice(2) : ["chrome", "edge"];
const files = {};
for (const entry of readdirSync("dist", {recursive: true, withFileTypes: true})) {
  if (!entry.isFile()) continue;
  const path = join(entry.parentPath, entry.name);
  files[relative("dist", path).split(sep).join("/")] = readFileSync(path);
}
if (!files["manifest.json"]?.equals(readFileSync("manifest.json"))) {
  throw new Error("Run npm run build before packaging");
}
const archive = zipSync(files);
for (const target of targets) {
  if (!["chrome", "edge"].includes(target)) throw new Error("Unknown browser");
  const name = `gaze-extension-${manifest.version}-${target}.zip`;
  writeFileSync(name, archive);
  console.log(name);
}
