// The page's addresses, after the #: which view, of which volume, on which chapter.
//
//   #/                                  home
//   #/requests  #/guard  #/journal      the views of the work
//   #/music                             library: the work's tracks, the transitions to hear
//   #/voices                            cast: every voice of the work, by character
//   #/media-voices                      media: the voices found in media items
//   #/voice-bank                        bank: the voices kept from one work to the next
//   #/volume/<vol>                      summary of a volume, then its other views:
//   #/volume/<vol>/takes[/<chapter>]  /voices[/<voice>]  /music[/<chapter>]
//                                       (a voice by its id: 16 hex digits, never its name)
//
// Pure: app.js reads and writes the address, and says what an unknown one becomes.

const WORK_VIEWS = { home: "", requests: "requests", guard: "guard", journal: "journal",
  library: "music", cast: "voices", bank: "voice-bank", media: "media-voices" };
export const VOLUME_VIEWS = ["summary", "takes", "voices", "music"];
// the views of a folder that holds music only (project.music_only): the first one opens
export const MUSIC_VIEWS = ["library", "requests", "guard", "journal"];
export const HOME = { view: "home", volume: null, chapter: null, voice: null };

const VOLUME_ADDRESS = /^volume\/([A-Za-z0-9_-]+)(?:\/(takes|voices|music)(?:\/([0-9a-f]+))?)?$/;
const CHAPTER = /^[0-9]{1,4}$/;
const PLACES = { takes: CHAPTER, music: CHAPTER, voices: /^[0-9a-f]{16}$/ }; // after the view

// { view, volume, chapter, voice } of an address (location.hash), or null when it names nothing.
export function parseRoute(hash) {
  const path = String(hash).replace(/^#?\/?/, "").replace(/\/$/, "");
  for (const [view, address] of Object.entries(WORK_VIEWS)) {
    if (path === address) return { ...HOME, view };
  }
  const found = VOLUME_ADDRESS.exec(path);
  if (!found) return null;
  const [, volume, view = "summary", place = null] = found;
  if (place !== null && !PLACES[view]?.test(place)) return null;
  return { view, volume, chapter: PLACES[view] === CHAPTER ? place : null,
    voice: view === "voices" ? place : null };
}

export function hashOf({ view, volume = null, chapter = null, voice = null }) {
  if (view in WORK_VIEWS) return `#/${WORK_VIEWS[view]}`;
  const parts = ["#", "volume", volume];
  if (view !== "summary") parts.push(view);
  if (PLACES[view] === CHAPTER && chapter) parts.push(chapter);
  if (view === "voices" && voice) parts.push(voice);
  return parts.join("/");
}
