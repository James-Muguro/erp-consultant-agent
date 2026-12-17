export function EmptyRow({ label }: { label: string }) {
  return <p className="py-6 text-center text-sm text-ink-faint">{label}</p>;
}

export function LoadingRow({ label }: { label: string }) {
  return (
    <p role="status" aria-live="polite" className="py-6 text-center text-sm text-ink-faint">
      {label}
    </p>
  );
}

export function ErrorRow({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div role="alert" className="py-6 text-center text-sm">
      <p className="text-danger">{message}</p>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="mt-2 text-xs text-ink-muted underline hover:text-accent"
        >
          Try again
        </button>
      )}
    </div>
  );
}