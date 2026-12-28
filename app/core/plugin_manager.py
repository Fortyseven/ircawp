"""Plugin discovery, loading, and execution."""

from typing import Dict, Optional, Tuple, List, Any
from rich.console import Console

import app.plugins as plugins
from app.plugins import PLUGINS


class PluginManager:
    """Manages plugin lifecycle: discovery, loading, and execution."""

    def __init__(
        self, console: Console, agent: Any, imagegen: Any = None, debug: bool = True
    ):
        """
        Initialize the plugin manager.

        Args:
            console: Rich console for logging
            agent: The Agent, passed to plugins
            imagegen: The image generation backend instance (optional)
            debug: Whether to enable debug logging
        """
        self.console = console
        self.agent = agent
        self.imagegen = imagegen
        self.debug = debug
        self.plugins: Dict = {}

    def load_plugins(self) -> None:
        """Load all available plugins, except those in `llm.plugin_blacklist`."""
        llm_config = self.agent.config.get("llm") or {}
        plugins.load(self.console, llm_config.get("plugin_blacklist"))
        self.plugins = PLUGINS
        self.console.log(f"[green]Loaded {len(self.plugins)} plugins")

    def resolve_name(self, name: str) -> Optional[str]:
        """
        Map a command name or trigger alias to its registered plugin name.

        Plugins are registered by module filename; that name wins over any
        alias another plugin declares in `triggers`.
        """
        name = name.lower()
        if name in self.plugins:
            return name
        for plugin_name, plugin in self.plugins.items():
            if name in plugin.triggers:
                return plugin_name
        return None

    def get_plugin(self, name: str) -> Optional[Any]:
        """
        Get a plugin by name.

        Args:
            name: The plugin name

        Returns:
            The plugin instance, or None if not found
        """
        return self.plugins.get(self.resolve_name(name))

    def has_plugin(self, name: str) -> bool:
        """
        Check if a plugin exists.

        Args:
            name: The plugin name

        Returns:
            True if plugin exists, False otherwise
        """
        return self.resolve_name(name) is not None

    def execute_plugin(
        self,
        plugin_name: str,
        message: str,
        user_id: str,
        media: List[str] = None,
        session_key=None,
    ) -> Tuple[str, Optional[str], bool, dict]:
        """
        Execute a plugin with the given parameters.

        Args:
            plugin_name: Name of the plugin to execute
            message: The message text (with plugin command removed)
            user_id: The user ID who triggered the plugin
            media: List of media file paths
            session_key: Conversation session key (e.g. Slack channel ID);
                forwarded to plugins that declare a `session_key` parameter

        Returns:
            Tuple of (response_text, media_filename, skip_imagegen, metadata)
        """
        resolved_name = self.resolve_name(plugin_name)

        if resolved_name is None:
            return f"Plugin {plugin_name.lower()} not found.", None, True, {}

        plugin_name = resolved_name

        self.console.log(f"[white on green]Processing plugin: {plugin_name}")

        # Remove the plugin command (the leading token) from the message
        parts = message.split(" ", 1)
        clean_message = parts[1].strip() if len(parts) > 1 else ""

        if media is None:
            media = []

        # Execute the plugin (user_id is the stable ID for per-user data)
        response, outgoing_media, skip_imagegen, meta = self.plugins[
            plugin_name
        ].execute(
            query=clean_message,
            agent=self.agent,
            media=media,
            media_backend=self.imagegen,
            user_id=user_id,
            session_key=session_key,
        )

        if self.debug:
            self.console.log(
                f"[black on green]Plugin response: {response[0:10] if response else 'None'}, "
                f"media: {outgoing_media}, skip_imagegen: {skip_imagegen}"
            )

        return response, outgoing_media, skip_imagegen, meta

    def is_plugin_command(self, message: str) -> bool:
        """
        Check if a message is a plugin command.

        Args:
            message: The message to check

        Returns:
            True if message starts with '/' and matches a plugin name
        """
        if not message.startswith("/"):
            return False

        plugin_name = message.split(" ")[0][1:].lower()
        return self.has_plugin(plugin_name)

    def get_plugin_name_from_message(self, message: str) -> Optional[str]:
        """
        Extract plugin name from a message.

        Args:
            message: The message to parse

        Returns:
            Plugin name if found, None otherwise
        """
        if not message.startswith("/"):
            return None

        plugin_name = message.split(" ")[0][1:].lower()
        return self.resolve_name(plugin_name)
