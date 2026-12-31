import { memo, useMemo, useState } from "react";
import { ArrowDownRight, GitBranch, Grid3X3, Scale } from "lucide-react";
import { formatCurrency, formatPercent } from "../../lib/formatters";
import { compareModels, matrixMetrics, versions } from "../../lib/exploration";
import {
  type BenchmarkSuiteId,
  resolveHeadToHeadPresets,
} from "../../lib/suites";
import type {
  LineageModelCohort,
  LineagePoint,
  buildRunDerivedSupplement,
} from "../../lib/lineage";
import { finite } from "../../lib/workspace";
import { ProviderIcon } from "./ProviderIcon";
import { SegmentedTabs, SegmentedTabPanel } from "./SegmentedTabs";

type Groups = ReturnType<typeof buildRunDerivedSupplement>;
type View = "matrix" | "compare" | "evolution";
const tabs = [
  {
    value: "matrix",
    label: (
      <>
        <Grid3X3 size={15} />
        Matrix
      </>
    ),
  },
  {
    value: "compare",
    label: (
      <>
        <Scale size={15} />
        Head-to-head
      </>
    ),
  },
  {
    value: "evolution",
    label: (
      <>
        <GitBranch size={15} />
        Evolution
      </>
    ),
  },
] as const;
type Props = {
  cohorts: LineageModelCohort[];
  groups: Groups;
  allCohorts?: LineageModelCohort[];
  allGroups?: Groups;
  suite?: BenchmarkSuiteId;
  onSuiteChange?: (suite: BenchmarkSuiteId) => void;
  onLocate: (c: LineageModelCohort, p: LineagePoint) => void;
};
const findPoint = (cohort: LineageModelCohort, version: string) =>
  cohort.points.find((p) => p.version === version);

function Radar({ rows }: { rows: ReturnType<typeof compareModels> }) {
  const axes = rows.filter(
    (r) =>
      r.tasks > 0 &&
      r.values.every(finite) &&
      Math.max(...r.values.map((v) => v ?? 0)) > 0
  );
  if (axes.length < 3) return null;
  const coord = (i: number, r: number) => {
    const angle = (2 * Math.PI * i) / axes.length;
    return [170 + Math.sin(angle) * r, 137 - Math.cos(angle) * r];
  };
  const polygon = (r: number) =>
    axes.map((_, i) => coord(i, r).join(",")).join(" ");
  return (
    <figure className="lab-radar">
      <svg viewBox="0 0 340 278" aria-hidden="true">
        {[23, 46, 69, 92].map((r) => (
          <polygon
            key={r}
            points={polygon(r)}
            fill="none"
            stroke="var(--control-border)"
            strokeOpacity=".42"
          />
        ))}
        {axes.map(({ label }, i) => {
          const [x, y] = coord(i, 92),
            [tx, ty] = coord(i, 119);
          return (
            <g key={label}>
              <line
                x1={170}
                y1={137}
                x2={x}
                y2={y}
                stroke="var(--control-border)"
                opacity=".48"
              />
              <text
                x={tx}
                y={ty + 4}
                textAnchor="middle"
                fill="var(--muted)"
                fontSize="12"
              >
                {label}
              </text>
            </g>
          );
        })}
        {["var(--iris)", "var(--sea)"].map((color, j) => {
          const vertices = axes.map(({ values }, i) =>
            coord(
              i,
              (92 * (values[j] ?? 0)) / Math.max(...values.map((v) => v ?? 0))
            )
          );
          return (
            <g key={color} stroke={color} fill={color}>
              <polygon
                points={vertices.map((v) => v.join(",")).join(" ")}
                fillOpacity=".1"
                strokeWidth="2.2"
                strokeDasharray={j ? "5 3" : undefined}
              />
              {vertices.map(([x, y], i) => (
                <circle key={i} cx={x} cy={y} r="3" stroke="var(--paper)" />
              ))}
            </g>
          );
        })}
      </svg>
      <figcaption>
        Each spoke scales to the larger value. Farther out means more of that
        metric.
      </figcaption>
    </figure>
  );
}

function Comparison({
  groups,
  a,
  b,
  version,
}: {
  groups: Groups;
  a: string;
  b: string;
  version: string;
}) {
  const rows = useMemo(
    () =>
      compareModels(
        groups.get(a)?.get(version) ?? [],
        groups.get(b)?.get(version) ?? []
      ),
    [groups, a, b, version]
  );
  if (!rows[0].tasks)
    return (
      <p className="empty-inline">
        No shared tasks for this pair and workflow. Choose another model or
        workflow.
      </p>
    );
  return (
    <>
      <div className="duel-layout">
        <div>
          <Radar rows={rows.slice(0, -1)} />
          <div className="radar-key">
            <span>A · {a}</span>
            <span>B · {b}</span>
          </div>
        </div>
        <div className="duel-results">
          {rows.map(({ label, values, counts, fmt, tasks }) => {
            const peak = Math.max(...values.map((v) => v ?? 0));
            return (
              <div className="duel-row" key={label}>
                <div>
                  <strong>{label}</strong>
                  <small>
                    {tasks
                      ? tasks + (tasks === 1 ? " shared task" : " shared tasks")
                      : "No shared values"}
                  </small>
                </div>
                {values.map((v, i) => (
                  <div key={i}>
                    <strong>
                      {i ? "B" : "A"} · {fmt(v)}
                    </strong>
                    <span className="duel-track">
                      <i
                        style={{
                          transform: `scaleX(${peak && finite(v) ? v / peak : 0})`,
                        }}
                      />
                    </span>
                    <small>{counts[i]} runs</small>
                  </div>
                ))}
              </div>
            );
          })}
        </div>
      </div>
      <p className="lab-foot">
        Means use runs on tasks where both models report the metric for this
        workflow. Repetition counts may differ. Cost is USD per run. Cost per
        pass divides total estimated spend by verified passes on those priced
        runs.
      </p>
    </>
  );
}

function Evolution({
  cohort,
  version,
  setVersion,
  cohorts,
  groups,
}: {
  cohort: LineageModelCohort;
  version: string;
  setVersion: (v: string) => void;
  cohorts: LineageModelCohort[];
  groups: Groups;
}) {
  const dates = useMemo(
    () =>
      versions.map(([id]) => {
        let first = "";
        for (const group of groups.values())
          for (const run of group.get(id) ?? []) {
            const day = run.timestamp?.slice(0, 10);
            if (day && (!first || day < first)) first = day;
          }
        return first;
      }),
    [groups]
  );
  const active = findPoint(cohort, version);
  const meta =
    active ??
    cohorts.flatMap((c) => c.points).find((p) => p.version === version);
  const index = versions.findIndex(([id]) => id === version);
  return (
    <>
      <div className="evo-map" role="group" aria-label="ICM evolution">
        <svg
          viewBox="0 0 1000 200"
          className="evo-wide"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          <path d="M100 52H900 M300 52 C390 52 384 151 500 151" />
          <path
            key={version}
            className="evo-trace"
            d={
              index === 2
                ? "M100 52H300 C390 52 384 151 500 151"
                : `M100 52 H${[100, 300, 500, 500, 700, 900][index] ?? 100}`
            }
          />
        </svg>
        <svg
          viewBox="0 0 100 360"
          className="evo-tall"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          <path d="M25 36V324 M25 108 C52 108 46 180 75 180" />
          <path
            key={version}
            className="evo-trace"
            d={
              index === 2
                ? "M25 36V108 C52 108 46 180 75 180"
                : `M25 36V${[36, 108, 180, 180, 252, 324][index] ?? 36}`
            }
          />
        </svg>
        {versions.map(([id, label, short]) => {
          const point = findPoint(cohort, id);
          return (
            <button
              className={"evo-node evo-" + id}
              type="button"
              key={id}
              aria-pressed={id === version}
              onClick={() => setVersion(id)}
            >
              <strong>{label}</strong>
              <span>{short}</span>
              <small>
                {point
                  ? `${point.passed_count}/${point.n_runs} passed`
                  : "No runs"}
              </small>
            </button>
          );
        })}
      </div>
      <div className="evo-history" aria-live="polite">
        <div>
          <span className="eyebrow">Workflow history</span>
          <h3>{versions[index]?.[1] ?? meta?.label}</h3>
          {dates[index] && (
            <p>First recorded across models on {dates[index]}</p>
          )}
        </div>
        <div>
          {meta?.changes_from_prev.length ? (
            <ul>
              {meta.changes_from_prev.map((s, i) => (
                <li key={i}>{s}</li>
              ))}
            </ul>
          ) : (
            <p>
              {version === "baseline"
                ? "A plain task prompt provides the reference for comparisons."
                : "No recorded changes for this workflow."}
            </p>
          )}
          <p>
            {active
              ? `${active.passed_count} of ${active.n_runs} passed on ${cohort.model}.`
              : `No runs on ${cohort.model}. Change the model to see recorded results.`}
          </p>
        </div>
      </div>
      <p className="lab-foot">
        Lines show how contracts evolved. ICM-Lite branches from v1. Dates mark
        the earliest live trial in this snapshot.
      </p>
    </>
  );
}

export const ModelExplorer = memo(function ModelExplorer({
  cohorts,
  groups,
  allCohorts,
  allGroups,
  suite,
  onSuiteChange,
  onLocate,
}: Props) {
  const [view, setView] = useState<View>("matrix");
  const [metricIndex, setMetricIndex] = useState(0);
  const [model, setModel] = useState(cohorts[0].model);
  const [other, setOther] = useState("");
  const [version, setVersion] = useState("baseline");
  const [page, setPage] = useState(0);
  const presetCohorts = allCohorts ?? cohorts;
  const presetGroups = allGroups ?? groups;
  const presets = useMemo(
    () => resolveHeadToHeadPresets(presetCohorts, presetGroups),
    [presetCohorts, presetGroups]
  );
  const chooseVersion = (id: string) => {
    setVersion(id);
    setPage(Math.floor(versions.findIndex(([v]) => v === id) / 2));
  };
  const applyPreset = (preset: (typeof presets)[number]) => {
    setView("compare");
    setModel(preset.modelA);
    setOther(preset.modelB);
    chooseVersion(preset.version);
    if (onSuiteChange && suite !== preset.suite) {
      onSuiteChange(preset.suite);
    }
  };
  const cohort = cohorts.find((c) => c.model === model) ?? cohorts[0];
  const point = findPoint(cohort, version);
  const choices = cohorts.filter(
    (c) => c.model !== cohort.model && findPoint(c, version)
  );
  const opponent = choices.find((c) => c.model === other) ?? choices[0];
  const metric = matrixMetrics[metricIndex];
  const matrix = useMemo(
    () =>
      cohorts.map((c) => ({
        c,
        cells: versions.map(([id]) => {
          const p = findPoint(c, id);
          return {
            id,
            p,
            value: p
              ? metric.read(p, groups.get(c.model)?.get(id) ?? [])
              : null,
          };
        }),
      })),
    [cohorts, groups, metric]
  );
  const max = Math.max(
    0,
    ...matrix.flatMap((r) => r.cells.map((c) => c.value ?? 0))
  );
  const tabsId = "model-explorer";
  return (
    <section
      className="panel model-lab"
      aria-labelledby="model-lab-title"
      id="model-lab"
      tabIndex={-1}
    >
      <div className="panel-heading">
        <div>
          <span className="eyebrow">Verified live trials</span>
          <h2 id="model-lab-title">
            {view === "matrix"
              ? "Model intelligence matrix"
              : view === "compare"
                ? "Model comparison"
                : "ICM evolution"}
          </h2>
        </div>
        <SegmentedTabs<View>
          idPrefix={tabsId}
          ariaLabel="Explore models"
          value={view}
          onChange={setView}
          tabs={tabs}
        />
      </div>
      {presets.length > 0 && (
        <div
          className="preset-strip"
          role="group"
          aria-label="Curated model comparisons"
        >
          <span className="preset-strip-label">Quick compare</span>
          {presets.map((preset) => {
            const isActive =
              view === "compare" &&
              cohort.model === preset.modelA &&
              opponent?.model === preset.modelB &&
              version === preset.version;
            return (
              <button
                key={preset.id}
                type="button"
                className="preset-pill"
                aria-pressed={isActive}
                title={preset.detail}
                onClick={() => applyPreset(preset)}
              >
                <span>{preset.label}</span>
                <span className="preset-pill-count">
                  {preset.sharedTasks} shared
                </span>
              </button>
            );
          })}
        </div>
      )}
      <div className="lab-filters">
        {view === "matrix" ? (
          <>
            <label>
              Metric
              <select
                value={metricIndex}
                onChange={(e) => setMetricIndex(+e.target.value)}
              >
                {matrixMetrics.map((m, i) => (
                  <option key={m.label} value={i}>
                    {m.label}
                  </option>
                ))}
              </select>
            </label>
            <div className="heat-legend">
              {max > 0 && (
                <>
                  0 <i />
                  {metric.format(max)}
                </>
              )}
              <span>— No data</span>
            </div>
          </>
        ) : (
          <>
            {view === "compare" && (
              <label>
                Workflow
                <select
                  value={version}
                  onChange={(e) => chooseVersion(e.target.value)}
                >
                  {versions.map(([id, label]) => (
                    <option value={id} key={id}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label>
              {view === "compare" ? "Model A" : "Model"}
              <select
                value={cohort.model}
                onChange={(e) => setModel(e.target.value)}
              >
                {cohorts.map((c) => (
                  <option key={c.model}>{c.model}</option>
                ))}
              </select>
            </label>
            {view === "compare" && (
              <label>
                Model B
                <select
                  value={opponent?.model ?? ""}
                  disabled={!opponent}
                  onChange={(e) => setOther(e.target.value)}
                >
                  {choices.map((c) => (
                    <option key={c.model}>{c.model}</option>
                  ))}
                </select>
              </label>
            )}
          </>
        )}
      </div>
      <SegmentedTabPanel idPrefix={tabsId} value="matrix" activeValue={view}>
        <div className="heat-pages" role="group" aria-label="Visible workflows">
          {["Base / v1", "Lite / v2", "v3 / Staged"].map((label, i) => (
            <button
              type="button"
              key={i}
              aria-pressed={page === i}
              onClick={() => setPage(i)}
            >
              {label}
            </button>
          ))}
        </div>
        <div
          className="heat-wrap"
          data-page={page}
          role="region"
          aria-label="Workflow measurements by model"
          tabIndex={0}
        >
          <table className="model-heat">
            <thead>
              <tr>
                <th scope="col">Model</th>
                {versions.map(([id, label]) => (
                  <th scope="col" key={id}>
                    {label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {matrix.map(({ c, cells }) => (
                <tr key={c.model}>
                  <th scope="row">
                    <span>
                      <ProviderIcon model={c.model} />
                      {c.model}
                    </span>
                  </th>
                  {cells.map(({ id, p, value }) => (
                    <td key={id}>
                      {p ? (
                        <button
                          type="button"
                          className="heat-value"
                          onClick={() => {
                            setModel(c.model);
                            chooseVersion(id);
                          }}
                          aria-pressed={c === cohort && id === version}
                          title={`${c.model} · ${p.label} · ${p.n_runs} runs · ${p.priced_n_runs} priced`}
                          aria-label={`${metric.format(value)}, ${c.model}, ${p.label}, ${p.n_runs} runs`}
                        >
                          {finite(value) && (
                            <i
                              aria-hidden="true"
                              style={{
                                opacity: 0.07 + (max ? value / max : 0) * 0.31,
                              }}
                            />
                          )}
                          {metric.format(value)}
                        </button>
                      ) : (
                        <span className="no-cell" title="No live runs">
                          —
                        </span>
                      )}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="lab-foot">
          Choose a cell for details. Stronger color means a larger value.
          Cohorts can cover different tasks. Use Head-to-head to compare shared
          tasks.
        </p>
      </SegmentedTabPanel>
      <SegmentedTabPanel idPrefix={tabsId} value="compare" activeValue={view}>
        {opponent && point ? (
          <Comparison
            a={cohort.model}
            b={opponent.model}
            version={version}
            groups={groups}
          />
        ) : (
          <p className="empty-inline">
            This workflow needs two models with recorded runs. Choose another
            model or workflow.
          </p>
        )}
      </SegmentedTabPanel>
      <SegmentedTabPanel idPrefix={tabsId} value="evolution" activeValue={view}>
        <Evolution
          cohort={cohort}
          version={version}
          setVersion={chooseVersion}
          cohorts={cohorts}
          groups={groups}
        />
      </SegmentedTabPanel>
      {view !== "compare" && point && (
        <div className="matrix-selection">
          <div role="status">
            <strong>
              {cohort.model} · {point.label}
            </strong>
            <span>
              {formatPercent(
                finite(point.pass_rate) ? 100 * point.pass_rate : null
              )}{" "}
              passed ({point.passed_count}/{point.n_runs}) ·{" "}
              {point.priced_n_runs
                ? formatCurrency(point.mean_cost_usd) + " per run"
                : "Unpriced"}{" "}
              · {point.priced_n_runs} priced
              {view === "matrix" && metricIndex !== 0 && (
                <>
                  {" "}
                  · {metric.label}{" "}
                  {metric.format(
                    metric.read(
                      point,
                      groups.get(cohort.model)?.get(version) ?? []
                    )
                  )}
                </>
              )}
            </span>
          </div>
          <button
            className="button button-outline"
            type="button"
            onClick={() => onLocate(cohort, point)}
          >
            View on frontier <ArrowDownRight size={16} />
          </button>
        </div>
      )}
    </section>
  );
});
