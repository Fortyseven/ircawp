"""Tests for the LLM HTTP client."""

from unittest.mock import MagicMock

import pytest
import requests

from app.agent import LLMClient, LLMError

pytestmark = pytest.mark.unit


@pytest.fixture
def post(monkeypatch):
    mock = MagicMock()
    mock.return_value.ok = True
    mock.return_value.json.return_value = {"choices": [{"message": {"content": "hi"}}]}
    monkeypatch.setattr("app.agent.llm_client.requests.post", mock)
    return mock


@pytest.fixture
def client(mock_console):
    return LLMClient(mock_console, {"api_url": "http://host/", "model": "m", "api_key": "k"})


def test_request_shape(client, post):
    assert client.chat([{"role": "user", "content": "x"}]) == {"content": "hi"}
    assert post.call_args.args == ("http://host/v1/chat/completions",)
    kwargs = post.call_args.kwargs
    assert kwargs["headers"] == {"Authorization": "Bearer k"}
    assert "tools" not in kwargs["json"]


def test_every_request_has_a_timeout(client, post):
    client.chat([])
    assert post.call_args.kwargs["timeout"] == (10, 600)
    client.chat([], timeout=3)
    assert post.call_args.kwargs["timeout"] == (3, 3)


@pytest.mark.parametrize(
    "failure",
    [
        {"side_effect": requests.exceptions.ReadTimeout()},
        {"side_effect": requests.exceptions.ConnectionError()},
        {"return_value": MagicMock(ok=False, status_code=500, text="boom")},
        {"return_value": MagicMock(ok=True, text="{}", json=lambda: {})},
    ],
)
def test_failures_raise_llm_error(client, post, failure):
    post.configure_mock(**failure)
    with pytest.raises(LLMError):
        client.chat([])


def test_missing_url_is_an_error(mock_console):
    with pytest.raises(ValueError):
        LLMClient(mock_console, {})


def test_image_to_data_uri(client, tmp_path):
    image = tmp_path / "a.png"
    image.write_bytes(b"x")
    assert client.image_to_data_uri(str(image)) == "data:image/png;base64,eA=="
    assert client.image_to_data_uri(str(tmp_path / "missing.png")) is None
    assert client.image_to_data_uri(str(tmp_path / "a.txt")) is None
