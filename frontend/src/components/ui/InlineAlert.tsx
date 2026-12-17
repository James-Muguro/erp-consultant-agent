import type { ReactNode } from "react";

export type AlertTone = "danger" | "warning" | "info";

const TONES: Record<AlertTone, string> = {
  danger: "bg-danger-soft text-danger",
  warning: "bg-warning-soft text-warning",
  info: "border border-border bg-paper text-ink-muted",
};

export function InlineAlert({
  tone = "danger",
  children,
  className,
}: {
  tone?: AlertTone;
  children: ReactNode;
  className?: string;
}) {
  return (
    <p
      role="alert"
      className={`rounded-[--radius-control] px-3 py-2 text-sm ${TONES[tone]} ${className ?? ""}`}
    >
      {children}
    </p>
  );
}