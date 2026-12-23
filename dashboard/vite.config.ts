import fs from "node:fs";
import path from "node:path";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import { compactDashboardPayload } from "./src/lib/hydrate";

function compactDashboardSnapshotPlugin(): Plugin {
  let outDir = "dist";
  let publicDir = path.resolve("public");
  let base = "/";
  let cachedDevSnapshot: {
    mtimeMs: number;
    size: number;
    json: string;
  } | null = null;

  return {
    name: "compact-dashboard-snapshot",
    configResolved(config) {
      outDir = path.resolve(config.root, config.build.outDir);
      publicDir = config.publicDir;
      base = config.base.endsWith("/") ? config.base : `${config.base}/`;
    },
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const pathname = (req.url || "").split("?")[0];
        if (pathname !== "/data.json" && pathname !== `${base}data.json`) {
          next();
          return;
        }
        const publicSnapshot = path.join(publicDir, "data.json");
        if (!fs.existsSync(publicSnapshot)) {
          next();
          return;
        }
        const stat = fs.statSync(publicSnapshot);
        if (
          !cachedDevSnapshot ||
          cachedDevSnapshot.mtimeMs !== stat.mtimeMs ||
          cachedDevSnapshot.size !== stat.size
        ) {
          const raw = JSON.parse(fs.readFileSync(publicSnapshot, "utf8"));
          const compacted = compactDashboardPayload(raw);
          cachedDevSnapshot = {
            mtimeMs: stat.mtimeMs,
            size: stat.size,
            json: JSON.stringify(compacted),
          };
        }
        res.setHeader("Content-Type", "application/json; charset=utf-8");
        res.setHeader("Cache-Control", "no-cache");
        res.end(cachedDevSnapshot.json);
      });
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
