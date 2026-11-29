"""Message queue management and routing."""

import queue as q
import re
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


# Global conversation history for + prefix continuation
_conversation_history: list[dict] = []
# Structure: [
#     {"role": "user", "content": "text", "media_data_uris": ["data:image/..."]},
#     {"role": "assistant", "content": "text"},
# ]

# Source content from the most recent plugin (for + follow-up queries)
_plugin_context: dict | None = None
# Structure: {"source_content": "full text", "type": "yt_transcript" | "html"}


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
        backend=None,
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
            backend: Backend instance for accessing utilities like image conversion
            debug: Whether to enable debug logging
        """
        self.console = console
        self.process_text_callback = process_text_callback
        self.media_manager = media_manager
        self.plugin_manager = plugin_manager
        self.egest_callback = egest_callback
        self.config = config
        self.backend = backend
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
    ) -> None:
        """
        Add a message to the processing queue.

        Queue item layout (positional tuple):
            (message, username, media, thread_history, aux, user_id)
        where `username` is the display name (used for LLM prompt templating)
        and `user_id` is the stable user ID (used for per-user data).

        Args:
            message: The message text
            username: Display name of the sender
            media: List of media file paths
            thread_history: Thread history manager instance
            aux: Auxiliary data for routing response back to user
            user_id: Stable user ID for per-user data (e.g. Slack user ID)
        """
        if media is None:
            media = []

        self.queue.put((message, username, media, thread_history, aux, user_id))

    def _message_queue_loop(self) -> None:
        """
        Main queue processing loop.

        Continuously processes messages from the queue and routes them
        to appropriate handlers (plugins or text processing).
        """
        global _plugin_context

        while True:
            time.sleep(self.thread_sleep)

            if not self.queue.empty():
                self.console.rule("[white on purple]START QUEUE ITEM PROCESSING")

                # Get message from queue
                (
                    message,
                    username,
                    incoming_media,
                    thread_history,
                    aux,
                    user_id,
                ) = self.queue.get()
                message = message.strip()

                # Handle ^ prefix: prepend last generated image to media list
                if message and message[0] == "^":
                    message = message[1:].strip()

                    # Check if last generated image exists
                    from pathlib import Path

                    last_image_path = Path(LAST_GENERATED_IMAGE_PATH)

                    if last_image_path.is_file():
                        # Prepend to media list (last image comes FIRST, user media AFTER)
                        incoming_media = [str(last_image_path)] + (incoming_media or [])

                        if self.debug:
                            self.console.log(
                                "[cyan on black]^ prefix: prepending last generated image to media"
                            )
                    else:
                        # Image doesn't exist - log warning but continue processing
                        self.console.log(
                            "[yellow on black]^ prefix detected but no last generated image found"
                        )

                # Check if plugin will need the most recent response (before we clear history)
                saved_most_recent_response = None
                if message.startswith("/"):
                    parts = message.split(" ", 1)
                    if len(parts) > 1 and parts[1].strip() == "+":
                        # Plugin wants to use most recent response - save it before clearing
                        if _conversation_history:
                            for msg in reversed(_conversation_history):
                                if msg.get("role") == "assistant":
                                    saved_most_recent_response = msg.get("content", "")
                                    break

                # Handle + prefix: continue previous conversation
                continue_conversation = False
                if message and message[0] == "+":
                    message = message[1:].strip()
                    continue_conversation = True

                    if self.debug:
                        self.console.log(
                            f"[cyan on black]+ prefix: continuing conversation with "
                            f"{len(_conversation_history)} prior messages"
                        )
                else:
                    # Clear conversation when user doesn't use + (starting fresh)
                    if _conversation_history:  # Only log if there was history
                        if self.debug:
                            self.console.log(
                                f"[cyan on black]Starting fresh conversation "
                                f"(cleared {len(_conversation_history)} prior messages)"
                            )
                        _conversation_history.clear()
                    # Also clear plugin context on fresh session
                    if _plugin_context:
                        if self.debug:
                            self.console.log(
                                "[cyan on black]Cleared plugin context (fresh session)"
                            )
                        _plugin_context = None

                # Auto-route bare URLs to the appropriate plugin
                if not message.startswith("/"):
                    bare_url = _is_bare_url(message)
                    if bare_url:
                        if _is_youtube_url(bare_url):
                            message = f"/yt {bare_url}"
                        else:
                            message = f"/summarize {bare_url}"
                        if self.debug:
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
                if incoming_media and self.backend:
                    for media_path in incoming_media:
                        data_uri = self.backend._image_to_data_uri(media_path)
                        if data_uri:
                            user_media_data_uris.append(data_uri)

                inf_response: str = ""
                outgoing_media_filename: Optional[str] = None
                skip_imagegen = True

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
                        )

                        # Capture source_content from plugin metadata for follow-up queries
                        if plugin_meta.get("source_content"):
                            _plugin_context = {
                                "source_content": plugin_meta["source_content"],
                                "type": plugin_meta.get("source_type", "unknown"),
                            }
                            if self.debug:
                                self.console.log(
                                    f"[cyan on black]Captured plugin context "
                                    f"({plugin_meta.get('source_type', 'unknown')}, "
                                    f"{len(_plugin_context['source_content'])} chars)"
                                )

                        if self.debug:
                            self.console.log(
                                f"[white on green]Plugin returned {inf_response, outgoing_media_filename}."
                            )

                    # Otherwise, process as regular text message
                    else:
                        # NOTE: the text/LLM path uses the display name for
                        # {username} prompt templating (runInference). The
                        # stable user_id is reserved for the plugin path.
                        inf_response, tool_images = self.process_text_callback(
                            message=message,
                            user_id=username,
                            incoming_media=incoming_media,
                            aux=aux,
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

                # Always store conversation turn (fresh start or continuation)
                # Store user message
                user_msg = {"role": "user", "content": message}
                if user_media_data_uris:
                    user_msg["media_data_uris"] = user_media_data_uris
                _conversation_history.append(user_msg)

                # Store assistant response
                _conversation_history.append(
                    {"role": "assistant", "content": inf_response}
                )

                if self.debug:
                    conv_type = (
                        "continuing" if continue_conversation else "starting new"
                    )
                    self.console.log(
                        f"[cyan on black]Stored conversation turn ({conv_type}). "
                        f"History now has {len(_conversation_history)} messages"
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
