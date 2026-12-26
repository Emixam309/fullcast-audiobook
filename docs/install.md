# Installing fullcast

This page is for the person who installs `fullcast` on a machine, once: what the machine
needs, the tool, the engine (on Windows, or in a Docker image), the models and the Claude
Code plugin. The checks a
Claude Code session makes before its first command (is the tool there, at the right
version? is the engine there?) are on the [setup page](setup.md), which
the plugin's skills read; this page does not repeat them.

## 1. What the machine needs

| Part | Needed | Tried |
|---|---|---|
| GPU | an NVIDIA GPU with a recent driver; the engine peaked at 15.6 GB of video memory on a 16 GB card, with the desktop holding about 1 GB | RTX 4080 16 GB only |
| System | Windows 11 alone, or with Docker Desktop (WSL 2 back end, GPU support on); Linux with Docker and the NVIDIA Container Toolkit | Windows 11 only. **Linux has not been tested** on real hardware |
| Docker | not needed for the Windows engine; for the engine image, the server must answer `docker version`, and containers must see the GPU (`--gpus all`) | Docker Desktop on Windows |
| Disk | for the Windows engine, about 8 GB; for Docker, about 30 GB for the engine image (29.6 GB measured, of which 26.5 GB is the base image), plus the build cache while building, plus the models (about 0.9 GB for the four added for separation, emotion scores and beats; the three others were not measured); plus 1.3 GB, only once `fullcast lexicon try` measures | |
| git | any recent git today; the repository will switch to SHA-256 object names before publication, and git 2.30 or newer is needed from then (older git cannot read them) | nothing has been tried from a SHA-256 clone yet |
| uv | the Python package manager from Astral; it brings its own Python (3.11 or newer) | |
| ffmpeg | for the Windows engine, `ffmpeg` and `ffprobe` on the PATH (`winget install Gyan.FFmpeg`); none for Docker, whose image has its own | 8.0 on Windows, 4.4.2 in the image |

The host tool is light: it never imports torch, the speech model or Whisper. Everything that
touches the GPU runs in the engine, a process or a container that `fullcast` starts and stops
itself. Only the commands that make sound need the engine and the GPU (`fullcast cast add`,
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

## 4. The engine

The engine runs in one of two ways, and a take is the same work for both: a take made by one is
never made again because of the other.

- **On Windows, without Docker** (the default on a Windows machine, once installed).
- **In a Docker image**: everywhere else, and on Windows for whoever prefers it.

`runtime` under `[gpu]` in `project.toml` chooses: `"auto"` (the default) takes the Windows
engine on Windows when it is installed, else Docker, with a note that says so; `"native"` asks
for the Windows engine and never falls back to Docker; `"docker"` asks for Docker.

### The Windows engine

```
fullcast engine install --folder D:/fullcast-engine
fullcast engine status
```

Without `--folder`, the engine goes into `fullcast-engine` in your user folder. The command
downloads about 4 GB (its own Python 3.11, torch for CUDA 12.8 from the PyTorch index, about a
hundred packages from PyPI, the training code of the speech model), and needs `uv`. Nothing is
compiled: no Visual Studio. Everything stays in that folder, which the
machine's settings file names for all your projects ([formats](formats.md), section 15); to
remove the engine, delete the folder. The same command run again finishes an installation cut
short, updates an engine made by another version of `fullcast`, and does nothing else.

What is installed is what the image holds: the same versions of torch, of the speech engine and
of the check models' packages (`docker/windows/requirements.lock`, each package with its hash),
the same two patches of nano-vllm-voxcpm, the same training code. Three things differ:

- flash-attn has no Windows build. `docker/windows/flash_attn.py` stands in for it with
  PyTorch's own attention.
- nano-vllm-voxcpm turns its compiled graphs off on Windows, which makes it about five times
  slower. `docker/windows/nanovllm-windows-graphs.patch` turns them on again; they work there
  ([performance](performance.md), section 13).
- ffmpeg is the one of your PATH, not the image's build.

The optional parts described below for the image are options here, and stay once chosen:
`fullcast engine install --separator-roformer` and `fullcast engine install --structure-model`.
If the packages do not load at the end of the installation, the Microsoft Visual C++ runtime
(x64) may be missing: it is a free installer of Microsoft's.

The engine's processes are named `fullcast-engine.exe` in the task manager. They end with the
command that started them, even when it is killed (within about 3 s, measured).

### The Docker image

The image holds the speech engine (VoxCPM2 served by nano-vllm-voxcpm), faster-whisper for
the transcripts, SpeechBrain ECAPA for speaker similarity, and ffmpeg. It also holds Demucs
for voice and music separation and beat_this for beats and downbeats; SpeechBrain, already
there, gives the emotion scores. For LoRA training it holds four packages (argbind, datasets,
tensorboardX and matplotlib) and the official training code of the speech model, taken from
OpenBMB/VoxCPM at a pinned commit, each file checked against its SHA-256 checksum
(`docker/voxcpm-trainer.sha256`). Every package is pinned with its hash on a pinned base image
(`docker/Dockerfile`, `docker/requirements.lock`), and two patches of nano-vllm-voxcpm are
applied at build time (`docker/patches/`, MIT licence). One package, argbind, has no wheel:
the build makes it from its pinned source with the setuptools of the base image. One
installed package is under the LGPL (lameenc, which Demucs pulls for MP3 export; fullcast
never calls it). Build it once, from the clone:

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

**An optional second separator.** The image can hold a second separator, BS-Roformer run by
audio-separator; it is off by default, and you turn it on when you build the image.

```
docker build --build-arg SEPARATOR_ROFORMER=1 -t fullcast-engine:dev docker
```

An image built without this argument has the same packages as before: the optional packages
go in a folder of their own, from a lock of their own (docker/requirements-roformer.lock). The
layer installs audio-separator 0.47.0 and five small packages, each under the MIT or the
Apache-2.0 licence. audio-separator declares more dependencies than the layer installs: diffq
(under a non-commercial licence), onnx-weekly, onnx2torch-py313, resampy and samplerate are
left out, because the BS-Roformer path does not import them with its default settings.
Changing the pitch while separating is one setting that needs a package left out
(samplerate): fullcast never uses it. Once the image has it, choose it with the key
`separator` of `[prepare]` in `media/media.toml`, set to `"roformer"` (`"htdemucs"`, the
default, is the separator every image holds); chosen in an image built without it, the
command stops with a line that says how to build it. Its model is listed in section 5.

**An optional structure model.** The image can hold a model of the structure of music,
All-In-One (its `harmonix-all` weights, run by all-in-one-infer): it gives the beats, the
downbeats and the labelled segments of a track (intro, verse, chorus, solo...), from which
`fullcast music analyze` takes the bars of a track and its segments (see
[music](music.md), "The form of a track"). It is off by default, and you turn it on when you
build the image.

```
docker build --build-arg STRUCTURE_MODEL=1 -t fullcast-engine:dev docker
```

An image built without this argument has the same packages as before: the optional packages
go in a folder of their own, from a lock of their own (docker/requirements-structure.lock).
The layer installs all-in-one-infer 3.1.0 (MIT), demucs-infer 4.4.0 (MIT), madmom-infer 0.2.0
(BSD-2-Clause), hydra-core 1.3.8 (MIT), omegaconf 2.3.0 and antlr4-python3-runtime 4.9.3 (BSD);
the last is published as source only, and the build makes it from its source, checked against
its hash. Everything else these packages import is already in the image; NATTEN is left out
(the package then uses its own attention in plain PyTorch). The model separates a track into
four parts before it reads it: it is given those of the HTDemucs weights the image already
pins (`adefossez/HTDemucs`), never weights of its own. Its weights are listed in section 5,
with what is known of their licence. Built without the layer, `fullcast music analyze` works as
before and says, in a count, that the segments are missing.

## 5. The models

No model is in the image. Each is downloaded the first time it is needed, then reused
without the network: most from Hugging Face, at the exact revision pinned in
`docker/pinned_models.py`, and the beat model from a fixed address:

| Model | Used for | Size | Licence |
|---|---|---|---|
| `openbmb/VoxCPM2` | speech synthesis | not measured | Apache-2.0 |
| `dropbox-dash/faster-whisper-large-v3-turbo` | transcripts of the takes and references | not measured | MIT |
| `speechbrain/spkrec-ecapa-voxceleb` | speaker similarity | not measured | Apache-2.0 |
| `adefossez/HTDemucs` | voice and music separation | 84 MB | see below |
| `speechbrain/emotion-recognition-wav2vec2-IEMOCAP` | emotion scores | 378 MB | Apache-2.0 |
| `facebook/wav2vec2-base` | the encoder that model loads | 380 MB | Apache-2.0 |
| `facebook/wav2vec2-xlsr-53-espeak-cv-ft` | phonemes of a tried word | 1263 MB | Apache-2.0 |
| `beat_this final0` | beats and downbeats | 81 MB | MIT |
| `MIT/ast-finetuned-audioset-10-10-0.4593` | instruments heard and close tracks | 346 MB | BSD-3-Clause |
| `TRvlvr/model_repo: model_bs_roformer_ep_317_sdr_12.9755.ckpt` | optional second separator | 639 MB | none found |
| `taejunkim/allinone: harmonix-fold0 to harmonix-fold7` | optional structure model | 11 MB | not settled: see below |

**What is known of these licences.** No licence is stated for the HTDemucs weights; the Demucs
project that publishes them is under the MIT licence. The emotion model is under Apache-2.0;
the terms of IEMOCAP, the corpus it was trained on, were not examined. The beat_this code and
weights are under the MIT licence; its authors note that some of the training data is
copyrighted or under limited Creative Commons licences. No licence could be found for the
BS-Roformer weights or for the two small files that come with them (their configuration and a
list of models): this separator is never part of the default image, and turning it on is your
own decision. The licence of the structure model's weights is not settled: their page on
Hugging Face (`taejunkim/allinone`) says MIT, while the repository of all-in-one-infer, the
package that loads them (github.com/openmirlab/all-in-one-infer, its main branch), marks them
CC-BY-NC-SA-4.0 (attribution, non-commercial, share-alike) in its checkpoint manifest
(src/allin1_infer/config/checkpoints.toml) and its README; the 3.1.0 package the layer
installs carries neither that manifest nor that mention. Until that contradiction is settled, take the stricter terms:
the layer is off by default, and turning it on is your own decision. The phoneme model is under
Apache-2.0; it was trained on Common Voice, whose own terms were not examined.

The instruments model is downloaded only if you ask for `fullcast music analyze
--instruments`; its three files are pinned by the revision and checked against their SHA-256
checksums in the same way.

**How the added models are checked.** Every file of the four models added for separation,
emotion scores and beats is checked against its pinned checksum before its first use, whether
it was downloaded or was already in the model cache; the check is remembered, so a large file
is read for it only once, as long as the file does not change and the model cache can be
written; a small one is checked again each time. The beat model is checked against a SHA-1
checksum, the only one its host publishes. A file of the model cache that fails the check is
neither used nor deleted: the run says in one line which file it is and what to do. A download
of the beat model that is not the pinned file is never used: it is deleted before it takes the
file's name in the model cache, and the run says so. The emotion model runs Python code that
comes with its weights (custom_interface.py, and the constructors named in hyperparams.yaml);
both files are pinned by the revision and checked against their SHA-256 checksums before they
are loaded. The three files of the optional separator are checked the same way, each against
its SHA-256 checksum; files you already have can be copied into its folder in the model cache,
and are checked before they are used. The eight files of the optional structure model are
pinned by the revision of their repository and checked the same way, each against its SHA-256
checksum; once they are in the model cache, the structure model reaches no network. The four
files of the phoneme model are pinned by the revision and checked against their SHA-256 checksums
like the others; its weights are a pickle file, loaded without running code from it. An engine
image knows this model only once rebuilt (section 4): the list of models is inside it.

With the Windows engine they go into the folder `models` of the engine. With Docker they go into
the Docker volume `fullcast-models` by default. To keep them in a folder of yours instead, set `model_cache` under `[gpu]` in `project.toml` (a path relative to the
project, or absolute). On Linux the worker runs as your user while a new Docker volume is
owned by root: set `model_cache` to a folder of yours there.

Going from Docker to the Windows engine, the models need not be downloaded again. This copies
them out of the volume (with your own engine folder):

```
docker run --rm -v fullcast-models:/from:ro -v "D:/fullcast-engine/models:/to" fullcast-engine:dev sh -c "cd /from && tar -ch --exclude=./blobs --exclude='./*/blobs' --exclude=./triton . | tar -x -C /to"
```

Do not point both engines at one folder through `model_cache`: a cache filled by Linux holds
links that Windows cannot read.

The first command that makes sound therefore waits for the downloads; later ones wait
for the engine to load (37.5 s measured on the card above). A model is used only once every
file the engine reads is in the cache: a first download cut short (a stop, a pause, the
network) is finished by the next run, and with no network the run says in one line that the
model is incomplete or missing. A complete model is used without any network call. To
download one model again, remove its folder `models--<owner>--<name>` from the model cache
(in the Docker volume: `docker run --rm -v fullcast-models:/models <image> rm -rf
/models/models--openbmb--VoxCPM2`, for example). The beat model does not come from Hugging
Face: its folder is files--beats.

## 6. The Claude Code plugin

The repository is also a Claude Code plugin, `fullcast`. From the clone:

```
claude plugin marketplace add <path of the clone>
claude plugin install fullcast@fullcast-audiobook
```

Its skills install nothing behind your back: when the command or the engine is missing, the
session explains what is needed and asks you first ([setup](setup.md)).

## 7. Never tried

Said plainly, so that nobody takes them for working:

- Linux, on real hardware (the paths, the file lock, the user of the worker and the model
  volume are written for it, but only unit tests without a GPU cover them);
- a GPU other than one RTX 4080 16 GB; a card with less memory will likely need fewer
  sequences at once (`max_sequences` under `[engine]` in `project.toml`);
- installing from a SHA-256 clone with `uv tool install` or as a plugin;
- the first download of the three models of the speech engine and its checks into an empty
  cache (only the ECAPA download was tried; the other two came from a cache already filled);
- everything the image gained for separation, beats, emotion scores and LoRA training: it is
  locked and pinned from the public records of the packages and models, but the image has not
  been rebuilt with it, none of it has run, and none of its models has been downloaded;
- the phoneme model: it has never been run nor downloaded yet;
- the optional BS-Roformer layer: its packages are locked and its three files pinned, but no
  image has been built with it;
- the optional structure-model layer: its packages are locked and its eight files pinned, but
  no image has been built with it;
- the image built on another machine than the one it was made on;
- the Windows engine on another machine than the one it was made on, and its installation in one
  go from the network: its packages were installed from files already downloaded (the same lock),
  and its optional parts and training code were copied from the image. Everything it runs was run
  once: a whole chapter to its m4b, both separators, beats, structure, instruments, emotion,
  phonemes, and a training of 12 steps stopped and resumed. A long training was not.
