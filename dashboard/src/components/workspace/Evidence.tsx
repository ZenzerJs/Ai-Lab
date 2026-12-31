import { Fragment, memo, useEffect, useMemo, useState } from "react";
import {
  ArrowDownToLine,
  ArrowDownUp,
  ChevronLeft,
  ChevronRight,
  Search,
  ShieldCheck,
  ShieldAlert,
} from "lucide-react";
import { DashboardPayload } from "../../types";
import { benchmarkVersion } from "../../lib/benchmarkVersions";
import { BenchmarkVersionBadge } from "./BenchmarkVersionScope";
import {
  downloadJson,
  finite,
  readDestination,
  readHashParams,
  snapshotDate,
  writeHashParams,
} from "../../lib/workspace";
import { isPricedRun, pricingSplit } from "../../lib/analytics";
import {
  formatArm,
  formatCurrency,
  formatPercent,
  formatTokens,
} from "../../lib/formatters";
import { ProviderIcon } from "./ProviderIcon";
import { AccessibleLabel } from "./SrOnly";

const Evidence = memo(function Evidence({
  data,
  pinnedLegacy = false,
}: {
  data: DashboardPayload;
  pinnedLegacy?: boolean;
}) {
  const runs = useMemo(() => data.runs || [], [data.runs]);
  const {
    verifiedCount,
    eligibleCount,
    taskOptions,
    modelOptions,
    armOptions,
    sourceOptions,
    evidenceOptions,
  } = useMemo(() => {
    let verified = 0;
    let eligible = 0;
    const taskSet = new Set<string>();
    const modelSet = new Set<string>();
    const armSet = new Set<string>();
    const sourceSet = new Set<string>();
    const evidenceSet = new Set<string>();
    for (const run of runs) {
      if (run.evidence_status === "verified") verified += 1;
      if (run.is_comparison_eligible) eligible += 1;
      taskSet.add(run.task_id);
      if (run.model) modelSet.add(run.model);
      armSet.add(run.arm);
      sourceSet.add(run.source_kind || "unknown");
      evidenceSet.add(run.evidence_status || "missing");
    }
    return {
      verifiedCount: verified,
      eligibleCount: eligible,
      taskOptions: Array.from(taskSet).sort(),
      modelOptions: Array.from(modelSet).sort(),
      armOptions: Array.from(armSet).sort(),
      sourceOptions: Array.from(sourceSet).sort(),
      evidenceOptions: Array.from(evidenceSet).sort(),
    };
  }, [runs]);
  const {
    priced: pricedCount,
    unpriced: unpricedCount,
    unpricedPassed: unpricedPassedCount,
  } = useMemo(() => pricingSplit(runs), [runs]);
  const defaultCost = pricedCount > 0 ? "priced" : "all";
  const [query, setQuery] = useState("");
  const [task, setTask] = useState("all");
  const [model, setModel] = useState("all");
  const [arm, setArm] = useState("all");
  const [source, setSource] = useState("all");
  const [evidence, setEvidence] = useState("all");
  const [cost, setCost] = useState(() => {
    if (
      readDestination() === "audit" &&
      readHashParams().get("unpriced") === "1"
    ) {
      return "all";
    }
    return defaultCost;
  });
  const [compact, setCompact] = useState(false);
  const [expanded, setExpanded] = useState<Set<number>>(() => new Set());
  const [ascending, setAscending] = useState(true);
  const [page, setPage] = useState(1);
  const [exported, setExported] = useState(false);
  useEffect(() => {
    writeHashParams("audit", { unpriced: cost !== "priced" ? "1" : null });
  }, [cost]);
  const filtered = useMemo(
    () =>
      runs
        .filter(
          (run) =>
            (task === "all" || run.task_id === task) &&
            (model === "all" || run.model === model) &&
            (arm === "all" || run.arm === arm) &&
            (source === "all" || (run.source_kind || "unknown") === source) &&
            (evidence === "all" ||
              (run.evidence_status || "missing") === evidence) &&
            (cost === "all" ||
              (cost === "priced" ? isPricedRun(run) : !isPricedRun(run))) &&
            `${run.id} ${run.task_id} ${run.model} ${run.arm} ${formatArm(run.arm)} ${run.evidence_ref || ""} ${run.notes || ""}`
              .toLowerCase()
              .includes(query.toLowerCase())
        )
        .sort((a, b) => (ascending ? a.id - b.id : b.id - a.id)),
    [runs, query, task, model, arm, source, evidence, cost, ascending]
  );
  const pages = Math.max(1, Math.ceil(filtered.length / 10));
  const currentPage = Math.min(page, pages);
  const rows = filtered.slice((currentPage - 1) * 10, currentPage * 10);
  const reset = () => {
    setQuery("");
    setTask("all");
    setModel("all");
    setArm("all");
    setSource("all");
    setEvidence("all");
    setCost(defaultCost);
    setPage(1);
  };
  return (
    <>
      <div className="page-heading">
        <div>
          <div className="eyebrow">RUN HISTORY</div>
          <h1>Evidence ledger</h1>
          <p>
            Trace results to individual runs and export the records that match
            your filters. The revision switch never removes records from this
            ledger.
          </p>
        </div>
        <span className="badge badge-purple">
          <ShieldCheck size={14} />
          Provenance ledger
        </span>
      </div>
      <section
        className="ledger-summary evidence-totals"
        aria-label="Full snapshot"
      >
        <div>
          <span>Total records</span>
          <strong>{data.runs?.length || 0}</strong>
        </div>
        <div>
          <span>Recorded verified evidence status</span>
          <strong>{verifiedCount}</strong>
          {data.runs?.length > 0 && (
            <div className="record-ratio">
              <span className="meter-track" aria-hidden="true">
                <i
                  style={{
                    width: `${(100 * verifiedCount) / data.runs.length}%`,
                  }}
                />
              </span>
              {((100 * verifiedCount) / data.runs.length).toFixed(1)}%
            </div>
          )}
        </div>
        <div>
          <span>Recorded comparison eligible</span>
          <strong>{eligibleCount}</strong>
          {data.runs?.length > 0 && (
            <div className="record-ratio">
              <span className="meter-track" aria-hidden="true">
                <i
                  style={{
                    width: `${(100 * eligibleCount) / data.runs.length}%`,
                  }}
                />
              </span>
              {((100 * eligibleCount) / data.runs.length).toFixed(1)}%
            </div>
          )}
        </div>
        <div>
          <span>Snapshot</span>
          <strong className="date-value">
            {snapshotDate(data.generated_at)}
          </strong>
        </div>
      </section>
      <section className="panel">
        <div className="ledger-toolbar">
          <label className="search-field">
            <Search size={18} />
            <span className="sr-only">Search evidence</span>
            <input
              placeholder="Search task, model, or evidence…"
              value={query}
              onChange={(event) => {
                setQuery(event.target.value);
                setPage(1);
              }}
            />
          </label>
          <span role="status" className="result-count">
            {filtered.length} of {data.runs?.length || 0} records
          </span>
          <div className="ledger-toolbar-actions">
            <button
              type="button"
              className="button button-outline"
              aria-pressed={compact}
              onClick={() => setCompact(!compact)}
            >
              Compact rows
            </button>
            {pricedCount > 0 && unpricedCount > 0 && (
              <button
                type="button"
                className="button button-outline"
                aria-pressed={cost !== "priced"}
                onClick={() => {
                  setCost((cur) => (cur === "priced" ? "all" : "priced"));
                  setPage(1);
                }}
              >
                {cost === "priced"
                  ? `Show unpriced quality history (${unpricedPassedCount}/${unpricedCount} pass)`
                  : `Priced runs only (${pricedCount})`}
              </button>
            )}
            <button
              className="button button-outline"
              onClick={() => {
                downloadJson(
                  {
                    generated_at: data.generated_at,
                    build_identity: data.build_identity,
                    filters: {
                      query,
                      task,
                      model,
                      arm,
                      source,
                      evidence,
                      cost,
                    },
                    runs: filtered,
                  },
                  "ai-lab-evidence.json"
                );
                setExported(true);
              }}
            >
              <ArrowDownToLine size={16} />
              Export filtered JSON
            </button>
          </div>
        </div>
        <div className="ledger-filters">
          {[
            {
              label: "Task",
              value: task,
              set: setTask,
              values: taskOptions,
            },
            {
              label: "Model",
              value: model,
              set: setModel,
              values: modelOptions,
            },
            {
              label: "Arm",
              value: arm,
              set: setArm,
              values: armOptions,
            },
            {
              label: "Source",
              value: source,
              set: setSource,
              values: sourceOptions,
            },
            {
              label: "Cost",
              value: cost,
              set: setCost,
              values: ["priced", "unpriced"],
            },
            {
              label: "Evidence status",
              value: evidence,
              set: setEvidence,
              values: evidenceOptions,
            },
          ].map((filter) => (
            <label className="field-label" key={filter.label}>
              {filter.label}
              <select
                value={filter.value}
                onChange={(event) => {
                  filter.set(event.target.value);
                  setPage(1);
                }}
              >
                <option value="all">
                  {filter.label === "Evidence status"
                    ? "All statuses"
                    : `All ${filter.label.toLowerCase()}s`}
                </option>
                {filter.values.map((value) => (
                  <option value={value} key={value}>
                    {filter.label === "Arm"
                      ? formatArm(value)
                      : filter.label === "Cost"
                        ? value === "priced"
                          ? "Priced only"
                          : "Unpriced only"
                        : value}
                  </option>
                ))}
              </select>
            </label>
          ))}
          <button className="button button-quiet" onClick={reset}>
            Clear filters
          </button>
        </div>
        <div
          className="table-scroll"
          role="region"
          aria-label="Evidence records"
          tabIndex={0}
        >
          <table
            className="data-table evidence-table"
            data-density={compact ? "compact" : "standard"}
          >
            <caption className="sr-only">
              Source evidence and costs for each agent run
            </caption>
            <thead>
              <tr>
                <th
                  scope="col"
                  aria-sort={ascending ? "ascending" : "descending"}
                >
                  <button
                    className="sort-button"
                    onClick={() => setAscending((value) => !value)}
                  >
                    Run <ArrowDownUp size={13} />
                  </button>
                </th>
                <th scope="col">Experiment / model</th>
                <th scope="col">Arm / source</th>
                <th scope="col">Contract</th>
                <th scope="col" className="num-col">
                  Input tokens
                </th>
                <th scope="col" className="num-col">
                  LLM Calls
                </th>
                <th scope="col" className="num-col">
                  Cache Hit %
                </th>
                <th scope="col" className="num-col">
                  Cache Busts
                </th>
                <th scope="col" className="num-col">
                  Cost
                </th>
                <th scope="col">Evidence</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((run) => {
                const cacheHitPct =
                  finite(run.input_tokens) &&
                  finite(run.cache_read_tokens) &&
                  run.input_tokens + run.cache_read_tokens > 0
                    ? (run.cache_read_tokens /
                        (run.input_tokens + run.cache_read_tokens)) *
                      100
                    : null;
                return (
                  <Fragment key={run.id}>
                    <tr>
                      <th scope="row" className="mono">
                        #{run.id}
                        <details
                          className="run-details"
                          open={expanded.has(run.id)}
                          onToggle={(e) => {
                            const open = e.currentTarget.open;
                            setExpanded((prev) => {
                              if (prev.has(run.id) === open) return prev;
                              const next = new Set(prev);
                              if (open) next.add(run.id);
                              else next.delete(run.id);
                              return next;
                            });
                          }}
                        >
                          <summary aria-controls={`details-${run.id}`}>
                            <AccessibleLabel
                              visible="Inspect"
                              srSuffix={`run ${run.id}`}
                            />
                          </summary>
                        </details>
                      </th>
                      <td>
                        <div className="ledger-record">
                          <ProviderIcon model={run.model} />
                          <span className="ledger-record-text">
                            <strong>{run.task_id}</strong>
                            <BenchmarkVersionBadge
                              version={benchmarkVersion(run, pinnedLegacy)}
                            />
                            <span className="cell-subtitle">{run.model}</span>
                          </span>
                        </div>
                      </td>
                      <td>
                        <span
                          className={`badge ${run.arm === "baseline" ? "badge-neutral" : "badge-purple"}`}
                        >
                          {formatArm(run.arm)}
                        </span>
                        <span className="cell-subtitle">
                          {run.source_kind || "unknown"}
                          {run.is_simulation ? " · simulation" : ""}
                        </span>
                      </td>
                      <td>
                        {run.contract_version
                          ? formatArm(run.contract_version)
                          : "—"}
                        {run.contract_hash && (
                          <span className="cell-subtitle mono">
                            {run.contract_hash.slice(0, 7)}
                          </span>
                        )}
                      </td>
                      <td className="num-col">
                        {formatTokens(run.input_tokens)}
                      </td>
                      <td className="num-col">
                        {run.llm_calls_count != null
                          ? String(run.llm_calls_count)
                          : "—"}
                      </td>
                      <td className="num-col">
                        {formatPercent(cacheHitPct)}
                        {cacheHitPct != null && (
                          <span
                            className="meter-track cache-scale"
                            aria-hidden="true"
                          >
                            <i style={{ width: `${cacheHitPct}%` }} />
                          </span>
                        )}
                      </td>
                      <td className="num-col">
                        {run.cache_bust_count != null
                          ? String(run.cache_bust_count)
                          : "—"}
                      </td>
                      <td className="num-col">
                        {formatCurrency(run.cost_usd)}
                        <span className="cell-subtitle">
                          {run.provisional_cost
                            ? "Provisional archive · not comparison eligible"
                            : run.cost_status || "unknown"}
                        </span>
                      </td>
                      <td>
                        <span
                          className={`evidence-status ${run.evidence_status === "verified" && !run.provisional_cost ? "is-verified" : ""}`}
                        >
                          {run.evidence_status === "verified" &&
                          !run.provisional_cost ? (
                            <ShieldCheck size={14} />
                          ) : (
                            <ShieldAlert size={14} />
                          )}
                          {run.provisional_cost
                            ? `Recorded ${run.evidence_status || "missing"} · receipt unresolved`
                            : run.evidence_status || "missing"}
                        </span>
                      </td>
                    </tr>
                    <tr
                      id={`details-${run.id}`}
                      hidden={!expanded.has(run.id)}
                      className="ledger-expanded"
                    >
                      <td colSpan={10}>
                        <div className="run-sheet">
                          <h3>
                            Run #{run.id} · {run.task_id}
                          </h3>
                          <p>
                            {run.model} · {formatArm(run.arm)}
                          </p>
                          {expanded.has(run.id) && (
                            <div className="run-usage">
                              {(
                                [
                                  ["Fresh input", run.input_tokens],
                                  ["Cache read", run.cache_read_tokens],
                                  ["Output", run.output_tokens],
                                ] as const
                              ).map(([label, value]) => {
                                const max = Math.max(
                                  1,
                                  ...[
                                    run.input_tokens,
                                    run.cache_read_tokens,
                                    run.output_tokens,
                                  ].filter(finite)
                                );
                                return (
                                  <div key={label}>
                                    <span>{label}</span>
                                    <span
                                      className="meter-track"
                                      aria-hidden="true"
                                    >
                                      {finite(value) && (
                                        <i
                                          style={{
                                            width: `${(100 * value) / max}%`,
                                          }}
                                        />
                                      )}
                                    </span>
                                    <strong>{formatTokens(value)}</strong>
                                  </div>
                                );
                              })}
                            </div>
                          )}
                          <dl>
                            <dt>Evidence reference</dt>
                            <dd>{run.evidence_ref || "Not supplied"}</dd>
                            <dt>Execution / verification</dt>
                            <dd>
                              {run.execution_status || "unknown"} /{" "}
                              {run.verification_status || "not_run"}
                            </dd>
                            <dt>Comparison eligible</dt>
                            <dd>{run.is_comparison_eligible ? "Yes" : "No"}</dd>
                            {(run.contract_version || run.contract_hash) && (
                              <>
                                <dt>Contract</dt>
                                <dd>
                                  {run.contract_version
                                    ? formatArm(run.contract_version)
                                    : "—"}
                                  {run.contract_hash
                                    ? ` · ${run.contract_hash.slice(0, 12)}`
                                    : ""}
                                </dd>
                              </>
                            )}
                            {(run.llm_calls_count != null ||
                              run.cache_bust_count != null ||
                              run.peak_context_tokens != null) && (
                              <>
                                <dt>LLM calls / peak ctx / busts</dt>
                                <dd>
                                  {run.llm_calls_count ?? "—"} calls ·{" "}
                                  {run.peak_context_tokens != null
                                    ? `${formatTokens(run.peak_context_tokens)} peak`
                                    : "—"}{" "}
                                  ·{" "}
                                  {run.cache_bust_count != null
                                    ? `${run.cache_bust_count} busts`
                                    : "—"}
                                </dd>
                              </>
                            )}
                            <dt>Input / cache / output / thinking</dt>
                            <dd>
                              {formatTokens(run.input_tokens)} /{" "}
                              {formatTokens(run.cache_read_tokens)} /{" "}
                              {formatTokens(run.output_tokens)} /{" "}
                              {formatTokens(run.thinking_tokens)}
                            </dd>
                            {run.tool_calls_count != null ? (
                              <>
                                <dt>Tools / errors / loop</dt>
                                <dd>
                                  {run.tool_calls_count} calls ·{" "}
                                  {run.tool_errors_count ?? 0} errors
                                  {run.loop_detected ? " · loop flagged" : ""}
                                </dd>
                              </>
                            ) : null}
                            <dt>Recorded</dt>
                            <dd>{run.timestamp}</dd>
                            {run.exclusion_reasons?.length ? (
                              <>
                                <dt>Exclusion reasons</dt>
                                <dd>{run.exclusion_reasons.join(", ")}</dd>
                              </>
                            ) : null}
                            {run.notes ? (
                              <>
                                <dt>Notes</dt>
                                <dd>{run.notes}</dd>
                              </>
                            ) : null}
                          </dl>
                        </div>
                      </td>
                    </tr>
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
        {!rows.length && (
          <div className="empty-state">
            <Search size={28} />
            <h2>No matching records.</h2>
            <p>Clear a filter or search another task or model.</p>
            <button className="button button-outline" onClick={reset}>
              Clear filters
            </button>
          </div>
        )}
        <div className="pagination">
          <span role="status">
            {filtered.length
              ? `${(currentPage - 1) * 10 + 1}–${Math.min(currentPage * 10, filtered.length)}`
              : "0"}{" "}
            of {filtered.length} records
          </span>
          <div>
            <button
              className="icon-button"
              aria-label="Previous page"
              disabled={currentPage === 1}
              onClick={() => setPage(currentPage - 1)}
            >
              <ChevronLeft size={18} />
            </button>
            <span>
              {currentPage} / {pages}
            </span>
            <button
              className="icon-button"
              aria-label="Next page"
              disabled={currentPage === pages}
              onClick={() => setPage(currentPage + 1)}
            >
              <ChevronRight size={18} />
            </button>
          </div>
        </div>
      </section>
      <p className="panel-note">
        Snapshot build: <code>{data.build_identity || "Unavailable"}</code>.
        Recorded evidence status and comparison eligibility are separate checks.
        Provisional observations retain their original statuses, not independent
        source-receipt verification. Missing costs display as a dash.
      </p>
      <span className="sr-only" role="status">
        {exported
          ? `Exported ${filtered.length} evidence records as JSON.`
          : ""}
      </span>
    </>
  );
});

export default Evidence;
