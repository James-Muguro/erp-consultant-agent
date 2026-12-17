//import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { AlertTriangle, ShieldAlert } from "lucide-react";

export type StateCardTone = "error" | "not-authorized";

export interface StateCardAction {
  label: string;
  onClick?: () => void;
  to?: string;
}

export interface StateCardProps {
  tone: StateCardTone;
  title: string;
  description?: string;
  detail?: string | null;
  primaryAction?: StateCardAction;
  secondaryAction?: StateCardAction;
  inline?: boolean;
}

function ActionButton({ action, primary }: { action: StateCardAction; primary: boolean }) {
  const cls = primary
    ? "inline-block rounded-[--radius-control] bg-accent px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-accent-strong"
    : "inline-block rounded-[--radius-control] border border-border-strong px-4 py-2 text-sm font-medium text-ink-muted transition-colors hover:bg-paper";
  if (action.to) {
    return <Link to={action.to} className={cls}>{action.label}</Link>;
  }
  return (
    <button type="button" onClick={action.onClick} className={cls}>
      {action.label}
    </button>
  );
}

export function StateCard({
  tone,
  title,
  description,
  detail,
  primaryAction,
  secondaryAction,
  inline,
}: StateCardProps) {
  const body = (
    <>
      {tone === "not-authorized" && (
        <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-full bg-paper text-ink-muted">
          <ShieldAlert size={20} aria-hidden="true" />
        </div>
      )}
      {tone === "error" && (
        <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-full bg-danger-soft text-danger">
          <AlertTriangle size={20} aria-hidden="true" />
        </div>
      )}
      <h2 className="font-display text-lg text-ink">{title}</h2>
      {description && (
        <p className="mt-2 text-sm text-ink-muted">{description}</p>
      )}
      {detail && (
        <p className="mt-3 break-words rounded-[--radius-control] bg-danger-soft px-3 py-2 text-xs text-danger">
          {detail}
        </p>
      )}
      {(primaryAction || secondaryAction) && (
        <div className="mt-4 flex flex-wrap justify-center gap-2">
          {primaryAction && <ActionButton action={primaryAction} primary />}
          {secondaryAction && <ActionButton action={secondaryAction} primary={false} />}
        </div>
      )}
    </>
  );

  if (inline) {
    return (
      <div role="alert" className="py-12 text-center">
        {body}
      </div>
    );
  }
  return (
    <div className="flex min-h-screen items-center justify-center bg-paper px-4">
      <div className="w-full max-w-md rounded-[--radius-control] border border-border bg-surface p-6 text-center">
        {body}
      </div>
    </div>
  );
}