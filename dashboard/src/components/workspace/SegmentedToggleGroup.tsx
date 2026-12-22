import { type ReactNode } from "react";

export interface SegmentedToggleOption<T extends string> {
  value: T;
  label: ReactNode;
}

export interface SegmentedToggleGroupProps<T extends string> {
  ariaLabel: string;
  options: readonly SegmentedToggleOption<T>[];
  value: T;
  onChange: (value: T) => void;
  className?: string;
}

export function SegmentedToggleGroup<T extends string>({
  ariaLabel,
  options,
  value,
  onChange,
  className,
}: SegmentedToggleGroupProps<T>) {
  return (
    <div
      className={
        className ? `segmented-control ${className}` : "segmented-control"
      }
      role="group"
      aria-label={ariaLabel}
    >
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={option.value === value}
          onClick={() => onChange(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}
