"""
Tests for what widgets do while no browser is connected: the answers of
browser-only queries, and the custom cursors that a browser gets when it
connects.  Both backends are tested.
"""

import asyncio
import inspect
import logging

import pytest

import pgwidgets.async_.application as async_app
import pgwidgets.async_.widget as async_widget
import pgwidgets.sync.application as sync_app
import pgwidgets.sync.widget as sync_widget

TREE = {'a': {'b': {'name': 'b'}}, 'c': {'name': 'c'}}
COLUMNS = [{'label': 'Name', 'key': 'name'}]


class Backend:
    """A session of one of the backends, that records what it sends.

    Parameters
    ----------
    name : str
        'sync' or 'async'.
    """

    def __init__(self, name):
        is_async = self.is_async = name == 'async'
        app_mod, widget_mod = ((async_app, async_widget) if is_async else
                               (sync_app, sync_widget))
        app = app_mod.Application.__new__(app_mod.Application)
        app._concurrency = "concurrent"
        app._max_sessions = None
        app._sessions = {}
        app._logger = logging.getLogger("pgwidgets.test")
        app._widget_classes = widget_mod.build_all_widget_classes()
        self.sent = []
        self.connected = False
        self.returns = {}  # what the browser returns, by method
        self.session = app_mod.Session(app, 1, ws=None)

        def send(msg):
            if not self.connected:
                return None
            self.sent.append(msg)
            return {"type": "result",
                    "value": self.returns.get(msg.get("method"))}

        async def send_async(msg):
            return send(msg)

        self.session._send = send_async if is_async else send
        self.widgets = self.session.get_widgets()

    def do(self, result):
        """Finish a call of either backend, and return its result."""
        if inspect.isawaitable(result):
            async def wait():
                return await result
            return asyncio.run(wait())
        return result

    def connect(self):
        """Reconstruct the widgets; return (method, args) of the calls."""
        self.sent.clear()
        self.connected = True
        self.do(self.session.reconstruct())
        self.connected = False
        return [(m["method"], m["args"]) for m in self.sent
                if m["type"] == "call"]


@pytest.fixture(params=['sync', 'async'])
def backend(request):
    return Backend(request.param)


def test_tree_queries(backend):
    do = backend.do
    tree = do(backend.widgets.TreeView(columns=COLUMNS))
    assert do(tree.get_subtree()) == {}
    do(tree.set_tree(TREE))
    for name in ('get_selected', 'get_selected_cells', 'get_expanded',
                 'get_collapsed'):
        assert do(getattr(tree, name)()) == [], name
    for status in ('selected', 'expanded', 'collapsed'):
        assert do(tree.get_subtree(status)) == {}, status

    # the whole tree is known, and is ours to change
    for args in ((), ('all',)):
        subtree = do(tree.get_subtree(*args))
        assert subtree == TREE
        subtree.clear()
    # not the same as there being no items under the path
    assert do(tree.get_subtree(['a'])) is None


def test_table_queries(backend):
    do = backend.do
    table = do(backend.widgets.TableView(columns=COLUMNS))
    assert do(table.get_selected()) == []
    assert do(table.get_selected_cells()) == []


def test_empty_answers_are_not_shared(backend):
    do = backend.do
    tree = do(backend.widgets.TreeView(columns=COLUMNS))
    do(tree.get_selected()).append('x')
    assert do(tree.get_selected()) == []


def test_other_queries_have_no_answer(backend):
    """A size etc. isn't known; and an Expander's get_collapsed() is not a
    list."""
    do = backend.do
    tree = do(backend.widgets.TreeView(columns=COLUMNS))
    assert do(tree.get_column_widths()) is None
    assert do(do(backend.widgets.Expander()).get_collapsed()) != []


def test_cursors_are_registered_on_connect(backend, tmp_path):
    do = backend.do
    path = tmp_path / 'cursor.svg'
    path.write_text('<svg/>')
    canvas = do(backend.widgets.Canvas())
    do(canvas.add_cursor('pick', 'data:old', 1, 2))
    do(canvas.add_cursor('pan', str(path), 3, 4, [16, 16]))
    do(canvas.add_cursor('pick', 'data:new', 5, 6))
    do(canvas.set_cursor('pan'))
    # the file isn't needed any more
    path.unlink()

    # each browser gets them, before being told which one to use
    for i in range(2):
        calls = [c for c in backend.connect() if 'cursor' in c[0]]
        assert [(name, args[0]) for name, args in calls] == [
            ('add_cursor', 'pick'), ('add_cursor', 'pan'),
            ('set_cursor', 'pan')]
        assert calls[0][1] == ['pick', 'data:new', 5, 6, None]
        assert calls[1][1][1].startswith('data:image/svg')
        assert calls[1][1][2:] == [3, 4, [16, 16]]


def test_text_cursor_is_not_the_mouse_cursor(backend):
    """set_cursor() of a TextSource moves the text cursor."""
    cls = type(backend.do(backend.widgets.TextSource()))
    base = (sync_widget if not backend.is_async else async_widget).Widget
    assert cls.set_cursor is not base.set_cursor
    assert type(backend.do(backend.widgets.Label())).set_cursor \
        is base.set_cursor


def test_cursor_of_a_factory_widget(backend):
    """The widgets that methods like add_name() return have cursors, too."""
    do = backend.do
    menu = do(do(backend.widgets.MenuBar()).add_name('File'))
    do(menu.set_cursor('crosshair'))
    assert menu._cursor_name == 'crosshair'
    # the browser answers with the widgets it makes
    backend.returns['add_name'] = {"__wid__": 1001, "__class__": "Menu"}
    calls = backend.connect()
    assert ('set_cursor', ['crosshair']) in calls


@pytest.mark.parametrize('kind', ['TreeView', 'TableView'])
def test_column_widths_are_kept(backend, kind):
    do = backend.do
    columns = COLUMNS + [{'label': 'Size', 'key': 'size'}]

    def widths():
        return [c for c in backend.connect() if 'width' in c[0]]

    view = do(getattr(backend.widgets, kind)(columns=columns))
    assert widths() == []
    do(view.set_column_width('name', 50))
    do(view.set_optimal_column_widths())
    assert widths() == [('set_optimal_column_widths', [])]
    do(view.set_column_width('name', 60))
    do(view.set_column_width('size', 70))
    do(view.set_column_width('name', 80))
    for i in range(2):
        assert widths() == [('set_optimal_column_widths', []),
                            ('set_column_width', ['name', 80]),
                            ('set_column_width', ['size', 70])]
    # new columns come with their own
    do(view.set_columns(columns))
    assert widths() == []


@pytest.mark.parametrize('kind', ['TreeView', 'TableView'])
def test_dragged_column_widths_are_kept(backend, kind):
    do = backend.do
    view = do(getattr(backend.widgets, kind)(columns=COLUMNS))
    if 'column_resized' not in view._defn['callbacks']:
        pytest.skip("this pgwidgets-js doesn't report it")
    do(view.set_column_width('name', 50))

    async def drag():
        # (the async session needs a running loop for this)
        backend.session._dispatch_callback(view._wid, 'column_resized',
                                           {'name': 72.5})
    asyncio.run(drag())
    assert ('set_column_width', ['name', 72.5]) in backend.connect()
    # the program can still change it
    do(view.set_optimal_column_widths())
    assert 'set_column_width' not in [c[0] for c in backend.connect()]
