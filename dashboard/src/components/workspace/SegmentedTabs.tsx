import { type KeyboardEvent, type ReactNode, useRef } from "react";

export interface SegmentedTabItem<T extends string> {
  value: T;
  label: ReactNode;
}

export interface SegmentedTabsProps<T extends string> {
  idPrefix: string;
  ariaLabel: string;
  tabs: readonly SegmentedTabItem<T>[];
  value: T;
  onChange: (value: T) => void;
  className?: string;
}

export interface SegmentedTabPanelProps<T extends string> {
  idPrefix: string;
  value: T;
  activeValue: T;
  className?: string;
  children: ReactNode;
}

export function getTabId(idPrefix: string, value: string): string {
  return `${idPrefix}-tab-${value}`;
}

export function getTabPanelId(idPrefix: string, value: string): string {
  return `${idPrefix}-panel-${value}`;
}

export function SegmentedTabs<T extends string>({
  idPrefix,
  ariaLabel,
  tabs,
  value,
  onChange,
  className,
}: SegmentedTabsProps<T>) {
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const activeIndex = tabs.findIndex((tab) => tab.value === value);

  const handleKeyDown = (
    event: KeyboardEvent<HTMLButtonElement>,
    index: number,
  ) => {
    if (tabs.length === 0) return;

    let nextIndex: number | null = null;
    if (event.key === "ArrowRight") {
      nextIndex = (index + 1) % tabs.length;
    } else if (event.key === "ArrowLeft") {
      nextIndex = (index - 1 + tabs.length) % tabs.length;
    } else if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = tabs.length - 1;
    }

    if (nextIndex === null) return;

    event.preventDefault();
    const nextTab = tabs[nextIndex];
    onChange(nextTab.value);
    tabRefs.current[nextIndex]?.focus();
  };

  return (
    <div
      className={
        className ? `segmented-control ${className}` : "segmented-control"
      }
      role="tablist"
      aria-label={ariaLabel}
    >
      {tabs.map((tab, index) => {
        const isSelected = tab.value === value;
        const isTabbable = isSelected || (activeIndex === -1 && index === 0);
        return (
          <button
            key={tab.value}
            ref={(el) => {
              tabRefs.current[index] = el;
            }}
            id={getTabId(idPrefix, tab.value)}
            type="button"
            role="tab"
            aria-selected={isSelected}
            aria-controls={getTabPanelId(idPrefix, tab.value)}
            tabIndex={isTabbable ? 0 : -1}
            onClick={() => onChange(tab.value)}
            onKeyDown={(event) => handleKeyDown(event, index)}
          >
            {tab.label}
          </button>
        );
      })}
    </div>
  );
}

export function SegmentedTabPanel<T extends string>({
  idPrefix,
  value,
  activeValue,
  className,
  children,
}: SegmentedTabPanelProps<T>) {
  const isActive = value === activeValue;
  return (
    <div
      id={getTabPanelId(idPrefix, value)}
      role="tabpanel"
      aria-labelledby={getTabId(idPrefix, value)}
      hidden={!isActive}
      className={className}
    >
      {isActive ? children : null}
    </div>
  );
}
