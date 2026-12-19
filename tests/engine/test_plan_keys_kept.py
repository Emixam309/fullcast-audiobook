"""Keys pinned across text-rule changes: a finished project redoes nothing without reason.

The keys below were computed before the timbre-only rewrite of an opening parenthesis and the
French courtesy abbreviations were added. Lines those rules do not touch (any line of another
language, French lines without an abbreviation, lines of a voice with a transcript that open
with a parenthesis, timbre-only lines that do not) must keep them. A deliberate change of the
key itself (``KEY_VERSION``, the engine identity, the reference preparation) updates them.

The speech tags' keys ("... said Ilse.", "... dit Ilse.") changed once since, alone, when the
tag cut method entered the key of tag takes (``settings.TAG_CUT``): every other key here
stayed the same.
"""

import json

from fullcast.project import Project
from plan_builder import VOICES, english_work, narr, plan_of, quote, tag


def _voices():
    voices = json.loads(json.dumps(VOICES))
    voices["Brann"]["timbre_only"] = True
    return voices


def _french_work(tmp_path):
    project = english_work(tmp_path, voices=_voices())
    config = project.config_path
    text = config.read_text(encoding="utf-8").replace('language = "en"', 'language = "fr"', 1)
    config.write_text(text, encoding="utf-8")
    return Project.load(project.root)


ENGLISH_LINES = (
    narr("0001", 0, "The orchard was white."),
    quote("0002", 1, '"You are late," '),
    tag("0003", 1, "said Ilse."),
    quote("0004", 2, '"We leave at dawn, Mr Hale."', voice="Brann"),
    narr("0005", 3, "(She did not answer.) The gate creaked."),
    quote("0006", 4, '"(Quietly) Over here."', voice="Ilse"),
    quote("0007", 5, '"Dr Vane is late, St Clair said."', voice="Brann"),
)

FRENCH_LINES = (
    narr("0001", 0, "Le verger était blanc."),
    quote("0002", 1, "« Tu es en retard, » "),
    tag("0003", 1, "dit Ilse."),
    quote("0004", 2, "« Nous partons à l'aube, Monsieur. »", voice="Brann"),
    narr("0005", 3, "(Elle ne répondit pas.) La grille grinça."),
    quote("0006", 4, "« Me voilà enfin ! Hmm… le docteur dort. »", voice="Ilse"),
    narr("0007", 5, "Un homme passa ; il portait un M brodé sur sa manche."),
    quote("0008", 6, "« (Doucement) Par ici. »", voice="Ilse"),
)


def test_english_keys_are_unchanged(tmp_path):
    project = english_work(tmp_path, voices=_voices())
    plan = plan_of(project, *ENGLISH_LINES)
    assert [(t.text, t.key) for t in plan.takes] == ENGLISH_KEYS


def test_french_keys_without_abbreviations_are_unchanged(tmp_path):
    plan = plan_of(_french_work(tmp_path), *FRENCH_LINES)
    assert [(t.text, t.key) for t in plan.takes] == FRENCH_KEYS


ENGLISH_KEYS = [
    ("The orchard was white.", "887fe20cb5c1c70c5a10bf12005b7c93"),
    ("You are late.", "d92dd0bb3ef41ab8a32bb95a96db0ea5"),
    ('"You are late.", said Ilse.', "79acd374e3b979ac32863a68cecca731"),
    ("We leave at dawn, Mr Hale.", "b2dba5693b223708f158c3032ffea0d7"),
    ("(She did not answer.) The gate creaked.", "27a3c7745ad9a6d519cb4798ab964692"),
    ("(Quietly) Over here.", "8359c5c2bd6f4775faa1c14e7e41d635"),
    ("Dr Vane is late, St Clair said.", "071d339b26fcc4302b87ab833f4f72ce"),
]
FRENCH_KEYS = [
    ("Le verger était blanc.", "e73334e97b7a2b7239a054bea8846046"),
    ("Tu es en retard.", "a337a0e8b52204de07fc28c268e17802"),
    ('"Tu es en retard.", dit Ilse.', "9f24a8c4416e624fe0b2e878056d83d1"),
    ("Nous partons à l'aube, Monsieur.", "7646d087ebf8d7d1b8ba6ec97d688eb0"),
    ("(Elle ne répondit pas.) La grille grinça.", "b91d53caa30c0377e5c3751b81aa3070"),
    ("Me voilà enfin! Hmm… le docteur dort.", "39bbc7cb08e8a22ec16f6eaa2cbfe947"),
    ("Ain homme passa. Il portait un M brodé sur sa manche.", "4b5317ec33e36d637bdb4feb53e2688c"),
    ("(Doucement) Par ici.", "a4387aaa01e4d9dde85a90c9af618c8a"),
]
