"""The page's shell under ``node`` (skipped without it), for the corrective round: a tab route
that answers too slowly is that tab's error, not a lost server (AB N-2); a fault of the page's
own code is never said to be the server's silence (AB N-5); a ``project.toml`` that cannot be
read is said (C N-2); the page's title takes its separator from the string table (E-M8)."""

import shutil

import pytest
from page_driver import run_page

STEPS = r"""
const realTimeout = globalThis.setTimeout;
// the request timer fires at once: a route that never answers times out without waiting
globalThis.setTimeout = (fn, ms, ...rest) => realTimeout(fn, ms >= 10000 ? 0 : ms, ...rest);
globalThis.fetch = (url, options) => new Promise((resolve, reject) => {
  const path = new URL(url).pathname;
  if (path === "/api/slow") {
    options.signal.addEventListener("abort", () => reject(new Error("aborted")));
    return;
  }
  reject(new TypeError("network down"));
});
const { api, ApiError, failureKind } = await import("./api.mjs");
const { fetchSources } = await import("./poller.mjs");
const strings = await import("./strings.mjs");
const seen = {};
const caught = async (promise) => { try { await promise; return null; } catch (e) { return e; } };
const slow = await caught(api.get("/api/slow"));
const down = await caught(api.get("/api/down"));
seen.slow = { status: slow.status, code: slow.code, kind: failureKind(slow) };
seen.down = { status: down.status, code: down.code, kind: failureKind(down) };
seen.refused = failureKind(new ApiError(401, "bad_token"));
seen.answered = failureKind(new ApiError(500, "internal"));
seen.fault = failureKind(new TypeError("x is undefined"));
// a tab's source that times out: that tab's failure, the next sources still fetched
const state = {};
const failures = {};
let thrown = null;
try {
  await fetchSources([["voices", async () => { throw slow; }], ["takes", async () => 3]], api,
    state, new Set(["overview"]), failures);
} catch (error) {
  thrown = error.code;
}
seen.tab = { thrown, failures: Object.keys(failures), takes: state.takes };
// a shared source that times out still fails the turn
thrown = null;
try {
  await fetchSources([["overview", async () => { throw slow; }]], api, {}, new Set(["overview"]),
    {});
} catch (error) {
  thrown = error.code;
}
seen.shared = thrown;
seen.notice = strings.projectNotice({ title: "Zq", unreadable: true });
seen.noNotice = strings.projectNotice({ title: "Zq", unreadable: false });
seen.title = strings.pageTitle("Zq Tales");
seen.bare = strings.pageTitle("");
seen.pageFault = strings.t("connection.page_fault", { seconds: 2 });
console.log(JSON.stringify(seen));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the page's shell")
def test_the_shell_says_what_failed_and_where(tmp_path):
    seen = run_page(tmp_path, STEPS, {})
    assert seen["slow"] == {"status": 0, "code": "timeout", "kind": "disconnected"}
    assert seen["down"] == {"status": 0, "code": "unreachable", "kind": "disconnected"}
    assert seen["refused"] == "unauthorized"
    assert seen["answered"] == "failed"
    assert seen["fault"] == "page_fault"
    assert seen["tab"] == {"thrown": None, "failures": ["voices"], "takes": 3}
    assert seen["shared"] == "timeout"
    assert "project.toml" in seen["notice"] and "cannot be read" in seen["notice"]
    assert "Zq" not in seen["notice"]
    assert seen["noNotice"] == ""
    assert seen["title"] == "Zq Tales \u2013 fullcast"
    assert seen["bare"] == "fullcast"
    assert "does not answer" not in seen["pageFault"]
