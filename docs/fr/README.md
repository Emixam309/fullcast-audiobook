# fullcast-audiobook

[English](../../README.md)

Votre livre devient un livre audio joué par une troupe entière : une voix par personnage, un narrateur, de
la musique si vous en avez, et un seul fichier `.m4b` à la fin. Tout se passe sur votre ordinateur.

**État : début de développement.** Les commandes changeront encore.

## Ce que vous obtenez

- Une voix propre à chaque personnage, avec l'émotion de chaque réplique.
- Chaque prise vérifiée, au son et aux mots, et refaite si elle est ratée.
- Votre musique sous la narration, sans jamais couvrir la voix.
- Un `.m4b` par tome, avec chapitres, étiquettes et couverture.

Des agents Claude Code lisent le livre et décident qui parle, et comment. Vous apportez les voix, et
vous avez le dernier mot sur elles.

## Ce qu'il vous faut

- Un EPUB, et de courts enregistrements de voix que vous avez le droit d'utiliser.
- [Claude Code](https://claude.com/claude-code), pour la lecture du livre.
- Windows 11 et une carte NVIDIA. Tout a été fait sur une RTX 4080 de 16 Go. Linux et macOS n'ont
  jamais été essayés.
- Environ 15 Go de disque.

Le jeu des voix n'a été jugé à l'oreille qu'en français. Le modèle parle 30 langues ; ce qu'on peut en
attendre est dans [les langues](../developing/adding-a-language.md) (en anglais).

## Installer

Trois choses, une fois : la commande, le moteur et le plugin. Suivez [l'installation](install.md).

## Commencer

Ouvrez Claude Code dans un dossier vide et demandez :

> /fullcast:new-audiobook D:/livres/mon-livre.epub

Il vous demande ce que vous seul pouvez décider, et vous dit quand écouter.

`fullcast ui` ouvre une page sur votre ordinateur, pour suivre le travail, écouter et répondre :

![La page locale : ce qui vous attend, et l'état de chaque tome](images/home.webp)

## Les skills

Claude Code trouve la bonne skill d'après votre demande. Taper son nom est plus sûr.

| Ce que vous voulez faire | Skill | Guide |
|---|---|---|
| Commencer un livre, ou ajouter un tome | `/fullcast:new-audiobook` | [Votre premier livre](first-book.md) |
| Fabriquer le tome, ou le reprendre | `/fullcast:produce-volume` | [Votre premier livre](first-book.md) |
| Donner des voix, avec des enregistrements | `/fullcast:cast-voices` | [Les voix](voices.md), [banque de voix](voice-bank.md) |
| Prendre les voix dans des vidéos | `/fullcast:find-voices` | [Les voix](voices.md#avec-vos-films) |
| Préparer votre musique, avec ou sans livre | `/fullcast:prepare-music` | [La musique](music.md) |
| Mettre de la musique sous un tome | `/fullcast:score-volume` | [La musique](music.md) |
| Corriger ce que vous avez entendu | `/fullcast:listening-feedback` | [Écouter et corriger](listening.md) |
| Retenir qui est qui d'un tome à l'autre | `/fullcast:keep-vault` | [Le coffre](../../skills/reference/vault.md) (en anglais) |

Et aussi : [tous les réglages](settings.md), et [comment l'outil est fait](../developing/index.md) (en
anglais).

## Les voix et vos droits

N'utilisez que des voix dont vous avez les droits, ou l'accord explicite de la personne ; une voix prise
dans un enregistrement du commerce n'est pas à vous. Vous répondez des textes et des voix que vous
utilisez. Un livre audio fait avec cet outil est de la parole de synthèse : dites-le là où vous le
publiez.

## Licence

AGPL-3.0-or-later (GNU Affero General Public License). Voir `LICENSE` et `NOTICE`.
