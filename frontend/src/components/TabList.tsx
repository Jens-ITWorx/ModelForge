import type { KeyboardEvent, ReactNode } from "react";

/**
 * The console's single tab implementation. Every workspace that presents tabbed detail uses it, so
 * the full ARIA tabs pattern — labelled tablist, tab/panel id pairing in both directions, selected
 * state, roving tabindex and Left/Right/Home/End keyboard movement — is implemented once instead of
 * being re-derived, and partially, per workspace.
 */
export type TabDescriptor<T extends string> = { key: T; label: string };

export const tabId = (idPrefix: string, key: string) => `${idPrefix}-tab-${key}`;
export const tabPanelId = (idPrefix: string, key: string) => `${idPrefix}-panel-${key}`;

export function TabList<T extends string>({ idPrefix, label, className, tabs, active, onSelect }: {
  idPrefix: string;
  label: string;
  className: string;
  tabs: ReadonlyArray<TabDescriptor<T>>;
  active: T;
  onSelect: (key: T) => void;
}) {
  function onKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === "Home" ? 0
      : event.key === "End" ? tabs.length - 1
      : (index + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
    const target = event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next];
    onSelect(tabs[next].key);
    // Selection follows focus, so the panel and the focused tab never disagree.
    window.requestAnimationFrame(() => target?.focus());
  }

  return <div className={className} role="tablist" aria-label={label}>
    {tabs.map((item, index) => <button
      key={item.key}
      role="tab"
      id={tabId(idPrefix, item.key)}
      aria-controls={tabPanelId(idPrefix, item.key)}
      aria-selected={active === item.key}
      tabIndex={active === item.key ? 0 : -1}
      className={active === item.key ? "active" : ""}
      onKeyDown={(event) => onKeyDown(event, index)}
      onClick={() => onSelect(item.key)}
    >{item.label}</button>)}
  </div>;
}

export function TabPanel({ idPrefix, active, className, children }: {
  idPrefix: string;
  active: string;
  className?: string;
  children: ReactNode;
}) {
  return <div
    role="tabpanel"
    id={tabPanelId(idPrefix, active)}
    aria-labelledby={tabId(idPrefix, active)}
    tabIndex={0}
    className={className}
  >{children}</div>;
}
