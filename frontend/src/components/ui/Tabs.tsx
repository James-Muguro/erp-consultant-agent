import type { ReactNode } from "react";
import { Link } from "react-router-dom";

export interface TabItem {
  id: string;
  label: string;
  to: string;
  icon?: ReactNode;
}

export function Tabs({
  items,
  activeId,
  ariaLabel,
  variant = "default",
}: {
  items: TabItem[];
  activeId: string | null;
  ariaLabel: string;
  variant?: "default" | "topbar";
}) {
  const base =
    variant === "topbar"
      ? "flex shrink-0 items-center gap-1.5 rounded-[--radius-control] px-3 py-2 text-sm transition-colors md:py-1.5"
      : "shrink-0 rounded-[--radius-control] px-3 py-2 text-sm transition-colors sm:py-1.5";
  const active = "bg-accent-soft text-accent-strong";
  const inactive = "text-ink-muted hover:bg-paper";

  const wrapper =
    variant === "topbar"
      ? "flex shrink-0 gap-1 overflow-x-auto border-b border-border bg-surface px-3 py-2 md:px-4"
      : "flex shrink-0 gap-1 overflow-x-auto border-b border-border bg-surface px-3 py-2 sm:px-4";

  return (
    <nav role="tablist" aria-label={ariaLabel} className={wrapper}>
      {items.map((it) => {
        const isActive = it.id === activeId;
        return (
          <Link
            key={it.id}
            id={`tab-${it.id}`}
            to={it.to}
            role="tab"
            aria-selected={isActive}
            aria-current={isActive ? "page" : undefined}
            className={`${base} ${isActive ? active : inactive}`}
          >
            {it.icon}
            {it.label}
          </Link>
        );
      })}
    </nav>
  );
}