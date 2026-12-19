import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { ApiError, api } from "../api/client";

export function AcceptInvitationPage() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [organizationId, setOrganizationId] = useState<string | null>(null);

  async function accept() {
    if (!token || busy) return;
    setBusy(true);
    setError(null);
    try {
      const result = await api.acceptOrganizationInvitation(token);
      setOrganizationId(result.organization_id);
    } catch (acceptError) {
      setError(
        acceptError instanceof ApiError
          ? acceptError.message
          : "The invitation could not be accepted.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex-1 overflow-y-auto">
      <div className="mx-auto max-w-xl px-4 py-12">
        <section className="rounded-md border border-border bg-surface p-6">
          <h1 className="font-display text-2xl text-ink">Organization invitation</h1>
          {organizationId ? (
            <>
              <p role="status" className="mt-3 text-sm text-ink-muted">
                Invitation accepted. Your organization membership is ready.
              </p>
              <a
                href={`/org/${encodeURIComponent(organizationId)}`}
                className="mt-5 inline-flex rounded-md bg-accent px-4 py-2 text-sm font-medium text-white hover:bg-accent-strong"
              >
                Continue to organization
              </a>
            </>
          ) : !token ? (
            <p role="alert" className="mt-3 text-sm text-danger">
              This invitation link is missing its invitation token.
            </p>
          ) : (
            <>
              <p className="mt-3 text-sm text-ink-muted">
                Accept the invitation using the account whose email address received it.
              </p>
              {error && <p role="alert" className="mt-3 text-sm text-danger">{error}</p>}
              <button
                type="button"
                onClick={() => void accept()}
                disabled={busy}
                className="mt-5 rounded-md bg-accent px-4 py-2 text-sm font-medium text-white hover:bg-accent-strong disabled:opacity-50"
              >
                {busy ? "Accepting…" : "Accept invitation"}
              </button>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
