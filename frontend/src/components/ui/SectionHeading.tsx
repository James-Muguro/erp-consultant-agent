import type { ReactNode } from "react";

export function SectionHeading({
  id,
  children,
}: {
  id?: string;
  children: ReactNode;
}) {
  return (
    <h4 id={id} className="mb-2 text-sm font-medium text-ink-muted">
      {children}
    </h4>
  );
}