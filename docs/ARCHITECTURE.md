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
             │                         └─ other text ─► URLExtractor       │
             │                                              ▼              ▼
             │                                           Backend ◄─────────┤
             │                                           │     │           │
             │                                       LLM tools │           ▼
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
| Give the LLM a new ability it calls itself        | `app/backends/tools/<name>/tool.py`                                 |
| Change the bot's personality                      | `llm.system_prompt` in `config.yml`                                 |
| Change when or how the LLM is told to use tools   | `TOOL_RULES` in `app/backends/tools_manager.py`                     |
| Change the `+` or `^` prefix, or bare-URL routing | `MessageRouter._process_queue_item` in `app/core/message_router.py` |
| Change the `!` or `@` prefix                      | `Openai.runInference` in `app/backends/openai.py`                   |
| Change LLM request parameters or the tool loop    | `chat` and `runInference` in `app/backends/openai.py`               |
| Change Slack mentions, uploads or formatting      | `app/frontends/slack.py`                                            |
| Change how web pages are fetched or cleaned       | `app/lib/network.py`, `app/lib/reduce.py`                           |
| Change `/img` behavior                            | `app/plugins/img.py` (flags), `app/plugins/_img_utils/` (work)      |
| Change image prompt refinement                    | `refinePrompt` in `app/lib/llm_helpers.py`                          |
| Change calls to the image server                  | `app/media_backends/MediaBackend.py`                                |
| Add or change an image _model_                    | The separate media-server repo, not this one                        |
| Store something per user                          | `app/core/user_store.py`; shared helpers in `app/lib/prefs.py`      |
| Support another chat service or LLM API           | [Adding a frontend or backend](#adding-a-frontend-or-backend)       |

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
| `URLExtractor`  | `app/core/url_extractor.py`          | Prepends the content of the first URL in a message           |
| `MediaManager`  | `app/core/media_manager.py`          | Deletes incoming attachments after processing                |
| `UserStore`     | `app/core/user_store.py`             | Per-user key/value data in SQLite                            |
| `Slack`         | `app/frontends/slack.py`             | Slack events in, Slack blocks and files out                  |
| `Openai`        | `app/backends/openai.py`             | Builds the prompt, calls the LLM, runs the tool loop         |
| `Agent_aimee`   | `app/backends/agent_aimee.py`        | Alternative to `Openai` using the AgentAImee loop            |
| `ToolManager`   | `app/backends/tools_manager.py`      | Registers and executes LLM tools; owned by the backend       |
| `MediaBackend`  | `app/media_backends/MediaBackend.py` | HTTP client for the media-server; `None` if not configured   |

Startup order matters. The LLM backend is built before the media client, so the media client is
handed to it afterwards (`update_media_backend`). The frontend is built last because it uses the
rest.

## Life of a message

For `@bot some text` in Slack:

1. **`Slack.ingestEvent`** ignores anything that doesn't _start_ with a mention of the bot, even
   inside threads. It downloads attachments to `/tmp` and calls `Ircawp.ingestMessage`.
2. **`MessageRouter.ingest`** queues it. The worker thread handles one item at a time.
3. **Prefixes** are applied (see below). Without `+`, prior conversation is cleared here.
4. **Bare URLs** are rewritten: YouTube links become `/yt <url>`, others `/summarize <url>`.
5. **Dispatch:**
    - Starts with `/`: `PluginManager.execute_plugin`. Unknown commands return "not found"; they
      never fall through to the LLM.
    - Otherwise: `Ircawp._process_text_message` adds URL content and history, then calls
      `Backend.runInference`.
6. **Incoming attachments are deleted.** A plugin that needs one later must copy it.
7. **The turn is stored** as conversation history, for plugins as well as LLM replies.
8. **`Ircawp._egest_message`** truncates to `max_egest_length` and calls `Slack.egestEvent`.

### There is a second path in

Plugins are also registered as **native Slack slash commands**. Typing `/weather` directly, rather
than `@bot /weather`, calls the plugin straight from a Slack handler and **skips the router
entirely**. That means:

- no queue, so it can run at the same time as the worker thread
- no attachments and no prefix handling
- the result isn't saved, so `+` can't follow up on it

Behavior that must apply to every plugin call belongs in the plugin or `PluginBase`, not the router.

### Prefixes

| Prefix | Effect                                                        | Handled in      |
| ------ | ------------------------------------------------------------- | --------------- |
| `+`    | Continue the previous conversation                            | `MessageRouter` |
| `^`    | Attach the last generated image                               | `MessageRouter` |
| `!`    | No system prompt (tool rules are still added if tools are on) | `Openai`        |
| `@`    | Use `llm.system_prompt_neutral`                               | `Openai`        |

`/command +` passes the most recent response to the plugin as its input. Within `/img`, a leading
`!` means something else: skip prompt refinement.

## State

| State                          | Lives in                                     | Scope                              | Survives restart             |
| ------------------------------ | -------------------------------------------- | ---------------------------------- | ---------------------------- |
| Conversation history           | `_conversation_history`, `message_router.py` | **Global, all users and channels** | No                           |
| Source text for `+` follow-ups | `_plugin_context`, `message_router.py`       | Global                             | No                           |
| `/img` redo and again state    | Module globals, `_img_utils/single.py`       | Global                             | No                           |
| Last generated image           | `/tmp/ircawp.last_imagegen_media.png`        | **Every bot on the machine**       | Yes, until `/tmp` is cleared |
| Fetch and transcript cache     | `app/lib/cache.py`                           | Process                            | No                           |
| User preferences               | `<data_dir>/ircawp.db`                       | Per user                           | Yes                          |

Global conversation history is intentional: anyone can continue the last exchange with `+`. The
flip side is that anyone's message without `+` ends it.

`_plugin_context` gets _reassigned_, so read it as `message_router._plugin_context`. Importing the
name directly leaves you with a stale copy.

## Plugins

Every `app/plugins/*.py` not starting with `_` is loaded at startup and must define `plugin`.

- **`PluginBase`** (`__PluginBase.py`): runs your function. Use for nearly everything.
- **`PluginCharacter`** (`__PluginCharacter.py`): a system prompt plus an image template, no code.
  It also generates an image on every call if a media-server is configured.

```python
from .__PluginBase import PluginBase

def main(prompt, media, backend, media_backend=None):
    text, _ = backend.runInference(prompt=prompt, system_prompt="...", use_tools=False)
    return text, "", True, {}   # text, path to an image, skip_imagegen, metadata

plugin = PluginBase(name="Mine", description="Shown in /help", triggers=["mine"], main=main)
```

- **The filename is the command.** Other names in `triggers` work as aliases for `@bot /alias`, but
  aren't registered as native Slack commands. A filename always beats an alias.
- **`runInference` returns a tuple**, `(text, images)`. Unpack it.
- **`skip_imagegen` and `use_imagegen` do nothing.** They're left from an older design. To produce
  an image, call `media_backend.execute()` and return the path.
- **`media_backend` can be `None`.** Check before using it.
- **For follow-ups**, return `{"source_content": text, "source_type": "..."}` as metadata. The full
  text is then available to `+` questions. See `summarize.py` and `yt.py`.
- **For per-user data**, add a `user_id` parameter; it's passed only if you declare it. The store
  is `backend.parent.user_store`. `backend.parent` is `None` when run from `cli.py`.
- **For `--flags`**, use `app/lib/args.py`.
- **To disable a plugin**, move it to `app/plugins/disabled/`.

## LLM tools

Each `app/backends/tools/<name>/tool.py` is loaded at startup, unless the directory name starts with
`_`. Define a `ToolBase` subclass or use the `@tool` decorator. See the
[tools guide](../app/backends/tools/README.md).

When `openai.tools_enabled` is on, `runInference`:

1. Appends `TOOL_RULES` and a tool list to the system prompt, and sends the first request at low
   temperature.
2. Runs any requested tools, returns the results to the model, and repeats for up to
   `openai.max_tool_rounds` rounds (default 2).
3. If Wikipedia was the last tool used, runs an extra check that the article answers the question
   (`openai.wikipedia_answer_check`).
4. Appends a `[Tools used: ...]` footer.

Repeated HTTP 500s on tool requests turn tools off until restart
(`openai.tools_disable_after_failures`, default 3).

Plugins calling `runInference` get tools **by default**. Pass `use_tools=False` if you don't want them.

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
| `frontend`, `backend`                                        | Module to load from `app/frontends`, `app/backends`            |
| `openai.*`                                                   | LLM URL, key, model, temperature, tool options                 |
| `llm.system_prompt`, `llm.system_prompt_neutral`             | Prompts; support `{username}`, `{current_datetime}`, `{today}` |
| `llm.plugin_blacklist`                                       | Plugins not registered as native slash commands                |
| `imagegen.backend`, `.backend_edits`, `.media_server_url`    | Image models and server; omit `backend` to disable             |
| `openai.request_timeout`, `imagegen.request_timeout`         | Seconds to wait for a response (defaults 600 and 900)          |
| `weather.*`, `youtube.*`                                     | Plugin settings                                                |
| `data_dir`, `creds_file`, `max_egest_length`, `thread_sleep` | Runtime settings                                               |

`log_level`, `imagegen.max_output_size` and `llm.imagegen_prompt` appear in configs, but nothing
reads them.

## Adding a frontend or backend

The config value is both the module name and, capitalized, the class name: `backend: openai` loads
`Openai` from `app/backends/openai.py`.

**Frontend:** subclass `Ircawp_Frontend`. Implement `start`, `ingestEvent` and `egestEvent`, plus
`get_user_id` for per-user data. `aux` carries whatever you need to route a reply. The `Openai`
backend treats its _last_ element as a thread ID, so make that `None` if you don't have one.

**Backend:** subclass `Ircawp_Backend` and implement `runInference` with the full signature shown
there, returning `(text, image_paths)`. Plugins rely on `system_prompt`, `media` and `format`, and
`+` relies on `conversation_history`, so don't ignore them. `media_backend` is set after construction.
For another OpenAI-compatible variant, subclass `Openai` to reuse `chat`.

**`agent_aimee`** does that: AgentAImee runs the loop, and `Openai.chat` makes the requests. ircawp's
LLM tools aren't connected to it yet, so `use_tools` and `openai.tools_enabled` have no effect.

## Error handling

The worker thread is the bot. If it dies, the process stays up but stops answering, so:

- Plugin, inference and delivery errors are caught and turned into a message for the user.
- `_message_queue_loop` catches anything else that escapes `_process_queue_item`, and the user gets a
  generic error. Keep new per-message code inside `_process_queue_item`.
- LLM and media-server requests time out, because a hung server blocks the whole queue. Any new
  network call needs a timeout too.

## Known problems

Verified against the code in December 2026. Remove entries as they're fixed.

- **Slack thread history isn't implemented.** `ThreadManager` is a stub, and `Openai` calls a
  `get_thread_history` method the frontend doesn't have. The error is logged and ignored.
- **`plugin_blacklist` doesn't block `@bot /command`**, only native slash commands.
- **`^` works once per image.** The router deletes incoming attachments after use, and `^` adds the
  saved image itself to that list. `/img --andthen` then has nothing to work from either.
- **Text that looks like Rich markup fails**, such as `[/b]`. Messages are logged with markup enabled,
  which raises an error, so the user gets a generic failure.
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

`cli.py` calls the backend and plugins directly. It has no router, media client or user store, so it
can't test prefixes, history, images or saved preferences.

Tests are in `tests/unit/`, grouped by `core`, `plugins` and `tools`, with shared mocks in
`tests/conftest.py`.
