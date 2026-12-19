import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../api/client";
import type { InboxItem } from "../types";
import { ErrorRow, LoadingRow } from "../components/workspace/shared";

export function InboxDetailPage() {
  const { itemId } = useParams<{ itemId: string }>();
  const navigate = useNavigate();
  const [item, setItem] = useState<InboxItem | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [acting, setActing] = useState(false);

  const load = useCallback(async () => {
    if (!itemId) {
      setError("Inbox item not found.");
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const next = await api.getInboxItem(itemId);
      setItem(next);
      window.dispatchEvent(new Event("inbox-changed"));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load inbox item.");
    } finally {
      setLoading(false);
    }
  }, [itemId]);

  useEffect(() => {
    void load();
  }, [load]);

  async function toggleRead() {
    if (!item) return;
    setActing(true);
    try {
      const read = Boolean(item.read_at);
      if (read) await api.markInboxItemUnread(item.id);
      else await api.markInboxItemRead(item.id);
      setItem({ ...item, read_at: read ? null : new Date().toISOString() });
      window.dispatchEvent(new Event("inbox-changed"));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not update read state.");
    } finally {
      setActing(false);
    }
  }

  async function resolve() {
    if (!item) return;
    setActing(true);
    try {
      await api.resolveInboxItem(item.id);
      window.dispatchEvent(new Event("inbox-changed"));
      navigate("/inbox");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not resolve this item.");
    } finally {
      setActing(false);
    }
  }

  if (loading) return <LoadingRow label="Loading inbox item…" />;
  if (error && !item) return <ErrorRow message={error} onRetry={() => void load()} />;
  if (!item) return <ErrorRow message={error ?? "Inbox item not found."} onRetry={() => void load()} />;

  return (
    <article className="mx-auto w-full max-w-3xl space-y-4 p-6">
      <Link to="/inbox" className="text-sm text-accent-strong hover:underline">
        Back to inbox
      </Link>
      <header className="rounded-md border border-border bg-surface p-5">
        <p className="text-xs font-medium uppercase tracking-wide text-accent-strong">
          {item.source_type.replace(/_/g, " ")}
        </p>
        <h1 className="mt-2 font-display text-xl text-ink">
          {item.title ?? "Inbox item"}
        </h1>
        {item.subtitle && (
          <p className="mt-2 text-sm text-ink-muted">{item.subtitle}</p>
        )}
        <p className="mt-3 text-xs text-ink-faint">
          Received {item.created_at ? new Date(item.created_at).toLocaleString() : "—"}
          {item.status === "resolved" && item.resolved_at && (
            <> · resolved {new Date(item.resolved_at).toLocaleString()}</>
          )}
        </p>
      </header>

      {error && <p role="alert" className="text-sm text-danger">{error}</p>}

      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          disabled={acting}
          onClick={() => void toggleRead()}
          className="rounded-md border border-border px-3 py-2 text-sm text-ink-muted disabled:opacity-50"
        >
          {item.read_at ? "Mark unread" : "Mark read"}
        </button>
        {item.context_url && (
          <Link
            to={item.context_url}
            className="rounded-md bg-accent px-3 py-2 text-sm font-medium text-white"
          >
            Open workflow
          </Link>
        )}
        {item.status === "pending" && (
          <button
            type="button"
            disabled={acting}
            onClick={() => void resolve()}
            className="rounded-md border border-border px-3 py-2 text-sm text-ink-muted disabled:opacity-50"
          >
            Resolve
          </button>
        )}
      </div>
    </article>
  );
}
