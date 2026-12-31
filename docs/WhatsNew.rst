What's New
==========

Recent changes — since ``v0.6.0``
---------------------------------

* TreeView and TableView: when no browser is connected, methods that return
  a collection (e.g. ``get_selected()``, ``get_expanded()``) return an empty
  one, as in the browser, instead of ``None``; and ``get_subtree()`` returns
  the whole tree.
* The cursor set with ``set_cursor()``, and the custom ones registered with
  ``add_cursor()``, are kept when a browser reconnects, also if this was
  done before one was connected.
* TreeView and TableView: the column widths set with
  ``set_optimal_column_widths()`` and ``set_column_width()`` are kept when a
  browser reconnects.  So are those that the user changed by dragging, with
  a pgwidgets-js later than 0.6.0, which has a new callback for it,
  ``column_resized``.
* The built-in web server no longer waits for one connection to finish before
  answering another, which could make a page slow to load.

Recent changes — since ``v0.5.3``
---------------------------------

* Requires pgwidgets-js >= 0.6.0.  See also `What's New
  <https://pgwidgets-js.readthedocs.io/en/latest/WhatsNew.html>`_ there: e.g.
  a Dial has a new look, a ToolBar that is too small for its contents can be
  scrolled, and minimized sub-windows no longer cover each other.
* **Behavior changes** in pgwidgets-js: TreeView and TableView no longer make
  ``selected`` if the program deselects something; ``set_state()`` of a
  RadioButton no longer makes ``activated``, and a button that the user
  deselects by selecting another one makes it, too; and ``set_font()`` of a
  Frame sets the font of the title, and not of the contents.
* SpinBox, Slider and Dial: ``get_value()`` now gives the value that the
  browser shows: within the limits (also after ``set_limits()``), and
  before the first change, when it was ``None``.
* RadioButton: ``get_state()`` is now false for a button that has been
  deselected by selecting another one of its group.
* ComboBox: after deleting or inserting an item, ``get_text()`` and
  ``get_index()`` agree with the browser.
* GridBox: the session follows inserted, appended and deleted rows and
  columns, and a widget that takes the place of another one in a cell, so
  a reconnecting browser gets the same grid.  Deleting a row or column that
  doesn't exist raises a ``ValueError``.
* Box, VBox, HBox, ButtonBox and Dialog: ``insert_widget()`` keeps the
  position of the child, which was lost when a browser reconnected.
* Async sessions: fixed adding to a menu made by another one's
  ``add_name()`` or ``add_menu()``, which raised an ``AttributeError``.
* MDIWidget: ``move_child()`` and ``resize_child()`` also work before a
  browser connects, and a browser that connects later shows the sub-windows
  with their position, size and state.  New methods
  ``set_child_state()``, ``get_child_state()`` and ``lower_child()``, and
  callback ``window-state``.
* Dial: new options ``wrap``, ``marks`` and ``marks_only``, and methods
  ``set_wrap()``, ``set_marks()`` and ``set_value_position()``.
* Frame: new option ``title_pos`` and method ``set_title_pos()``.
* GridBox: new methods ``set_row_stretch()`` and ``set_column_stretch()``,
  and options ``row_stretch`` and ``column_stretch``.
* Dialog: new methods ``raise_()``, ``lower()``, ``set_window_state()`` and
  ``get_window_state()``, as with a TopLevel.
* TopLevel: new window state ``"fullscreen"``.
* TextEntry and TextEntrySet: new method ``set_editable()``.
* TopLevel: a window that is maximized is no longer moved to its normal
  position when a browser reconnects.
* TopLevel: ``get_window_state()`` is ``"normal"`` before the first change,
  instead of ``None``.
* TabWidget, StackWidget and MDIWidget: ``set_index()`` with an index that
  doesn't exist no longer changes what ``get_index()`` gives.

Recent changes — since ``v0.5.0``
---------------------------------

* FileBrowser: the filters added with ``add_ext_filter()`` are now active
  when the dialog opens (it used to show all files until the user chose a
  filter).  With several categories, the first choice is all of them
  combined; "All Files" is now the last one.
* FileBrowser: ``set_mode("files")`` now lets the user select several
  files; before, only ``mode="files"`` in the constructor did.
* Requires pgwidgets-js >= 0.5.3.
* MDIWidget: new ``closable`` option (default ``True``), for sub-windows
  without a close button.
* MDIWidget: **behavior change** -- ``page-close`` no longer closes the
  sub-window: the session no longer drops the child, and (with
  pgwidgets-js 0.5.2) the browser no longer closes it.  As
  with a TabWidget, the application closes it in its ``page-close``
  callback, with ``close_child(child)`` or ``remove(child)``, and so can
  ask the user first, or keep it.
* ``MDIWidget.close_child()`` and ``TabWidget.close_widget()`` now take
  the child out of the session's record, as ``remove()`` does, so a
  reconnecting browser no longer gets the closed sub-window or tab back.
* Fixed a call that waits for its result from the browser (e.g. one
  that changes a widget) waiting forever when the browser disconnected
  before answering: an application shutting down as its browser page
  closed could hang.  The call now returns ``None``, as when no browser
  is connected (sync and async sessions).
* TabWidget, StackWidget and MDIWidget: new ``set_tab_title(child,
  title)``, to change the title of a tab (or MDI sub-window) after it has
  been added.  The session keeps the new title, so a reconnecting browser
  shows it.  This needs pgwidgets-js 0.5.2, which adds the method in
  the browser.
* FileBrowser: ``set_mode()`` now changes the label of the OK button
  ("Open", "Save" or "Select"); it was set only when the browser was
  made.  In "directory" mode, OK with no folder selected chooses the
  folder being shown (as the Qt and GTK file dialogs do), instead of
  doing nothing.

Recent changes — since ``v0.4.3``
---------------------------------

* TabWidget: tabs can be dragged between TabWidgets and detached, with
  the new pgwidgets-js ``movable``, ``detachable`` and ``group`` options
  and ``page-move``, ``page-reorder`` and ``page-detach`` callbacks.
* The session follows every tab move, whether made in code
  (``insert_widget()``, ``move_tab()``, ``move_tab_from()``, ``remove()``)
  or by the user dragging a tab: tab order and the current tab are kept,
  so a reconnecting browser gets the same layout, and the move is pushed
  to the session's other browsers.
* TabWidget ``insert_widget()`` inserts at the given position (it used to
  be replayed at the end on reconnect).
* These need the pgwidgets-js release after 0.4.3; the dependency floor
  will be raised when it is out.

Recent changes — since ``v0.4.2``
---------------------------------

TreeView / TableView: a column can opt out of the header-click sort
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

A column descriptor can carry ``"sortable": False`` to take that column
out of the header-click sort on an otherwise sortable table.  It guards
against an accidental sort on a column whose values are all equal --
the sort leaves nothing on screen to show it happened, and the next
edit in that column re-sorts the rows and makes the edited row jump.
The flag gates the user's click only, so ``sort_by_column()`` still
works on an opted-out column.  Nothing changed on this side -- column
descriptors go to the browser as given -- but the browser honours the
flag from pgwidgets-js 0.4.3, which the dependency floor now requires.

TreeView / TableView: the column list is a private copy
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``set_columns(columns)`` and the ``columns=`` constructor option now
keep a copy of the list they are given, as ``set_tree()`` and
``set_rows()`` already did.  ``insert_column()``, ``append_column()``
and ``delete_column()`` edit the stored list in place, and before this
they edited the caller's list along with it; equally, a caller that
kept editing its own list changed what a reconnect replayed.

Recent changes — since ``v0.4.0``
---------------------------------

TreeView: selecting from code needs pgwidgets-js 0.4.2
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``select_path(path)``, ``select_paths(paths)`` and ``select_all()``
select, as their signatures say.  Nothing changed on this side: the
generated proxy forwards only the arguments it was given, so a call
that leaves ``state`` off sent nothing for it, and the browser used to
read that as "deselect" -- the row never highlighted,
``get_subtree('selected')`` stayed empty, and ``select_all()`` cleared
the selection instead of filling it.  pgwidgets-js 0.4.2 defaults the
argument, and the dependency floor now requires it.

Dragging a column divider in the browser also resizes just that column
now, qt-style, instead of taking the width out of the next one, and the
last column has a divider of its own.

TextSource: scroll alignment and caret styling
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``scroll_to_ref(ref, align)`` and ``scroll_to_lineno(lineno, align)``
take an alignment -- ``'nearest'`` (the default, as before),
``'center'`` or ``'top'`` -- and pass it to the browser alongside the
offset.  A search that scrolls to its match can now put the match in
the middle of the view rather than merely bringing it into sight.

``set_cursor_style(style, color)`` picks a ``'line'`` or ``'block'``
caret in any colour, and ``get_cursor_style()`` reads the pair back.
The choice is part of the model, replayed from
``_reconstruct_model()``, so a browser that (re)connects gets the caret
along with everything else.  It is styled through the browser's own
``caret-color`` / ``caret-shape``, so it shows only while the editor
has the focus.

These need the matching methods in pgwidgets-js 0.4.1, which the
dependency floor now requires.

Recent changes — since ``v0.3.5``
---------------------------------

TreeView / TableView: Python-authoritative model, batched updates
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Python is now the source of truth for the tree/table model, so a
browser reconnect rebuilds the *current* state instead of replaying
the original snapshot.  Previously only the bulk setters were tracked,
so later mutations were fire-and-forget: a reconnect silently reverted
every change made since the last full load and dropped the colour
overrides entirely.

* All the incremental edits -- ``set_cell``, ``add_item`` /
  ``remove_item`` / ``remove_items``, ``add_tree`` / ``delete_tree``,
  and the row / column edits -- now apply to the stored model, so they
  survive reconnect.  Bulk setters deep-copy their input, so a caller
  that keeps editing the structure it passed in can't corrupt the model.
* Colour overrides accumulate per cell / row / column / table and are
  replayed after the data on reconnect, in chunked ``set_colors``
  batches rather than one call per cell.
* ``update_tree`` diffs against the model and sends only the deltas, so
  the browser keeps its expansion state, cell styles, and any open
  editor.
* ``Session.batch()`` (and ``widget.batch()``) buffers a burst of calls
  into a single ``batch`` message; runs of colour calls fold into
  ``set_colors``, so a plain per-cell loop still redraws once.  State
  updates as each call is made, so a reconnect mid-batch still
  reconstructs correctly, and a browser predating the batch message
  falls back to individual calls.
* Fixed expand/collapse tracking after ``expand_all()`` /
  ``collapse_all()`` (the ``"_all"`` sentinel raised ``AttributeError``
  in the websocket handler when a node was later expanded or
  collapsed).

Recent changes — since ``v0.3.0``
---------------------------------

``Application.open_url``
~~~~~~~~~~~~~~~~~~~~~~~~~

A new method asks the connected browser(s) to open a URL in a new
tab/window (``window.open``):

.. code-block:: python

   app.open_url('https://example.com/')

This opens the link in the *user's* browser rather than on the host
running Python.  It is a fire-and-forget, per-session broadcast (like
``set_default_font``) and is available on both the sync and async
``Application``.  (Note: a browser popup blocker may suppress it if
the originating user-activation has lapsed.)

Containers report their children: ``get_children``
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``Frame``, ``Expander``, ``TopLevel`` and ``Page`` (single-child
containers) and the menu / toolbar widgets ``Menu``, ``MenuBar`` and
``ToolBar`` are now container widgets, so their generated wrappers
expose the container method set -- ``get_children`` / ``num_children``
/ ``remove`` / ``remove_widget`` / ``remove_all``.  ``get_children()``
returns the contained widgets (a 0- or 1-element list for the
single-child containers; the menu actions / submenus / toolbar items
for the menu/toolbar widgets).

TreeView / TableView: ``set_row_spacing`` / ``set_column_spacing``
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Two new methods set the vertical (row) and horizontal (column) cell
padding (in pixels).  ``set_row_spacing(0)`` yields tight rows.

Custom fonts: ``Application.register_font`` / ``set_default_font``
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Two new methods on ``Application`` let the Python side ship
custom font files to the browser and apply a document-wide
default font.

.. code-block:: python

   app.register_font('Roboto', '/path/to/Roboto-Regular.ttf')
   app.register_font('Roboto', '/path/to/Roboto-Bold.ttf',
                     weight='bold')
   app.set_default_font('Roboto', size=13)

* ``register_font(family, source, *, weight, style)`` -- stores
  the font bytes in an in-memory registry keyed by a monotonic
  id; the built-in HTTP server exposes them at
  ``/_pgwidgets/font/<id>`` with ``Cache-Control: immutable``.
  Accepts paths (``str`` / ``os.PathLike``) or raw ``bytes``.
* ``set_default_font(family, *, size, weight, style)`` --
  writes ``--pg-default-font-{family,size,weight,style}`` CSS
  variables on ``:root`` via a managed ``<style>`` element on
  the JS side.  The base widget stylesheet consumes them with
  safe fallbacks so apps that never opt in see no change in
  rendering.

Both methods broadcast to every connected session immediately
and replay the entire registry to every new / reconnecting
session before ``on_connect`` / ``reconstruct`` runs.  That
guarantees a widget that's reconstructed with
``set_font(family, ...)`` always finds the face already
declared on the JS side, even after a full page reload.

The JS handler normalises descriptive TTF weight names
(``thin``, ``light``, ``medium``, ``semibold``, ``extrabold``,
``black``, ``heavy``, ...) to the numeric CSS values per the
CSS Fonts spec, so a font registry that knows weights by their
metadata name (e.g. Ginga's ``font_asst``) can pass weights
straight through.

The matching sync- and async-backend API are identical; the
async variant schedules sends via
``asyncio.run_coroutine_threadsafe`` so ``register_font`` is
callable from outside the event loop.

See :doc:`sync` / :doc:`async` for the full API description.

Flask multi-process example
~~~~~~~~~~~~~~~~~~~~~~~~~~~

``examples/flask-multi-process`` is a new end-to-end demo of
running pgwidgets-python behind Flask + gunicorn + nginx, with
one OS process per browser session.  Highlights:

* ``Application`` accepts ``ws_sock=`` and a session can be
  pre-warmed in the worker process before the browser opens
  its WebSocket -- the worker spawns, runs the user-app's
  ``build_ui`` against an empty session, and then waits for
  the WS handshake.
* Session-aware routing so a Flask front-end can hand each
  browser tab off to a dedicated worker by session ID.
* Dead-child reaping (``waitpid(WNOHANG)``) to avoid zombie
  worker processes piling up.
* The user app is a Python class (``app.build_ui(session)``),
  so worker pre-warming, multi-tab fanout, and reconstruction
  reuse the same entry point.
* The gunicorn / nginx layer serves the bundled pgwidgets-js
  static assets from the pip-installed package (no separate
  jsdelivr fetch needed).

See ``examples/flask-multi-process/README.md`` for the full
production stack walkthrough.

file_browser: ``col_key`` on row-activated
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``pgwidgets.extras.file_browser`` matches the JS-side
TreeView/TableView ``activated`` callback signature change:
``FileBrowser._on_row_activated`` now receives ``col_key`` as
the 4th argument, so handlers that double-click a file can see
which column they hit.  Existing handlers (3-arg) keep working.

``_resolve_kwargs``: skipped-positional kwargs
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The kwarg resolver used by every generated widget method now
allows a caller to skip a positional argument and supply the
next one by keyword.  For example, with a method declared as
``set_color(bg=None, fg=None)``, callers may now write
``label.set_color(fg="red")`` directly instead of
``label.set_color(None, "red")``.  Previously the resolver
would reject the keyword-only form for parameters that
preceded any supplied keyword.

method_types: TreeView colour + cell-selection methods classified as ACTION
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Internal: the four ``set_*_color`` overrides and the new
``select_cell`` / ``select_cells`` / ``clear_cell_selection``
methods are now ACTION-typed, so the wrapper layer dispatches
each call straight through to the JS side instead of trying to
collapse them into a single ``_state`` slot.  Matters for
reconstruction-replay; rarely matters for application code.

----

Recent changes — since ``v0.2.3``
---------------------------------

Chunked binary transport (both directions)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``Session`` gained ``_send_binary_chunked(wid, method, args, data,
chunk_size=512KB, shape=None, dtype=None)`` and a matching
incoming-binary path.  Large payloads automatically use the
chunked transport — :meth:`Image.set_binary_image` (and the
reconstruction replay of binary state) auto-pick chunked above a
1 MiB threshold.  ``Session._handle_file_chunk`` was rewritten as
``_handle_binary_chunk`` to consume the new binary-chunk
envelope: chunks store by ``chunk_index`` (robust to ordering)
and reassemble as ``bytes``.

**Pre-1.0 API break**: drop-end / FileDialog ``activated``
handlers now receive each file's ``data`` field as raw ``bytes``
(was a ``"data:<mime>;base64,…"`` string).  Each file dict now
also carries an ``encoding`` field (currently ``"bytes"``;
reserved for future ``"base64"``).

:class:`pgwidgets.Buffer` for typed-array delivery
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

New :class:`pgwidgets.Buffer` wraps raw bytes with ``shape`` and
``dtype`` metadata.  When passed to a binary-aware method, the
bytes ride the chunked transport and the receiver on the JS side
gets a typed array of the right shape (``Uint8Array``,
``Float32Array``, …) without the per-method casting that used to
be necessary::

   from pgwidgets import Buffer
   pixels = ...  # 2048 * 2048 * 4 bytes
   viewer.load_buffer(
       Buffer(pixels, shape=(2048, 2048, 4), dtype="uint8"),
       [2048, 2048], cache)

Supported dtypes: ``uint8`` / ``uint16`` / ``uint32`` / ``int8``
/ ``int16`` / ``int32`` / ``float32`` / ``float64``.
Construction validates that ``len(data) == prod(shape) *
itemsize``.

``Application(ws_sock=…)`` for race-free port allocation
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

:class:`Application` accepts an optional pre-bound TCP socket via
``ws_sock=``.  When provided, ``Application`` adopts the socket
directly (hands it to ``websockets.serve(sock=...)``) instead of
binding ``(host, ws_port)`` itself, and reads ``ws_port`` back
from the socket for logging.  The motivation is TOCTOU-free port
allocation: the caller can bind in advance, hand the socket in,
and never release the port between "find" and "use" — no other
process can grab it in the gap.  The existing ``ws_port=`` API
is unchanged.

Flask multi-process demo
~~~~~~~~~~~~~~~~~~~~~~~~

New ``examples/flask-multi-process/`` example: one pgwidgets
``Application`` per visitor, each in its own OS process with its
own WebSocket port.  Demonstrates the new ``ws_sock=`` parameter
(child binds, never releases), idle reaping via a grace timer on
``app.on_disconnect`` that handles the subtle case where
``app.on_connect`` doesn't fire on session-reconnect (the wrapper
also hooks ``session.add_connection``), and serving pgwidgets-js's
static assets from the pip-installed package rather than a CDN.

----

Recent changes — since ``v0.2.1``
---------------------------------

Reliable ``get_size()`` / ``get_position()`` on every visual widget
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The auto-sync layer that backs widget getters has been reworked so
``widget.get_size()`` (and ``get_position()`` where supported)
returns the current layout-determined value for any visual widget,
not just ones that opted into the ``resizable`` / ``moveable``
options.  The binding now installs a *passive* resize listener on
every visual widget — the value is captured into local state for
the getter, but it is **not** pushed to other connected browsers or
replayed on reconstruction.  Explicit ``widget.resize(w, h)`` calls
are still replayed, as is interactive resize on widgets that opted
into active sync.

The user-visible upshot: code that calls ``image.get_size()`` on an
``Image`` placed in a flex container now returns the real pixel
size the browser laid the widget out at, instead of ``None`` or a
stale value.  And widgets like ``Image`` with
``set_expanding(True, True)`` no longer get pinned to pixel
dimensions on reconnect (a regression in earlier auto-sync work).

The same guard now applies in both reconstruction paths
(top-level state replay AND ``_transfer_proxy`` for factory-created
widgets like ``ToolBarAction``), which fixes a "toolbar items
drift farther apart after each reconnect" bug.

``map`` callback survives reconstruction
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

The Python side now forwards ``map`` callbacks during a reconstruct
window instead of suppressing them along with the rest of the
state-replay echoes.  ``map`` is a one-shot lifecycle event tied to
the widget first becoming visually present; missing it on the
Python side meant a user's map handler stayed un-fired until the
window happened to be resized.  Pairs with the JS-side reliability
work for the same callback.

Sensible defaults for more getters
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Getters now return useful zero-value defaults before any state has
been set or reported from the browser, instead of ``None``:

- ``get_scroll_position()`` → ``(0.0, 0.0)``
- ``get_scroll_percent()`` → ``(0.0, 0.0)`` (or ``0.0`` on
  ``ScrollBar``, which uses a single-axis API)
- ``get_thumb_percent()`` → ``(0.0, 0.0)`` (or ``0.0`` on
  ``ScrollBar``)
- ``get_expanding()`` → ``(False, False)``
- ``get_enabled()`` → ``True``
- ``get_state()`` → ``False``
- ``get_volume()`` → ``1.0`` (HTMLMediaElement convention: 0.0
  muted, 1.0 full).

Configured in ``STATE_KEY_DEFAULTS`` / ``STATE_DEFAULTS`` in
``method_types.py``.

----

Earlier — since ``v0.1.3``
--------------------------

Major changes
~~~~~~~~~~~~~

TreeView / TableView: dict-tree model
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Mirroring the JS-side rewrite, ``TreeView`` and ``TableView`` now
work with hierarchies of dicts keyed by stable string identifiers.
Paths are arrays of those keys and stay valid no matter how the
visible tree is sorted.

.. code-block:: python

   tree = W.TreeView(columns=[
       {"label": "Name", "key": "NAME", "type": "string"},
       {"label": "Type", "key": "TYPE", "type": "string"},
       {"label": "Size", "key": "SIZE", "type": "integer"},
   ], sortable=True)

   tree.set_tree({
       "Documents": {
           "report.pdf": {"TYPE": "PDF",  "SIZE": 2400},
           "notes.txt":  {"TYPE": "Text", "SIZE": 12},
       },
       "Pictures": {
           "photo.jpg": {"TYPE": "JPEG", "SIZE": 3200},
       },
   })

Highlights:

- New column-key-based API: ``set_column_width(col_key)``,
  ``sort_by_column(col_key, ascending)``,
  ``insert_column(column, before=None)``,
  ``delete_column(col_key)``,
  ``set_cell(path, col_key, value)``,
  ``set_column_editable(col_key, tf)``.
- New column types: ``"string"`` / ``"integer"`` / ``"float"`` /
  ``"boolean"`` (renders ✓ when truthy) / ``"icon"``.
  ``halign`` field with sensible per-type defaults.
- New tree methods:

  - ``add_tree(tree, parent=None)`` -- merge a dict-tree under a
    parent path (preserves selection by path).
  - ``update_tree(tree)`` -- replace the tree, preserve selection.
  - ``get_subtree(status='all')`` -- return a connected subset
    (selected / expanded / collapsed nodes plus their descendants
    and ancestors), round-trippable through ``set_tree``.
  - ``clear_selection()`` -- explicit no-arg reset.

- Auto-spanning: a row whose value for a column is missing causes
  the previous present cell to extend across it.  Lets parent rows
  be terse: ``{"NAME": "Documents"}`` (with the rest of the columns
  omitted) renders as a single cell across the row.
- ``TableView.set_data`` accepts a list of dicts (preferred) or a
  list of arrays.

See :doc:`widgets` for the full reference.

Window controls (TopLevel) and shade (MDISubWindow)
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

``TopLevel`` gains the same window controls that ``MDISubWindow``
has, plus a "shade" (roll up to title bar) state on both.

New ``TopLevel`` options (default ``False`` except ``shadeable``
which defaults ``True``):

- ``minimizable`` -- show minimize button.  Minimized windows
  auto-stack along the bottom of the viewport.
- ``maximizable`` -- show maximize button.  Fills the browser
  viewport (snapshot at click time).
- ``lowerable`` -- show send-to-back button.
- ``shadeable`` -- collapse to title bar in place.  Available from
  the right-click context menu and via double-click on the title
  bar.
- ``icon`` -- title-bar icon (URL or ``data:`` URI).

New methods: ``set_icon(url)``, ``toggle_minimize()``,
``toggle_maximize()``, ``toggle_shade()``,
``set_window_state(state)``, ``get_window_state()``.

New callback ``window-state`` is auto-tracked, so the
minimize/maximize/shade state survives a browser reconnect.

``MDIWidget.add_widget`` accepts ``shadeable`` (default ``True``).

Right-click on the title bar of either widget opens a context menu
with the applicable actions (Raise, Lower, Shade, Minimize,
Maximize, Close).  The menu supports both click-release and
press-drag-release, like a menubar.

Image: binary-frame protocol
^^^^^^^^^^^^^^^^^^^^^^^^^^^^

New method ``Image.set_binary_image(data, format='jpeg')`` sends raw
bytes (``bytes`` / ``bytearray`` / ``memoryview``) via a WebSocket
binary frame, avoiding the ~33% base64 overhead of ``set_image``.
Useful for animation/streaming.  ``format`` is one of ``"jpeg"``,
``"png"``, ``"webp"``, ``"gif"``.  The latest frame is stored in
widget state and replayed on reconnect.

Callbacks base class
^^^^^^^^^^^^^^^^^^^^

New module ``pgwidgets.callbacks`` exposes ``Callbacks``, a small
base class that provides the same callback API (``add_callback``,
``on``, ``make_callback``, ``enable_callback``, ...) as a real
``Widget`` without the widget machinery.  Use it for Python-side
composite/utility classes that need to expose handler registration.

``FileBrowser`` (in ``pgwidgets.extras``) is now a subclass and so
supports both ``add_callback("activated", ...)`` and
``on("activated", ...)`` directly.

See :ref:`callbacks-base`.

Robustness improvements
~~~~~~~~~~~~~~~~~~~~~~~

- ``Session._send`` and ``_send_binary`` no longer hang when the
  asyncio loop refuses a coroutine (loop closed mid-call,
  ``RecursionError`` from a deep callback chain, etc.).  The
  schedule failure is logged, the orphan coroutine is closed, and
  ``_send`` returns ``None`` so the caller continues.
- ``json.dumps`` errors in ``_send`` / ``_push`` are caught and
  logged instead of crashing reconstruction with a non-JSON-
  serialisable widget state.
- After every ``create``, ``Session._next_wid`` is advanced past
  the JS-side ``next_wid`` so subsequent Python allocations skip
  any auto-allocated sub-widget IDs (matching the JS-side
  collision rescue).  This fixes "callback fires on the wrong
  widget" cases where a widget like ``TreeView`` allocates
  internal ``ScrollBar`` widgets in its constructor.

Other notable changes
~~~~~~~~~~~~~~~~~~~~~

- ``ColorDialog`` now exposes ``popup``, ``set_position``,
  ``set_modal``, and the ``move`` / ``close`` callbacks (inherited
  from ``Dialog`` on the JS side).  Its ``popup`` is wired through
  the ``_dialog_popup`` custom method so visibility/position state
  is tracked for reconstruction.
- ``MenuAction`` ``activated`` callback signature simplified.  Old:
  ``handler(widget, text, checked)``.  New: ``handler(widget)`` for
  non-checkable actions; ``handler(widget, checked)`` for checkable
  ones.  *This is a breaking change for any handler that took the
  text arg.*
- ``Widget`` base class now exposes
  ``set_allow_text_selection(tf)``; browser text selection is off
  by default for most widgets (form controls and the cell editor
  in ``TreeView`` always allow selection).
- ``clear()`` on ``TreeView`` / ``TableView`` no longer resets the
  ``columns`` state (it was popping ``_state["columns"]`` even
  though the JS side preserves columns on clear).
- ``FileBrowser`` migrated to the new dict-tree ``TableView`` API
  internally and now subclasses ``Callbacks``.
- ``FixedLayout`` container added (auto-generated from the JS
  definition).  Use ``W.FixedLayout()`` and
  ``layout.add_widget(child, x, y)`` to place children at fixed
  pixel offsets; ``remove(child)`` works as on any other container.
