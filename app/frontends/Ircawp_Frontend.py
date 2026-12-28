from __future__ import annotations
from typing import TYPE_CHECKING
import abc

if TYPE_CHECKING:
    from ircawp import Ircawp


class Ircawp_Frontend:
    def __init__(self, *, console, parent: Ircawp, config: dict):
        self.console = console
        self.parent = parent
        self.config = config
        self.console.log(f"Frontend config: {self.config}")
        pass

    @abc.abstractmethod
    def configure():
        pass

    @abc.abstractmethod
    def start():
        pass

    @abc.abstractmethod
    def ingestEvent(self, event, message, client, say, body):
        pass

    @abc.abstractmethod
    def egestEvent(self, message, media, aux=None):
        pass

    def get_user_id(self, aux) -> str | None:
        """
        Return the stable user ID for this aux payload, or None if the
        frontend can't provide one. Used to key per-user data (UserStore).
        """
        return None

    def get_session_key(self, aux) -> str | None:
        """
        Return the conversation-session key for this aux payload, or None for
        the shared global session. Frontends scope sessions by whatever
        grouping makes sense (Slack: the channel).
        """
        return None
