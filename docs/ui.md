# The local page

`fullcast ui` starts a small web server on your own computer and opens a page in your browser
where you follow a production, act on it, answer what the AI asks you to hear or decide, and
listen to takes and voices. It needs nothing more than the tool: the server is written with
Python's standard library, and the page is plain HTML, CSS and JavaScript that come with the
tool. The page loads nothing from the internet.

This page describes how to start it, how it is protected, and its tabs as they are added.

## Starting it

From the folder of a work (or with `--project`):

```
fullcast ui
```

The command prints the address of the page, such as `http://127.0.0.1:53817/#token=...`, and
opens it in your browser. `fullcast ui --no-open` prints the address without opening a
browser; `fullcast ui --port 8765` uses that port instead of a free one (a port already taken
is refused with a message that says so). Press Ctrl+C to stop the page: the productions
started from it keep running.

The page has five tabs: Follow-up, Requests, Takes, Voices and Guard. It asks the server for
news every two seconds while it is shown, pauses while it is hidden, and says when the server
no longer answers. Its strings are in English and in French, chosen from your browser's
language; light or dark follows your system's setting.

## Follow-up

The page opens on this tab. Each volume at work, or with news in the last three days, has a
block: its state as the production reports it (at work, waiting for the GPU, paused, paused
by the guard, stopped, finished), the step it is on, the takes made out of those to make in
this generation and in the volume's whole plan, the tries per take, its working and waiting
time, an estimate of the time left at the pace of the generation so far (once ten takes are
made), and the takes kept below the threshold: their number, and for a volume you have read
their chapter, line and voice. A finished volume shows its steps with their times and where
its book is.

Each block offers only the actions that apply to the state the production reports:

- **At work:** Pause and Stop; **paused:** Resume and Stop. They write the work's control file,
  read by the production between steps, chapters and takes (see [produce](produce.md)). The
  block shows what the production then reports, not the button pressed: a pause shows once
  the production has paused.
- **Stopped before the end:** Continue the production, which picks up where it stopped (the
  steps done and the takes made are kept). **Finished:** Run the production again, which redoes
  only the steps whose inputs changed since. **Never run:** Start the production. Each runs
  `fullcast produce <vol>`, the whole chain, as you would type it, on its own and without a
  window: closing the page or stopping `fullcast ui` does not stop it. Its output goes to
  `build/jobs/` ([formats](formats.md), section 16). A second start while a production of the
  volume runs is refused, with the volume lock's message when that lock is what refuses it. A
  pause or a stop left in the control file by a run that ended is cleared first.
- While a generation runs, its progress; once finished, the volume's totals and where its book
  is. The takes kept below the threshold are folded under a line that says how many.
- Another volume of the work can be started from the section under the blocks.
- **The journal** tells the course of each production (steps, the GPU taken and released,
  pauses and why, errors, the end), the tries of the takes folded into one line per stretch
  ("96 takes kept; 142 tries refused: end cut off 61, ..."); a box shows every line. Newest
  last; it keeps your place unless you are at its bottom.

For a volume past `read_up_to`, the block holds numbers and fixed words only; you may still
start, pause and stop it.

## Requests

What the AI asks you to hear or decide (`fullcast request new`, see [formats](formats.md),
section 13). The tab's count is the number of requests waiting for your answer. Open requests
come first, oldest first, each with what the AI asks in its own words:

- **Listening:** each item's sounds are players under neutral names (A, B, C...), the choice the
  item allows (one, several, or none: defects and a remark only), the defects you heard in each
  sound, a remark. In a **blind** listening the names say nothing: the order is drawn when the
  request is made and is the same on every page; what each sound was shows beside your answer
  once you submit.
- **Choice:** the facts the AI gives as a small table, the options side by side, "other" with
  your own text, a remark.
- **Voice:** a button opens the voice in the Voices tab, where you approve or refuse it.
- A kind this version cannot show (music transitions) says so.

Any item can be skipped. Your answers are saved as a draft as you give them (a choice at once,
a text when you leave the field or within a few seconds): a reload, or another page on the same
request, finds them. **Submit** asks you to confirm on the page, then the request is read-only
and moves to the folded list of answered and closed requests below.

The players fetch a sound only when you play it, and play one sound at a time on the whole
page. Shortcuts, listed on the tab, act only when you are not typing in a field: space plays or
pauses the last sound, the left and right arrows move 5 seconds back or forward, 1 to 9 play
variant 1 to 9 of the item you are in.

A request about a volume past `read_up_to` is only counted, unless the AI marked it
`anonymous`; so is a request of no volume while `read_up_to` is set.

## Guard

The machine's GPU guard (see [produce](produce.md)): its switch for every work of this user
(on, off, or never set, in which case a work whose `project.toml` has `[gpu] pause_for_games =
true` is still guarded), what it sees now (which programs use the GPU and how much, our
engine apart), the thresholds in force, the GPU lock and the jobs waiting for it, and the
history of the guard's pauses. While a production of the work runs, the page shows what that
production's own guard read; otherwise, and only while this tab is shown, the server reads the
GPU itself, once per interval at most, and not while another job holds the GPU lock. When the
guard cannot see the GPU, the tab says why.

## Security

The page can stop a production and write decisions: it must obey you alone, even on your own
computer.

- The server listens on `127.0.0.1` only: no other machine can reach it.
- Each run draws a new random key. It travels in the fragment of the address (the part after
  `#`), which a browser never sends over the network; the page keeps it for its tab only
  (never in a cookie) and sends it with every call. Another web page open in the same browser
  does not know it. Keep the printed address to yourself while the server runs.
- To open the page, the address with its key is handed to your browser: other programs run
  by the same user can see it there, and the browser's history keeps it. The key dies when
  the server stops: an address kept from an earlier run opens nothing.
- Every request must name the server itself (`127.0.0.1:<port>` or `localhost:<port>`), and a
  request sent by a page of another site is refused.
- The server plays only the sound files it listed itself, under random names that say nothing
  of the file. An address of a sound carries its own key, derived from the session's key but
  good for listening only.
- For a volume past `read_up_to` in `project.toml`, the page shows counts and fixed words
  (states, step names, refusal codes), never text or a name, and plays no sound (the same
  rule as `fullcast status`).
