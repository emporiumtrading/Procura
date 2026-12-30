"""Admin settings may succeed only on confirmed, permitted writes."""
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from backend.routers import admin


@pytest.fixture()
def table():
    with patch.object(admin, "db") as db:
        yield db.client.table.return_value


@pytest.mark.parametrize("rows", [[], [{"key": "one", "enabled": False}], [{"key": "two", "enabled": True}]])
def test_flag_cannot_confirm_mismatched_response(table, rows):
    table.upsert.return_value.execute.return_value.data = rows
    with pytest.raises(HTTPException) as exc:
        admin.update_feature_flag("one", admin.FeatureFlagUpdate(enabled=True), {})
    assert exc.value.status_code == 503


def test_failed_flag_read_and_write_are_not_default_success(table):
    table.select.return_value.execute.side_effect = RuntimeError("private failure")
    table.upsert.return_value.execute.side_effect = RuntimeError("private failure")
    for operation in (lambda: admin.list_feature_flags({}),
                      lambda: admin.update_feature_flag("one", admin.FeatureFlagUpdate(enabled=True), {})):
        with pytest.raises(HTTPException) as exc:
            operation()
        assert exc.value.status_code == 503 and "private" not in exc.value.detail


def test_discovery_rejects_partial_acknowledgment(table):
    table.upsert.return_value.execute.return_value.data = [
        {"key": "discovery_auto_enabled", "value": False}
    ]
    with pytest.raises(HTTPException) as exc:
        admin.update_discovery_config({"settings": {"auto_enabled": False, "min_value": 10}}, {"id": "admin"})
    assert exc.value.status_code == 503
    table.upsert.assert_called_once()
    assert len(table.upsert.call_args.args[0]) == 2


def test_autonomy_cannot_be_enabled_through_legacy_setting(table):
    table.select.return_value.in_.return_value.execute.return_value = SimpleNamespace(
        data=[{"key": "autonomy_enabled", "value": True}])
    assert admin.get_workflow_config({})["autonomy"]["enabled"] is False
    with pytest.raises(HTTPException) as exc:
        admin.update_workflow_config(admin.WorkflowConfigUpdate(autonomy_enabled=True), {})
    assert exc.value.status_code == 409
    table.upsert.assert_not_called()


def test_missing_cache_target_cannot_issue_delete(table):
    with pytest.raises(HTTPException) as exc:
        admin.clear_cache(None, {})
    assert exc.value.status_code == 422
    table.delete.assert_not_called()
