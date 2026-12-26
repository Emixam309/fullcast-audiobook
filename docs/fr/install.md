# Installer

Trois choses à installer, une fois : la commande, le moteur qui fait le son, et le plugin de Claude
Code. Comptez environ 15 Go de disque avec les modèles.

## Avant de commencer

- Windows 11 et une carte NVIDIA au pilote récent. Tout a été fait sur une RTX 4080 de 16 Go ; une carte
  plus petite n'a jamais été essayée.
- git 2.30 ou plus récent, et [uv](https://docs.astral.sh/uv/), qui apporte son propre Python.
- ffmpeg : `winget install Gyan.FFmpeg`.
- [Claude Code](https://claude.com/claude-code).

Sous Linux, prenez l'[image Docker](#avec-docker) à la place du moteur Windows. Elle n'y a jamais été
essayée.

## 1. La commande

Clonez le dépôt, puis depuis son dossier :

```
uv tool install --reinstall .
fullcast --version
```

Si le terminal ne trouve pas `fullcast`, lancez `uv tool update-shell` et ouvrez-en un nouveau.

## 2. Le moteur

```
fullcast engine install --folder D:/fullcast-engine
fullcast engine status
```

Environ 4 Go sont téléchargés dans ce seul dossier. Supprimez-le pour enlever le moteur. La même commande
termine une installation interrompue, et met le moteur à jour après une mise à jour de l'outil.

Les modèles de voix, environ 6,7 Go, sont téléchargés la première fois que vous faites un son : cette
première commande est donc plus longue.

## 3. Le plugin

Toujours depuis le dossier du dépôt :

```
claude plugin marketplace add ./
claude plugin install fullcast@fullcast-audiobook
```

Ouvrez une nouvelle session de Claude Code. Vous pouvez faire [votre premier livre](first-book.md).

## En option

| Élément | Ce qu'il apporte | Commande |
|---|---|---|
| Structure de la musique | couplets, refrains et meilleures boucles dans vos morceaux | `fullcast engine install --structure-model` |
| Un second séparateur | une autre façon de sortir les voix d'un mélange | `fullcast engine install --separator-roformer` |

Les deux sont absents d'office, car la licence de leurs modèles est floue ou manquante. Lisez
[la page des modèles](../developing/engine.md#5-the-models) (en anglais) avant d'en ajouter un.

## Avec Docker

Docker remplace le moteur Windows ; rien d'autre ne change. Il vous faut Docker avec l'accès à la carte
graphique, et environ 30 Go pour l'image. Depuis le dossier du dépôt :

```
docker build -t fullcast-engine:dev docker
```

La construction est longue, une seule fois. Sous Windows, `fullcast` préfère son propre moteur une fois
installé ; `runtime = "docker"` dans les [réglages](settings.md#gpu) demande Docker.

## Si quelque chose échoue

- **Les paquets ne se chargent pas à la fin de l'installation.** Installez le Microsoft Visual C++
  runtime (x64).
- **La carte manque de mémoire, ou le moteur se bloque.** Baissez `max_sequences` dans les
  [réglages](settings.md#engine).
- **Un jeu ou un autre programme a besoin de la carte.** `fullcast guard on` met le travail en pause
  pendant ce temps.

Le moteur, ses modèles et ce qui n'a jamais été essayé : [le moteur en détail](../developing/engine.md)
(en anglais).
