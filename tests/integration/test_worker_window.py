"""The worker window: its page, its bridge, closing it and the start options (Section 17.6)."""

from __future__ import annotations

import json
import re
import sys
import threading
from collections.abc import Callable, Iterator
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from jobhelper.shared.config import WorkerConfig
from jobhelper.shared.logging import configure_logging
from jobhelper.worker import main as worker_main
from jobhelper.worker.instance import Instance
from jobhelper.worker.main import main
from jobhelper.worker.service import WorkerService
from jobhelper.worker.startup import StartWithWindows
from jobhelper.worker.window import desktop, tray
from jobhelper.worker.window.bridge import NAMES, Bridge, Endpoint
from jobhelper.worker.window.desktop import QUIT_TEXT, WindowError, WorkerWindow
from jobhelper.worker.window.page import build_page
from tests.integration.page_tools import open_page
from tests.integration.worker_tools import (
    KEY,
    Bench,
    FakeRegistry,
    MemoryKeyring,
    memory_keyring,
    until,
)

ROOT = Path(__file__).resolve().parents[2]
PAGE_FILES = ROOT / "src" / "jobhelper" / "worker" / "window"


@pytest.fixture
def bench(tmp_path: Path) -> Bench:
    return Bench(tmp_path)


@pytest.fixture(autouse=True)
def store() -> Iterator[MemoryKeyring]:
    with memory_keyring() as fake:
        yield fake


def make_bridge(
    service: Any,
    folder: Callable[[], Path | None] = lambda: None,
    registry: Any = None,
) -> Bridge:
    return Bridge(service, folder, StartWithWindows(registry or FakeRegistry()), has_tray=True)


# --- The page, without a browser ---


class Tags(HTMLParser):
    def __init__(self, page: str) -> None:
        super().__init__()
        self.found: list[tuple[str, dict[str, str]]] = []
        self.feed(page)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.found.append((tag, {name: value or "" for name, value in attrs}))

    @property
    def ids(self) -> list[str]:
        return [attrs["id"] for _, attrs in self.found if "id" in attrs]


def read(name: str) -> str:
    return (PAGE_FILES / name).read_text(encoding="utf-8")


def test_the_page_allows_only_its_own_script_and_style() -> None:
    first, second = build_page(), build_page()
    [(_, policy)] = [t for t in Tags(first).found if "http-equiv" in t[1]]
    nonce = re.search(r"script-src 'nonce-([\w-]{32})'", policy["content"])
    assert nonce is not None
    assert policy["content"] == (
        f"default-src 'none'; script-src 'nonce-{nonce[1]}'; style-src 'nonce-{nonce[1]}'; "
        "base-uri 'none'; form-action 'none'"
    )
    assert nonce[1] not in second
    assert "{{" not in first
    used = [attrs.get("nonce") for tag, attrs in Tags(first).found if tag in {"script", "style"}]
    assert used == [nonce[1], nonce[1]]


def test_the_page_needs_nothing_from_outside() -> None:
    page = build_page()
    assert "://" not in page
    for _, attrs in Tags(page).found:
        assert not {"src", "href", "style", "action"} & attrs.keys()
        assert not [name for name in attrs if name.startswith("on")]


def test_the_script_never_makes_html_or_code_from_text() -> None:
    script = read("page.js")
    for way in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(",
                "Function(", "createContextualFragment", ".style"):  # fmt: skip
        assert way not in script


def test_every_control_has_a_label_and_every_id_exists_once() -> None:
    tags = Tags(build_page())
    assert len(tags.ids) == len(set(tags.ids))
    labelled = {attrs["for"] for tag, attrs in tags.found if tag == "label" and "for" in attrs}
    inside = re.findall(r"<label[^>]*>\s*<input[^>]*>", read("index.html"))
    fields = [attrs for tag, attrs in tags.found if tag == "input"]
    assert len(fields) == len(inside) + sum(1 for f in fields if f.get("id") in labelled)
    for _, attrs in tags.found:
        for name in ("aria-labelledby", "aria-describedby", "for"):
            assert name not in attrs or attrs[name] in tags.ids
    wanted = set(re.findall(r'\$\("([\w-]+)"\)', read("page.js")))
    wanted |= set(re.findall(r'(?:setText|setWord)\("([\w-]+)"', read("page.js")))
    assert wanted <= set(tags.ids)


def test_only_stages_and_answers_are_read_aloud() -> None:
    live = [
        attrs["id"]
        for _, attrs in Tags(build_page()).found
        if "aria-live" in attrs or attrs.get("role") in {"status", "alert"}
    ]
    assert live == ["message", "announce"]


def test_the_colours_are_those_of_dads_app() -> None:
    def tokens(text: str) -> dict[str, str]:
        return dict(re.findall(r"^\s*(--[\w-]+): ([^;]+);", text, re.MULTILINE))

    ours = tokens(read("page.css"))
    theirs = tokens((ROOT / "ui" / "src" / "tokens.css").read_text(encoding="utf-8"))
    assert len(ours) > 30
    assert ours == {name: theirs[name] for name in ours}
    rules = read("page.css").split("font-size: 18px;")[1]
    assert not re.search(r"#[0-9a-fA-F]{3}", rules), "every other colour comes from a token"


def test_the_limits_of_the_page_are_those_of_the_settings() -> None:
    schema = WorkerConfig.model_json_schema()["$defs"]
    for tag, attrs in Tags(build_page()).found:
        table, _, name = attrs.get("data-setting", "").partition(".")
        if tag == "input" and attrs["type"] == "number":
            rule = schema[{"limits": "LimitsConfig", "gemini": "GeminiConfig"}[table]]
            assert float(attrs["max"]) == rule["properties"][name]["maximum"]
            low = rule["properties"][name]
            assert float(attrs["min"]) == low.get("minimum", 1)


def test_the_page_and_the_bridge_know_the_same_actions(bench: Bench) -> None:
    asked = set(re.findall(r'(?:act|ask)\("(\w+)"', read("page.js")))
    with bench.service() as service:
        assert asked == make_bridge(service).actions
        settings = service.snapshot["settings"]
        assert {table: set(names) for table, names in NAMES.items()} == {
            table: set(settings[table]) for table in NAMES
        }


# --- The bridge ---


def test_the_bridge_answers_with_the_state(bench: Bench) -> None:
    with bench.service() as service:
        answer = make_bridge(service).call("look")
        assert answer["ok"]
        assert answer["now"]["settings"]["engine"]["name"] == "codex"
        assert (answer["now"]["has_tray"], answer["now"]["with_windows"]) == (True, False)
        json.dumps(answer)


def test_wrong_calls_are_refused_without_harm(bench: Bench, monkeypatch: Any) -> None:
    with bench.service() as service:
        bridge = make_bridge(service)
        for name, value in [
            ("stop", None), ("_save", {}), ("", None), ("pause", "yes"), ("cancel", 5),
            ("save", None), ("save", {"name": "exchange_folder", "value": "/x"}),
            ("save", {"name": 3, "value": 1}), ("start", ["x"]), ("with_windows", 1),
        ]:  # fmt: skip
            answer = bridge.call(name, value)
            assert not answer["ok"], name
            assert answer["message"]
        assert not bench.folders.config.exists()

        def broken() -> None:
            raise RuntimeError("private text")

        monkeypatch.setattr(service, "retry", broken)
        answer = bridge.call("retry")
        assert not answer["ok"]
        assert "private text" not in json.dumps(answer)


def test_only_the_dialog_can_choose_the_folder(bench: Bench, tmp_path: Path) -> None:
    chosen: list[Path | None] = [None, bench.folders.root / "work", tmp_path / "new"]
    (tmp_path / "new").mkdir()
    with bench.service() as service:
        bridge = make_bridge(service, lambda: chosen.pop(0))
        assert bridge.call("folder", "/from/the/page").keys() == {"ok", "now"}
        assert not bridge.call("folder")["ok"], "the worker's own folder is not shared"
        answer = bridge.call("folder")
        assert [check["state"] for check in answer["checks"]] == ["ok", "ok", "ok"]
        until(lambda: (tmp_path / "new" / "protocol.json").exists())
        until(lambda: service.snapshot["folder"]["path"] == str(tmp_path / "new"))
    assert "new" in bench.folders.config.read_text(encoding="utf-8")


def test_the_key_never_comes_back(bench: Bench, store: MemoryKeyring) -> None:
    configure_logging(bench.folders.logs, "worker.log")
    with bench.service(engine={"name": "gemini"}) as service:
        bridge = make_bridge(service)
        assert bridge.call("look")["now"]["key_saved"] is False
        answers = [bridge.call("save_key", f"{KEY} "), bridge.call("look")]
        assert store.saved == {("JobHelperWorker", "gemini"): KEY}
        assert answers[1]["now"]["key_saved"] is True
        wrong = bridge.call("save_key", f"{KEY} {KEY}")
        assert not wrong["ok"]
        assert KEY not in json.dumps([*answers, wrong])
        assert bridge.call("delete_key")["now"]["key_saved"] is False
    assert store.saved == {}
    files = [p for p in bench.folders.root.rglob("*") if p.is_file()]
    assert files
    assert not [p for p in files if KEY.encode() in p.read_bytes()]


def test_the_store_is_not_opened_without_gemini(bench: Bench, store: MemoryKeyring) -> None:
    store.locked = True
    with bench.service() as service:
        assert make_bridge(service).call("look")["now"]["key_saved"] is None


def test_start_with_windows_from_the_page(bench: Bench) -> None:
    registry = FakeRegistry()
    with bench.service() as service:
        bridge = make_bridge(service, registry=registry)
        assert bridge.call("with_windows", True)["now"]["with_windows"] is True
        assert registry.values
        assert bridge.call("with_windows", False)["now"]["with_windows"] is False
        assert not registry.values


# --- The page in a real browser, without a window ---


def test_the_page_works_with_pywebview_and_the_strict_policy(bench: Bench) -> None:
    """The scripts of pywebview are the real ones. They must not need ``eval``."""
    bench.warnings = ["<img src=x onerror=alert(1)> did not answer."]
    request_id = bench.send()
    with bench.service() as service, open_page(make_bridge(service)) as page:
        page.until(lambda: "Step 2 of 2" in page.text("#stage"))
        assert page.text("#announce") == "Step 2 of 2: Checking that jobs are still open"
        assert page.text("#warnings") == "<img src=x onerror=alert(1)> did not answer."
        assert page.page.locator("#warnings img").count() == 0

        page.page.click("#pause")
        page.until(lambda: page.text("#pause") == "Continue with new work")
        assert not service.snapshot["accepting"]

        # Escape and "Keep it" change nothing. All of this works with the keyboard alone.
        page.page.focus("#cancel")
        page.page.keyboard.press("Enter")
        assert page.page.evaluate("document.activeElement.id") == "ask-no"
        page.page.keyboard.press("Escape")
        assert page.page.evaluate("document.activeElement.id") == "cancel"
        assert bench.state(request_id) == "running"
        page.page.keyboard.press("Enter")
        page.page.keyboard.press("Tab")
        page.page.keyboard.press("Enter")
        page.until(lambda: bench.state(request_id) == "cancelled")
        page.until(lambda: page.text("#state-word") == "Paused")
        assert page.page.evaluate("document.activeElement.id") == "cancel"
        assert page.problems == []


def test_settings_and_waiting_requests_on_the_page(bench: Bench, monkeypatch: Any) -> None:
    bench.go_on.set()
    request_id = bench.send()
    with (
        bench.service(automatic=False) as service,
        open_page(make_bridge(service, registry=FakeRegistry()), width=560) as page,
    ):
        page.until(lambda: page.page.locator("#waiting button").count() == 2)
        page.page.get_by_role("button", name=re.compile("^Start: Resume details")).click()
        page.until(lambda: bench.state(request_id) == "ready")
        page.until(lambda: "Resume details, Codex" in page.text("#last"))

        page.page.click("summary:has-text('Sources')")
        page.page.get_by_label("LinkedIn", exact=True).uncheck()
        page.until(lambda: page.text("#message") == "Saved")
        assert service.config.boards["linkedin"] is False

        page.page.click("summary:has-text('Limits')")
        field = page.page.get_by_label("Most AI calls for each batch")
        field.fill("0")
        field.press("Tab")
        assert page.text("#message") == "Use a whole number from 1 to 500."
        page.until(lambda: field.input_value() == "180")
        field.fill("20")
        field.press("Tab")
        page.until(lambda: service.config.limits.ai_calls == 20)

        page.page.get_by_label("Gemini (costs money)").check()
        page.until(lambda: page.page.locator("#gemini").is_visible())
        assert "Gemini is never used" in page.text("#gemini")
        assert page.page.get_by_label("Most money for each month, in QAR").input_value() == "0"
        page.page.get_by_label("Gemini key").fill(KEY)
        page.page.get_by_role("button", name="Save key").click()
        assert page.page.get_by_label("Gemini key").input_value() == ""
        page.until(lambda: page.text("#key-state") == "A key is saved on this computer.")
        width = page.page.evaluate("document.documentElement.scrollWidth")
        assert width <= 560, "nothing is cut off in a narrow window"
        assert page.problems == []


# --- The window ---


class FakeEvent:
    def __init__(self) -> None:
        self.handlers: list[Callable[..., Any]] = []

    def __iadd__(self, handler: Callable[..., Any]) -> FakeEvent:
        self.handlers.append(handler)
        return self

    def fire(self) -> bool:
        """Like pywebview: ``False`` from one handler stops the closing."""
        return False not in [handler() for handler in self.handlers]


class FakeWebview:
    """Stands in for pywebview, which would open a real window."""

    FileDialog = SimpleNamespace(FOLDER=20)
    toolkit = "edgechromium"

    def __init__(self) -> None:
        self.settings: dict[str, Any] = {}
        self.renderer: str | None = None
        self.screens = self._read_screens()
        self.options: dict[str, Any] = {}
        self.did: list[str] = []
        self.closed = threading.Event()
        self.answer_cancel = False
        self.confirm_close = False
        self.native = None
        self.chosen: list[str] | None = None
        names = ("closing", "shown", "minimized", "restored", "maximized")
        self.events = SimpleNamespace(**{name: FakeEvent() for name in names})

    def _read_screens(self) -> Iterator[object]:
        """Like pywebview: only reading the screens starts the toolkit and sets ``renderer``."""
        self.renderer = self.toolkit
        yield object()

    def create_window(self, title: str, **options: Any) -> FakeWebview:
        self.options = {"title": title, **options}
        return self

    def start(self, **options: Any) -> None:
        assert options == {"private_mode": True, "debug": False}
        self.events.shown.fire()
        assert self.closed.wait(20)

    def run_js(self, script: str) -> None: ...

    def show(self) -> None:
        self.did.append("show")

    def hide(self) -> None:
        self.did.append("hide")

    def restore(self) -> None:
        self.did.append("restore")

    def destroy(self) -> None:
        self.press_close()

    def create_file_dialog(self, kind: int) -> list[str] | None:
        assert kind == 20
        return self.chosen

    def press_close(self) -> None:
        if not self.events.closing.fire():
            return
        if self.confirm_close:
            self.did.append("ask")
            if self.answer_cancel:
                return
        self.closed.set()


class FakeTray:
    def __init__(self, show: Callable[[], None], leave: Callable[[], None]) -> None:
        self.show, self.leave = show, leave
        self.told: list[str] = []
        self.removed = False

    def notify(self, text: str) -> None:
        self.told.append(text)

    def remove(self) -> None:
        self.removed = True


@pytest.fixture
def web(monkeypatch: pytest.MonkeyPatch) -> FakeWebview:
    fake = FakeWebview()
    monkeypatch.setitem(sys.modules, "webview", fake)
    monkeypatch.setattr(desktop, "on_mac_quit", lambda action: None)
    return fake


def open_window(service: Any, bench: Bench, *, icon: bool, hidden: bool = False) -> WorkerWindow:
    return WorkerWindow(
        service,
        Instance(bench.folders.root),
        hidden=hidden,
        make_tray=FakeTray if icon else (lambda show, leave: None),  # type: ignore[arg-type]
        startup=StartWithWindows(FakeRegistry()),
    )


def test_the_window_shows_the_page_without_a_server(bench: Bench, web: FakeWebview) -> None:
    with bench.service() as service:
        window = open_window(service, bench, icon=False, hidden=True)
        assert "Content-Security-Policy" in web.options["html"]
        assert "url" not in web.options
        assert isinstance(web.options["js_api"], Endpoint)
        assert not [name for name in vars(web.options["js_api"]) if not name.startswith("_")]
        assert not web.options["hidden"], "without an icon nobody could find the worker"
        web.chosen = [str(bench.shared)]
        assert window.choose_folder() == bench.shared
        web.chosen = None
        assert window.choose_folder() is None


def test_with_an_icon_closing_only_hides(bench: Bench, web: FakeWebview) -> None:
    request_id = bench.send()
    with bench.service() as service:
        window = open_window(service, bench, icon=True, hidden=True)
        assert web.options["hidden"]
        runner = threading.Thread(target=window.run)
        runner.start()
        until(lambda: service.is_working)
        web.press_close()
        assert web.did == ["hide"]
        assert service.is_working

        icon: Any = window._tray
        icon.show()
        # Quit asks first, because a request is running. Cancel keeps everything as it is.
        web.answer_cancel = True
        icon.leave()
        assert web.did == ["hide", "show", "show", "ask"]
        assert runner.is_alive()
        web.press_close()
        assert web.did[-1] == "hide"

        bench.go_on.set()
        until(lambda: bench.state(request_id) == "ready")
        until(lambda: not service.is_working)
        icon.leave()
        runner.join(5)
        assert not runner.is_alive()
        assert web.did[-1] == "hide", "nothing is running, so there is no question"
        assert icon.removed


def test_without_an_icon_closing_asks_and_then_stops(bench: Bench, web: FakeWebview) -> None:
    request_id = bench.send()
    with bench.service() as service:
        window = open_window(service, bench, icon=False)
        assert web.options["localization"] == {"global.quitConfirmation": QUIT_TEXT}
        assert "continues from the same place next time" in QUIT_TEXT
        runner = threading.Thread(target=window.run)
        runner.start()
        until(lambda: service.is_working)
        web.answer_cancel = True
        web.press_close()
        assert web.did == ["ask"]
        assert runner.is_alive()
        web.answer_cancel = False
        web.press_close()
        runner.join(5)
        assert not runner.is_alive()
        assert "hide" not in web.did
    assert bench.checkpoint(request_id)["finished"] is None


def test_windows_can_still_shut_down(bench: Bench, web: FakeWebview) -> None:
    with bench.service() as service:
        window = open_window(service, bench, icon=True)
        for reason, stopped in (("UserClosing", True), ("WindowsShutDown", False)):
            event = SimpleNamespace(CloseReason=reason, Cancel=True)
            window._windows_shuts_down(None, event)
            assert event.Cancel is stopped


def test_an_update_stops_a_busy_worker_without_a_question(
    bench: Bench, web: FakeWebview, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(WorkerService, "is_working", True)
    web.answer_cancel = True  # Nobody is there to press the other button.
    first = Instance(bench.folders.root)
    assert first.acquire()
    with bench.service() as service:
        window = open_window(service, bench, icon=True, hidden=True)

        def run() -> None:
            window.run()
            first.release()

        runner = threading.Thread(target=run)
        runner.start()
        assert Instance(bench.folders.root).stop_first(15)
        runner.join(10)
    assert web.did == []


def test_a_second_start_and_a_problem_reach_the_helper(bench: Bench, web: FakeWebview) -> None:
    first, second = Instance(bench.folders.root), Instance(bench.folders.root)
    assert first.acquire()
    try:
        with bench.service() as service:
            window = open_window(service, bench, icon=True)
            until(lambda: service.snapshot["state"] == "idle")
            runner = threading.Thread(target=window.run)
            runner.start()
            web.events.minimized.fire()
            assert second.show_first()
            until(lambda: web.did == ["restore", "show"])
            web.events.restored.fire()
            icon: Any = window._tray
            assert icon.told == []
            bench.shared.rename(bench.shared.with_name("moved"))
            service.look_again()
            until(lambda: icon.told == ["The shared folder cannot be found."])
            icon.leave()
            runner.join(5)
            assert not runner.is_alive()
    finally:
        first.release()


def test_no_icon_stays_when_the_window_cannot_open(
    bench: Bench, web: FakeWebview, monkeypatch: pytest.MonkeyPatch
) -> None:
    icons: list[FakeTray] = []

    def make_tray(show: Callable[[], None], leave: Callable[[], None]) -> Any:
        icons.append(FakeTray(show, leave))
        show()  # A very early click does nothing.
        leave()
        return icons[0]

    def broken(title: str, **options: Any) -> None:
        raise RuntimeError("no window")

    monkeypatch.setattr(web, "create_window", broken)
    with bench.service() as service, pytest.raises(WindowError, match="could not open"):
        WorkerWindow(service, Instance(bench.folders.root), make_tray=make_tray)
    assert icons[0].removed


def test_a_missing_webview_is_explained(
    bench: Bench, web: FakeWebview, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(desktop, "sys", SimpleNamespace(platform="win32"))
    web.toolkit = "mshtml"
    with bench.service() as service, pytest.raises(WindowError, match="WebView2"):
        open_window(service, bench, icon=False)


# --- The icon beside the clock ---


def test_the_icon_has_open_and_quit(monkeypatch: pytest.MonkeyPatch) -> None:
    did: list[str] = []

    class Icon:
        def __init__(self, name: str, picture: Any, title: str, menu: Any) -> None:
            self.menu = menu
            assert (name, title) == ("JobHelperWorker", "Job Helper Worker")
            assert picture.size == (64, 64)

        def run_detached(self) -> None:
            did.append("run")

        def notify(self, text: str, title: str) -> None:
            raise OSError("no notifications here")

        def stop(self) -> None:
            did.append("stop")

    fake = SimpleNamespace(
        Icon=Icon,
        Menu=lambda *items: items,
        MenuItem=lambda text, action, default=False: (text, action, default),
    )
    monkeypatch.setitem(sys.modules, "pystray", fake)
    icon = tray.Tray(lambda: did.append("show"), lambda: did.append("leave"))
    menu: Any = icon._icon.menu
    assert [(text, default) for text, _, default in menu] == [("Open", True), ("Quit", False)]
    for _, action, _ in menu:
        action()
    icon.notify("A problem")
    icon.remove()
    assert did == ["run", "show", "leave", "stop"]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has the icon")
def test_other_systems_have_no_icon() -> None:
    assert tray.start_tray(lambda: None, lambda: None) is None


# --- Start options ---


def test_the_program_opens_the_window(
    tmp_path: Path, web: FakeWebview, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(desktop, "start_tray", lambda show, leave: None)
    codes: list[int] = []
    arguments = ["--data", str(tmp_path / "data")]
    program = threading.Thread(target=lambda: codes.append(main(arguments)))
    program.start()
    # Sample data works without any setup.
    until(lambda: (tmp_path / "data" / "sample-exchange" / "worker" / "heartbeat.json").exists())
    assert main([*arguments, "--once"]) == 1, "one worker at a time"
    assert main([*arguments, "--hidden"]) == 0, "Windows starts it when it is open already"
    assert web.did == []
    assert main(arguments) == 0
    until(lambda: "show" in web.did)
    web.press_close()
    program.join(20)
    assert codes == [0]
    assert main([*arguments, "--once"]) == 0, "the place is free again"


@pytest.mark.parametrize("option", ["--once", "--no-window", "--sample-batch"])
def test_the_terminal_modes_open_no_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, option: str
) -> None:
    ran: list[bool] = []

    async def run(worker: Any, *, once: bool) -> None:
        ran.append(once)

    def no_window(*_: Any) -> int:
        raise AssertionError("a window")

    monkeypatch.setattr(worker_main, "run_worker", run)
    monkeypatch.setattr(worker_main, "run_window", no_window)
    assert main(["--engine", "mock", "--data", str(tmp_path), option]) == 0
    assert ran == [option != "--no-window"]


def test_a_problem_before_the_window_is_explained(
    tmp_path: Path, web: FakeWebview, capsys: pytest.CaptureFixture[str]
) -> None:
    class NoScreen(FakeWebview):
        @property
        def screens(self) -> Any:
            raise RuntimeError("no screen")

        @screens.setter
        def screens(self, value: Any) -> None: ...

    sys.modules["webview"] = NoScreen()  # type: ignore[assignment]
    assert main(["--data", str(tmp_path)]) == 2
    assert "could not open its window" in capsys.readouterr().err
    assert not [t for t in threading.enumerate() if t.name == "worker"]
