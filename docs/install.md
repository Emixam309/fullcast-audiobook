# Installing fullcast

This page is for the person who installs `fullcast` on a machine, once: what the machine
needs, the tool, the engine image, the models and the Claude Code plugin. The checks a
Claude Code session makes before its first command (is the tool there, at the right
version? does Docker answer? is the image built?) are on the [setup page](setup.md), which
the plugin's skills read; this page does not repeat them.

## 1. What the machine needs

| Part | Needed | Tried |
|---|---|---|
| GPU | an NVIDIA GPU with a recent driver; the engine peaked at 15.6 GB of video memory on a 16 GB card, with the desktop holding about 1 GB | RTX 4080 16 GB only |
| System | Windows 11 with Docker Desktop (WSL 2 back end, GPU support on); Linux with Docker and the NVIDIA Container Toolkit | Windows 11 only. **Linux has not been tested** on real hardware |
| Docker | the server must answer `docker version`, and containers must see the GPU (`--gpus all`) | Docker Desktop on Windows |
| Disk | about 30 GB for the engine image (29.6 GB measured, of which 26.5 GB is the base image), plus the build cache while building, plus the models (size not measured) | |
| git | any recent git today; the repository will switch to SHA-256 object names before publication, and git 2.30 or newer is needed from then (older git cannot read them) | nothing has been tried from a SHA-256 clone yet |
| uv | the Python package manager from Astral; it brings its own Python (3.11 or newer) | |
| ffmpeg | none on the host: the audio tools run in the engine image | |

The host tool is light: it never imports torch, the speech model or Whisper. Everything that
touches the GPU runs in the engine image, in containers that `fullcast` starts and stops
itself. Only the commands that make sound need Docker and the GPU (`fullcast cast add`,
`fullcast audition`, `fullcast generate`, `fullcast produce`); text work, annotation and
checks run without them.

## 2. The source

```
git clone <address of this repository> fullcast-audiobook
cd fullcast-audiobook
```

## 3. The `fullcast` command

For use, install it as a tool for your account:

```
uv tool install --reinstall .
fullcast --version
```

If the shell does not find `fullcast` afterwards, the folder of uv's tools is not on your
PATH (usual on Windows): `uv tool update-shell` adds it, then open a new shell.

For development, from the clone:

```
uv sync
uv run fullcast --version
uv run pytest -q
```

## 4. The engine image

The image holds the speech engine (VoxCPM2 served by nano-vllm-voxcpm), faster-whisper for
the transcripts, SpeechBrain ECAPA for speaker similarity, and ffmpeg. Every package is
pinned with its hash on a pinned base image (`docker/Dockerfile`, `docker/requirements.lock`),
and two patches of nano-vllm-voxcpm are applied at build time (`docker/patches/`, MIT
licence). Build it once, from the clone:

```
docker build -t fullcast-engine:dev docker
```

`fullcast-engine:dev` is the name `fullcast` uses by default; another name goes in
`project.toml`, under `[gpu]`, as `image`. The build downloads the base image and the
packages: it takes a long time and needs the disk space above. The image is not published
anywhere: you build your own.

The Python packages and the base image are pinned; ffmpeg is not: the build installs the
Ubuntu 22.04 package current on that day, then checks it is the build every result here was
measured with (`4.4.2-0ubuntu0.22.04.1`). Once Ubuntu publishes a security update of that
package, the build stops at that check (a `grep` of `ffmpeg-version.txt` in the
`Dockerfile` fails). The recorded build is the only one tried. To build anyway, change the
version in that line of `docker/Dockerfile` to the one the build installed, knowing that
this ffmpeg was never tried with fullcast.

## 5. The models

No model is in the image. Each is downloaded from Hugging Face the first time it is needed,
at the exact revision pinned in `docker/pinned_models.py`, then reused without the network:

| Model | Used for | Licence |
|---|---|---|
| `openbmb/VoxCPM2` | speech synthesis | Apache-2.0 |
| `dropbox-dash/faster-whisper-large-v3-turbo` | transcripts of the takes and references | MIT |
| `speechbrain/spkrec-ecapa-voxceleb` | speaker similarity | Apache-2.0 |

They go into the Docker volume `fullcast-models` by default. To keep them in a folder of
yours instead, set `model_cache` under `[gpu]` in `project.toml` (a path relative to the
project, or absolute). On Linux the worker runs as your user while a new Docker volume is
owned by root: set `model_cache` to a folder of yours there.

The first command that makes sound therefore waits for the downloads; later ones wait
for the engine to load (37.5 s measured on the card above). A model is used only once every
file the engine reads is in the cache: a first download cut short (a stop, a pause, the
network) is finished by the next run, and with no network the run says in one line that the
model is incomplete or missing. A complete model is used without any network call. To
download one model again, remove its folder `models--<owner>--<name>` from the model cache
(in the Docker volume: `docker run --rm -v fullcast-models:/models <image> rm -rf
/models/models--openbmb--VoxCPM2`, for example).

## 6. The Claude Code plugin

The repository is also a Claude Code plugin, `fullcast`. From the clone:

```
claude plugin marketplace add <path of the clone>
claude plugin install fullcast@fullcast-audiobook
```

Its skills install nothing behind your back: when the command or the image is missing, the
session explains what is needed and asks you first ([setup](setup.md)).

## 7. Never tried

Said plainly, so that nobody takes them for working:

- Linux, on real hardware (the paths, the file lock, the user of the worker and the model
  volume are written for it, but only unit tests without a GPU cover them);
- a GPU other than one RTX 4080 16 GB; a card with less memory will likely need fewer
  sequences at once (`max_sequences` under `[engine]` in `project.toml`);
- installing from a SHA-256 clone with `uv tool install` or as a plugin;
- the first download of all three models into an empty cache (only the ECAPA download was
  tried; the other two came from a cache already filled);
- the image built on another machine than the one it was made on.
