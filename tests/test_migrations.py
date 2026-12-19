"""Non-destructive checks for the PostgreSQL Alembic migration graph."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url


REPO_ROOT = Path(__file__).resolve().parents[1]
EXPECTED_HEAD = "1a2b3c4d5e6f"
EXPECTED_TABLES = {
    "users", "sessions", "organizations", "organization_memberships",
    "user_roles", "generated_documents", "project_documents",
    "organization_invitations", "organization_audit_events",
    "requirement_items", "process_steps", "solution_decisions",
    "test_case_records", "training_step_records", "project_issues",
    "review_actions", "trace_links", "attention_items",
    "erp_user_requests", "opportunities", "opportunity_requirements",
    "opportunity_documents", "opportunity_generated_documents",
    "firm_knowledge_entries", "session_user_artifact_grants",
    "session_stakeholder_submissions",
}


@pytest.fixture(scope="module")
def test_database_url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    try:
        parsed = make_url(url)
    except Exception as exc:
        pytest.fail("Tests require the local PostgreSQL DATABASE_URL.")
        raise AssertionError from exc
    if (
        parsed.drivername.split("+", 1)[0] != "postgresql"
        or parsed.host != "localhost"
        or parsed.port != 5433
    ):
        pytest.fail("Refusing to run migration checks outside localhost:5433.")
    return url


def _alembic(args: list[str], database_url: str):
    env = os.environ.copy()
    env["DATABASE_URL"] = database_url
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


class TestMigrations:
    def test_migration_graph_has_one_head(self, test_database_url):
        result = _alembic(["heads"], test_database_url)
        assert result.returncode == 0, result.stderr
        heads = [
            line for line in result.stdout.splitlines()
            if "(head)" in line
        ]
        assert len(heads) == 1, result.stdout
        assert EXPECTED_HEAD in heads[0]

    def test_upgrade_head_is_idempotent_and_preserves_schema(self, test_database_url):
        result = _alembic(["upgrade", "head"], test_database_url)
        assert result.returncode == 0, (
            f"alembic upgrade head failed:\nSTDOUT:\n{result.stdout}\n"
            f"STDERR:\n{result.stderr}"
        )

        engine = create_engine(test_database_url)
        try:
            inspector = inspect(engine)
            present = set(inspector.get_table_names())
            missing = EXPECTED_TABLES - present
            assert not missing, f"missing tables after upgrade: {sorted(missing)}"
            with engine.connect() as connection:
                versions = connection.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalars().all()
            assert versions == [EXPECTED_HEAD]
        finally:
            engine.dispose()
