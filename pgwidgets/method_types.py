"""
Method classification for stateful widget generation.

Categorizes widget methods so the class generator knows which methods
track state locally, which manage the widget tree, and which are
fire-and-forget actions.

Categories:
    SETTER  - stores value in _state, sends to browser
    GETTER  - returns from _state (no round-trip)
    CHILD   - manages parent-child relationships
    ACTION  - fire-and-forget, no state tracking
    JS_ONLY - browser-only, not meaningful for reconstruction
"""

SETTER = "setter"
GETTER = "getter"
CHILD = "child"
ACTION = "action"
JS_ONLY = "js_only"

from pgwidgets.tree_model import copy_tree  # noqa: E402
from pgwidgets.state_model import STATE_CUSTOM_METHODS  # noqa: E402
from pgwidgets.mdi_model import MDI_CUSTOM_METHODS  # noqa: E402
from pgwidgets.tab_model import TAB_CUSTOM_METHODS  # noqa: E402

# -- Explicit overrides (take precedence over conventions) --

# Methods that manage the widget tree.
# Values: "multi" = appends to children list, "single" = replaces child
CHILD_METHODS = {
    "add_widget": "multi",
    "add_button": "multi",
    "insert_widget": "multi",
    "set_widget": "single",
    "add_menu": "multi",
    "add_name": "multi",
    "add_action": "multi",
    "remove": "remove",
    "remove_widget": "remove",
    # TabWidget / MDIWidget: close (remove) a child's tab or sub-window
    "close_widget": "remove",
    "close_child": "remove",
    "remove_all": "remove_all",
}

# Methods that only make sense in the browser
JS_ONLY_METHODS = {
    "get_element", "get_draw_context", "get_video_element",
    "get_content_element", "get_position",
    # Timer runtime queries
    "is_set", "elapsed_time", "time_left",
    # TextSource runtime queries
    "can_undo", "can_redo", "get_cursor", "get_selection",
    "get_tags_at",
    # VideoWidget runtime state
    "get_duration", "get_paused",
    # TreeView/TableView runtime queries
    "get_selected", "get_expanded", "get_collapsed", "get_subtree",
    "get_column_count", "get_row_count",
    "get_widget_at_cell", "get_row_column_count",
    # Dialog
    "get_content_area",
    # ComboBox
    "get_alpha",
    # Container
    "num_children", "is_container",
    # TabWidget lookups
    "get_tab_id", "get_child", "index_of",
    # MDIWidget
    "get_subwin", "get_subwindows", "get_configuration",
    "get_child_size", "get_child_position",
    # Button icon: set_icon stores state (so it reconstructs); get_icon
    # reads the live browser value, so it round-trips.
    "get_icon",
}

# Browser-only queries that return a collection, by widget: what they
# return when there is no answer (see no_answer()).  Queries that aren't
# here (sizes, positions, counts...) return None then.
EMPTY_ANSWERS = {
    "TreeView": {
        "get_selected": list,
        "get_selected_cells": list,
        "get_expanded": list,
        "get_collapsed": list,
        "get_subtree": dict,
    },
    "TableView": {
        "get_selected": list,
        "get_selected_cells": list,
    },
}


def no_answer(widget, method, args):
    """What a browser-only query returns when no browser answers it.

    In the browser these methods always return a collection, which is
    empty if there is nothing to report; so they do here, too.

    Parameters
    ----------
    widget : Widget
        The widget that was queried.
    method : str
        Name of the method.
    args : sequence
        The arguments that the method was called with.

    Returns
    -------
    list, dict or None
        An empty collection, or None if the method doesn't return one.
    """
    empty = EMPTY_ANSWERS.get(widget._js_class, {}).get(method)
    if empty is None:
        return None
    if method == "get_subtree":
        status = args[0] if args and args[0] is not None else "all"
        if status == "all":
            # we have this one ourselves, unless it was made from a list
            if "tree" not in widget._state and widget._state.get("data"):
                return None
            return copy_tree(widget._state.get("tree") or {})
        if not isinstance(status, str):
            # the items under a path: not the same as there being none
            return None
    return empty()


# Action methods: fire-and-forget, no state tracking
ACTION_METHODS = {
    "set_focus",
    # Scrolling
    "scroll_to_top", "scroll_to_bottom", "scroll_to",
    "scroll_to_cursor", "scroll_to_path", "scroll_to_end",
    # Video/media
    "play", "pause", "stop", "fullscreen",
    # FileDialog
    "open", "save",
    # Menu
    "popup", "add_separator", "add_spacer",
    # Tree/table manipulation
    "expand_all", "collapse_all", "expand_item", "collapse_item",
    "sort_by_column", "set_optimal_column_widths",
    "select_path", "select_paths", "select_all",
    "select_cell", "select_cells", "clear_cell_selection",
    # Per-cell / row / column / table colour overrides — the
    # ``set_*`` naming would otherwise classify them as SETTERs,
    # whose single-state-slot semantics can't represent the
    # accumulated dict of overrides we actually keep.  Listed here
    # so no SETTER is generated; _add_tree_view_methods() then
    # supplies generators that accumulate them into the _cell_styles
    # / _row_styles / _column_styles / _table_style dicts, which
    # reconstruct() replays (see TREE_OVERRIDE_REPLAY).  Same
    # arrangement as expand_item / sort_by_column above.
    "set_colors",
    "set_cell_color", "set_row_color", "set_column_color",
    "set_table_color",
    "clear_cell_color", "clear_row_color", "clear_column_color",
    "clear_all_colors",
    # TextSource editing
    "insert_text", "delete_range", "create_tag", "remove_tag_def",
    "apply_tag", "remove_tag", "create_ref", "remove_ref",
    "set_cursor", "set_selection",
    "undo", "redo", "find", "find_all", "replace",
    # Canvas
    "update", "draw_image",
    # Layout actions
    "cascade_windows", "tile_windows",
    "toggleContent",
    "raise_", "lower",
    # Timer
    "start", "cancel", "set", "cond_set",
    # Tree / table / column mutations.  Listed here so no SETTER is
    # generated (none of them sets a single state slot);
    # _add_tree_view_methods() then supplies generators that apply each
    # mutation to the tree / rows / columns model in _state, so the bulk
    # state replayed on reconnect reflects every change since, not just
    # the last wholesale set.  See pgwidgets.tree_model.
    "add_item", "remove_item", "update_tree", "remove_items", "delete_tree",
    "update_data", "update_rows",
    "insert_row", "append_row", "delete_row",
    "insert_column", "append_column", "delete_column",
    "set_cell",
    # ComboBox item manipulation (tracked via bulk state)
    "append_text", "insert_alpha", "delete_alpha",
    # TabWidget/MDI child management
    "show_widget",
    "move", "move_child", "resize_child", "lower_child",
    "highlight_tab",
    # Splitter per-child
    "set_minimum_size",
    # TreeView per-column
    "set_column_width", "set_column_editable",
}

# Setter methods that DON'T follow the set_* naming convention.
# Maps method_name -> state_key
SPECIAL_SETTERS = {
    "resize": "size",
}

# Setter methods with fixed values (no parameters).
# Maps method_name -> (state_key, value)
FIXED_SETTERS = {
    "show": ("visible", True),
    "hide": ("visible", False),
}

# Getter methods that DON'T follow the get_* naming convention.
# Maps method_name -> state_key
SPECIAL_GETTERS = {
    "is_visible": "visible",
    "get_size": "size",
}

# Callbacks whose args should automatically update widget state on
# the Python side.  Maps callback action -> state_key.
# When the browser fires one of these, the args are stored as a
# tuple in widget._state[state_key] so reconstruction can replay.
STATE_SYNC_CALLBACKS = {
    "move": "position",
    "resize": "size",
}

# Auto-sync callbacks that should only be listened for on widgets
# whose definition includes certain options.  Maps callback action
# to the required option name.
STATE_SYNC_REQUIRES_OPTION = {
    "resize": "resizable",
}

# Per-widget-class state sync from browser callbacks.
# When the browser fires a callback listed here, args are stored in
# widget._state so reconstruction can replay the current state.
#
# Value is either a single state_key (syncs args[0]) or a list of
# (arg_index, state_key) tuples for multi-arg callbacks.
#
# Maps widget_class -> {callback_action: state_key | [(idx, key), ...]}
WIDGET_CALLBACK_SYNC = {
    "ScrollBar": {"activated": "scroll_percent"},
    "Slider": {"activated": "value"},
    "SpinBox": {"activated": "value"},
    "Dial": {"activated": "value"},
    "CheckBox": {"activated": "state"},
    "RadioButton": {"activated": "state"},
    "ToggleButton": {"activated": "state"},
    "TextEntry": {"activated": "text", "modified": "text"},
    "TextEntrySet": {"activated": "text", "modified": "text"},
    "TextArea": {"activated": "text", "modified": "text"},
    "ComboBox": {"activated": [(0, "index"), (1, "text")],
                 "modified": "text"},
    "AbstractScrollArea": {"scrolled": ("scroll_percent",)},
    "ScrollArea": {"scrolled": ("scroll_percent",)},
    "Splitter": {"sizing": "sizes"},
    "Expander": {"toggled": "collapsed"},
    "ToolBarAction": {"activated": "state"},
    "TabWidget": {"page-switch": [(1, "index")]},
    "StackWidget": {"page-switch": [(1, "index")]},
    "TopLevel": {"window-state": "window_state"},
    "Dialog": {"window-state": "window_state"},
}

# Callbacks for what the user does to a TreeView or TableView, that is kept
# in its state.  (Not all are in both widgets; and 'column_resized' came
# after pgwidgets-js 0.6.0.)
TREE_STATE_CALLBACKS = ("expanded", "collapsed", "sorted", "column_resized")

# Methods that create content from non-Widget args and must be
# replayed during reconstruction.  These are typically factory methods
# (add_action, add_name) that return auto-wrapped JS widgets, plus
# layout modifiers (add_separator, add_spacer) whose order matters.
# Calls are recorded in widget._replay_calls as
# (method_name, args, returned_widget_or_None).
REPLAY_METHODS = {
    "add_name", "add_action", "add_menu", "add_separator", "add_spacer",
}

# Factory methods that create and return a new widget on the JS side.
# When called with no browser connected, a local proxy of the correct
# class is created so the caller can continue building the widget tree.
# Maps (parent_class, method_name) -> returned JS class name.
FACTORY_RETURN_TYPES = {
    ("MenuBar", "add_name"): "Menu",
    ("MenuBar", "add_menu"): "Menu",
    ("Menu", "add_name"): "MenuAction",
    ("Menu", "add_menu"): "Menu",
    ("ToolBar", "add_action"): "ToolBarAction",
}

# Methods that select a child and should track the index in _state.
# Maps method_name -> state_key.  When called with a Widget arg, the
# child's position in _children is stored as the index.
CHILD_SELECT_METHODS = {
    "show_widget": "index",
}

# State keys that must be replayed AFTER children are attached
# (e.g. Splitter.set_sizes needs panes to already exist).
POST_CHILDREN_STATE_KEYS = {"sizes", "index", "_collapsed_paths",
                            "_optimal_widths", "_column_widths",
                            "_expanded_paths", "_sort", "scroll_position",
                            "scroll_percent",
                            # after the position and size, which are
                            # those of the normal state
                            "window_state",
                            # Tree/table colour overrides.  Unlike the row
                            # data -- which folds into the tree/rows model
                            # and is replayed by the bulk setter -- these
                            # have no bulk setter, so they are accumulated
                            # and replayed on top of the data.
                            "_cell_styles", "_row_styles",
                            "_column_styles", "_table_style"}

# Maps a colour-override state key to the method that replays one stored
# entry during reconstruction.  Each entry holds the original call's
# argument tuple, so replaying is a straight re-dispatch.  _table_style
# holds a single tuple rather than a dict of them.
TREE_OVERRIDE_REPLAY = {
    "_cell_styles": "set_cell_color",
    "_row_styles": "set_row_color",
    "_column_styles": "set_column_color",
}

# Colour overrides are replayed in batches rather than one call per
# cell: each single call is a blocking websocket round-trip *and* a full
# re-render in the browser, so restoring a few hundred coloured cells
# one at a time is slow and visibly iterative.  Cells are chunked so no
# single message grows unreasonably large.
COLOUR_BATCH_SIZE = 500


# Colour calls that can be folded into a single ``set_colors``, mapped
# to the spec key they contribute to and the names of their arguments.
_COLOUR_CALL_SPEC = {
    "set_cell_color": ("cells", ("path", "col_key", "fg", "bg", "bold")),
    "set_row_color": ("rows", ("path", "fg", "bg", "bold")),
    "set_column_color": ("columns", ("col_key", "fg", "bg", "bold")),
    "set_table_color": ("table", ("fg", "bg", "bold")),
}


def coalesce_colour_calls(calls):
    """Fold runs of colour calls in a batch into single ``set_colors``.

    Each ``set_*_color`` re-renders the widget, so a few hundred of them
    are slow in the browser even when they arrive in one message -- the
    reason the reconnect path uses ``set_colors`` instead.  Doing the
    same for batched calls means an app can keep writing the simple
    per-cell loop and still get one render.

    Only *consecutive* calls on the same widget are merged, so ordering
    against any interleaved non-colour call is preserved.  Runs of one
    are left alone.  ``set_colors`` and the batch message arrived
    together, so a browser that understands the batch understands the
    merged call.
    """
    out = []
    i = 0
    n = len(calls)
    while i < n:
        call = calls[i]
        if call.get("method") not in _COLOUR_CALL_SPEC:
            out.append(call)
            i += 1
            continue

        wid = call.get("wid")
        run = []
        while (i < n and calls[i].get("method") in _COLOUR_CALL_SPEC
               and calls[i].get("wid") == wid):
            run.append(calls[i])
            i += 1

        if len(run) == 1:
            out.append(run[0])
            continue

        spec = {}
        for entry in run:
            key, names = _COLOUR_CALL_SPEC[entry["method"]]
            values = dict(zip(names, entry.get("args", [])))
            if key == "table":
                spec["table"] = values
            else:
                spec.setdefault(key, []).append(values)
        out.append({"wid": wid, "method": "set_colors", "args": [spec]})
    return out


def colour_batches(widget, chunk=COLOUR_BATCH_SIZE):
    """Return the ``set_colors`` specs that restore a widget's colours.

    The row, column and table layers ride along in the first batch; the
    per-cell overrides are split across as many batches as needed.
    """
    state = getattr(widget, "_state", None) or {}
    cells = [dict(zip(("path", "col_key", "fg", "bg", "bold"), args))
             for args in state.get("_cell_styles", {}).values()]
    rows = [dict(zip(("path", "fg", "bg", "bold"), args))
            for args in state.get("_row_styles", {}).values()]
    columns = [dict(zip(("col_key", "fg", "bg", "bold"), args))
               for args in state.get("_column_styles", {}).values()]
    table = state.get("_table_style")

    if not (cells or rows or columns or table):
        return []

    first = {}
    if rows:
        first["rows"] = rows
    if columns:
        first["columns"] = columns
    if table is not None:
        first["table"] = dict(zip(("fg", "bg", "bold"), table))
    if cells[:chunk]:
        first["cells"] = cells[:chunk]

    batches = [first]
    for i in range(chunk, len(cells), chunk):
        batches.append({"cells": cells[i:i + chunk]})
    return batches


# Default state values applied when a widget is created without
# explicitly setting the key (e.g. TextEntry() with no text arg).
STATE_DEFAULTS = {
    "TextEntry": {"text": ""},
    "TextEntrySet": {"text": ""},
    "TextArea": {"text": ""},
    "TextSource": {"text": ""},
    "ComboBox": {"text": ""},
    "TabWidget": {"index": -1},
    "StackWidget": {"index": -1},
    "MDIWidget": {"index": -1},
    # ScrollBar uses 1-arg set_scroll_percent / set_thumb_percent,
    # so a scalar default is correct (not the (0.0, 0.0) tuple used
    # by the 2-arg scroll widgets in STATE_KEY_DEFAULTS).
    "ScrollBar": {"scroll_percent": 0.0, "thumb_percent": 0.0},
}

# Cross-widget default values for state keys, used as a fallback when
# STATE_DEFAULTS has no per-widget entry.  Lets getters return a
# sensible value before any browser has reported state (e.g. before
# the widget has been laid out).
STATE_KEY_DEFAULTS = {
    "size": (0, 0),
    "position": (0, 0),
    "index": -1,
    # Scroll widgets that take (h_pct, v_pct).  ScrollBar overrides
    # these in STATE_DEFAULTS with scalar 0.0.
    "scroll_position": (0.0, 0.0),
    "scroll_percent": (0.0, 0.0),
    "thumb_percent": (0.0, 0.0),
    # set_expanding(horizontal, vertical) → tuple of bools
    "expanding": (False, False),
    "enabled": True,
    "state": False,
    "window_state": "normal",
    # HTMLMediaElement convention: 0.0 (muted) to 1.0 (full).
    "volume": 1.0,
}

# Widgets with incrementally-built item lists.
# These action methods are wrapped to maintain _state["_items"].
# During reconstruction the items are replayed via the "append" method.
ITEM_LIST_CONFIG = {
    "ComboBox": {
        "key": "_items",
        "append": "append_text",     # method(text)
        "insert": "insert_alpha",    # method(text, index)
        "delete": "delete_alpha",    # method(index)
    },
}

# Widgets that track expand/collapse and sort state.
# These action methods are overridden to maintain _state keys that
# are replayed during reconstruction.
TREE_VIEW_WIDGETS = {"TreeView", "TableView"}

# clear() resets these state keys per widget type.
# If a widget is not listed, clear() is treated as a plain action.
CLEAR_RESETS = {
    "TextEntry": ["text"],
    "TextEntrySet": ["text"],
    "TextArea": ["text"],
    "TextSource": ["text"],
    "ComboBox": ["text", "index", "_items"],
    # The JS clear() empties its per-cell and per-row style maps but
    # keeps the column / table layers, so mirror exactly that.
    "TreeView": ["tree", "data", "_collapsed_paths", "_sort",
                 "_cell_styles", "_row_styles"],
    "TableView": ["rows", "data", "_collapsed_paths", "_sort",
                  "_cell_styles", "_row_styles"],
    "HtmlView": ["html"],
    "ExternalWidget": ["content"],
}


# Methods that are JS-only and should raise an error on the Python side
# with a helpful message.  Maps (widget_class, method_name) -> message.
UNSUPPORTED_METHODS = {
    ("Dialog", "get_content_area"):
        "get_content_area() is not supported on the Python side. "
        "Use add_widget(), insert_widget(), and set_spacing() directly "
        "on the Dialog instead.",
}


# Methods with custom Python-side implementations that bypass the
# auto-generated browser round-trip.  Maps (widget_class, method_name)
# to a function(self, ...) that is used directly as the method body.
def _index_to_widget(self, index):
    if index < 0 or index >= len(self._children):
        return None
    return self._children[index][0]


def _index_of(self, child):
    for i, entry in enumerate(self._children):
        if entry[0] is child:
            return i
    return -1


def _dialog_popup(self, x=None, y=None):
    self._state["visible"] = True
    if x is not None and y is not None:
        self._state["position"] = (x, y)
    return self._call("popup", x, y)


def _get_menu(self, name):
    for entry in self._replay_calls:
        if entry[0] == "add_menu" and entry[1] and entry[1][0] == name:
            return entry[2]
    return None


def _menuaction_set_state(self, tf):
    """Alias for MenuAction.set_checked — keeps a single state key."""
    return self.set_checked(tf)


def _menuaction_get_state(self):
    """Alias for MenuAction.get_checked — keeps a single state key."""
    return self.get_checked()


# Above this size (bytes), set_binary_image switches from the single-
# frame _send_binary transport to the chunked _send_binary_chunked
# transport.  Keeps small frames cheap and lets multi-megabyte frames
# yield to other WebSocket traffic between chunks.
_BINARY_CHUNK_THRESHOLD = 1 * 1024 * 1024  # 1 MiB


def _send_binary_auto(session, wid, method, args, data):
    """Pick single-frame or chunked transport based on payload size.

    If ``data`` is a :class:`pgwidgets.Buffer`, its bytes ship via the
    chunked transport (regardless of size) with ``shape`` and
    ``dtype`` attached to the announce so the JS receiver constructs
    a typed array.  Plain bytes-like input falls back to the size
    heuristic (chunked above ~1 MiB, single-frame below).
    """
    from pgwidgets.buffer import Buffer  # local import to avoid cycle
    if isinstance(data, Buffer):
        session._send_binary_chunked(
            wid, method, args, data.data,
            shape=data.shape, dtype=data.dtype)
        return
    if len(data) > _BINARY_CHUNK_THRESHOLD:
        session._send_binary_chunked(wid, method, args, data)
    else:
        session._send_binary(wid, method, args, data)


def _image_set_binary_image(self, data, format="jpeg"):
    """Set the image from raw bytes via a WebSocket binary frame.

    Avoids the ~33% base64 overhead of set_image() and the encode/
    decode CPU cost on both sides.  Suited for animation / streaming.

    Parameters
    ----------
    data : bytes
        Raw image bytes (JPEG, PNG, WebP, GIF).
    format : str, optional
        Image format identifier.  Used to set the MIME type so the
        browser knows how to decode.  Default 'jpeg'.

    Notes
    -----
    The latest (format, data) is stored in _state["binary_image"] so
    that reconstruction after a browser reconnect re-sends the most
    recently set image.  Earlier set_image (URL-based) state is
    cleared since the two methods are mutually exclusive.

    Large payloads (above ~1 MiB) automatically use the chunked
    binary transport so the WebSocket can interleave other messages
    while the image streams.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError(
            "set_binary_image requires bytes, got " + type(data).__name__)
    data = bytes(data)
    self._state.pop("image", None)
    self._state["binary_image"] = (format, data)
    _send_binary_auto(self._session, self._wid,
                      "set_binary_image", [format], data)


# State keys whose value is a (format, bytes) tuple that must be
# replayed via _send_binary instead of _call during reconstruction.
# Maps state_key -> JS-side method name to invoke.  The replay packs
# args as [format] and the raw bytes as the binary frame.
BINARY_STATE_KEYS = {
    "binary_image": "set_binary_image",
}


def _combobox_get_index(self):
    """Index of the item matching the current text, or -1 when the text is
    not one of the offerings (e.g. a value typed into an editable combo box
    but not yet committed with Enter).  Mirrors the JS get_index(), which
    is items.indexOf(input value), and stays consistent with get_text()
    (the cached entry text, kept live by the 'modified' callback)."""
    items = self._state.get("_items", [])
    try:
        return items.index(self._state.get("text", ""))
    except ValueError:
        return -1


def _combobox_set_index(self, idx):
    """Select the item at *idx*, keeping the cached text consistent with
    the index so get_text() agrees with get_index() after a programmatic
    change (the generic setter would leave 'text' stale)."""
    items = self._state.get("_items", [])
    if 0 <= idx < len(items):
        self._state["text"] = items[idx]
    self._state["index"] = idx
    self._user_set_state.add("index")
    return self._call("set_index", idx)


CUSTOM_METHODS = {
    ("ComboBox", "get_index"): _combobox_get_index,
    ("ComboBox", "set_index"): _combobox_set_index,
    ("TabWidget", "index_to_widget"): _index_to_widget,
    ("TabWidget", "index_of"): _index_of,
    ("StackWidget", "index_to_widget"): _index_to_widget,
    ("StackWidget", "index_of"): _index_of,
    ("MDIWidget", "index_to_widget"): _index_to_widget,
    ("MDIWidget", "index_of"): _index_of,
    ("Menu", "get_menu"): _get_menu,
    ("MenuBar", "get_menu"): _get_menu,
    ("Dialog", "popup"): _dialog_popup,
    ("ColorDialog", "popup"): _dialog_popup,
    ("MenuAction", "set_state"): _menuaction_set_state,
    ("MenuAction", "get_state"): _menuaction_get_state,
    ("Image", "set_binary_image"): _image_set_binary_image,
}

# tab insertion and moves keep the tab order (see pgwidgets.tab_model)
CUSTOM_METHODS.update(TAB_CUSTOM_METHODS)

# what is done to a sub-window (see pgwidgets.mdi_model)
CUSTOM_METHODS.update(MDI_CUSTOM_METHODS)

# state that depends on more than the last call (see pgwidgets.state_model)
CUSTOM_METHODS.update(STATE_CUSTOM_METHODS)


def _state_key_for_setter(method_name):
    """Derive the state key from a set_* method name."""
    if method_name in SPECIAL_SETTERS:
        return SPECIAL_SETTERS[method_name]
    if method_name in FIXED_SETTERS:
        return FIXED_SETTERS[method_name][0]
    if method_name.startswith("set_"):
        return method_name[4:]
    return None


def _state_key_for_getter(method_name):
    """Derive the state key from a get_* or special getter."""
    if method_name in SPECIAL_GETTERS:
        return SPECIAL_GETTERS[method_name]
    if method_name.startswith("get_"):
        return method_name[4:]
    return None


def classify_method(method_name, param_names, all_methods):
    """Classify a widget method.

    Returns (category, state_key) where state_key is the key into
    _state for setters/getters, or None for other categories.
    """
    # Explicit overrides first
    if method_name in CHILD_METHODS:
        return CHILD, CHILD_METHODS[method_name]
    if method_name in JS_ONLY_METHODS:
        return JS_ONLY, None
    if method_name in ACTION_METHODS:
        return ACTION, None

    # Fixed-value setters (show, hide)
    if method_name in FIXED_SETTERS:
        key, _ = FIXED_SETTERS[method_name]
        return SETTER, key

    # Special setters (resize)
    if method_name in SPECIAL_SETTERS:
        return SETTER, SPECIAL_SETTERS[method_name]

    # Special getters (is_visible)
    if method_name in SPECIAL_GETTERS:
        return GETTER, SPECIAL_GETTERS[method_name]

    # Convention: set_X with params -> setter
    if method_name.startswith("set_") and param_names:
        return SETTER, method_name[4:]

    # Convention: get_X with no params and matching set_X -> getter
    if method_name.startswith("get_") and not param_names:
        key = method_name[4:]
        setter = f"set_{key}"
        if setter in all_methods:
            return GETTER, key
        # No matching setter — treat as JS-only query
        return JS_ONLY, None

    # clear() is special — handled by the generator using CLEAR_RESETS
    if method_name == "clear":
        return ACTION, None

    # Default: action
    return ACTION, None
