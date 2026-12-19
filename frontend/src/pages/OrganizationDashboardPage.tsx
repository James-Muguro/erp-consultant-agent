import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";
import { Building2, RefreshCw } from "lucide-react";
import { useAuth } from "../context/useAuth";
import { useCapabilities } from "../auth/useCapabilities";
import { ApiError, api } from "../api/client";
import type {
  OrganizationAuditEvent,
  OrganizationDetails,
  OrganizationInvitation,
  OrganizationMember,
  OrganizationProject,
} from "../types";
import { NotAuthorizedState } from "../routes/NotAuthorizedState";
import { ErrorRow, LoadingRow, WorkspaceCard } from "../components/workspace/shared";

type OrgTab = "overview" | "members" | "projects" | "activity" | "settings";

function messageFor(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "The organization information could not be loaded.";
}

export function OrganizationDashboardPage() {
  const { orgId } = useParams<{ orgId: string }>();
  const { user } = useAuth();
  const capabilities = useCapabilities();
  const [organization, setOrganization] = useState<OrganizationDetails | null>(null);
  const [members, setMembers] = useState<OrganizationMember[]>([]);
  const [invitations, setInvitations] = useState<OrganizationInvitation[]>([]);
  const [projects, setProjects] = useState<OrganizationProject[]>([]);
  const [events, setEvents] = useState<OrganizationAuditEvent[]>([]);
  const [tab, setTab] = useState<OrgTab>("overview");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [memberSearch, setMemberSearch] = useState("");

  const canManageMembers = !!orgId && capabilities.canInOrganization(
    orgId,
    "org:member:manage",
  );
  const canManageSettings = !!orgId && capabilities.canInOrganization(
    orgId,
    "org:settings:edit",
  );
  const canReadAudit = !!orgId && capabilities.canInOrganization(
    orgId,
    "org:audit:read",
  );
  const canManageProjects = !!orgId && capabilities.canInOrganization(
    orgId,
    "org:projects:manage",
  );
  const isOwner = organization?.role === "owner" ||
    user?.organizations.find((item) => item.id === orgId)?.role === "owner";

  const loadOrganization = useCallback(async () => {
    if (!orgId) return;
    setLoading(true);
    setError(null);
    try {
      const [org, projectResult] = await Promise.all([
        api.organization(orgId),
        api.organizationProjects(orgId),
      ]);
      setOrganization(org);
      setProjects(projectResult.projects);
      const [membersResult, invitationResult, auditResult] = await Promise.all([
        canManageMembers
          ? api.organizationMembers(orgId, memberSearch)
          : Promise.resolve({ members: [] }),
        canManageMembers
          ? api.organizationInvitations(orgId)
          : Promise.resolve({ invitations: [] }),
        canReadAudit
          ? api.organizationAudit(orgId)
          : Promise.resolve({ events: [] }),
      ]);
      setMembers(membersResult.members);
      setInvitations(invitationResult.invitations);
      setEvents(auditResult.events);
    } catch (loadError) {
      setError(messageFor(loadError));
    } finally {
      setLoading(false);
    }
  }, [orgId, canManageMembers, canReadAudit, memberSearch]);

  useEffect(() => {
    void loadOrganization();
  }, [loadOrganization]);

  if (!orgId) {
    return (
      <NotAuthorizedState
        title="Organization not available"
        description="This organization link is invalid."
      />
    );
  }
  if (!capabilities.isInOrganization(orgId)) {
    return (
      <NotAuthorizedState
        title="Organization not available"
        description="You are not a member of this organization, or it no longer exists."
      />
    );
  }
  const organizationId = orgId;

  async function handleInvite(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    try {
      await api.createOrganizationInvitation(
        organizationId,
        String(data.get("email") ?? ""),
        String(data.get("role") ?? "member") as "admin" | "member",
      );
      form.reset();
      await loadOrganization();
    } catch (inviteError) {
      setError(messageFor(inviteError));
    }
  }

  async function updateMember(
    member: OrganizationMember,
    changes: { role?: "admin" | "member"; status?: "active" | "suspended" },
  ) {
    try {
      await api.updateOrganizationMember(organizationId, member.user_id, changes);
      await loadOrganization();
    } catch (memberError) {
      setError(messageFor(memberError));
    }
  }

  async function removeMember(member: OrganizationMember) {
    if (!window.confirm(`Remove ${member.email} from this organization?`)) return;
    try {
      await api.removeOrganizationMember(organizationId, member.user_id);
      await loadOrganization();
    } catch (memberError) {
      setError(messageFor(memberError));
    }
  }

  async function revokeInvitation(invitation: OrganizationInvitation) {
    try {
      await api.revokeOrganizationInvitation(organizationId, invitation.id);
      await loadOrganization();
    } catch (invitationError) {
      setError(messageFor(invitationError));
    }
  }

  async function saveOrganization(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    try {
      const updated = await api.updateOrganization(organizationId, {
        name: String(data.get("name") ?? "").trim(),
        project_limit: String(data.get("project_limit") ?? "").trim()
          ? Number(data.get("project_limit"))
          : null,
      });
      setOrganization(updated);
    } catch (settingsError) {
      setError(messageFor(settingsError));
    }
  }

  async function transferOwnership(userId: string) {
    if (!userId || !window.confirm("Transfer organization ownership? You will become an admin.")) return;
    try {
      await api.transferOrganizationOwnership(organizationId, userId);
      setOrganization((current) => current ? { ...current, role: "admin" } : current);
      await loadOrganization();
      setNotice("Ownership transferred. Your organization role is now admin.");
    } catch (transferError) {
      setError(messageFor(transferError));
    }
  }

  async function reassignWork(fromUserId: string, toUserId: string) {
    if (!fromUserId || !toUserId) return;
    try {
      const result = await api.reassignOrganizationWork(organizationId, fromUserId, toUserId);
      setError(null);
      setNotice(`Reassigned ${result.reassigned_grants} artifact assignment(s).`);
      await loadOrganization();
    } catch (reassignError) {
      setError(messageFor(reassignError));
    }
  }

  async function revokeGrant(
    project: OrganizationProject,
    userId: string,
    artifactType: string,
  ) {
    try {
      await api.revokeOrganizationProjectGrant(
        organizationId,
        project.session_id,
        userId,
        artifactType,
      );
      await loadOrganization();
    } catch (grantError) {
      setError(messageFor(grantError));
    }
  }

  async function downloadOrganizationDocument(
    project: OrganizationProject,
    document: { id: string; filename: string },
    kind: "uploaded" | "generated",
  ) {
    try {
      await api.downloadOrganizationProjectDocument(
        organizationId,
        project.session_id,
        document.id,
        kind,
        document.filename,
      );
    } catch (downloadError) {
      setError(messageFor(downloadError));
    }
  }

  async function createGrant(
    project: OrganizationProject,
    grant: {
      user_id: string;
      artifact_type: string;
      is_signatory?: boolean;
      is_uat_participant?: boolean;
    },
  ) {
    try {
      await api.createOrganizationProjectGrant(organizationId, project.session_id, grant);
      setNotice("Artifact assignment saved.");
      await loadOrganization();
    } catch (grantError) {
      setError(messageFor(grantError));
    }
  }

  const tabs: Array<{ id: OrgTab; label: string; visible: boolean }> = [
    { id: "overview", label: "Overview", visible: true },
    { id: "members", label: "Members", visible: canManageMembers },
    { id: "projects", label: "Projects", visible: true },
    { id: "activity", label: "Activity", visible: canReadAudit },
    { id: "settings", label: "Settings", visible: canManageSettings },
  ];

  if (loading && !organization) {
    return <LoadingRow label="Loading organization…" />;
  }
  if (error && !organization) {
    return <ErrorRow message={error} onRetry={() => void loadOrganization()} />;
  }
  if (!organization) {
    return <ErrorRow message="Organization not found." onRetry={() => void loadOrganization()} />;
  }

  const projectCount = projects.length;
  const assignmentCount = projects.reduce((total, project) => total + project.assignments.length, 0);
  const documentCount = projects.reduce(
    (total, project) => total + project.uploaded_documents.length + project.generated_documents.length,
    0,
  );

  return (
    <div className="flex-1 overflow-y-auto">
      <div className="mx-auto max-w-6xl px-4 py-8 sm:px-6 sm:py-10">
        <header className="mb-6 flex flex-wrap items-center justify-between gap-4">
          <div className="flex min-w-0 items-center gap-3">
            <span className="flex h-10 w-10 items-center justify-center rounded-md bg-accent-soft text-accent-strong">
              <Building2 size={20} aria-hidden="true" />
            </span>
            <div className="min-w-0">
              <h1 className="truncate font-display text-2xl text-ink">{organization.name}</h1>
              <p className="text-xs text-ink-muted">
                Organization · your role: {organization.role}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => void loadOrganization()}
            disabled={loading}
            className="inline-flex items-center gap-2 rounded-md border border-border-strong px-3 py-2 text-sm text-ink-muted hover:border-accent hover:text-accent disabled:opacity-50"
          >
            <RefreshCw size={14} aria-hidden="true" />
            Refresh
          </button>
        </header>

        <nav aria-label="Organization sections" className="mb-6 flex gap-2 overflow-x-auto border-b border-border">
          {tabs.filter((item) => item.visible).map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id)}
              aria-current={tab === item.id ? "page" : undefined}
              className={`shrink-0 border-b-2 px-3 py-2 text-sm ${
                tab === item.id
                  ? "border-accent font-medium text-accent-strong"
                  : "border-transparent text-ink-muted hover:text-ink"
              }`}
            >
              {item.label}
            </button>
          ))}
        </nav>

        {error && (
          <div role="alert" className="mb-4 flex items-center justify-between gap-3 rounded-md bg-danger-soft px-4 py-3 text-sm text-danger">
            <span>{error}</span>
            <button type="button" onClick={() => setError(null)} aria-label="Dismiss error" className="font-medium underline">
              Dismiss
            </button>
          </div>
        )}
        {notice && (
          <div role="status" className="mb-4 flex items-center justify-between gap-3 rounded-md bg-accent-soft px-4 py-3 text-sm text-accent-strong">
            <span>{notice}</span>
            <button type="button" onClick={() => setNotice(null)} aria-label="Dismiss notification" className="font-medium underline">
              Dismiss
            </button>
          </div>
        )}

        {tab === "overview" && (
          <div className="grid gap-4 sm:grid-cols-3">
            <WorkspaceCard title="Projects">
              <p className="text-3xl font-semibold text-ink">{projectCount}</p>
              <p className="mt-1 text-xs text-ink-muted">Organization projects</p>
            </WorkspaceCard>
            <WorkspaceCard title="Documents">
              <p className="text-3xl font-semibold text-ink">{documentCount}</p>
              <p className="mt-1 text-xs text-ink-muted">Uploaded and generated</p>
            </WorkspaceCard>
            <WorkspaceCard title="Assignments">
              <p className="text-3xl font-semibold text-ink">{assignmentCount}</p>
              <p className="mt-1 text-xs text-ink-muted">Active artifact assignments</p>
            </WorkspaceCard>
            <WorkspaceCard title="Organization">
              <p className="text-sm text-ink-muted">
                {organization.project_limit === null
                  ? "No project limit is configured."
                  : `${projectCount} of ${organization.project_limit} projects used.`}
              </p>
              <p className="mt-2 text-xs text-ink-faint">
                Project and artifact visibility follows active organization membership and per-project grants.
              </p>
            </WorkspaceCard>
            {canManageMembers && (
              <WorkspaceCard title="Membership">
                <p className="text-sm text-ink-muted">
                  {members.length} member{members.length === 1 ? "" : "s"} · {invitations.length} pending invitation{invitations.length === 1 ? "" : "s"}
                </p>
              </WorkspaceCard>
            )}
          </div>
        )}

        {tab === "members" && canManageMembers && (
          <div className="space-y-5">
            <WorkspaceCard title="Invite a member">
              <form onSubmit={handleInvite} className="grid gap-3 sm:grid-cols-[1fr_180px_auto]">
                <input
                  name="email"
                  type="email"
                  required
                  maxLength={254}
                  placeholder="name@example.com"
                  aria-label="Invite email"
                  className="rounded-md border border-border-strong bg-paper px-3 py-2 text-sm text-ink"
                />
                <select
                  name="role"
                  aria-label="Invitation role"
                  className="rounded-md border border-border-strong bg-paper px-3 py-2 text-sm text-ink"
                >
                  <option value="member">Member</option>
                  {isOwner && <option value="admin">Admin</option>}
                </select>
                <button type="submit" className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-white hover:bg-accent-strong">
                  Send invitation
                </button>
              </form>
              <p className="mt-2 text-xs text-ink-faint">Invitations expire after 7 days and can only be accepted by the invited email address.</p>
            </WorkspaceCard>

            <WorkspaceCard title="Members" action={
              <input
                value={memberSearch}
                onChange={(event) => setMemberSearch(event.target.value)}
                placeholder="Search email or name"
                aria-label="Search members"
                className="w-48 rounded-md border border-border-strong bg-paper px-2 py-1 text-xs text-ink"
              />
            }>
              {members.length === 0 ? (
                <p className="py-5 text-center text-sm text-ink-faint">No members match this search.</p>
              ) : (
                <div className="divide-y divide-border">
                  {members.map((member) => {
                    const canManageThisMember = member.role !== "owner" &&
                      (isOwner || member.role === "member");
                    return (
                      <div key={member.user_id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                        <div className="min-w-0">
                          <p className="truncate text-sm font-medium text-ink">{member.name || member.email}</p>
                          <p className="truncate text-xs text-ink-muted">
                            {member.email} · {member.application_roles.length ? member.application_roles.join(", ") : "no application role"}
                          </p>
                        </div>
                        <div className="flex flex-wrap items-center gap-2">
                          {canManageThisMember && (
                            <>
                              <select
                                aria-label={`Role for ${member.email}`}
                                value={member.role}
                                onChange={(event) => void updateMember(member, { role: event.target.value as "admin" | "member" })}
                                className="rounded-md border border-border-strong bg-paper px-2 py-1.5 text-xs text-ink"
                              >
                                <option value="member">Member</option>
                                {isOwner && <option value="admin">Admin</option>}
                              </select>
                              <button
                                type="button"
                                onClick={() => void updateMember(member, { status: member.status === "active" ? "suspended" : "active" })}
                                className="rounded-md border border-border-strong px-2 py-1.5 text-xs text-ink-muted hover:text-ink"
                              >
                                {member.status === "active" ? "Suspend" : "Reactivate"}
                              </button>
                              <button
                                type="button"
                                onClick={() => void removeMember(member)}
                                className="rounded-md border border-danger px-2 py-1.5 text-xs text-danger hover:bg-danger-soft"
                              >
                                Remove
                              </button>
                              {canManageProjects && member.status === "active" && member.application_roles.includes("erp_user") && (
                                <WorkReassignmentForm
                                  members={members}
                                  source={member}
                                  onReassign={reassignWork}
                                />
                              )}
                            </>
                          )}
                          <span className="rounded-full bg-paper px-2 py-1 text-[10px] uppercase tracking-wide text-ink-faint">
                            {member.role} · {member.status}
                          </span>
                          {isOwner && canManageThisMember && member.status === "active" && (
                            <button
                              type="button"
                              onClick={() => void transferOwnership(member.user_id)}
                              className="rounded-md border border-border-strong px-2 py-1.5 text-xs text-ink-muted hover:text-accent"
                            >
                              Transfer ownership
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </WorkspaceCard>

            <WorkspaceCard title="Pending invitations">
              {invitations.length === 0 ? (
                <p className="py-5 text-center text-sm text-ink-faint">No pending invitations.</p>
              ) : (
                <ul className="divide-y divide-border">
                  {invitations.map((invitation) => (
                    <li key={invitation.id} className="flex items-center justify-between gap-3 py-3">
                      <span className="min-w-0">
                        <span className="block truncate text-sm text-ink">{invitation.email}</span>
                        <span className="text-xs text-ink-muted">{invitation.role} · expires {new Date(invitation.expires_at).toLocaleDateString()}</span>
                      </span>
                      <button
                        type="button"
                        onClick={() => void revokeInvitation(invitation)}
                        className="rounded-md border border-border-strong px-2 py-1.5 text-xs text-ink-muted hover:text-danger"
                      >
                        Revoke
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </WorkspaceCard>
          </div>
        )}

        {tab === "projects" && (
          <WorkspaceCard title="Organization projects">
            {projects.length === 0 ? (
              <p className="py-8 text-center text-sm text-ink-faint">No organization projects yet. Create a project and select this organization as its tenant.</p>
            ) : (
              <div className="space-y-4">
                {projects.map((project) => (
                  <article key={project.session_id} className="rounded-md border border-border p-4">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <h3 className="font-medium text-ink">{project.project_name}</h3>
                        <p className="text-xs text-ink-muted">{project.module} · {project.erp_system} · {project.current_phase.replace(/_/g, " ")}</p>
                      </div>
                      <span className="text-xs text-ink-faint">Updated {new Date(project.updated_at).toLocaleDateString()}</span>
                    </div>
                    <div className="mt-3 grid gap-3 sm:grid-cols-3">
                      <ProjectDocumentList
                        label="Uploaded documents"
                        documents={project.uploaded_documents}
                        kind="uploaded"
                        canDownload={canManageProjects}
                        onDownload={(document) => downloadOrganizationDocument(project, document, "uploaded")}
                      />
                      <ProjectDocumentList
                        label="Generated documents"
                        documents={project.generated_documents}
                        kind="generated"
                        canDownload={canManageProjects}
                        onDownload={(document) => downloadOrganizationDocument(project, document, "generated")}
                      />
                      <div>
                        <h4 className="text-xs font-medium text-ink-muted">Artifact assignments</h4>
                        {project.assignments.length ? (
                          <ul className="mt-1 space-y-1">
                            {project.assignments.map((assignment) => (
                              <li key={`${assignment.user_id}-${assignment.artifact_type}`} className="flex items-center justify-between gap-2 text-xs">
                                <span className="break-all text-ink">{assignment.email} · {assignment.artifact_type}</span>
                                {canManageProjects && (
                                  <button
                                    type="button"
                                    onClick={() => void revokeGrant(project, assignment.user_id, assignment.artifact_type)}
                                    className="shrink-0 text-danger underline"
                                  >
                                    Revoke
                                  </button>
                                )}
                              </li>
                            ))}
                          </ul>
                        ) : (
                          <p className="mt-1 text-xs text-ink-faint">None</p>
                        )}
                        {canManageProjects && (
                          <ProjectGrantForm
                            members={members}
                            onGrant={(grant) => createGrant(project, grant)}
                          />
                        )}
                      </div>
                    </div>
                    {capabilities.can("phase:execute") && (
                      <a href={`/p/${encodeURIComponent(project.session_id)}`} className="mt-3 inline-block text-xs font-medium text-accent-strong underline">
                        Open project
                      </a>
                    )}
                  </article>
                ))}
              </div>
            )}
          </WorkspaceCard>
        )}

        {tab === "activity" && canReadAudit && (
          <WorkspaceCard title="Organization activity">
            {events.length === 0 ? (
              <p className="py-8 text-center text-sm text-ink-faint">No organization activity has been recorded yet.</p>
            ) : (
              <ol className="divide-y divide-border">
                {events.map((event) => (
                  <li key={event.id} className="py-3">
                    <p className="text-sm text-ink">
                      <span className="font-medium">{event.actor_email || "Former member"}</span>{" "}
                      {event.action.replace(/^organization\./, "").replace(/_/g, " ")}
                      {event.target_id ? ` · ${event.target_type} ${event.target_id}` : ""}
                    </p>
                    <time className="text-xs text-ink-faint" dateTime={event.created_at}>
                      {new Date(event.created_at).toLocaleString()}
                    </time>
                  </li>
                ))}
              </ol>
            )}
          </WorkspaceCard>
        )}

        {tab === "settings" && canManageSettings && (
          <WorkspaceCard title="Organization settings">
            <form onSubmit={saveOrganization} className="max-w-xl space-y-4">
              <label className="block">
                <span className="mb-1 block text-sm text-ink-muted">Organization name</span>
                <input name="name" required maxLength={200} defaultValue={organization.name} className="w-full rounded-md border border-border-strong bg-paper px-3 py-2 text-sm text-ink" />
              </label>
              <label className="block">
                <span className="mb-1 block text-sm text-ink-muted">Project limit</span>
                <input name="project_limit" type="number" min={1} max={10000} defaultValue={organization.project_limit ?? ""} placeholder="Unlimited" className="w-full rounded-md border border-border-strong bg-paper px-3 py-2 text-sm text-ink" />
                <span className="mt-1 block text-xs text-ink-faint">The server blocks creation of new organization projects above this limit. Leave blank for no limit.</span>
              </label>
              <button type="submit" className="rounded-md bg-accent px-4 py-2 text-sm font-medium text-white hover:bg-accent-strong">
                Save settings
              </button>
            </form>
          </WorkspaceCard>
        )}
      </div>
    </div>
  );
}

function WorkReassignmentForm({
  members,
  source,
  onReassign,
}: {
  members: OrganizationMember[];
  source: OrganizationMember;
  onReassign: (fromUserId: string, toUserId: string) => Promise<void>;
}) {
  const eligible = useMemo(
    () => members.filter((member) =>
      member.user_id !== source.user_id &&
      member.status === "active" &&
      member.application_roles.includes("erp_user"),
    ),
    [members, source.user_id],
  );
  const [target, setTarget] = useState("");
  if (!eligible.length) return null;
  return (
    <div className="flex items-center gap-1">
      <select
        aria-label={`Reassign work from ${source.email}`}
        value={target}
        onChange={(event) => setTarget(event.target.value)}
        className="max-w-36 rounded-md border border-border-strong bg-paper px-2 py-1.5 text-xs text-ink"
      >
        <option value="">Reassign to…</option>
        {eligible.map((member) => (
          <option key={member.user_id} value={member.user_id}>{member.name || member.email}</option>
        ))}
      </select>
      <button
        type="button"
        disabled={!target}
        onClick={() => void onReassign(source.user_id, target)}
        className="rounded-md border border-border-strong px-2 py-1.5 text-xs text-ink-muted disabled:opacity-50"
      >
        Reassign
      </button>
    </div>
  );
}

function ProjectDocumentList({
  label,
  documents,
  kind,
  canDownload,
  onDownload,
}: {
  label: string;
  documents: Array<{ id: string; filename: string; label?: string }>;
  kind: "uploaded" | "generated";
  canDownload: boolean;
  onDownload: (document: { id: string; filename: string }) => void;
}) {
  return (
    <div>
      <h4 className="text-xs font-medium text-ink-muted">{label}</h4>
      {documents.length ? (
        <ul className="mt-1 space-y-1">
          {documents.map((document) => (
            <li key={document.id} className="flex items-start justify-between gap-2 text-xs">
              <span className="break-all text-ink">
                {kind === "generated" && document.label ? `${document.label}: ` : ""}
                {document.filename}
              </span>
              {canDownload && (
                <button
                  type="button"
                  onClick={() => onDownload(document)}
                  className="shrink-0 text-accent-strong underline"
                >
                  Download
                </button>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-1 text-xs text-ink-faint">None</p>
      )}
    </div>
  );
}

function ProjectGrantForm({
  members,
  onGrant,
}: {
  members: OrganizationMember[];
  onGrant: (grant: {
    user_id: string;
    artifact_type: string;
    is_signatory?: boolean;
    is_uat_participant?: boolean;
  }) => Promise<void>;
}) {
  const eligible = members.filter((member) =>
    member.status === "active" && member.application_roles.includes("erp_user"),
  );
  const [userId, setUserId] = useState("");
  const [artifactType, setArtifactType] = useState("requirements_questionnaire");
  if (!eligible.length) return null;
  return (
    <form
      className="mt-3 space-y-2"
      onSubmit={(event) => {
        event.preventDefault();
        if (userId) void onGrant({
          user_id: userId,
          artifact_type: artifactType,
          is_signatory: artifactType === "frd" && new FormData(event.currentTarget).has("signatory"),
          is_uat_participant: artifactType === "uat_scenarios" && new FormData(event.currentTarget).has("uat_participant"),
        });
      }}
    >
      <select
        aria-label="ERP User for new assignment"
        required
        value={userId}
        onChange={(event) => setUserId(event.target.value)}
        className="w-full rounded-md border border-border-strong bg-paper px-2 py-1.5 text-xs text-ink"
      >
        <option value="">Assign to ERP User…</option>
        {eligible.map((member) => (
          <option key={member.user_id} value={member.user_id}>{member.name || member.email}</option>
        ))}
      </select>
      <select
        aria-label="Artifact to assign"
        value={artifactType}
        onChange={(event) => setArtifactType(event.target.value)}
        className="w-full rounded-md border border-border-strong bg-paper px-2 py-1.5 text-xs text-ink"
      >
        <option value="requirements_questionnaire">Requirements questionnaire</option>
        <option value="frd">Functional requirements document</option>
        <option value="uat_scenarios">UAT scenarios</option>
        <option value="training_materials">Training materials</option>
      </select>
      {artifactType === "frd" && (
        <label className="flex items-center gap-2 text-xs text-ink-muted">
          <input type="checkbox" name="signatory" />
          Can sign off FRD
        </label>
      )}
      {artifactType === "uat_scenarios" && (
        <label className="flex items-center gap-2 text-xs text-ink-muted">
          <input type="checkbox" name="uat_participant" />
          UAT participant
        </label>
      )}
      <button
        type="submit"
        disabled={!userId}
        className="rounded-md border border-border-strong px-2 py-1.5 text-xs text-ink-muted disabled:opacity-50"
      >
        Assign artifact
      </button>
    </form>
  );
}
