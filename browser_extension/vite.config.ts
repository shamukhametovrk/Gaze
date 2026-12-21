import { defineConfig } from "vite";
import { copyFileSync } from "node:fs";
export default defineConfig({
  plugins: [{
    name: "extension-manifest",
    closeBundle() { copyFileSync("manifest.json", "dist/manifest.json"); }
  }],
  build: {
    rollupOptions: {
      input: { popup: "popup.html", setup: "setup.html", background: "src/background.ts" },
      output: { entryFileNames: "[name].js" }
    }
  }
});
