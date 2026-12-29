"""WhatsApp desktop: reading chat names and the message box from Windows' accessibility tree (no real WhatsApp needed)."""
import pytest

from ramai.policy import PolicyError
from ramai.tools import whatsapp as W


def test_chat_key_treats_own_chat_names_alike():
    assert W.chat_key("@demo_me (You)") == W.chat_key("@demo_me") == W.chat_key("demo_me") == W.chat_key("Demo_Me")
    assert W.chat_key("Metal Info Service P5 60") == W.chat_key("metal info  service p5 60")
    assert W.chat_key("Ram (Personal)") != W.chat_key("Ram")


def test_row_title_from_accessible_row_names():
    assert W.row_title("@demo_me (You) 1:51 pm No change in rates") == "@demo_me (You)"
    assert W.row_title("64 unread messages Metal Info Service P5 60 2:05 pm Copper 11635") == "Metal Info Service P5 60"
    assert W.row_title("1 unread message Ram (Personal) Yesterday Photo") == "Ram (Personal)"
    assert W.row_title("TPL Budgets Thursday Draft: hello") == "TPL Budgets"
    assert W.row_title("Jason Mantai 16/12/2026 ok") == "Jason Mantai"


class FakeDesktop(W.Desktop):
    def __init__(self, rows=None, boxes=None):
        super().__init__(app=None)
        self.h = 1
        self._rows = rows or []
        self.boxes = list(boxes or [])   # what composer() returns on each call
        self.clicks, self.keys = [], []

    def fg_guard(self):
        pass

    def list_rows(self):
        return self._rows

    def composer(self):
        return self.boxes.pop(0) if len(self.boxes) > 1 else (self.boxes[0] if self.boxes else None)

    def ocr_bottom(self):
        return []


@pytest.fixture
def fake_input(monkeypatch):
    import pyautogui

    log = []
    monkeypatch.setattr(pyautogui, "click", lambda x, y: log.append(("click", x, y)))
    monkeypatch.setattr(pyautogui, "hotkey", lambda *k: log.append(("hotkey",) + k))
    monkeypatch.setattr(pyautogui, "press", lambda k: log.append(("press", k)))
    monkeypatch.setattr(W.uia, "rect", lambda el: (100, 900, 300, 940))
    monkeypatch.setattr(W.time, "sleep", lambda s: None)
    return log


def test_exact_row_finds_own_chat_without_searching():
    d = FakeDesktop(rows=[{"title": "TPL Budgets", "cx": 5, "cy": 10, "visible": True}, {"title": "@demo_me (You)", "cx": 5, "cy": 30, "visible": True}])
    assert d.exact_row("@demo_me (You)")["cy"] == 30
    assert d.exact_row("demo_me")["cy"] == 30
    assert d.exact_row("demo") is None          # not exact: falls back to WhatsApp search
    assert d.exact_row("TPL") is None


def test_exact_row_refuses_two_chats_with_the_same_name():
    d = FakeDesktop(rows=[{"title": "Ravi", "cx": 5, "cy": 10, "visible": True}, {"title": "Ravi", "cx": 5, "cy": 30, "visible": True}])
    assert d.exact_row("Ravi") is None


def test_composer_empty_box_is_clicked(fake_input):
    d = FakeDesktop(boxes=[("el", "\n")])
    d.focus_composer()
    assert ("click", 200, 920) in fake_input
    assert not any(k[0] == "hotkey" for k in fake_input)    # nothing cleared


def test_composer_waits_for_whatsapp_to_draw_the_box(fake_input):
    d = FakeDesktop(boxes=[None, None, ("el", "")])
    d.focus_composer()
    assert ("click", 200, 920) in fake_input


def test_someone_elses_draft_is_never_cleared(fake_input):
    d = FakeDesktop(boxes=[("el", "half-written note to the supplier")])
    d.typed = "Copper 11635"
    with pytest.raises(PolicyError, match="did not type"):
        d.focus_composer()
    assert not any(k[0] in ("hotkey", "press") for k in fake_input)


def test_ramais_own_leftover_is_cleared(fake_input):
    d = FakeDesktop(boxes=[("el", "Copper 11635\n"), ("el", "")])
    d.typed = "Copper 11635"
    d.focus_composer()
    assert ("hotkey", "ctrl", "a") in fake_input and ("press", "delete") in fake_input
    assert fake_input[-1] == ("click", 200, 920)


def test_no_box_at_all_still_refuses(fake_input, monkeypatch):
    t = iter(range(0, 100))
    monkeypatch.setattr(W.time, "time", lambda: next(t))
    d = FakeDesktop(boxes=[None])
    with pytest.raises(PolicyError, match="not visible"):
        d.focus_composer()
    assert not fake_input


def test_exact_row_scrolls_a_loaded_chat_into_view(fake_input, monkeypatch):
    import pyautogui

    monkeypatch.setattr(pyautogui, "moveTo", lambda x, y: fake_input.append(("move", x, y)))
    monkeypatch.setattr(pyautogui, "scroll", lambda n: fake_input.append(("scroll", n)))
    d = FakeDesktop()
    d.geom = lambda: (0, 0, 1900, 1000, 700)
    d.bring_into_view = lambda title: False         # WhatsApp cannot do it itself: the wheel is used
    up = lambda: any(x[0] == "scroll" and x[1] > 0 for x in fake_input)
    d.list_rows = lambda: [{"title": "@demo_me (You)", "cx": 5, "cy": 300 if up() else -80,
                            "visible": up()}]
    assert d.exact_row("demo_me")["cy"] == 300
    assert up() and not [x for x in fake_input if x[0] == "scroll" and x[1] < 0]     # scrolled up, towards the chat


def test_a_known_chat_name_on_screen_is_used_before_searching(tmp_path):
    from types import SimpleNamespace

    from ramai.core import DB
    from ramai.people import People

    ppl = People(DB(tmp_path / "t.db"))
    ppl.note(wa_title="@demo_me (You)", source="whatsapp", sent="whatsapp")
    ppl.learn("demo", "whatsapp", "wa:" + __import__("ramai.people", fromlist=["norm"]).norm("@demo_me (You)"))
    d = FakeDesktop(rows=[{"title": "@demo_me (You)", "cx": 5, "cy": 30, "visible": True}])
    d.app = SimpleNamespace(people=ppl)
    d.ensure = lambda: None
    d.search = lambda q, ctx: pytest.fail("must not search: the chat is on screen")
    rows, used = d.ranked_matches("demo", None)
    assert rows[0]["title"] == "@demo_me (You)" and "before" in rows[0]["why"]

# ---------------------------------------------------------------- the chat is looked for again before every click
def _opening(monkeypatch, log, ys, opens_at=None, by_name=False):
    """A desktop whose chat list glides: `ys` are the positions read one after the other (the last one stays)."""
    import pyautogui

    monkeypatch.setattr(pyautogui, "moveTo", lambda x, y: log.append(("move", x, y)))
    monkeypatch.setattr(W.uia, "wait_for", lambda fn, *a: fn())
    d, ys = FakeDesktop(), list(ys)
    d.list_rows = lambda: [{"title": "Demo Chat", "cx": 5, "cy": ys.pop(0) if len(ys) > 1 else ys[0], "visible": True}]
    d.list_area = lambda: (286, 1008)
    d.ranked_matches = lambda q, ctx: ([{"title": "Demo Chat", "cx": 5, "cy": 750, "visible": True}], [q])
    d.reads_as, d.uncover, d.reset_search = lambda row: True, lambda x, y: None, lambda: None
    d.header_seen = lambda: "(nothing readable)"
    d.open_row = lambda t: by_name and not log.append(("by name", t))
    d.header_ok = lambda t: t if ("click", 5, opens_at) in log or ("by name", t) in log else None
    return d


def test_a_gliding_list_is_waited_for_and_the_click_lands_on_the_chat(fake_input, monkeypatch):
    d = _opening(monkeypatch, fake_input, [700, 620, 540, 500, 500], opens_at=500)
    assert d.open_chat("Demo Chat", None) == "Demo Chat"
    assert [x for x in fake_input if x[0] == "click"] == [("click", 5, 500)]      # never at 750, where it used to be


def test_when_clicks_do_not_open_it_the_chat_is_opened_by_name(fake_input, monkeypatch):
    d = _opening(monkeypatch, fake_input, [500], opens_at=None, by_name=True)
    assert d.open_chat("Demo Chat", None) == "Demo Chat"
    assert len([x for x in fake_input if x[0] == "click"]) == 2 and ("by name", "Demo Chat") in fake_input


def test_another_name_at_that_spot_is_never_clicked(fake_input, monkeypatch):
    d = _opening(monkeypatch, fake_input, [500])
    d.reads_as = lambda row: False
    with pytest.raises(PolicyError, match="cannot confirm"):
        d.open_chat("Demo Chat", None)
    assert not [x for x in fake_input if x[0] == "click"]


def test_the_name_on_screen_is_compared_with_the_chat(monkeypatch):
    from types import SimpleNamespace as N

    from ramai import ocr

    d = FakeDesktop()
    d.geom = lambda: (0, 0, 1900, 1000, 660)
    for texts, ok in ((["Kevin", "Monday"], False), (["@myself (You)", "Monday"], True), (["@mysef (Yuu)"], True), ([], True)):
        monkeypatch.setattr(ocr, "read_region", lambda *a, **k: [N(text=t) for t in texts])
        assert d.reads_as({"title": "@myself (You)", "cx": 300, "cy": 500}) is ok, texts


def test_a_window_on_top_is_named_and_nothing_is_clicked(monkeypatch):
    from ramai import view

    d = FakeDesktop()
    d.full_view = lambda: None
    monkeypatch.setattr(view, "window_at", lambda x, y: 77)
    monkeypatch.setattr(view, "_pid", lambda h: h)
    monkeypatch.setattr(view, "title_of", lambda h: "Quick settings")
    with pytest.raises(PolicyError, match="'Quick settings' stays on top"):
        d.uncover(5, 5)
    monkeypatch.setattr(view, "window_at", lambda x, y: d.h)
    d.uncover(5, 5)


def test_the_window_that_keeps_the_front_is_named(monkeypatch):
    from ramai import view

    t = iter(range(0, 4000, 5))
    monkeypatch.setattr(W.time, "time", lambda: next(t))
    monkeypatch.setattr(W.time, "sleep", lambda s: None)
    monkeypatch.setattr(W.uia, "user32", type("U", (), {"IsWindow": staticmethod(lambda h: True), "GetForegroundWindow": staticmethod(lambda: 77)}))
    monkeypatch.setattr(W.uia, "focus_window", lambda h: None)
    monkeypatch.setattr(W.uia, "wait_for", lambda *a: None)
    for n, v in (("unpark_mouse", False), ("free_foreground", None), ("idle_seconds", 0.0), ("title_of", "Google Gemini")):
        monkeypatch.setattr(view, n, lambda *a, _v=v: _v)
    d = W.Desktop(app=None)
    d.h = 1
    with pytest.raises(PolicyError, match="'Google Gemini' keeps the front") as e:
        d.fg_guard()
    assert W.RECOVERABLE.search(str(e.value))


# ------------------------------------- 23 Dec 2026: the list says it is 45,443 px tall, and the click hit the taskbar's Search
def _tall_list(monkeypatch, cy):
    """What WhatsApp really reports on a 1920x1080 screen: a list box as tall as all chats, the wanted chat far below."""
    from ramai import dock

    d = W.Desktop(app=None)
    d.h = 1
    d.geom = lambda: (0, 0, 1931, 1019, 666)
    monkeypatch.setattr(dock, "work_area", lambda h: (0, 0, 1920, 1008))
    rects = {"grid": (97, 286, 651, 45443), "box": (128, 156, 634, 216), "row0": (97, 355, 651, 469), "taskbar": (97, 982, 651, 1096), "mine": (97, cy - 57, 651, cy + 57)}
    names = {"row0": "Demo Group 10:15 hello", "taskbar": "Office Test 09:12 hi", "mine": "Demo Chat 08:45 summary"}

    class El(str):
        CurrentIsOffscreen = False

        def FindFirst(self, scope, cond):
            return El("grid") if cond == "grid" else El("box")

        def FindAll(self, scope, cond):
            kids = [El("row0"), El("taskbar"), El("mine")]
            return type("K", (), {"Length": 3, "GetElement": staticmethod(lambda i: kids[i])})

    class Auto:
        CreatePropertyCondition = staticmethod(lambda p, v: v)
        CreateAndCondition = staticmethod(lambda a, b: "grid" if b == "Chat list" else "box")
        CreateTrueCondition = staticmethod(lambda: True)

    monkeypatch.setattr(W.uia, "uia", lambda: Auto)
    monkeypatch.setattr(W.uia, "root", lambda h: El("root"))
    monkeypatch.setattr(W.uia, "rect", lambda el: rects[str(el)])
    monkeypatch.setattr(W.uia, "name_of", lambda el: names[str(el)])
    return d


def test_only_chats_really_on_the_screen_count_as_visible(monkeypatch):
    d = _tall_list(monkeypatch, 2407)
    assert d.list_area()[1] == 1008 and 270 <= d.list_area()[0] <= 310
    assert {r["title"]: r["visible"] for r in d.list_rows()} == {"Demo Group": True, "Office Test": False, "Demo Chat": False}


def test_a_chat_below_the_screen_is_scrolled_to_and_never_pointed_at(fake_input, monkeypatch):
    import pyautogui

    monkeypatch.setattr(pyautogui, "moveTo", lambda x, y: fake_input.append(("move", x, y)))
    d = FakeDesktop()
    place = {"cy": 2407}
    d.list_area = lambda: (286, 1008)
    d.geom = lambda: (0, 0, 1931, 1019, 666)
    d.list_rows = lambda: [{"title": "Demo Chat", "cx": 374, "cy": place["cy"], "visible": place["cy"] < 950}]
    d.bring_into_view = lambda title: bool(place.update(cy=600) or fake_input.append(("asked WhatsApp", title)) or True)
    d.reads_as = lambda row: True
    assert d.spot({"title": "Demo Chat", "cx": 374, "cy": 2407, "visible": True}, again=False) is None     # not even the pointer goes there
    row = d.exact_row("Demo Chat")
    assert row["cy"] == 600 and d.spot(row, again=False)["cy"] == 600
    assert all(y < 1008 for kind, *p in fake_input if kind == "move" for y in p[1:])


def test_a_point_outside_the_screen_is_refused(monkeypatch):
    from ramai import pointer

    size = {76: 0, 77: 0, 78: 1920, 79: 1080}
    monkeypatch.setattr(pointer, "u32", type("U", (), {"GetSystemMetrics": staticmethod(lambda i: size[i])}))
    pointer.on_the_screen(374, 900)
    for x, y in ((374, 2407), (374, 1080), (-5, 10), (1920, 10)):
        with pytest.raises(PolicyError, match="outside the screen"):
            pointer.on_the_screen(x, y)


def test_a_windows_panel_in_front_is_closed_but_not_while_you_use_it_or_when_it_is_an_app(monkeypatch):
    from ramai import view

    keys, state = [], {"fg": 7, "exe": "searchhost.exe", "idle": 9.0}

    class U:
        GetForegroundWindow = staticmethod(lambda: state["fg"])

        @staticmethod
        def keybd_event(vk, *a):
            keys.append(vk)
            state["fg"] = 1

    monkeypatch.setattr(view, "u32", U)
    monkeypatch.setattr(view, "_exe", lambda h: state["exe"])
    monkeypatch.setattr(view, "idle_seconds", lambda: state["idle"])
    monkeypatch.setattr(view.time, "sleep", lambda s: None)
    assert view.close_flyout() and set(keys) == {0x1B}
    keys.clear()
    for change in ({"fg": 7, "idle": 0.2}, {"idle": 9.0, "exe": "excel.exe"}):
        state.update(change)
        assert not view.close_flyout() and not keys
