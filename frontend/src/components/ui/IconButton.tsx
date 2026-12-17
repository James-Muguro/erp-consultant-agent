import { forwardRef, type ButtonHTMLAttributes } from "react";

export interface IconButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  "aria-label": string;
  tone?: "neutral" | "danger";
}

export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(
  function IconButton(
    { tone = "neutral", className, ...rest },
    ref,
  ) {
    const toneClass =
      tone === "danger"
        ? "text-ink-faint hover:bg-danger-soft hover:text-danger"
        : "text-ink-faint hover:bg-paper hover:text-ink";
    return (
      <button
        ref={ref}
        type="button"
        {...rest}
        className={[
          "inline-flex shrink-0 items-center justify-center rounded-[--radius-control] p-2 transition-colors",
          "disabled:cursor-not-allowed disabled:opacity-50",
          toneClass,
          className ?? "",
        ].join(" ").trim()}
      />
    );
  },
);