"""add organization settings, membership state, invitations, and audit history

Revision ID: 1a2b3c4d5e6f
Revises: f6b3c1d8e7a4, cb17e65a8d20
Create Date: 2026-12-19 10:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision: str = "1a2b3c4d5e6f"
down_revision: Union[str, Sequence[str], None] = (
    "f6b3c1d8e7a4",
    "cb17e65a8d20",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "organizations",
        sa.Column("project_limit", sa.Integer(), nullable=True),
    )
    op.create_check_constraint(
        "ck_organizations_project_limit",
        "organizations",
        "project_limit IS NULL OR project_limit BETWEEN 1 AND 10000",
    )
    op.add_column(
        "organization_memberships",
        sa.Column(
            "status", sa.String(), nullable=False,
            server_default=sa.text("'active'"),
        ),
    )
    op.add_column(
        "organization_memberships",
        sa.Column("suspended_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "organization_memberships",
        sa.Column("suspended_by_user_id", sa.String(), nullable=True),
    )
    op.create_foreign_key(
        "fk_organization_memberships_suspended_by",
        "organization_memberships", "users",
        ["suspended_by_user_id"], ["id"], ondelete="SET NULL",
    )
    op.create_check_constraint(
        "ck_organization_memberships_status",
        "organization_memberships",
        "status IN ('active', 'suspended')",
    )

    op.create_table(
        "organization_invitations",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("organization_id", sa.String(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("token_hash", sa.String(), nullable=False),
        sa.Column("invited_by_user_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["invited_by_user_id"], ["users.id"], ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
        sa.CheckConstraint(
            "role IN ('admin', 'member')",
            name="ck_organization_invitations_role",
        ),
    )
    op.create_index(
        "ix_organization_invitations_organization_id",
        "organization_invitations", ["organization_id"],
    )
    op.create_index(
        "ix_organization_invitations_email",
        "organization_invitations", ["email"],
    )
    op.create_index(
        "ix_organization_invitations_token_hash",
        "organization_invitations", ["token_hash"],
    )
    op.create_index(
        "ix_organization_invitations_expires_at",
        "organization_invitations", ["expires_at"],
    )
    op.create_index(
        "ix_organization_invitations_org_email",
        "organization_invitations", ["organization_id", "email"],
    )

    op.create_table(
        "organization_audit_events",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("organization_id", sa.String(), nullable=False),
        sa.Column("actor_user_id", sa.String(), nullable=True),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("target_type", sa.String(), nullable=False),
        sa.Column("target_id", sa.String(), nullable=True),
        sa.Column(
            "details",
            sa.JSON().with_variant(JSONB(), "postgresql"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"], ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"], ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_organization_audit_events_organization_id",
        "organization_audit_events", ["organization_id"],
    )
    op.create_index(
        "ix_organization_audit_events_actor_user_id",
        "organization_audit_events", ["actor_user_id"],
    )
    op.create_index(
        "ix_organization_audit_events_created_at",
        "organization_audit_events", ["created_at"],
    )
    op.create_index(
        "ix_org_audit_org_created",
        "organization_audit_events", ["organization_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_organizations_project_limit",
        "organizations",
        type_="check",
    )
    op.drop_index("ix_org_audit_org_created", table_name="organization_audit_events")
    op.drop_index(
        "ix_organization_audit_events_created_at",
        table_name="organization_audit_events",
    )
    op.drop_index(
        "ix_organization_audit_events_actor_user_id",
        table_name="organization_audit_events",
    )
    op.drop_index(
        "ix_organization_audit_events_organization_id",
        table_name="organization_audit_events",
    )
    op.drop_table("organization_audit_events")

    op.drop_index(
        "ix_organization_invitations_org_email",
        table_name="organization_invitations",
    )
    op.drop_index(
        "ix_organization_invitations_expires_at",
        table_name="organization_invitations",
    )
    op.drop_index(
        "ix_organization_invitations_token_hash",
        table_name="organization_invitations",
    )
    op.drop_index(
        "ix_organization_invitations_email",
        table_name="organization_invitations",
    )
    op.drop_index(
        "ix_organization_invitations_organization_id",
        table_name="organization_invitations",
    )
    op.drop_table("organization_invitations")

    op.drop_constraint(
        "ck_organization_memberships_status",
        "organization_memberships",
        type_="check",
    )
    op.drop_constraint(
        "fk_organization_memberships_suspended_by",
        "organization_memberships",
        type_="foreignkey",
    )
    op.drop_column("organization_memberships", "suspended_by_user_id")
    op.drop_column("organization_memberships", "suspended_at")
    op.drop_column("organization_memberships", "status")
    op.drop_column("organizations", "project_limit")
