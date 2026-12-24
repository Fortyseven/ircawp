"""
Helpers for per-user preferences stored in the UserStore.

The UserStore (app/core/user_store.py) is the raw key/value layer; this
module holds the higher-level, namespaced behaviors shared by plugins —
currently the shared default location used by /weather, /forecast,
/airquality, and /weathermap.
"""

# Shared default location. Deliberately NOT namespaced per plugin
# (e.g. "weather.home"): home location is an attribute of the user, and all
# location-based plugins read the same key.
LOCATION_KEY = "globals.location"

# Preferences the agent is told about, as {key: label}. Add new user-wide
# settings here; anything not listed stays out of the prompt.
AGENT_VISIBLE_PREFS = {
    LOCATION_KEY: "Location",
}
MAX_PREF_CHARS = 200


def user_profile(user_store, user_id: str) -> dict[str, str]:
    """Return a user's agent-visible preferences as {label: value}."""
    if not user_store or not user_id:
        return {}
    profile = {}
    for key, label in AGENT_VISIBLE_PREFS.items():
        # Users type these values, so keep each to one short line in the prompt
        value = " ".join((user_store.get(user_id, key) or "").split())
        if value:
            profile[label] = value[:MAX_PREF_CHARS]
    return profile


def no_location_message(plugin: str) -> str:
    """Friendly guidance shown when a location plugin gets no location."""
    return (
        "No location provided. Set a default with "
        f"`/{plugin} --set-default <place>` "
        f"(e.g. `/{plugin} --set-default Portland, OR`), "
        f"or pass a location: `/{plugin} Paris`."
    )


def resolve_location(
    query: str,
    user_id: str,
    user_store,
    console=None,
    plugin: str = "weather",
) -> tuple[str, tuple | None]:
    """
    Apply shared default-location handling to a location plugin's query.

    Handles, in order:
      - `--set-default <place>`: saves <place> under globals.location and
        returns a confirmation response.
      - `--clear-default`: removes globals.location and returns a response.
      - empty query: falls back to the stored default location if set,
        otherwise returns a guidance response.

    Args:
        query: The plugin query text (after the /command prefix)
        user_id: Stable user ID (e.g. Slack user ID)
        user_store: The app's UserStore (or None if unavailable)
        console: Optional Rich console for logging
        plugin: Plugin trigger name, used in usage/help text

    Returns:
        (query, early_response):
          - If early_response is not None: return it from the plugin as-is
            (the query element is meaningless in that case).
          - Otherwise: proceed with the (possibly defaulted) query.
    """
    if user_store and user_id:
        if query.startswith("--set-default"):
            value = query[len("--set-default"):].strip()
            if not value:
                return (
                    query,
                    (
                        f"Usage: `/{plugin} --set-default <location>` "
                        f"(e.g. `/{plugin} --set-default Portland, OR`)",
                        "",
                        True,
                        {},
                    ),
                )
            user_store.set(user_id, LOCATION_KEY, value)
            return query, (f"📍 Default location set to: {value}", "", True, {})

        if query.startswith("--clear-default"):
            if user_store.delete(user_id, LOCATION_KEY):
                return query, ("📍 Default location cleared.", "", True, {})
            return query, ("No default location was set.", "", True, {})

    if not query.strip():
        home = (
            user_store.get(user_id, LOCATION_KEY) if user_store and user_id else None
        )
        if not home:
            return query, (no_location_message(plugin), "", True, {})
        if console:
            console.log(f"[cyan]No location given; using default: {home}")
        return home, None

    return query, None
