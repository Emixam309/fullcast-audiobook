# Les réglages

Les réglages d'un livre sont dans son `project.toml`. Tout est facultatif, sauf le titre et la langue, et une clé
inconnue est refusée. La musique a son propre fichier, `music/music.toml` ; les vidéos ont `media/media.toml`.

## `[project]`

| Clé | Par défaut | Ce qu'elle fait |
|---|---|---|
| `title` | obligatoire | le titre du livre ou de la série |
| `language` | obligatoire | sa langue ; `fullcast new --help` donne les codes |
| `author` | vide | l'auteur, pour les étiquettes |
| `read_up_to` | aucun | le dernier tome que vous avez lu ; les suivants ne montrent que des chiffres |
| `single_volume` | `false` | `true` pour un livre seul : la page et le livre fini (`{title}.m4b`) ne parlent plus de tome, tant qu'il n'y en a pas un deuxième |
| `output_dir` | aucun | un dossier où chaque livre fini est copié |
| `output_name` | `{title} - {vol}.m4b` | le chemin de cette copie ; `{number}` est le numéro du tome |
| `music_only` | `false` | `true` pour un dossier de [musique sans livre](music.md#de-la-musique-sans-livre) ; la langue n'est alors plus demandée |

## `[text]`

| Clé | Par défaut | Ce qu'elle fait |
|---|---|---|
| `numbers` | aucun | `"spoken"` envoie les nombres en toutes lettres, en français seulement ; `fullcast new` l'active pour un livre français |

## `[engine]`

| Clé | Par défaut | Ce qu'elle fait |
|---|---|---|
| `steps` | `10` | pas de synthèse d'une réplique ordinaire : plus il y en a, plus c'est lent |
| `narrator_steps` | `16` | la même chose, pour le narrateur |
| `tense_steps` | `25` | la même chose, pour la colère, la tension, la peur et les courtes exclamations |
| `narrator_tense_steps` | `25` | la même chose, pour les passages tendus du narrateur |
| `cfg` | `2.0` | la force de guidage du modèle de voix |
| `seeds` | `[42, 7, 3]` | les essais de chaque réplique |
| `fallback_seeds` | `[11, 23, 57]` | des essais de plus, quand le meilleur des premiers reste très mauvais |
| `max_sequences` | `6` | répliques faites à la fois ; à baisser si le moteur se bloque |
| `unmerged_chapters` | `[]` | chapitres lus ligne par ligne, comme un générique |
| `batch_voice_windows` | `false` | un contrôle des voix un peu plus rapide |
| `respelling_takes` | `2` | prises de chaque graphie dans `fullcast lexicon try` |
| `plausible_word` | `0.005` | l'indulgence envers un mot écrit autrement |
| `suspects` | `20` | combien de prises suspectes le contrôle liste |
| `similar_voices` | `0.7` | au-dessus, `fullcast cast check --similar` nomme deux voix |

Pour un seul tome, répétez une clé dans son propre bloc :

```toml
[engine.volumes."vol02"]
steps = 16
```

## `[gpu]`

| Clé | Par défaut | Ce qu'elle fait |
|---|---|---|
| `runtime` | `"auto"` | `"native"` pour le moteur Windows, `"docker"` pour Docker |
| `image` | `"fullcast-engine:dev"` | le nom de l'image Docker |
| `model_cache` | celui du moteur | un dossier pour les modèles ; ne le partagez jamais entre les deux moteurs |
| `lock_file` | un par utilisateur | le fichier qui garde un seul travail à la fois sur la carte |
| `queue_dir` | un par utilisateur | la file des travaux qui attendent |

Deux clés plus anciennes, `pause_for_games` et `games`, marchent encore ; `fullcast guard on` les remplace.

## `[audiobookshelf]`

| Clé | Par défaut | Ce qu'elle fait |
|---|---|---|
| `url` | aucun | l'adresse de votre serveur, pour [ses signets](listening.md) |
