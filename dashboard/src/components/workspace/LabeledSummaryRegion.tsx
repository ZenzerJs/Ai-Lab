import { type ReactNode } from "react";

export type SummaryRegionRole = "group" | "region" | "status";
export type SummaryRegionLiveMode = "polite" | "off";

type AccessibleLabelProps =
  | { ariaLabel: string; ariaLabelledBy?: string }
  | { ariaLabel?: string; ariaLabelledBy: string };

type ContainerProps =
  | { as: "section"; role?: never }
  | { as?: "div"; role: SummaryRegionRole };

export type LabeledSummaryRegionProps = AccessibleLabelProps &
  ContainerProps & {
    ariaLive?: SummaryRegionLiveMode;
    className?: string;
    children: ReactNode;
  };

export function LabeledSummaryRegion({
  as = "div",
  role,
  ariaLabel,
  ariaLabelledBy,
  ariaLive,
  className,
  children,
}: LabeledSummaryRegionProps) {
  if (as === "section") {
    return (
      <section
        className={className}
        aria-label={ariaLabel}
        aria-labelledby={ariaLabelledBy}
        aria-live={ariaLive}
      >
        {children}
      </section>
    );
  }

  return (
    <div
      className={className}
      role={role}
      aria-label={ariaLabel}
      aria-labelledby={ariaLabelledBy}
      aria-live={ariaLive}
    >
      {children}
    </div>
  );
}
