"""tools/build_site.py: what it hands to the site generator, which itself runs in the CI."""

import importlib.util
import shutil
import tomllib
from fnmatch import fnmatch
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://example.org/owner/name"


@pytest.fixture
def site(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("build_site", ROOT / "tools" / "build_site.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "OUT", tmp_path / "site")
    return module


def pages_of(nav) -> list[str]:
    found = []
    for entry in nav:
        for value in entry.values():
            found += pages_of(value) if isinstance(value, list) else [value]
    return found


def project(site, language, url=None) -> dict:
    path = site.gather(language, REPOSITORY, url)
    return tomllib.loads(path.read_text(encoding="utf-8"))["project"]


@pytest.mark.parametrize("language", ["en", "fr"])
def test_the_menu_holds_every_page_once(site, language):
    config = project(site, language)
    assert config["theme"]["language"] == language
    pages = ["index.md", *site.pages(language)]
    assert sorted(pages_of(config["nav"])) == sorted(pages)
    assert "voices.md" in pages and "README.md" not in pages
    for name in ("site.css", "wave.svg", "icon.svg", "preview.png"):
        assert (site.OUT / language / "docs" / "assets" / name).is_file(), name


def test_the_addresses_come_from_the_options(site):
    config = project(site, "en")
    assert config["repo_url"] == REPOSITORY and "site_url" not in config
    shutil.rmtree(site.OUT)
    assert (
        project(site, "en", "https://docs.example.org")["site_url"] == "https://docs.example.org/"
    )
    assert project(site, "fr", "https://docs.example.org")["site_url"].endswith(".org/fr/")
    assert config["repo_name"] == "name" and "icon" not in config["theme"]
    shutil.rmtree(site.OUT)
    site.gather("en", "https://github.com/owner/name", None)
    assert "brands/github" in (site.OUT / "en" / "zensical.toml").read_text(encoding="utf-8")
    # none is written in the repository
    kept = [p for p in (ROOT / "website").rglob("*") if p.is_file()]
    kept = [p for p in kept if p.suffix not in (".svg", ".png")]
    assert not [p.name for p in kept if "://" in p.read_text(encoding="utf-8")]


def test_each_site_leads_to_the_other_and_speaks_its_own_language(site):
    english, french = project(site, "en"), project(site, "fr")
    links = [{a["lang"]: a["link"] for a in p["extra"]["alternate"]} for p in (english, french)]
    assert links == [{"en": "", "fr": "fr/"}, {"en": "../", "fr": ""}]  # the French one is in fr/
    shared = (ROOT / "website" / "zensical.toml").read_text(encoding="utf-8")
    text = (site.OUT / "fr" / "zensical.toml").read_text(encoding="utf-8")
    for word, translated in site.FRENCH.items():
        assert f'"{word}"' in shared and f'"{word}"' not in text and f'"{translated}"' in text


def test_the_site_is_published_only_when_a_file_it_is_made_of_changes(site):
    path = ".github/workflows/site.yml"
    data = yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))
    push = data[True]["push"]  # yaml reads the key "on" as true
    assert push["branches"] == ["main"]
    kept = [p for p in push["paths"] if not p.startswith("!")]
    for made_of in ("docs/voices.md", "docs/fr/images/home.webp", "tools/build_site.py", path):
        assert any(fnmatch(made_of, pattern) for pattern in kept), made_of
    for asset in site.ASSETS:
        assert any(fnmatch(asset, pattern) for pattern in kept), asset
    for pattern in push["paths"]:
        assert (ROOT / pattern.lstrip("!").removesuffix("/**")).exists(), pattern
    assert not any(fnmatch("src/fullcast/cli.py", pattern) for pattern in kept)


def test_a_link_out_of_the_guides_leads_to_the_host_of_the_code(site):
    page = ROOT / "docs" / "voices.md"
    text = "[a](../skills/reference/casting.md) [b](music.md#good-to-know) [c](https://example.org)"
    assert site.with_outside_links(text, page, REPOSITORY) == (
        f"[a]({REPOSITORY}/blob/main/skills/reference/casting.md) "
        "[b](music.md#good-to-know) [c](https://example.org)"
    )
    with pytest.raises(SystemExit, match="broken link"):
        site.with_outside_links("[a](../skills/reference/none.md)", page, REPOSITORY)


def test_a_french_page_leads_to_the_english_site_for_what_is_not_translated(site):
    page = ROOT / "docs" / "fr" / "install.md"
    text = "[a](../developing/engine.md#5-the-models) [b](voices.md)"
    assert site.with_outside_links(text, page, REPOSITORY) == (
        "[a](../developing/engine/#5-the-models) [b](voices.md)"
    )


@pytest.mark.parametrize(
    "remote",
    [
        "https://example.org/owner/name.git",
        "git@example.org:owner/name.git",
        "ssh://git@example.org/owner/name.git",
    ],
)
def test_the_page_of_a_repository_from_its_git_address(site, remote):
    assert site.web_address(remote) == REPOSITORY
