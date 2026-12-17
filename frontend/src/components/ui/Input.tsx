import { forwardRef, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes } from "react";

const FIELD_CLS =
  "w-full rounded-[--radius-control] border border-border bg-paper px-3 py-2.5 text-base text-ink outline-none focus:border-accent sm:text-sm";

export function FieldLabel({
  htmlFor,
  children,
}: {
  htmlFor: string;
  children: ReactNode;
}) {
  return (
    <label htmlFor={htmlFor} className="mb-1 block text-sm text-ink-muted">
      {children}
    </label>
  );
}

export function FieldHelp({ children }: { children: ReactNode }) {
  return <p className="mt-1 text-xs text-ink-faint">{children}</p>;
}

export const TextInput = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(
  function TextInput({ className, ...rest }, ref) {
    return <input ref={ref} {...rest} className={`${FIELD_CLS} ${className ?? ""}`.trim()} />;
  },
);

export const SelectInput = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement>>(
  function SelectInput({ className, ...rest }, ref) {
    return <select ref={ref} {...rest} className={`${FIELD_CLS} ${className ?? ""}`.trim()} />;
  },
);