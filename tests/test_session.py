"""
Tests for Phase 2: Session lifecycle.

Verifies that sessions can be created without a browser, have security
tokens, manage multiple connections, handle graceful no-connection
operation, and can be destroyed.
"""

import queue
import threading
import time
from unittest.mock import MagicMock

from pgwidgets.sync.application import Application, Session
from pgwidgets.sync.widget import build_widget_class
from pgwidgets.defs import WIDGETS


def _make_app(**kwargs):
    """Create an Application without starting servers."""
    app = Application.__new__(Application)
    app._host = "127.0.0.1"
    app._ws_port = 9500
    app._http_port = 9501
    app._use_http_server = False
    app._concurrency = kwargs.get("concurrency", "concurrent")
    app._max_sessions = None
    app._sessions = {}
    app._next_session_id = 1
    app._session_lock = threading.Lock()
    app._on_connect = None
    app._on_disconnect = None
    app._cb_queue = None
    app._loop = None
    app._thread = None
    app._session_semaphore = None
    app._widget_classes = {}

    import logging
    logger = logging.getLogger("pgwidgets.test")
    logger.addHandler(logging.NullHandler())
    app._logger = logger

    return app


class TestSessionCreation:
    """Test creating sessions without a browser."""

    def test_create_session_no_browser(self):
        app = _make_app()
        session = app.create_session()
        assert session is not None
        assert session.id == 1
        assert session.app is app

    def test_create_session_auto_id(self):
        app = _make_app()
        s1 = app.create_session()
        s2 = app.create_session()
        assert s1.id == 1
        assert s2.id == 2

    def test_create_session_auto_id_skips_existing(self):
        # Mirrors the Ginga pgw Application pattern: a default session is
        # created with an explicit id, then more are auto-allocated.  An
        # auto-allocated id must not collide with / silently overwrite the
        # explicitly-created one.
        app = _make_app()
        default = app.create_session(session_id=1)
        extra = app.create_session()        # auto-allocated
        assert extra.id != default.id
        assert app._sessions[default.id] is default   # not overwritten
        assert app._sessions[extra.id] is extra

    def test_create_session_explicit_id(self):
        app = _make_app()
        s = app.create_session(session_id="my-session")
        assert s.id == "my-session"

    def test_create_session_duplicate_id_raises(self):
        app = _make_app()
        app.create_session(session_id="dup")
        try:
            app.create_session(session_id="dup")
            assert False, "Should have raised ValueError"
        except ValueError as e:
            assert "dup" in str(e)

    def test_create_session_registered_in_app(self):
        app = _make_app()
        s = app.create_session()
        assert s.id in app._sessions
        assert app._sessions[s.id] is s

    def test_create_session_not_connected(self):
        app = _make_app()
        s = app.create_session()
        assert not s.is_connected
        assert s.connections == []


class TestSecurityToken:
    """Test that sessions have security tokens."""

    def test_session_has_token(self):
        app = _make_app()
        s = app.create_session()
        assert s.token is not None
        assert len(s.token) > 20

    def test_tokens_are_unique(self):
        app = _make_app()
        s1 = app.create_session()
        s2 = app.create_session()
        assert s1.token != s2.token

    def test_token_is_string(self):
        app = _make_app()
        s = app.create_session()
        assert isinstance(s.token, str)


class TestConnectionManagement:
    """Test add/remove connection."""

    def test_add_connection(self):
        app = _make_app()
        s = app.create_session()
        ws = MagicMock()
        s.add_connection(ws)
        assert s.is_connected
        assert len(s.connections) == 1

    def test_add_connection_no_duplicates(self):
        app = _make_app()
        s = app.create_session()
        ws = MagicMock()
        s.add_connection(ws)
        s.add_connection(ws)
        assert len(s._connections) == 1

    def test_remove_connection(self):
        app = _make_app()
        s = app.create_session()
        ws = MagicMock()
        s.add_connection(ws)
        s.remove_connection(ws)
        assert not s.is_connected
        assert s.connections == []

    def test_remove_nonexistent_connection(self):
        app = _make_app()
        s = app.create_session()
        ws = MagicMock()
        # Should not raise
        s.remove_connection(ws)

    def test_multiple_connections(self):
        app = _make_app()
        s = app.create_session()
        ws1 = MagicMock()
        ws2 = MagicMock()
        s.add_connection(ws1)
        s.add_connection(ws2)
        assert len(s.connections) == 2
        s.remove_connection(ws1)
        assert len(s.connections) == 1
        assert s.is_connected

    def test_session_with_initial_ws(self):
        app = _make_app()
        ws = MagicMock()
        s = Session(app, 1, ws=ws)
        assert s.is_connected
        assert len(s._connections) == 1

    def test_session_without_initial_ws(self):
        app = _make_app()
        s = Session(app, 1)
        assert not s.is_connected
        assert s._connections == []


class TestNoConnectionOperation:
    """Test that operations work gracefully without a browser."""

    def _make_session(self):
        app = _make_app()
        return app.create_session()

    def test_send_returns_none_no_connection(self):
        s = self._make_session()
        result = s._send({"type": "call", "wid": 1, "method": "test"})
        assert result is None

    def test_call_returns_none_no_connection(self):
        s = self._make_session()
        result = s._call(1, "set_text", "hello")
        assert result is None

    def test_create_returns_wid_no_connection(self):
        s = self._make_session()
        wid = s._create("Label")
        assert wid == 1

    def test_wid_increments_no_connection(self):
        s = self._make_session()
        wid1 = s._create("Label")
        wid2 = s._create("Button")
        assert wid1 == 1
        assert wid2 == 2

    def test_listen_stores_handler_no_connection(self):
        s = self._make_session()

        def handler(*args):
            pass

        s._listen(1, "activated", handler)
        assert "1:activated" in s._callbacks
        assert handler in s._callbacks["1:activated"]

    def test_listen_multiple_handlers(self):
        s = self._make_session()

        def h1(*args):
            pass

        def h2(*args):
            pass

        s._listen(1, "activated", h1)
        s._listen(1, "activated", h2)
        assert len(s._callbacks["1:activated"]) == 2
        assert h1 in s._callbacks["1:activated"]
        assert h2 in s._callbacks["1:activated"]

    def test_unlisten_removes_handler_no_connection(self):
        s = self._make_session()

        def handler(*args):
            pass

        s._listen(1, "activated", handler)
        s._unlisten(1, "activated")
        assert "1:activated" not in s._callbacks


class TestSessionDestroy:
    """Test session destruction."""

    def test_destroy_removes_from_app(self):
        app = _make_app()
        s = app.create_session()
        sid = s.id
        assert sid in app._sessions
        s.destroy()
        assert sid not in app._sessions

    def test_destroy_multiple_sessions(self):
        app = _make_app()
        s1 = app.create_session()
        s2 = app.create_session()
        s1.destroy()
        assert s1.id not in app._sessions
        assert s2.id in app._sessions


class TestWidgetFactoryNoConnection:
    """Test that the widget factory works without a browser."""

    def _make_session_with_widgets(self):
        app = _make_app()
        from pgwidgets.sync.widget import build_all_widget_classes
        app._widget_classes = build_all_widget_classes()
        return app.create_session()

    def test_get_widgets_returns_namespace(self):
        s = self._make_session_with_widgets()
        W = s.get_widgets()
        assert hasattr(W, "Label")
        assert hasattr(W, "Button")

    def test_create_widget_no_connection(self):
        s = self._make_session_with_widgets()
        W = s.get_widgets()
        label = W.Label("hello")
        assert label is not None
        assert label.wid == 1
        assert label._state["text"] == "hello"

    def test_widget_state_tracking_no_connection(self):
        s = self._make_session_with_widgets()
        W = s.get_widgets()
        label = W.Label("hello")
        label.set_text("world")
        assert label.get_text() == "world"

    def test_widget_tree_no_connection(self):
        s = self._make_session_with_widgets()
        W = s.get_widgets()
        vbox = W.VBox()
        btn = W.Button("click")
        vbox.add_widget(btn, 0)
        assert btn._parent is vbox
        assert len(vbox._children) == 1

    def test_walk_widget_tree_no_connection(self):
        s = self._make_session_with_widgets()
        W = s.get_widgets()
        vbox = W.VBox()
        btn1 = W.Button("a")
        btn2 = W.Button("b")
        vbox.add_widget(btn1, 0)
        vbox.add_widget(btn2, 1)
        widgets = list(s.walk_widget_tree())
        assert vbox in widgets
        assert btn1 in widgets
        assert btn2 in widgets

    def test_callbacks_registered_no_connection(self):
        s = self._make_session_with_widgets()
        W = s.get_widgets()
        btn = W.Button("click")

        def handler():
            pass

        btn.on("activated", handler)
        assert "activated" in btn._registered_callbacks

    def test_root_widgets_tracked_no_connection(self):
        s = self._make_session_with_widgets()
        W = s.get_widgets()
        label = W.Label("a")
        btn = W.Button("b")
        assert label in s._root_widgets
        assert btn in s._root_widgets


class TestSessionRepr:
    """Test session string representation."""

    def test_repr(self):
        app = _make_app()
        s = app.create_session(session_id=42)
        assert repr(s) == "<Session id=42>"

    def test_repr_string_id(self):
        app = _make_app()
        s = app.create_session(session_id="my-session")
        assert repr(s) == "<Session id=my-session>"


class TestCallbackSuppression:
    """Test that callbacks are suppressed during reconstruction."""

    def test_reconstructing_flag_default_false(self):
        app = _make_app()
        s = app.create_session()
        assert s._reconstructing is False

    def test_dispatch_callback_suppressed_during_reconstruction(self):
        app = _make_app()
        s = app.create_session()
        # Register a handler
        called = []
        s._callbacks["1:activated"] = [lambda wid, *args: called.append(True)]
        # Should dispatch normally
        s._dispatch_callback(1, "activated")
        assert len(called) == 1

        # Should suppress during reconstruction
        s._reconstructing = True
        s._dispatch_callback(1, "activated")
        assert len(called) == 1  # not called again

        s._reconstructing = False
        s._dispatch_callback(1, "activated")
        assert len(called) == 2  # works again after reconstruction

    def test_reconstruct_sends_bracket_messages(self):
        """reconstruct() sends start/end and sets/clears the flag."""
        from pgwidgets.sync.widget import build_all_widget_classes
        app = _make_app()
        app._widget_classes = build_all_widget_classes()
        s = app.create_session()

        W = s.get_widgets()
        W.Label("hi")

        # Start tracking messages after widget creation
        messages = []

        def tracking_send(msg):
            messages.append(dict(msg))
            return {"type": "result", "value": None}

        s._send = tracking_send
        s.reconstruct()

        types = [m["type"] for m in messages]
        assert types[0] == "reconstruct-start"
        assert types[-1] == "reconstruct-end"


class TestProcessEventsDrain:
    """Test the non-blocking drain mode of process_events (timeout=0)."""

    def _serial_app(self):
        app = _make_app(concurrency="serialized")
        app._cb_queue = queue.Queue()
        app._shutdown = threading.Event()
        return app

    def test_zero_drains_all_without_blocking(self):
        app = self._serial_app()
        ran = []
        for i in range(3):
            app._cb_queue.put((lambda i=i: ran.append(i), (), {}, None))
        start = time.monotonic()
        app.process_events(0)
        elapsed = time.monotonic() - start
        assert ran == [0, 1, 2]
        assert app._cb_queue.empty()
        assert elapsed < 0.05   # returned without blocking

    def test_zero_empty_queue_returns_immediately(self):
        app = self._serial_app()
        start = time.monotonic()
        app.process_events(0)   # nothing queued
        assert time.monotonic() - start < 0.05

    def test_zero_propagates_result_slot(self):
        app = self._serial_app()
        slot = {"event": threading.Event()}
        app._cb_queue.put((lambda: 42, (), {}, slot))
        app.process_events(0)
        assert slot["value"] == 42
        assert slot["event"].is_set()


class TestExpandCollapseStateSync:
    """Browser-driven expand/collapse must survive the "_all" sentinel.

    ``expand_all()`` / ``collapse_all()`` store the string ``"_all"`` in
    ``_expanded_paths`` / ``_collapsed_paths`` instead of a set of paths.
    A subsequent expand or collapse of a single node in the browser used
    to call ``.add()`` / ``.discard()`` on that string and blow up in the
    websocket connection handler.
    """

    def _make_tree(self):
        app = _make_app()
        app._widget_classes = {
            "TreeView": build_widget_class("TreeView", WIDGETS["TreeView"]),
        }
        s = app.create_session()
        tree = app._widget_classes["TreeView"]._from_existing(s, 1, "TreeView")
        s._widget_map[1] = tree
        return s, tree

    def test_collapse_event_after_expand_all(self):
        s, tree = self._make_tree()
        tree.expand_all()
        assert tree._state["_expanded_paths"] == "_all"
        # browser reports the user collapsing one node
        s._dispatch_callback(1, "collapsed", {}, ["ob1"])
        assert tree._state["_expanded_paths"] == "_all"
        assert tree._state["_collapsed_paths"] == {("ob1",)}

    def test_expand_event_after_collapse_all(self):
        s, tree = self._make_tree()
        tree.collapse_all()
        assert tree._state["_collapsed_paths"] == "_all"
        s._dispatch_callback(1, "expanded", {}, ["ob1"])
        assert tree._state["_collapsed_paths"] == "_all"
        assert tree._state["_expanded_paths"] == {("ob1",)}

    def test_expand_event_after_expand_all(self):
        s, tree = self._make_tree()
        tree.expand_all()
        s._dispatch_callback(1, "expanded", {}, ["ob1"])
        assert tree._state["_expanded_paths"] == "_all"

    def test_collapse_item_after_expand_all(self):
        """The same guard is needed on the Python-side method."""
        s, tree = self._make_tree()
        tree.expand_all()
        tree.collapse_item(["ob1"])
        assert tree._state["_expanded_paths"] == "_all"
        assert tree._state["_collapsed_paths"] == {("ob1",)}

    def test_expand_item_after_collapse_all(self):
        s, tree = self._make_tree()
        tree.collapse_all()
        tree.expand_item(["ob1"])
        assert tree._state["_collapsed_paths"] == "_all"
        assert tree._state["_expanded_paths"] == {("ob1",)}


class _FakeBrowser:
    """A connection that takes messages and never answers them."""

    def __init__(self):
        self.sent = []

    async def send(self, payload):
        self.sent.append(payload)


class TestDisconnectWhileWaiting:
    """A call waiting for the result from a browser that disconnects must
    not wait forever (e.g. an application shutting down as the browser
    closes would hang)."""

    def _session_with_loop(self):
        import asyncio
        app = _make_app()
        loop = asyncio.new_event_loop()
        thread = threading.Thread(target=loop.run_forever, daemon=True)
        thread.start()
        app._loop = loop
        s = app.create_session()
        return s, loop

    def test_send_returns_when_the_browser_disconnects(self):
        s, loop = self._session_with_loop()
        try:
            ws = _FakeBrowser()
            s.add_connection(ws)
            out = []
            t = threading.Thread(
                target=lambda: out.append(s._send(
                    {"type": "call", "wid": 1, "method": "get_size",
                     "args": []})),
                daemon=True)
            t.start()
            t_end = time.time() + 5
            while len(ws.sent) == 0 and time.time() < t_end:
                time.sleep(0.01)
            assert len(ws.sent) == 1, "the call was sent to the browser"
            time.sleep(0.1)
            assert t.is_alive(), "and waits for its result"
            s.remove_connection(ws)
            t.join(timeout=5)
            assert not t.is_alive(), \
                "the call returns when the browser disconnects"
            assert out == [None], f"with no result: {out}"
            assert s._events == {} and s._sent_to == {}, \
                "and leaves nothing behind"
        finally:
            loop.call_soon_threadsafe(loop.stop)

    def test_send_still_gets_its_result(self):
        s, loop = self._session_with_loop()
        try:
            ws = _FakeBrowser()
            s.add_connection(ws)
            out = []
            t = threading.Thread(
                target=lambda: out.append(s._send(
                    {"type": "call", "wid": 1, "method": "get_size",
                     "args": []})),
                daemon=True)
            t.start()
            t_end = time.time() + 5
            while len(ws.sent) == 0 and time.time() < t_end:
                time.sleep(0.01)
            import json
            msg_id = json.loads(ws.sent[0])["id"]
            s._handle_one({"type": "result", "id": msg_id, "value": [3, 4]})
            t.join(timeout=5)
            assert out and out[0]["value"] == [3, 4], \
                f"a call answered before a disconnect gets its result: {out}"
            assert s._sent_to == {}, "and leaves nothing behind"
        finally:
            loop.call_soon_threadsafe(loop.stop)
