import { forwardRef, type ButtonHTMLAttributes } from "react";

export type ButtonVariant =
  | "primary"
  | "secondary"
  | "outline"
  | "danger"
  | "danger-outline"
  | "ghost";

export type ButtonSize = "sm" | "md";

const VARIANTS: Record<ButtonVariant, string> = {
  primary:
    "bg-accent text-white hover:bg-accent-strong disabled:hover:bg-accent",
  secondary:
    "border border-border-strong text-ink-muted hover:bg-paper",
  outline:
    "border border-border-strong text-ink-muted hover:border-accent hover:text-accent",
  danger: "bg-danger text-white hover:brightness-95",
  "danger-outline":
    "border border-border text-ink-muted hover:border-danger hover:text-danger",
  ghost: "text-ink-muted hover:bg-paper hover:text-ink",
};

const SIZES: Record<ButtonSize, string> = {
  sm: "px-3 py-1.5 text-xs",
  md: "px-4 py-2 text-sm",
};

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  fullWidth?: boolean;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  function Button(
    { variant = "primary", size = "md", fullWidth, className, ...rest },
    ref,
  ) {
    return (
      <button
        ref={ref}
        {...rest}
        className={[
          "inline-flex shrink-0 items-center justify-center gap-2 rounded-[--radius-control] font-medium transition-colors",
          "disabled:cursor-not-allowed disabled:opacity-60",
          SIZES[size],
          VARIANTS[variant],
          fullWidth ? "w-full" : "",
          className ?? "",
        ].join(" ").trim()}
      />
    );
  },
);