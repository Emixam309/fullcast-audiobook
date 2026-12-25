"""Run one tab of the page under plain ``node``: the stand-in for the document, ``fetch`` and
``navigator`` of the Takes tab's test (``test_takes_tab.DRIVER``, up to its answers), then the
test's own steps. The page's modules are copied as ``.mjs``; ``answers`` (path -> JSON) is what
``fetch`` gives; ``posts`` (path -> [status, JSON]) what a POST to that path gets."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from test_takes_tab import DRIVER

from fullcast.ui.server import static_files

STUB = DRIVER.split("const answers = ", 1)[0]
# what the Follow-up tab also asks of an element
MORE = r"""
Object.defineProperties(El.prototype, {
  firstChild: { get() { return this.childNodes[0] ?? null; } },
  nextSibling: { get() {
    const s = this.parentElement?.childNodes ?? [];
    return s[s.indexOf(this) + 1] ?? null; } },
  firstElementChild: { get() { return this.children[0] ?? null; } },
  childElementCount: { get() { return this.children.length; } },
  scrollHeight: { get() { return 0; }, configurable: true },
});
El.prototype.insertBefore = function (node, before) {
  this._adopt(node);
  const at = before ? this.childNodes.indexOf(before) : -1;
  if (at < 0) this.childNodes.push(node); else this.childNodes.splice(at, 0, node);
  return node;
};
El.prototype.querySelector = function (selector) {
  return this.all().find((n) => n.classList.contains(selector.slice(1))) ?? null;
};
El.prototype.after = function (node) {
  this.parentElement.insertBefore(node, this.nextSibling);
};
"""
FETCH = r"""
const answers = JSON.parse(readFileSync("answers.json", "utf-8"));
const posts = JSON.parse(readFileSync("posts.json", "utf-8"));
const calls = [];
globalThis.fetch = async (url, options) => {
  const path = new URL(url).pathname;
  const body = options.body ? JSON.parse(options.body) : null;
  calls.push({ method: options.method, path, body });
  if (options.method === "POST") {
    const [status, data] = posts[path] ?? [404, { error: "not_found" }];
    return { ok: status < 400, status, json: async () => structuredClone(data) };
  }
  const data = answers[path];
  return { ok: data !== undefined, status: data === undefined ? 404 : 200,
    json: async () => structuredClone(data ?? { error: "not_found" }) };
};
async function settle() {
  for (let i = 0; i < 20; i += 1) await new Promise((r) => setTimeout(r, 0));
}
const all = (root) => root.all();
const byClass = (root, name) => root.all().filter((n) => n.classList.contains(name));
"""


def run_page(tmp_path: Path, steps: str, answers: dict[str, Any],
             posts: dict[str, Any] | None = None) -> Any:  # fmt: skip
    """Run ``steps`` (JavaScript that ends by printing one JSON line) and return that JSON."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "answers.json").write_text(json.dumps(answers), encoding="utf-8")
    (tmp_path / "posts.json").write_text(json.dumps(posts or {}), encoding="utf-8")
    for name, data in static_files().items():
        if name.endswith(".js"):
            text = re.sub(
                r'(from|import) "\./([a-z_-]+)\.js"', r'\1 "./\2.mjs"', data.decode("utf-8")
            )
            (tmp_path / f"{name[:-3]}.mjs").write_text(text, encoding="utf-8")
    (tmp_path / "driver.mjs").write_text(STUB + MORE + FETCH + steps, encoding="utf-8")
    result = subprocess.run(["node", "driver.mjs"], cwd=tmp_path, capture_output=True,
                            text=True, encoding="utf-8", timeout=60)  # fmt: skip
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])
