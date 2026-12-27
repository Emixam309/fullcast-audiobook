# Les voix

Un personnage a la voix du court enregistrement que vous donnez pour lui. L'émotion vient aussi de
l'enregistrement : pour une réplique en colère, il faut un enregistrement en colère.

Le plus simple : donnez vos fichiers à Claude Code avec `/fullcast:cast-voices`. Il vous dit ce qui manque
encore à chaque voix.

## Ce qui fait un bon enregistrement

- Environ 8 secondes de phrases entières, dites par une seule personne.
- Pas de musique, pas d'écho, personne d'autre derrière.
- Dans la langue du livre. Pour une autre langue, marquez la voix `timbre_only` : seul son timbre est gardé,
  et le jeu est faible.
- Joué avec l'émotion que vous voulez.

N'utilisez que des voix dont vous avez les droits, ou l'accord de la personne.

## Écouter et approuver sur la page

Ouvrez le tome, puis son onglet **Voix**. Une carte montre les émotions qu'a chaque voix, et celles qui lui
manquent.

![Les voix d'un livre : l'une est à approuver, et n'a pas d'enregistrement en colère](images/voices.webp)

1. Cliquez sur une voix : ses enregistrements sont à droite, chacun avec un lecteur.
2. Pas encore d'exemple du livre ? **Auditionner cette voix** fait une réplique par émotion, sur la carte
   graphique.
3. En bas, **Approuver**, ou **Refuser** avec un mot sur ce qui ne va pas.
   Une voix refusée arrête la génération.

Le narrateur et les personnages principaux ont besoin de votre accord avant toute génération.

### Toutes les voix de la série

**Voix**, dans la colonne de gauche, réunit les voix des tomes que vous avez lus, par personnage : *Ilse* et *Ilse
(enfant)* partagent un dossier. Écoutez-les là ; un lien mène au tome pour approuver.

![Les voix de la série : un personnage ouvert, avec ses enregistrements](images/characters.webp)

## Avec quelques enregistrements

```
fullcast cast check vol01
fullcast cast add Ilse calm D:/enregistrements/ilse-calme.wav
fullcast cast add Ilse anger D:/enregistrements/ilse-colere.wav --from 12.5 --to 21
fullcast audition vol01
fullcast cast approve Ilse
```

1. `cast check` donne ce dont le tome a besoin : quelles voix, quelles émotions, pour combien de répliques.
2. `cast add` coupe l'enregistrement, le transcrit et le vérifie. Un refus dit pourquoi.
3. `audition` fait les fichiers à écouter, un dossier par voix, dans `build/audition/vol01/`.
4. `cast approve` note votre oui, comme le bouton de la page.

Avec beaucoup de fichiers, mettez-les dans un tableau et lancez `fullcast cast add-many` une fois :
[ses colonnes](../../skills/reference/casting.md) (en anglais).

## Avec vos films

Une série doublée ou un film contient déjà une voix pour la plupart des personnages. Demandez à Claude Code :

> /fullcast:find-voices pour vol01, dans D:/videos/ma-serie

Il sépare les voix de la musique, les transcrit, coupe les répliques de chacun et propose les meilleurs
extraits. Vous écoutez et décidez. Cela marche mieux quand les sous-titres nomment qui parle ; sans noms, il
regroupe les voix qu'il entend et vous les nommez.

Ces voix appartiennent à leurs acteurs. L'outil ne vous donne aucun droit sur elles.

Un livre audio peut aussi servir de source, avec son narrateur qui joue les rôles. Toutes les commandes sont
dans [la page des médias](../../skills/reference/media.md) (en anglais).

## Une émotion manque

Rien n'est jamais remplacé dans votre dos. Pour chaque émotion manquante, vous choisissez :

- **un autre enregistrement**, ou
- **un repli :** les répliques de `fear` lues avec `worry`, pour cette voix seulement. Dites-le à Claude
  Code, ou écrivez `"fallbacks": {"fear": "worry"}` pour cette voix dans `cast.json`.

Pour entendre ce que donne un repli avant de faire le livre :

```
fullcast audition vol01 --voices Ilse --fallbacks
```

## Une personne, plusieurs voix

Un personnage qui grandit peut changer de voix à un tome donné, et deux petits rôles peuvent partager la
même. Les deux s'écrivent dans les fichiers de la distribution : [le détail](../../skills/reference/casting.md)
(en anglais).

Deux voix se ressemblent trop ? `fullcast cast check vol01 --similar` nomme les paires trop proches.

## Une voix principale plus fidèle

Quand vos vidéos ou vos livres audio ont donné à une voix 200 extraits propres, 10 minutes en tout, vous
pouvez entraîner le modèle sur elle (un LoRA) :

```
fullcast scout dataset Ilse
fullcast cast train Ilse
fullcast cast compare-lora Ilse vol01
```

La carte est prise pendant des heures. La comparaison est une écoute à l'aveugle. Si vous préférez la voix
entraînée, `fullcast cast set-lora` la met en service ; écoutez-la et approuvez-la alors de nouveau. Seuls de
courts entraînements ont été essayés jusqu'ici.
