// The page's addresses, after the #: which view, of which volume, on which chapter.
//
//   #/                                  home
//   #/requests  #/guard  #/journal      the views of the work
//   #/music                             library: the work's tracks, the transitions to hear
//   #/media-voices                      media: the voices found in episodes
//   #/volume/<vol>                      summary of a volume, then its other views:
//   #/volume/<vol>/takes[/<chapter>]  /voices  /music
//
// Pure: app.js reads and writes the address, and says what an unknown one becomes.

const WORK_VIEWS = { home: "", requests: "requests", guard: "guard", journal: "journal",
  library: "music", media: "media-voices" };
export const VOLUME_VIEWS = ["summary", "takes", "voices", "music"];
export const HOME = { view: "home", volume: null, chapter: null };

const VOLUME_ADDRESS = /^volume\/([A-Za-z0-9_-]+)(?:\/(takes|voices|music)(?:\/([0-9]{1,4}))?)?$/;

// { view, volume, chapter } of an address (location.hash), or null when it names nothing.
export function parseRoute(hash) {
  const path = String(hash).replace(/^#?\/?/, "").replace(/\/$/, "");
  for (const [view, address] of Object.entries(WORK_VIEWS)) {
    if (path === address) return { ...HOME, view };
  }
  const found = VOLUME_ADDRESS.exec(path);
  if (!found) return null;
  const [, volume, view = "summary", chapter = null] = found;
  if (chapter !== null && view !== "takes") return null;
  return { view, volume, chapter };
}

export function hashOf({ view, volume = null, chapter = null }) {
  if (view in WORK_VIEWS) return `#/${WORK_VIEWS[view]}`;
  const parts = ["#", "volume", volume];
  if (view !== "summary") parts.push(view);
  if (view === "takes" && chapter) parts.push(chapter);
  return parts.join("/");
}
