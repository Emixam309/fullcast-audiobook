"""Build the documentation site from docs/ and website/ into build/site/public.

    uv run --group docs python tools/build_site.py [--repository URL] [--url URL]

The guides are written once, in docs/ (docs/fr/ in French), and read as they are on the code's
host. The site adds a home page and its looks (website/), the French pages under fr/. A link that
leaves docs/ (the reference of the skills) leads to the file on the code's host: ``--repository``
gives its address, by default the one of the clone's ``origin``. ``--url`` is the address the site
will be served at. No address is written in the repository. A broken link stops the build.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "site"
LANGUAGES = ("en", "fr")
ASSETS = {
    "website/site.css": "site.css",
    "website/wave.svg": "wave.svg",
    "src/fullcast/ui/static/icon.svg": "icon.svg",
}
# the words of website/zensical.toml that a reader sees, in French
FRENCH = {
    "Switch to light": "Passer en clair",
    "Switch to dark": "Passer en sombre",
    "Follow the system": "Suivre le système",
    "Permanent link": "Lien permanent",
}
LINK = re.compile(r"\]\(([^)\s#:]+)(#[^)\s]*)?\)")


def web_address(remote: str) -> str:
    """The page of a repository from its git address (``git@host:owner/name.git`` too)."""
    remote = re.sub(r"^(?:ssh://)?git@([^:/]+)[:/]", r"https://\1/", remote.strip())
    return remote.removesuffix("/").removesuffix(".git")


def origin() -> str:
    found = subprocess.run(
        ["git", "remote", "get-url", "origin"], cwd=ROOT, capture_output=True, text=True
    )
    if found.returncode:
        raise SystemExit("no remote named origin: give the repository's address (--repository)")
    return web_address(found.stdout)


def with_outside_links(text: str, page: Path, repository: str) -> str:
    """The text of ``page`` (a file of docs/) with its links out of its language's pages: to the
    English site from a French page, else to the file on the code's host."""
    docs = ROOT / "docs"
    french = page.is_relative_to(docs / "fr")

    def rewrite(match: re.Match[str]) -> str:
        target, anchor = (page.parent / match[1]).resolve(), match[2] or ""
        if not target.exists():
            raise SystemExit(f"{page.relative_to(ROOT).as_posix()}: broken link {match[1]}")
        if target.is_relative_to(docs / "fr" if french else docs):
            return match[0]
        if target.is_relative_to(docs):  # the French site is in fr/, beside the English pages
            return f"](../{target.relative_to(docs).with_suffix('').as_posix()}/{anchor})"
        return f"]({repository}/blob/main/{target.relative_to(ROOT).as_posix()}{anchor})"

    return LINK.sub(rewrite, text)


def pages(language: str) -> dict[str, Path]:
    """The pages of a language's site, by their place in it (its home page apart)."""
    docs = ROOT / "docs"
    if language == "fr":  # README.md is for the readers of the repository
        return {p.name: p for p in sorted((docs / "fr").glob("*.md")) if p.name != "README.md"}
    found = {p.relative_to(docs).as_posix(): p for p in sorted(docs.rglob("*.md"))}
    return {place: p for place, p in found.items() if not place.startswith("fr/")}


def gather(language: str, repository: str, url: str | None) -> Path:
    """Write the generator's source folder for a language; its configuration file."""
    website, folder = ROOT / "website", OUT / language
    docs = folder / "docs"
    for place, page in pages(language).items():
        (docs / place).parent.mkdir(parents=True, exist_ok=True)
        text = with_outside_links(page.read_text(encoding="utf-8"), page, repository)
        (docs / place).write_text(text, encoding="utf-8")
    shutil.copyfile(website / language / "index.md", docs / "index.md")
    guides = ROOT / "docs" if language == "en" else ROOT / "docs" / language
    shutil.copytree(guides / "images", docs / "images")
    shutil.copytree(website / "overrides", folder / "overrides")
    (docs / "assets").mkdir()
    for source, name in ASSETS.items():
        shutil.copyfile(ROOT / source, docs / "assets" / name)
    shutil.copyfile(website / language / "preview.png", docs / "assets" / "preview.png")
    under = "" if language == "en" else f"{language}/"
    name = repository.rsplit("/", 1)[-1]
    added = {"repo_url": repository, "repo_name": name, "site_dir": "public"}
    if url:
        added["site_url"] = f"{url.removesuffix('/')}/{under}"
    lines = "".join(f"{key} = {json.dumps(value)}\n" for key, value in added.items())
    lines += (website / language / "site.toml").read_text(encoding="utf-8")
    config = (website / "zensical.toml").read_text(encoding="utf-8")
    config = config.replace("[project]\n", "[project]\n" + lines, 1)
    theme = f'[project.theme]\nlanguage = "{language}"\n'
    if "//github.com/" in repository:
        theme += 'icon.repo = "fontawesome/brands/github"\n'
    config = config.replace("[project.theme]\n", theme, 1)
    for english, french in FRENCH.items() if language == "fr" else ():
        config = config.replace(f'"{english}"', f'"{french}"')
    (folder / "zensical.toml").write_text(config, encoding="utf-8")
    return folder / "zensical.toml"


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the documentation site.")
    parser.add_argument("--repository", help="the repository's web address (default: origin)")
    parser.add_argument("--url", help="the address the site will be served at")
    args = parser.parse_args()
    repository = (args.repository or origin()).removesuffix("/")
    shutil.rmtree(OUT, ignore_errors=True)
    for language in LANGUAGES:  # English at the root, French in a folder of its site
        config = gather(language, repository, args.url)
        command = [sys.executable, "-m", "zensical", "build", "--clean", "--strict"]
        done = subprocess.run([*command, "--config-file", config.name], cwd=config.parent)
        if done.returncode:
            return done.returncode
        shutil.copytree(
            config.parent / "public", OUT / "public" / ("" if language == "en" else language)
        )
    print(f"site: {OUT / 'public'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
