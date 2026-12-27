# Votre premier livre

Vous parlez à Claude Code ; il lance `fullcast` pour vous. Il vous faut l'outil [installé](install.md), un
EPUB, et un enregistrement ou deux d'une voix.

## Demandez-le

Ouvrez Claude Code dans le dossier où le livre doit vivre, et lancez la skill qui prépare un livre :

> /fullcast:new-audiobook D:/livres/mon-livre.epub

Il vous demande le titre, l'auteur, la langue, et **le dernier tome que vous avez lu**. Cette dernière
réponse vous protège : rien de ce qui suit ne vous est montré, seulement des chiffres.

## Ce qui se passe

1. **Le texte.** L'EPUB devient un texte par chapitre. Vous voyez quelles parties sont gardées. Demandez
   ensuite le tome : `/fullcast:produce-volume vol01`. Cette skill mène tout le reste.
2. **La lecture.** Des agents résument chaque chapitre, décident qui dit chaque réplique et avec quelle
   émotion, puis se relisent. Ils reviennent avec quelques questions que vous seul pouvez trancher.
3. **Les voix.** Vous apportez les enregistrements, écoutez chaque voix, et approuvez le narrateur et les
   personnages principaux. Rien n'est généré avant. Voir [les voix](voices.md).
4. **Le son.** Chaque réplique est faite, vérifiée, et refaite si elle est ratée. C'est la partie longue ;
   vous pouvez l'arrêter et la reprendre quand vous voulez.
5. **Le livre.** Un `.m4b` avec ses chapitres, ses étiquettes et sa couverture.

Arrêté en route, par une panne ou par vous ? Relancez `/fullcast:produce-volume`. Rien de ce qui est fait
n'est perdu.

## Suivre sur la page locale

```
fullcast ui
```

La page s'ouvre dans votre navigateur. Gardez son adresse pour vous. Elle est facultative : tout peut aussi
se faire dans la conversation.

La première fois, et après chaque mise à jour de `fullcast`, elle lit toute l'œuvre en arrière-plan : quelques
minutes pour une longue série. Vous pouvez déjà vous en servir.

![L'accueil : ce qui vous attend, le travail en cours, l'état de chaque tome](images/home.webp)

- **Ce qui vous attend** vient en premier. Chaque bouton mène là où vous répondez.
- **En cours** montre l'avancement, avec Pause et Arrêter.
- **Les tomes :** une marque par étape. Cliquez sur un tome pour l'ouvrir ; *Lancer la production* est en
  haut à droite.

### Répondre à une demande

Quand Claude Code a besoin de votre oreille, une demande vous attend dans **Demandes**. Écoutez les sons,
choisissez-en un, cochez ce que vous entendez de faux, puis **Envoyer les réponses**. Claude Code repart de
là.

![Une demande : deux lectures d'une réplique, à départager](images/request.webp)

## Sans Claude Code

Les commandes sont des commandes ordinaires. Créez le dossier du livre, et copiez votre EPUB dans son
sous-dossier `source/` :

```
fullcast new mon-livre --title "Mon livre" --language fr --author "Ilse Brann"
```

Un livre qui n'appartient à aucune série : ajoutez `--single-volume`. Puis, depuis ce dossier :

```
fullcast import source/mon-livre.epub vol01
fullcast check vol01
fullcast produce vol01
fullcast status
```

Entre `import` et `check`, quelqu'un doit dire qui prononce chaque réplique, et les [voix](voices.md) ont
besoin de leurs enregistrements. La première partie est le travail des agents ; son format est dans
[les formats de fichiers](../../skills/reference/formats.md) (en anglais), si vous voulez l'écrire à la
main.

`fullcast produce vol01 --dry-run` dit ce qui reste à faire sans le faire. Plusieurs tomes à la suite :
`fullcast produce vol01 vol02 vol03`.

## Bon à savoir

- **La couverture :** mettez-la dans `covers/vol01.jpg`, dans le dossier du livre.
- **Une copie dans votre bibliothèque :** donnez `output_dir` dans les [réglages](settings.md#project).
- **Un seul travail à la fois sur la carte.** Un second attend son tour.
- **Un nom mal dit** se corrige une fois pour tout le livre : voir [écouter et corriger](listening.md).
- **Une série :** `/fullcast:new-audiobook` ajoute le tome suivant. Les voix, les noms et les choix restent,
  et `/fullcast:keep-vault` retient qui est qui.
