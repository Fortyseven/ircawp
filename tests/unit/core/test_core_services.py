import queue
from pathlib import Path
import pytest

from app.core import message_router
from app.core.message_router import MessageRouter
from app.core.plugin_manager import PluginManager
from app.core.media_manager import MediaManager

pytestmark = pytest.mark.unit


# Helpers -------------------------------------------------------------


def process_once(router: MessageRouter):
    """Process exactly one message from the router queue (no infinite loop)."""
    if router.queue.empty():
        return

    (
        message,
        username,
        incoming_media,
        thread_history,
        aux,
        user_id,
        session_key,
    ) = router.queue.get()
    message = message.strip()

    inf_response = ""
    outgoing_media_filename = None

    try:
        if message.startswith("/"):
            plugin_name = message.split(" ")[0][1:]
            inf_response, outgoing_media_filename, _, _ = (
                router.plugin_manager.execute_plugin(
                    plugin_name=plugin_name,
                    message=message,
                    user_id=user_id,
                    media=incoming_media,
                    session_key=session_key,
                )
            )
        else:
            inf_response, tool_images = router.process_text_callback(
                message=message,
                username=username,
                user_id=user_id,
                incoming_media=incoming_media,
                aux=aux,
                session=None,
            )
            outgoing_media_filename = tool_images[0] if tool_images else None
    finally:
        router.media_manager.cleanup_media_files(incoming_media)

    router.egest_callback(
        message=inf_response,
        media=[outgoing_media_filename] if outgoing_media_filename else [None],
        aux=aux,
    )


# MediaManager -------------------------------------------------------


def test_media_manager_validate_and_exists(tmp_path, mock_console):
    mgr = MediaManager(console=mock_console, media_dir=str(tmp_path))
    existing = tmp_path / "ok.txt"
    existing.write_text("hi")

    valid = mgr.validate_media_files([str(existing), "/nope/missing.txt", None])
    assert valid == [str(existing)]
    assert mgr.media_exists(str(existing)) is True
    assert mgr.media_exists("/nope/missing.txt") is False


def test_media_manager_cleanup(tmp_path, mock_console):
    mgr = MediaManager(console=mock_console, media_dir=str(tmp_path))
    file_path = tmp_path / "delete_me.txt"
    file_path.write_text("bye")

    mgr.cleanup_media_files([str(file_path)])
    assert file_path.exists() is False


# PluginManager ------------------------------------------------------


def test_plugin_manager_execute(
    clean_plugin_registry, mock_plugin, mock_console, mock_agent
):
    clean_plugin_registry["test"] = mock_plugin
    mgr = PluginManager(
        console=mock_console, agent=mock_agent, imagegen=None, debug=True
    )
    mgr.plugins = clean_plugin_registry

    resp, media, skip, meta = mgr.execute_plugin("test", "/test hello", "user1")
    assert resp == "Test response"
    assert media == ""
    assert skip is True
    assert meta == {}
    mock_plugin.execute.assert_called_once()
    args, kwargs = mock_plugin.execute.call_args
    assert kwargs["query"] == "hello"


def test_plugin_manager_not_found(mock_console, mock_agent):
    mgr = PluginManager(
        console=mock_console, agent=mock_agent, imagegen=None, debug=True
    )
    mgr.plugins = {}
    resp, media, skip, meta = mgr.execute_plugin("missing", "/missing hi", "user")
    assert resp == "Plugin missing not found."
    assert media is None
    assert skip is True
    assert meta == {}


def test_plugin_manager_has_and_get(
    clean_plugin_registry, mock_plugin, mock_console, mock_agent
):
    clean_plugin_registry["plug"] = mock_plugin
    mgr = PluginManager(
        console=mock_console, agent=mock_agent, imagegen=None, debug=False
    )
    mgr.plugins = clean_plugin_registry

    assert mgr.has_plugin("plug") is True
    assert mgr.has_plugin("nope") is False
    assert mgr.get_plugin("plug") is mock_plugin


# MessageRouter ------------------------------------------------------


def test_message_router_text_path(mock_console, mock_agent):
    responses = []
    cleaned = []

    def process_text(
        message, username=None, user_id=None, incoming_media=None, aux=None, session=None
    ):
        cleaned.append((message, user_id, incoming_media, aux))
        return "ok", []

    def egest(message, media, aux):
        responses.append((message, media, aux))

    def cleanup(media_paths):
        cleaned.append(tuple(media_paths))

    plugin_mgr = PluginManager(console=mock_console, agent=mock_agent, debug=False)
    plugin_mgr.plugins = {}

    router = MessageRouter(
        console=mock_console,
        process_text_callback=process_text,
        plugin_manager=plugin_mgr,
        media_manager=MediaManager(console=mock_console, media_dir="/tmp"),
        egest_callback=egest,
        config={"thread_sleep": 0},
        debug=False,
    )
    router.queue = queue.Queue()
    router.queue.put((" hello ", "user1", [], None, {"aux": 1}, "U1", None))

    process_once(router)

    assert responses == [("ok", [None], {"aux": 1})]
    assert cleaned[0][0] == "hello"  # stripped


def test_message_router_plugin_path(
    mock_console, mock_plugin, clean_plugin_registry, mock_agent
):
    responses = []

    def process_text(**kwargs):
        raise AssertionError("should not hit text path")

    def egest(message, media, aux):
        responses.append((message, media, aux))

    def cleanup(media_paths):
        assert media_paths == []

    clean_plugin_registry["plug"] = mock_plugin
    plugin_mgr = PluginManager(console=mock_console, agent=mock_agent, debug=False)
    plugin_mgr.plugins = clean_plugin_registry

    router = MessageRouter(
        console=mock_console,
        process_text_callback=process_text,
        plugin_manager=plugin_mgr,
        media_manager=MediaManager(console=mock_console, media_dir="/tmp"),
        egest_callback=egest,
        config={"thread_sleep": 0},
        debug=False,
    )
    router.queue = queue.Queue()
    router.queue.put(("/plug hi", "u1", [], None, None, "U1", None))

    process_once(router)

    assert responses == [("Test response", [None], None)]


def test_plugin_manager_resolves_aliases(
    clean_plugin_registry, mock_plugin, mock_console, mock_agent
):
    mock_plugin.triggers = ["yt", "youtube"]
    clean_plugin_registry["yt"] = mock_plugin
    mgr = PluginManager(console=mock_console, agent=mock_agent, debug=False)
    mgr.plugins = clean_plugin_registry

    assert mgr.resolve_name("YouTube") == "yt"
    assert mgr.resolve_name("nope") is None
    assert mgr.execute_plugin("youtube", "/youtube x", "u")[0] == "Test response"


def test_message_router_survives_a_failing_item(mock_console, mock_agent):
    """A dead worker thread would leave the bot running but silent."""
    replies = queue.Queue()
    mock_agent.llm.image_to_data_uri.side_effect = RuntimeError("[/b] bad image")
    plugin_mgr = PluginManager(console=mock_console, agent=mock_agent, debug=False)

    router = MessageRouter(
        console=mock_console,
        process_text_callback=lambda **kwargs: ("ok", []),
        plugin_manager=plugin_mgr,
        media_manager=MediaManager(console=mock_console, media_dir="/tmp"),
        egest_callback=lambda message, media, aux: replies.put(message),
        config={"thread_sleep": 0.01},
        agent=mock_agent,
        debug=False,
    )
    router.start()

    router.ingest("look", "bob", media=["/nonexistent.png"])
    assert "error occurred" in replies.get(timeout=5)
    router.ingest("hello", "bob")
    assert replies.get(timeout=5) == "ok"


def test_last_image_prefix_works_repeatedly(tmp_path, mock_console, monkeypatch):
    last_image = tmp_path / "last.png"
    last_image.write_bytes(b"image")
    monkeypatch.setattr(message_router, "LAST_GENERATED_IMAGE_PATH", str(last_image))
    seen = []

    def process_text(message, username, user_id, incoming_media, aux, session=None):
        seen.append((message, Path(incoming_media[0]).read_bytes(), incoming_media[0]))
        return "ok", []

    router = MessageRouter(
        console=mock_console,
        process_text_callback=process_text,
        plugin_manager=None,
        media_manager=MediaManager(console=mock_console, media_dir=str(tmp_path)),
        egest_callback=lambda **kwargs: None,
        config={},
    )
    for _ in range(2):
        router._process_queue_item(("^ describe this", "Ann", [], None, None, "U1", None))

    assert [(message, data) for message, data, _ in seen] == [
        ("describe this", b"image")
    ] * 2
    assert last_image.exists()
    assert not any(Path(path).exists() for _, _, path in seen)  # copies are cleaned up


# Plugin blacklist ---------------------------------------------------


@pytest.fixture
def blacklisted_manager(clean_plugin_registry, mock_console, mock_agent):
    """Real plugins, loaded with a blacklist that includes a typo."""
    mock_agent.config = {
        "llm": {"plugin_blacklist": ["/Summarize", "help", "nwes"]}
    }
    manager = PluginManager(console=mock_console, agent=mock_agent, debug=False)
    manager.load_plugins()
    return manager


def test_blacklisted_plugins_are_not_loaded(blacklisted_manager, mock_console):
    for command in ("summarize", "help", "?"):  # "?" is an alias of help
        assert not blacklisted_manager.has_plugin(command)
    assert blacklisted_manager.has_plugin("8ball")
    assert "no plugin named 'nwes'" in mock_console.get_output()


@pytest.mark.parametrize(
    "url, goes_to_agent",
    [("https://example.com", True), ("https://youtu.be/dQw4w9WgXcQ", False)],
)
def test_bare_link_goes_to_agent_if_its_plugin_is_blacklisted(
    blacklisted_manager, mock_console, tmp_path, monkeypatch, url, goes_to_agent
):
    to_agent, to_plugin = [], []
    monkeypatch.setattr(
        blacklisted_manager,
        "execute_plugin",
        lambda **kwargs: to_plugin.append(kwargs["message"]) or ("ok", None, True, {}),
    )
    router = MessageRouter(
        console=mock_console,
        process_text_callback=lambda **kwargs: (
            to_agent.append(kwargs["message"]) or "ok",
            [],
        ),
        plugin_manager=blacklisted_manager,
        media_manager=MediaManager(console=mock_console, media_dir=str(tmp_path)),
        egest_callback=lambda **kwargs: None,
        config={},
    )
    router._process_queue_item((url, "Ann", [], None, None, "U1", None))

    assert to_agent == ([url] if goes_to_agent else [])
    assert to_plugin == ([] if goes_to_agent else [f"/yt {url}"])
