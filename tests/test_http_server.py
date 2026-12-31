"""
Tests for the built-in web server of both backends.
"""

import asyncio
import socket
import threading
import time
import urllib.request

import pytest

import pgwidgets.async_.application as async_app
import pgwidgets.sync.application as sync_app


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.mark.parametrize('module', [sync_app, async_app],
                         ids=['sync', 'async'])
def test_idle_connection_does_not_block_others(module):
    """Browsers open connections in advance that may stay idle: a page has
    to load all the same."""
    port = _free_port()
    app = module.Application(ws_port=_free_port(), http_port=port)
    if module is async_app:
        threading.Thread(target=asyncio.run,
                         args=(app._start_http_server(),),
                         daemon=True).start()
    else:
        app._start_http_server()

    for i in range(100):
        try:
            idle = socket.create_connection(("127.0.0.1", port), timeout=1)
            break
        except OSError:
            time.sleep(0.05)
    try:
        time.sleep(0.1)
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/",
                                    timeout=5) as res:
            assert b"PGWIDGETS_WS_URL" in res.read()
    finally:
        idle.close()
        app._httpd.shutdown()
        app._httpd.server_close()
