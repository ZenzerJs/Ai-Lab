import { useCallback, useEffect, useRef } from "react";
import { BENCHMARK_SUITES, type BenchmarkSuiteId } from "../../lib/suites";

interface SuiteToolbarProps {
  value: BenchmarkSuiteId;
  onChange: (suite: BenchmarkSuiteId) => void;
  ariaLabel?: string;
  counts?: Partial<Record<BenchmarkSuiteId, number>>;
  controlsId?: string;
}

/**
 * Accessible horizontal suite-slice toolbar.
 * Uses native `focusgroup="toolbar wrap"` and installs a roving-tabindex +
 * arrow-key fallback only when native `focusGroup` is unsupported.
 */
export function SuiteToolbar({
  value,
  onChange,
  ariaLabel = "Benchmark suite filter",
  counts,
  controlsId,
}: SuiteToolbarProps) {
  const barRef = useRef<HTMLDivElement>(null);
  const nativeFocusGroup =
    typeof HTMLElement !== "undefined" && "focusGroup" in HTMLElement.prototype;

  useEffect(() => {
    const bar = barRef.current;
    if (!bar || nativeFocusGroup) return;
    const buttons = Array.from(
      bar.querySelectorAll<HTMLButtonElement>('button[type="button"]')
    );
    if (!buttons.length) return;

    const syncTabIndex = (activeEl: HTMLButtonElement | null) => {
      const target =
        activeEl ??
        buttons.find((btn) => btn.getAttribute("aria-pressed") === "true") ??
        buttons[0];
      for (const btn of buttons) {
        btn.tabIndex = btn === target ? 0 : -1;
      }
    };
    syncTabIndex(null);

    const onFocusIn = (event: FocusEvent) => {
      const target = event.target as HTMLButtonElement | null;
      if (target && buttons.includes(target)) syncTabIndex(target);
    };
    bar.addEventListener("focusin", onFocusIn);
    return () => bar.removeEventListener("focusin", onFocusIn);
  }, [nativeFocusGroup, value]);

  const handleKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLDivElement>) => {
      if (nativeFocusGroup) return;
      const bar = barRef.current;
      if (!bar) return;
      const buttons = Array.from(
        bar.querySelectorAll<HTMLButtonElement>('button[type="button"]')
      );
      const currentIndex = buttons.indexOf(
        document.activeElement as HTMLButtonElement
      );
      if (currentIndex === -1) return;

      const rtl =
        typeof window !== "undefined" &&
        window.getComputedStyle(bar).direction === "rtl";
      let nextIndex: number | null = null;
      if (event.key === "ArrowRight") {
        nextIndex =
          (currentIndex + (rtl ? -1 : 1) + buttons.length) % buttons.length;
      } else if (event.key === "ArrowLeft") {
        nextIndex =
          (currentIndex + (rtl ? 1 : -1) + buttons.length) % buttons.length;
      } else if (event.key === "Home") {
        nextIndex = 0;
      } else if (event.key === "End") {
        nextIndex = buttons.length - 1;
      }

      if (nextIndex !== null) {
        event.preventDefault();
        buttons[nextIndex].focus();
      }
    },
    [nativeFocusGroup]
  );

  return (
    <div
      ref={barRef}
      className="suite-toolbar"
      role="toolbar"
      aria-label={ariaLabel}
      aria-controls={controlsId}
      onKeyDown={handleKeyDown}
      {...({ focusgroup: "toolbar wrap" } as Record<string, string>)}
    >
      <div className="suite-toolbar-group" role="group" aria-label="Task slice">
        {BENCHMARK_SUITES.map((suite) => {
          const pressed = suite.id === value;
          const count = counts?.[suite.id];
          return (
            <button
              key={suite.id}
              type="button"
              className="suite-pill"
              aria-pressed={pressed}
              title={suite.description}
              onClick={() => onChange(suite.id)}
            >
              <span>{suite.label}</span>
              {typeof count === "number" && (
                <span className="suite-pill-count">{count}</span>
              )}
            </button>
          );
        })}
      </div>
    </div>
  );
}
