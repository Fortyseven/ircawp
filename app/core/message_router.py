"""Message queue management and routing."""

import queue as q
import re
import shutil
import tempfile
import threading
import time
from typing import Any, Callable, Optional, List
from rich.console import Console

from app.lib.thread_history import ThreadManager
from app.core.plugin_manager import PluginManager
from app.core.media_manager import MediaManager

# Path to most recently generated image
LAST_GENERATED_IMAGE_PATH = "/tmp/ircawp.last_imagegen_media.png"

_BARE_URL_RE = re.compile(r"^https?://\S+$")
_YOUTUBE_URL_RE = re.compile(r"(youtube\.com/(watch|shorts/)|youtu\.be/)")


def _is_bare_url(message: str) -> str | None:
    """Return the URL if the entire message is a single URL, else None.

    Also handles Slack's angle-bracket wrapping: <https://example.com>
    """
    # Strip Slack's angle-bracket URL wrapping (no pipe = no label)
    if message.startswith("<") and message.endswith(">") and "|" not in message:
        message = message[1:-1]
    return message if _BARE_URL_RE.match(message) else None


def _is_youtube_url(url: str) -> bool:
    """Return True if the URL points to a YouTube video."""
    return bool(_YOUTUBE_URL_RE.search(url))


# Seconds of inactivity before a conversation session expires. Every stored
# turn restarts the window; /new resets the session immediately.
SESSION_TIMEOUT_SECONDS = 300

# Warn the user once per session when its history grows past this many
# characters. Roughly 4 characters per token, so ~256k chars ≈ 64k tokens.
HISTORY_WARN_CHARS = 256_000


class Session:
    """One conversation session: its history, plugin context and expiry timer.

    Sessions are keyed by the frontend's session key (Slack: the channel ID),
    so each channel has its own conversation and everyone in it — including
    thread replies — shares one session. A None key means the shared global
    session, used by frontends that don't provide a key.

    History entry structure:
        {"role": "user", "content": "text", "media_data_uris": ["data:image/..."]},
        {"role": "assistant", "content": "text"},
    """

    def __init__(self):
        self.history: list[dict] = []
        # Source content from the most recent plugin (for `/command +` follow-ups)
        self.plugin_context: dict | None = None
        # Monotonic deadline after which the session expires; None when no
        # session is active. Reset every time a turn is stored.
        self.expires_at: float | None = None
        # Whether the large-history warning has already been given
        self.warned: bool = False

    def reset(self) -> None:
        """Clear history, plugin context, timer and warning flag."""
        self.history.clear()
        self.plugin_context = None
        self.expires_at = None
        self.warned = False

    def size_chars(self) -> int:
        """Total characters of history, base64 media URIs included."""
        total = 0
        for msg in self.history:
            total += len(msg.get("content", ""))
            total += sum(len(uri) for uri in msg.get("media_data_uris", []))
        return total


# Live sessions, keyed by session key (None = shared global session)
_sessions: dict = {}


def get_session(session_key) -> Session:
    """Return the session for session_key, creating it on first use."""
    if session_key not in _sessions:
        _sessions[session_key] = Session()
    return _sessions[session_key]


def reset_session(session_key) -> None:
    """Clear the session for session_key (used by /new)."""
    get_session(session_key).reset()


def reset_all_sessions() -> None:
    """Drop every session (used by tests and any future shutdown path)."""
    _sessions.clear()


class MessageRouter:
    """Manages message queue and routing to appropriate handlers."""

    def __init__(
        self,
        console: Console,
        process_text_callback: Callable,
        media_manager: MediaManager,
        plugin_manager: PluginManager,
        egest_callback: Callable,
        config: dict,
        agent=None,
        debug: bool = True,
    ):
        """
        Initialize the message router.

        Args:
            console: Rich console for logging
            process_text_callback: Callback for processing text messages
            media_manager: MediaManager instance for managing media files
            plugin_manager: PluginManager instance for managing plugins
            egest_callback: Callback for sending responses to frontend
            config: Application configuration
            agent: Agent instance, used to encode images for the history
            debug: Whether to enable debug logging
        """
        self.console = console
        self.process_text_callback = process_text_callback
        self.media_manager = media_manager
        self.plugin_manager = plugin_manager
        self.egest_callback = egest_callback
        self.config = config
        self.agent = agent
        self.debug = debug

        self.queue: q.Queue = None
        self.queue_thread: threading.Thread = None
        self.thread_sleep = config.get("thread_sleep", 0.250)

    def start(self) -> None:
        """Start the message queue processing thread."""
        self.console.log("[green on white]Starting message queue thread...")
        self.queue = q.Queue()
        self.queue_thread = threading.Thread(
            target=self._message_queue_loop, daemon=True
        )
        self.queue_thread.start()

    def ingest(
        self,
        message: str,
        username: str,
        media: List[str] = None,
        thread_history: Optional[ThreadManager] = None,
        aux: Any = None,
        user_id: str = "",
        session_key=None,
    ) -> None:
        """
        Add a message to the processing queue.

        Queue item layout (positional tuple):
            (message, username, media, thread_history, aux, user_id, session_key)
        where `username` is the display name (used for LLM prompt templating),
        `user_id` is the stable user ID (used for per-user data) and
        `session_key` identifies the conversation session (Slack: channel).

        Args:
            message: The message text
            username: Display name of the sender
            media: List of media file paths
            thread_history: Thread history manager instance
            aux: Auxiliary data for routing response back to user
            user_id: Stable user ID for per-user data (e.g. Slack user ID)
            session_key: Conversation session key (e.g. Slack channel ID);
                None means the shared global session
        """
        if media is None:
            media = []

        self.queue.put(
            (message, username, media, thread_history, aux, user_id, session_key)
        )

    def _message_queue_loop(self) -> None:
        """
        Main queue processing loop.

        Nothing may escape this loop: if the thread dies, the process stays up
        but the bot silently stops answering.
        """
        while True:
            time.sleep(self.thread_sleep)

            if self.queue.empty():
                continue

            item = self.queue.get()
            try:
                self._process_queue_item(item)
            except Exception as e:
                self._handle_item_failure(item, e)

    def _expire_session_if_stale(self, session: Session) -> None:
        """Reset the session when its inactivity window has passed."""
        if (
            session.expires_at is not None
            and time.monotonic() > session.expires_at
        ):
            if self.debug:
                self.console.log(
                    f"[cyan on black]Session expired after "
                    f"{SESSION_TIMEOUT_SECONDS}s of inactivity "
                    f"(cleared {len(session.history)} prior messages)"
                )
            session.reset()

    def _store_turn(
        self,
        session: Session,
        message: str,
        inf_response: str,
        user_media_data_uris: list,
    ) -> str:
        """Store a conversation turn, restart the session timer and warn once
        when the history grows large. Returns the response to egest, which may
        carry the one-time large-history note.
        """
        user_msg = {"role": "user", "content": message}
        if user_media_data_uris:
            user_msg["media_data_uris"] = user_media_data_uris
        session.history.append(user_msg)
        session.history.append(
            {"role": "assistant", "content": inf_response}
        )
        session.expires_at = time.monotonic() + SESSION_TIMEOUT_SECONDS

        if self.debug:
            self.console.log(
                f"[cyan on black]Stored conversation turn; session "
                f"stays active for {SESSION_TIMEOUT_SECONDS}s. "
                f"History now has {len(session.history)} messages"
            )

        # One-time nudge when the session history approaches a large size
        history_chars = session.size_chars()
        if history_chars > HISTORY_WARN_CHARS and not session.warned:
            session.warned = True
            est_tokens = history_chars // 4000
            self.console.log(
                f"[yellow]Conversation history is large: "
                f"~{est_tokens}k tokens"
            )
            inf_response += (
                f"\n\n(Note: this conversation session is getting large "
                f"(~{est_tokens}k tokens of history). "
                f"Use /new to start a fresh session.)"
            )

        return inf_response

    def _handle_item_failure(self, item: tuple, error: Exception) -> None:
        """Last-resort handling for an item that failed outside its own guards."""
        _, _, incoming_media, _, aux, _, _ = item
        try:
            # markup=False: the error text may itself be what broke Rich markup
            self.console.log(f"Unhandled queue item error: {error!r}", markup=False)
            self.media_manager.cleanup_media_files(incoming_media or [])
            self.egest_callback(
                message="An error occurred processing your request.",
                media=[None],
                aux=aux,
            )
        except Exception as e:
            print(f"Failed to report queue item error: {e!r}")

    def _process_queue_item(self, item: tuple) -> None:
        """Route one queued message to a plugin or the LLM and send the reply."""
        self.console.rule("[white on purple]START QUEUE ITEM PROCESSING")

        (
            message,
            username,
            incoming_media,
            thread_history,
            aux,
            user_id,
            session_key,
        ) = item
        message = message.strip()

        # The conversation session for this message (Slack: its channel)
        session = get_session(session_key)

        # Handle ^ prefix: prepend last generated image to media list
        if message and message[0] == "^":
            message = message[1:].strip()

            # Check if last generated image exists
            from pathlib import Path

            last_image_path = Path(LAST_GENERATED_IMAGE_PATH)

            if last_image_path.is_file():
                # A copy, because incoming media is deleted after processing
                with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
                    copy_path = f.name
                shutil.copy(last_image_path, copy_path)

                # Prepend to media list (last image comes FIRST, user media AFTER)
                incoming_media = [copy_path] + (incoming_media or [])

                if self.debug:
                    self.console.log(
                        "[cyan on black]^ prefix: prepending last generated image to media"
                    )
            else:
                # Image doesn't exist - log warning but continue processing
                self.console.log(
                    "[yellow on black]^ prefix detected but no last generated image found"
                )

        # Check if plugin will need the most recent response (before the
        # session might expire and clear it)
        saved_most_recent_response = None
        if message.startswith("/"):
            parts = message.split(" ", 1)
            if len(parts) > 1 and parts[1].strip() == "+":
                # Plugin wants to use most recent response - save it first
                if session.history:
                    for msg in reversed(session.history):
                        if msg.get("role") == "assistant":
                            saved_most_recent_response = msg.get("content", "")
                            break

        # Messages continue the active session by default; it only resets when
        # it expires (or via /new, which a plugin handles).
        self._expire_session_if_stale(session)

        # Auto-route bare URLs to the appropriate plugin
        if not message.startswith("/"):
            bare_url = _is_bare_url(message)
            if bare_url:
                command = "yt" if _is_youtube_url(bare_url) else "summarize"
                # If that plugin is blacklisted, the agent gets the link instead
                if self.plugin_manager.has_plugin(command):
                    message = f"/{command} {bare_url}"
                if self.debug and message.startswith("/"):
                    self.console.log(
                        f"[cyan on black]Auto-routing bare URL to: {message.split()[0]}"
                    )

        if self.debug:
            self.console.log(
                "[white on purple]Dequeued message:\n",
                f"    [purple]|[/purple] '{message}'\n",
                f"    [purple]|[/purple] from user {user_id},\n",
                f"    [purple]|[/purple] with media {incoming_media},\n",
                f"    [purple]|[/purple] and aux {aux}",
            )

        # Convert incoming media to data URIs for conversation storage
        user_media_data_uris = []
        if incoming_media and self.agent:
            for media_path in incoming_media:
                data_uri = self.agent.llm.image_to_data_uri(media_path)
                if data_uri:
                    user_media_data_uris.append(data_uri)

        inf_response: str = ""
        outgoing_media_filename: Optional[str] = None
        skip_imagegen = True
        session_reset = False

        try:
            # Check if this is a plugin command
            if message.startswith("/"):
                plugin_name = message.split(" ")[0][1:]

                # Check if plugin arguments are just "+"
                # This means "use the most recent assistant response"
                parts = message.split(" ", 1)
                if len(parts) > 1 and parts[1].strip() == "+":
                    # Use the saved response from before history was cleared
                    if saved_most_recent_response:
                        message = f"{parts[0]} {saved_most_recent_response}"

                        if self.debug:
                            self.console.log(
                                "[cyan on black]Plugin + argument: using most recent assistant response"
                            )
                    else:
                        if self.debug:
                            self.console.log(
                                "[yellow on black]Plugin + argument used but no prior assistant response found"
                            )

                # Delegate to plugin processing callback
                (
                    inf_response,
                    outgoing_media_filename,
                    skip_imagegen,
                    plugin_meta,
                ) = self.plugin_manager.execute_plugin(
                    plugin_name=plugin_name,
                    message=message,
                    user_id=user_id,
                    media=incoming_media or [],
                    session_key=session_key,
                )

                # A plugin like /new resets the session itself; the router
                # must not store a turn for it afterwards.
                session_reset = bool(plugin_meta.get("session_reset"))

                # Capture source_content from plugin metadata for follow-up queries
                if plugin_meta.get("source_content"):
                    session.plugin_context = {
                        "source_content": plugin_meta["source_content"],
                        "type": plugin_meta.get("source_type", "unknown"),
                    }
                    if self.debug:
                        self.console.log(
                            f"[cyan on black]Captured plugin context "
                            f"({plugin_meta.get('source_type', 'unknown')}, "
                            f"{len(session.plugin_context['source_content'])} chars)"
                        )

                if self.debug:
                    self.console.log(
                        f"[white on green]Plugin returned {inf_response, outgoing_media_filename}."
                    )

            # Otherwise, process as regular text message
            else:
                inf_response, tool_images = self.process_text_callback(
                    message=message,
                    username=username,
                    user_id=user_id,
                    incoming_media=incoming_media,
                    aux=aux,
                    session=session,
                )

                # Use first tool-generated image if available
                outgoing_media_filename = (
                    tool_images[0] if tool_images else None
                )

            if outgoing_media_filename and self.debug:
                self.console.log(
                    f"[yellow]Media filename: {outgoing_media_filename}"
                )

        except Exception as e:
            self.console.log(f"[red]Error processing message: {e}")
            inf_response = "An error occurred processing your request."
            outgoing_media_filename = None

        finally:
            # Clean up incoming media files - they are no longer needed
            self.media_manager.cleanup_media_files(incoming_media)

        # Store the turn and restart the session timer, unless a plugin
        # (/new) reset the session and wants no turn stored.
        if session_reset:
            if self.debug:
                self.console.log(
                    "[cyan on black]Session reset by plugin; turn not stored"
                )
        else:
            inf_response = self._store_turn(
                session, message, inf_response, user_media_data_uris
            )

        # Always attempt to egest; protect the queue thread from frontend errors
        try:
            self.egest_callback(
                message=inf_response,
                media=[outgoing_media_filename]
                if outgoing_media_filename
                else [None],
                aux=aux,
            )
        except Exception as e:
            # egestMessage already handles errors, but double-guard here
            try:
                self.console.log(f"[red on white]Unhandled egest error: {e}")
            except Exception:
                pass

        if self.debug:
            self.console.log(
                "[white on purple]egested response:\n",
                f"    [purple]|[/purple] '{inf_response}'\n",
                f"    [purple]|[/purple] with media '{outgoing_media_filename}'",
            )

        self.console.rule("[white on purple]END QUEUE ITEM PROCESSING")
