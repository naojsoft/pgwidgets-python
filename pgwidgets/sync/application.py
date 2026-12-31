"""
Synchronous Application and Session classes.

Application — starts a WebSocket server and HTTP file server, manages
session lifecycle.

Session — owns a widget tree and persists independently of browser
connections.  Sessions can be created without a browser
(``Application.create_session()``) and survive disconnections so that
the UI can be reconstructed when a browser reconnects.
"""

import asyncio
import contextlib
import json
import logging
import mimetypes
import queue
import secrets
import threading
import time
import traceback
import http.server
from pathlib import Path

import websockets

from pgwidgets_js import get_static_path, get_remote_html
from pgwidgets._json import JsonEncoder
from pgwidgets.defs import WIDGETS
from pgwidgets.sync.widget import Widget, build_all_widget_classes
from pgwidgets.state_model import settle_callback
from pgwidgets.mdi_model import (MDI_CALLBACKS, apply_mdi_callback,
                                 store_geometry)
from pgwidgets.tab_model import (TAB_MOVE_CALLBACKS,
                                 apply_tab_callback)
from pgwidgets.method_types import (
    SPECIAL_SETTERS, FIXED_SETTERS,
    STATE_SYNC_CALLBACKS, STATE_SYNC_REQUIRES_OPTION,
    WIDGET_CALLBACK_SYNC, POST_CHILDREN_STATE_KEYS, ITEM_LIST_CONFIG,
    TREE_OVERRIDE_REPLAY, colour_batches, JS_ONLY_METHODS,
    TREE_STATE_CALLBACKS,
    coalesce_colour_calls,
    BINARY_STATE_KEYS, _send_binary_auto,
)

_CONCURRENCY_MODES = ("serialized", "per_session", "concurrent")


class _Namespace:
    """Holds widget factory methods as attributes (W.Button, W.Label, etc.)."""
    pass


def _drain_send_exception(fut):
    """Done-callback that consumes any exception from a fire-and-forget
    ws.send() future/task.  Prevents 'Exception ignored in coroutine'
    warnings when a send happens against a connection that has just
    closed."""
    try:
        fut.result()
    except Exception:
        # Connection-closed (and similar) errors are expected during
        # disconnects — silently drop them so they don't leak as
        # ignored-coroutine warnings.
        pass


def _schedule_ws_send(loop, ws, payload):
    """Fire-and-forget ws.send() with exception drain.

    Returns True if the coroutine was successfully scheduled on the
    loop, False if the loop refused it (closed loop, recursion
    limit, etc).  Callers that block on a response should check the
    return value and not wait if scheduling failed.
    """
    coro = ws.send(payload)
    try:
        fut = asyncio.run_coroutine_threadsafe(coro, loop)
    except Exception as e:
        # Could be RuntimeError (loop closed), RecursionError (caller
        # stack too deep), MemoryError, etc.  Close the orphan
        # coroutine cleanly to avoid a RuntimeWarning.
        coro.close()
        print(f"[SCHED_SEND] loop refused coroutine: {e!r} "
              f"loop_closed={loop.is_closed()} "
              f"loop_running={loop.is_running()} "
              f"payload_size={len(payload)}",
              flush=True)
        return False
    fut.add_done_callback(_drain_send_exception)
    return True


def _schedule_ws_close(loop, ws):
    """Fire-and-forget ws.close() with exception drain.  Returns
    True/False analogous to _schedule_ws_send."""
    coro = ws.close()
    try:
        fut = asyncio.run_coroutine_threadsafe(coro, loop)
    except Exception as e:
        coro.close()
        print(f"[SCHED_CLOSE] loop refused coroutine: {e!r} "
              f"loop_closed={loop.is_closed()} "
              f"loop_running={loop.is_running()}",
              flush=True)
        return False
    fut.add_done_callback(_drain_send_exception)
    return True


def _run_queue_loop(cb_queue, stop_event, logger=None):
    """Drain a callback queue until stop_event is set.

    Used by per-session threads and the main-thread serialized loop.
    Each item is a 4-tuple (handler, args, kwargs, result_slot).
    """
    while not stop_event.is_set():
        try:
            handler, args, kwargs, result_slot = \
                cb_queue.get(timeout=0.5)
        except queue.Empty:
            continue
        try:
            rv = handler(*args, **kwargs)
            if result_slot is not None:
                result_slot['value'] = rv
        except Exception as e:
            if result_slot is not None:
                result_slot['error'] = e
            elif logger is not None:
                logger.error("Exception in callback handler",
                             exc_info=True)
            else:
                traceback.print_exc()
        finally:
            if result_slot is not None:
                result_slot['event'].set()


# MIME types for the font formats register_font accepts.  Used to
# set the ``Content-Type`` header when the HTTP server delivers a
# registered font to the browser.
_FONT_MIME = {
    ".ttf":   "font/ttf",
    ".otf":   "font/otf",
    ".woff":  "font/woff",
    ".woff2": "font/woff2",
}


class Session:
    """
    A session that owns a widget tree and its associated state.

    Sessions persist independently of browser connections.  A session
    can exist with no browser connected (e.g. after a disconnect or
    when created via ``Application.create_session()``).  One or more
    browsers can connect to the same session.

    Parameters
    ----------
    app : Application
        The owning Application.
    session_id : str or int
        Unique session identifier.
    ws : websockets.WebSocketServerProtocol or None
        Initial WebSocket connection, if any.
    """

    def __init__(self, app, session_id, ws=None, token=None):
        self._app = app
        self._logger = app._logger
        self._id = session_id
        self._token = token if token is not None else secrets.token_urlsafe(32)

        # Active browser connections for this session
        self._connections = [ws] if ws is not None else []

        self._next_id = 1
        self._next_wid = 1
        self._lock = threading.Lock()
        self._results = {}       # msg id -> result dict
        self._events = {}        # msg id -> threading.Event
        self._sent_to = {}       # msg id -> connection awaited
        self._callbacks = {}     # "wid:action" -> [handler, ...]
        self._widget_map = {}    # wid -> Widget instance
        self._root_widgets = []  # widgets with no parent (creation order)

        self._widget_classes = app._widget_classes
        self._transfers = {}     # transfer_id -> transfer state dict
        # FIFO of binary-chunk JSON headers (encoding="binary") still
        # awaiting their paired raw binary frame.  Each connection's
        # send order on the JS side is single-threaded, so a simple
        # FIFO suffices on the receive side too.
        self._pending_binary_headers = []
        self._callback_source_ws = None  # ws that sent current callback

        self._reconstructing = False  # suppress callbacks during reconstruction

        # Batching (see batch()).  While _batch_depth is non-zero, calls
        # are buffered here instead of being sent one at a time.
        self._batch_depth = 0
        self._batch_calls = []
        # cleared if a browser rejects the 'batch' message; a new
        # connection may be a newer client, so add_connection resets it
        self._batch_supported = True

        # Browser viewport size (updated by 'viewport' messages from JS).
        self._screen_size = (0, 0)

        # Per-session callback queue + thread (for "per_session" mode).
        self._cb_queue = None
        self._cb_thread = None
        self._stop_event = None

    @property
    def id(self):
        """Unique session identifier."""
        return self._id

    @property
    def token(self):
        """Security token for reconnection."""
        return self._token

    @property
    def app(self):
        """The Application this session belongs to."""
        return self._app

    @property
    def is_connected(self):
        """True if at least one browser is connected."""
        return len(self._connections) > 0

    def get_screen_size(self):
        """Return the browser viewport size as (width, height) in pixels.

        The value is updated whenever the browser connects or its window
        is resized.  Returns (0, 0) before the first viewport message
        arrives (e.g. no browser has connected yet).
        """
        return self._screen_size

    def get_url(self):
        """Return the connection URL for this session, with session_id
        and token query parameters.

        Returns None if the Application is not running its built-in
        HTTP server.
        """
        base = self._app.url
        if base is None:
            return None
        return f"{base}?session={self._id}&token={self._token}"

    @property
    def connections(self):
        """List of active WebSocket connections."""
        return list(self._connections)

    def add_connection(self, ws):
        """Add a browser connection to this session."""
        if ws not in self._connections:
            self._connections.append(ws)
        # a reconnecting browser may be a newer client than the one
        # that made us give up on batching
        self._batch_supported = True

    def remove_connection(self, ws):
        """Remove a browser connection from this session.  Calls still
        waiting for a result from it are woken, with no result: it will
        not come."""
        with self._lock:
            try:
                self._connections.remove(ws)
            except ValueError:
                pass
            waiting = [msg_id for msg_id, conn in self._sent_to.items()
                       if conn is ws]
            for msg_id in waiting:
                del self._sent_to[msg_id]
                event = self._events.get(msg_id)
                if event is not None:
                    event.set()

    def _start_session_thread(self):
        """Start a per-session callback thread."""
        self._cb_queue = queue.Queue()
        self._stop_event = threading.Event()
        self._cb_thread = threading.Thread(
            target=_run_queue_loop,
            args=(self._cb_queue, self._stop_event, self._logger),
            daemon=True,
            name=f"session-{self._id}",
        )
        self._cb_thread.start()

    def _stop_session_thread(self):
        """Stop the per-session callback thread."""
        if self._stop_event is not None:
            self._stop_event.set()
        if self._cb_thread is not None:
            # Don't join if we're running on the callback thread itself
            # (e.g. app.close() called from within a callback).
            if threading.current_thread() is not self._cb_thread:
                self._cb_thread.join(timeout=2)

    def get_session_thread(self):
        mode = self._app._concurrency
        if mode == "serialized":
            return threading.get_ident()
        elif mode == "per_session":
            return self._cb_thread
        else:
            return None

    # -- Message handling --

    def _handle_message(self, data):
        # Raw binary frames are chunk payloads — pair with the head of
        # the pending-binary FIFO (a list of binary-chunk JSON headers
        # whose encoding == "binary").  This is symmetric with the
        # JS-side intake.
        if isinstance(data, (bytes, bytearray, memoryview)):
            queue = self._pending_binary_headers
            if not queue:
                self._logger.warning(
                    "Session %s: unexpected binary frame with no "
                    "queued header (ignored).", self.id)
                return
            header = queue.pop(0)
            self._handle_binary_chunk(header, bytes(data))
            return
        msg = json.loads(data)
        if isinstance(msg, list):
            for m in msg:
                self._handle_one(m)
        else:
            self._handle_one(msg)

    def _handle_one(self, msg):
        msg_type = msg.get("type")

        if msg_type in ("result", "error"):
            msg_id = msg.get("id")
            event = self._events.get(msg_id)
            if event:
                self._results[msg_id] = msg
                event.set()

        elif msg_type == "viewport":
            self._screen_size = (msg.get("width", 0), msg.get("height", 0))

        elif msg_type == "binary-chunk":
            # Either reserves the next binary frame (encoding="binary")
            # or carries an inline base64 payload (encoding="base64").
            encoding = msg.get("encoding", "binary")
            if encoding == "binary":
                self._pending_binary_headers.append(msg)
            elif encoding == "base64":
                import base64 as _b64
                payload = _b64.b64decode(msg.get("data") or "")
                self._handle_binary_chunk(msg, payload)
            else:
                self._logger.warning(
                    "Session %s: unknown binary-chunk encoding %r "
                    "(ignored).", self.id, encoding)

        elif msg_type == "callback":
            # If the payload has a transfer_id, stash the metadata —
            # the end callback fires after all chunks arrive.
            if (msg.get("args")
                    and isinstance(msg["args"][0], dict)
                    and "transfer_id" in msg["args"][0]):
                payload = msg["args"][0]
                tid = payload["transfer_id"]
                action = msg["action"]
                self._transfers[tid] = {
                    "wid": msg["wid"],
                    "action": action,
                    "payload": payload,
                    "file_data": {},   # file_index -> [chunk, ...]
                    "num_chunks": {},  # file_index -> expected count
                }
                # Fire a start callback with metadata (no file data).
                if action == "drop-end":
                    self._dispatch_callback(
                        msg["wid"], "drop-start", payload)
                return

            self._dispatch_callback(
                msg["wid"], msg["action"], *msg.get("args", []))

    def _handle_binary_chunk(self, header, data):
        """Buffer one chunk of an in-flight transfer.

        ``header`` is the parsed binary-chunk JSON; ``data`` is the
        chunk's raw bytes (either from the paired binary WebSocket
        frame or decoded from an inline base64 ``data`` field).

        For file-upload transfers (drag-drop, FileDialog), the header
        also carries ``file_index`` / ``file_count`` so multiple files
        can be reassembled in parallel.  For other future server-bound
        chunked transports, those fields can be omitted.
        """
        tid = header["transfer_id"]
        transfer = self._transfers.get(tid)
        if transfer is None:
            return

        fi = header.get("file_index", 0)
        fc = header.get("file_count", 1)
        ci = header["chunk_index"]
        nc = header["num_chunks"]
        if fi not in transfer["file_data"]:
            transfer["file_data"][fi] = [None] * nc
            transfer["num_chunks"][fi] = nc
        slot = transfer["file_data"][fi]
        if 0 <= ci < len(slot):
            slot[ci] = data
        else:
            self._logger.warning(
                "Session %s: chunk_index %d out of range for "
                "transfer_id %s (num_chunks=%d).",
                self.id, ci, tid, nc)
            return

        # Check if all files have received all their chunks.
        all_complete = (
            len(transfer["num_chunks"]) == fc
            and all(
                None not in transfer["file_data"][i]
                for i in range(fc)
            )
        )

        # Compute byte-level progress from file sizes and chunk counts.
        files_meta = transfer["payload"]["files"]
        transferred_bytes = 0
        total_bytes = 0
        for i, fmeta in enumerate(files_meta):
            fsize = fmeta.get("size", 0)
            total_bytes += fsize
            n = transfer["num_chunks"].get(i)
            if n:
                slots = transfer["file_data"].get(i, [])
                received = sum(1 for s in slots if s is not None)
                transferred_bytes += fsize * received // n

        progress_info = {
            "transfer_id": tid,
            "file_index": fi,
            "chunk_index": ci,
            "num_chunks": nc,
            "transferred_bytes": transferred_bytes,
            "total_bytes": total_bytes,
            "complete": all_complete,
        }
        # Map original action to its progress callback name.
        action = transfer["action"]
        progress_action = ("drop-progress" if action == "drop-end"
                           else "progress")
        self._dispatch_callback(
            transfer["wid"], progress_action, progress_info)

        if all_complete:
            # Reassemble file data and fire the original callback.
            payload = transfer["payload"]
            for i, file_meta in enumerate(payload["files"]):
                slots = transfer["file_data"].get(i, [])
                file_meta["data"] = b"".join(slots)
            del self._transfers[tid]
            self._dispatch_callback(
                transfer["wid"], action, payload)

    def _dispatch_callback(self, wid, action, *args):
        """Dispatch a callback through the configured concurrency mode."""
        # Suppress callbacks during reconstruction — they are side
        # effects of state replay, not user actions.  Exception: 'map'
        # is a one-shot lifecycle event that fires when a widget first
        # gains a visible layout box; the JS-side observers may fire
        # it during the reconstruction window and we MUST forward it
        # or the user's map handler never runs until something later
        # triggers a re-fire (e.g. a window resize).
        if self._reconstructing and action != 'map':
            return
        # Auto-sync: some callbacks carry state that should be reflected
        # in the Python-side widget (e.g. move -> position, resize -> size).
        # We always *capture* the value so get_size()/get_position() return
        # current values, but only *push* it to other browsers (and replay
        # it on reconstruction) when the widget opted in via auto-sync.
        # Otherwise a layout-determined size would replay as a literal
        # resize(W, H) — pinning the widget to pixel dimensions and
        # killing flex growth.
        state_key = STATE_SYNC_CALLBACKS.get(action)
        if state_key is not None:
            widget = self._widget_map.get(wid)
            if widget is not None:
                auto = action in widget._auto_sync_actions
                # Normalize: resize sends {width, height} dict, move
                # sends (x, y) as separate args.  Store as a flat tuple
                # matching the corresponding setter's signature.
                if len(args) == 1 and isinstance(args[0], dict):
                    d = args[0]
                    if "width" in d and "height" in d:
                        new_val = (d["width"], d["height"])
                        if widget._state.get(state_key) != new_val:
                            widget._state[state_key] = new_val
                            if auto:
                                self._push(wid, "resize",
                                           d["width"], d["height"])
                else:
                    new_val = tuple(args)
                    if widget._state.get(state_key) != new_val:
                        widget._state[state_key] = new_val
                        if auto:
                            setter = (self._STATE_KEY_TO_SETTER.get(state_key)
                                      or f"set_{state_key}")
                            self._push(wid, setter, *args)
                # If this widget wraps a child (e.g. MDISubWindow),
                # propagate geometry into the parent's children options
                # so reconstruction replays with the current pos/size.
                content = getattr(widget, '_child_content', None)
                if content is not None and content._parent is not None:
                    store_geometry(content._parent, content, state_key,
                                   widget._state[state_key])
        # Per-widget-class sync: e.g. Slider.activated -> value
        widget = self._widget_map.get(wid)
        if widget is not None:
            cls_sync = WIDGET_CALLBACK_SYNC.get(widget._js_class)
            if cls_sync:
                spec = cls_sync.get(action)
                if spec is not None and args:
                    if isinstance(spec, list):
                        # Multi-arg: [(arg_index, state_key), ...]
                        for idx, skey in spec:
                            if idx < len(args):
                                widget._state[skey] = args[idx]
                    elif isinstance(spec, tuple):
                        # Tuple spec: (state_key,) — store all args
                        widget._state[spec[0]] = tuple(args)
                    else:
                        widget._state[spec] = args[0]
                    settle_callback(widget, action)
            # ComboBox: a value committed with Enter in the browser may be
            # a new entry the browser appended to its list; mirror that
            # append so our _items (and thus get_index) stays consistent.
            if (widget._js_class == "ComboBox" and action == "activated"
                    and len(args) >= 2):
                items = widget._state.setdefault("_items", [])
                if args[1] not in items:
                    items.append(args[1])
        # Dialog autoclose: the JS side auto-hides when a button is
        # clicked.  Sync that to Python so reconstruction doesn't
        # re-show a dialog that was autoclosed.
        if (widget is not None
                and widget._js_class == "Dialog"
                and action == "activated"
                and widget._state.get("autoclose")):
            widget._state["visible"] = False

        # Tree/table expand/collapse/sort sync from browser interaction
        if widget is not None and action in TREE_STATE_CALLBACKS:
            if action == "expanded" and len(args) >= 2:
                path = args[1]
                key_path = tuple(path) if isinstance(path, list) else path
                expanded = widget._state.setdefault(
                    "_expanded_paths", set())
                if expanded != "_all":
                    expanded.add(key_path)
                collapsed = widget._state.get("_collapsed_paths")
                if collapsed is not None and collapsed != "_all":
                    collapsed.discard(key_path)
                self._push(wid, "expand_item", path)
            elif action == "collapsed" and len(args) >= 2:
                path = args[1]
                key_path = tuple(path) if isinstance(path, list) else path
                expanded = widget._state.get("_expanded_paths")
                if expanded is not None and expanded != "_all":
                    expanded.discard(key_path)
                collapsed = widget._state.setdefault(
                    "_collapsed_paths", set())
                if collapsed != "_all":
                    collapsed.add(key_path)
                self._push(wid, "collapse_item", path)
            elif action == "sorted" and len(args) >= 2:
                widget._state["_sort"] = (args[0], args[1])
                self._push(wid, "sort_by_column", args[0], args[1])
            elif action == "column_resized" and args:
                # the widths of all the columns, by key
                widget._state["_column_widths"] = dict(args[0])
                for col, width in args[0].items():
                    self._push(wid, "set_column_width", col, width)

        # Cross-browser sync: push state changes to other browsers
        if widget is not None and len(self._connections) > 1:
            cls_sync = WIDGET_CALLBACK_SYNC.get(widget._js_class)
            if cls_sync:
                spec = cls_sync.get(action)
                if spec is not None and args:
                    if isinstance(spec, list):
                        for idx, skey in spec:
                            if idx < len(args):
                                setter = (self._STATE_KEY_TO_SETTER.get(skey)
                                          or f"set_{skey}")
                                self._push(wid, setter, args[idx])
                    elif isinstance(spec, tuple):
                        setter = (self._STATE_KEY_TO_SETTER.get(spec[0])
                                  or f"set_{spec[0]}")
                        self._push(wid, setter, *args)
                    else:
                        setter = (self._STATE_KEY_TO_SETTER.get(spec)
                                  or f"set_{spec}")
                        self._push(wid, setter, args[0])

        # Tabs dragged by the user: keep the tab order, and tell the
        # other browsers
        if action in TAB_MOVE_CALLBACKS:
            apply_tab_callback(self, wid, action, args)

        # Sub-windows of an MDIWidget
        if action in MDI_CALLBACKS:
            apply_mdi_callback(self, wid, action, args)

        key = f"{wid}:{action}"
        handlers = self._callbacks.get(key)
        if not handlers:
            return
        cb_args = (wid, *args)
        mode = self._app._concurrency
        for handler in handlers:
            if mode == "serialized":
                self._app._cb_queue.put((handler, cb_args, {}, None))
            elif mode == "per_session":
                self._cb_queue.put((handler, cb_args, {}, None))
            else:  # concurrent
                threading.Thread(
                    target=handler, args=cb_args, daemon=True
                ).start()

    def _send(self, msg):
        """Send a message to the primary browser and block until the
        result arrives.  Secondary browsers receive a fire-and-forget
        copy so they stay in sync without generating extra results.
        Returns None if no browsers are connected, if the browser
        disconnects before the result arrives, or if the message could
        not be JSON-serialised (the failure is logged and the caller
        continues)."""
        if not self._connections:
            return None
        with self._lock:
            msg_id = self._next_id
            self._next_id += 1
        msg["id"] = msg_id
        try:
            payload = json.dumps(msg, cls=JsonEncoder)
        except Exception as e:
            self._logger.error(
                f"JSON encode failed for "
                f"{msg.get('type')}.{msg.get('method')} "
                f"(wid={msg.get('wid')}): {e}",
                exc_info=True)
            return None
        event = threading.Event()
        with self._lock:
            # (the browser may have gone since we looked)
            if not self._connections:
                return None
            primary = self._connections[0]
            others = self._connections[1:]
            self._events[msg_id] = event
            # if the browser disconnects before it answers,
            # remove_connection() wakes us
            self._sent_to[msg_id] = primary
        # Primary: schedule the send; the response (and event signal)
        # come back via _handle_message, not via the send future.
        if not _schedule_ws_send(self._app._loop, primary, payload):
            # Schedule failed (e.g. RecursionError / closed loop).
            # No response will ever arrive — abort instead of hanging.
            with self._lock:
                self._events.pop(msg_id, None)
                self._sent_to.pop(msg_id, None)
            return None
        # Secondary: fire-and-forget with a separate id (no event)
        if len(others) > 0:
            with self._lock:
                ff_id = self._next_id
                self._next_id += 1
            msg_copy = dict(msg, id=ff_id)
            ff_payload = json.dumps(msg_copy, cls=JsonEncoder)
            for ws in others:
                _schedule_ws_send(self._app._loop, ws, ff_payload)
        event.wait()
        with self._lock:
            self._sent_to.pop(msg_id, None)
            del self._events[msg_id]
            result = self._results.pop(msg_id, None)
        if result is None:
            # the browser disconnected before answering
            return None
        # Sync Python's _next_wid past any auto-allocated ids the
        # browser used for sub-widgets during widget construction.
        # Otherwise Python's next allocation could collide with one
        # of those auto-assigned wids.
        if (msg.get("type") == "create" and result is not None
                and result.get("type") == "result"):
            js_next = result.get("next_wid")
            if js_next is not None:
                with self._lock:
                    if self._next_wid < js_next:
                        self._next_wid = js_next
        if result.get("type") == "error":
            raise RuntimeError(result["error"])
        return result

    def _push(self, wid, method, *args):
        """Push a call to all browsers except the one that sent the
        current callback.  Fire-and-forget: no result is awaited.
        The call is marked silent so the JS side suppresses callbacks."""
        source = self._callback_source_ws
        targets = [ws for ws in self._connections if ws is not source]
        if not targets:
            return
        with self._lock:
            msg_id = self._next_id
            self._next_id += 1
        try:
            payload = json.dumps({
                "type": "call",
                "id": msg_id,
                "wid": wid,
                "method": method,
                "args": list(args),
                "silent": True,
            }, cls=JsonEncoder)
        except Exception as e:
            self._logger.error(
                f"JSON encode failed for push {method} "
                f"(wid={wid}): {e}",
                exc_info=True)
            return
        for ws in targets:
            _schedule_ws_send(self._app._loop, ws, payload)

    def _alloc_wid(self):
        with self._lock:
            wid = self._next_wid
            self._next_wid += 1
        return wid

    # -- Low-level widget API --

    def _create(self, js_class, *args):
        """Create a JS widget and return its wid.

        If no browser is connected the widget is still allocated locally
        and will be created on the browser side during reconstruction.
        """
        wid = self._alloc_wid()
        resolved = [self._resolve_arg(a) for a in args]
        # print(f"[PY-CREATE] wid={wid} class={js_class}", flush=True)
        self._send({
            "type": "create",
            "wid": wid,
            "class": js_class,
            "args": resolved,
        })
        return wid

    @contextlib.contextmanager
    def batch(self):
        """Apply many updates as one message.

        Every call normally goes to the browser on its own and blocks
        for the reply, and widgets like TreeView re-render on each one.
        For a burst of updates -- a refresh rewriting a few hundred
        cells, say -- that is slow and paints in visible stages.  Inside
        this context the calls are buffered and sent as a single batch
        on exit, which the browser applies with rendering suspended, so
        each widget draws once::

            with tree.get_session().batch():
                for path, col, value in changes:
                    tree.set_cell(path, col, value)

        Widget state is still updated as each call is made -- only the
        traffic is deferred -- so the Python-side model stays correct
        throughout, and a reconnect landing mid-batch reconstructs from
        it correctly.

        Calls made inside a batch return None.  Methods that genuinely
        need an answer from the browser (getters, and the browser-only
        queries) flush the batch first and execute immediately, so
        ordering is preserved.

        Nests: only the outermost block flushes.  The buffer is flushed
        on the way out even if the body raises, because those calls have
        already been applied to the model and dropping them would leave
        the browser diverged from it.
        """
        self._batch_depth += 1
        try:
            yield self
        finally:
            self._batch_depth -= 1
            if self._batch_depth == 0:
                self._flush_batch()

    def _flush_batch(self):
        """Send everything buffered by batch() as one message.

        A browser older than this server won't know the ``batch``
        message -- a page that was loaded before the server was
        upgraded, most commonly.  Rather than failing the caller's
        update, fall back to sending the calls individually and stop
        trying to batch for this connection.  Reloading the page picks
        up the current client and re-enables it.
        """
        calls, self._batch_calls = self._batch_calls, []
        if not calls:
            return None
        # _send handles the no-browser case (and is the single place
        # that policy lives)
        # Fold runs of colour calls into set_colors: one re-render in
        # the browser instead of one per cell.
        calls = coalesce_colour_calls(calls)
        if self._batch_supported:
            self._logger.debug("flushing a batch of %d call(s)", len(calls))
            try:
                return self._send({"type": "batch", "calls": calls})
            except RuntimeError as e:
                if "Unknown message type" not in str(e):
                    raise
                self._batch_supported = False
                self._logger.warning(
                    "browser does not understand batched updates (it is "
                    "running an older pgwidgets-js); sending calls "
                    "individually. Reload the page to re-enable batching.")
        for call in calls:
            self._send({"type": "call", **call})
        return None

    def _needs_result(self, method):
        """True if `method` has to reach the browser now to be useful.

        Getters answer from local state where they can; the ones that
        can't (and the browser-only queries) must not be deferred, or
        the caller gets None where it expected a value.
        """
        return method.startswith("get_") or method in JS_ONLY_METHODS

    def _call(self, wid, method, *args):
        """Call a method on a JS widget.

        Returns None if no browser is connected.
        """
        if self._batch_depth > 0:
            if not self._needs_result(method):
                self._batch_calls.append({"wid": wid, "method": method,
                                          "args": list(args)})
                return None
            # has to go now -- flush what's queued so it stays ordered
            self._flush_batch()

        result = self._send({
            "type": "call",
            "wid": wid,
            "method": method,
            "args": list(args),
        })
        if result is None:
            return None
        return result.get("value")

    def _send_binary(self, wid, method, args, data):
        """Fire-and-forget call that carries a trailing binary payload.

        Sends a JSON header announcing a binary call, then the raw bytes
        as the next WebSocket frame.  The JS side pairs them by arrival
        order and dispatches as ``widget[method](*args, data)``.

        Used for image streaming and similar cases where base64 framing
        in the JSON protocol would inflate the wire size by ~33% and
        burn CPU on encode/decode.
        """
        if not self._connections:
            return
        with self._lock:
            msg_id = self._next_id
            self._next_id += 1
        header = json.dumps({
            "type": "binary-call",
            "id": msg_id,
            "wid": wid,
            "method": method,
            "args": list(args),
        }, cls=JsonEncoder)

        # Send header + binary as an atomic pair on each connection so
        # they can't be interleaved with other sends from another
        # thread.  The pair is wrapped in a single coroutine.
        async def _pair(ws):
            await ws.send(header)
            await ws.send(data)
        for ws in self._connections:
            coro = _pair(ws)
            try:
                fut = asyncio.run_coroutine_threadsafe(coro,
                                                       self._app._loop)
            except RuntimeError as e:
                print(f"[SCHED_BINARY] loop refused coroutine: {e!r}",
                      flush=True)
                coro.close()
                continue
            fut.add_done_callback(_drain_send_exception)

    def _send_binary_chunked(self, wid, method, args, data,
                             chunk_size=512 * 1024,
                             shape=None, dtype=None):
        """Fire-and-forget chunked binary call.

        Splits ``data`` (bytes) into ``chunk_size`` chunks and sends
        them as a ``binary-call-chunked`` announce followed by N
        (``binary-chunk`` JSON + raw binary frame) pairs.  The JS side
        reassembles into a single ``ArrayBuffer`` and dispatches as
        ``widget[method](buffer, *args)``.

        When ``shape`` and ``dtype`` are provided, they are attached to
        the announce header and the JS receiver constructs a typed
        array (``Uint8Array``, ``Float32Array``, …) instead of a raw
        ``ArrayBuffer`` before dispatch.  This is what :class:`Buffer`
        arguments end up doing.

        All chunks for a single transfer ship atomically on each
        connection (one coroutine per connection) so they can't
        interleave with other binary sends from another thread.
        """
        if not self._connections:
            return
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError(
                "_send_binary_chunked: data must be bytes-like, got "
                + type(data).__name__)
        data = bytes(data)
        n = len(data)
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        num_chunks = max(1, (n + chunk_size - 1) // chunk_size)
        with self._lock:
            msg_id = self._next_id
            self._next_id += 1
            transfer_id = self._next_id
            self._next_id += 1
        announce_obj = {
            "type": "binary-call-chunked",
            "id": msg_id,
            "wid": wid,
            "method": method,
            "args": list(args),
            "transfer_id": transfer_id,
            "num_chunks": num_chunks,
        }
        if shape is not None:
            announce_obj["shape"] = list(shape)
        if dtype is not None:
            announce_obj["dtype"] = dtype
        announce = json.dumps(announce_obj, cls=JsonEncoder)
        # Pre-build chunk headers + slices so JSON encoding cost is
        # paid once even if multiple browsers are connected.
        pairs = []
        for ci in range(num_chunks):
            start = ci * chunk_size
            end = min(start + chunk_size, n)
            header = json.dumps({
                "type": "binary-chunk",
                "transfer_id": transfer_id,
                "chunk_index": ci,
                "num_chunks": num_chunks,
                "encoding": "binary",
            }, cls=JsonEncoder)
            pairs.append((header, data[start:end]))

        async def _send_all(ws):
            await ws.send(announce)
            for header, payload in pairs:
                await ws.send(header)
                await ws.send(payload)

        for ws in self._connections:
            coro = _send_all(ws)
            try:
                fut = asyncio.run_coroutine_threadsafe(coro,
                                                       self._app._loop)
            except RuntimeError as e:
                self._logger.warning(
                    "Session %s: loop refused chunked-binary coroutine: %r",
                    self.id, e)
                coro.close()
                continue
            fut.add_done_callback(_drain_send_exception)

    def _listen(self, wid, action, handler):
        """Register a callback listener.

        Multiple handlers can be registered for the same action; all
        will be invoked when the callback fires.  The "listen" message
        is only sent to the browser for the first handler on a given
        action (the JS side already supports multiple listeners).
        """
        key = f"{wid}:{action}"
        handlers = self._callbacks.get(key)
        if handlers is None:
            self._callbacks[key] = [handler]
        else:
            handlers.append(handler)
        # Send the listen message unconditionally.  JS-side _listeners
        # deduplicates by (wid, action), so sending repeatedly is
        # harmless.  Doing it unconditionally handles cases where the
        # JS-side widget was recreated (reconstruct-start clears the
        # JS registry, parent.set_widget can cycle a child, etc.)
        # without our session._callbacks being cleared.
        self._send({
            "type": "listen",
            "wid": wid,
            "action": action,
        })

    def _unlisten(self, wid, action, handler=None):
        """Remove callback listener(s).

        If *handler* is given, only that handler is removed.  If it was
        the last handler for this action the "unlisten" message is sent
        to the browser.  If *handler* is None, all handlers for this
        action are removed.
        """
        key = f"{wid}:{action}"
        if handler is None:
            self._callbacks.pop(key, None)
            self._send({
                "type": "unlisten",
                "wid": wid,
                "action": action,
            })
        else:
            handlers = self._callbacks.get(key)
            if handlers is not None:
                try:
                    handlers.remove(handler)
                except ValueError:
                    pass
                if not handlers:
                    del self._callbacks[key]
                    self._send({
                        "type": "unlisten",
                        "wid": wid,
                        "action": action,
                    })

    def _resolve_arg(self, arg):
        """Convert Widget instances to wire refs in outgoing args."""
        if isinstance(arg, Widget):
            return {"__wid__": arg.wid}
        if isinstance(arg, list):
            return [self._resolve_arg(a) for a in arg]
        if isinstance(arg, dict):
            return {k: self._resolve_arg(v) for k, v in arg.items()}
        return arg

    def _iter_widget_refs(self, value):
        """Yield every Widget instance found anywhere inside *value*
        (lists and dicts are walked recursively).  Used to discover
        widget references embedded in constructor args/options so
        reconstruction can build them in dependency order."""
        if isinstance(value, Widget):
            yield value
        elif isinstance(value, dict):
            for v in value.values():
                yield from self._iter_widget_refs(v)
        elif isinstance(value, (list, tuple)):
            for v in value:
                yield from self._iter_widget_refs(v)

    def _resolve_return(self, val, js_class=None):
        """Convert wire refs back to Widget instances in return values.

        If the wid isn't already tracked (e.g. JS-created MenuAction,
        ToolBarAction, MDISubWindow), a new Widget wrapper is created
        on the fly so Python code can call methods on it.
        """
        if isinstance(val, dict) and "__wid__" in val:
            wid = val["__wid__"]
            widget = self._widget_map.get(wid)
            if widget is not None:
                return widget
            # Auto-wrap JS-created widgets
            cls_name = js_class or val.get("__class__")
            cls = self._widget_classes.get(cls_name, Widget) if cls_name else Widget
            widget = cls._from_existing(self, wid, cls_name or "Widget")
            self._widget_map[wid] = widget
            # Auto-listen for state-syncing callbacks (move, resize).
            # For visual widgets we always listen for 'resize' so that
            # get_size() can return a current value, but we only mark
            # the action as auto-syncing (which triggers push-to-peers
            # and replay-on-reconstruction) when the widget defn
            # actually opts in.  Non-visual Callback-base objects (e.g.
            # TextBufferRef, Timer) get nothing.
            defn = WIDGETS.get(cls_name, {}) if cls_name else {}
            opt_names_set = set(defn.get("options", []))
            all_callbacks = defn.get("callbacks", [])
            is_visual = defn.get("base") != "callback"
            for action in STATE_SYNC_CALLBACKS:
                req_opt = STATE_SYNC_REQUIRES_OPTION.get(action)
                if req_opt is not None:
                    opted_in = req_opt in opt_names_set
                else:
                    opted_in = action in all_callbacks
                if not is_visual:
                    continue
                if action == "resize" or opted_in:
                    key = f"{wid}:{action}"
                    if key not in self._callbacks:
                        self._listen(wid, action, lambda wid, *a: None)
                if opted_in:
                    widget._auto_sync_actions.add(action)
                elif action == "resize":
                    widget._passive_sync_actions.add(action)
            return widget
        if isinstance(val, list):
            return [self._resolve_return(v) for v in val]
        return val

    # -- Widget factory --

    def get_widgets(self):
        """Return a namespace with widget classes bound to this session.

        Usage:
            W = session.get_widgets()
            btn = W.Button("Click me")
            vbox = W.VBox(spacing=8)

        Each attribute is a thin wrapper that passes this session as
        the first argument to the widget class constructor.
        """
        ns = _Namespace()
        session = self

        for js_class, cls in self._widget_classes.items():
            def make_factory(widget_cls):
                def factory(*args, **kwargs):
                    return widget_cls(session, *args, **kwargs)
                factory.__name__ = widget_cls.__name__
                factory.__qualname__ = widget_cls.__qualname__
                return factory

            setattr(ns, js_class, make_factory(cls))

        return ns

    def gui_do(self, func, *args, **kwargs):
        """Schedule a function to run on this session's callback thread.
        Returns immediately without waiting for the result.

        In ``serialized`` mode this queues on the shared main thread.
        In ``per_session`` mode this queues on this session's thread.
        In ``concurrent`` mode this runs directly on the calling thread.
        """
        mode = self._app._concurrency
        if mode == "serialized":
            self._app._cb_queue.put((func, args, kwargs, None))
        elif mode == "per_session":
            self._cb_queue.put((func, args, kwargs, None))
        else:
            func(*args, **kwargs)

    def gui_call(self, func, *args, **kwargs):
        """Schedule a function to run on this session's callback thread
        and block until it completes. Returns the function's return value.

        In ``serialized`` mode this queues on the shared main thread.
        In ``per_session`` mode this queues on this session's thread.
        In ``concurrent`` mode this runs directly on the calling thread.
        """
        mode = self._app._concurrency
        if mode == "concurrent":
            return func(*args, **kwargs)
        q = self._app._cb_queue if mode == "serialized" \
            else self._cb_queue
        result_slot = {'value': None, 'error': None,
                       'event': threading.Event()}
        q.put((func, args, kwargs, result_slot))
        result_slot['event'].wait()
        if result_slot['error'] is not None:
            raise result_slot['error']
        return result_slot['value']

    def walk_widget_tree(self):
        """Yield all widgets in creation/tree order (parents before children).

        Starts from root widgets (those with no parent) and recurses
        depth-first through children.
        """
        def _walk(widget):
            yield widget
            for entry in widget._children:
                child = entry[0]
                yield from _walk(child)

        for root in self._root_widgets:
            yield from _walk(root)

    def make_timer(self, duration=0):
        """Create a Timer (non-visual) and return its widget wrapper."""
        ns = self.get_widgets()
        return ns.Timer(duration=duration)

    # -- Reconstruction --

    # Reverse map: state_key -> setter_method_name for special cases
    _STATE_KEY_TO_SETTER = {v: k for k, v in SPECIAL_SETTERS.items()}
    # e.g. {"size": "resize"}

    # Reverse map: state_key -> callback action that auto-syncs it
    # (e.g. "size" -> "resize", "position" -> "move").  Used during
    # state replay to skip keys that weren't actively opted into via
    # _auto_sync_actions — those were captured passively for getter
    # support but must not be replayed (would pin layout).
    _STATE_KEY_TO_SYNC_ACTION = {v: k for k, v in STATE_SYNC_CALLBACKS.items()}

    # State keys handled by fixed-value methods (show/hide)
    _FIXED_STATE_KEYS = {}
    for _mname, (_key, _val) in FIXED_SETTERS.items():
        _FIXED_STATE_KEYS.setdefault(_key, {})[_val] = _mname
    # e.g. {"visible": {True: "show", False: "hide"}}

    # State keys set by child methods — skip during state replay
    _CHILD_STATE_KEYS = set()  # currently none, but future-proof

    def _transfer_proxy(self, old_widget, new_widget):
        """Transfer callbacks and synced state from an old (proxy) widget
        to a newly created real widget after a factory call replay."""
        if not (isinstance(old_widget, Widget)
                and isinstance(new_widget, Widget)):
            return
        self._replay_cursors(old_widget, new_widget._wid)
        # Transfer user-registered callbacks
        for act, entries in old_widget._registered_callbacks.items():
            for handler, ea, ek, style in entries:
                if style == "on":
                    new_widget.on(act, handler, *ea, **ek)
                else:
                    new_widget.add_callback(act, handler, *ea, **ek)
        # Replay callback-synced state (e.g. ToolBarAction toggle state)
        cls_sync = WIDGET_CALLBACK_SYNC.get(old_widget._js_class, {})
        sync_keys = set()
        for spec in cls_sync.values():
            if isinstance(spec, list):
                sync_keys.update(k for _, k in spec)
            else:
                sync_keys.add(spec)
        for key in sync_keys:
            if key in old_widget._state:
                value = old_widget._state[key]
                setter = f"set_{key}"
                if isinstance(value, tuple):
                    self._call(new_widget._wid, setter, *value)
                else:
                    self._call(new_widget._wid, setter, value)
                new_widget._state[key] = value
        # Re-register auto-sync listeners on the new widget
        for act in cls_sync:
            if act not in new_widget._auto_sync_actions:
                self._listen(new_widget._wid, act,
                             lambda wid, *a: None)
                new_widget._auto_sync_actions.add(act)
        # Replay any state the proxy accumulated (e.g. set_tooltip).
        # Skip passively-captured auto-sync state (size, position): we
        # capture those from callbacks so getters work, but replaying
        # would pin the widget to layout-determined pixel dimensions
        # (same logic as _reconstruct_widget).
        user_set = getattr(old_widget, "_user_set_state", set())
        auto = getattr(old_widget, "_auto_sync_actions", set())
        for key, value in old_widget._state.items():
            if key.startswith("_"):
                continue
            if key in sync_keys:
                continue
            sync_action = self._STATE_KEY_TO_SYNC_ACTION.get(key)
            if (sync_action is not None
                    and key not in user_set
                    and sync_action not in auto):
                continue
            method_name = (self._STATE_KEY_TO_SETTER.get(key)
                           or f"set_{key}")
            if isinstance(value, tuple):
                self._call(new_widget._wid, method_name, *value)
            else:
                self._call(new_widget._wid, method_name, value)
            new_widget._state[key] = value
            # Propagate user-set / auto-sync membership to the new
            # widget so subsequent reconstructions replay consistently.
            if sync_action is not None:
                if key in user_set:
                    new_widget._user_set_state.add(key)
                if sync_action in auto:
                    new_widget._auto_sync_actions.add(sync_action)

    def _ensure_reconstructed(self, widget):
        """Ensure a widget has been created on the JS side.

        During reconstruction, replay calls may reference widgets that
        haven't been reconstructed yet (e.g. a pre-existing Menu passed
        to add_menu).  This creates the widget on the JS side if needed.
        """
        if widget._wid not in self._reconstructed_wids:
            self._reconstruct_widget(widget)

    def _replay_interleaved(self, widget):
        """Replay children attachments and factory calls (add_action,
        add_name, add_separator, etc.) in the original interleaved
        insertion order.

        Both _children and _replay_calls entries carry a sequence
        number at index [3].  We merge the two lists by that number
        so the JS-side DOM order matches the Python-side call order.
        """
        # Build a merged list of (seq, kind, entry_index)
        ops = []
        for i, entry in enumerate(widget._children):
            ops.append((entry[3], "child", i))
        for i, entry in enumerate(widget._replay_calls):
            ops.append((entry[3], "replay", i))
        ops.sort(key=lambda x: x[0])

        for _seq, kind, idx in ops:
            if kind == "child":
                entry = widget._children[idx]
                child, extra_args, child_method = entry[0], entry[1], entry[2]
                # Ensure the child is fully reconstructed first
                self._ensure_reconstructed(child)
                resolved_widget = self._resolve_arg(child)
                resolved_args = [self._resolve_arg(a) for a in extra_args]
                result = self._call(widget._wid, child_method,
                                    resolved_widget, *resolved_args)
                result = self._resolve_return(result)
                if (isinstance(result, Widget) and result is not child):
                    result._child_content = child
            else:
                self._replay_one_factory_call(widget, idx)

    def _replay_one_factory_call(self, widget, i):
        """Replay a single factory call at index i in widget._replay_calls."""
        meth, call_args, old_widget, _seq = widget._replay_calls[i]
        # Ensure any Widget args have been reconstructed first
        for arg in call_args:
            if isinstance(arg, Widget):
                self._ensure_reconstructed(arg)
        resolved = [self._resolve_arg(a) for a in call_args]
        result = self._call(widget._wid, meth, *resolved)
        new_widget = self._resolve_return(result)

        self._transfer_proxy(old_widget, new_widget)

        # Repoint the old widget to the new JS-side wid so user
        # references that held onto old_widget keep working.
        if (isinstance(old_widget, Widget)
                and isinstance(new_widget, Widget)
                and old_widget is not new_widget):
            new_wid = new_widget._wid
            old_widget._wid = new_wid
            self._widget_map[new_wid] = old_widget

        # Recursively replay any sub-tree the proxy accumulated
        # (e.g. items added to a Menu returned by MenuBar.add_name)
        if (isinstance(old_widget, Widget)
                and isinstance(new_widget, Widget)):
            if old_widget._replay_calls:
                new_widget._replay_calls = []
                self._replay_factory_calls_from(
                    old_widget, new_widget)

        # Keep old_widget in the replay entry since it's now
        # repointed and is what the user holds a reference to
        widget._replay_calls[i] = (meth, call_args, old_widget, _seq)

    def _replay_factory_calls_from(self, proxy, real):
        """Recursively replay a proxy widget's factory sub-tree onto a
        real widget.  Called when the proxy accumulated add_name /
        add_action calls before any browser was connected."""
        for entry in proxy._replay_calls:
            meth, call_args, sub_proxy = entry[0], entry[1], entry[2]
            seq = entry[3] if len(entry) > 3 else 0
            resolved = [self._resolve_arg(a) for a in call_args]
            result = self._call(real._wid, meth, *resolved)
            sub_new = self._resolve_return(result)

            self._transfer_proxy(sub_proxy, sub_new)

            # Repoint old proxy to new wid
            if (isinstance(sub_proxy, Widget)
                    and isinstance(sub_new, Widget)
                    and sub_proxy is not sub_new):
                sub_proxy._wid = sub_new._wid
                self._widget_map[sub_new._wid] = sub_proxy

            # Recurse into sub-proxy's own sub-tree
            if (isinstance(sub_proxy, Widget)
                    and isinstance(sub_new, Widget)
                    and sub_proxy._replay_calls):
                sub_new._replay_calls = []
                self._replay_factory_calls_from(sub_proxy, sub_new)

            real._replay_calls.append((meth, call_args, sub_proxy, seq))

    def _replay_cursors(self, widget, wid):
        """Register the custom cursors of a widget in the browser, and
        set the one that it uses.

        Parameters
        ----------
        widget : Widget
            The widget that ``add_cursor()`` was called for.
        wid : int
            Id of the widget in the browser.
        """
        for name, args in widget._cursors.items():
            self._call(wid, "add_cursor", name, *args)
        if widget._cursor_name is not None:
            self._call(wid, "set_cursor", widget._cursor_name)

    def _reconstruct_widget(self, widget):
        """Replay a single widget's creation, state, and callbacks."""
        if widget._wid in self._reconstructed_wids:
            return
        self._reconstructed_wids.add(widget._wid)
        defn = WIDGETS[widget._js_class]

        # 1. Create the widget with its original constructor args.
        #    Ensure any Widget references embedded in the args/options
        #    (e.g. a Label's `menu` option pointing at a Menu widget)
        #    are reconstructed first, so JS can resolve their wids.
        js_args = list(widget._constructor_args)
        if widget._constructor_options:
            js_args.append(dict(widget._constructor_options))
        for w in self._iter_widget_refs(js_args):
            self._ensure_reconstructed(w)
        resolved = [self._resolve_arg(a) for a in js_args]
        self._send({
            "type": "create",
            "wid": widget._wid,
            "class": widget._js_class,
            "args": resolved,
        })

        # The mouse cursor isn't in _state, as other setters are
        self._replay_cursors(widget, widget._wid)

        # Compute which state keys were already set by the constructor
        constructor_keys = set()
        pos_names = defn.get("args", [])
        for i, name in enumerate(pos_names):
            if i < len(widget._constructor_args):
                constructor_keys.add(name)
        for k in widget._constructor_options:
            constructor_keys.add(k)

        # 2a. Replay item lists (e.g. ComboBox items) — these must
        #     come before other state so set_index has items to select.
        item_cfg = ITEM_LIST_CONFIG.get(widget._js_class)
        if item_cfg:
            items = widget._state.get(item_cfg["key"], [])
            append_method = item_cfg["append"]
            for item in items:
                self._call(widget._wid, append_method, item)

        # 2b. Replay state that changed after construction
        #     (Deferred keys like 'visible' are collected and replayed
        #     later by reconstruct(), after all children are attached.)
        for key, value in widget._state.items():
            if key in constructor_keys:
                # Check if value changed from what constructor set
                if key in widget._constructor_options:
                    if value == widget._constructor_options[key]:
                        continue
                else:
                    idx = pos_names.index(key) if key in pos_names else -1
                    if (idx >= 0 and idx < len(widget._constructor_args)
                            and value == widget._constructor_args[idx]):
                        continue

            # Skip keys managed by child methods
            if key in self._CHILD_STATE_KEYS:
                continue

            # Defer show/hide — must happen after the full tree is
            # assembled so the layout engine sees all children.
            if key in self._FIXED_STATE_KEYS:
                continue

            # Defer state that depends on children (e.g. Splitter sizes)
            if key in POST_CHILDREN_STATE_KEYS:
                continue

            # Skip internal tracking keys (e.g. _items)
            if key.startswith("_"):
                continue

            # Skip auto-sync state (size, position) that came in
            # passively via a callback (e.g. layout-determined size).
            # We capture those so getters like get_size()/
            # get_position() work, but replaying them would pin the
            # widget to pixel dimensions and override flex/expanding
            # layout.  Replay only if the user explicitly set the
            # value, or if the widget opted into the sync action
            # (e.g. an interactively-resizable widget).
            sync_action = self._STATE_KEY_TO_SYNC_ACTION.get(key)
            if (sync_action is not None
                    and key not in widget._user_set_state
                    and sync_action not in widget._auto_sync_actions):
                continue

            # Binary-payload state (e.g. set_binary_image) replays via
            # _send_binary / _send_binary_chunked so the bytes go in
            # raw frame(s), not embedded as base64 in JSON.  Large
            # payloads switch to chunked transport automatically.
            if key in BINARY_STATE_KEYS:
                method_name = BINARY_STATE_KEYS[key]
                fmt, data = value
                _send_binary_auto(self, widget._wid, method_name,
                                  [fmt], data)
                continue

            if key in self._STATE_KEY_TO_SETTER:
                method_name = self._STATE_KEY_TO_SETTER[key]
            else:
                method_name = f"set_{key}"

            # Tuple values are unpacked as multiple args
            if isinstance(value, tuple):
                self._call(widget._wid, method_name, *value)
            else:
                self._call(widget._wid, method_name, value)

        # 3. Attach children and replay factory calls (add_action,
        #    add_separator, etc.) in the original interleaved order.
        #    Children are reconstructed on demand via _ensure_reconstructed.
        self._replay_interleaved(widget)

        # 5. Re-register callbacks (save and clear first to avoid
        #    duplicates, since on()/add_callback() append to the list)
        #    Note: factory-created widgets (MenuAction, etc.) have their
        #    callbacks transferred by _transfer_proxy during step 3.
        self._reregister_callbacks(widget)

        # 6. Widgets with a Python-authoritative model (TextSource) push
        #    their full model state (text, tags, cursor) to the freshly
        #    (re)connected browser.  Guard it: a failure here must not abort
        #    reconstruction of the whole widget tree.
        if hasattr(widget, "_reconstruct_model"):
            try:
                widget._reconstruct_model()
            except Exception:
                self._logger.error(
                    "TextSource model reconstruction failed for wid=%s",
                    getattr(widget, "_wid", "?"), exc_info=True)

    def _reregister_callbacks(self, widget):
        """Re-register user callbacks and auto-sync listeners on *widget*.

        Clears both the widget-local _registered_callbacks AND the
        session-level _callbacks entries for this widget, so that the
        re-registration triggers fresh "listen" messages to the JS side
        (the JS-side registry was cleared by reconstruct-start, so we
        must re-send listens, not just store them locally).
        """
        saved_cbs = dict(widget._registered_callbacks)
        widget._registered_callbacks = {}
        # Drop session-level callbacks for this widget so subsequent
        # _listen calls treat them as first-time registrations and
        # actually send the "listen" message to the browser.
        wid = widget._wid
        passive = getattr(widget, "_passive_sync_actions", set())
        for action in list(saved_cbs.keys()):
            self._callbacks.pop(f"{wid}:{action}", None)
        for action in widget._auto_sync_actions:
            self._callbacks.pop(f"{wid}:{action}", None)
        for action in passive:
            self._callbacks.pop(f"{wid}:{action}", None)

        for action, entries in saved_cbs.items():
            for handler, extra_args, extra_kwargs, style in entries:
                if style == "on":
                    widget.on(action, handler, *extra_args, **extra_kwargs)
                else:
                    widget.add_callback(action, handler, *extra_args,
                                        **extra_kwargs)

        # Auto-sync listeners (state-syncing callbacks not covered by
        # user-registered callbacks above)
        for action in widget._auto_sync_actions:
            if action not in widget._registered_callbacks:
                self._listen(widget._wid, action, lambda wid, *a: None)
        # Passive listeners (e.g. 'resize' for getter support on
        # widgets that didn't opt into auto-sync).
        for action in passive:
            if (action not in widget._registered_callbacks
                    and action not in widget._auto_sync_actions):
                self._listen(widget._wid, action, lambda wid, *a: None)

    def _child_method_for(self, parent):
        """Determine which child method a container uses."""
        # Check the widget's definition for which child methods it has
        defn = WIDGETS[parent._js_class]
        methods = defn.get("methods", {})
        if "set_widget" in methods:
            return "set_widget"
        return "add_widget"

    def reconstruct(self):
        """Replay the entire widget tree to all connected browsers.

        Walks the widget tree in creation order and for each widget:
        1. Sends a create message with constructor args
        2. Replays state changes (setters)
        3. Attaches children to parents
        4. Re-registers callbacks

        Sends ``reconstruct-start`` / ``reconstruct-end`` bracket
        messages so the browser can suppress its own callback dispatch
        during reconstruction.

        This is called when a browser reconnects to an existing session.
        """
        # Clean up auto-wrapped widgets (e.g. MDISubWindow, MenuAction)
        # from the previous browser session.  Their JS-side wids are no
        # longer valid; new wrappers will be created during reconstruction.
        tree_wids = {w._wid for w in self.walk_widget_tree()}
        stale = [wid for wid in self._widget_map if wid not in tree_wids]
        for wid in stale:
            self._widget_map.pop(wid, None)

        # Clear all callback handlers — the new browser has no listeners
        # yet, so _listen must re-send "listen" messages for every action.
        self._callbacks.clear()

        self._reconstructed_wids = set()
        self._send({"type": "reconstruct-start",
                    "next_wid": self._next_wid})
        for widget in self.walk_widget_tree():
            self._reconstruct_widget(widget)

        # Deferred state: replay after the full tree is assembled.
        for widget in self.walk_widget_tree():
            # Post-children state (e.g. Splitter sizes)
            for key, value in widget._state.items():
                if key not in POST_CHILDREN_STATE_KEYS:
                    continue

                # Tree/table expanded paths
                if key == "_expanded_paths":
                    if value == "_all":
                        self._call(widget._wid, "expand_all")
                    elif isinstance(value, set):
                        for path in value:
                            self._call(widget._wid, "expand_item",
                                       list(path))
                    continue

                # Tree/table collapsed paths
                if key == "_collapsed_paths":
                    if value == "_all":
                        self._call(widget._wid, "collapse_all")
                    elif isinstance(value, set):
                        for path in value:
                            self._call(widget._wid, "collapse_item",
                                       list(path))
                    continue

                # Tree/table colour overrides are replayed together as
                # batches once the whole state has been walked (see
                # below) -- one round-trip and one browser re-render per
                # batch, rather than per coloured cell.
                if key in TREE_OVERRIDE_REPLAY or key == "_table_style":
                    continue

                # Tree/table column widths (see below)
                if key in ("_optimal_widths", "_column_widths"):
                    continue

                # Tree/table sort
                if key == "_sort":
                    col, asc = value
                    self._call(widget._wid, "sort_by_column", col, asc)
                    continue

                if key in self._STATE_KEY_TO_SETTER:
                    method_name = self._STATE_KEY_TO_SETTER[key]
                else:
                    method_name = f"set_{key}"
                if isinstance(value, tuple):
                    self._call(widget._wid, method_name, *value)
                else:
                    self._call(widget._wid, method_name, value)

            # Column widths: those set one by one override the optimal ones
            if widget._state.get("_optimal_widths"):
                self._call(widget._wid, "set_optimal_column_widths")
            for col, width in widget._state.get("_column_widths", {}).items():
                self._call(widget._wid, "set_column_width", col, width)

            # Colour overrides, batched
            for spec in colour_batches(widget):
                self._call(widget._wid, "set_colors", spec)

            # Show/hide
            for key, value in widget._state.items():
                if key in self._FIXED_STATE_KEYS:
                    method_name = self._FIXED_STATE_KEYS[key].get(value)
                    if method_name:
                        self._call(widget._wid, method_name)

        self._send({"type": "reconstruct-end"})
        self._reconstructed_wids = None

    def close(self):
        """Close all browser connections for this session.

        This triggers the normal disconnect cleanup for each connection.
        The session itself remains in the Application and can accept
        new connections.
        """
        for ws in list(self._connections):
            _schedule_ws_close(self._app._loop, ws)

    def destroy(self):
        """Destroy this session completely.

        Closes all browser connections, stops the per-session thread,
        and removes the session from the Application.
        """
        self.close()

        if self._concurrency_is_per_session:
            self._stop_session_thread()

        with self._app._session_lock:
            self._app._sessions.pop(self._id, None)

    @property
    def _concurrency_is_per_session(self):
        return self._app._concurrency == "per_session"

    def __repr__(self):
        return f"<Session id={self._id}>"


class Application:
    """
    Main entry point for a synchronous pgwidgets application.

    Creates a WebSocket server for widget commands and optionally an HTTP
    server to serve the JS/CSS assets.  Each browser connection gets its
    own Session.

    Parameters
    ----------
    ws_port : int
        WebSocket server port (default 9500).
    http_port : int
        HTTP file server port (default 9501). Ignored if http_server=False.
    host : str
        Bind address (default '127.0.0.1').
    http_server : bool
        Whether to start the built-in HTTP server (default True).
        Set to False if you are serving the pgwidgets static files
        from your own HTTP/HTTPS server (e.g. Flask, FastAPI, nginx).
    concurrency_handling : str
        How widget callbacks are dispatched.  One of:

        ``"per_session"`` (default)
            Each session gets its own thread.  Callbacks within a
            session are dispatched sequentially on that thread, but
            different sessions run concurrently.  No locks needed
            within a session.
        ``"serialized"``
            All callbacks from all sessions are dispatched on the
            main thread inside run().  Simple single-threaded model,
            but one slow callback blocks every session.
        ``"concurrent"``
            Each callback fires on its own daemon thread.  Maximum
            concurrency, but the caller must manage thread safety
            for any shared state.
    max_sessions : int or None
        Maximum number of concurrent sessions (default 1).
        Set to None for unlimited.  When the limit is reached, new
        connections are held until an existing session disconnects.
    logger : logging.Logger or None
        Logger for status messages.  If None (default), a null logger
        is used and no output is produced.
    """

    def __init__(self, ws_port=9500, http_port=9501, host="127.0.0.1",
                 http_server=True, concurrency_handling="per_session",
                 max_sessions=1, logger=None, ws_sock=None):
        if concurrency_handling not in _CONCURRENCY_MODES:
            raise ValueError(
                f"concurrency_handling must be one of "
                f"{_CONCURRENCY_MODES!r}, got {concurrency_handling!r}")
        self._host = host
        # ws_sock, if provided, is a bound TCP socket the WebSocket
        # server should adopt directly.  This removes the TOCTOU race
        # that would otherwise exist between "find a free port" and
        # "bind that port" — the caller binds, hands the socket in,
        # and we never release the port between the two steps.
        # ``ws_port`` is read back from the socket so logging /
        # introspection still report a useful value.
        self._ws_sock = ws_sock
        if ws_sock is not None:
            self._ws_port = ws_sock.getsockname()[1]
        else:
            self._ws_port = ws_port
        self._http_port = http_port
        self._use_http_server = http_server
        self._concurrency = concurrency_handling
        self._max_sessions = max_sessions

        if logger is None:
            logger = logging.getLogger("pgwidgets")
            logger.addHandler(logging.NullHandler())
        self._logger = logger

        self._favicon_path = Path(get_static_path()) / "icons" / "pgicon.svg"

        self._sessions = {}          # session_id -> Session
        self._next_session_id = 1
        self._session_lock = threading.Lock()
        self._on_connect = None      # user callback: fn(session)
        self._on_disconnect = None   # user callback: fn(session)
        self._cb_queue = queue.Queue()  # for "serialized" mode

        # Custom-font registry.  Each entry is
        # ``{id, family, weight, style, bytes, mime}``; ``id`` is a
        # monotonic int used as the path component of the HTTP URL
        # the browser fetches the font from.  ``_default_font`` is
        # ``{family, size, weight, style}`` or ``None``.
        self._fonts = []
        self._fonts_by_id = {}
        self._next_font_id = 1
        self._default_font = None
        self._font_lock = threading.Lock()

        self._loop = None
        self._shutdown = threading.Event()
        self._thread = None
        self._session_semaphore = None  # initialized in start()

        # build widget classes once, shared by all sessions
        self._widget_classes = build_all_widget_classes()

    def on_connect(self, handler):
        """Register a callback invoked when a new session is created.

        The handler receives one argument: the Session object.  Use it
        to build the UI for that session::

            def on_connect(session):
                Widgets = session.get_widgets()
                top = Widgets.TopLevel(title="Hello")
                top.show()

            app.on_connect(on_connect)

        Can also be used as a decorator::

            @app.on_connect
            def setup(session):
                ...
        """
        self._on_connect = handler
        return handler

    def on_disconnect(self, handler):
        """Register a callback invoked when a session disconnects.

        The handler receives one argument: the Session object.
        Can also be used as a decorator.
        """
        self._on_disconnect = handler
        return handler

    def register_widget(self, cls, name=None):
        """Register a widget subclass so it appears in
        ``session.get_widgets()`` with the session pre-bound.

        After registering, instances can be created without explicitly
        passing the session::

            class StatusButton(Button):
                def __init__(self, session, text, **kwargs):
                    super().__init__(session, text, **kwargs)
                    ...

            app.register_widget(StatusButton)

            @app.on_connect
            def setup(session):
                W = session.get_widgets()
                btn = W.StatusButton("Go")   # session auto-injected

        Parameters
        ----------
        cls : type
            Widget subclass.  Its constructor must accept ``session`` as
            the first positional argument.
        name : str, optional
            Attribute name under ``session.get_widgets()``.  Defaults
            to ``cls.__name__``.
        """
        if name is None:
            name = cls.__name__
        self._widget_classes[name] = cls
        return cls

    # ----- Custom font registration ---------------------------

    def register_font(self, family, source, *,
                      weight="normal", style="normal"):
        """Register a custom font with the application.

        Browsers receive a ``@font-face``-equivalent declaration
        through the JS ``FontFace`` API, so any widget that does
        ``set_font(family, ...)`` thereafter renders with this
        face.  Multiple registrations for the same ``family`` but
        different ``weight`` / ``style`` combine into a single
        font family with multiple faces.

        Parameters
        ----------
        family : str
            CSS font-family name to expose to widgets.
        source : str | os.PathLike | bytes | bytearray | memoryview
            Path to a font file (``.ttf`` / ``.otf`` / ``.woff`` /
            ``.woff2``) or raw font bytes.
        weight : str
            CSS ``font-weight`` -- ``'normal'``, ``'bold'``, or a
            numeric string (``'100'`` ... ``'900'``).
        style : str
            CSS ``font-style`` -- ``'normal'``, ``'italic'``, or
            ``'oblique'``.

        Returns
        -------
        int
            The registration id (rarely needed; callers usually
            just refer to the font by ``family``).
        """
        if isinstance(source, (bytes, bytearray, memoryview)):
            data = bytes(source)
            mime = "font/ttf"
        else:
            p = Path(source)
            data = p.read_bytes()
            ext = p.suffix.lower()
            mime = _FONT_MIME.get(ext, "font/ttf")
        with self._font_lock:
            font_id = self._next_font_id
            self._next_font_id += 1
            entry = {
                "id": font_id,
                "family": str(family),
                "weight": str(weight),
                "style": str(style),
                "bytes": data,
                "mime": mime,
            }
            self._fonts.append(entry)
            self._fonts_by_id[font_id] = entry
        # Push to any already-connected sessions so live UIs pick
        # the font up without a reconnect.
        msg = self._font_register_msg(entry)
        for session in list(self._sessions.values()):
            try:
                session._send(msg)
            except Exception:
                pass
        return font_id

    def set_default_font(self, family, *, size=None,
                         weight=None, style=None):
        """Set the document-level default font.

        Writes ``--pg-default-font-family`` / ``--pg-default-font-size``
        / ``--pg-default-font-weight`` / ``--pg-default-font-style``
        CSS variables on ``:root``; the base pgwidgets stylesheet
        consumes these so any widget that hasn't been given an
        explicit ``set_font(...)`` follows the default.

        Pass ``family=None`` to clear the default and fall back to
        the built-in stylesheet."""
        if family is None:
            self._default_font = None
        else:
            self._default_font = {
                "family": str(family),
                "size":   None if size is None else float(size),
                "weight": None if weight is None else str(weight),
                "style":  None if style is None else str(style),
            }
        msg = self._font_default_msg()
        for session in list(self._sessions.values()):
            try:
                session._send(msg)
            except Exception:
                pass

    def open_url(self, url):
        """Ask the connected browser(s) to open *url* in a new tab/window.

        Fire-and-forget app-level command (mirrors set_default_font's
        per-session send).  This opens the link in the *user's* browser
        rather than on the host running Python.
        """
        msg = {"type": "open-url", "url": str(url)}
        for session in list(self._sessions.values()):
            try:
                session._send(msg)
            except Exception:
                pass

    def _font_register_msg(self, entry):
        return {
            "type": "register-font",
            "id": entry["id"],
            "family": entry["family"],
            "weight": entry["weight"],
            "style": entry["style"],
            "url": f"/_pgwidgets/font/{entry['id']}",
        }

    def _font_default_msg(self):
        return {
            "type": "set-default-font",
            "font": self._default_font,
        }

    def _replay_fonts_to_session(self, session):
        """Push the full font registry + default font to a freshly
        connected (or reconnecting) session before any user code
        creates widgets.  Called from ``_on_session_open``."""
        with self._font_lock:
            fonts = list(self._fonts)
            default = self._default_font
        for entry in fonts:
            try:
                session._send(self._font_register_msg(entry))
            except Exception:
                pass
        if default is not None:
            try:
                session._send(self._font_default_msg())
            except Exception:
                pass

    def _get_font_bytes(self, font_id):
        """Return ``(bytes, mime)`` for a registered font, or
        ``(None, None)`` if unknown.  Called by the HTTP handler."""
        with self._font_lock:
            entry = self._fonts_by_id.get(font_id)
        if entry is None:
            return None, None
        return entry["bytes"], entry["mime"]

    def start(self):
        """Start the WebSocket server (and HTTP server if enabled).

        Call this after construction and any customisation.  Subclasses
        can override to add extra setup before or after the servers start.
        """
        # Promote all warnings to exceptions while debugging.  This
        # surfaces things like "coroutine was never awaited" with a
        # full traceback at the point of creation, which avoids
        # logger-level recursion that can mask the real cause.
        # import warnings
        # warnings.filterwarnings('error')
        self._shutdown = threading.Event()
        self._loop = asyncio.new_event_loop()
        if self._max_sessions is not None:
            self._session_semaphore = asyncio.Semaphore(
                self._max_sessions)

        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

        if self._use_http_server:
            self._start_http_server()
            self._logger.info(f"Open {self.url} in a browser to connect.")
        self._logger.info(f"WebSocket on ws://{self._host}:{self._ws_port}")

    def _run_loop(self):
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._serve_ws())

    async def _serve_ws(self):
        if self._ws_sock is not None:
            async with websockets.serve(self._ws_handler,
                                        sock=self._ws_sock):
                await asyncio.Future()
        else:
            async with websockets.serve(self._ws_handler, self._host,
                                        self._ws_port):
                await asyncio.Future()

    async def _ws_handler(self, ws):
        # Init handshake: send init, receive ack which may contain
        # session_id + token for reconnection.
        await ws.send(json.dumps({"type": "init", "id": 0},
                                 cls=JsonEncoder))
        ack_data = await ws.recv()
        ack = json.loads(ack_data)
        reconnect_sid = ack.get("session_id")
        reconnect_token = ack.get("token")

        # If the browser provided a session_id:
        #  - matches existing + token matches → reconnect
        #  - matches existing + token mismatch → reject (4001)
        #  - no matching session → auto-create with browser's id+token
        #    so the URL/credentials persist across server restarts
        # If the browser did NOT provide a session_id, auto-allocate
        # a fresh session with a new token.
        session = None
        is_reconnect = False
        if reconnect_sid is not None:
            with self._session_lock:
                existing = self._sessions.get(reconnect_sid)
            if existing is not None:
                if (reconnect_token is not None
                        and existing.token == reconnect_token):
                    session = existing
                    is_reconnect = True
                    self._logger.info(
                        f"Session {reconnect_sid}: browser reconnecting.")
                else:
                    # Token mismatch on existing session — real conflict.
                    self._logger.warning(
                        f"Rejected connection: invalid credentials for "
                        f"session_id={reconnect_sid}.")
                    await ws.close(4001, "Invalid session credentials")
                    return

        if session is None:
            # New session (either no id from browser, or browser's id
            # is unknown to this server — e.g. after a restart).
            if self._session_semaphore is not None:
                await self._session_semaphore.acquire()

            with self._session_lock:
                if reconnect_sid is not None:
                    # Honor the browser's id and token so the URL
                    # remains stable across restarts.
                    session_id = reconnect_sid
                    if (isinstance(session_id, int)
                            and session_id >= self._next_session_id):
                        self._next_session_id = session_id + 1
                    session_token = reconnect_token
                else:
                    session_id = self._next_session_id
                    self._next_session_id += 1
                    session_token = None  # auto-generate

            session = Session(self, session_id, ws=ws, token=session_token)

            if self._concurrency == "per_session":
                session._start_session_thread()

            with self._session_lock:
                self._sessions[session_id] = session

        else:
            # Reconnecting — add this connection to the existing session.
            session.add_connection(ws)

        # Send the session ID and token so the browser can store them.
        await ws.send(json.dumps({
            "type": "session-info",
            "session_id": session.id,
            "token": session.token,
        }, cls=JsonEncoder))

        if is_reconnect:
            # Dispatch reconstruction to the session thread — calling
            # reconstruct() here on the asyncio thread would deadlock
            # because _send() blocks with event.wait() while the event
            # loop that must process ws.send() is also blocked.
            def do_reconstruct():
                # Replay the font registry before reconstruct() so any
                # widget reconstructed with ``set_font(...)`` finds the
                # face already declared.
                self._replay_fonts_to_session(session)
                self._logger.info(
                    f"Session {session.id}: reconstructing UI.")
                session._reconstructing = True
                try:
                    session.reconstruct()
                finally:
                    session._reconstructing = False
                self._logger.info(
                    f"Session {session.id}: reconstruction complete.")
            self._dispatch(session, do_reconstruct, ())
        else:
            self._logger.info(f"Session {session.id} connected.")

            def do_connect():
                # Replay fonts before the user callback so any widget
                # the user builds with ``set_font(family, ...)`` sees
                # the face already declared.
                self._replay_fonts_to_session(session)
                if self._on_connect:
                    self._on_connect(session)
            self._dispatch(session, do_connect, ())

        try:
            async for message in ws:
                session._callback_source_ws = ws
                session._handle_message(message)
                session._callback_source_ws = None
        finally:
            session.remove_connection(ws)

            self._logger.info(
                f"Session {session.id}: browser disconnected "
                f"({len(session._connections)} remaining).")

            if self._on_disconnect:
                self._dispatch(session, self._on_disconnect, (session,))

            # Session stays in self._sessions for potential reconnection.
            # Only removed when session.destroy() is called.

            if not is_reconnect and self._session_semaphore is not None:
                self._session_semaphore.release()

    def create_session(self, session_id=None, token=None):
        """Create a session without a browser connection.

        The session is registered immediately and can have its widget
        tree built up before any browser connects.  When a browser
        connects and presents the matching session ID and token, the
        existing session's UI will be reconstructed in that browser.

        Parameters
        ----------
        session_id : str or int or None
            An explicit session ID.  If None, one is auto-allocated.
        token : str or None
            An explicit security token for reconnection.  If None, one
            is auto-generated.

        Returns
        -------
        Session
            The newly created session.
        """
        with self._session_lock:
            if session_id is None:
                # skip ids already taken by explicitly-created sessions
                # (e.g. a pre-created default session) so we never
                # silently overwrite an existing session
                session_id = self._next_session_id
                self._next_session_id += 1
                while session_id in self._sessions:
                    session_id = self._next_session_id
                    self._next_session_id += 1
            elif session_id in self._sessions:
                # If the existing session was auto-created by a browser
                # reconnect with the same token, return it so the user's
                # code can build the UI on the live session instead of
                # erroring out.  Otherwise treat as a real conflict.
                existing = self._sessions[session_id]
                if token is not None and existing.token == token:
                    self._logger.info(
                        f"Session {session_id} already exists with "
                        f"matching token; reusing it.")
                    return existing
                raise ValueError(
                    f"Session {session_id!r} already exists")

        session = Session(self, session_id, token=token)

        # Start per-session callback thread if needed.
        if self._concurrency == "per_session":
            session._start_session_thread()

        with self._session_lock:
            self._sessions[session_id] = session

        self._logger.info(
            f"Session {session_id} created (no browser).")
        return session

    def _dispatch(self, session, handler, args):
        """Dispatch a callable according to the concurrency mode."""
        mode = self._concurrency
        if mode == "serialized":
            self._cb_queue.put((handler, args, {}, None))
        elif mode == "per_session":
            session._cb_queue.put((handler, args, {}, None))
        else:
            threading.Thread(
                target=handler, args=args, daemon=True
            ).start()

    def _start_http_server(self):
        static_path = str(get_static_path())
        remote_html = get_remote_html()
        favicon_path = self._favicon_path
        ws_host = self._host
        ws_port = self._ws_port
        app = self

        class Handler(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=static_path, **kwargs)

            def do_GET(self):
                # serve remote.html at the root, with WS URL injected
                # Strip query string for path matching (e.g. /?session=1)
                path = self.path.split("?")[0]
                # Custom-font registry: /_pgwidgets/font/<id> serves
                # the bytes the app registered via ``register_font``.
                # ``Cache-Control: immutable`` is safe because the
                # registry assigns a fresh id on every call -- the
                # URL is content-stable for the lifetime of the
                # registration.
                if path.startswith("/_pgwidgets/font/"):
                    try:
                        font_id = int(path.rsplit("/", 1)[-1])
                    except ValueError:
                        self.send_error(404)
                        return
                    data, mime = app._get_font_bytes(font_id)
                    if data is None:
                        self.send_error(404)
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", mime)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header(
                        "Cache-Control", "public, max-age=31536000, immutable")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if path == "/" or path == "/index.html":
                    html = remote_html.read_text(encoding="utf-8")
                    inject = (
                        f'<script>window.PGWIDGETS_WS_URL'
                        f' = "ws://{ws_host}:{ws_port}";</script>\n')
                    html = html.replace("<head>",
                                        "<head>\n" + inject, 1)
                    body = html.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type",
                                     "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                # serve the favicon
                if self.path == "/favicon.svg" or self.path == "/favicon.ico":
                    if favicon_path and favicon_path.is_file():
                        mime, _ = mimetypes.guess_type(str(favicon_path))
                        self.send_response(200)
                        self.send_header("Content-Type",
                                         mime or "image/svg+xml")
                        self.end_headers()
                        self.wfile.write(favicon_path.read_bytes())
                    else:
                        self.send_error(404)
                    return
                super().do_GET()

            def log_message(self, format, *args):
                pass  # suppress HTTP logs

        # NOTE: each connection has its own thread, since browsers open some
        # in advance that stay idle, and that would hold up the others
        self._httpd = http.server.ThreadingHTTPServer(
            (self._host, self._http_port), Handler)
        self._http_thread = threading.Thread(
            target=self._httpd.serve_forever, daemon=True)
        self._http_thread.start()

    @property
    def sessions(self):
        """Dict of active sessions (session_id -> Session)."""
        with self._session_lock:
            return dict(self._sessions)

    @property
    def url(self):
        """URL to open in a browser to connect (built-in server only)."""
        if self._use_http_server:
            return f"http://{self._host}:{self._http_port}/"
        return None

    @property
    def static_path(self):
        """Path to the pgwidgets static files directory.
        Useful when serving files from your own HTTP server."""
        return get_static_path()

    @property
    def remote_html(self):
        """Path to the remote.html connector page.
        Useful when serving from your own HTTP server."""
        return get_remote_html()

    def set_favicon(self, path):
        """Set a custom favicon for the built-in HTTP server.

        Call this before start() to override the default pgwidgets icon.

        Parameters
        ----------
        path : str or Path
            Path to an image file (SVG, PNG, ICO, etc.).
        """
        self._favicon_path = Path(path)

    # -- Main loop --

    def close(self):
        """Close all sessions and stop the application.

        Destroys every session (closing browser connections and stopping
        per-session threads), stops the HTTP server (if running), and
        signals run() to return.
        """
        # Destroy all sessions.
        with self._session_lock:
            sessions = list(self._sessions.values())
        for session in sessions:
            session.destroy()

        # Stop the HTTP server.
        if hasattr(self, '_httpd'):
            self._httpd.shutdown()

        # Signal run() to return.
        self._shutdown.set()

    def run(self):
        """Start servers and block forever processing callbacks. Ctrl-C to exit.

        Calls start() automatically if it hasn't been called yet.

        In ``serialized`` mode, callbacks are dispatched on this thread.
        In ``per_session`` and ``concurrent`` modes, callbacks run on
        other threads; this method simply sleeps.
        """
        if self._loop is None:
            self.start()
        try:
            if self._concurrency == "serialized":
                _run_queue_loop(self._cb_queue, self._shutdown,
                                self._logger)
            else:
                self._run_idle_loop()
        except KeyboardInterrupt:
            pass
        finally:
            self._logger.info("Shutting down.")

    def process_events(self, timeout=0.1):
        """Process pending callbacks for up to *timeout* seconds, then return.

        Use this instead of :meth:`run` when you want to control the
        main loop yourself::

            app.start()
            while not done:
                # ... your own work ...
                app.process_events(0.05)

        In ``serialized`` mode, callbacks are dispatched on the calling
        thread (just like :meth:`run`).  In ``per_session`` and
        ``concurrent`` modes, callbacks already run on their own threads
        so this method simply yields control briefly.

        A *timeout* of ``0`` drains every callback currently queued and
        returns immediately without blocking -- useful when pumping from
        within another event loop (e.g. a Jupyter kernel's asyncio loop).

        Parameters
        ----------
        timeout : float
            Maximum seconds to spend processing events (default 0.1).
            Use ``0`` for a non-blocking drain of the pending queue.
        """
        if self._concurrency == "serialized":
            non_blocking = (timeout == 0)
            deadline = time.monotonic() + timeout
            while not self._shutdown.is_set():
                if non_blocking:
                    try:
                        handler, args, kwargs, result_slot = \
                            self._cb_queue.get_nowait()
                    except queue.Empty:
                        break
                else:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    try:
                        handler, args, kwargs, result_slot = \
                            self._cb_queue.get(timeout=min(remaining, 0.5))
                    except queue.Empty:
                        continue
                try:
                    rv = handler(*args, **kwargs)
                    if result_slot is not None:
                        result_slot['value'] = rv
                except Exception as e:
                    if result_slot is not None:
                        result_slot['error'] = e
                    else:
                        self._logger.error(
                            "Exception in callback handler",
                            exc_info=True)
                finally:
                    if result_slot is not None:
                        result_slot['event'].set()
        else:
            time.sleep(min(timeout, 0.05))

    def _run_idle_loop(self):
        """Sleep until shutdown is signalled."""
        while not self._shutdown.is_set():
            self._shutdown.wait(timeout=1)
