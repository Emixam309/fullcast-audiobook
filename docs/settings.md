# Settings

The settings of a work are in its `project.toml`. Every line is optional but the title and the
language, and an unknown key is refused. Music has its own file, `music/music.toml`; videos have
`media/media.toml`.

## `[project]`

| Key | Default | What it does |
|---|---|---|
| `title` | required | the title of the book or series |
| `language` | required | its language; `fullcast new --help` lists the codes |
| `author` | empty | the author, for the tags |
| `read_up_to` | none | the last volume you have read; later ones show numbers only |
| `single_volume` | `false` | `true` for a single book: the page and the finished book (`{title}.m4b`) name no volume, until there is a second one |
| `output_dir` | none | a folder where each finished book is copied |
| `output_name` | `{title} - {vol}.m4b` | the path of that copy; `{number}` is the volume's number |
| `music_only` | `false` | `true` for a folder of [music without a book](music.md#music-without-a-book); no language is needed then |

## `[text]`

| Key | Default | What it does |
|---|---|---|
| `numbers` | none | `"spoken"` sends numbers in words, in French only; `fullcast new` turns it on for a French book |

## `[engine]`

| Key | Default | What it does |
|---|---|---|
| `steps` | `10` | synthesis steps of an ordinary line: more is slower |
| `narrator_steps` | `16` | the same, for the narrator |
| `tense_steps` | `25` | the same, for anger, tension, fear and short exclamations |
| `narrator_tense_steps` | `25` | the same, for the narrator's tense passages |
| `cfg` | `2.0` | the guidance strength of the speech model |
| `seeds` | `[42, 7, 3]` | the tries of each line |
| `fallback_seeds` | `[11, 23, 57]` | more tries, when the best of those is still very bad |
| `max_sequences` | `6` | lines made at once; lower it if the engine stalls |
| `unmerged_chapters` | `[]` | chapters read line by line, such as credits |
| `batch_voice_windows` | `false` | a slightly faster voice check |
| `respelling_takes` | `2` | takes of each spelling in `fullcast lexicon try` |
| `plausible_word` | `0.005` | how easily a word written otherwise is forgiven |
| `suspects` | `20` | how many suspect takes the audit lists |
| `similar_voices` | `0.7` | above this, `fullcast cast check --similar` names two voices |

For one volume only, repeat a key in its own block:

```toml
[engine.volumes."vol02"]
steps = 16
```

## `[gpu]`

| Key | Default | What it does |
|---|---|---|
| `runtime` | `"auto"` | `"native"` for the Windows engine, `"docker"` for Docker |
| `image` | `"fullcast-engine:dev"` | the name of the Docker image |
| `model_cache` | the engine's own | a folder for the models; never share it between both engines |
| `lock_file` | one per user | the file that keeps GPU jobs one at a time |
| `queue_dir` | one per user | the queue of the jobs that wait |

Two older keys, `pause_for_games` and `games`, still work; `fullcast guard on` replaces them.

## `[audiobookshelf]`

| Key | Default | What it does |
|---|---|---|
| `url` | none | the address of your server, for [its bookmarks](listening.md) |
