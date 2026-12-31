import { memo, useEffect, useMemo, useRef, useState } from "react";
import { GitBranch, Layers, TrendingDown } from "lucide-react";
import { DashboardPayload } from "../../types";
import {
  formatCurrency,
  formatDecimal,
  formatPercent,
  formatSignedPercent,
  formatTokens,
} from "../../lib/formatters";
import {
  computeParetoFrontier,
  buildRunDerivedSupplement,
  LineageModelCohort,
  LineagePoint,
  resolveLineageModels,
} from "../../lib/lineage";
import {
  BENCHMARK_SUITES,
  type BenchmarkSuiteId,
  filterRunsBySuite,
  matchesBenchmarkSuite,
} from "../../lib/suites";
import { finite, readHashParams, writeHashParams } from "../../lib/workspace";
import { LabeledSummaryRegion } from "./LabeledSummaryRegion";
import { SegmentedToggleGroup } from "./SegmentedToggleGroup";
import { ModelExplorer } from "./ModelExplorer";
import { ParetoPlot } from "./ParetoPlot";
import { SrOnly } from "./SrOnly";
import { SuiteToolbar } from "./SuiteToolbar";

type CostAxisMode = "cost_per_run" | "cost_per_pass";

function tokenTotal(p: LineagePoint): number | null {
  const {
    mean_input_tokens: input,
    mean_cache_read_tokens: cache,
    mean_output_tokens: output,
  } = p;
  return finite(input) && finite(cache) && finite(output)
    ? input + cache + output
    : null;
}

function pickDefaultModel(cohorts: LineageModelCohort[]): string {
  if (!cohorts.length) return "";
  const priced = cohorts.filter((c) => c.hasPricing);
  if (!priced.length) return cohorts[0].model;
  const neon = priced.find(
    (c) => c.model === "gemini-4-neon" && c.points.length >= 4
  );
  if (neon) return neon.model;
  const neonHigh = priced.find(
    (c) => c.model === "gemini-4-neon-high" && c.points.length >= 4
  );
  if (neonHigh) return neonHigh.model;
  const sorted = [...priced].sort(
    (a, b) => b.points.length - a.points.length || b.totalRuns - a.totalRuns
  );
  return sorted[0].model;
}

const VERSION_ROLES: Record<string, string> = {
  baseline: "Plain agent prompt with no ICM rules — our reference benchmark.",
  icm_v1:
    "Original 5-stage contract with written intake, plan, exec, verify, and retro files.",
  icm_lite:
    "Lightweight 1-stage contract for small, single-file tasks (<150 LOC).",
  icm_v2: "Drops stage-file paperwork and injects a compact AST symbol map.",
  icm_v3:
    "Batches reads & edits into a fast 3-turn cadence with a cache-stable prefix.",
  icm_staged:
    "Splits planning and editing into two fresh sessions to shed exploration bloat.",
};

const IterationLineage = memo(function IterationLineage({
  data,
  explore = false,
}: {
  data: DashboardPayload;
  explore?: boolean;
}) {
  const [suite, setSuite] = useState<BenchmarkSuiteId>(() => {
    const requested = readHashParams().get("suite");
    return requested === "core_21" ||
      requested === "hard_multi" ||
      requested === "large_staged"
      ? requested
      : "all";
  });
  const { hasSuiteSlices, suiteCounts } = useMemo(() => {
    const taskSets: Record<BenchmarkSuiteId, Set<string>> = {
      all: new Set<string>(),
      core_21: new Set<string>(),
      hard_multi: new Set<string>(),
      large_staged: new Set<string>(),
    };
    for (const r of data.runs || []) {
      if (
        r.source_kind !== "live" ||
        r.is_simulation ||
        (r.evidence_status && r.evidence_status !== "verified") ||
        !r.task_id
      ) {
        continue;
      }
      for (const s of BENCHMARK_SUITES) {
        if (matchesBenchmarkSuite(r.task_id, s.id)) {
          taskSets[s.id].add(r.task_id);
        }
      }
    }
    return {
      hasSuiteSlices:
        taskSets.core_21.size > 0 ||
        taskSets.hard_multi.size > 0 ||
        taskSets.large_staged.size > 0,
      suiteCounts: {
        all: taskSets.all.size,
        core_21: taskSets.core_21.size,
        hard_multi: taskSets.hard_multi.size,
        large_staged: taskSets.large_staged.size,
      },
    };
  }, [data.runs]);
  const allGroups = useMemo(
    () => buildRunDerivedSupplement(data.runs || []),
    [data.runs]
  );
  const allCohorts = useMemo(
    () => resolveLineageModels(data, allGroups),
    [data, allGroups]
  );
  const scopedRuns = useMemo(
    () => filterRunsBySuite(data.runs || [], suite),
    [data.runs, suite]
  );
  const groups = useMemo(
    () => (suite === "all" ? allGroups : buildRunDerivedSupplement(scopedRuns)),
    [allGroups, scopedRuns, suite]
  );
  const cohorts = useMemo(() => {
    if (suite === "all") return allCohorts;
    const slicedPayload: DashboardPayload = {
      ...data,
      iteration_lineage: data.iteration_lineage
        ? { ...data.iteration_lineage, has_data: false, versions: [] }
        : undefined,
      runs: scopedRuns,
    };
    return resolveLineageModels(slicedPayload, groups);
  }, [allCohorts, data, groups, scopedRuns, suite]);
  const [peer, setPeer] = useState("");
  const [zoom, setZoom] = useState(1);
  const [focusPeer, setFocusPeer] = useState<string | null>(null);
  const [pinPeer, setPinPeer] = useState<string | null>(null);
  const pricedCohorts = useMemo(
    () => cohorts.filter((c) => c.hasPricing),
    [cohorts]
  );
  const unpricedCohorts = useMemo(
    () => cohorts.filter((c) => !c.hasPricing),
    [cohorts]
  );
  const [showUnpricedCohorts, setShowUnpricedCohorts] = useState<boolean>(
    () => readHashParams().get("unpriced") === "1"
  );
  const visibleCohorts = useMemo(
    () =>
      pricedCohorts.length > 0 && !showUnpricedCohorts
        ? pricedCohorts
        : cohorts,
    [cohorts, pricedCohorts, showUnpricedCohorts]
  );
  const [selectedModel, setSelectedModel] = useState<string>(() => {
    const requested = readHashParams().get("cohort");
    if (requested && visibleCohorts.some((c) => c.model === requested)) {
      return requested;
    }
    return pickDefaultModel(visibleCohorts);
  });
  const [costAxis, setCostAxis] = useState<CostAxisMode>(() =>
    readHashParams().get("axis") === "cost_per_run"
      ? "cost_per_run"
      : "cost_per_pass"
  );
  const [lockedVersion, setLockedVersion] = useState<string | null>(null);
  const [hoveredVersion, setHoveredVersion] = useState<string | null>(null);

  useEffect(() => {
    if (!visibleCohorts.length) return;
    if (!visibleCohorts.some((c) => c.model === selectedModel)) {
      changeModel(pickDefaultModel(visibleCohorts));
    }
  }, [visibleCohorts, selectedModel]);

  const activeCohort = useMemo(
    () =>
      visibleCohorts.find((c) => c.model === selectedModel) ||
      visibleCohorts[0] ||
      null,
    [visibleCohorts, selectedModel]
  );

  function changeModel(model: string, version: string | null = null) {
    setSelectedModel(model);
    setLockedVersion(version);
    setHoveredVersion(null);
    setZoom(1);
    setPeer("");
    setPinPeer(null);
    setFocusPeer(null);
  }
  const hasExplicitParams = useRef(
    Boolean(
      readHashParams().get("cohort") ||
      readHashParams().get("unpriced") ||
      readHashParams().get("axis") ||
      readHashParams().get("suite")
    )
  );
  const initialSelection = useRef({
    model: activeCohort?.model,
    unpriced: showUnpricedCohorts,
    axis: costAxis,
    suite,
  });

  useEffect(() => {
    if (!activeCohort) return;
    const changed =
      activeCohort.model !== initialSelection.current.model ||
      showUnpricedCohorts !== initialSelection.current.unpriced ||
      costAxis !== initialSelection.current.axis ||
      suite !== initialSelection.current.suite;
    if (!hasExplicitParams.current && !changed) return;
    hasExplicitParams.current = true;
    writeHashParams("overview", {
      cohort: activeCohort.model,
      unpriced: showUnpricedCohorts ? "1" : null,
      axis:
        activeCohort.hasPricing && costAxis === "cost_per_run"
          ? "cost_per_run"
          : null,
      suite: suite === "all" ? null : suite,
    });
  }, [activeCohort, showUnpricedCohorts, costAxis, suite]);

  if (!activeCohort || !activeCohort.points.length) {
    return (
      <section
        className="panel empty-state lineage-empty"
        id="model-lab"
        tabIndex={-1}
        aria-label="Iteration lineage and Pareto frontier"
      >
        <GitBranch size={28} />
        <h2>Iteration lineage starts with verified runs.</h2>
        <p>
          No live verified model cohorts are present in this snapshot to plot
          harness versions against the Pareto frontier.
        </p>
      </section>
    );
  }

  const hasPricing = activeCohort.hasPricing;
  const xAccessor = (p: LineagePoint): number | null => {
    if (!hasPricing) return p.mean_tools;
    return costAxis === "cost_per_pass"
      ? p.cost_per_passing_patch_usd
      : p.mean_cost_usd;
  };
  const xAxisLabel = !hasPricing
    ? "Avg Tool Calls (no USD rate)"
    : costAxis === "cost_per_pass"
      ? "Cost / Verified Pass (USD)"
      : "Cost / Run (USD)";

  const peers = cohorts.filter(
    (c) => c.hasPricing === hasPricing && c.model !== activeCohort.model
  );
  const comparison = peers.find((c) => c.model === peer);
  const peerPoint =
    comparison?.points.find((p) => p.version === (focusPeer || pinPeer)) ??
    comparison?.points.find((p) => finite(xAccessor(p)) && finite(p.pass_rate));
  const paretoSet = computeParetoFrontier(activeCohort.points, xAccessor);
  const baselinePoint = activeCohort.points.find(
    (p) => p.version === "baseline"
  );

  const plottedPoints = activeCohort.points.filter(
    (p) => finite(xAccessor(p)) && finite(p.pass_rate)
  );
  const omittedZeroPassPoints =
    hasPricing && costAxis === "cost_per_pass"
      ? activeCohort.points.filter(
          (p) => p.cost_per_passing_patch_usd === null && finite(p.pass_rate)
        )
      : [];

  const defaultFocusVersion =
    activeCohort.points.find(
      (p) => p.version !== "baseline" && paretoSet.has(p.version)
    )?.version ||
    plottedPoints[0]?.version ||
    activeCohort.points[0]?.version ||
    null;

  const inspectedVersion =
    hoveredVersion || lockedVersion || defaultFocusVersion;
  const inspectedPoint =
    activeCohort.points.find((p) => p.version === inspectedVersion) ||
    activeCohort.points[0];

  // Token-burn vs tool-call bar decomposition
  const hasTokenBars = activeCohort.points.some(
    (p) =>
      (finite(p.mean_input_tokens) && p.mean_input_tokens > 0) ||
      (finite(p.mean_cache_read_tokens) && p.mean_cache_read_tokens > 0) ||
      (finite(p.mean_output_tokens) && p.mean_output_tokens > 0)
  );
  const maxBarTotal = Math.max(
    1,
    ...activeCohort.points.map((p) =>
      hasTokenBars ? (tokenTotal(p) ?? 0) : p.mean_tools || 0
    )
  );

  const isRegression = (p: LineagePoint): boolean => {
    if (!baselinePoint || p.version === "baseline") return false;
    const basePass = baselinePoint.pass_rate;
    const pPass = p.pass_rate;
    const passImproved =
      finite(basePass) && finite(pPass) ? pPass > basePass + 1e-6 : false;
    if (hasPricing) {
      const bx = xAccessor(baselinePoint);
      const px = xAccessor(p);
      if (finite(bx) && finite(px)) return px > bx && !passImproved;
      return (
        finite(p.cost_delta_vs_baseline_pct) &&
        p.cost_delta_vs_baseline_pct > 0 &&
        !passImproved
      );
    }
    return (
      finite(baselinePoint.mean_tools) &&
      finite(p.mean_tools) &&
      p.mean_tools > baselinePoint.mean_tools &&
      !passImproved
    );
  };

  const animKey = `${activeCohort.model}-${hasPricing ? costAxis : "tools"}`;
  const baseX = baselinePoint ? xAccessor(baselinePoint) : null;
  const inspectedX = inspectedPoint ? xAccessor(inspectedPoint) : null;
  const change =
    finite(baseX) && baseX > 0 && finite(inspectedX)
      ? (inspectedX / baseX - 1) * 100
      : null;

  return (
    <>
      {explore && (
        <ModelExplorer
          cohorts={cohorts}
          groups={groups}
          allCohorts={allCohorts}
          allGroups={allGroups}
          suite={suite}
          onSuiteChange={hasSuiteSlices ? setSuite : undefined}
          onLocate={(c, p) => {
            if (!c.hasPricing) setShowUnpricedCohorts(true);
            if (c.hasPricing && !finite(p.cost_per_passing_patch_usd))
              setCostAxis("cost_per_run");
            changeModel(c.model, p.version);
            const el = document.getElementById("pareto-view");
            el?.focus({ preventScroll: true });
            el?.scrollIntoView({ block: "start" });
          }}
        />
      )}
      <section
        id="pareto-view"
        tabIndex={-1}
        className="panel lineage-panel"
        aria-labelledby="lineage-section-title"
      >
        <div className="panel-heading lineage-header">
          <div>
            <span className="eyebrow">
              <GitBranch size={13} /> ITERATION LINEAGE
            </span>
            <h2 id="lineage-section-title">Pareto frontier</h2>
            <p className="lineage-caption">
              {activeCohort.totalRuns} live runs · {activeCohort.taskCount}{" "}
              tasks · {paretoSet.size} Pareto optimal
            </p>
          </div>

          <div className="lineage-controls">
            {hasPricing ? (
              <SegmentedToggleGroup
                ariaLabel="Pareto X-axis cost metric"
                value={costAxis}
                onChange={(value) => {
                  setCostAxis(value);
                  setLockedVersion(null);
                  setPinPeer(null);
                  setZoom(1);
                }}
                options={[
                  { value: "cost_per_run", label: "Cost / Run (USD)" },
                  {
                    value: "cost_per_pass",
                    label: "Cost / Verified Pass (USD)",
                  },
                ]}
              />
            ) : (
              <span className="badge badge-amber">
                Avg Tool Calls (no USD rate)
              </span>
            )}
          </div>
        </div>

        {hasSuiteSlices && (
          <SuiteToolbar
            value={suite}
            onChange={setSuite}
            ariaLabel="Filter Pareto frontier by benchmark suite"
            controlsId="pareto-view"
            counts={suiteCounts}
          />
        )}

        <div className="lineage-model-pills">
          <label className="select-field">
            Model cohort
            <select
              value={activeCohort.model}
              onChange={(e) => changeModel(e.target.value)}
            >
              {visibleCohorts.map((c) => (
                <option key={c.model} value={c.model}>
                  {c.model} · {c.points.length}{" "}
                  {c.points.length === 1 ? "version" : "versions"}
                </option>
              ))}
            </select>
          </label>
          {peers.length > 0 && (
            <label className="select-field">
              Compare with
              <select
                value={comparison?.model ?? ""}
                onChange={(e) => {
                  setPeer(e.target.value);
                  setPinPeer(null);
                  setFocusPeer(null);
                  setZoom(1);
                }}
              >
                <option value="">No comparison</option>
                {peers.map((c) => (
                  <option key={c.model}>{c.model}</option>
                ))}
              </select>
            </label>
          )}
          {pricedCohorts.length > 0 && unpricedCohorts.length > 0 && (
            <button
              type="button"
              className={`lineage-pill lineage-pill-toggle ${showUnpricedCohorts ? "is-active" : ""}`}
              aria-pressed={showUnpricedCohorts}
              onClick={() => setShowUnpricedCohorts((cur) => !cur)}
            >
              {showUnpricedCohorts
                ? "Hide unpriced cohorts"
                : `Show unpriced quality cohorts (${unpricedCohorts.length})`}
            </button>
          )}
        </div>

        <div className="lineage-visual-grid">
          <div className="lineage-plot-card">
            <div className="plot-tools">
              <strong>{activeCohort.model}</strong>
              <div role="group" aria-label="Horizontal zoom">
                {[1, 1.5, 2].map((n) => (
                  <button
                    key={n}
                    type="button"
                    aria-pressed={n === zoom}
                    onClick={() => setZoom(n)}
                  >
                    {n}×
                  </button>
                ))}
              </div>
            </div>
            <ParetoPlot
              zoom={zoom}
              extent={comparison?.points}
              points={activeCohort.points}
              model={activeCohort.model}
              axis={xAxisLabel}
              priced={hasPricing}
              xValue={xAccessor}
              frontier={paretoSet}
              active={inspectedPoint?.version ?? ""}
              locked={lockedVersion}
              inspect={setHoveredVersion}
              select={(version) =>
                setLockedVersion((cur) => (cur === version ? null : version))
              }
              regression={isRegression}
            />
            {omittedZeroPassPoints.length > 0 && (
              <p className="lineage-omitted-note">
                Omitted from Cost / Verified Pass axis (0 verified passes,
                REP-06): {omittedZeroPassPoints.map((p) => p.label).join(", ")}
              </p>
            )}
          </div>
          {inspectedPoint && (
            <LabeledSummaryRegion
              as="section"
              className="lineage-readout"
              ariaLive="polite"
              ariaLabel="Selected harness version details"
            >
              <div
                className="lineage-readout-body"
                key={inspectedPoint.version}
              >
                <div className="lineage-readout-title">
                  <strong>{inspectedPoint.label}</strong>
                  <div className="lineage-readout-badges">
                    {paretoSet.has(inspectedPoint.version) && (
                      <span className="badge badge-green">Pareto optimal</span>
                    )}
                    {inspectedPoint.version === "baseline" && (
                      <span className="badge badge-neutral">Anchor</span>
                    )}
                    {isRegression(inspectedPoint) && (
                      <span className="badge badge-amber">
                        {hasPricing ? "Higher cost" : "More tools"}
                      </span>
                    )}
                  </div>
                </div>
                <dl className="lineage-readout-grid">
                  <div>
                    <dt>Pass rate</dt>
                    <dd className="mono">
                      {formatPercent(
                        inspectedPoint.pass_rate != null
                          ? inspectedPoint.pass_rate * 100
                          : null
                      )}{" "}
                      ({inspectedPoint.passed_count}/{inspectedPoint.n_runs})
                    </dd>
                  </div>
                  <div>
                    <dt>Cost / run</dt>
                    <dd className="mono">
                      {formatCurrency(inspectedPoint.mean_cost_usd)}
                    </dd>
                  </div>
                  <div>
                    <dt>$/pass</dt>
                    <dd className="mono">
                      {formatCurrency(
                        inspectedPoint.cost_per_passing_patch_usd
                      )}
                    </dd>
                  </div>
                  <div>
                    <dt>
                      {!hasPricing
                        ? "Tools"
                        : costAxis === "cost_per_run"
                          ? "$/run"
                          : "$/pass"}{" "}
                      vs baseline
                    </dt>
                    <dd
                      className={
                        change == null || change === 0
                          ? ""
                          : change < 0
                            ? "text-sea"
                            : "text-rust"
                      }
                    >
                      {change == null ? "—" : formatSignedPercent(change)}
                    </dd>
                  </div>
                  <div>
                    <dt>Avg tools</dt>
                    <dd className="mono">
                      {formatDecimal(inspectedPoint.mean_tools)}
                    </dd>
                  </div>
                  <div>
                    <dt>LLM calls</dt>
                    <dd className="mono">
                      {formatDecimal(inspectedPoint.mean_llm_calls)}
                    </dd>
                  </div>
                  <div>
                    <dt>Cache hit %</dt>
                    <dd className="mono">
                      {inspectedPoint.mean_cache_hit_ratio != null
                        ? formatPercent(
                            inspectedPoint.mean_cache_hit_ratio * 100
                          )
                        : "—"}
                    </dd>
                  </div>
                  <div>
                    <dt>Cache busts</dt>
                    <dd className="mono">
                      {inspectedPoint.total_cache_busts != null
                        ? String(inspectedPoint.total_cache_busts)
                        : "—"}
                    </dd>
                  </div>
                </dl>
                <p className="readout-note">
                  {lockedVersion === inspectedPoint.version
                    ? "Pinned. Select again to release. "
                    : ""}
                  Changes compare cohort averages. Task mix and sample sizes can
                  differ.
                </p>
              </div>
            </LabeledSummaryRegion>
          )}

          {comparison && (
            <>
              <div className="lineage-plot-card">
                <div className="plot-tools">
                  <strong>{comparison.model}</strong>
                  <span>Shared axes · {zoom}×</span>
                </div>
                <ParetoPlot
                  key={comparison.model}
                  points={comparison.points}
                  model={comparison.model}
                  extent={activeCohort.points}
                  zoom={zoom}
                  priced={hasPricing}
                  axis={xAxisLabel}
                  xValue={xAccessor}
                  frontier={computeParetoFrontier(comparison.points, xAccessor)}
                  active={peerPoint?.version ?? ""}
                  locked={pinPeer}
                  inspect={setFocusPeer}
                  select={(v) => setPinPeer((cur) => (cur === v ? null : v))}
                  regression={() => false}
                />
              </div>
              <section
                className="lineage-readout"
                aria-live="polite"
                aria-label="Comparison model details"
              >
                <div className="lineage-readout-title">
                  <strong>{peerPoint?.label ?? "No data"}</strong>
                </div>
                {peerPoint && (
                  <dl className="lineage-readout-grid">
                    <div>
                      <dt>Pass rate</dt>
                      <dd>
                        {formatPercent(
                          finite(peerPoint.pass_rate)
                            ? peerPoint.pass_rate * 100
                            : null
                        )}
                      </dd>
                    </div>
                    <div>
                      <dt>Passes / runs</dt>
                      <dd>
                        {peerPoint.passed_count}/{peerPoint.n_runs}
                      </dd>
                    </div>
                    <div>
                      <dt>Cost / run</dt>
                      <dd>{formatCurrency(peerPoint.mean_cost_usd)}</dd>
                    </div>
                    <div>
                      <dt>Cost / pass</dt>
                      <dd>
                        {formatCurrency(peerPoint.cost_per_passing_patch_usd)}
                      </dd>
                    </div>
                    <div>
                      <dt>Avg tools</dt>
                      <dd>{formatDecimal(peerPoint.mean_tools)}</dd>
                    </div>
                    <div>
                      <dt>Priced runs</dt>
                      <dd>{peerPoint.priced_n_runs}</dd>
                    </div>
                  </dl>
                )}
                <p className="readout-note">
                  Each model has its own frontier. The axes and bubble scale are
                  shared. Task mix can differ.
                </p>
              </section>
            </>
          )}
          <div className="lineage-bars-card">
            <div className="lineage-plot-head">
              <div>
                <h3>
                  {hasTokenBars
                    ? "Mean token composition per run"
                    : "Mean tool calls per run"}
                </h3>
                <p className="lineage-bars-sub">
                  {hasTokenBars
                    ? "Fresh input, prompt cache reads, and output tokens"
                    : "No positive token counts reported; showing tool calls instead"}
                </p>
              </div>
              {hasTokenBars && (
                <div className="lineage-legend">
                  <span>
                    <i className="dot-input" /> Fresh input
                  </span>
                  <span>
                    <i className="dot-cache" /> Cache read
                  </span>
                  <span>
                    <i className="dot-output" /> Output
                  </span>
                </div>
              )}
            </div>

            <div className="lineage-bars-list" key={`${animKey}-bars`}>
              {activeCohort.points.map((p, idx) => {
                const parts = [
                  ["Fresh input", p.mean_input_tokens],
                  ["Cache read", p.mean_cache_read_tokens],
                  ["Output", p.mean_output_tokens],
                ] as const;
                const tokens = tokenTotal(p);
                const total = hasTokenBars ? (tokens ?? 0) : p.mean_tools || 0;
                const trackPct = Math.min(100, (total / maxBarTotal) * 100);
                const shares = parts.map(([, value]) =>
                  finite(tokens) && tokens > 0 && finite(value)
                    ? (value / tokens) * 100
                    : null
                );
                const detail = parts
                  .map(([label, value], i) => {
                    const count = finite(value)
                      ? formatTokens(value)
                      : "unavailable";
                    const share = shares[i];
                    return (
                      label +
                      " " +
                      count +
                      (finite(share) ? " (" + formatPercent(share) + ")" : "")
                    );
                  })
                  .join(", ");
                const [inpShare, cacheShare, outShare] = shares.map(
                  (value) => value ?? 0
                );
                const isSelected = inspectedPoint?.version === p.version;

                return (
                  <button
                    key={p.version}
                    type="button"
                    className={`lineage-bar-row ${isSelected ? "is-active" : ""}`}
                    style={{ ["--bar-order" as string]: idx }}
                    aria-pressed={lockedVersion === p.version}
                    onMouseEnter={() => setHoveredVersion(p.version)}
                    onMouseLeave={() => setHoveredVersion(null)}
                    onFocus={() => setHoveredVersion(p.version)}
                    onBlur={() => setHoveredVersion(null)}
                    onClick={() =>
                      setLockedVersion((cur) =>
                        cur === p.version ? null : p.version
                      )
                    }
                  >
                    <div className="lineage-bar-top">
                      <span className="lineage-bar-name">
                        {p.label}
                        {paretoSet.has(p.version) && (
                          <span className="lineage-pareto-chip">Pareto</span>
                        )}
                      </span>
                      <span className="mono lineage-bar-total">
                        {hasTokenBars
                          ? tokens === null
                            ? "Total unavailable"
                            : `${formatTokens(tokens)} tok`
                          : `${formatDecimal(p.mean_tools)} calls`}
                      </span>
                    </div>

                    <div
                      className="lineage-bar-track"
                      style={{ width: `${trackPct}%` }}
                      aria-hidden="true"
                    >
                      {hasTokenBars ? (
                        <>
                          {inpShare > 0 && (
                            <span
                              className="seg-input"
                              style={{ width: `${inpShare}%` }}
                            />
                          )}
                          {cacheShare > 0 && (
                            <span
                              className="seg-cache"
                              style={{ width: `${cacheShare}%` }}
                            />
                          )}
                          {outShare > 0 && (
                            <span
                              className="seg-output"
                              style={{ width: `${outShare}%` }}
                            />
                          )}
                        </>
                      ) : (
                        <span
                          className={
                            p.version === "baseline"
                              ? "seg-baseline"
                              : "seg-input"
                          }
                          style={{ width: "100%" }}
                        />
                      )}
                    </div>
                    <div className="lineage-bar-meta mono">
                      <span>{formatDecimal(p.mean_llm_calls)} turns</span>
                      <span>
                        {formatDecimal(p.mean_tools_per_call)} tools/turn
                      </span>
                      <span>
                        {p.mean_cache_hit_ratio != null
                          ? `${formatPercent(p.mean_cache_hit_ratio * 100)} cache hit`
                          : "Cache —"}
                      </span>
                      <span>
                        {p.total_cache_busts != null
                          ? `${p.total_cache_busts} cache resets`
                          : "Resets —"}
                      </span>
                    </div>
                    {hasTokenBars && <SrOnly>{` ${detail}. `}</SrOnly>}
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        <div className="lineage-spotlight-wrap">
          <div
            className="lineage-version-pills"
            role="group"
            aria-label="Inspect workflow version"
          >
            {activeCohort.points.map((p) => {
              const active = inspectedPoint?.version === p.version;
              const isPareto = paretoSet.has(p.version);
              return (
                <button
                  key={p.version}
                  type="button"
                  className={`lineage-pill ${active ? "is-active" : ""}`}
                  aria-pressed={active}
                  onClick={() =>
                    setLockedVersion((cur) =>
                      cur === p.version ? null : p.version
                    )
                  }
                >
                  <span>{p.label}</span>
                  {isPareto && (
                    <span className="lineage-pareto-chip">Pareto</span>
                  )}
                </button>
              );
            })}
          </div>

          {inspectedPoint && (
            <article className="lineage-spotlight">
              <div className="lineage-card-head">
                <div>
                  <span
                    className={`badge ${inspectedPoint.version === "baseline" ? "badge-neutral" : "badge-purple"}`}
                  >
                    {inspectedPoint.label}
                  </span>
                  {paretoSet.has(inspectedPoint.version) && (
                    <span className="badge badge-green">Pareto optimal</span>
                  )}
                  {isRegression(inspectedPoint) && (
                    <span className="badge badge-amber">
                      <TrendingDown size={12} />{" "}
                      {hasPricing ? "Higher cost" : "More tools"}
                    </span>
                  )}
                </div>
                <span className="mono lineage-card-runs">
                  {inspectedPoint.passed_count}/{inspectedPoint.n_runs} passed
                  {" · "}
                  {hasPricing
                    ? formatCurrency(inspectedPoint.mean_cost_usd)
                    : `${formatDecimal(inspectedPoint.mean_tools)} tools`}
                  {inspectedPoint.version !== "baseline" &&
                    finite(inspectedPoint.cost_delta_vs_baseline_pct) &&
                    ` per run (${formatSignedPercent(inspectedPoint.cost_delta_vs_baseline_pct)} matched cost vs baseline)`}
                </span>
              </div>
              {VERSION_ROLES[inspectedPoint.version] && (
                <p className="lineage-spotlight-role">
                  {VERSION_ROLES[inspectedPoint.version]}
                </p>
              )}
              {inspectedPoint.hypothesis && (
                <p className="lineage-card-hypothesis">
                  {inspectedPoint.hypothesis}
                </p>
              )}
              {inspectedPoint.changes_from_prev.length > 0 && (
                <ul className="lineage-card-changes">
                  {inspectedPoint.changes_from_prev.map((change, i) => (
                    <li key={i}>{change}</li>
                  ))}
                </ul>
              )}
            </article>
          )}

          <details className="lineage-all-versions">
            <summary>
              Compare all {activeCohort.points.length} version notes
            </summary>
            <div className="lineage-cards-grid">
              {activeCohort.points.map((p) => {
                const isPareto = paretoSet.has(p.version);
                const active = inspectedPoint?.version === p.version;
                const regressed = isRegression(p);
                return (
                  <article
                    key={p.version}
                    className={`lineage-card ${active ? "is-active" : ""}`}
                  >
                    <div className="lineage-card-head">
                      <div>
                        <button
                          type="button"
                          className="lineage-card-trigger"
                          aria-pressed={lockedVersion === p.version}
                          onFocus={() => setHoveredVersion(p.version)}
                          onBlur={() => setHoveredVersion(null)}
                          onClick={() =>
                            setLockedVersion((cur) =>
                              cur === p.version ? null : p.version
                            )
                          }
                        >
                          <span
                            className={`badge ${p.version === "baseline" ? "badge-neutral" : "badge-purple"}`}
                          >
                            {p.label}
                          </span>
                        </button>
                        {isPareto && (
                          <span className="badge badge-green">Pareto</span>
                        )}
                        {regressed && (
                          <span className="badge badge-amber">
                            <TrendingDown size={12} /> Regression
                          </span>
                        )}
                      </div>
                      <span className="mono lineage-card-runs">
                        {p.passed_count}/{p.n_runs} passed
                      </span>
                    </div>

                    {p.hypothesis && (
                      <p className="lineage-card-hypothesis">{p.hypothesis}</p>
                    )}

                    {p.changes_from_prev.length > 0 && (
                      <ul className="lineage-card-changes">
                        {p.changes_from_prev.map((change, i) => (
                          <li key={i}>{change}</li>
                        ))}
                      </ul>
                    )}

                    <div className="lineage-card-deltas mono">
                      <span>
                        <Layers size={12} />{" "}
                        {hasPricing
                          ? formatCurrency(p.mean_cost_usd)
                          : `${formatDecimal(p.mean_tools)} tools`}
                      </span>
                      <span>
                        {p.version === "baseline"
                          ? "Baseline anchor"
                          : finite(p.cost_delta_vs_baseline_pct)
                            ? `${formatSignedPercent(p.cost_delta_vs_baseline_pct)} matched cost vs baseline`
                            : p.mean_cache_hit_ratio != null
                              ? `${formatPercent(p.mean_cache_hit_ratio * 100)} cache`
                              : "Unpriced"}
                      </span>
                    </div>
                  </article>
                );
              })}
            </div>
          </details>
        </div>
      </section>
    </>
  );
});

export default IterationLineage;
