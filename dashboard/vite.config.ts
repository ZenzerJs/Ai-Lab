import fs from "node:fs";
import { createHash } from "node:crypto";
import path from "node:path";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import {
  compactDashboardPayload,
  hydrateDashboardPayload,
} from "./src/lib/hydrate";
import {
  splitReviewedCostPayload,
  REVIEWED_RAW_SHA,
  REVIEWED_COMPACT_SHA,
} from "./src/lib/costReview";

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
      if (!fs.existsSync(builtSnapshot))
        throw new Error("Reviewed snapshot missing; refusing to publish.");
      const source = fs.readFileSync(builtSnapshot);
      if (
        createHash("sha256").update(source).digest("hex") !== REVIEWED_RAW_SHA
      )
        throw new Error(
          "Reviewed snapshot bytes changed; source reconciliation required before publishing."
        );
      const raw = JSON.parse(source.toString("utf8"));
      splitReviewedCostPayload(hydrateDashboardPayload(raw));
      const compacted = JSON.stringify(compactDashboardPayload(raw));
      if (
        createHash("sha256").update(compacted).digest("hex") !==
        REVIEWED_COMPACT_SHA
      )
        throw new Error(
          "Reviewed compact snapshot changed; recheck hydration before publishing."
        );
      fs.writeFileSync(builtSnapshot, compacted, "utf8");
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
