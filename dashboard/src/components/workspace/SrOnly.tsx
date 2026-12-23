import type { HTMLAttributes, ReactNode } from "react";

export interface SrOnlyProps extends HTMLAttributes<HTMLSpanElement> {
  children: ReactNode;
}

/**
 * Visually hidden text using Tailwind's `.sr-only` utility.
 * Append screen-reader context after visible control labels so computed
 * accessible names keep visible text leading (WCAG 2.2 SC 2.5.3 / G208).
 */
export function SrOnly({ children, className, ...props }: SrOnlyProps) {
  return (
    <span className={className ? `sr-only ${className}` : "sr-only"} {...props}>
      {children}
    </span>
  );
}

export interface AccessibleLabelProps {
  /** Visible label text placed at the start of the accessible name. */
  visible: ReactNode;
  /** Optional screen-reader-only suffix separated by a leading space. */
  srSuffix?: ReactNode;
}

/**
 * Renders visible control text followed by an optional visually hidden suffix
 * with a separating space to prevent word concatenation in accessible names.
 */
export function AccessibleLabel({ visible, srSuffix }: AccessibleLabelProps) {
  return (
    <>
      {visible}
      {srSuffix != null && srSuffix !== "" ? (
        <SrOnly> {srSuffix}</SrOnly>
      ) : null}
    </>
  );
}
