"""
Tests for tabs moved between and within TabWidgets: the tab order and
current index that the session keeps (and replays on reconstruction),
whether the move is made by code or by the user dragging a tab in the
browser, and the calls pushed to the session's other browsers.
"""

from tests.test_reconstruct import _make_session


def _tabs(W, prefix, n=3, **kwargs):
    tw = W.TabWidget(**kwargs)
    kids = []
    for i in range(n):
        child = W.Label(f"{prefix}{i}")
        tw.add_widget(child, {"title": f"{prefix}{i}"})
        kids.append(child)
    return tw, kids


def _titles(tw):
    return [entry[1][0]["title"] for entry in tw._children]


def _ref(w):
    return {"__wid__": w.wid}


def _session_with_pushes():
    s = _make_session()
    pushed = []
    s._push = lambda wid, method, *args: pushed.append((wid, method, args))
    return s, pushed


def _replayed_titles(s, tw):
    """The titles of the tabs of `tw`, in the order reconstruction adds
    them to it."""
    s.start_recording()
    s.reconstruct()
    s.stop_recording()
    titles = []
    for m in s._recorded:
        if (m.get("type") == "call" and m.get("wid") == tw.wid
                and m.get("method") == "add_widget"):
            titles.append(m["args"][1]["title"])
    return titles


class TestFromCode:

    def test_insert_widget(self):
        s = _make_session()
        W = s.get_widgets()
        tw, _kids = _tabs(W, "a")
        x = W.Label("x")
        tw.insert_widget(1, x, {"title": "x"})
        assert _titles(tw) == ["a0", "x", "a1", "a2"]
        assert tw.index_of(x) == 1
        assert x._parent is tw
        assert x not in s._root_widgets
        assert _replayed_titles(s, tw) == ["a0", "x", "a1", "a2"]

    def test_insert_keeps_current_tab(self):
        s = _make_session()
        W = s.get_widgets()
        tw, _kids = _tabs(W, "a")
        tw.set_index(1)
        tw.insert_widget(0, W.Label("x"), {"title": "x"})
        assert tw.get_index() == 2

    def test_remove_keeps_current_tab(self):
        s = _make_session()
        W = s.get_widgets()
        tw, kids = _tabs(W, "a")
        tw.set_index(2)
        tw.remove(kids[0])
        assert tw.get_index() == 1
        assert kids[0] in s._root_widgets
        assert kids[0]._parent is None

    def test_move_tab(self):
        s = _make_session()
        W = s.get_widgets()
        tw, kids = _tabs(W, "a")
        tw.move_tab(kids[0], 2)
        assert _titles(tw) == ["a1", "a2", "a0"]
        assert tw.get_index() == 2
        assert _replayed_titles(s, tw) == ["a1", "a2", "a0"]

    def test_move_tab_from(self):
        s = _make_session()
        W = s.get_widgets()
        a, akids = _tabs(W, "a")
        b, _bkids = _tabs(W, "b")
        b.move_tab_from(a, akids[1], 1)
        assert _titles(a) == ["a0", "a2"]
        assert _titles(b) == ["b0", "a1", "b1", "b2"]
        assert akids[1]._parent is b
        assert b.get_index() == 1
        assert _replayed_titles(s, b) == ["b0", "a1", "b1", "b2"]


class TestFromBrowser:

    def test_page_move(self):
        s, pushed = _session_with_pushes()
        W = s.get_widgets()
        a, akids = _tabs(W, "a", movable=True, group=1)
        b, _bkids = _tabs(W, "b", movable=True, group=1)
        a.set_index(2)
        child = akids[0]

        s._dispatch_callback(b.wid, "page-move", _ref(a), _ref(child), 1)

        assert _titles(a) == ["a1", "a2"]
        assert _titles(b) == ["b0", "a0", "b1", "b2"]
        assert child._parent is b
        # the current tab of the source stays the same tab
        assert a.get_index() == 1
        assert b.get_index() == 1
        assert pushed == [(b.wid, "move_tab_from",
                           (_ref(a), _ref(child), 1))]
        assert _replayed_titles(s, b) == ["b0", "a0", "b1", "b2"]
        assert _replayed_titles(s, a) == ["a1", "a2"]

    def test_page_move_of_current_tab(self):
        s, _pushed = _session_with_pushes()
        W = s.get_widgets()
        a, akids = _tabs(W, "a", movable=True)
        b, _bkids = _tabs(W, "b", movable=True)
        a.set_index(1)
        # the browser shows a neighbour of the tab that went, and says so
        # before it reports the move
        s._dispatch_callback(a.wid, "page-switch", _ref(akids[2]), 1)
        s._dispatch_callback(b.wid, "page-move", _ref(a), _ref(akids[1]), 3)
        assert a.get_index() == 1
        assert a.index_to_widget(1) is akids[2]
        assert _titles(b) == ["b0", "b1", "b2", "a1"]

    def test_page_reorder(self):
        s, pushed = _session_with_pushes()
        W = s.get_widgets()
        tw, kids = _tabs(W, "a", reorderable=True)
        s._dispatch_callback(tw.wid, "page-reorder", _ref(kids[0]), 2)
        assert _titles(tw) == ["a1", "a2", "a0"]
        assert tw.get_index() == 2
        assert pushed == [(tw.wid, "move_tab", (_ref(kids[0]), 2))]

    def test_unknown_child_is_ignored(self):
        s, pushed = _session_with_pushes()
        W = s.get_widgets()
        a, _akids = _tabs(W, "a")
        b, bkids = _tabs(W, "b")
        s._dispatch_callback(b.wid, "page-move", _ref(a), _ref(bkids[0]), 0)
        assert _titles(a) == ["a0", "a1", "a2"]
        assert _titles(b) == ["b0", "b1", "b2"]
        assert pushed == []

    def test_listened_for(self):
        s = _make_session()
        W = s.get_widgets()
        tw, _kids = _tabs(W, "a")
        assert {"page-move", "page-reorder"} <= tw._auto_sync_actions


class TestSetTabTitle:

    def _sent(self, s, func):
        s.start_recording()
        func()
        s.stop_recording()
        return [(m["method"], m["args"]) for m in s._recorded
                if m.get("type") == "call"]

    def test_title_kept_and_sent(self):
        s = _make_session()
        W = s.get_widgets()
        tw, kids = _tabs(W, "a")
        sent = self._sent(s, lambda: tw.set_tab_title(kids[1], "renamed"))
        assert sent == [("set_tab_title", [_ref(kids[1]), "renamed"])], \
            "the new title is sent to the browser"
        assert _titles(tw) == ["a0", "renamed", "a2"], \
            "the tab keeps its new title in the options it was added with"
        assert _replayed_titles(s, tw) == ["a0", "renamed", "a2"], \
            "reconstruction adds the tab with its new title"

    def test_options_not_shared(self):
        s = _make_session()
        W = s.get_widgets()
        tw = W.TabWidget()
        options = {"title": "a"}
        child = W.Label("a")
        tw.add_widget(child, options)
        tw.set_tab_title(child, "b")
        assert options == {"title": "a"}, \
            "the caller's options dict is left alone"
        assert _titles(tw) == ["b"], "the tab has the new title"

    def test_added_without_options(self):
        s = _make_session()
        W = s.get_widgets()
        tw = W.TabWidget()
        child = W.Label("a")
        tw.add_widget(child)
        tw.set_tab_title(child, "b")
        assert _titles(tw) == ["b"], \
            "a tab added without options gets the new title"

    def test_moved_tab_keeps_title(self):
        s = _make_session()
        W = s.get_widgets()
        a, kids = _tabs(W, "a")
        b, _ = _tabs(W, "b", n=1)
        a.set_tab_title(kids[0], "renamed")
        b.move_tab_from(a, kids[0])
        assert _titles(b) == ["b0", "renamed"], \
            "a tab moved to another TabWidget keeps its new title"

    def test_not_a_tab(self):
        s = _make_session()
        W = s.get_widgets()
        tw, _kids = _tabs(W, "a")
        tw.set_tab_title(W.Label("z"), "nothing")
        assert _titles(tw) == ["a0", "a1", "a2"], \
            "a widget that isn't a tab changes nothing"

    def test_mdi_and_stack(self):
        s = _make_session()
        W = s.get_widgets()
        for klass in (W.MDIWidget, W.StackWidget):
            w = klass()
            child = W.Label("a")
            w.add_widget(child, {"title": "a"})
            sent = self._sent(s, lambda w=w, child=child:
                              w.set_tab_title(child, "b"))
            assert sent == [("set_tab_title", [_ref(child), "b"])], \
                f"{klass.__name__} sends the new title"
            assert _titles(w) == ["b"], \
                f"{klass.__name__} keeps the new title"
