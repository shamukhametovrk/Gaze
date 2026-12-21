export interface ExtensionUpdate { version: string; notes: string; url: string }
interface Release {
  draft: boolean;
  prerelease: boolean;
  tag_name: string;
  body?: string;
  assets: {name: string; browser_download_url: string}[];
}

const project = "shamukhametovrk/Gaze";
const endpoint = `https://api.github.com/repos/${project}/releases?per_page=100`;

function version(value: string) {
  const parts = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/.exec(value)?.slice(1).map(Number);
  return parts?.every(n => n <= 65535) ? parts : undefined;
}

function newer(a: number[], b: number[]) {
  const i = a.findIndex((n, i) => n !== b[i]);
  return i !== -1 && a[i] > b[i];
}

export async function checkExtensionUpdate(
  current: string, browser: "chrome" | "edge", apiVersion?: number
): Promise<ExtensionUpdate | undefined> {
  let best = version(current);
  if (!best || apiVersion === undefined) return;
  const response = await fetch(endpoint, {
    headers: {Accept: "application/vnd.github+json"},
    signal: AbortSignal.timeout(8000), credentials: "omit", redirect: "error", cache: "no-store"
  });
  if (!response.ok) throw new Error("release_check_failed");
  const releases: Release[] = await response.json();
  let selected: ExtensionUpdate | undefined;
  for (const release of releases) {
    if (release.draft !== false || release.prerelease !== false) continue;
    const tag = release.tag_name;
    if (!tag?.startsWith("extension-v")) continue;
    const candidate = tag.slice("extension-v".length);
    const parts = version(candidate);
    if (!parts || !newer(parts, best)) continue;
    const marker = `<!-- gaze-extension api=${apiVersion} queue=2 -->`;
    if (!release.body?.startsWith(marker)) continue;
    const name = `gaze-extension-${candidate}-${browser}.zip`;
    const url = `https://github.com/${project}/releases/download/${tag}/${name}`;
    if (!release.assets?.some(a => a.name === name && a.browser_download_url === url)) continue;
    best = parts;
    selected = {version: candidate, url, notes: release.body.slice(marker.length).trim()};
  }
  return selected;
}
