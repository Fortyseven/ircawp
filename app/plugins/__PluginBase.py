import inspect
from typing import Optional
from app.agent import Agent
from app.media_backends.MediaBackend import MediaBackend


class PluginBase:
    def __init__(
        self,
        name: str = "Unnamed Ask Plugin",
        description: str = "Ask a question or ask for advice.",
        triggers: list[str] = [],
        group: str = "ask",
        system_prompt: str = "",
        emoji_prefix: str = "",
        msg_empty_query: str = "No question provided",
        msg_exception_prefix: Optional[str] = "GENERIC PROBLEMS",
        prompt_required: bool = True,
        media_required: bool = False,
        use_imagegen: bool = False,
        agent: Agent | None = None,
        media_backend: MediaBackend | None = None,
        init=None,
        main=None,
    ):
        self.system_prompt = system_prompt
        self.emoji_prefix = emoji_prefix
        self.msg_empty_query = msg_empty_query
        self.msg_exception_prefix = msg_exception_prefix
        self.name = name
        self.description = description
        self.triggers = triggers
        self.group = group
        self.use_imagegen = use_imagegen
        self.prompt_required = prompt_required
        self.media_required = media_required
        self.agent: Agent = agent
        self.media_backend: MediaBackend = media_backend
        self.setMain(main)

        if init:
            init(self.agent)

    def setMain(self, main):
        self.main = main

    def execute(
        self,
        query: str,
        media: list,
        agent: Agent,
        media_backend: MediaBackend | None = None,
        user_id: str = "",
        session_key=None,
    ) -> tuple[str, str | dict, bool, dict]:
        agent.console.log("[black on green]= PluginBase execute: ", query, media)
        if self.media_required and not media:
            return "Media required for this plugin.", "", True, {}

        if not query.strip() and self.prompt_required:
            return self.msg_empty_query, "", True, {}
        try:
            media_return = ""

            response, outgoing_media, skip_imagegen, meta = self._call_main(
                query, media, agent, media_backend, user_id, session_key
            )

            if outgoing_media and isinstance(outgoing_media, str):
                media_return = outgoing_media

            return (response, media_return, skip_imagegen, meta)
        except Exception as e:
            return (f"{self.msg_exception_prefix}: {e}", "", True, {})

    def _call_main(
        self,
        query: str,
        media: list,
        agent: Agent,
        media_backend: MediaBackend | None,
        user_id: str,
        session_key=None,
    ):
        """
        Call the plugin's main, passing user_id and session_key only if it
        accepts them.

        Existing plugins use the 4-arg signature (query, media, agent,
        media_backend); plugins that need per-user data opt in by adding a
        user_id parameter, and plugins that need conversation-session context
        (like /new) opt in with a session_key parameter (or **kwargs).
        """
        params = inspect.signature(self.main).parameters

        def accepts(name: str) -> bool:
            return name in params or any(
                p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
            )

        kwargs = {}
        if accepts("user_id"):
            kwargs["user_id"] = user_id
        if accepts("session_key"):
            kwargs["session_key"] = session_key

        if kwargs:
            return self.main(query, media, agent, media_backend, **kwargs)
        return self.main(query, media, agent, media_backend)
