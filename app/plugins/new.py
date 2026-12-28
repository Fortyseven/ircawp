from typing import List, Tuple

from app.core import message_router

from .__PluginBase import PluginBase


def new(
    prompt: str,
    media: List[str],
    agent,
    media_backend,
    session_key=None,
) -> Tuple[str, str, bool, dict]:
    """Reset the conversation session for the caller (e.g. its Slack channel).

    Args:
        prompt: unused
        media: unused
        agent: unused
        media_backend: unused
        session_key: conversation session to reset, provided by the router
            (e.g. the Slack channel ID); None resets the shared session

    Returns:
        Tuple of (response, media, skip_imagegen, metadata)
    """
    message_router.reset_session(session_key)
    return "Started a new session.", "", True, {"session_reset": True}


plugin = PluginBase(
    name="New session",
    description="Start a new conversation session for this channel.",
    triggers=["new"],
    group="system",
    system_prompt="",
    emoji_prefix="",
    msg_empty_query="No prompt provided",
    msg_exception_prefix="NEW SESSION PROBLEMS",
    main=new,
    use_imagegen=False,
    prompt_required=False,
)