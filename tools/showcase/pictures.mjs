// The pictures of the local page in the documentation, taken on the showcase work.
//
//   node pictures.mjs <address of the page> <language> <folder>      (make.py --pictures runs it)
//
// Needs node 22 and Edge or Chrome (BROWSER: its path), which runs hidden, with a profile of its
// own. Each picture is a view of the page, after a few clicks, cut to what the guide speaks of.
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync,
  writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [address, language, out] = process.argv.slice(2);
const BROWSERS = [process.env.BROWSER, "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "/usr/bin/google-chrome",
  "/usr/bin/chromium"];
const REMARK = { en: "The last word is cut.", fr: "Le dernier mot est coupé." }[language];

// name, address, size of the window, what is done in the page first ("cut": the element the
// picture is cut to; none: the whole window)
const TAKE = `
    [...$("#panel-takes").querySelectorAll("button")].find((b) => /^9/.test(b.textContent.trim()))
      .click();
    await wait(600);
    const text = $("#panel-takes textarea");
    text.value = REMARK;`;
const MAREN = `
    [...$("#panel-voices").querySelectorAll("*")].find((e) => e.childElementCount === 0
      && e.textContent.trim() === "Maren").click();
    await wait(600);`;
const PICTURES = [
  ["home", "#/", [1180, 640], ""],
  ["voices", "#/volume/vol02/voices", [1280, 600], MAREN],
  ["characters", "#/voices", [1180, 700], `
    [...document.querySelectorAll("[aria-expanded=false], summary")]
      .find((one) => /^Ilse/.test(one.textContent.trim())).click();`],
  ["request", "#/requests", [1180, 900], `
    cut = $("#panel-requests .folder, #panel-requests article, #panel-requests details");`],
  ["takes", "#/volume/vol01/takes/01", [1180, 760], ""],
  ["remark", "#/volume/vol01/takes/01", [1180, 1700], `${TAKE}
    cut = text;
    while (!/^(Take|Prise) 9/.test(cut.textContent.trim())) cut = cut.parentElement;`],
  ["music", "#/volume/vol01/music/01", [1180, 570], ""],
  ["loop", "#/music", [1180, 500], `
    $("#panel-library [aria-expanded=false], #panel-library summary").click();`],
];

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
let browser = null;

async function openBrowser(profile) {
  const program = BROWSERS.find((path) => path && existsSync(path));
  browser = spawn(program, ["--headless=new", "--remote-debugging-port=0", "--hide-scrollbars",
    `--user-data-dir=${profile}`, `--lang=${language}`, "--no-first-run",
    "--mute-audio", "--autoplay-policy=no-user-gesture-required", "about:blank"],
  { stdio: "ignore" });
  let tab;
  for (let i = 0; i < 80 && !tab; i += 1) {
    await sleep(150);
    const said = join(profile, "DevToolsActivePort"); // the port the browser chose
    if (!existsSync(said)) continue;
    const port = readFileSync(said, "utf-8").split("\n")[0];
    const tabs = await fetch(`http://127.0.0.1:${port}/json`).then((r) => r.json(), () => []);
    tab = tabs.find((one) => one.type === "page");
  }
  if (!tab) throw new Error("the browser did not start");
  const socket = new WebSocket(tab.webSocketDebuggerUrl);
  await new Promise((done) => { socket.onopen = done; });
  const waiting = new Map();
  socket.onmessage = ({ data }) => {
    const answer = JSON.parse(data);
    waiting.get(answer.id)?.(answer);
  };
  let last = 0;
  return (method, params = {}) => new Promise((done, fail) => {
    last += 1;
    waiting.set(last, ({ result, error }) => (error ? fail(new Error(error.message)) : done(result)));
    socket.send(JSON.stringify({ id: last, method, params }));
  });
}

async function main() {
  const profile = mkdtempSync(join(tmpdir(), "pictures-"));
  const send = await openBrowser(profile);
  const size = ([width, height]) => send("Emulation.setDeviceMetricsOverride",
    { width, height, deviceScaleFactor: 1.5, mobile: false });
  await size([1180, 800]);
  await send("Emulation.setLocaleOverride", { locale: language });
  await send("Emulation.setUserAgentOverride", { userAgent: "pictures", acceptLanguage: language });
  await send("Emulation.setEmulatedMedia",
    { features: [{ name: "prefers-color-scheme", value: "light" }] });
  mkdirSync(out, { recursive: true });
  await send("Page.navigate", { url: address });
  await sleep(2500);
  for (const [name, view, window, steps] of PICTURES) {
    await size(window);
    const script = `(async () => {
      const $ = (selector) => document.querySelector(selector);
      const wait = (ms) => new Promise((done) => setTimeout(done, ms));
      let cut = null;
      const REMARK = ${JSON.stringify(REMARK)};
      location.hash = ${JSON.stringify(view)};
      await wait(1300);
      ${steps}
      await wait(500);
      document.activeElement?.blur();
      if (!cut) return null;
      const { x, y, width, height } = cut.getBoundingClientRect();
      return { x: x + scrollX - 12, y: y + scrollY - 12, width: width + 24, height: height + 24 };
    })()`;
    const { result, exceptionDetails } = await send("Runtime.evaluate",
      { expression: script, awaitPromise: true, returnByValue: true });
    if (exceptionDetails) throw new Error(`${name}: ${exceptionDetails.exception.description}`);
    const clip = result.value ? { clip: { ...result.value, scale: 1 } } : {};
    const { data } = await send("Page.captureScreenshot", { format: "webp", quality: 88, ...clip });
    writeFileSync(join(out, `${name}.webp`), Buffer.from(data, "base64"));
    console.log(`${out}/${name}.webp`);
  }
  const closed = new Promise((done) => { browser.on("exit", done); });
  send("Browser.close").catch(() => {});
  await Promise.race([closed, sleep(4000)]);
  try {
    rmSync(profile, { recursive: true, force: true, maxRetries: 3, retryDelay: 200 });
  } catch { /* the browser still holds a file: the system's own cleaning takes it */ }
}

let code = 0;
await main().catch((error) => { console.error(String(error)); code = 1; });
browser?.kill();
process.exit(code);
