"""
Tests for the async backend's session lifecycle.

``create_session`` is a plain (synchronous) method, so these tests need
no running event loop.  They mirror the auto-id / collision-safety tests
of the sync backend in ``test_session.py``.
"""

import logging

from pgwidgets.async_.application import Application


def _make_app(**kwargs):
    """Create an async Application without starting servers."""
    app = Application.__new__(Application)
    app._host = "127.0.0.1"
    app._ws_port = 9500
    app._http_port = 9501
    app._use_http_server = False
    app._concurrency = kwargs.get("concurrency", "concurrent")
    app._max_sessions = None
    app._sessions = {}
    app._next_session_id = 1
    app._on_connect = None
    app._on_disconnect = None
    app._widget_classes = {}

    logger = logging.getLogger("pgwidgets.test.async")
    logger.addHandler(logging.NullHandler())
    app._logger = logger

    return app


class TestAsyncSessionCreation:
    def test_create_session_auto_id(self):
        app = _make_app()
        s1 = app.create_session()
        s2 = app.create_session()
        assert s1.id == 1
        assert s2.id == 2

    def test_create_session_auto_id_skips_existing(self):
        # A default session is created with an explicit id, then more are
        # auto-allocated.  An auto-allocated id must not collide with /
        # silently overwrite the explicitly-created one.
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


class _FakeBrowser:
    """A connection that takes messages and never answers them."""

    def __init__(self):
        self.sent = []

    async def send(self, payload):
        self.sent.append(payload)


class TestAsyncDisconnectWhileWaiting:
    def test_send_returns_when_the_browser_disconnects(self):
        import asyncio

        async def run():
            app = _make_app()
            s = app.create_session()
            ws = _FakeBrowser()
            s.add_connection(ws)
            task = asyncio.ensure_future(s._send(
                {"type": "call", "wid": 1, "method": "get_size",
                 "args": []}))
            for _ in range(100):
                if ws.sent:
                    break
                await asyncio.sleep(0.01)
            assert len(ws.sent) == 1, "the call was sent to the browser"
            await asyncio.sleep(0.05)
            assert not task.done(), "and waits for its result"
            s.remove_connection(ws)
            result = await asyncio.wait_for(task, timeout=5)
            assert result is None, \
                f"the call returns, with no result, when the browser " \
                f"disconnects: {result}"
            assert s._pending == {} and s._sent_to == {}, \
                "and leaves nothing behind"

        asyncio.run(run())
