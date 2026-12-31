import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { AlertTriangle, CheckCircle2, RefreshCw } from "lucide-react";
import { DashboardPayload, RunRecord } from "./types";
import { hydrateDashboardPayload, RawDashboardPayload } from "./lib/hydrate";
import { getPublicUrl } from "./lib/utils";
import {
  splitReviewedCostPayload,
  requireReviewedSnapshotBytes,
} from "./lib/costReview";
import { BenchmarkVersionScope } from "./components/workspace/BenchmarkVersionScope";
import { projectBenchmarkVersions } from "./lib/benchmarkVersionProjection";
import { HistoricalCostNotice } from "./components/workspace/HistoricalCostNotice";
import { ProvisionalCampaignContext } from "./components/workspace/ProvisionalCampaignContext";
import {
  Destination,
  downloadJson,
  HASH_PARAMS_CHANGE_EVENT,
  readDestination,
  readRouteContext,
} from "./lib/workspace";
import { Shell } from "./components/workspace/Shell";
import { Overview } from "./components/workspace/Overview";

const Experiments = lazy(() => import("./components/workspace/Experiments"));
const Analytics = lazy(() => import("./components/workspace/Analytics"));
const Simulator = lazy(() => import("./components/workspace/Simulator"));
const Evidence = lazy(() => import("./components/workspace/Evidence"));
const Workbench = lazy(() => import("./components/workspace/Workbench"));

function LoadingView() {
  return (
    <div
      className="workspace-loading"
      role="status"
      aria-label="Loading workspace"
    >
      <span className="eyebrow">GETTING THE LAB READY</span>
      <div className="loading-title" />
      <div className="loading-hero" />
      <div className="loading-cards">
        <div />
        <div />
        <div />
      </div>
      <span className="sr-only">Loading benchmark snapshot…</span>
    </div>
  );
}

export function App() {
  const [data, setData] = useState<DashboardPayload | null>(null);
  const [fullData, setFullData] = useState<DashboardPayload | null>(null);
  const [observations, setObservations] = useState<RunRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [active, setActive] = useState(readDestination);
  const [routeContext, setRouteContext] = useState<string | null>(() =>
    readRouteContext(readDestination())
  );
  const [visited, setVisited] = useState<Destination[]>(() => [
    readDestination(),
  ]);
  const request = useRef<AbortController | null>(null);
  const [refreshCount, setRefreshCount] = useState(0);
  const [excludeLegacy, setExcludeLegacy] = useState(false);
  const projected = useMemo(
    () =>
      data
        ? projectBenchmarkVersions(
            data,
            observations,
            excludeLegacy,
            Boolean(fullData?.cost_review)
          )
        : null,
    [data, observations, excludeLegacy, fullData]
  );
  const analysisData = projected?.data ?? null;

  const fetchData = useCallback(async () => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setError(null);
    try {
      const response = await fetch(getPublicUrl("data.json"), {
        cache: "no-cache",
        signal: controller.signal,
      });
      if (!response.ok)
        throw new Error(`Snapshot request failed (HTTP ${response.status}).`);
      const bytes = await response.arrayBuffer();
      await requireReviewedSnapshotBytes(bytes);
      const raw: RawDashboardPayload = JSON.parse(
        new TextDecoder().decode(bytes)
      );
      if (
        !raw ||
        !Array.isArray(raw.runs) ||
        !Array.isArray(raw.tasks) ||
        !raw.cumulative ||
        !Array.isArray(raw.pricing)
      ) {
        throw new Error("The snapshot is missing required benchmark records.");
      }
      const json = hydrateDashboardPayload(raw);
      const reviewed = splitReviewedCostPayload(json);
      if (controller.signal.aborted) return;
      setFullData(json);
      setData(reviewed.comparison);
      setObservations(reviewed.observations);
      setRefreshCount((count) => count + 1);
    } catch (cause) {
      if (controller.signal.aborted) return;
      setError(
        cause instanceof Error
          ? cause.message
          : "The benchmark snapshot could not be loaded."
      );
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchData();
    return () => request.current?.abort();
  }, [fetchData]);
  useEffect(() => {
    const navigate = () => {
      const destination = readDestination();
      setActive(destination);
      setRouteContext(readRouteContext(destination));
      setVisited((pages) =>
        pages.includes(destination) ? pages : [...pages, destination]
      );
      window.scrollTo({ top: 0, behavior: "instant" });
    };
    const syncContext = () => {
      setRouteContext(readRouteContext(readDestination()));
    };
    window.addEventListener("hashchange", navigate);
    window.addEventListener(HASH_PARAMS_CHANGE_EVENT, syncContext);
    return () => {
      window.removeEventListener("hashchange", navigate);
      window.removeEventListener(HASH_PARAMS_CHANGE_EVENT, syncContext);
    };
  }, []);

  const demo =
    data &&
    (data.is_demo_report ||
      data.is_simulation ||
      !data.cumulative.has_measured_data);
  const empty = data && !data.runs.length && !data.tasks.length;
  return (
    <Shell
      active={active}
      routeContext={routeContext}
      generatedAt={data?.generated_at}
      loading={loading}
      canExport={Boolean(fullData)}
      onRefresh={fetchData}
      onExport={() => fullData && downloadJson(fullData, "ai-lab-report.json")}
    >
      {error && (
        <div className="notice notice-error" role="alert">
          <AlertTriangle size={20} />
          <div>
            <strong>Couldn't load the latest snapshot.</strong>
            <p>
              {error} Check your connection and try again.
              {data ? " Showing the last loaded snapshot." : ""}
            </p>
          </div>
          <button
            className="button button-outline"
            onClick={fetchData}
            disabled={loading}
          >
            <RefreshCw size={15} />
            Retry
          </button>
        </div>
      )}
      {fullData?.cost_review && (
        <HistoricalCostNotice
          review={fullData.cost_review}
          observations={observations}
        />
      )}
      {projected && (
        <BenchmarkVersionScope
          exclude={excludeLegacy}
          onChange={setExcludeLegacy}
          summary={projected.summary}
        />
      )}
      {demo && (
        <div
          className="notice notice-amber"
          data-testid={
            data?.is_demo_report
              ? "demo-fixture-banner"
              : "evidence-status-banner"
          }
        >
          <AlertTriangle size={20} />
          <div>
            <strong>
              {data?.is_demo_report
                ? "Demo / fixture data · measured headlines unavailable"
                : data?.is_simulation
                  ? "Simulation snapshot · measured headlines unavailable"
                  : "Measured headlines unavailable"}
            </strong>
            <p>
              This snapshot has no eligible measured headline results. Inspect
              record provenance in the evidence ledger.
            </p>
          </div>
        </div>
      )}
      {empty && (
        <div className="notice notice-purple">
          <CheckCircle2 size={20} />
          <div>
            <strong>Your workspace is ready for its first result.</strong>
            <p>
              No experiment records in this snapshot. Add verified runs to the
              project, then refresh the data.
            </p>
          </div>
        </div>
      )}
      {loading && !data ? (
        <LoadingView />
      ) : (
        visited.map((page) => (
          <div key={page} hidden={active !== page} className="workspace-page">
            <Suspense fallback={<LoadingView />}>
              {page === "sandboxes" ? (
                <Workbench active={active === page} />
              ) : data ? (
                <>
                  {page === "overview" && (
                    <Overview data={analysisData || data} />
                  )}
                  {page === "tasks" && (
                    <Experiments data={analysisData || data} />
                  )}
                  {page === "analytics" && (
                    <ProvisionalCampaignContext.Provider
                      value={projected?.observations ?? observations}
                    >
                      <Analytics data={analysisData || data} />
                    </ProvisionalCampaignContext.Provider>
                  )}
                  {page === "simulator" && (
                    <Simulator
                      data={analysisData || data}
                      versionFiltered={Boolean(
                        projected?.summary.scopedProjection
                      )}
                    />
                  )}
                  {page === "audit" && (
                    <Evidence
                      data={fullData || data}
                      pinnedLegacy={Boolean(fullData?.cost_review)}
                    />
                  )}
                </>
              ) : (
                !error && <LoadingView />
              )}
            </Suspense>
          </div>
        ))
      )}
      <span className="sr-only" role="status">
        {!loading && fullData && refreshCount > 1
          ? `Snapshot refreshed. ${fullData.runs.length} records loaded.`
          : ""}
      </span>
    </Shell>
  );
}
