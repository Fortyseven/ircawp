"""
Get the bot's uptime and stats.
"""

from datetime import datetime
from app.agent import Agent
from app.media_backends.MediaBackend import MediaBackend
from .__PluginBase import PluginBase


START_TIME = datetime.now()


def uptime(
    prompt: str,
    media: list,
    agent: Agent,
    media_backend: MediaBackend = None,
) -> tuple[str, str, bool]:
    now = datetime.now()
    uptime = now - START_TIME

    uptime = str(uptime).split(".")[0]
    start_time = START_TIME.strftime("%Y-%m-%d %H:%M:%S")

    return (
        f"""
    📊 STATS:
    - *Uptime:* {uptime}
    - *Last started:* {start_time}
    - *Current model:* {agent.model}
    - *Last query time:* {agent.last_query_time or "None yet"}
    - *Last imagegen_prompt:* `{media_backend.last_imagegen_prompt or "None"}`
    """.strip(),
        "",
        True,
        {},
    )


plugin = PluginBase(
    name="Uptime",
    description="Get the bot's uptime and stats.",
    triggers=["uptime", "stats"],
    system_prompt="",
    emoji_prefix="",
    msg_empty_query="No prompt provided",
    msg_exception_prefix="UPTIME PROBLEMS",
    main=uptime,
    use_imagegen=False,
    prompt_required=False,
)
