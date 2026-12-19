import { useCallback, useEffect, useState } from "react";
import { Download, FileText } from "lucide-react";
import { useParams } from "react-router-dom";
import { api } from "../../api/client";
import type { UploadedDocument } from "../../types";
import { EmptyRow, ErrorRow, LoadingRow } from "../../components/workspace/shared";

export function ProjectDocumentsView() {
  const { sessionId } = useParams<{ sessionId: string }>();
  const [documents, setDocuments] = useState<UploadedDocument[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [downloading, setDownloading] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!sessionId) {
      setError("Project not found.");
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const result = await api.listUploads(sessionId);
      setDocuments(result.documents);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load project uploads.");
    } finally {
      setLoading(false);
    }
  }, [sessionId]);

  useEffect(() => {
    void load();
  }, [load]);

  async function download(document: UploadedDocument) {
    if (!sessionId) return;
    setDownloading(document.id);
    setError(null);
    try {
      await api.downloadUpload(sessionId, document.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not open this document.");
    } finally {
      setDownloading(null);
    }
  }

  if (loading) return <LoadingRow label="Loading project documents…" />;
  if (error && documents.length === 0) return <ErrorRow message={error} onRetry={() => void load()} />;

  return (
    <section className="space-y-3">
      <header>
        <h2 className="font-display text-lg text-ink">Project documents</h2>
        <p className="mt-1 text-sm text-ink-muted">
          Documents shared with you for this project.
        </p>
      </header>
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      {documents.length === 0 ? (
        <EmptyRow label="No project documents have been shared." />
      ) : (
        <ul className="space-y-2">
          {documents.map((document) => (
            <li
              key={document.id}
              className="flex items-center justify-between gap-3 rounded-md border border-border bg-surface p-3"
            >
              <span className="flex min-w-0 items-center gap-2">
                <FileText size={16} className="shrink-0 text-ink-faint" aria-hidden="true" />
                <span className="truncate text-sm text-ink">{document.filename}</span>
              </span>
              <button
                type="button"
                onClick={() => void download(document)}
                disabled={downloading !== null}
                aria-label={`Download ${document.filename}`}
                className="rounded-md p-2 text-ink-faint hover:bg-paper hover:text-ink disabled:opacity-50"
              >
                <Download size={15} aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
