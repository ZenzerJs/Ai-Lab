import fs from "node:fs";
import path from "node:path";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import { compactDashboardPayload } from "./src/lib/hydrate";

function compactDashboardSnapshotPlugin(): Plugin {
  let outDir = "dist";
  return {
    name: "compact-dashboard-snapshot",
    apply: "build",
    configResolved(config) {
      outDir = path.resolve(config.root, config.build.outDir);
    },
    closeBundle() {
      const builtSnapshot = path.join(outDir, "data.json");
      if (!fs.existsSync(builtSnapshot)) return;
      const raw = JSON.parse(fs.readFileSync(builtSnapshot, "utf8"));
      const compacted = compactDashboardPayload(raw);
      fs.writeFileSync(builtSnapshot, JSON.stringify(compacted), "utf8");
    },
  };
}

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [react(), compactDashboardSnapshotPlugin()],
  base: process.env.VITE_BASE_PATH ?? "/",
  server: {
    port: 5173,
    host: true,
  },
});
