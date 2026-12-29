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
  LineageModelCohort,
  LineagePoint,
  resolveLineageModels,
} from "../../lib/lineage";
import { finite, readHashParams, writeHashParams } from "../../lib/workspace";
import { LabeledSummaryRegion } from "./LabeledSummaryRegion";
import { SegmentedToggleGroup } from "./SegmentedToggleGroup";
import { ParetoPlot } from "./ParetoPlot";
import { SrOnly } from "./SrOnly";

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
  const maxVersions = Math.max(...priced.map((c) => c.points.length));
  const flash = priced.find(
    (c) => c.model === "gemini-3.8-flash-low" && c.points.length === maxVersions
  );
  return flash ? flash.model : priced[0].model;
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
}: {
  data: DashboardPayload;
}) {
  const cohorts = useMemo(() => resolveLineageModels(data), [data]);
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
    readHashParams().get("axis") === "cost_per_pass"
      ? "cost_per_pass"
      : "cost_per_run"
  );
  const [lockedVersion, setLockedVersion] = useState<string | null>(null);
  const [hoveredVersion, setHoveredVersion] = useState<string | null>(null);

  useEffect(() => {
    if (!visibleCohorts.length) return;
    if (!visibleCohorts.some((c) => c.model === selectedModel)) {
      setSelectedModel(pickDefaultModel(visibleCohorts));
    }
  }, [visibleCohorts, selectedModel]);

  const activeCohort = useMemo(
    () =>
      visibleCohorts.find((c) => c.model === selectedModel) ||
      visibleCohorts[0] ||
      null,
    [visibleCohorts, selectedModel]
  );

  useEffect(() => {
    setLockedVersion(null);
    setHoveredVersion(null);
  }, [activeCohort?.model, costAxis]);

  const hasExplicitParams = useRef(
    Boolean(
      readHashParams().get("cohort") ||
      readHashParams().get("unpriced") ||
      readHashParams().get("axis")
    )
  );
  const initialSelection = useRef({
    model: activeCohort?.model,
    unpriced: showUnpricedCohorts,
    axis: costAxis,
  });

  useEffect(() => {
    if (!activeCohort) return;
    const changed =
      activeCohort.model !== initialSelection.current.model ||
      showUnpricedCohorts !== initialSelection.current.unpriced ||
      costAxis !== initialSelection.current.axis;
    if (!hasExplicitParams.current && !changed) return;
    hasExplicitParams.current = true;
    writeHashParams("overview", {
      cohort: activeCohort.model,
      unpriced: showUnpricedCohorts ? "1" : null,
      axis:
        activeCohort.hasPricing && costAxis === "cost_per_pass"
          ? "cost_per_pass"
          : null,
    });
  }, [activeCohort, showUnpricedCohorts, costAxis]);

  if (!activeCohort || !activeCohort.points.length) {
    return (
      <section
        className="panel empty-state lineage-empty"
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
    <section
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
            {activeCohort.totalRuns} live runs · {activeCohort.taskCount} tasks
            · {paretoSet.size} Pareto optimal
          </p>
        </div>

        <div className="lineage-controls">
          {hasPricing ? (
            <SegmentedToggleGroup
              ariaLabel="Pareto X-axis cost metric"
              value={costAxis}
              onChange={setCostAxis}
              options={[
                { value: "cost_per_run", label: "Cost / Run (USD)" },
                { value: "cost_per_pass", label: "Cost / Verified Pass (USD)" },
              ]}
            />
          ) : (
            <span className="badge badge-amber">
              Avg Tool Calls (no USD rate)
            </span>
          )}
        </div>
      </div>

      <div className="lineage-model-pills">
        <label className="select-field">
          Model cohort
          <select
            value={activeCohort.model}
            onChange={(e) => setSelectedModel(e.target.value)}
          >
            {visibleCohorts.map((c) => (
              <option key={c.model} value={c.model}>
                {c.model} · {c.points.length}{" "}
                {c.points.length === 1 ? "version" : "versions"}
              </option>
            ))}
          </select>
        </label>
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
          <ParetoPlot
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
            <div className="lineage-readout-body" key={inspectedPoint.version}>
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
                    {formatCurrency(inspectedPoint.cost_per_passing_patch_usd)}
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
                      ? formatPercent(inspectedPoint.mean_cache_hit_ratio * 100)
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
  );
});

export default IterationLineage;
