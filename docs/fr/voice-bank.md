# La banque de voix

Les voix faites pour un livre peuvent servir au suivant : un garde, un aubergiste, une vieille tante. La
banque de voix est un dossier de votre ordinateur où vous les gardez, hors de tout livre. Chaque
enregistrement y est une seule fois, et tous les livres qui s'en servent le lisent là.

Le plus simple : demandez à Claude Code. Avec `/fullcast:cast-voices`, il regarde dans la banque avant de
vous demander des enregistrements pour un personnage secondaire, et propose des voix. Vous écoutez et
décidez.

Ne gardez et n'utilisez que des voix dont vous avez les droits, ou l'accord de la personne.

## Choisir son dossier, une fois

```
fullcast bank folder D:/banque-de-voix
```

Le dossier est créé s'il n'existe pas, et sert à tous vos livres. Sans chemin, la commande dit où il est.

## Garder une voix

Depuis le dossier du livre :

```
fullcast bank add "Garde" --describe "vieil homme, rocailleux, lent" --rights "enregistré par moi"
```

Ses enregistrements, avec toutes les émotions qu'a la voix, passent du livre à la banque. Le livre les joue
depuis là : rien n'est généré de nouveau, et la voix reste approuvée. Décrivez comment elle sonne : c'est ce
que vous chercherez plus tard. `--label` lui donne un autre nom que celui du personnage ;
`--volume vol03` prend la voix telle que ce tome la joue.

Une voix qui a changé depuis peut être gardée de nouveau : la banque contient alors les deux. Pour corriger
les mots d'une entrée : `fullcast bank edit garde-1a2b3c4d --describe "vieil homme, enroué"` (ou `--label`,
`--rights`).

Une voix entraînée avec un LoRA est gardée sans lui. La banque note seulement qu'elle en avait un.

## En trouver une

Sur la page (`fullcast ui`), **Banque de voix**, dans la colonne de gauche, les montre toutes, avec un
lecteur par enregistrement et un champ de recherche. Dans un terminal :

```
fullcast bank list --language fr --search "vieil rocailleux"
fullcast bank show garde-1a2b3c4d
```

## L'utiliser dans un autre livre

Depuis le dossier de l'autre livre, avec le nom de la voix qui la reçoit :

```
fullcast bank use garde-1a2b3c4d Aubergiste
fullcast audition vol01 --voices Aubergiste
fullcast cast approve Aubergiste
```

- Rien n'est copié : le livre lit les enregistrements dans la banque.
- La voix arrive **non approuvée**, quoi qu'elle ait été avant. Écoutez-la dans ce livre.
- Une voix qui a déjà des enregistrements est refusée : décidez d'abord de ce qu'ils deviennent.
- Une voix dans une autre langue que le livre ne donne que son timbre, et son jeu est faible. La commande
  le dit.
- `--volume vol02` la donne pour ce tome seulement.

## Le livre a besoin de la banque

Si le dossier de la banque change de place, est vidé, ou se trouve sur un disque qui n'est pas branché, les
voix qui la lisent n'ont plus d'enregistrements, et le tome ne peut pas être généré. `fullcast cast check` le
dit. Indiquez le nouveau dossier avec `fullcast bank folder <chemin>`.

Pour ramener les enregistrements dans le livre, par exemple avant de le mettre sur un autre ordinateur :

```
fullcast bank detach Aubergiste
fullcast bank detach --all
```

La banque garde les siens.

## Un personnage que vous n'avez pas encore rencontré

Avec `read_up_to`, une voix d'un tome plus lointain n'est gardée qu'avec un `--label`, qui doit dire comment
elle sonne, pas qui elle est. La banque ne montre alors ni son nom, ni les mots de ses enregistrements.
`bank edit` ne connaît pas ce nom, et ne peut pas le chercher dans vos mots.

## En retirer une

```
fullcast bank remove garde-1a2b3c4d
fullcast bank remove garde-1a2b3c4d --yes
```

La première dit ce qui partirait ; la seconde la retire. Un enregistrement qu'une autre entrée ou un de vos
livres joue encore reste dans la banque. Un livre déplacé depuis n'est pas trouvé, ni compté : détachez-le
d'abord.

Les fichiers de la banque sont décrits dans [les formats](../../skills/reference/formats.md#17-the-voice-bank)
(en anglais).
