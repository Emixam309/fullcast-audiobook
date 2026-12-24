"""The page's session key (``api.js``) run under plain ``node`` (skipped without it): a key in
the address's fragment wins over the one kept, at load and when only the fragment changes
(the address of a new server run opened in a tab that still shows the page of an earlier
one), and leaves the address bar at once. A refusal keeps the server's message.

The browser's globals are stubbed; ``api.js`` is copied as an ``.mjs`` module.
"""

import json
import shutil
import subprocess

import pytest

from fullcast.ui.server import static_files

DRIVER = r"""
const stored = new Map();
const listeners = {};
const sent = [];
globalThis.location = { hash: "#token=old-key", pathname: "/", search: "",
  origin: "http://127.0.0.1:1" };
globalThis.history = { replaceState: (a, b, url) => {
  location.hash = url.includes("#") ? url.slice(url.indexOf("#")) : ""; } };
globalThis.sessionStorage = {
  getItem: (k) => (stored.has(k) ? stored.get(k) : null),
  setItem: (k, v) => stored.set(k, v),
};
globalThis.addEventListener = (name, fn) => { listeners[name] = fn; };
let reply = { status: 200, body: { ok: true } };
globalThis.fetch = async (url, options) => {
  sent.push(options.headers["X-Fullcast-Token"]);
  return { ok: reply.status < 400, status: reply.status, json: async () => reply.body };
};
const { initToken, watchToken, api, ApiError } = await import("./api.mjs");
const seen = {};
seen.first = initToken();
seen.hashAfterLoad = location.hash;
let changed = 0;
watchToken((kept) => { changed += 1; seen.kept = kept; });
await api.get("/api/overview");
location.hash = "#token=new-key";
listeners.hashchange();
seen.changed = changed;
seen.hashAfterChange = location.hash;
seen.stored = stored.get("fullcast.token");
await api.get("/api/overview");
location.hash = "#/guard";
listeners.hashchange();
seen.changedByOther = changed;
location.hash = "#/volume/vol01/music&token=newer-key"; // a view and a key: the view stays
listeners.hashchange();
seen.route = [location.hash, stored.get("fullcast.token"), changed];
seen.sent = sent.slice();
reply = { status: 409, body: { error: "already_running", message: "a lock file says so" } };
try { await api.post("/api/volumes/vol01/produce", {}); } catch (error) {
  seen.error = { isApiError: error instanceof ApiError, status: error.status, code: error.code,
    message: error.serverMessage };
}
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's key handling")
def test_a_new_key_in_the_address_wins_even_without_a_reload(tmp_path):
    (tmp_path / "api.mjs").write_bytes(static_files()["api.js"])
    (tmp_path / "driver.mjs").write_text(DRIVER, encoding="utf-8")
    result = subprocess.run(
        ["node", "driver.mjs"], cwd=tmp_path, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    seen = json.loads(result.stdout)
    assert seen["first"] is True and seen["hashAfterLoad"] == ""
    assert seen["changed"] == 1 and seen["hashAfterChange"] == ""
    assert seen["stored"] == "new-key"
    assert seen["kept"] is True  # the tab kept it: the page may be loaded again
    assert seen["sent"] == ["old-key", "new-key"]
    assert seen["route"] == ["#/volume/vol01/music", "newer-key", 2]
    assert seen["changedByOther"] == 1  # a fragment without a key changes nothing
    assert seen["error"] == {"isApiError": True, "status": 409, "code": "already_running",
                             "message": "a lock file says so"}  # fmt: skip
