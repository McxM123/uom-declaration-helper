import pytest
from datetime import datetime, timedelta
from unittest.mock import MagicMock

from src.apply_service import ApplyService
from src.config_manager import ConfigManager


@pytest.fixture
def mock_client():
    return MagicMock()


@pytest.fixture
def service(mock_client):
    cfg = MagicMock()
    cfg.apply_template = {}
    return ApplyService(mock_client, cfg)


def test_validate_date_ok(service: ApplyService):
    d = (datetime.now().date() + timedelta(days=3)).strftime("%Y-%m-%d")
    ok, msg = service.validate_date(d)
    assert ok
    assert msg == ""


def test_validate_date_too_early(service: ApplyService):
    d = datetime.now().date().strftime("%Y-%m-%d")
    ok, msg = service.validate_date(d)
    assert not ok
    assert "3–7" in msg


def test_validate_date_too_late(service: ApplyService):
    d = (datetime.now().date() + timedelta(days=8)).strftime("%Y-%m-%d")
    ok, msg = service.validate_date(d)
    assert not ok
    assert "3–7" in msg


def test_check_conflict_found(service: ApplyService, mock_client):
    mock_client.query_applies.return_value = {"rows": [{"planBeg": "2025-07-15 08:00:00", "planId": 123}]}
    conflict, msg = service.check_conflict("2025-07-15")
    assert conflict
    assert "123" in msg


def test_check_conflict_none(service: ApplyService, mock_client):
    mock_client.query_applies.return_value = {"rows": [{"planBeg": "2025-07-16 08:00:00", "planId": 123}]}
    conflict, msg = service.check_conflict("2025-07-15")
    assert not conflict
    assert msg is None


def test_build_apply_body(service: ApplyService):
    ui = {"nickname": "Test", "telephone": "13800138000", "email": "a@b.com", "certType": "0", "certNum": "123", "userType": "1", "userId": "u1"}
    body = service.build_apply_body(ui, "2025-07-15", "08:00", "20:00")
    assert body["planBeg"] == "2025-07-15 08:00:00"
    assert body["planEnd"] == "2025-07-15 20:00:00"
    assert body["userName"] == "Test"
