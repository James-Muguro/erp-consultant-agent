from unittest.mock import Mock

import pytest

from src.auth import dependencies


def test_get_db_rolls_back_and_closes_after_agent_exception(monkeypatch):
    session = Mock()
    monkeypatch.setattr(dependencies, "SessionLocal", Mock(return_value=session))
    db_generator = dependencies.get_db()

    assert next(db_generator) is session

    with pytest.raises(RuntimeError, match="agent failed"):
        db_generator.throw(RuntimeError("agent failed"))

    session.rollback.assert_called_once_with()
    session.close.assert_called_once_with()
