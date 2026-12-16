"""WhatsApp desktop: reading chat names and the message box from Windows' accessibility tree (no real WhatsApp needed)."""
import pytest

from ramai.policy import PolicyError
from ramai.tools import whatsapp as W


def test_chat_key_treats_own_chat_names_alike():
    assert W.chat_key("@ramkumarpv (You)") == W.chat_key("@ramkumarpv") == W.chat_key("ramkumarpv") == W.chat_key("RamkumarPV")
    assert W.chat_key("Metal Info Service P5 60") == W.chat_key("metal info  service p5 60")
    assert W.chat_key("Ram (Personal)") != W.chat_key("Ram")


def test_row_title_from_accessible_row_names():
    assert W.row_title("@ramkumarpv (You) 1:51 pm No change in rates") == "@ramkumarpv (You)"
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
    d = FakeDesktop(rows=[{"title": "TPL Budgets", "cx": 5, "cy": 10, "visible": True}, {"title": "@ramkumarpv (You)", "cx": 5, "cy": 30, "visible": True}])
    assert d.exact_row("@ramkumarpv (You)")["cy"] == 30
    assert d.exact_row("ramkumarpv")["cy"] == 30
    assert d.exact_row("ramkumar") is None          # not exact: falls back to WhatsApp search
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
    seen = iter([[{"title": "@ramkumarpv (You)", "cx": 5, "cy": -80, "visible": False}],
                 [{"title": "@ramkumarpv (You)", "cx": 5, "cy": 300, "visible": True}]])
    d.list_rows = lambda: next(seen)
    assert d.exact_row("ramkumarpv")["cy"] == 300
    assert ("scroll", 360) in fake_input            # scrolled up, towards the chat


def test_a_known_chat_name_on_screen_is_used_before_searching(tmp_path):
    from types import SimpleNamespace

    from ramai.core import DB
    from ramai.people import People

    ppl = People(DB(tmp_path / "t.db"))
    ppl.note(wa_title="@ramkumarpv (You)", source="whatsapp", sent="whatsapp")
    ppl.learn("ramkumar", "whatsapp", "wa:" + __import__("ramai.people", fromlist=["norm"]).norm("@ramkumarpv (You)"))
    d = FakeDesktop(rows=[{"title": "@ramkumarpv (You)", "cx": 5, "cy": 30, "visible": True}])
    d.app = SimpleNamespace(people=ppl)
    d.ensure = lambda: None
    d.search = lambda q, ctx: pytest.fail("must not search: the chat is on screen")
    rows, used = d.ranked_matches("ramkumar", None)
    assert rows[0]["title"] == "@ramkumarpv (You)" and "before" in rows[0]["why"]
