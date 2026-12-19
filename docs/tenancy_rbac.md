# Tenancy and access model

## Identity and tenant boundaries

- `User` is a global identity. `user_roles` contains global product roles; these roles are not organization-scoped.
- `Organization` is a tenant, not a product role. `organization_memberships` gives a user an `owner`, `admin`, or `member` role in one organization. Suspended memberships are excluded from authorization, project discovery, assignment eligibility, and notifications.
- Organization-routed inbox items are visible only while the recipient has an active membership in that organization. Suspension hides them; removal deletes those routed items so a later re-invitation does not restore stale inbox access.
- There is no separate platform-administrator role. Organization roles grant no product capabilities outside their organization. Product roles grant no organization-administration privileges.
- `SessionRecord.organization_id` owns a project when present; `NULL` means a personal project owned by `SessionRecord.user_id`. Conversation history is part of that session. Generated and uploaded project documents, project artifacts, and artifact grants are scoped by `session_id`. Opportunities, firm knowledge, invitations, and organization audit entries carry `organization_id`. Notifications are addressed to users and are produced from their authorized session/opportunity context.
- Project routes derive tenant ownership from the persisted session, then require active organization membership and (for ERP User artifacts) a matching active grant. Object-storage keys and document queries use the persisted project/opportunity tenant, not a caller-supplied storage scope. The optional organization ID on project creation is only a context selector; the server checks active membership and applies that tenant's project limit before creating the project.
- No durable background-job table/queue exists yet. Any future job must persist the owning organization and resource IDs from the server-validated record and re-check membership before reading or writing tenant data.

## Enforcement

`src/auth/permissions.py` is authoritative for application roles, feature permissions, organization roles, and organization privileges. `require_permission` checks product capabilities; `require_org_privilege` checks an active membership and tenant-scoped privilege; project access helpers enforce the personal-owner / organization-member / per-artifact-grant rules. Resource queries must constrain the owning `organization_id` or `session_id` before returning data. The SPA receives effective feature permissions and per-organization privileges from `/api/auth/me`; it mirrors those values for navigation and controls, but the server rechecks every request.

## Product-role capability matrix

| Product role | Capabilities |
|---|---|
| ERP User | Chat, feedback, profile, project discovery; project artifacts only when an active per-project artifact grant allows them. |
| Functional Consultant | All project reads; create/edit/delete projects; revise requirements and process steps; record solution actuals; write tests/issues; generate documents and upload files; create baselines; submit reviews; run consistency checks and phases; manage project grants; read the consultant inbox. |
| Developer | All project reads; record solution actuals; write tests/issues; generate documents and upload files; execute phases. No project lifecycle, requirement/process revision, review, baseline, consistency, inbox, or grant-management authority. |
| Business Development | Chat, feedback, profile, project/document read and document generation; create/read/edit opportunities, upload TORs, generate tender responses, mark opportunities won, and read case studies. No consultant workspace write capability. |

Product roles are additive: a user with multiple product roles receives the union of their permissions. Organization membership does not silently add an application role.

## Organization-role capability matrix

| Organization role | Organization capabilities |
|---|---|
| Owner | Read the tenant overview and projects; manage members and invitations; assign admin/member roles; suspend, reactivate, or remove non-owners; transfer ownership; edit tenant profile and project limit; inspect all tenant project documents and grants; create, revoke, or reassign artifact grants; read organization activity. |
| Admin | Read the tenant overview and projects; invite members; manage member accounts/roles within the member ceiling; edit tenant profile and project limit; inspect tenant projects, documents, and grants; create, revoke, or reassign artifact grants; read organization activity. Cannot grant admin, manage another admin, or transfer ownership. |
| Member | Read organization and project summaries. Project artifact visibility remains subject to product permissions and explicit ERP User grants. |

Only an owner can grant the admin organization role or transfer ownership. Owner membership cannot be removed, suspended, or demoted through ordinary membership operations; transfer changes the former owner to admin and the selected active member to owner atomically. Invitations are single-use, email-bound, and expire after seven days.

## Tenant settings and audit

Organization name and optional `project_limit` are tenant settings. The limit is checked while holding the organization row lock, so concurrent project creation cannot exceed it. Every organization membership, role, invitation, settings, assignment, generated-document, and uploaded-document change is recorded in the tenant audit stream. Audit rows are tenant-scoped and visible only to owners and admins.

All generated Word documents use `generated_document_filename`; the project slug, document type, UTC timestamp, and random identifier form a filesystem- and URL-safe unique name. The same stored filename is returned by the UI APIs and used for downloads. Existing stored filenames remain valid and are not rewritten.
