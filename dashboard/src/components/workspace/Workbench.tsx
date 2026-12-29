import { memo, useState } from "react";
import {
  ArrowUpRight,
  Braces,
  ExternalLink,
  Layers,
  Maximize2,
  RefreshCw,
} from "lucide-react";
import { getPublicUrl } from "../../lib/utils";
import { SegmentedToggleGroup } from "./SegmentedToggleGroup";

const sandboxes = [
  {
    id: "gateway",
    experiment: "EXP-007",
    title: "API gateway topology",
    category: "Systems & telemetry",
    description:
      "Explore traffic flow, change the load, and observe how the gateway responds.",
    governed: "sandbox/exp007_governed/index.html",
    baseline: "sandbox/exp007_vanilla/index.html",
  },
  {
    id: "interview",
    experiment: "EXP-008",
    title: "Interview intelligence",
    category: "Full-stack workspace",
    description:
      "Try a grounded interview flow with evidence inspection and rubric scoring.",
    governed: "sandbox/exp008_governed/index.html",
    baseline: "sandbox/exp008_vanilla/index.html",
  },
  {
    id: "landing",
    experiment: "EXP-005",
    title: "Marketing website",
    category: "Frontend & interaction",
    description:
      "Compare the generated landing pages and explore their interactive components.",
    governed: "sandbox/governed/index.html",
    baseline: "sandbox/vanilla/index.html",
  },
  {
    id: "exhibition",
    experiment: "SHOWCASE",
    title: "The interactive exhibition",
    category: "Portfolio collection",
    description:
      "A wider collection of agent-built interfaces, topology demos, and comparisons.",
    governed: "visual_showcase_2.html",
    baseline: "",
  },
];

const Workbench = memo(function Workbench({
  active = true,
}: {
  active?: boolean;
}) {
  const [selected, setSelected] = useState(sandboxes[0].id);
  const [arm, setArm] = useState<"governed" | "baseline">("governed");
  const [revision, setRevision] = useState(0);
  const current = sandboxes.find((sandbox) => sandbox.id === selected)!;
  const activeArm = current.baseline ? arm : "governed";
  const url = getPublicUrl(
    activeArm === "baseline" ? current.baseline : current.governed
  );
  const [wide, setWide] = useState(false);
  return (
    <>
      <div className="page-heading">
        <div>
          <div className="eyebrow">AGENT OUTPUTS</div>
          <h1>Sandboxes</h1>
          <p>
            Try an artifact and switch between the governed and baseline
            versions where available.
          </p>
        </div>
        <span className="badge badge-purple">
          <Braces size={15} />
          Interactive artifacts
        </span>
      </div>
      <section className="sandbox-grid" aria-label="Choose a sandbox">
        {sandboxes.map((sandbox) => (
          <button
            className={`sandbox-card ${selected === sandbox.id ? "is-selected" : ""}`}
            key={sandbox.id}
            aria-pressed={selected === sandbox.id}
            onClick={() => {
              setSelected(sandbox.id);
              setArm("governed");
            }}
          >
            <span className="sandbox-card-top">
              <span className="eyebrow">{sandbox.experiment}</span>
              <ArrowUpRight size={18} />
            </span>
            <svg
              className="artifact-sketch"
              aria-hidden="true"
              viewBox="0 0 160 46"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              {sandbox.id === "gateway" ? (
                <>
                  <path
                    d="M25 23H80L126 9M80 23H126M80 23L126 37M80 23L43 37M80 23L43 9"
                    opacity=".55"
                  />
                  {[
                    [25, 23],
                    [43, 9],
                    [43, 37],
                    [80, 23],
                    [126, 9],
                    [126, 23],
                    [126, 37],
                  ].map(([x, y], i) => (
                    <circle
                      key={i}
                      cx={x}
                      cy={y}
                      r={i === 3 ? 8 : 4}
                      fill={i === 3 ? "currentColor" : "var(--paper)"}
                    />
                  ))}
                </>
              ) : sandbox.id === "interview" ? (
                <>
                  {[
                    4, 10, 20, 9, 26, 16, 8, 5, 18, 35, 21, 12, 17, 27, 7, 12,
                    5, 19, 26, 14, 6, 10, 3,
                  ].map((v, i) => (
                    <path
                      key={i}
                      d={`M${14 + i * 6} ${23 - v / 2}v${v}`}
                      strokeWidth="3"
                      opacity={i > 15 ? 0.42 : 1}
                    />
                  ))}
                </>
              ) : sandbox.id === "landing" ? (
                <>
                  <rect x="34" y="4" width="92" height="38" rx="4" />
                  <path d="M34 13H126M41 9H45M50 9H51M43 21H71M43 26H65M43 34H55" />
                  <rect
                    x="83"
                    y="19"
                    width="36"
                    height="17"
                    rx="2"
                    fill="currentColor"
                    opacity=".25"
                  />
                  <path d="m87 32 9-7 6 4 5-5 7 8" />
                </>
              ) : (
                <>
                  {[0, 1, 2].map((i) => (
                    <g key={i} transform={`translate(${22 + 41 * i} 5)`}>
                      <rect width="34" height="36" rx="4" />
                      <path d="M6 28H20" />
                      <path
                        d="M6 6H28V22H6Z"
                        opacity={0.2 + 0.2 * i}
                        fill="currentColor"
                      />
                    </g>
                  ))}
                </>
              )}
            </svg>
            <span className="sandbox-category">{sandbox.category}</span>
            <strong>{sandbox.title}</strong>
            <span>{sandbox.description}</span>
          </button>
        ))}
      </section>
      <section
        className={`panel sandbox-preview ${wide ? "preview-wide" : ""}`}
      >
        <div className="sandbox-preview-heading">
          <div>
            <Layers size={19} />
            <h2>{current.title}</h2>
          </div>
          <div className="sandbox-preview-actions">
            {current.baseline && (
              <SegmentedToggleGroup
                ariaLabel="Sandbox comparison arm"
                value={activeArm}
                onChange={setArm}
                options={[
                  { value: "governed", label: "Governed" },
                  { value: "baseline", label: "Baseline" },
                ]}
              />
            )}
            <button
              className="icon-button"
              aria-label="Reload sandbox"
              onClick={() => setRevision((value) => value + 1)}
            >
              <RefreshCw size={16} />
            </button>
            <button
              className="icon-button"
              aria-label={wide ? "Restore preview" : "Expand preview"}
              aria-pressed={wide}
              onClick={() => setWide((value) => !value)}
            >
              <Maximize2 size={17} />
            </button>
            <a
              className="button button-outline"
              href={url}
              target="_blank"
              rel="noreferrer"
            >
              Open artifact <ExternalLink size={15} />
            </a>
          </div>
        </div>
        <div className="preview-address">
          <span className="preview-dots">
            <i />
            <i />
            <i />
          </span>
          <span>
            {current.experiment} / {activeArm} artifact
          </span>
          <span className="badge badge-neutral">Sandbox</span>
        </div>
        {active && (
          <iframe
            key={`${selected}-${activeArm}-${revision}`}
            title={`${current.title} — ${activeArm}`}
            src={url}
            sandbox="allow-scripts"
            loading="lazy"
            referrerPolicy="no-referrer"
          />
        )}
        <div className="panel-bottom">
          <span>
            Standalone generated artifact · separate from dashboard metrics
          </span>
          <a className="text-link" href="#audit">
            Inspect run evidence <ArrowUpRight size={15} />
          </a>
        </div>
      </section>
    </>
  );
});

export default Workbench;
