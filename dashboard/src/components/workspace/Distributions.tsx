import { Fragment, memo, useMemo, useState } from "react";
import type { RunRecord } from "../../types";
import { correlation, histogram, signals } from "../../lib/exploration";
import { finite } from "../../lib/workspace";

export const Distributions = memo(function Distributions({
  runs,
}: {
  runs: RunRecord[];
}) {
  const [pair, setPair] = useState([0, 1]);
  const [index, setIndex] = useState(0);
  const [bin, setBin] = useState<number | null>(null);
  const grid = useMemo(
    () => signals.map((a) => signals.map((b) => correlation(runs, a, b))),
    [runs]
  );
  const selected = grid[pair[0]][pair[1]];
  const metric = signals[index];
  const dist = useMemo(
    () => histogram(runs.map((r) => metric.read(r))),
    [runs, metric]
  );
  const peak = dist ? Math.max(...dist.bins) : 0;
  const active = dist && bin != null && bin < dist.bins.length ? bin : null;
  const range = (i: number) => {
    if (!dist) return "";
    const start = metric.fmt(dist.low + i * dist.step);
    return dist.step
      ? start +
          " to " +
          metric.fmt(
            i === dist.bins.length - 1
              ? dist.high
              : dist.low + (i + 1) * dist.step
          )
      : start;
  };
  if (!runs.length) return null;
  return (
    <section className="panel signal-panel" aria-labelledby="signals-title">
      <div className="panel-heading">
        <div>
          <span className="eyebrow">Run telemetry</span>
          <h2 id="signals-title">Distributions and correlations</h2>
          <p>
            Across {runs.length.toLocaleString("en-US")} runs in the cost scope.
            Each calculation uses the available measurements.
          </p>
        </div>
        <label className="select-field">
          Distribution
          <select
            value={index}
            onChange={(e) => {
              setIndex(+e.target.value);
              setBin(null);
            }}
          >
            {signals.map((s, i) => (
              <option value={i} key={s.label}>
                {s.label}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="signal-grid">
        <div className="dist-pane">
          <h3>{metric.label} per run</h3>
          {dist ? (
            <>
              <p>
                Median <strong>{metric.fmt(dist.median)}</strong> · {dist.n}{" "}
                recorded
              </p>
              <div
                className="histogram"
                role="group"
                aria-label={metric.label + " distribution"}
              >
                {dist.bins.map((n, i) => (
                  <button
                    key={i}
                    type="button"
                    aria-pressed={active === i}
                    aria-label={range(i) + ", " + n + " runs"}
                    onClick={() => setBin(i)}
                    onFocus={() => setBin(i)}
                    onMouseEnter={() => setBin(i)}
                  >
                    <span style={{ height: `${(100 * n) / peak}%` }} />
                  </button>
                ))}
              </div>
              <div className="dist-axis">
                <span>{metric.fmt(dist.low)}</span>
                <span>{metric.fmt(dist.high)}</span>
              </div>
              <p className="signal-readout" role="status">
                {active != null ? (
                  <>
                    <strong>{dist.bins[active]} runs</strong> · {range(active)}
                  </>
                ) : (
                  <>Select a bar for the range and run count.</>
                )}
              </p>
            </>
          ) : (
            <p>No recorded values for this metric in the selected scope.</p>
          )}
        </div>
        <div className="corr-pane">
          <h3>Metric correlations</h3>
          <div
            className="corr-grid"
            role="group"
            aria-label="Pearson correlations"
          >
            <span />
            {signals.map((s) => (
              <span key={s.label}>{s.label}</span>
            ))}
            {grid.map((row, i) => (
              <Fragment key={i}>
                <span>{signals[i].label}</span>
                {row.map(({ value, n }, j) => {
                  const label = finite(value) ? value.toFixed(2) : "—";
                  return (
                    <button
                      type="button"
                      key={j}
                      aria-label={`${label}, ${signals[i].label} and ${signals[j].label}, ${n} runs`}
                      aria-pressed={pair[0] === i && pair[1] === j}
                      onClick={() => {
                        setPair([i, j]);
                        setIndex(i);
                        setBin(null);
                      }}
                    >
                      {finite(value) && (
                        <i
                          aria-hidden="true"
                          style={{
                            background:
                              value < 0 ? "var(--rust)" : "var(--sea)",
                            opacity: Math.abs(value) * 0.37 + 0.04,
                          }}
                        />
                      )}
                      {label}
                    </button>
                  );
                })}
              </Fragment>
            ))}
          </div>
          <p role="status" className="signal-readout">
            {signals[pair[0]].label} × {signals[pair[1]].label} ·{" "}
            <strong>
              {finite(selected.value)
                ? "r = " + selected.value.toFixed(3)
                : "Unavailable"}
            </strong>{" "}
            · {selected.n} runs
          </p>
        </div>
      </div>
      <p className="lab-foot">
        Green indicates a positive association and rust a negative one.
        Pearson’s r needs at least three complete observations here and
        variation in both metrics. Task and model differences can influence
        correlations.
      </p>
    </section>
  );
});
