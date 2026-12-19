"""Write tenant-scoped audit events inside the caller's transaction."""
from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy.orm import Session

from src.db.models import OrganizationAuditEvent, SessionRecord


def record_organization_audit(
    db: Session,
    *,
    organization_id: str,
    actor_user_id: Optional[str],
    action: str,
    target_type: str,
    target_id: Optional[str],
    details: Optional[dict[str, Any]] = None,
) -> None:
    db.add(OrganizationAuditEvent(
        id=uuid.uuid4().hex,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        details=details,
    ))


def record_project_document_action(
    db: Session,
    *,
    session_id: str,
    actor_user_id: Optional[str],
    action: str,
    document_id: str,
    filename: str,
) -> None:
    project = db.get(SessionRecord, session_id)
    if project is None or project.organization_id is None:
        return
    record_organization_audit(
        db,
        organization_id=project.organization_id,
        actor_user_id=actor_user_id,
        action=action,
        target_type="project_document",
        target_id=document_id,
        details={"session_id": session_id, "filename": filename},
    )
