// Calls to the page's server. The session key comes in the fragment of the address that
// fullcast ui opened (#token=...), is kept in sessionStorage for this tab only (never in a
// cookie) and is sent in a header on every call. Sounds are played from the addresses the
// server gives (they carry their own media key): the page never builds one.

const STORAGE_KEY = "fullcast.token";
const TOKEN_HEADER = "X-Fullcast-Token";
const TIMEOUT_MS = 10000;

let token = null;

export class ApiError extends Error {
  // status 0: the server did not answer; serverMessage: a message the server gave as well
  // (shown as text), or null; data: the whole answer (fixed words a sentence may name)
  constructor(status, code, serverMessage = null, data = null) {
    super(code);
    this.status = status;
    this.code = code;
    this.serverMessage = serverMessage;
    this.data = data;
  }
}

// The key in the fragment of the address (#token=..., or after a view's address:
// #/volume/vol01&token=...), if any: kept for this tab, replacing any key kept before, and
// removed from the address bar at once; the view's address stays.
function takeFromFragment() {
  const found = /(?:^|[#&])token=([A-Za-z0-9_-]+)/.exec(location.hash);
  if (!found) return false;
  token = found[1];
  try {
    sessionStorage.setItem(STORAGE_KEY, token);
  } catch {
    // storage refused: the key stays in memory for this page
  }
  const view = location.hash.slice(1).split("&").filter((part) => !part.startsWith("token="))
    .join("&");
  history.replaceState(null, "", location.pathname + location.search + (view ? `#${view}` : ""));
  return true;
}

export function initToken() {
  if (!takeFromFragment()) {
    try {
      token = sessionStorage.getItem(STORAGE_KEY);
    } catch {
      token = null;
    }
  }
  return token !== null;
}

// Opening the address of a new server run in a tab that shows the page already changes only
// the fragment: the browser does not load the page again. The new key then wins, and
// `changed` runs, told whether the tab kept the key (a page loaded again finds it there).
export function watchToken(changed) {
  addEventListener("hashchange", () => {
    if (!takeFromFragment()) return;
    let kept = false;
    try {
      kept = sessionStorage.getItem(STORAGE_KEY) === token;
    } catch {
      // storage refused: the key is in memory only
    }
    changed(kept);
  });
}

async function call(method, path, { params, body } = {}) {
  const url = new URL(path, location.origin);
  for (const [name, value] of Object.entries(params ?? {})) {
    if (value !== undefined && value !== null) url.searchParams.set(name, String(value));
  }
  const headers = { [TOKEN_HEADER]: token ?? "" };
  const options = { method, headers, cache: "no-store", credentials: "same-origin" };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  options.signal = controller.signal;
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    // no answer within the time: "timeout" (one slow route), else none at all
    throw new ApiError(0, controller.signal.aborted ? "timeout" : "unreachable");
  } finally {
    clearTimeout(timer);
  }
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok) {
    const message = typeof data?.message === "string" ? data.message : null;
    throw new ApiError(response.status, data?.error ?? "error", message, data);
  }
  return data;
}

// What a failed turn says in the header: a refused key, an error answer of the server, no
// answer at all (or none in time), or a fault of the page's own code (the server answered).
export function failureKind(error) {
  if (!(error instanceof ApiError)) return "page_fault";
  if (error.status === 401) return "unauthorized";
  return error.status > 0 ? "failed" : "disconnected";
}

export const api = {
  get: (path, params) => call("GET", path, { params }),
  post: (path, body = {}) => call("POST", path, { body }),
  put: (path, body = {}) => call("PUT", path, { body }),
};
