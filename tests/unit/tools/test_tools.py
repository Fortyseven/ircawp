"""Tests for individual agent tools."""

from types import SimpleNamespace

import pytest

from app.agent.tools.network_ping import tool as ping
from app.agent.tools.save_location.tool import save_location
from app.core import UserStore
from app.lib import public_web
from app.lib.prefs import LOCATION_KEY

pytestmark = pytest.mark.tools


@pytest.fixture
def ping_commands(monkeypatch):
    commands = []
    monkeypatch.setattr(ping, "run_command", lambda args: commands.append(args) or "ok")
    return commands


def resolve_to(monkeypatch, address):
    monkeypatch.setattr(
        public_web.socket,
        "getaddrinfo",
        lambda *a, **k: [(None, None, None, "", (address, 0))],
    )


@pytest.mark.parametrize("address", ["192.168.1.5", "127.0.0.1", "::1"])
def test_ping_refuses_private_hosts(monkeypatch, ping_commands, mock_console, address):
    resolve_to(monkeypatch, address)
    tool = ping.network_ping(console=mock_console)

    for host in (address, "wheeljack"):
        assert tool.execute(domain_or_ip=host).text.startswith("Error")
    assert ping_commands == []


def test_ping_uses_the_checked_address(monkeypatch, ping_commands, mock_console):
    resolve_to(monkeypatch, "8.8.8.8")
    tool = ping.network_ping(console=mock_console)

    assert "dns.example" in tool.execute(domain_or_ip="dns.example").text
    assert ping_commands == [["ping", "-c", "2", "8.8.8.8"]]


@pytest.fixture
def store(tmp_path):
    return UserStore(str(tmp_path / "test.db"))


@pytest.fixture
def location_tool(store, mock_console):
    agent = SimpleNamespace(parent=SimpleNamespace(user_store=store))
    return save_location(agent=agent, console=mock_console)


def test_save_location_saves_and_forgets_for_one_user(location_tool, store):
    store.set("U2", LOCATION_KEY, "Oslo")

    location_tool.execute(location="  Portland,  OR ", user_id="U1")
    assert store.get("U1", LOCATION_KEY) == "Portland, OR"

    location_tool.execute(location="", user_id="U1")
    assert store.get("U1", LOCATION_KEY) is None
    assert store.get("U2", LOCATION_KEY) == "Oslo"


@pytest.mark.parametrize(
    "location, user_id", [("Portland", ""), ("x" * 500, "U1")]
)
def test_save_location_refuses(location_tool, store, location, user_id):
    result = location_tool.execute(location=location, user_id=user_id)
    assert result.text.startswith("Error")
    assert store.get(user_id, LOCATION_KEY) is None


def test_model_cannot_choose_the_user(location_tool, store, mock_console, monkeypatch):
    from app.agent import tool_manager

    monkeypatch.setattr(tool_manager, "get_all_tools", lambda: {})
    manager = tool_manager.ToolManager(location_tool.agent, mock_console, None)
    manager.available_tools = {"save_location": location_tool}

    manager.execute_tool(
        "save_location", {"location": "Hull", "user_id": "victim"}, "U1"
    )
    assert store.get("victim", LOCATION_KEY) is None
    assert store.get("U1", LOCATION_KEY) == "Hull"
