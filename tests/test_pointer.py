"""RAM AI's own see-through pointer, and your hands stopping it at once. No test moves the real mouse."""
import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

import ramai.pointer as ptr
import ramai.takeover as tk_mod
from ramai.pointer import Pointer, picture, premultiplied
from ramai.policy import PolicyError
from ramai.takeover import Takeover


def ctx(**scratch):
    c = SimpleNamespace(task_id="t", device="PC", cancel=threading.Event(), scratch=scratch)
    c.stopped = c.cancel.is_set
    return c


@pytest.fixture()
def mouse(monkeypatch):
    """A pretend mouse: records what would have been done to the real one."""
    import pyautogui

    m = SimpleNamespace(at=(500, 300), log=[])

    def move(x, y):
        m.at = (x, y)
        m.log.append(("move", x, y))

    def click(x, y, clicks=1, button="left"):
        m.at = (x, y)
        m.log.append(("click", x, y, clicks, button))

    monkeypatch.setattr(pyautogui, "position", lambda: m.at)
    monkeypatch.setattr(pyautogui, "click", click)
    monkeypatch.setattr(pyautogui.platformModule, "_moveTo", move)
    return m


def pointer(busy=False):
    p = Pointer(enabled=False)
    p.you_are_busy = lambda: busy
    return p


# ------------------------------------------------------------------ pressing
def test_nobody_at_the_mouse_an_ordinary_click(mouse, monkeypatch):
    monkeypatch.setattr(ptr, "press_control", lambda *a: pytest.fail("not needed"))
    p = pointer()
    assert p.press(10, 20)["how"] == "mouse"
    assert mouse.log == [("click", 10, 20, 1, "left")]


def test_your_mouse_is_not_touched_when_a_button_can_be_pressed_directly(mouse, monkeypatch):
    monkeypatch.setattr(ptr, "press_control", lambda x, y: "Save")
    assert pointer(busy=True).press(10, 20) == {"how": "pressed without the mouse", "control": "Save"}
    assert mouse.log == []


def test_otherwise_your_mouse_is_borrowed_and_put_back(mouse, monkeypatch):
    monkeypatch.setattr(ptr, "press_control", lambda x, y: None)
    p = pointer(busy=True)
    p.press(10, 20)
    assert mouse.log == [("click", 10, 20, 1, "left"), ("move", 500, 300)]
    assert p.wheel_home() == (500, 300) and mouse.at == (10, 20)     # scrolling still happens where RAM AI works


def test_double_and_right_clicks_are_always_real(mouse, monkeypatch):
    monkeypatch.setattr(ptr, "press_control", lambda *a: pytest.fail("cannot do that"))
    pointer(busy=True).press(1, 2, double=True)
    pointer(busy=True).press(1, 2, button="right")
    assert [e for e in mouse.log if e[0] == "click"] == [("click", 1, 2, 2, "left"), ("click", 1, 2, 1, "right")]


def test_a_stop_just_before_the_click_prevents_it(mouse):
    def stop():
        raise PolicyError("Stopped by user")

    with pytest.raises(PolicyError):
        pointer().press(1, 2, before=stop)
    assert mouse.log == []


def test_never_put_back_into_a_corner(mouse, monkeypatch):
    monkeypatch.setattr(ptr, "press_control", lambda x, y: None)
    mouse.at = (0, 0)                          # the corner is the automation fail-safe
    pointer(busy=True).press(10, 20)
    assert mouse.at == (10, 20)


# ------------------------------------------------------------------ drawing
def test_picture_is_see_through_and_premultiplied():
    im = picture("Save", 0.4, 1.25)
    assert im.mode == "RGBA" and im.getpixel((0, 0))[3] == 0 and im.getextrema()[3][1] > 200
    raw = premultiplied(im)
    assert len(raw) == im.width * im.height * 4
    assert all(max(raw[i:i + 3]) <= raw[i + 3] for i in range(0, len(raw), 4))


def test_drawing_trouble_never_stops_a_task(monkeypatch):
    p = Pointer()
    monkeypatch.setattr(ptr, "overlay", lambda *a: 1 / 0)
    t0 = time.monotonic()
    p.glide(5, 5, "x")
    p.tap()
    assert time.monotonic() - t0 < 1 and not p.enabled and p.at == (5, 5)


# ------------------------------------------------------------------ your hands
def test_a_nudge_is_not_a_movement_but_a_sweep_is():
    tk = Takeover()
    assert not tk.moved(10.0, 100, 100) and not tk.moved(10.1, 110, 105)
    assert tk.moved(10.2, 130, 120)
    assert not tk.moved(12.0, 160, 120)        # a new movement starts after a pause


def test_escape_twice_quickly_and_not_held_down():
    tk = Takeover()
    assert not tk.escape(1.0, True) and not tk.escape(1.1, True) and not tk.escape(1.2, True)    # held: repeats
    tk.escape(1.3, False)
    assert tk.escape(1.4, True)
    tk.escape(1.5, False)
    assert not tk.escape(1.6, True)            # a third press starts again
    tk.escape(1.7, False)
    assert not tk.escape(3.0, True)            # too slow


def acting():
    tk = Takeover()
    assert asyncio.run(tk.gate(ctx(), "type_text")) is False and tk.acting
    return tk


def test_moving_the_mouse_holds_typing_until_it_is_still(monkeypatch):
    monkeypatch.setattr(tk_mod, "MOVE_SETTLE", 0.3)
    tk = acting()
    tk.last_sweep = time.monotonic()
    t0 = time.monotonic()
    tk.hold(ctx())
    assert 0.25 <= time.monotonic() - t0 < 1 and not tk.cut


def test_a_click_or_take_control_cuts_the_action_and_the_next_one_waits(monkeypatch):
    monkeypatch.setattr(tk_mod, "IDLE_SECONDS", 0.2)
    tk = acting()
    tk.last_action = time.monotonic() + 0.001
    with pytest.raises(PolicyError, match="took over"):
        tk.hold(ctx())
    assert tk.user_intervened()
    assert asyncio.run(tk.gate(ctx(), "click")) is True       # looks again first
    assert not tk.cut and not tk.user_intervened()


def test_stop_ends_a_hold_at_once():
    tk = acting()
    tk.last_sweep = time.monotonic() + 100
    c = ctx()
    threading.Timer(0.1, c.cancel.set).start()
    t0 = time.monotonic()
    with pytest.raises(PolicyError, match="Stopped"):
        tk.hold(c)
    assert time.monotonic() - t0 < 0.3


def test_looking_and_background_steps_are_never_held():
    tk = Takeover()
    tk.last_sweep = tk.last_action = time.monotonic() + 100
    tk.hold(ctx())                              # no action is using the mouse: returns at once


def test_escape_twice_stops_only_the_task_on_the_screen():
    on, off, gone = ctx(screen=True), ctx(), []
    app = SimpleNamespace(settings={"mouse_interrupts": True}, loop=None, db=None,
                          orchestrator=SimpleNamespace(running={"a": (None, on), "b": (None, off)}, cancel=gone.append))
    Takeover(app).stop_screen_task()
    assert gone == ["a"] and on.stopped() and not off.stopped()


def test_switched_off_in_settings():
    tk = Takeover(SimpleNamespace(settings={"mouse_interrupts": False}))
    tk.acting, tk.last_sweep = True, time.monotonic() + 100
    tk.hold(ctx())
