# Setup: the `fullcast` command and the engine

The plugin's skills and agents run the command `fullcast` by name. This page is the one place
that says how a session makes sure it works. A skill sends you here with the **plugin folder**
(the folder that holds `skills/` and `docs/`); below it is written `<plugin folder>`. Do these
checks once per session, before the first `fullcast` command. Write paths with forward
slashes, in quotes when they hold spaces. To run a program by a quoted path, Bash (Git Bash on
Windows) takes `"<path>/fullcast" --version`; PowerShell needs the call operator:
`& "<path>/fullcast" --version`.

Installing a program, an engine or an image changes the owner's machine: ask the owner first,
say what it does, and wait for a yes. Never do it silently, and never work around a refusal.

What the machine needs (GPU, system, disk, git, uv), the models and what was never tried
are on the [install page](../../docs/install.md) and, in detail, on the
[engine page](../../docs/developing/engine.md), for the owner: point them there when something
is missing, and do not repeat it here.

## 1. The `fullcast` command

```
fullcast --version
```

Compare the number with `"version"` in `<plugin folder>/.claude-plugin/plugin.json`.

| What you see | What to do |
|---|---|
| the same version | nothing |
| command not found | ask the owner, then install it (below) |
| another version (the plugin was updated) | tell the owner, then install it again (below) |

Install, from the plugin folder (needs `uv`, the Python package manager from Astral; without
it, ask the owner to install uv first):

```
uv tool install --reinstall "<plugin folder>"
```

This installs the `fullcast` command for the owner's account, with light dependencies only
(the voice engine is installed apart: section 2). `--reinstall` replaces an earlier copy.
While the plugin version ends in `.dev0`, a changed plugin keeps the same number: after the
owner updates the plugin, install again even if the numbers match.

If `fullcast --version` still says "not found" after the install, the folder of installed
tools is not on the PATH of this shell (usual on Windows). `uv tool dir --bin` prints that
folder. Tell the owner: `uv tool update-shell` adds it for good (their choice: it changes
their PATH), then a new session finds `fullcast`. Until then, call it by its full path (in
Bash `"<that folder>/fullcast" --version`, in PowerShell `& "<that folder>/fullcast" --version`)
and give that full path to every agent you launch.

## 2. The GPU and the engine

Only the commands that make sound need these: `fullcast cast add`, `fullcast audition`,
`fullcast generate`, `fullcast produce` (its m4b step too). Text work,
annotation and checks do not: if the engine is missing, say so and go on with the text.

First, `nvidia-smi`: an NVIDIA GPU must be listed. `fullcast` waits on its own for other GPU
jobs (one GPU job at a time on the machine): never run two `fullcast` commands that make sound
at once.

**On Windows**, unless the work's `project.toml` has `runtime = "docker"` under `[gpu]`:
`fullcast engine status`. When it says the engine is installed and ffmpeg found, nothing else is
needed, Docker included. Otherwise follow the line it prints, with the owner's yes: `fullcast
engine install --folder <folder>` downloads about 4 GB and takes about 8 GB of disk, plus the
models; ask the owner which folder. An owner who already has the engine image can go on with it:
`fullcast` uses Docker, and says so, until the Windows engine is installed.

**Elsewhere, or with Docker by choice:**

1. `docker version`: the server part must answer. If not, ask the owner to start Docker
   (Docker Desktop on Windows). Do not start or configure it yourself.
2. The engine image: its name is `image` under `[gpu]` in the work's `project.toml`, by
   default `fullcast-engine:dev`. Check it with `docker image inspect fullcast-engine:dev`
   (or the name set there). If it is missing, explain to the owner that it is built once from
   the plugin, takes a long time and about 30 GB of disk, and needs their yes:

   ```
   docker build -t fullcast-engine:dev "<plugin folder>/docker"
   ```

   Models are downloaded on first use into a Docker volume (or `[gpu] model_cache`), not into
   the image: the first command that makes sound waits for them. On Linux, see the
   [engine page](../../docs/developing/engine.md), section 5, before the first run.

`fullcast` starts and stops its own engine processes and containers. Never stop a
`fullcast-engine.exe` process yourself. Never run `docker exec` or `docker run` for
it, and never stop, remove or change a container it did not start.

## 3. Where the work lives

Use a positional folder for `fullcast new`. Commands on an existing work take
`--project <folder>`, or find the work by
searching upwards from the current folder. Pass `--project` when in doubt, and give the work
folder to every agent you launch.

## 4. Optional local page

When the owner uses the [local page](../../docs/developing/local-page.md), tell each reviewer that it is in use and
give them the work folder. The owner can run `fullcast ui` from there in another terminal.
Keep its address out of chat and reports. Without the page, ask in chat and use the same
decision rules. Never change the machine guard on the owner's behalf.

1. Check `fullcast request list --json` before making a request. Reuse an existing one
   for the same decision. Write UTF-8 JSON according to [formats](formats.md), section 13,
   with the volume, a title and stable item ids. Never expose story details past
   `read_up_to`. Only mark material anonymous after checking all text and audio. A request
   about a volume past `read_up_to`, or with no volume while `read_up_to` is set, shows on
   the page only when it is `anonymous` (otherwise the page could only count it, never open
   or answer it), so `request new` refuses it unless it is: make it anonymous, with nothing
   in it that tells the story past the boundary, or ask without the page. A `voice` request
   names its volume and has no items.
2. Run `fullcast request new <file.json>` and keep its id. Tell the owner where to look. Right
   after, run `fullcast request wait <id>` as a background command, without `--timeout`: the
   harness tells you when it ends, the moment the owner submits. Go on with work that does not
   depend on the answer, or end your turn saying a request waits in the page. Never poll in a
   loop. Where no command can run in the background: wait for their word or use `--timeout 60`,
   where exit 3 means the wait expired. Exit 1 can mean the request closed unanswered. Exit 4
   means the page hides that request (made before `read_up_to` moved): ask in chat, then close
   it. None grants consent.
3. Read `fullcast request show <id> --json`. Use only the submitted answer. Match items
   by id, apply explicit choices once and leave skips unresolved. Record what you applied
   before `fullcast request close <id>`. The page itself writes voice approvals.
4. Pass pending `fullcast remarks list` entries to `listening-feedback` for triage.
