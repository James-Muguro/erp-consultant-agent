import type { ReactNode } from "react";
import type { IssueSeverity, ReviewStatus } from "../../types";

export type BadgeTone =
  | ReviewStatus                       // draft | approved | rejected
  | IssueSeverity                      // low | medium | high
  | "critical"
  | "pending"                          // awaiting confirmation
  | "complete"                         // resolved
  | "gap"                              // missing coverage
  | "covered"                          // has coverage
  | "attention"                        // requires a look
  | "archived"
  | "granted"
  | "neutral";

const TONES: Record<BadgeTone, string> = {
  draft:       "bg-paper text-ink-muted border-border-strong",
  approved:    "bg-accent-soft text-accent-strong border-accent",
  rejected:    "bg-danger-soft text-danger border-danger",
  low:         "bg-paper text-ink-muted border-border-strong",
  medium:      "bg-warning-soft text-warning border-warning",
  high:        "bg-danger-soft text-danger border-danger",
  critical:    "bg-critical-soft text-critical border-critical",
  pending:     "bg-pending-soft text-pending border-pending",
  complete:    "bg-complete-soft text-complete border-complete",
  gap:         "bg-gap-soft text-gap border-gap",
  covered:     "bg-covered-soft text-covered border-covered",
  attention:   "bg-attention-soft text-attention border-attention",
  archived:    "bg-paper text-ink-muted border-border-strong",
  granted:     "bg-covered-soft text-covered border-covered",
  neutral:     "bg-paper text-ink-muted border-border-strong",
};

export function Badge({
  tone,
  children,
}: {
  tone: BadgeTone;
  children: ReactNode;
}) {
  return (
    <span
      className={`shrink-0 rounded-[--radius-pill] border px-2 py-0.5 text-xs font-medium ${
        TONES[tone] ?? TONES.neutral
      }`}
    >
      {children}
    </span>
  );
}

/* Compatibility shims so existing call sites continue to work. */
export function StatusBadge({ status }: { status: ReviewStatus }) {
  return <Badge tone={status}>{status}</Badge>;
}
export function SeverityBadge({ severity }: { severity: IssueSeverity }) {
  return <Badge tone={severity}>{severity}</Badge>;
}