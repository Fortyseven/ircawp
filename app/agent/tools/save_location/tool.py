"""Saves the user's default location, like `/weather --set-default`."""

from app.lib.prefs import LOCATION_KEY, MAX_PREF_CHARS

from ..ToolBase import tool


def _store(agent):
    return getattr(agent.parent, "user_store", None)


@tool(
    name="save_location",
    description=(
        "Save, change or forget where the user lives, for weather and other local "
        "questions. Only use it when the user clearly asks you to remember, change or "
        "forget their location. Mentioning a place, or asking about one, is not asking."
    ),
    expertise_areas=["user-settings"],
    requires=lambda agent, media_backend: _store(agent) is not None,
)
def save_location(location: str, agent=None, user_id: str = "") -> str:
    """
    Save the user's location.

    Args:
        location: City and region or country, e.g. "Portland, OR"; empty to forget it
    """
    if not user_id:
        return "Error: can't tell which user this is, so nothing was saved."
    location = " ".join(location.split())
    if len(location) > MAX_PREF_CHARS:
        return "Error: that's too long to be a location. Nothing was saved."
    if not location:
        removed = _store(agent).delete(user_id, LOCATION_KEY)
        return "Location forgotten." if removed else "No location was saved."
    _store(agent).set(user_id, LOCATION_KEY, location)
    return f"Saved. The user's location is now {location}."
