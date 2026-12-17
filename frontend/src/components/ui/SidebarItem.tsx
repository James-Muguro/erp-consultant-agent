import type { ReactNode } from "react";

export interface SidebarItemProps {
  active?: boolean;
  disabled?: boolean;
  archived?: boolean;
  onClick?: () => void;
  trailing?: ReactNode;
  title: ReactNode;
  subtitle?: ReactNode;
  ariaLabel?: string;
}

export function SidebarItem({
  active,
  disabled,
  archived,
  onClick,
  trailing,
  title,
  subtitle,
  ariaLabel,
}: SidebarItemProps) {
  const state = active
    ? "bg-accent-soft text-accent-strong"
    : disabled
      ? "text-ink-faint cursor-not-allowed"
      : "text-ink hover:bg-paper";

  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-current={active ? "page" : undefined}
      aria-label={ariaLabel}
      className={`w-full rounded-[--radius-control] px-3 py-2.5 text-left text-sm transition-colors ${state}`}
    >
      <span className="flex min-w-0 items-center gap-2 pr-16">
        <span className="min-w-0 truncate font-medium">{title}</span>
        {archived && (
          <span
            className="shrink-0 rounded-[--radius-pill] border border-border-strong bg-paper px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide text-ink-muted"
            title="This project is archived"
          >
            Archived
          </span>
        )}
        {trailing}
      </span>
      {subtitle && (
        <span className="block truncate pr-16 text-xs text-ink-faint">
          {subtitle}
        </span>
      )}
    </button>
  );
}