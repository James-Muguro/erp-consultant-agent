from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

from src.auth.permissions import OrganizationRole
from src.db.base import SessionLocal
from src.db.models import (
    Organization,
    OrganizationInvitation,
    OrganizationMembership,
)
from tests._auth_helpers import signup_and_authenticate
from tests.conftest import unique_email


def _create_org(client, cleanup_registry, owner_headers):
    owner = client.get("/api/auth/me", headers=owner_headers).json()
    org_id = uuid.uuid4().hex
    with SessionLocal() as db:
        db.add(Organization(
            id=org_id,
            name=f"Administration {org_id[:8]}",
            created_by=owner["id"],
        ))
        db.add(OrganizationMembership(
            id=uuid.uuid4().hex,
            organization_id=org_id,
            user_id=owner["id"],
            role=OrganizationRole.OWNER.value,
        ))
        db.commit()
    cleanup_registry.org_ids.append(org_id)
    return org_id, owner["id"]


def _add_member(cleanup_registry, client, org_id, role="member"):
    email = unique_email("org-admin")
    cleanup_registry.emails.append(email)
    token = signup_and_authenticate(
        client,
        email=email,
        account_type="erp_user",
    )
    headers = {"Authorization": f"Bearer {token}"}
    user_id = client.get("/api/auth/me", headers=headers).json()["id"]
    with SessionLocal() as db:
        db.add(OrganizationMembership(
            id=uuid.uuid4().hex,
            organization_id=org_id,
            user_id=user_id,
            role=role,
        ))
        db.commit()
    return email, user_id, headers


def test_admin_cannot_escalate_or_change_owner(client, auth_headers, cleanup_registry):
    org_id, owner_id = _create_org(client, cleanup_registry, auth_headers)
    _, admin_id, admin_headers = _add_member(
        cleanup_registry, client, org_id, OrganizationRole.ADMIN.value,
    )
    _, member_id, _ = _add_member(cleanup_registry, client, org_id)

    updated = client.patch(
        f"/api/organizations/{org_id}",
        json={"name": "Managed by admin"},
        headers=admin_headers,
    )
    assert updated.status_code == 200, updated.text

    escalation = client.patch(
        f"/api/organizations/{org_id}/members/{member_id}",
        json={"role": "admin"},
        headers=admin_headers,
    )
    assert escalation.status_code == 403

    owner_demotion = client.patch(
        f"/api/organizations/{org_id}/members/{owner_id}",
        json={"role": "member"},
        headers=auth_headers,
    )
    assert owner_demotion.status_code == 403

    owner_removal = client.delete(
        f"/api/organizations/{org_id}/members/{owner_id}",
        headers=auth_headers,
    )
    assert owner_removal.status_code == 403
    with SessionLocal() as db:
        assert db.get(OrganizationMembership, admin_id) is not None
        assert db.query(OrganizationMembership).filter(
            OrganizationMembership.organization_id == org_id,
            OrganizationMembership.user_id == owner_id,
            OrganizationMembership.role == "owner",
        ).count() == 1


def test_invitation_is_email_bound_expiring_and_single_use(
    client, auth_headers, cleanup_registry, mock_email_provider,
):
    org_id, _ = _create_org(client, cleanup_registry, auth_headers)
    invited_email = unique_email("invite")
    response = client.post(
        f"/api/organizations/{org_id}/invitations",
        json={"email": invited_email, "role": "member"},
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    assert len(mock_email_provider) == 1
    token_match = re.search(r"token=([A-Za-z0-9_-]+)", mock_email_provider[0][2])
    assert token_match is not None
    token = token_match.group(1)

    _, _, wrong_user_headers = _add_member(
        cleanup_registry, client, org_id,
    )
    wrong_email = client.post(
        "/api/organizations/invitations/accept",
        json={"token": token},
        headers=wrong_user_headers,
    )
    assert wrong_email.status_code == 403

    invited_token = signup_and_authenticate(
        client,
        email=invited_email,
        account_type="erp_user",
    )
    cleanup_registry.emails.append(invited_email)
    invited_headers = {"Authorization": f"Bearer {invited_token}"}
    accepted = client.post(
        "/api/organizations/invitations/accept",
        json={"token": token},
        headers=invited_headers,
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json() == {"organization_id": org_id, "role": "member"}

    reused = client.post(
        "/api/organizations/invitations/accept",
        json={"token": token},
        headers=invited_headers,
    )
    assert reused.status_code == 400


def test_expired_invitation_cannot_be_accepted(
    client, auth_headers, cleanup_registry, mock_email_provider,
):
    org_id, _ = _create_org(client, cleanup_registry, auth_headers)
    invited_email = unique_email("expired-invite")
    response = client.post(
        f"/api/organizations/{org_id}/invitations",
        json={"email": invited_email, "role": "member"},
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    token = re.search(
        r"token=([A-Za-z0-9_-]+)", mock_email_provider[-1][2],
    ).group(1)
    invited_token = signup_and_authenticate(
        client,
        email=invited_email,
        account_type="erp_user",
    )
    cleanup_registry.emails.append(invited_email)
    with SessionLocal() as db:
        invite = db.query(OrganizationInvitation).filter(
            OrganizationInvitation.organization_id == org_id,
            OrganizationInvitation.email == invited_email,
        ).one()
        invite.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()

    expired = client.post(
        "/api/organizations/invitations/accept",
        json={"token": token},
        headers={"Authorization": f"Bearer {invited_token}"},
    )
    assert expired.status_code == 410
