"""Tests for the agent loop, against a scripted stand-in for the LLM."""

import time

import pytest
from pydantic import BaseModel

from app.agent import Agent, LLMError
from app.agent.agent import AGENT_RULES, MAX_TOOL_RESULT_CHARS
from app.agent.tools.ToolBase import ToolResult

pytestmark = pytest.mark.unit


class FakeTools:
    """Stands in for ToolManager with a single `lookup` tool."""

    def __init__(self, run):
        self.run = run

    def get_tool_schemas(self):
        return [
            {
                "type": "function",
                "function": {
                    "name": "lookup",
                    "description": "Look something up",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        ]

    def execute_tool(self, name, args, user_id=""):
        return self.run(**args)


def call(name="lookup", arguments="{}"):
    return {
        "content": None,
        "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": name, "arguments": arguments}}
        ],
    }


def say(text):
    return {"content": text}


@pytest.fixture
def make_agent(mock_console):
    """Build an agent whose LLM replies come from `script(request_number, kwargs)`."""

    def build(script, run_tool=lambda **_: ToolResult("found it"), **openai):
        agent = Agent(
            console=mock_console,
            config={
                "openai": {"api_url": "http://llm.invalid", "model": "m", **openai},
                "llm": {
                    "system_prompt": "You are talking to {username}.",
                    "system_prompt_neutral": "Neutral.",
                },
            },
        )
        agent.tool_manager = FakeTools(run_tool)
        requests = []

        def chat(messages, **kwargs):
            requests.append({"messages": messages, **kwargs})
            return script(len(requests), kwargs)

        agent.llm.chat = chat
        return agent, requests

    return build


def test_answers_without_tools(make_agent):
    agent, requests = make_agent(lambda n, kw: say("hi\nthere"))

    assert agent.respond("hello", username="bob") == ("hi\n\nthere", [])
    system, user = requests[0]["messages"]
    assert system["content"].startswith("You are talking to bob.")
    assert user == {"role": "user", "content": "hello"}


def test_tool_result_reaches_the_model(make_agent):
    agent, requests = make_agent(lambda n, kw: call() if n == 1 else say("done"))

    assert agent.respond("look it up")[0] == "done"
    assert requests[1]["messages"][-1] == {
        "role": "tool",
        "tool_call_id": "c1",
        "content": "found it",
    }


def test_tool_images_are_returned(make_agent):
    agent, _ = make_agent(
        lambda n, kw: call() if n == 1 else say("here"),
        run_tool=lambda **_: ToolResult("ok", images=["/tmp/a.png"]),
    )
    assert agent.respond("draw") == ("here", ["/tmp/a.png"])


def test_last_turn_has_no_tools_so_the_model_must_answer(make_agent):
    agent, requests = make_agent(
        lambda n, kw: call() if kw["tools"] else say("best guess"), max_turns=3
    )
    assert agent.respond("loop")[0] == "best guess"
    assert [bool(r["tools"]) for r in requests] == [True, True, False]


def test_tools_are_withheld_when_time_is_short(make_agent):
    def script(n, kw):
        time.sleep(0.15)
        return call() if kw["tools"] else say("rushed")

    agent, requests = make_agent(script, max_seconds=0.5)
    assert agent.respond("slow")[0] == "rushed"
    assert len(requests) < 6


def test_gives_up_when_out_of_time(make_agent):
    def script(n, kw):
        time.sleep(0.1)
        return call()

    agent, _ = make_agent(script, max_seconds=0.05)
    assert "gave up" in agent.respond("slow")[0]


def test_malformed_tool_call_is_retried_once(make_agent):
    agent, _ = make_agent(lambda n, kw: call(arguments="{oops") if n == 1 else say("ok"))
    assert agent.respond("x")[0] == "ok"

    agent, requests = make_agent(lambda n, kw: call(arguments="{oops"))
    assert "invalid tool arguments" in agent.respond("x")[0]
    assert len(requests) == 2


def test_unknown_tool_is_reported_to_the_model(make_agent):
    agent, requests = make_agent(lambda n, kw: call("nope") if n == 1 else say("ok"))
    assert agent.respond("x")[0] == "ok"
    assert "unknown tool" in requests[1]["messages"][-1]["content"]


def test_crashing_tool_is_reported_to_the_model(make_agent):
    def crash(**_):
        raise RuntimeError("[/b] kaboom")

    agent, requests = make_agent(lambda n, kw: call() if n == 1 else say("ok"), run_tool=crash)
    assert agent.respond("x")[0] == "ok"
    assert "kaboom" in requests[1]["messages"][-1]["content"]


def test_huge_tool_result_is_truncated(make_agent):
    agent, requests = make_agent(
        lambda n, kw: call() if n == 1 else say("ok"),
        run_tool=lambda **_: ToolResult("x" * MAX_TOOL_RESULT_CHARS * 2),
    )
    agent.respond("x")
    assert len(requests[1]["messages"][-1]["content"]) < MAX_TOOL_RESULT_CHARS + 100


def test_llm_failure_becomes_a_message(make_agent):
    def script(n, kw):
        raise LLMError("server on fire")

    agent, _ = make_agent(script)
    assert "server on fire" in agent.respond("x")[0]


def test_history_and_images_are_sent_in_order(make_agent, tmp_path):
    image = tmp_path / "a.png"
    image.write_bytes(b"png")
    agent, requests = make_agent(lambda n, kw: say("ok"))

    agent.respond(
        "and this?",
        media=[str(image)],
        history=[
            {"role": "user", "content": "first", "media_data_uris": ["data:old"]},
            {"role": "assistant", "content": "reply"},
        ],
    )
    messages = requests[0]["messages"]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert messages[1]["content"][1]["image_url"]["url"] == "data:old"
    assert messages[3]["content"][0]["text"] == "and this?"
    assert messages[3]["content"][1]["image_url"]["url"].startswith("data:image/png")


def test_prompt_prefixes(make_agent):
    agent, requests = make_agent(lambda n, kw: say("ok"))

    agent.respond("!hello")
    assert requests[-1]["messages"][0]["content"].strip() == AGENT_RULES.strip()
    assert requests[-1]["messages"][-1]["content"] == "hello"

    agent.respond("@hello")
    assert requests[-1]["messages"][0]["content"].startswith("Neutral.")


def test_no_system_message_when_there_is_nothing_to_say(make_agent):
    """Aimee's own default prompt must not leak in."""
    agent, requests = make_agent(lambda n, kw: say("ok"))
    agent.tool_manager.get_tool_schemas = lambda: []
    agent.respond("!hello")
    assert [m["role"] for m in requests[0]["messages"]] == ["user"]


def test_repo_agents_md_is_not_sent(make_agent, tmp_path, monkeypatch):
    (tmp_path / "AGENTS.md").write_text("DEVELOPER DOCS")
    monkeypatch.chdir(tmp_path)
    agent, requests = make_agent(lambda n, kw: say("ok"))
    agent.respond("hello")
    assert "DEVELOPER DOCS" not in requests[0]["messages"][0]["content"]


def test_complete_is_one_plain_call(make_agent):
    class Shape(BaseModel):
        x: int

    agent, requests = make_agent(lambda n, kw: say('{"x": 1}\n'))
    assert agent.complete("!text", "Hi {username}", format=Shape, username="bob") == '{"x": 1}'

    (request,) = requests
    assert request["messages"] == [
        {"role": "system", "content": "Hi bob"},
        {"role": "user", "content": "!text"},
    ]
    assert request["format"] is Shape
    assert "tools" not in request


def test_complete_raises_on_empty_reply(make_agent):
    agent, _ = make_agent(lambda n, kw: say(None))
    with pytest.raises(LLMError):
        agent.complete("x")


def test_profile_is_in_the_system_prompt(make_agent):
    agent, requests = make_agent(lambda n, kw: say("ok"))

    agent.respond("weather?", profile={"Location": "Oslo {username}"}, username="bob")
    assert "- Location: Oslo {username}" in requests[-1]["messages"][0]["content"]

    agent.respond("!weather?", profile={"Location": "Oslo"})
    assert "Oslo" not in requests[-1]["messages"][0]["content"]

    agent.respond("weather?")
    assert "About the user" not in requests[-1]["messages"][0]["content"]
