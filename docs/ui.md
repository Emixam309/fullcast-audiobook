# The local page

`fullcast ui` starts a small web server on your own computer and opens a page in your browser
where you follow a production, act on it, answer what the AI asks you to hear or decide, and
listen to takes and voices. It needs nothing more than the tool: the server is written with
Python's standard library, and the page is plain HTML, CSS and JavaScript that come with the
tool. The page loads nothing from the internet.

This page describes how to start it and how it is protected. The tabs are described as they
are added.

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
