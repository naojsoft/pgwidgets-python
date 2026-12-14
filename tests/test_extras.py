"""
Tests for pgwidgets.extras subpackage.

Verifies that the extras modules import cleanly and expose their
documented public API.
"""

import os
import tempfile


def test_file_browser_import():
    """The FileBrowser class should be importable from pgwidgets.extras."""
    from pgwidgets.extras.file_browser import FileBrowser
    assert FileBrowser is not None
    assert hasattr(FileBrowser, "popup")
    assert hasattr(FileBrowser, "add_ext_filter")
    assert hasattr(FileBrowser, "clear_filters")
    assert hasattr(FileBrowser, "set_directory")
    assert hasattr(FileBrowser, "set_filename")
    assert hasattr(FileBrowser, "set_mode")
    assert hasattr(FileBrowser, "on")


def test_file_browser_default_icons_loaded():
    """The ICONS dict should have 'file', 'folder', 'parent' set
    to data: URIs at module import time."""
    from pgwidgets.extras.file_browser import ICONS
    for category in ("file", "folder", "parent"):
        assert category in ICONS, f"missing default icon: {category}"
        assert ICONS[category].startswith("data:"), (
            f"icon for {category} is not a data URI")


def test_set_icon_registers_new_category():
    """set_icon() should add a new entry to the ICONS dict."""
    from pgwidgets.extras.file_browser import ICONS, set_icon

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        f.write(b"fake png bytes")
        path = f.name
    try:
        set_icon("py", path)
        assert "py" in ICONS
        assert ICONS["py"].startswith("data:image/png;base64,")
    finally:
        os.unlink(path)


def test_extras_package_importable():
    """The pgwidgets.extras package itself should be importable."""
    import pgwidgets.extras
    assert pgwidgets.extras.__doc__  # has a docstring


def _file_browser(mode, directory):
    from tests.test_reconstruct import _make_session
    from pgwidgets.extras.file_browser import FileBrowser
    fb = FileBrowser(_make_session(), title="Browse", mode=mode)
    fb.set_directory(str(directory))
    chosen = []
    fb.add_callback("activated", lambda w, path: chosen.append(path))
    return fb, chosen


def test_file_browser_ok_label_follows_mode(tmp_path):
    """set_mode() changes the label of the OK button."""
    fb, _ = _file_browser("file", tmp_path)
    assert fb._btn_ok.get_text() == "Open"
    for mode, label in (("directory", "Select"), ("save", "Save"),
                        ("files", "Open")):
        fb.set_mode(mode)
        assert fb._btn_ok.get_text() == label


def test_file_browser_buttons_reconstructed(tmp_path):
    """The dialog's buttons are replayed for a newly connected browser."""
    fb, _ = _file_browser("directory", tmp_path)
    s = fb._dialog._session
    s.start_recording()
    s.reconstruct()
    s.stop_recording()
    adds = [m["args"] for m in s._recorded
            if m.get("type") == "call" and m["method"] == "add_button"]
    assert adds == [[{"__wid__": fb._btn_cancel.wid}, "cancel"],
                    [{"__wid__": fb._btn_ok.wid}, "ok"]]


def test_file_browser_directory_mode(tmp_path):
    """In 'directory' mode, OK chooses the folder selected in the list,
    or the one being shown if none is."""
    (tmp_path / "sub").mkdir()
    fb, chosen = _file_browser("directory", tmp_path)
    fb.popup()
    fb._accept()
    assert chosen == [str(tmp_path)]

    fb._name_entry.set_text("sub")
    fb._accept()
    assert chosen[-1] == str(tmp_path / "sub")


def test_file_browser_directory_mode_after_navigating(tmp_path):
    """A folder selected before going into it is not chosen again."""
    (tmp_path / "sub").mkdir()
    fb, chosen = _file_browser("directory", tmp_path)
    fb.popup()
    fb._name_entry.set_text("sub")
    fb._navigate_to(str(tmp_path / "sub"))
    assert fb._name_entry.get_text() == ""
    fb._accept()
    assert chosen == [str(tmp_path / "sub")]
