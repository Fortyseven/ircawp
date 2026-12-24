# AGENTS.md — AI Assistant Context for ircawp

This file provides context for AI coding assistants working on the ircawp codebase.

## Project Overview

ircawp is an OpenAI-API-compatible IRC/Slack bot with plugin-based slash commands and LLM tool calling. It's designed for small-scale deployment on lower-end hardware.

**Stack:** Python 3.11+, FastAPI (media-server), Slack SDK, OpenAI-compatible API, `uv` package manager.

## Quick Start

```bash
# Setup
./setup.sh

# Run the bot
just run          # or: uv run -m app

# Run the media-server (needed for image generation)
just media-server # or: cd ../media-server && uv run -m app.main

# Run tests
just test         # or: python -m pytest tests/ -v
just test-quick   # quick run
just test-cov     # with coverage report
```

## Architecture

The bot uses a **coordinator pattern** with decoupled services:

```
Ircawp (coordinator)
  ├── MessageRouter      — queue, dispatch, thread management
  ├── PluginManager      — plugin discovery & execution
  ├── MediaManager       — media file lifecycle
  ├── URLExtractor       — URL extraction & content fetching
  ├── Agent              — agent loop (AgentAImee), tools, LLM access
  ├── Frontend (Slack)   — Slack event handling
  └── MediaBackend       — HTTP client → media-server
```

**Media-server** is a separate FastAPI project for image generation, at `../media-server` (not in this repo):

- `POST /images/generations` — text-to-image (OpenAI-compatible)
- `POST /images/edits` — image editing
- `POST /images/upscales` — upscaling
- Has its own `config.yml`, README and image backends

**Read `docs/ARCHITECTURE.md` before making changes.** It covers where things live, message flow, shared state, and known problems. Update it when you change any of those.

## Key Directories

| Directory                    | Purpose                                            |
| ---------------------------- | -------------------------------------------------- |
| `app/`                       | Main bot application                               |
| `app/core/`                  | Core services (MessageRouter, PluginManager, etc.) |
| `app/agent/`                 | Agent loop, LLM client, tool manager               |
| `app/agent/tools/`           | Agent tools (auto-discovered from subdirs)         |
| `app/frontends/`             | Frontend implementations (Slack)                   |
| `app/plugins/`               | Slash command plugins (auto-discovered `*.py`)     |
| `app/media_backends/`        | HTTP client for media-server                       |
| `app/lib/`                   | Utilities (config, network, thread_history)        |
| `tests/`                     | Pytest test suite                                  |
| `scripts/`                   | Utility scripts (tool_diag.py, etc.)               |
| `docs/`                      | Architecture and implementation docs               |

## Configuration

- **`config.yml`** — main bot config (frontend, LLM server, imagegen, LLM prompts, weather API)
- **`.env`** — Slack API credentials, secrets

Key config sections:

- `imagegen.backend` — which image backend (e.g. `flux2klein`)
- `imagegen.media_server_url` — URL of the media-server
- `openai.*` — LLM server, model, and agent limits (`max_turns`, `max_seconds`)

## Plugin System

Plugins are `*.py` files in `app/plugins/` that export a `plugin` variable (a `PluginBase` instance). They're auto-discovered at startup.

**Plugin signature:**

```python
def main(prompt: str, media: list, agent, media_backend) -> tuple[str, str, bool, dict]:
    # Returns: (response_text, media_path, skip_imagegen, metadata)
```

For LLM calls use `agent.complete(prompt, system_prompt)`, which returns text. See `app/plugins/__PluginBase.py` for the full interface. Examples: `8ball.py`, `weather.py`.

## Agent Tools

Tools are called autonomously by the agent while it answers (not via slash commands). They live in `app/agent/tools/<tool_name>/tool.py` and are auto-discovered.

**Tool interface:**

```python
from .ToolBase import ToolBase, ToolResult

class MyTool(ToolBase):
    name = "my_tool"
    description = "What this tool does"
    expertise_areas = ["category"]

    def execute(self, **kwargs) -> ToolResult:
        return ToolResult(text="result")

    def get_schema(self):
        # Return OpenAI function calling schema
```

See `app/agent/tools/README.md` for full docs.

## Message Flow

1. Frontend receives message → `ingestEvent()`
2. `Ircawp.ingestMessage()` → `MessageRouter.ingest()` (queued)
3. `MessageRouter._message_queue_loop()` processes:
    - Plugin command? → `PluginManager.execute_plugin()`
    - Text message → `URLExtractor.augment()` → `Agent.respond()` (agent loop with tools)
4. `MediaManager.cleanup_media_files()`
5. `Ircawp._egest_message()` → `Frontend.egestEvent()` → user sees response

## Testing

- Ask before creating tests; not every change requires a new test
- Tests use `pytest` with fixtures in `tests/conftest.py`
- Key fixtures: `mock_agent`, `mock_media_backend`, `mock_console`, `mock_plugin`, `mock_tool`
- Run: `just test` or `python -m pytest tests/ -v`

## Coding Conventions

- Python 3.11+ with type hints
- Pydantic models for request/response schemas (media-server)
- Rich console for structured logging
- Dependency injection — avoid new global state (conversation history and `/img` state are existing exceptions)
- Services receive dependencies via constructor
- Callback architecture — services don't depend on Ircawp directly

## Important Constraints

- The bot is designed for **small-scale** use (handful of users)
- Non-streaming responses — entire inference completes before posting
- Media-server is strictly prompt-in → image-out (no LLM logic)
- All prompt refinement happens in the main bot, not the media-server
