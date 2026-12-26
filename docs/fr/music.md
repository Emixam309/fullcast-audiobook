# La musique

Vous pouvez poser vos morceaux sous la narration. La voix reste devant, et un livre sans musique se fait
exactement comme avant.

N'utilisez que de la musique dont vous avez les droits.

## La façon simple

Demandez à Claude Code, une fois par série :

> /fullcast:prepare-music D:/musique/mes-morceaux

Il vous demande une fois quel chemin vous voulez, et vous pouvez en changer plus tard sans rien perdre :

- **Léger :** de la musique, simplement. Il décrit les morceaux lui-même ; chacun joue depuis son début, puis se
  termine ou s'éteint en fondu. Vous n'avez rien à écouter.
- **Complet :** vous dites ce qu'est chaque morceau et à quoi il sert, et vous entendez ses boucles et ses
  changements de morceau avant qu'ils servent.

Puis, pour chaque tome :

> /fullcast:score-volume vol01

Un agent lit les chapitres, choisit les morceaux et les place.

## Garder ou refuser une boucle

Sur le chemin complet, il n'utilise que les boucles et les changements de morceau que vous avez entendus et
gardés. Ils vous attendent dans **Morceaux**, sur la [page locale](first-book.md#suivre-sur-la-page-locale) :

![Une boucle à écouter : la marque sur le curseur est l'endroit où la musique saute](images/loop.webp)

Écoutez autour de la marque. Si rien ne vous gêne, **La garder** ; sinon **La refuser**. Puis **Envoyer les
réponses**, et **Ranger mes réponses**.

## Voir ce qui joue, et quand

L'onglet **Musique** d'un tome montre chaque chapitre avec ses morceaux. Vous y réécoutez le début et la fin d'un
morceau, et vous y remixez le chapitre après un changement.

![Un chapitre et sa musique : quand le morceau commence et quand il s'éteint](images/music.webp)

## Un morceau sous un chapitre, à la main

```
fullcast music init
fullcast music add D:/musique/mes-morceaux
fullcast music status
```

Chaque morceau a maintenant un numéro, comme `t0001`. Écrivez ce qui joue, et où, dans
`music/plans/vol01/07.json` :

```json
{
  "format": 1,
  "volume": "vol01",
  "chapter": "07",
  "cues": [
    {
      "id": "marche",
      "track": "t0001",
      "at": {"segment": "0012", "edge": "start"},
      "end": {"how": "fade", "fade_s": 4, "until_s": 90, "reason": "la marche est finie"},
      "why": "le retour à pied"
    }
  ]
}
```

Le morceau commence avec la ligne `0012` du chapitre et s'est éteint à sa 90e seconde. Les numéros des lignes sont
dans `annotations/vol01/07.json`. Une fois les voix faites par `fullcast produce vol01` :

```
fullcast music check --volume vol01
fullcast music render vol01 07
```

Le mixage est `build/chapters/vol01/07.mix.flac`. Quand il vous plaît, `fullcast produce vol01` refait le livre avec
lui.

## De la musique sans livre

Les boucles et les changements de morceau servent aussi à un jeu, un film ou une émission de radio. Dans un dossier
à eux :

> /fullcast:prepare-music D:/musique/mes-morceaux, sans livre

Ou à la main :

```
fullcast music init --alone
```

La page locale s'ouvre alors sur **Morceaux**. Ce que vous gardez est écrit comme des points de chaque morceau, que
votre propre programme peut lire ; aucun fichier son n'est fabriqué :
[le détail](../../skills/reference/music.md#music-without-a-book) (en anglais).

## Bon à savoir

- **Tenir à un morceau.** `fullcast music pin` en attache un à une ligne ; l'agent doit alors le suivre.
- **Un début et une fin.** Un tome peut s'ouvrir et se fermer sur un thème :
  [le détail](../../skills/reference/music.md#the-book-with-its-bookends) (en anglais).
- **Se passer de musique.** `fullcast produce vol01 --no-music` fait le livre avec les voix seules.
- **De meilleures boucles.** Le [modèle de structure](install.md#en-option), en option, entend les couplets et les
  refrains.
- **La place.** Les mixages prennent 3 à 4,5 Go pour un tome de 10 heures ; `fullcast music clean vol01` dit ce qui
  peut être supprimé et refait.
- **Trop fort, pas assez ?** Les niveaux sont dans `music/music.toml`, chacun avec son explication.

Toutes les commandes, tous les fichiers et toutes les règles :
[la page complète de la musique](../../skills/reference/music.md) (en anglais).
