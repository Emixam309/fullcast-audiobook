"""The page's files: packaged, self-contained, every API address real, every string in both
languages. No JavaScript test framework: the files are read as text."""

import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from fullcast.ui import server as server_module
from fullcast.ui.routing import ROUTER
from fullcast.ui.server import static_files

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = {"index.html", "app.js", "api.js", "poller.js", "strings.js", "views.js", "style.css",
            "routes.js", "theme.js", "icons.js", "rail.js", "sources.js", "journal.js",
            "volume_card.js", "home.js", "journal_view.js", "summary.js", "library.js",
            "guard.js", "requests.js", "player.js", "playback.js", "answers.js", "takes.js",
            "voices.js", "transition.js", "music.js", "media_voices.js", "components.js",
            "all_voices.js", "bank.js",
            "stages.js", "volume_head.js", "icon.svg", "components.css", "home.css",
            "requests.css", "takes.css", "voices.css",
            "music.css", "guard.css", "journal.css"}  # fmt: skip
# view -> the module that registers it
VIEWS = {"home": "home.js", "requests": "requests.js", "guard": "guard.js",
         "journal": "journal_view.js", "library": "library.js", "media": "media_voices.js",
         "cast": "all_voices.js", "bank": "bank.js",
         "summary": "summary.js", "takes": "takes.js", "voices": "voices.js",
         "music": "music.js"}  # fmt: skip


@pytest.fixture(scope="module")
def static():
    return {name: data.decode("utf-8") for name, data in static_files().items()}


def scripts(static):
    return {name: text for name, text in static.items() if name.endswith(".js")}


def styles(static):
    """Every stylesheet, one after the other."""
    return "\n".join(text for name, text in static.items() if name.endswith(".css"))


def code_of(text):
    """A script without its line comments (the page's scripts hold no "//" in a string)."""
    return re.sub(r"(?m)^\s*//.*$|\s//\s.*$", "", text)


def string_table(static):
    text = static["strings.js"]
    body = text.split("/* strings:begin */", 1)[1].split("/* strings:end */", 1)[0]
    body = body.strip().removeprefix("const STRINGS =").strip().removesuffix(";")
    return json.loads(body)


def test_the_page_is_found_through_the_installed_package(static):
    assert EXPECTED <= set(static)


def test_every_file_is_lf_and_utf8_without_bom():
    for name, data in static_files().items():
        assert b"\r\n" not in data, name
        assert not data.startswith(b"\xef\xbb\xbf"), name


def test_the_page_loads_nothing_from_elsewhere(static):
    for name, text in static.items():
        if name.endswith(".svg"):  # the name of its format, never fetched
            text = text.replace('xmlns="http://www.w3.org/2000/svg"', "")
        assert not re.search(r"(https?:)?//[a-z0-9.-]+\.[a-z]{2,}", text, re.I), name
        assert "@import" not in text, name
        assert not re.search(r"url\(", text), name


def test_every_stylesheet_is_loaded_by_the_page(static):
    loaded = re.findall(r'<link rel="stylesheet" href="/static/([^"]+)">', static["index.html"])
    assert loaded[:2] == ["style.css", "components.css"]  # the common ones, then the views'
    assert sorted(loaded) == sorted(name for name in static if name.endswith(".css"))


def test_no_inline_script_or_style_and_no_eval(static):
    page = static["index.html"]
    for tag in re.findall(r"<script\b[^>]*>", page):
        # the theme alone is no module: it runs before the first display
        assert 'type="module"' in tag or tag == '<script src="/static/theme.js">'
        assert 'src="/static/' in tag
    assert not re.search(r"<script\b[^>]*>\s*[^<\s]", page)  # no code inside a script tag
    assert "<style" not in page and " style=" not in page
    assert not re.search(r"\son[a-z]+=", page)  # no onclick= and the like
    for name, text in scripts(static).items():
        for forbidden in ("eval(", "new Function", "innerHTML", "outerHTML", "insertAdjacentHTML",
                          "document.write", ".style.", "setAttribute(\"style\""):  # fmt: skip
            assert forbidden not in text, (name, forbidden)


def test_the_token_is_never_kept_in_a_cookie(static):
    for name, text in scripts(static).items():
        assert "document.cookie" not in text, name
    api = static["api.js"]
    assert "X-Fullcast-Token" in api
    assert "sessionStorage" in api
    assert "history.replaceState" in api  # the key leaves the address bar at once


def test_every_api_address_of_the_page_is_a_registered_route(static):
    server_module.load_routes()
    patterns = [re.compile(re.sub(r"<[a-z_]+>", "[^/]+", p) + "$") for _, p in ROUTER.patterns()]
    used = set()
    for text in scripts(static).values():
        for found in re.findall(r"[\"'`](/api/[^\"'`?]*)", text):
            used.add(re.sub(r"\$\{[^}]*\}", "x", found))
    assert used, "the page calls no API at all"
    missing = sorted(path for path in used if not any(p.match(path) for p in patterns))
    assert not missing


def test_both_languages_have_the_same_strings(static):
    table = string_table(static)
    assert set(table) == {"en", "fr"}
    assert set(table["en"]) == set(table["fr"])
    for language, strings in table.items():
        for key, text in strings.items():
            # a separator may be a space alone (between sentences), and what a work of one book
            # says of its volume nothing at all; any other string says something
            left_out = key.endswith("@single") or (key.startswith("separator.") and text)
            assert text.strip() or left_out, (language, key)
            # the same {names} in both languages
            assert set(re.findall(r"\{\w+\}", text)) == set(
                re.findall(r"\{\w+\}", table["en"][key])
            ), (language, key)


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the strings")
@pytest.mark.parametrize("language", ["en", "fr"])
def test_a_work_of_one_book_says_volume_in_no_string(static, tmp_path, language):
    (tmp_path / "strings.mjs").write_text(
        static["strings.js"] + "\nexport { STRINGS };\n", encoding="utf-8"
    )
    (tmp_path / "all.mjs").write_text(
        f"""
Object.defineProperty(globalThis, "navigator", {{ value: {{ languages: ["{language}"] }} }});
const {{ STRINGS, setOneBook, t }} = await import("./strings.mjs");
const all = () => Object.fromEntries(Object.keys(STRINGS.en).map((key) => [key, t(key)]));
const series = all();
setOneBook(true);
const single = all();
setOneBook(false);
console.log(JSON.stringify([series, single, all()]));
""",
        encoding="utf-8",
    )
    ran = subprocess.run(["node", "all.mjs"], cwd=tmp_path, capture_output=True, text=True,
                         encoding="utf-8", timeout=60)  # fmt: skip
    assert ran.returncode == 0, ran.stderr
    series, single, again = json.loads(ran.stdout)
    table = string_table(static)[language]
    assert series == again == table
    variants = {key for key in table if key.endswith("@single")}
    assert {key.removesuffix("@single") for key in variants} <= set(table)
    loudness = {"player.volume", "player.volume.value", "music.defect.too_abrupt"}
    for key in set(table) - variants - loudness:
        bare = re.sub(r"\{\w+\}", "", single[key])
        assert not re.search(r"\b(volume|tome)s?\b", bare, re.I), (key, single[key])
        # a placeholder keeps its name; a variant may leave one out
        if f"{key}@single" not in table:
            assert re.findall(r"\{\w+\}", single[key]) == re.findall(r"\{\w+\}", table[key]), key
    assert all(single[key] == table[key] for key in loudness)


def test_the_french_is_written_with_its_accents_and_spaces(static):
    french = string_table(static)["fr"]
    joined = " ".join(french.values())
    assert "é" in joined and "à" in joined
    for key, text in french.items():
        assert not re.search(r"\S[:;?!]", text.replace("\u00a0:", "").replace("…", "")), key
        assert "'" not in text, key  # the typographic apostrophe
    assert french["view.home"] == "Accueil"


def test_every_string_the_page_uses_exists(static):
    strings = string_table(static)["en"]
    used = set()
    for text in scripts(static).values():
        used.update(re.findall(r"\bt\(\s*\"([a-z_.]+)\"", code_of(text)))
    used.update(re.findall(r'data-i18n(?:-label)?="([a-z_.]+)"', static["index.html"]))
    used.update(f"view.{name}" for name in VIEWS)
    for kind in ("connecting", "connected", "disconnected", "unauthorized"):
        used.add(f"connection.{kind}")
    assert used - set(strings) == set()


def test_no_visible_text_is_written_in_the_page_itself(static):
    page = static["index.html"]
    body = page.split("<body>", 1)[1]
    text = re.sub(r"<[^>]+>", " ", body)
    assert text.split() == []


def test_every_view_registers_itself_and_has_its_address(static):
    for name, module in VIEWS.items():
        assert f'registerView("{name}", render' in static[module], name
        assert f'import "./{module}";' in static["app.js"], module
        assert re.search(rf"\b{name}\b", static["routes.js"]), name
    app = static["app.js"]
    needles = [
        'setAttribute("role", "tab")',
        'setAttribute("role", "tabpanel")',
        '"aria-selected"',
        '"aria-controls"',
        "ArrowRight",
        "ArrowLeft",
        "Home",
        "End",
    ]
    for needle in needles:
        assert needle in app, needle


def test_one_polling_loop_paused_when_hidden_and_backing_off(static):
    poller = static["poller.js"]
    assert poller.count("timers.setTimeout(") == 1  # armed in one place only
    app = static["app.js"]
    for text in scripts(static).values():
        assert "setInterval" not in text
    assert "setTimeout" not in app  # the loop lives in poller.js (run by test_poller.py)
    assert app.count("createPoller(") == 1
    assert "visibilitychange" in app and "poller.pause()" in app and "poller.retry()" in app
    assert re.search(r"POLL_MS = 2000", app)
    assert re.search(r"Math\.min\(delay \* 2, max\)", poller)
    assert "failureKind(error)" in app and '"disconnected"' in static["api.js"]


def test_the_count_on_a_tab_is_read_as_a_sentence(static):
    app = static["app.js"]
    assert "aria-label" not in app.split("function renderBadges", 1)[1].split("\n}\n", 1)[0]
    assert "visually-hidden" in app and "visually-hidden" in static["style.css"]
    # its plural forms: the column's counts, and those of a volume's tabs
    assert 'tn("view.badge", count)' in static["rail.js"]
    assert 'tn("count.to_listen", ' in static["stages.js"]


def test_an_empty_state_can_be_left(static):
    views = static["views.js"]
    assert "export function leaveEmptyState(panel)" in views
    assert "delete panel.dataset.empty" in views


def variables(css, selector):
    body = re.search(r"(?:^|\n)" + re.escape(selector) + r" \{([^}]*)\}", css).group(1)
    return dict(re.findall(r"(--[a-z-]+): ([^;]+);", body))


def test_the_look_follows_the_theme_and_shows_the_focus(static):
    css = static["style.css"]
    light, dark = variables(css, ":root"), variables(css, 'html[data-theme="dark"]')
    assert set(light) == set(dark)  # every colour in both themes
    assert "prefers-color-scheme: dark" in static["theme.js"]
    assert ":focus-visible" in css
    assert "system-ui" in css
    assert "@media (max-width: 999px)" in css  # the column goes behind its button
    # what moves is only for who did not ask for less movement
    everything = re.sub(r"(?s)/\*.*?\*/", "", styles(static))
    motion = r"(?ms)^@media \(prefers-reduced-motion: no-preference\) \{.*?^\}"
    assert "transition:" in "".join(re.findall(motion, everything))
    still = re.sub(motion, "", everything)
    assert "animation" not in still and "transition" not in still


def test_every_colour_is_a_variable_that_exists(static):
    css = styles(static)
    colours = re.sub(r"(?s):root \{.*?\}|html\[data-theme=\"dark\"\] \{.*?\}", "", css, count=2)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b(?=[^{}]*;)|rgba?\(", colours)
    known = {*variables(css, ":root"), "--head", "--folder-head", "--foot", "--at",
             "--len", "--share", "--tone"}  # fmt: skip
    assert set(re.findall(r"var\((--[a-z-]+)", css)) <= known


def luminance(colour):
    text = colour.lstrip("#")
    text = "".join(c * 2 for c in text) if len(text) == 3 else text
    parts = [int(text[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    r, g, b = (p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


@pytest.mark.parametrize("selector", [":root", 'html[data-theme="dark"]'])
def test_small_text_is_readable_on_its_ground(static, selector):
    """AA (4.5 to 1), for the pairs the page writes in small letters (its pills included)."""
    colours = variables(static["style.css"], selector)
    for text, grounds in {"--text": ("--bg", "--panel", "--raised"), "--muted": ("--bg", "--panel"),
                          "--accent": ("--accent-soft", "--bg"), "--on-accent": ("--accent",),
                          "--muted-text": ("--panel", "--raised"),
                          "--run-text": ("--run-soft",),
                          "--bad": ("--panel", "--raised", "--bad-soft"),
                          "--ok-text": ("--bg", "--panel", "--ok-soft"),
                          "--warn-text": ("--bg", "--panel", "--raised",
                                          "--warn-soft")}.items():  # fmt: skip
        for ground in grounds:
            high, low = sorted((luminance(colours[text]), luminance(colours[ground])), reverse=True)
            assert (high + 0.05) / (low + 0.05) >= 4.5, (text, ground)


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv builds the wheel")
def test_the_built_wheel_holds_the_page(tmp_path):
    result = subprocess.run(
        ["uv", "build", "--wheel", "--offline", "--quiet", "--out-dir", str(tmp_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, result.stderr
    (wheel,) = tmp_path.glob("*.whl")
    names = set(zipfile.ZipFile(wheel).namelist())
    for name in EXPECTED:
        assert f"fullcast/ui/static/{name}" in names, name


# -- the views ----------------------------------------------------------


def test_no_tab_runs_its_own_timer(static):
    for name in {*VIEWS.values(), "volume_card.js", "journal.js", "sources.js", "answers.js",
                 "rail.js", "stages.js", "volume_head.js"}:  # fmt: skip
        text = code_of(static[name])
        assert "setTimeout" not in text and "setInterval" not in text, name
    # one timer outside the loop: the end of a region (a take alone), armed from the sound's
    # position and corrected at each timeupdate, never a polling loop (test_playback.py)
    player = code_of(static["player.js"])
    assert player.count("setTimeout") == 2 and "globalThis.setTimeout(run, ms)" in player
    assert "setInterval" not in player
    playback = code_of(static["playback.js"])
    assert playback.count("setTimeout") == 1 and "timers.setTimeout(" in playback
    assert "setInterval" not in playback
    assert "registerSource(" in static["sources.js"] and "registerSource(" in static["guard.js"]


def test_the_tabs_are_imported_by_the_shell_after_the_sources(static):
    app = static["app.js"]
    order = [app.index(f'import "./{name}";')
             for name in ("sources.js", *VIEWS.values())]  # fmt: skip
    assert order[0] == min(order)


def test_every_event_kind_has_a_sentence_in_the_journal(static):
    from fullcast.ui.vocabulary import EVENT_KINDS

    strings = string_table(static)["en"]
    for kind in sorted(EVENT_KINDS) + ["unknown"]:
        assert any(key == f"journal.{kind}" or key.startswith(f"journal.{kind}.")
                   for key in strings), kind  # fmt: skip


def test_each_reason_the_guard_cannot_see_has_a_sentence(static):
    import ast

    from fullcast import gpu_activity

    source = Path(gpu_activity.__file__).read_text(encoding="utf-8")
    reasons = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
            name = getattr(node.func, "attr", getattr(node.func, "id", None))
            if name in ("cannot_see", "ProbeBlind") and isinstance(node.args[0].value, str):
                reasons.add(node.args[0].value)
    assert {"no_counters", "no_probe", "probe_failed"} <= reasons
    for language, strings in string_table(static).items():
        for reason in reasons:
            assert f"guard.blind.{reason}" in strings, (language, reason)


def test_each_refusal_of_the_new_routes_has_a_sentence(static):
    from fullcast.ui import follow

    strings = string_table(static)["en"]
    for code in follow.ERROR_CODES:
        assert f"error.{code}" in strings, code


def test_the_book_of_a_restricted_volume_is_named_as_lot_1_names_it(static, project):
    from fullcast.assembly import m4b
    from fullcast.spoilers import public_path

    for language, strings in string_table(static).items():
        assert "build/m4b/{volume}.m4b" in strings["follow.book.at_restricted"], language
    assert public_path(project, m4b.book_path(project, "vol07")) == "build/m4b/vol07.m4b"


def test_machine_text_is_never_read_as_html(static):
    for name in {*VIEWS.values(), "volume_card.js", "journal.js", "player.js", "rail.js"}:
        assert "textContent" in static[name] or name not in (
            "volume_card.js", "guard.js", "requests.js", "takes.js", "voices.js", "rail.js",
        ), name  # fmt: skip
        assert "innerHTML" not in static[name]


# -- fix round 1: plurals, words for codes ------------------------------------------------

PLURAL_FORMS = ("zero", "one", "two", "few", "many", "other")
# placeholders that hold a count: only in plural forms (a phrase "{count} take" chosen by
# Intl.PluralRules), never in a sentence of its own
COUNTS = ("count", "made", "total", "takes", "errors", "failed", "planned", "attempts", "left",
          "readings", "refused")  # fmt: skip


def test_no_plural_is_written_with_parentheses(static):
    for language, strings in string_table(static).items():
        for key, text in strings.items():
            assert not re.search(r"\((s|e?s|aux|x)\)", text), (language, key, text)


def test_every_count_goes_through_plural_forms(static):
    for language, strings in string_table(static).items():
        bases = set()
        for key, text in strings.items():
            base, _, form = key.rpartition(".")
            if form.endswith("@single") and form.removesuffix("@single") in PLURAL_FORMS:
                continue  # what a work of one book says instead, perhaps nothing
            if form in PLURAL_FORMS:
                bases.add(base)
                assert "{count}" in text, (language, key)
                continue
            for name in COUNTS:
                assert "{" + name + "}" not in text, (language, key, name)
        assert bases, "no plural form at all"
        for base in bases:
            assert f"{base}.one" in strings and f"{base}.other" in strings, (language, base)


def test_every_step_and_refusal_code_of_lot_1_has_words(static):
    from fullcast.produce import STEPS
    from fullcast.quality.verdict import REASONS

    for language, strings in string_table(static).items():
        for step in STEPS:  # in English a step's word may be its code ("check")
            assert strings.get(f"step.{step}", "").strip(), (language, step)
        for code in REASONS:
            assert strings.get(f"refusal.{code}", code) not in ("", code), (language, code)
        assert "step.start" in strings and "voice.narrator" in strings, language
        for reason in ("pause", "stop", "game"):
            assert f"cancel.{reason}" in strings, (language, reason)


def test_the_fixed_sentence_of_a_refused_start_gives_no_advice_on_a_lock_file(static):
    for language, strings in string_table(static).items():
        assert ".lock" not in strings["error.already_running"], language
        assert (
            "console" in strings["error.start_failed"]
            and "build/jobs/" in strings["error.start_failed"]
        ), language


# -- the Requests tab and the player ----------------------------------------------------------


def test_drafts_are_saved_through_one_path_carried_by_the_polling_loop(static):
    requests = code_of(static["requests.js"])
    assert "setTimeout" not in requests and "setInterval" not in requests
    assert requests.count("api.put(") == 1  # save(): the one write path of a draft
    source = requests.split('registerSource("requests"', 1)[1].split("});", 1)[0]
    assert source.index("await flushDrafts()") < source.index('client.get("/api/requests")')
    assert "api.put" in static["api.js"] or "put:" in static["api.js"]


def test_nothing_asks_through_a_browser_dialog(static):
    for name, text in scripts(static).items():
        code = code_of(text)
        assert not re.search(r"(?<![.\w])(confirm|alert|prompt)\(", code), name
        assert "window.confirm" not in code, name


def test_the_player_fetches_no_sound_before_it_is_played(static):
    player = static["player.js"]
    assert 'audio.preload = "none"' in player
    assert 'slider.type = "range"' in player  # a real slider, worked with the keyboard
    assert "audio.controls" not in player  # the page's own controls, the same everywhere


def test_a_voice_request_opens_the_voices_tab_through_the_pages_state(static):
    requests = code_of(static["requests.js"])
    assert 'openView("voices"' in requests
    app = static["app.js"]
    assert "setViewOpener(" in app and "state.focus" in app
    # the shell alone reads and writes the address (and api.js, which takes the key out of it)
    for name, text in scripts(static).items():
        code = code_of(text)
        assert "pushState" not in code, name
        assert "location.hash" not in code or name in ("app.js", "api.js"), name


def test_what_the_ai_wrote_is_never_a_link_nor_html(static):
    for name in ("requests.js", "player.js", "takes.js", "voices.js", "media_voices.js", "bank.js"):
        # but the links of the Takes view to its chapters, addresses the page makes itself
        code = code_of(static[name]).replace('setAttribute("href", hashOf(', "")
        assert "href" not in code and "innerHTML" not in code, name
        assert 'createElement("a")' not in code, name


def test_the_shortcuts_are_listed_on_the_page(static):
    assert "shortcutHelp()" in static["requests.js"]
    strings = string_table(static)["en"]
    for key in ("player.keys.space", "player.keys.arrows", "player.keys.digits",
                "player.keys.typing"):  # fmt: skip
        assert key in strings


# -- the Takes tab ------------------------------------------------------------------------


def test_a_take_is_played_as_a_region_of_the_one_chapter_player(static):
    takes = code_of(static["takes.js"])
    assert takes.count("createPlayer(") == 2  # the chapter's, and one per place to listen to
    assert "page.player.playRegion(take.start, take.end)" in takes
    assert "page.player.playFrom(take.start)" in takes
    # the take playing: found by its start (playback.indexAt), two cells changed, no rebuild
    follow = takes.split("function follow()", 1)[1].split("\n}\n", 1)[0]
    assert "indexAt(" in follow and "replaceChildren" not in follow
    assert "mayFollow(" in follow  # never against the owner scrolling by hand
    assert 'addEventListener("timeupdate", follow)' in takes


def test_the_takes_tab_fetches_a_chapter_once_per_version(static):
    takes = code_of(static["takes.js"])
    assert "chapter.version !== listed.version" in takes


def test_a_retake_is_confirmed_on_the_page_and_says_what_it_costs(static):
    takes = code_of(static["takes.js"])
    assert "api.post(`/api/volumes/${data.volume}/retake`" in takes
    assert 'openView("summary"' in takes
    strings = string_table(static)
    for language in ("en", "fr"):
        for case in ("guarded", "unguarded", "unknown"):
            cost = strings[language][f"takes.retake.cost.{case}"]
            assert "GPU" in cost or "graphique" in cost, language
        # what the guard does, said as it stands (fix round 1): never "pauses for nothing"
        assert "pauses for nothing" not in " ".join(strings["en"].values())
    assert 'api.get("/api/gpu")' in takes  # the guard's state, read when the owner asks
    assert "review/remarks.jsonl" in strings["en"]["takes.remark.hint"]
    assert "fullcast remarks list" in strings["en"]["takes.remark.hint"]


def test_the_follow_up_sends_the_takes_below_the_threshold_to_the_takes_tab(static):
    summary = code_of(static["summary.js"])
    way = summary.split("page.listen.open = ", 1)[1].split(";", 1)[0]
    assert 'openView("takes", { volume: page.shown,' in way and 'list: "to-listen"' in way
    journal = code_of(static["journal_view.js"])
    assert "journalEarlier" in journal and "eventsLog?.earlier" in journal


def test_follow_up_retires_control_messages_when_the_report_catches_up(static):
    update = code_of(static["volume_card.js"]).split("function updateControls(", 1)[1]
    assert 'block.pending === "pause"' in update and 'activity?.state === "paused"' in update
    assert 'block.pending === "stop"' in update and "!data.at_work" in update
    assert 'setText(block.said, "")' in update


def test_the_follow_up_labels_the_last_runs_figures_and_says_the_count_once(static):
    summary = code_of(static["summary.js"])
    assert "card.job?.retake === true" in summary and 't("follow.last_run.retake")' in summary
    strings = string_table(static)["en"]
    for key in ("follow.fact.tries", "follow.fact.working", "follow.fact.waiting"):
        assert strings[key].endswith("last run"), key


def test_a_tabs_source_names_its_tab_and_the_shell_keeps_its_failure_to_it(static):
    """A/I-1: one failing tab source is said in its tab (fetchSources, run under node in
    test_poller.py), not as a lost server; an error answer of the server is not "no answer"."""
    views = {"guard.js": "guard", "requests.js": "requests", "takes.js": "takes",
             "voices.js": "voices", "summary.js": "summary", "music.js": "music",
             "library.js": "library", "media_voices.js": "media",
             "all_voices.js": "cast", "bank.js": "bank"}  # fmt: skip
    for name, view in views.items():
        assert f'{{ view: "{view}"' in static[name], name
    assert "{ view:" not in static["sources.js"]  # the overview, the volumes, the events: shared
    app = static["app.js"]
    assert "fetchSources(listSources(), api, state, shared, state.failures, shownView," in app
    # the kinds of failure are told by api.failureKind (run under node by test_shell.py)
    assert "showConnection(kind," in app and "view-failure" in app


def test_the_requests_and_guard_tabs_take_their_separators_from_the_table(static):
    """E-M8: a separator is a visible string: from the table, in both languages."""
    for name in ("requests.js", "guard.js"):
        code = code_of(static[name])
        assert 'join(", ")' not in code and "\\u2014" not in code and "\u2014" not in code, name
    table = string_table(static)
    for language in ("en", "fr"):
        assert table[language]["separator.list"] and table[language]["separator.dash"]


def test_the_takes_voices_journal_and_follow_up_tabs_write_no_visible_sign_of_their_own(static):
    """E-M8 in the tabs of areas C and D: every separator, bracket and quotation mark the owner
    reads comes from the table, in both languages (format.list, dashed, sentences, items,
    aside, quoted)."""
    signs = ('join(", ")', 'join("; ")', 'join(" ")', "\\u2013", "\\u2014", "\u2013", "\u2014",
             "\\u201c", "\\u201d", "\u201c", "\u201d")  # fmt: skip
    for name in (
        "takes.js",
        "voices.js",
        "journal.js",
        "volume_card.js",
        "home.js",
        "journal_view.js",
        "summary.js",
        "rail.js",
        "stages.js",
        "volume_head.js",
    ):
        code = code_of(static[name])
        for sign in signs:
            assert sign not in code, (name, sign)
        # a bracket or a full stop glued to a value in a template string
        assert not re.search(r"`[^`]*\$\{[^}]+\}\)?\.`|` \(\$\{", code), name
    table = string_table(static)
    for language in ("en", "fr"):
        for key in ("separator.sentence", "separator.items", "format.aside", "format.quoted"):
            assert table[language][key], (language, key)
