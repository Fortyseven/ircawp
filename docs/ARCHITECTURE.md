# Architecture

How ircawp is put together, where to make changes, and which behaviors will surprise you.
For setup and user-facing commands, see [README.md](../README.md).

If this file and the code disagree, trust the code and fix this file.

## The short version

ircawp is a Slack bot. One process, one queue, one worker thread: a message comes in, goes to
either a **plugin** (`/command`) or the **LLM**, and the finished response is posted back.
LLM inference and image generation happen on other servers, reached over HTTP.

```
 Slack ──► Frontend ──► Ircawp ──► MessageRouter (queue + worker thread)
             ▲         (wiring)        │
             │                         ├─ "/cmd ..."  ─► PluginManager ─► plugin
             │                         │                                   │
             │                         └─ other text ─────► Agent ◄────────┤
             │                                           │     │           │
             │                                         tools   │           ▼
             │                                                 │      MediaBackend
             │                                                 ▼           ▼
             └──────────── response ◄──────────       LLM server     media-server
                                                       (HTTP)       (HTTP, separate repo)
```

## Where do I go to change...?

| I want to...                                      | Go to                                                               |
| ------------------------------------------------- | ------------------------------------------------------------------- |
| Add or change a `/command`                        | `app/plugins/<command>.py`                                          |
| Add a "talk to a character" command               | Copy `app/plugins/askspock.py`                                      |
| Give the LLM a new ability it calls itself        | `app/agent/tools/<name>/tool.py`                                 |
| Change the bot's personality                      | `llm.system_prompt` in `config.yml`                                 |
| Change when or how the LLM is told to use tools   | `AGENT_RULES` in `app/agent/agent.py`                     |
| Change the session timeout, `^` prefix, or bare-URL routing | `MessageRouter._process_queue_item` in `app/core/message_router.py` |
| Change the `!` or `@` prefix                      | `Agent._run` in `app/agent/agent.py`                   |
| Change LLM request parameters                     | `LLMClient.chat` in `app/agent/llm_client.py`                       |
| Change the agent's limits or loop                 | `_RunClient` and `Agent` in `app/agent/agent.py`                    |
| Change Slack mentions, uploads or formatting      | `app/frontends/slack.py`                                            |
| Change how the agent reads or searches the web    | `app/agent/tools/web_fetch/`, `app/agent/tools/web_search/`         |
| Change how pages are fetched, or which are blocked | `app/lib/public_web.py`, `app/lib/network.py`                      |
| Change `/img` behavior                            | `app/plugins/img.py` (flags), `app/plugins/_img_utils/` (work)      |
| Change image prompt refinement                    | `refinePrompt` in `app/lib/llm_helpers.py`                          |
| Change calls to the image server                  | `app/media_backends/MediaBackend.py`                                |
| Add or change an image _model_                    | The separate media-server repo, not this one                        |
| Store something per user                          | `app/core/user_store.py`; shared helpers in `app/lib/prefs.py`      |
| Support another chat service                      | [Adding a frontend](#adding-a-frontend)                             |

**Plugin or tool?** If a _person_ invokes it, it's a plugin. If the _model_ decides to invoke it
mid-response, it's a tool. Weather exists as both, as two separate implementations.

## Components

`Ircawp` (`app/ircawp.py`) reads the config, builds everything below, and connects it with
callbacks. It should hold wiring, not features. Services get what they need through their
constructors and don't import `Ircawp`, which is what lets tests swap in mocks.

| Component       | File                                 | Responsibility                                               |
| --------------- | ------------------------------------ | ------------------------------------------------------------ |
| `MessageRouter` | `app/core/message_router.py`         | Queue, worker thread, prefixes, conversation state, dispatch |
| `PluginManager` | `app/core/plugin_manager.py`         | Finds and runs plugins                                       |
| `MediaManager`  | `app/core/media_manager.py`          | Deletes incoming attachments after processing                |
| `UserStore`     | `app/core/user_store.py`             | Per-user key/value data in SQLite                            |
| `Slack`         | `app/frontends/slack.py`             | Slack events in, Slack blocks and files out                  |
| `Agent`         | `app/agent/agent.py`                 | Answers messages with the agent loop; one-off LLM calls      |
| `LLMClient`     | `app/agent/llm_client.py`            | HTTP client for the OpenAI-compatible LLM server             |
| `ToolManager`   | `app/agent/tool_manager.py`          | Registers and executes tools; owned by the agent             |
| `MediaBackend`  | `app/media_backends/MediaBackend.py` | HTTP client for the media-server; `None` if not configured   |

Startup order matters: the media client comes first because the agent and its tools use it, and the
frontend comes last because it uses everything.

## Life of a message

For `@bot some text` in Slack:

1. **`Slack.ingestEvent`** ignores anything that doesn't _start_ with a mention of the bot, even
   inside threads. It downloads attachments to `/tmp` and calls `Ircawp.ingestMessage`.
2. **`MessageRouter.ingest`** queues it. The worker thread handles one item at a time.
3. **Session handling**: the message continues the active conversation session **for its channel**
   (Slack) unless it has expired — `SESSION_TIMEOUT_SECONDS` (5 minutes) after the last stored
   reply. `/new` resets that channel's session.
4. **Bare URLs** are rewritten: YouTube links become `/yt <url>`, others `/summarize <url>`.
5. **Dispatch:**
    - Starts with `/`: `PluginManager.execute_plugin`. Unknown commands return "not found"; they
      never fall through to the LLM.
    - Otherwise: `Ircawp._process_text_message` adds history, then calls `Agent.respond`.
      Links in the message are only read if the model calls `web_fetch`.
6. **Incoming attachments are deleted.** A plugin that needs one later must copy it.
7. **The turn is stored** as conversation history, for plugins as well as LLM replies — unless
   the plugin resets the session (as `/new` does).
8. **`Ircawp._egest_message`** truncates to `max_egest_length` and calls `Slack.egestEvent`.

### There is a second path in

Plugins are also registered as **native Slack slash commands**. Typing `/weather` directly, rather
than `@bot /weather`, calls the plugin straight from a Slack handler and **skips the router
entirely**. That means:

- no queue, so it can run at the same time as the worker thread
- no attachments and no prefix handling
- the result isn't saved, so `+` can't follow up on it
- the caller's `channel_id` is passed as `session_key`, so `/new` still resets the right session

Behavior that must apply to every plugin call belongs in the plugin or `PluginBase`, not the router.

### Prefixes

| Prefix | Effect                                                        | Handled in      |
| ------ | ------------------------------------------------------------- | --------------- |
| `^`    | Attach the last generated image                               | `MessageRouter` |
| `!`    | No system prompt (the short tool rules are still added)       | `Agent`         |
| `@`    | Use `llm.system_prompt_neutral`                               | `Agent`         |

`/command +` passes the most recent response to the plugin as its input. Within `/img`, a leading
`!` means something else: skip prompt refinement.

## State

| State                          | Lives in                                     | Scope                              | Survives restart             |
| ------------------------------ | -------------------------------------------- | ---------------------------------- | ---------------------------- |
| Conversation history             | `_sessions` registry, `message_router.py`      | **Per session key** (Slack: channel) | No                           |
| Session expiry deadline          | `Session.expires_at`, `message_router.py`      | Per session                          | No                           |
| Source text for plugin follow-ups | `Session.plugin_context`, `message_router.py`  | Per session                          | No                           |
| `/img` redo and again state    | Module globals, `_img_utils/single.py`       | Global                             | No                           |
| Last generated image           | `/tmp/ircawp.last_imagegen_media.png`        | **Every bot on the machine**       | Yes, until `/tmp` is cleared |
| Fetch and transcript cache     | `app/lib/cache.py`                           | Process                            | No                           |
| User preferences               | `<data_dir>/ircawp.db`                       | Per user                           | Yes                          |

Conversation sessions are keyed by the frontend's session key
(`Ircawp_Frontend.get_session_key`; Slack returns the channel ID, and thread replies share
their channel's session). A `None` key means the shared global session, used by frontends
that don't provide one. Each session expires `SESSION_TIMEOUT_SECONDS` (5 minutes) after its
last stored reply, and `/new` ends its channel's session early via
`message_router.reset_session(session_key)`. History is never truncated; the router warns the
user once when it grows past `HISTORY_WARN_CHARS` (~64k tokens, estimated at 4 characters per
token).

## Plugins

Every `app/plugins/*.py` not starting with `_` is loaded at startup and must define `plugin`.

- **`PluginBase`** (`__PluginBase.py`): runs your function. Use for nearly everything.
- **`PluginCharacter`** (`__PluginCharacter.py`): a system prompt plus an image template, no code.
  It also generates an image on every call if a media-server is configured.

```python
from .__PluginBase import PluginBase

def main(prompt, media, agent, media_backend=None):
    text = agent.complete(prompt, "You are...", media=media)
    return text, "", True, {}   # text, path to an image, skip_imagegen, metadata

plugin = PluginBase(name="Mine", description="Shown in /help", triggers=["mine"], main=main)
```

- **The filename is the command.** Other names in `triggers` work as aliases for `@bot /alias`, but
  aren't registered as native Slack commands. A filename always beats an alias.
- **For LLM calls, use `agent.complete()`.** It's one call with no tools, history or bot personality. It
  raises `LLMError` on failure, which `PluginBase` turns into a message.
- **`skip_imagegen` and `use_imagegen` do nothing.** They're left from an older design. To produce
  an image, call `media_backend.execute()` and return the path.
- **`media_backend` can be `None`.** Check before using it.
- **For follow-ups**, return `{"source_content": text, "source_type": "..."}` as metadata. The full
  text is then available for follow-up questions in the session. See `summarize.py` and `yt.py`.
- **For per-user data**, add a `user_id` parameter; it's passed only if you declare it. The store
  is `agent.parent.user_store`. `agent.parent` is `None` when run from `cli.py`.
- **For `--flags`**, use `app/lib/args.py`.
- **To disable a plugin**, add its filename to `llm.plugin_blacklist`, or move it to `app/plugins/disabled/`.
  This doesn't affect the agent's tools: without `/img`, people can still ask for a picture in chat.

## The agent

`app/agent/agent.py` is the heart of the bot. It has two entry points:

- **`respond()`** answers a person. [AgentAImee](https://github.com/Fortyseven/AgentAImee) runs the
  loop: the model can call tools, see the results and call more before it answers. It never raises;
  failures come back as text.
- **`complete()`** is a single LLM call for plugins and other code. It raises `LLMError` on failure.

`_RunClient` sits between Aimee and `LLMClient`. It adds conversation history and enforces limits. All
messages share one queue, so a run gets at most `openai.max_turns` model requests and
`openai.max_seconds`. On the last turn, or once half the time is gone, tools are withheld so the
model has to answer.

### What the agent knows about the user

The system prompt includes the sender's saved settings, currently the location set with
`/weather --set-default <place>`. To share another setting, add it to `AGENT_VISIBLE_PREFS` in
`app/lib/prefs.py`. The `save_location` tool changes the same setting when someone asks in chat. `!` leaves them out. Replies go to a shared channel, so don't add anything private.

### Reading the web

Users and web pages choose these URLs, and the bot sits inside your network. Fetch them only with
`fetch_text` in `app/lib/public_web.py`, or `fetchHtmlWithJs` for pages that need JavaScript. Both refuse
private addresses on every connection, including redirects. Plain `fetchHtml` doesn't, so use it only
for fixed addresses such as an API. Anything else that connects to a host someone chose, like
`network_ping`, should connect to an address returned by `resolve_public`.

`web_search` tries each engine in `app/agent/tools/web_search/engines.py` until one gives results: SearXNG
if configured, then DuckDuckGo, Bing and Mojeek. The last three are parsed from HTML, so expect to fix a
parser when a site changes. The log says when an engine was passed over and why.

### Tools

Each `app/agent/tools/<name>/tool.py` is loaded at startup, unless the directory name starts with
`_`, which is how to disable one. Define a `ToolBase` subclass or use the `@tool` decorator. See the
[tools guide](../app/agent/tools/README.md).

- **Tools that need setup** pass `requires=` to `@tool`, and aren't offered to the model without it:
  `create_image` needs a media-server, `save_location` a user store.
- **For per-user data**, add a `user_id` parameter. The bot fills it in; the model can't.
- **Treat arguments as hostile.** Anyone in the channel can influence them, and so can any web page the
  bot reads. Never pass them to a shell or `eval`; use `app/lib/safe_exec.py`.
- **Return errors as text** starting with "Error", so the model can correct itself or tell the user.
- **Set timeouts.** `max_seconds` can't interrupt a tool that is already running.
- **Keep `agent.complete()` calls inside tools rare.** They add to the user's wait. `youtube_video` makes one
  for long videos, whose transcripts don't fit in a tool result.

Run `uv run scripts/agent_eval.py` after changing the model, `AGENT_RULES` or a tool. It asks your LLM
server a fixed set of questions and checks tool choice and answers.

## Image generation

The media-server is a **separate project**, normally checked out beside this one at
`../media-server`. The split keeps GPU work out of the bot, so the bot can run on modest hardware.

The rule: **all LLM work on prompts happens here; the media-server only turns a finished prompt into
an image.**

```
/img prompt ─► refinePrompt (LLM) ─► MediaBackend.execute ─► media-server ─► /tmp/*.png ─► Slack
```

`MediaBackend` calls `/images/generations`, `/images/edits` (when there are input images) or
`/images/upscales`. Edits can use a different model through `imagegen.backend_edits`.

## Configuration

`config.yml` is the default; use `--config <path>` for another. Slack tokens are in `.env`, or the
file named by `creds_file`. Both are ignored by git; `setup.sh` creates them from the examples in
`scripts/`.

| Key                                                          | Purpose                                                        |
| ------------------------------------------------------------ | -------------------------------------------------------------- |
| `frontend`                                                   | Module to load from `app/frontends`                            |
| `openai.*`                                                   | LLM URL, key, model, temperature                               |
| `openai.max_turns`, `openai.max_seconds`                     | Agent limits per message (defaults 6 and 300)                  |
| `llm.system_prompt`, `llm.system_prompt_neutral`             | Prompts; support `{username}`, `{current_datetime}`, `{today}` |
| `llm.plugin_blacklist`                                       | Plugins to leave out, by filename (e.g. `[img, news]`)         |
| `imagegen.backend`, `.backend_edits`, `.media_server_url`    | Image models and server; omit `backend` to disable             |
| `openai.request_timeout`, `imagegen.request_timeout`         | Seconds to wait for a response (defaults 600 and 900)          |
| `search.searxng_url`                                         | Optional SearXNG server to search first; needs `json` format     |
| `weather.*`, `youtube.*`                                     | Plugin settings                                                |
| `data_dir`, `creds_file`, `max_egest_length`, `thread_sleep` | Runtime settings                                               |

These still appear in configs, but nothing reads them: `backend`, `openai.tools_enabled`,
`openai.debug_tools_used_args`, `log_level`, `imagegen.max_output_size` and `llm.imagegen_prompt`.

## Adding a frontend

The config value is both the module name and, capitalized, the class name: `frontend: slack` loads
`Slack` from `app/frontends/slack.py`. Subclass `Ircawp_Frontend` and implement `start`, `ingestEvent`
and `egestEvent`, plus `get_user_id` for per-user data. `aux` carries whatever you need to route a
reply; nothing else looks inside it.

## Error handling

`console` is a `SafeConsole`, which logs text as is if it isn't valid Rich markup. Use it instead of
`Console` for anything that may log user or model text.

The worker thread is the bot. If it dies, the process stays up but stops answering, so:

- Plugin, inference and delivery errors are caught and turned into a message for the user.
- `_message_queue_loop` catches anything else that escapes `_process_queue_item`, and the user gets a
  generic error. Keep new per-message code inside `_process_queue_item`.
- LLM and media-server requests time out, because a hung server blocks the whole queue. Any new
  network call needs a timeout too.

## Known problems

Verified against the code in December 2026. Remove entries as they're fixed.

- **Keyless web search is patchy.** DuckDuckGo refuses requests from Python, and Mojeek rate-limits quickly,
  so most searches rely on Bing. Bing sometimes returns unrelated pages; those are detected and dropped,
  and the search fails. SearXNG queries many more engines, so it should do better.
- **Slack thread history isn't implemented.** `ThreadManager` is a stub, so a message in a
  thread doesn't bring the rest of the thread with it.
- **`/yt` can reach private addresses.** It hands any URL to yt-dlp, unlike the agent's `youtube_video` tool.
- **TLS certificates aren't verified** for LLM or media-server requests. This is deliberate for
  self-signed home servers, but unsafe over untrusted networks.

## Development

```bash
just run                      # run the bot
just test                     # run the tests
just media-server             # run the media-server from ../media-server
uv run cli.py "/8ball hm?"    # try a plugin or prompt without Slack
uv run scripts/tool_diag.py list   # inspect and invoke LLM tools
```

`cli.py` calls the agent and plugins directly. It has no router, media client or user store, so it
can't test prefixes, history, images or saved preferences.

Tests are in `tests/unit/`, grouped by `core`, `plugins` and `tools`, with shared mocks in
`tests/conftest.py`.
