# Écouter et corriger

Vous avez entendu un défaut. Dites-le à Claude Code avec vos mots, avec `/fullcast:listening-feedback`, ou
laissez des remarques qu'il reprendra. Il corrige la réplique, ou en fait une règle si le défaut revient
partout.

## Sur la page locale

Ouvrez le tome, puis son onglet **Prises**. Les prises qui méritent une oreille viennent d'abord, chacune avec
ce qui semble faux.

![Les prises à écouter d'un chapitre, avec ce qui a été entendu](images/takes.webp)

Vous l'avez entendu dans le livre fini ? Tapez le temps affiché par votre lecteur dans **Aller à un instant du
livre**.

**Montrer dans le chapitre** ouvre la prise. Écrivez ce qui ne va pas et **Laisser la remarque**, ou appuyez sur
**Refaire maintenant**.

![Une prise et la remarque laissée sur elle](images/remark.webp)

Lancez ensuite `/fullcast:listening-feedback` pour faire traiter les remarques.

Un tome au-delà de `read_up_to` ne montre aucune prise : montez ce [réglage](settings.md#project) une fois que
vous l'avez lu.

## Sans la page

- **Depuis le livre fini :** donnez le temps où vous l'avez entendu.

  ```
  fullcast remarks at vol01 1:02:03 --note "le dernier mot est coupé"
  ```

- **Depuis Audiobookshelf :** posez des signets pendant l'écoute, puis lancez `fullcast remarks bookmarks`.
  Donnez `output_dir` et l'adresse de votre serveur dans les [réglages](settings.md#audiobookshelf), et sa clé
  dans la variable d'environnement `AUDIOBOOKSHELF_TOKEN`.

## Corriger vous-même

**Une réplique est ratée.** Refaites-la, par chapitre et numéro :

```
fullcast produce vol01 --retake 07/0042
```

**Un nom est toujours mal dit.** Essayez quelques graphies à l'oreille :

```
fullcast lexicon try "Puis {} entra." Brann "Brann" "Brane" "Branne"
```

Ajoutez celle qui vous plaît dans `lexicon.tsv` : `\bBrann\b`, une tabulation, puis la graphie. Relancez
`fullcast produce vol01` : seules les répliques avec ce nom sont refaites.

**Une voix ne va pas.** Donnez-lui un autre enregistrement avec `fullcast cast add`, puis écoutez et approuvez de
nouveau : voir [les voix](voices.md).

**Ce n'est pas le bon personnage qui parle.** Dites à Claude Code quelle réplique, et qui devrait la dire.

## Ce qu'il cherche déjà

Après chaque tome, `fullcast produce` nomme les prises restées sous le seuil de qualité et compte les mots qui
semblent faux (ils sont dans `build/audit/vol01.json`). Commencez par là : la page locale réunit ces prises et les
plus suspectes, et `build/relisten/vol01/` contient de courts extraits.

## Ce qu'il retient

| Fichier du livre | Ce qu'il garde |
|---|---|
| `lexicon.tsv` | comment se disent les noms et les mots |
| `decisions.md` | les choix tranchés une fois : un nom, qui tutoie qui |
| `listening.md` | vos règles de lecture pour ce livre |

Ils servent pour tous les tomes suivants. Un défaut de l'outil lui-même, que n'importe quel livre aurait, va dans
`proposals.md`, pour ce dépôt.
