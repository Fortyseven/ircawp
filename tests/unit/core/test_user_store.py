"""Unit tests for the per-user SQLite key/value store (UserStore)."""

import sqlite3
import threading

import pytest

from app.core.user_store import UserStore


@pytest.fixture
def store(tmp_path):
    """UserStore backed by a throwaway DB in the temp dir."""
    return UserStore(str(tmp_path / "test.db"))


def test_set_and_get_roundtrip(store):
    store.set("U123", "weather.home", "Portland, OR")
    assert store.get("U123", "weather.home") == "Portland, OR"


def test_get_missing_key_returns_default(store):
    assert store.get("U123", "missing") is None
    assert store.get("U123", "missing", "fallback") == "fallback"


def test_get_is_scoped_per_user(store):
    store.set("U123", "weather.home", "Portland, OR")
    store.set("U456", "weather.home", "London, UK")
    assert store.get("U123", "weather.home") == "Portland, OR"
    assert store.get("U456", "weather.home") == "London, UK"
    assert store.get("U789", "weather.home") is None


def test_set_overwrites_existing_value_and_timestamp(store):
    store.set("U123", "weather.home", "Portland, OR")

    # Force a known past timestamp so the overwrite is observable
    conn = sqlite3.connect(store.db_path)
    try:
        conn.execute(
            "UPDATE user_kv SET updated_at = '2000-01-01 00:00:00' "
            "WHERE user_id = 'U123' AND key = 'weather.home'"
        )
        conn.commit()
    finally:
        conn.close()

    store.set("U123", "weather.home", "Seattle, WA")

    conn = sqlite3.connect(store.db_path)
    try:
        row = conn.execute(
            "SELECT value, updated_at FROM user_kv WHERE user_id = ? AND key = ?",
            ("U123", "weather.home"),
        ).fetchone()
    finally:
        conn.close()

    assert row[0] == "Seattle, WA"
    assert row[1] != "2000-01-01 00:00:00"


def test_delete_removes_existing_key(store):
    store.set("U123", "weather.home", "Portland, OR")
    assert store.delete("U123", "weather.home") is True
    assert store.get("U123", "weather.home") is None


def test_delete_missing_key_returns_false(store):
    assert store.delete("U123", "never.set") is False
    assert store.delete("unknown-user", "weather.home") is False


def test_keys_lists_only_that_users_keys(store):
    store.set("U123", "weather.home", "Portland, OR")
    store.set("U123", "units", "imperial")
    store.set("U456", "weather.home", "London, UK")

    assert store.keys("U123") == ["units", "weather.home"]
    assert store.keys("U456") == ["weather.home"]
    assert store.keys("nobody") == []


def test_data_persists_across_instances(tmp_path):
    db_path = str(tmp_path / "persist.db")

    first = UserStore(db_path)
    first.set("U123", "weather.home", "Portland, OR")

    second = UserStore(db_path)
    assert second.get("U123", "weather.home") == "Portland, OR"


def test_creates_parent_directory(tmp_path):
    db_path = str(tmp_path / "nested" / "deeper" / "ircawp.db")
    store = UserStore(db_path)
    store.set("U123", "k", "v")
    assert store.get("U123", "k") == "v"


def test_concurrent_writes_and_reads(tmp_path):
    """Light smoke test: a few threads hammering set/get concurrently.

    Validates the per-operation connection design (no shared connections,
    no 'database is locked' failures under mild concurrency).
    """
    store = UserStore(str(tmp_path / "concurrent.db"))
    errors = []

    def worker(uid):
        try:
            for i in range(25):
                store.set(uid, "counter", f"{uid}-{i}")
                value = store.get(uid, "counter")
                assert value is not None and value.startswith(uid)
        except Exception as e:  # pragma: no cover - test failure path
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(f"U{i}",)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    for i in range(4):
        assert store.get(f"U{i}", "counter") == f"U{i}-24"


def test_user_profile_only_has_visible_prefs(tmp_path):
    from app.core.user_store import UserStore
    from app.lib.prefs import LOCATION_KEY, user_profile

    store = UserStore(str(tmp_path / "t.db"))
    store.set("U1", LOCATION_KEY, "Portland,\n\n## OR")
    store.set("U1", "img.secret", "hidden")

    assert user_profile(store, "U1") == {"Location": "Portland, ## OR"}
    assert user_profile(store, "U2") == {}
    assert user_profile(None, "U1") == {}
