"""Organization administration and tenant-scoped oversight endpoints."""
from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.auth.dependencies import get_current_user, get_db
from src.auth.guards import require_org_privilege
from src.auth.permissions import OrganizationPrivilege, OrganizationRole
from src.auth.organization_audit import record_organization_audit
from src.auth.rate_limiting import limiter
from src.auth.rbac import (
    get_membership,
    get_membership_record,
    get_membership_role,
    get_user_roles,
)
from src.auth.project_access import ArtifactType, create_grant, revoke_grant
from src.config.settings import settings
from src.db.models import (
    AttentionItem,
    GeneratedDocument,
    Organization,
    OrganizationAuditEvent,
    OrganizationInvitation,
    OrganizationMembership,
    ProjectDocument,
    SessionRecord,
    SessionUserArtifactGrant,
    User,
)
from src.email import EmailError, send_email
from src.storage import object_storage
from src.storage.object_storage import ObjectStorageError, ObjectStorageNotConfigured


router = APIRouter(prefix="/api/organizations", tags=["organizations"])

ORG_MUTATION_RATE_LIMIT = (
    "10000/minute" if "pytest" in __import__("sys").modules else "20/minute"
)
INVITATION_RATE_LIMIT = (
    "10000/minute" if "pytest" in __import__("sys").modules else "5/minute"
)
INVITATION_TTL = timedelta(days=7)
_ARTIFACT_TYPES = {artifact.value for artifact in ArtifactType}


class OrganizationUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    project_limit: Optional[int] = Field(default=None, ge=1, le=10000)

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def require_a_change(self):
        if not self.model_fields_set:
            raise ValueError("At least one organization setting must be supplied.")
        return self


class InvitationCreate(BaseModel):
    email: EmailStr
    role: Literal["admin", "member"] = "member"

    @field_validator("email", mode="after")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.lower()


class MembershipUpdate(BaseModel):
    role: Optional[Literal["admin", "member"]] = None
    status: Optional[Literal["active", "suspended"]] = None

    @model_validator(mode="after")
    def require_a_change(self):
        if self.role is None and self.status is None:
            raise ValueError("Role or status is required.")
        return self


class OwnerTransfer(BaseModel):
    user_id: str = Field(min_length=1, max_length=200)


class WorkReassignment(BaseModel):
    from_user_id: str = Field(min_length=1, max_length=200)
    to_user_id: str = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def different_users(self):
        if self.from_user_id == self.to_user_id:
            raise ValueError("Work must be reassigned to a different member.")
        return self


class OrganizationGrantCreate(BaseModel):
    user_id: str = Field(min_length=1, max_length=200)
    artifact_type: str = Field(min_length=1, max_length=64)
    is_signatory: bool = False
    is_uat_participant: bool = False


class InvitationAcceptance(BaseModel):
    token: str = Field(min_length=1, max_length=256)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _token_hash(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _require_active_org(org_id: str, user: User, db: Session) -> tuple[Organization, OrganizationMembership]:
    membership = get_membership(db, user.id, org_id)
    organization = db.get(Organization, org_id)
    if membership is None or organization is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    return organization, membership


def _lock_organization_actor(
    db: Session, org_id: str, actor_user_id: str,
) -> tuple[Organization, OrganizationMembership]:
    organization = (
        db.query(Organization)
        .filter(Organization.id == org_id)
        .with_for_update()
        .first()
    )
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    actor = (
        db.query(OrganizationMembership)
        .filter(
            OrganizationMembership.organization_id == org_id,
            OrganizationMembership.user_id == actor_user_id,
            OrganizationMembership.status == "active",
        )
        .populate_existing()
        .with_for_update()
        .first()
    )
    if actor is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    return organization, actor


def _member_payload(db: Session, membership: OrganizationMembership) -> dict:
    user = db.get(User, membership.user_id)
    return {
        "user_id": membership.user_id,
        "email": user.email if user else "",
        "name": user.name if user else None,
        "role": membership.role,
        "status": membership.status,
        "joined_at": membership.created_at.isoformat() if membership.created_at else None,
        "application_roles": [role.value for role in get_user_roles(db, membership.user_id)],
    }


def _can_manage_target(actor: OrganizationMembership, target: OrganizationMembership) -> bool:
    actor_role = get_membership_role(actor)
    target_role = get_membership_role(target)
    if actor_role is OrganizationRole.OWNER:
        return target_role is not OrganizationRole.OWNER
    return (
        actor_role is OrganizationRole.ADMIN
        and target_role is OrganizationRole.MEMBER
    )


@router.get("/{org_id}")
def organization_details(
    org_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    organization, membership = _require_active_org(org_id, current_user, db)
    return {
        "id": organization.id,
        "name": organization.name,
        "role": membership.role,
        "project_limit": organization.project_limit,
        "created_at": organization.created_at.isoformat(),
    }


@router.patch("/{org_id}")
@limiter.limit(ORG_MUTATION_RATE_LIMIT)
def update_organization(
    request: Request,
    org_id: str,
    body: OrganizationUpdate,
    membership: OrganizationMembership = Depends(
        require_org_privilege(OrganizationPrivilege.SETTINGS_EDIT)
    ),
    db: Session = Depends(get_db),
):
    organization = db.get(Organization, org_id)
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    changes = body.model_dump(exclude_unset=True)
    if "name" in changes and not changes["name"]:
        raise HTTPException(status_code=422, detail="Organization name cannot be empty.")
    before = {
        key: getattr(organization, key)
        for key in changes
    }
    for key, value in changes.items():
        setattr(organization, key, value)
    record_organization_audit(
        db, organization_id=org_id, actor_user_id=membership.user_id,
        action="organization.settings_updated", target_type="organization",
        target_id=org_id, details={"before": before, "after": changes},
    )
    db.commit()
    return {
        "id": organization.id,
        "name": organization.name,
        "role": membership.role,
        "project_limit": organization.project_limit,
        "created_at": organization.created_at.isoformat(),
    }


@router.get("/{org_id}/members")
def list_members(
    org_id: str,
    search: str = Query(default="", max_length=200),
    membership: OrganizationMembership = Depends(
        require_org_privilege(OrganizationPrivilege.MEMBER_MANAGE)
    ),
    db: Session = Depends(get_db),
):
    query = (
        db.query(OrganizationMembership)
        .join(User, User.id == OrganizationMembership.user_id)
        .filter(OrganizationMembership.organization_id == org_id)
    )
    if search.strip():
        term = f"%{search.strip().replace('%', r'\%').replace('_', r'\_')}%"
        query = query.filter(
            (User.email.ilike(term)) | (User.name.ilike(term))
        )
    rows = query.order_by(User.email.asc()).all()
    return {"members": [_member_payload(db, row) for row in rows]}


@router.patch("/{org_id}/members/{user_id}")
@limiter.limit(ORG_MUTATION_RATE_LIMIT)
def update_member(
    request: Request,
    org_id: str,
    user_id: str,
    body: MembershipUpdate,
    actor: OrganizationMembership = Depends(
        require_org_privilege(OrganizationPrivilege.MEMBER_MANAGE)
    ),
    db: Session = Depends(get_db),
):
    _, actor = _lock_organization_actor(db, org_id, actor.user_id)
    target = get_membership_record(db, user_id, org_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Member not found")
    if not _can_manage_target(actor, target):
        raise HTTPException(status_code=403, detail="You cannot manage this member.")

    changes = body.model_dump(exclude_unset=True)
    if "role" in changes and changes["role"] is not None:
        if (
            changes["role"] == OrganizationRole.ADMIN.value
            and get_membership_role(actor) is not OrganizationRole.OWNER
        ):
            raise HTTPException(status_code=403, detail="Only the owner can grant admin access.")
        target.role = changes["role"]
    if "status" in changes and changes["status"] is not None:
        if target.role == OrganizationRole.OWNER.value:
            raise HTTPException(status_code=409, detail="Transfer ownership before changing the owner.")
        target.status = changes["status"]
        target.suspended_at = _now() if changes["status"] == "suspended" else None
        target.suspended_by_user_id = actor.user_id if changes["status"] == "suspended" else None
    record_organization_audit(
        db, organization_id=org_id, actor_user_id=actor.user_id,
        action="organization.member_updated", target_type="membership",
        target_id=target.id,
        details={"user_id": user_id, "changes": changes},
    )
    db.commit()
    return _member_payload(db, target)


@router.delete("/{org_id}/members/{user_id}")
@limiter.limit(ORG_MUTATION_RATE_LIMIT)
def remove_member(
    request: Request,
    org_id: str,
    user_id: str,
    actor: OrganizationMembership = Depends(
        require_org_privilege(OrganizationPrivilege.MEMBER_MANAGE)
    ),
    db: Session = Depends(get_db),
):
    organization, actor = _lock_organization_actor(db, org_id, actor.user_id)
    target = get_membership_record(db, user_id, org_id)
    if organization is None or target is None:
        raise HTTPException(status_code=404, detail="Member not found")
    if not _can_manage_target(actor, target):
        raise HTTPException(status_code=403, detail="You cannot remove this member.")
    if target.role == OrganizationRole.OWNER.value:
        owners = (
            db.query(OrganizationMembership)
            .filter(
                OrganizationMembership.organization_id == org_id,
                OrganizationMembership.role == OrganizationRole.OWNER.value,
                OrganizationMembership.status == "active",
            )
            .count()
        )
        if owners <= 1:
            raise HTTPException(status_code=409, detail="The last owner cannot be removed.")
    project_ids = [
        row[0] for row in db.query(SessionRecord.session_id).filter(
            SessionRecord.organization_id == org_id,
        ).all()
    ]
    active_grants = (
        db.query(SessionUserArtifactGrant)
        .filter(
            SessionUserArtifactGrant.session_id.in_(project_ids),
            SessionUserArtifactGrant.user_id == user_id,
            SessionUserArtifactGrant.revoked_at.is_(None),
        )
        .all()
    ) if project_ids else []
    for grant in active_grants:
        revoke_grant(
            db,
            session_id=grant.session_id,
            grantee_user_id=user_id,
            artifact_type=grant.artifact_type,
            revoked_by_user_id=actor.user_id,
        )
        record_organization_audit(
            db,
            organization_id=org_id,
            actor_user_id=actor.user_id,
            action="organization.assignment_revoked",
            target_type="artifact_grant",
            target_id=grant.id,
            details={
                "session_id": grant.session_id,
                "user_id": user_id,
                "artifact_type": grant.artifact_type,
                "reason": "membership_removed",
            },
        )
    removed_notifications = (
        db.query(AttentionItem)
        .filter(
            AttentionItem.organization_id == org_id,
            AttentionItem.recipient_user_id == user_id,
        )
        .delete(synchronize_session=False)
    )
    db.delete(target)
    record_organization_audit(
        db, organization_id=org_id, actor_user_id=actor.user_id,
        action="organization.member_removed", target_type="membership",
        target_id=target.id,
        details={
            "user_id": user_id,
            "revoked_grant_count": len(active_grants),
            "removed_notification_count": removed_notifications,
        },
    )
    db.commit()
    return {"removed": True}


@router.post("/{org_id}/transfer-ownership")
@limiter.limit(ORG_MUTATION_RATE_LIMIT)
def transfer_ownership(
    request: Request,
    org_id: str,
    body: OwnerTransfer,
    actor: OrganizationMembership = Depends(
        require_org_privilege(OrganizationPrivilege.SETTINGS_EDIT)
    ),
    db: Session = Depends(get_db),
):
    organization, actor = _lock_organization_actor(db, org_id, actor.user_id)
    if get_membership_role(actor) is not OrganizationRole.OWNER:
        raise HTTPException(status_code=403, detail="Only the owner can transfer ownership.")
    target = get_membership_record(db, body.user_id, org_id)
    if organization is None or target is None or target.status != "active":
        raise HTTPException(status_code=404, detail="Active organization member not found.")
    if target.id == actor.id:
        raise HTTPException(status_code=422, detail="You are already the owner.")
    former_role = actor.role
    actor.role = OrganizationRole.ADMIN.value
    target.role = OrganizationRole.OWNER.value
    record_organization_audit(
        db, organization_id=org_id, actor_user_id=actor.user_id,
        action="organization.ownership_transferred", target_type="membership",
        target_id=target.id,
        details={
            "from_user_id": actor.user_id,
            "to_user_id": target.user_id,
            "former_role": former_role,
        },
    )
    db.commit()
    return {"owner_user_id": target.user_id}


@router.get("/{org_id}/invitations")
def list_invitations(
    org_id: str,
    membership: OrganizationMembership = Depends(
        require_org_privilege(OrganizationPrivilege.MEMBER_MANAGE)
    ),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(OrganizationInvitation)
        .filter(
            OrganizationInvitation.organization_id == org_id,
            OrganizationInvitation.accepted_at.is_(None),
            OrganizationInvitation.revoked_at.is_(None),
            OrganizationInvitation.expires_at > _now(),
        )
        .order_by(OrganizationInvitation.created_at.desc())
        .all()
    )
    return {"invitations": [
        {
            "id": row.id,
            "email": row.email,
            "role": row.role,
            "created_at": row.created_at.isoformat(),
            "expires_at": row.expires_at.isoformat(),
        }
        for row in rows
    ]}


@router.post("/{org_id}/invitations", status_code=status.HTTP_201_CREATED)
@limiter.limit(INVITATION_RATE_LIMIT)
def create_invitation(
    request: Request,
    org_id: str,
    body: InvitationCreate,
    actor: OrganizationMembership = Depends(
        require_org_privilege(OrganizationPrivilege.MEMBER_MANAGE)
    ),
    db: Session = Depends(get_db),
):
    organization, actor = _lock_organization_actor(db, org_id, actor.user_id)
    actor_role = get_membership_role(actor)
    if body.role == OrganizationRole.ADMIN.value and actor_role is not OrganizationRole.OWNER:
        raise HTTPException(status_code=403, detail="Admins may invite members only.")
    existing_user = db.query(User).filter(User.email == str(body.email)).first()
    if existing_user and get_membership_record(db, existing_user.id, org_id):
        raise HTTPException(status_code=409, detail="This user is already an organization member.")
    pending = (
        db.query(OrganizationInvitation)
        .filter(
            OrganizationInvitation.organization_id == org_id,
            OrganizationInvitation.email == str(body.email),
            OrganizationInvitation.accepted_at.is_(None),
            OrganizationInvitation.revoked_at.is_(None),
            OrganizationInvitation.expires_at > _now(),
        )
        .first()
    )
    if pending:
        raise HTTPException(status_code=409, detail="An invitation is already pending for this email.")

    raw_token = secrets.token_urlsafe(32)
    invitation = OrganizationInvitation(
        id=uuid.uuid4().hex,
        organization_id=org_id,
        email=str(body.email),
        role=body.role,
        token_hash=_token_hash(raw_token),
        invited_by_user_id=actor.user_id,
        expires_at=_now() + INVITATION_TTL,
    )
    db.add(invitation)
    record_organization_audit(
        db, organization_id=org_id, actor_user_id=actor.user_id,
        action="organization.invitation_created", target_type="invitation",
        target_id=invitation.id, details={"email": str(body.email), "role": body.role},
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="An invitation could not be created.")

    accept_url = (
        f"{settings.resolved_frontend_base_url.rstrip('/')}/accept-invitation"
        f"?token={raw_token}"
    )
    try:
        send_email(
            str(body.email),
            f"Invitation to join {organization.name}",
            (
                f"You have been invited to join {organization.name} as a {body.role}.\n\n"
                f"Sign in or create an account with this email address, then accept the "
                f"invitation here: {accept_url}\n\n"
                f"This invitation expires in 7 days."
            ),
        )
    except EmailError:
        raise HTTPException(
            status_code=503,
            detail="The invitation was saved, but email delivery failed. Revoke it and invite again.",
        )
    return {
        "id": invitation.id,
        "email": invitation.email,
        "role": invitation.role,
        "expires_at": invitation.expires_at.isoformat(),
    }


@router.delete("/{org_id}/invitations/{invitation_id}")
@limiter.limit(ORG_MUTATION_RATE_LIMIT)
def revoke_invitation(
    request: Request,
    org_id: str,
    invitation_id: str,
    actor: OrganizationMembership = Depends(
        require_org_privilege(OrganizationPrivilege.MEMBER_MANAGE)
    ),
    db: Session = Depends(get_db),
):
    invitation = (
        db.query(OrganizationInvitation)
        .filter(
            OrganizationInvitation.id == invitation_id,
            OrganizationInvitation.organization_id == org_id,
            OrganizationInvitation.accepted_at.is_(None),
            OrganizationInvitation.revoked_at.is_(None),
        )
        .first()
    )
    if invitation is None:
        raise HTTPException(status_code=404, detail="Invitation not found")
    invitation.revoked_at = _now()
    record_organization_audit(
        db, organization_id=org_id, actor_user_id=actor.user_id,
        action="organization.invitation_revoked", target_type="invitation",
        target_id=invitation.id, details={"email": invitation.email},
    )
    db.commit()
    return {"revoked": True}


@router.post("/invitations/accept")
@limiter.limit(ORG_MUTATION_RATE_LIMIT)
def accept_invitation(
    request: Request,
    body: InvitationAcceptance,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    invitation = (
        db.query(OrganizationInvitation)
        .filter(OrganizationInvitation.token_hash == _token_hash(body.token))
        .with_for_update()
        .first()
    )
    if (
        invitation is None
        or invitation.accepted_at is not None
        or invitation.revoked_at is not None
    ):
        raise HTTPException(status_code=400, detail="Invitation is invalid or has already been used.")
    if _as_utc(invitation.expires_at) <= _now():
        raise HTTPException(status_code=410, detail="Invitation has expired.")
    if current_user.email.lower() != invitation.email.lower():
        raise HTTPException(status_code=403, detail="Sign in with the invited email address.")
    existing = get_membership_record(db, current_user.id, invitation.organization_id)
    if existing:
        raise HTTPException(status_code=409, detail="You already have a membership in this organization.")

    membership = OrganizationMembership(
        id=uuid.uuid4().hex,
        organization_id=invitation.organization_id,
        user_id=current_user.id,
        role=invitation.role,
        status="active",
    )
    db.add(membership)
    invitation.accepted_at = _now()
    record_organization_audit(
        db, organization_id=invitation.organization_id, actor_user_id=current_user.id,
        action="organization.invitation_accepted", target_type="membership",
        target_id=membership.id,
        details={"invitation_id": invitation.id, "role": invitation.role},
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Invitation has already been accepted.")
    return {
        "organization_id": membership.organization_id,
        "role": membership.role,
    }


@router.get("/{org_id}/projects")
def list_organization_projects(
    org_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _, caller_membership = _require_active_org(org_id, current_user, db)
    is_admin = get_membership_role(caller_membership) in {
        OrganizationRole.OWNER,
        OrganizationRole.ADMIN,
    }
    projects = (
        db.query(SessionRecord)
        .filter(SessionRecord.organization_id == org_id)
        .order_by(SessionRecord.updated_at.desc())
        .all()
    )
    project_ids = [project.session_id for project in projects]
    if not project_ids:
        return {"projects": []}

    upload_rows = (
        db.query(ProjectDocument.session_id, ProjectDocument.id, ProjectDocument.filename)
        .filter(ProjectDocument.session_id.in_(project_ids))
        .order_by(ProjectDocument.uploaded_at.desc())
        .all() if is_admin else []
    )
    generated_rows = (
        db.query(
            GeneratedDocument.session_id,
            GeneratedDocument.id,
            GeneratedDocument.filename,
            GeneratedDocument.label,
        )
        .filter(
            GeneratedDocument.session_id.in_(project_ids),
        )
        .order_by(GeneratedDocument.created_at.desc())
        .all() if is_admin else []
    )
    grants = (
        db.query(SessionUserArtifactGrant, User.email, User.name)
        .join(User, User.id == SessionUserArtifactGrant.user_id)
        .filter(
            SessionUserArtifactGrant.session_id.in_(project_ids),
            SessionUserArtifactGrant.revoked_at.is_(None),
        )
        .all() if is_admin else []
    )
    uploads_by_project: dict[str, list[dict]] = {}
    generated_by_project: dict[str, list[dict]] = {}
    grants_by_project: dict[str, list[dict]] = {}
    for session_id, document_id, filename in upload_rows:
        uploads_by_project.setdefault(session_id, []).append({
            "id": document_id, "filename": filename, "kind": "uploaded",
        })
    for session_id, document_id, filename, label in generated_rows:
        generated_by_project.setdefault(session_id, []).append({
            "id": document_id, "filename": filename, "label": label,
            "kind": "generated",
        })
    for grant, email, name in grants:
        grants_by_project.setdefault(grant.session_id, []).append({
            "user_id": grant.user_id,
            "email": email,
            "name": name,
            "artifact_type": grant.artifact_type,
            "is_signatory": grant.is_signatory,
            "is_uat_participant": grant.is_uat_participant,
        })
    return {"projects": [
        {
            "session_id": project.session_id,
            "project_name": project.project_name,
            "module": project.module,
            "erp_system": project.erp_system,
            "current_phase": project.current_phase,
            "updated_at": project.updated_at.isoformat(),
            "uploaded_documents": uploads_by_project.get(project.session_id, []),
            "generated_documents": generated_by_project.get(project.session_id, []),
            "assignments": grants_by_project.get(project.session_id, []),
        }
        for project in projects
    ]}


@router.get(
    "/{org_id}/projects/{session_id}/generated-documents/{document_id}/download"
)
def download_organization_generated_document(
    org_id: str,
    session_id: str,
    document_id: str,
    membership: OrganizationMembership = Depends(
        require_org_privilege(OrganizationPrivilege.PROJECTS_MANAGE)
    ),
    db: Session = Depends(get_db),
):
    document = (
        db.query(GeneratedDocument)
        .join(SessionRecord, SessionRecord.session_id == GeneratedDocument.session_id)
        .filter(
            GeneratedDocument.id == document_id,
            GeneratedDocument.session_id == session_id,
            SessionRecord.organization_id == org_id,
        )
        .first()
    )
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    record_organization_audit(
        db,
        organization_id=org_id,
        actor_user_id=membership.user_id,
        action="document.downloaded",
        target_type="generated_document",
        target_id=document.id,
        details={"session_id": session_id, "filename": document.filename},
    )
    db.commit()
    safe_filename = document.filename.replace('"', "")
    return Response(
        content=document.content,
        media_type=document.content_type,
        headers={"Content-Disposition": f'attachment; filename="{safe_filename}"'},
    )


@router.get(
    "/{org_id}/projects/{session_id}/uploaded-documents/{document_id}/download"
)
def download_organization_uploaded_document(
    org_id: str,
    session_id: str,
    document_id: str,
    membership: OrganizationMembership = Depends(
        require_org_privilege(OrganizationPrivilege.PROJECTS_MANAGE)
    ),
    db: Session = Depends(get_db),
):
    document = (
        db.query(ProjectDocument)
        .join(SessionRecord, SessionRecord.session_id == ProjectDocument.session_id)
        .filter(
            ProjectDocument.id == document_id,
            ProjectDocument.session_id == session_id,
            SessionRecord.organization_id == org_id,
        )
        .first()
    )
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    try:
        content = object_storage.download_bytes(document.storage_key)
    except ObjectStorageNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except ObjectStorageError as exc:
        raise HTTPException(status_code=502, detail="Could not retrieve the document.") from exc
    record_organization_audit(
        db,
        organization_id=org_id,
        actor_user_id=membership.user_id,
        action="document.downloaded",
        target_type="uploaded_document",
        target_id=document.id,
        details={"session_id": session_id, "filename": document.filename},
    )
    db.commit()
    safe_filename = document.filename.replace('"', "")
    return Response(
        content=content,
        media_type=document.content_type,
        headers={"Content-Disposition": f'attachment; filename="{safe_filename}"'},
    )


@router.post("/{org_id}/reassign-work")
@limiter.limit(ORG_MUTATION_RATE_LIMIT)
def reassign_work(
    request: Request,
    org_id: str,
    body: WorkReassignment,
    actor: OrganizationMembership = Depends(
        require_org_privilege(OrganizationPrivilege.PROJECTS_MANAGE)
    ),
    db: Session = Depends(get_db),
):
    source = get_membership_record(db, body.from_user_id, org_id)
    target = get_membership(db, body.to_user_id, org_id)
    if source is None or target is None:
        raise HTTPException(status_code=404, detail="Both users must be organization members.")
    target_roles = {role.value for role in get_user_roles(db, body.to_user_id)}
    if "erp_user" not in target_roles:
        raise HTTPException(status_code=422, detail="Work can only be reassigned to an ERP User.")
    project_ids = [
        row[0] for row in db.query(SessionRecord.session_id).filter(
            SessionRecord.organization_id == org_id,
        ).all()
    ]
    grants = (
        db.query(SessionUserArtifactGrant)
        .filter(
            SessionUserArtifactGrant.session_id.in_(project_ids),
            SessionUserArtifactGrant.user_id == body.from_user_id,
            SessionUserArtifactGrant.revoked_at.is_(None),
        )
        .all()
    ) if project_ids else []
    moved = 0
    for grant in grants:
        artifact_type = grant.artifact_type
        if artifact_type not in _ARTIFACT_TYPES:
            continue
        try:
            create_grant(
                db,
                session_id=grant.session_id,
                grantee_user_id=body.to_user_id,
                artifact_type=artifact_type,
                granted_by_user_id=actor.user_id,
                is_signatory=grant.is_signatory,
                is_uat_participant=grant.is_uat_participant,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        revoke_grant(
            db,
            session_id=grant.session_id,
            grantee_user_id=body.from_user_id,
            artifact_type=artifact_type,
            revoked_by_user_id=actor.user_id,
        )
        moved += 1
    record_organization_audit(
        db, organization_id=org_id, actor_user_id=actor.user_id,
        action="organization.work_reassigned", target_type="member",
        target_id=body.from_user_id,
        details={"from_user_id": body.from_user_id, "to_user_id": body.to_user_id, "grant_count": moved},
    )
    db.commit()
    return {"reassigned_grants": moved}


@router.post("/{org_id}/projects/{session_id}/grants")
@limiter.limit(ORG_MUTATION_RATE_LIMIT)
def create_organization_project_grant(
    request: Request,
    org_id: str,
    session_id: str,
    body: OrganizationGrantCreate,
    actor: OrganizationMembership = Depends(
        require_org_privilege(OrganizationPrivilege.PROJECTS_MANAGE)
    ),
    db: Session = Depends(get_db),
):
    project = db.query(SessionRecord).filter(
        SessionRecord.session_id == session_id,
        SessionRecord.organization_id == org_id,
    ).first()
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    target_membership = get_membership(db, body.user_id, org_id)
    target_roles = {role.value for role in get_user_roles(db, body.user_id)}
    if target_membership is None or "erp_user" not in target_roles:
        raise HTTPException(status_code=422, detail="Target must be an active organization ERP User.")
    try:
        artifact = ArtifactType(body.artifact_type)
    except ValueError:
        raise HTTPException(status_code=422, detail="Unknown artifact type.")
    try:
        grant = create_grant(
            db,
            session_id=session_id,
            grantee_user_id=body.user_id,
            artifact_type=artifact,
            granted_by_user_id=actor.user_id,
            is_signatory=body.is_signatory,
            is_uat_participant=body.is_uat_participant,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    record_organization_audit(
        db,
        organization_id=org_id,
        actor_user_id=actor.user_id,
        action="organization.assignment_created",
        target_type="artifact_grant",
        target_id=grant.id,
        details={
            "session_id": session_id,
            "user_id": body.user_id,
            "artifact_type": artifact.value,
        },
    )
    db.commit()
    return {
        "id": grant.id,
        "session_id": session_id,
        "user_id": grant.user_id,
        "artifact_type": grant.artifact_type,
        "is_signatory": grant.is_signatory,
        "is_uat_participant": grant.is_uat_participant,
    }


@router.delete("/{org_id}/projects/{session_id}/grants/{user_id}/{artifact_type}")
@limiter.limit(ORG_MUTATION_RATE_LIMIT)
def revoke_organization_project_grant(
    request: Request,
    org_id: str,
    session_id: str,
    user_id: str,
    artifact_type: str,
    actor: OrganizationMembership = Depends(
        require_org_privilege(OrganizationPrivilege.PROJECTS_MANAGE)
    ),
    db: Session = Depends(get_db),
):
    project = db.query(SessionRecord).filter(
        SessionRecord.session_id == session_id,
        SessionRecord.organization_id == org_id,
    ).first()
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        artifact = ArtifactType(artifact_type)
    except ValueError:
        raise HTTPException(status_code=422, detail="Unknown artifact type.")
    grant = (
        db.query(SessionUserArtifactGrant)
        .filter(
            SessionUserArtifactGrant.session_id == session_id,
            SessionUserArtifactGrant.user_id == user_id,
            SessionUserArtifactGrant.artifact_type == artifact.value,
            SessionUserArtifactGrant.revoked_at.is_(None),
        )
        .first()
    )
    if grant is None:
        raise HTTPException(status_code=404, detail="Active assignment not found.")
    revoked = revoke_grant(
        db,
        session_id=session_id,
        grantee_user_id=user_id,
        artifact_type=artifact,
        revoked_by_user_id=actor.user_id,
    )
    record_organization_audit(
        db,
        organization_id=org_id,
        actor_user_id=actor.user_id,
        action="organization.assignment_revoked",
        target_type="artifact_grant",
        target_id=grant.id,
        details={
            "session_id": session_id,
            "user_id": user_id,
            "artifact_type": artifact.value,
        },
    )
    db.commit()
    return {"revoked": revoked}


@router.get("/{org_id}/audit")
def organization_audit(
    org_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    before: Optional[str] = Query(default=None, max_length=64),
    membership: OrganizationMembership = Depends(
        require_org_privilege(OrganizationPrivilege.AUDIT_READ)
    ),
    db: Session = Depends(get_db),
):
    query = db.query(OrganizationAuditEvent).filter(
        OrganizationAuditEvent.organization_id == org_id
    )
    if before:
        try:
            cursor = datetime.fromisoformat(before.replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid audit cursor.")
        query = query.filter(OrganizationAuditEvent.created_at < cursor)
    rows = (
        query.order_by(OrganizationAuditEvent.created_at.desc())
        .limit(limit)
        .all()
    )
    actor_ids = {row.actor_user_id for row in rows if row.actor_user_id}
    actors = {
        user.id: user.email
        for user in db.query(User).filter(User.id.in_(actor_ids)).all()
    } if actor_ids else {}
    return {"events": [
        {
            "id": row.id,
            "actor_user_id": row.actor_user_id,
            "actor_email": actors.get(row.actor_user_id or ""),
            "action": row.action,
            "target_type": row.target_type,
            "target_id": row.target_id,
            "details": row.details,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]}
