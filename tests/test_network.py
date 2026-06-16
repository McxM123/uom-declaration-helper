import pytest
from unittest.mock import MagicMock, patch
from src.network import UoMClient
from src.config_manager import ConfigManager


@pytest.fixture
def client():
    cfg = MagicMock()
    cfg.base_url = "https://uom.caac.gov.cn"
    cfg.endpoints = {"captcha": "/api/captcha/anon/captchaImage"}
    cfg.headers_template = {}
    cfg.network = {"timeout": 10, "max_retries": 3, "retry_delay": 1.0}
    return UoMClient(cfg)


def test_set_token(client: UoMClient):
    client.set_token("abc")
    assert client._token == "abc"


@patch("src.network.requests.Session.request")
def test_get_captcha(mock_request, client: UoMClient):
    mock_resp = MagicMock()
    mock_resp.json.return_value = {"msg": "操作成功", "img": "aGVsbG8="}
    mock_resp.raise_for_status = MagicMock()
    mock_request.return_value = mock_resp
    img_bytes, uuid_val = client.get_captcha()
    assert img_bytes == b"hello"
    assert uuid_val != ""
