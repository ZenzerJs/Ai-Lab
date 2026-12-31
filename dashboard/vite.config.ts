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
  return {
    name: "compact-dashboard-snapshot",
    apply: "build",
    configResolved(config) {
      outDir = path.resolve(config.root, config.build.outDir);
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
