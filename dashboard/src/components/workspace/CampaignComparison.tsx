import { memo, useMemo, useState } from "react";
import { ArrowLeftRight, ChevronDown } from "lucide-react";
import type { RunRecord } from "../../types";
import {
  campaignStats,
  defaultPair,
  groupCampaigns,
  overlap,
  type Campaign,
} from "../../lib/campaignComparison";
import {
  formatCurrency,
  formatPercent,
  formatSignedCurrency,
} from "../../lib/formatters";

function name(c: Campaign) {
  const date = c.start.slice(0, 10);
  const id = c.id.replace(/^cmp_\d{8}_/, "");
  return [date, id, c.models.join(" + ")].filter(Boolean).join(" · ");
}

function Metrics({
  groups,
  selection,
}: {
  groups: Campaign[];
  selection: string[] | null;
}) {
  const stats = groups.map((g) => campaignStats(g, selection));
  const metrics = [
    {
      label: "Recorded evaluator pass rate",
      delta: (v: number) => (v > 0 ? "+" : "") + v.toFixed(1) + " pp",
      max: 100,
      values: stats.map((s) => s.rate),
      text: stats.map((s) =>
        s.count ? formatPercent(s.rate) + " · " + s.passed + "/" + s.count : "—"
      ),
    },
    {
      label: "Historical priced runs",
      delta: (v: number) => (v > 0 ? "+" : "") + v,
      values: stats.map((s) => s.priced),
      text: stats.map((s) => s.priced + " / " + s.count),
    },
    {
      label: "Historical mean per priced run",
      delta: (v: number) => formatSignedCurrency(v, 4),
      values: stats.map((s) => s.mean),
      text: stats.map((s) => formatCurrency(s.mean)),
    },
    {
      label: "Historical estimated spend",
      delta: (v: number) => formatSignedCurrency(v),
      values: stats.map((s) => s.total),
      text: stats.map((s) => formatCurrency(s.total)),
    },
  ];
  return (
    <div className="campaign-metrics" aria-live="polite">
      {stats.map((s, i) =>
        s.provisionalCount ? (
          <p key={i}>
            Campaign {i ? "B" : "A"}: {s.provisionalCount} provisional recorded
            attempts · archived numerical estimate{" "}
            {formatCurrency(s.provisionalAmount ?? null)}. Excluded from priced
            totals and cost deltas; not verified spend.
          </p>
        ) : null
      )}
      {metrics.map((m) => {
        const [a, b] = m.values;
        const peak = m.max ?? Math.max(...m.values.map((n) => n ?? 0));
        return (
          <div key={m.label}>
            <strong>
              {m.label}
              {a != null && b != null && <small>B − A {m.delta(b - a)}</small>}
            </strong>
            {m.values.map((v, i) => (
              <div key={i} className="campaign-reading">
                <b>{i ? "B" : "A"}</b>
                <span aria-hidden="true">
                  {v !== null && (
                    <i
                      style={{
                        transform: "scaleX(" + (peak ? v / peak : 0) + ")",
                      }}
                    />
                  )}
                </span>
                <span>{m.text[i]}</span>
              </div>
            ))}
          </div>
        );
      })}
    </div>
  );
}

export const CampaignComparison = memo(function CampaignComparison({
  runs,
}: {
  runs: RunRecord[];
}) {
  const { campaigns, unassigned } = useMemo(() => groupCampaigns(runs), [runs]);
  const defaults = useMemo(() => defaultPair(campaigns), [campaigns]);
  const [pair, setPair] = useState<string[]>([]);
  const [filter, setFilter] = useState("shared");
  const [open, setOpen] = useState(false);
  if (!campaigns.length) return null;
  const selected =
    pair.length === 2 && pair.every((id) => campaigns.some((c) => c.id === id))
      ? pair
      : defaults;
  const groups = selected.flatMap((id) => campaigns.filter((c) => c.id === id));
  const [a, b] = groups;
  const shared = b ? overlap(a, b) : [];
  const all = [...new Set(groups.flatMap((g) => [...g.tasks.keys()]))].sort();
  const active = shared.includes(filter)
    ? filter
    : shared.length && filter === "shared"
      ? "shared"
      : "all";
  const selection =
    active === "all" ? null : active === "shared" ? shared : [active];
  function choose(i: number, id: string) {
    if (id === selected[1 - i]) setPair([selected[1], selected[0]]);
    else setPair(i === 0 ? [id, selected[1]] : [selected[0], id]);
    setFilter("shared");
  }
  return (
    <details
      className="panel campaign-panel"
      onToggle={(e) => setOpen(e.currentTarget.open)}
    >
      <summary>
        <span>
          <strong>Compare campaigns</strong>
          <small>
            {campaigns.length}{" "}
            {campaigns.length === 1 ? "campaign" : "campaigns"} ·{" "}
            {campaigns.reduce((n, c) => n + c.runs.length, 0)} live runs in
            scope
          </small>
        </span>
        <ChevronDown size={18} aria-hidden="true" />
      </summary>
      {open && (
        <div className="campaign-body">
          {!b ? (
            <p>Choose a broader cost scope to compare two campaigns.</p>
          ) : (
            <>
              <div className="campaign-pickers">
                {groups.map((g, i) => (
                  <label key={i}>
                    <span>
                      <b>{i ? "B" : "A"}</b> {g.runs.length} runs ·{" "}
                      {g.tasks.size} tasks
                    </span>
                    <select
                      aria-label={i ? "Campaign B" : "Campaign A"}
                      value={g.id}
                      onChange={(e) => choose(i, e.target.value)}
                    >
                      {campaigns.map((c) => (
                        <option key={c.id} value={c.id}>
                          {name(c)}
                        </option>
                      ))}
                    </select>
                    <small>
                      {g.models.join(" + ")} · {g.id}
                    </small>
                  </label>
                ))}
                <button
                  type="button"
                  className="button button-outline"
                  aria-label="Swap campaigns"
                  onClick={() => setPair([b.id, a.id])}
                >
                  <ArrowLeftRight size={16} />
                </button>
              </div>
              <div className="campaign-slice">
                <strong>
                  {shared.length} of {all.length} tasks in common
                </strong>
                <label>
                  Compare
                  <select
                    aria-label="Campaign tasks"
                    value={active}
                    onChange={(e) => setFilter(e.target.value)}
                  >
                    <option value="all">All tasks</option>
                    <option value="shared" disabled={!shared.length}>
                      Shared tasks
                    </option>
                    {shared.map((id) => (
                      <option key={id}>{id}</option>
                    ))}
                  </select>
                </label>
              </div>
              {shared.length > 0 ? (
                <div
                  className="campaign-map"
                  role="group"
                  aria-label="Inspect a shared task"
                >
                  {shared.map((id) => (
                    <button
                      key={id}
                      type="button"
                      aria-label={
                        id +
                        " · " +
                        groups
                          .map((g, i) => {
                            const s = campaignStats(g, [id]);
                            return (
                              (i ? "B" : "A") +
                              " " +
                              s.passed +
                              " of " +
                              s.count +
                              " passed"
                            );
                          })
                          .join(", ")
                      }
                      aria-pressed={active === id}
                      onClick={() => setFilter(active === id ? "shared" : id)}
                    >
                      <span>{id}</span>
                      {groups.map((g, i) => {
                        const s = campaignStats(g, [id]);
                        return (
                          <span key={i}>
                            <b>{i ? "B" : "A"}</b>
                            {s.passed}/{s.count}
                          </span>
                        );
                      })}
                    </button>
                  ))}
                </div>
              ) : (
                <p>
                  These campaigns have no tasks in common. The totals cover
                  different workloads.
                </p>
              )}
              <Metrics groups={groups} selection={selection} />
              <p>
                Task counts show passes / attempts. Each attempt has equal
                weight. Models, workflows and repetitions can differ. Spend
                includes failed historically priced attempts. A dash means no
                eligible historical price.
              </p>
            </>
          )}
          <p>
            {unassigned} live runs in this cost scope have no campaign ID and
            are excluded.
          </p>
        </div>
      )}
    </details>
  );
});
