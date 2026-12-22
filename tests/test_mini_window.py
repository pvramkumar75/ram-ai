"""The small RAM AI window while a task runs: where it goes, that it gets out of the way of clicks, and the switches."""
import pytest

from ramai import dock as D


AREA = (0, 0, 1920, 1040)


def test_mini_rect_defaults_to_bottom_right():
    assert D.mini_rect(None, (400, 210), AREA) == (1920 - 400 - 16, 1040 - 210 - 16, 400, 210)


def test_mini_rect_uses_the_last_position_and_stays_on_screen():
    assert D.mini_rect([100, 120], (400, 210), AREA) == (100, 120, 400, 210)
    assert D.mini_rect([1800, 1000], (400, 210), AREA) == (1520, 830, 400, 210)     # pushed back inside
    assert D.mini_rect([-500, -50], (400, 210), AREA) == (0, 0, 400, 210)
    assert D.mini_rect([10, 10], (400, 210), (1920, 0, 3840, 1040)) == (1920, 10, 400, 210)   # second monitor


class FakeSettings(dict):
    def set(self, k, v):
        self[k] = v


class FakeApp:
    def __init__(self, **s):
        self.settings = FakeSettings({"dock_while_working": True, "work_view": "mini", "mini_pos": [], **s})


def test_mode_follows_the_settings():
    assert D.Dock(FakeApp()).mode() == "mini"
    assert D.Dock(FakeApp(work_view="side")).mode() == "side"
    assert D.Dock(FakeApp(dock_while_working=False)).mode() == "off"
    assert D.Dock(FakeApp(work_view="hide")).mode() == "hide"
    assert D.Dock(FakeApp(work_view="nonsense")).mode() == "hide"      # RAM AI minimises by default


@pytest.fixture
def win(monkeypatch):
    """One fake RAM AI window: its rectangle, and every move made to it."""
    state = {"rect": (1504, 814, 1904, 1024), "moves": []}
    monkeypatch.setattr(D, "_rect", lambda h: state["rect"])
    monkeypatch.setattr(D.u32, "IsWindow", lambda h: True)
    monkeypatch.setattr(D.u32, "IsIconic", lambda h: False)

    def swp(h, after, x, y, w, hh, flags):
        state["moves"].append((x, y, w, hh))
        state["rect"] = (x, y, x + w, y + hh)
        return 1
    monkeypatch.setattr(D.u32, "SetWindowPos", swp)
    monkeypatch.setattr(D.time, "sleep", lambda s: None)
    d = D.Dock(FakeApp())
    d.ramai, d.view, d.area = 42, "mini", AREA
    return d, state


def test_click_under_the_small_window_moves_it_aside(win):
    d, state = win
    d.clear_point(1700, 900)                      # inside the window, bottom right
    assert state["moves"], "it must move"
    x, y, w, h = state["moves"][-1]
    assert not (x <= 1700 <= x + w and y <= 900 <= y + h)
    assert x == 16                                # to the left side, same height


def test_click_elsewhere_leaves_it_alone(win):
    d, state = win
    d.clear_point(400, 300)
    assert not state["moves"]


def test_only_the_small_window_is_moved_aside(win):
    d, state = win
    d.view = "full"
    d.clear_point(1700, 900)
    assert not state["moves"]


def test_expand_remembers_where_the_user_left_it(win, monkeypatch):
    d, state = win
    d.saved = ((100, 100, 1500, 900), False, False)
    monkeypatch.setattr(D.u32, "ShowWindow", lambda h, c: 1)
    import ramai.uia as U
    monkeypatch.setattr(U, "focus_window", lambda h: None)
    state["rect"] = (300, 200, 700, 410)          # the user dragged it here
    assert d.expand()
    assert d.app.settings["mini_pos"] == [300, 200]
    assert d.view == "full"
    assert [m for m in state["moves"] if m[2]][-1] == (100, 100, 1400, 800)   # the full window's old size and place

# ------------------------------------------------------------ work_view = "hide": RAM AI minimises, only the task's window shows
@pytest.fixture
def hidden(monkeypatch):
    """A RAM AI window that is minimised for a task; every show command and move made to it is recorded."""
    state = {"iconic": False, "show": [], "moves": []}
    monkeypatch.setattr(D, "_rect", lambda h: (1504, 814, 1904, 1024))
    monkeypatch.setattr(D, "work_area", lambda h: AREA)
    monkeypatch.setattr(D.u32, "IsWindow", lambda h: True)
    monkeypatch.setattr(D.u32, "IsIconic", lambda h: state["iconic"])
    monkeypatch.setattr(D.u32, "IsZoomed", lambda h: False)

    def show(h, cmd):
        state["show"].append(cmd)
        state["iconic"] = cmd == D.SW_SHOWMINNOACTIVE
        return 1

    def swp(h, after, x, y, w, hh, flags):
        state["moves"].append((x, y, w, hh))
        return 1
    monkeypatch.setattr(D.u32, "ShowWindow", show)
    monkeypatch.setattr(D.u32, "SetWindowPos", swp)
    monkeypatch.setattr(D.time, "sleep", lambda s: None)
    d = D.Dock(FakeApp(work_view="hide"))
    monkeypatch.setattr(d, "_find_ramai", lambda minimised_too=False: 42)
    return d, state


def test_the_window_is_minimised_while_a_task_runs_and_comes_back_after(hidden):
    d, state = hidden
    d.start()
    assert d.view == "hidden" and state["iconic"] and state["show"] == [D.SW_SHOWMINNOACTIVE]
    assert d.hidden()
    d.stop()
    assert D.SW_RESTORE in state["show"] and not state["iconic"]      # the answer is in front again
    assert d.ramai is None and not d.hidden()


def test_an_approval_brings_the_small_window_and_it_hides_again_once_answered(hidden):
    d, state = hidden
    d.start()
    d.reveal(hide_after=True)                          # the approval manager
    assert d.view == "mini" and not state["iconic"] and d.hide_after
    assert state["moves"] and state["moves"][-1][2:] == (400, 210)
    d.set_tall(True)                                   # the window shows the approval card
    assert d.view == "mini" and not state["iconic"]
    d.set_tall(False)                                  # answered
    assert d.view == "hidden" and state["iconic"] and not d.hide_after


def test_calling_it_up_yourself_does_not_hide_it_again(hidden):
    d, state = hidden
    d.start()
    d.reveal()                                         # the wake phrase or Ctrl+Alt+H
    d.set_tall(True)
    d.set_tall(False)
    assert d.view == "mini" and not state["iconic"]


def test_the_full_window_can_be_opened_from_the_hidden_state(hidden, monkeypatch):
    d, state = hidden
    import ramai.uia as U
    monkeypatch.setattr(U, "focus_window", lambda h: None)
    d.start()
    assert d.expand()
    assert d.view == "full" and not state["iconic"] and D.SW_RESTORE in state["show"]
