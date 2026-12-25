"""
Python-side model of the tabs of a TabWidget, as they are moved around.

A tab can be inserted at a position, moved to another position within its
TabWidget, or moved to another TabWidget -- by code, or by the user
dragging it in the browser.  Either way the parents' ``_children`` lists
(which give the order the tabs are replayed in on reconstruction) and
their current ``index`` have to follow, and other browsers connected to
the session have to be told.

The functions here are shared by the sync and async widget classes.
``CUSTOM_METHODS`` entries return ``self._call(...)`` so that they work
for both: the async caller awaits the coroutine it gets back.
"""

__all__ = ["TAB_CUSTOM_METHODS", "TAB_MOVE_CALLBACKS",
           "apply_tab_callback", "tab_put", "tab_take"]

# Browser callbacks reporting a tab that the user has dragged; the
# session listens for them on every TabWidget to keep its model in step.
TAB_MOVE_CALLBACKS = ("page-move", "page-reorder")


def _is_widget(obj):
    return hasattr(obj, "_wid") and hasattr(obj, "_children")


def tab_take(widget, child):
    """Take `child` out of `widget`'s list of tabs, keeping its current
    index on the same tab where possible.  Returns the options the tab
    was added with (a dict), or None if `child` isn't a tab of `widget`.
    """
    for pos, entry in enumerate(widget._children):
        if entry[0] is child:
            break
    else:
        return None
    del widget._children[pos]
    child._parent = None

    index = widget._state.get("index", -1)
    if index is not None and index >= 0:
        if pos < index:
            index -= 1
        elif pos == index:
            # the browser shows a neighbour of a closed current tab
            index = min(index, len(widget._children) - 1)
        widget._state["index"] = index

    extra = entry[1]
    options = extra[0] if extra and isinstance(extra[0], dict) else {}
    return options


def tab_put(widget, child, options, index):
    """Put `child` in `widget`'s list of tabs at position `index`
    (appended if None or out of range), as if it had been added there
    with ``add_widget(child, options)``.  Returns the position used.
    """
    n = len(widget._children)
    if index is None or index < 0 or index > n:
        index = n
    widget._children.insert(index, (child, (dict(options or {}),),
                                    "add_widget", 0))
    # reconstruction replays children in sequence order: renumber them
    # all so that the order is the tab order
    entries = []
    for entry in widget._children:
        entries.append((entry[0], entry[1], entry[2], widget._add_seq))
        widget._add_seq += 1
    widget._children = entries

    child._parent = widget
    roots = widget._session._root_widgets
    if child in roots:
        roots.remove(child)
    return index


def _make_root(child):
    roots = child._session._root_widgets
    if child not in roots:
        roots.append(child)


def apply_tab_callback(session, wid, action, args):
    """Update the model for a tab the user dragged in the browser, and
    tell the session's other browsers to make the same move.

    `action` is one of :data:`TAB_MOVE_CALLBACKS`; `args` are the
    callback's arguments, still in wire form.
    """
    widget = session._widget_map.get(wid)
    if widget is None:
        return
    if action == "page-move" and len(args) >= 3:
        # (src, child, index), on the destination
        src = session._resolve_return(args[0])
        child = session._resolve_return(args[1])
        index = args[2]
        if not (_is_widget(src) and _is_widget(child)):
            return
        options = tab_take(src, child)
        if options is None:
            return
        index = tab_put(widget, child, options, index)
        widget._state["index"] = index
        session._push(wid, "move_tab_from", {"__wid__": src._wid},
                      {"__wid__": child._wid}, index)

    elif action == "page-reorder" and len(args) >= 2:
        # (child, index)
        child = session._resolve_return(args[0])
        index = args[1]
        if not _is_widget(child):
            return
        options = tab_take(widget, child)
        if options is None:
            return
        index = tab_put(widget, child, options, index)
        widget._state["index"] = index
        session._push(wid, "move_tab", {"__wid__": child._wid}, index)


# --- methods for the TabWidget classes ---

def _tab_insert_widget(self, index, child, options=None):
    """insert_widget(index, child, options): insert `child` as a new tab
    at position `index` (-1 appends)."""
    if options is None:
        options = {}
    if _is_widget(child):
        old_parent = child._parent
        if old_parent is not None and old_parent is not self:
            old_parent._children = [entry for entry in old_parent._children
                                    if entry[0] is not child]
        index = tab_put(self, child, options,
                        None if index is None or index < 0 else index)
        if len(self._children) == 1:
            # the browser shows the first tab added
            self._state["index"] = 0
        else:
            cur = self._state.get("index", -1)
            if cur is not None and cur >= index:
                self._state["index"] = cur + 1
    return self._call("insert_widget", index, child, options)


def _tab_remove(self, child, destroy=False):
    """remove(child, destroy=False): remove the tab holding `child`."""
    if _is_widget(child) and tab_take(self, child) is not None:
        _make_root(child)
    return self._call("remove", child, destroy)


def _tab_move_tab(self, child, index):
    """move_tab(child, index): move the tab holding `child` to position
    `index` and make it the current tab."""
    if _is_widget(child):
        options = tab_take(self, child)
        if options is not None:
            index = tab_put(self, child, options, index)
            self._state["index"] = index
    return self._call("move_tab", child, index)


def _tab_move_tab_from(self, src, child, index=-1):
    """move_tab_from(src, child, index=-1): move the tab holding `child`
    from TabWidget `src` to position `index` here (-1 appends), and make
    it the current tab."""
    if _is_widget(src) and _is_widget(child):
        options = tab_take(src, child)
        if options is not None:
            index = tab_put(self, child, options,
                            None if index is None or index < 0 else index)
            self._state["index"] = index
    return self._call("move_tab_from", src, child, index)


def _tab_set_tab_title(self, child, title):
    """set_tab_title(child, title): change the title of the tab (or MDI
    sub-window) holding `child`.  The title is kept in the options the
    tab was added with, so a browser that connects later shows it."""
    if _is_widget(child):
        for pos, entry in enumerate(self._children):
            if entry[0] is child:
                extra = entry[1]
                if extra and isinstance(extra[0], dict):
                    options, rest = dict(extra[0]), tuple(extra[1:])
                else:
                    # added without options (or with None for them)
                    options, rest = {}, tuple(extra[1:]) if extra else ()
                options["title"] = title
                self._children[pos] = (child, (options,) + rest,
                                       entry[2], entry[3])
                break
    return self._call("set_tab_title", child, title)


TAB_CUSTOM_METHODS = {
    ("TabWidget", "set_tab_title"): _tab_set_tab_title,
    ("StackWidget", "set_tab_title"): _tab_set_tab_title,
    ("MDIWidget", "set_tab_title"): _tab_set_tab_title,
    ("TabWidget", "insert_widget"): _tab_insert_widget,
    ("TabWidget", "remove"): _tab_remove,
    ("TabWidget", "remove_widget"): _tab_remove,
    ("TabWidget", "move_tab"): _tab_move_tab,
    ("TabWidget", "move_tab_from"): _tab_move_tab_from,
}
