"""Attribution checks: a quote and the dialogue tag after it disagree. Invented French lines."""

from fullcast.annotation.attributions import attribution_findings, learn_genders
from fullcast.annotation.model import Annotation, Segment
from fullcast.casting.characters import parse_characters
from fullcast.languages import get_language

FR = get_language("fr")
CHARACTERS = parse_characters(
    {
        "narrator": "Bastien",
        "characters": [
            {
                "name": "Bastien",
                "voices": [
                    {"voice": "Bastien (child)", "to": "vol02"},
                    {"voice": "Bastien", "from": "vol03"},
                ],
            },
            {"name": "Odile", "aliases": ["Dame Odile", "la fille"], "voices": "Odile"},
            {"name": "Hugues", "aliases": ["le Héraut", "Papa"], "voices": "Hugues"},
            {"name": "Masque", "gender": "any", "voices": "Masque"},
            {"name": "Corentin", "gender": "m", "voices": "Corentin"},
        ],
    }
)


def chapter(*pairs, volume="vol01", number="01") -> Annotation:
    """Each pair: (voice, quote text, tag text or None, pov of the tag or None)."""
    segments = []
    for para, (voice, quote, tag, *pov) in enumerate(pairs, start=1):
        segments.append(
            Segment(f"{len(segments) + 1:04d}", para, "quote", quote, voice=voice, family="calm")
        )
        if tag is not None:
            teller = pov[0] if pov else None
            segments.append(
                Segment(
                    f"{len(segments) + 1:04d}",
                    para,
                    "narr",
                    tag,
                    dialogue_tag=True,
                    voice=teller or "narrator",
                    family="calm",
                    pov=teller,
                )
            )
    return Annotation(volume, number, "fr", "x", tuple(segments))


def check(annotation, genders=None, visible=None):
    genders = genders if genders is not None else {}
    return attribution_findings(
        annotation, CHARACTERS, FR.speech_tags, genders, genders if visible is None else visible
    )


def codes(findings):
    return [(f.check, f.where) for f in findings]


def test_a_tag_naming_another_character_is_reported():
    found = check(chapter(("Hugues", "« Assez ! » ", "s’écria Odile.")))
    assert codes(found) == [("name", "01/0001")]
    assert found[0].severity == "warning"


def test_an_alias_and_an_article_still_name_the_character():
    found = check(
        chapter(
            ("Odile", "« Viens. » ", "dit Dame Odile."),
            ("Odile", "« Viens. » ", "lança le Héraut."),
        )
    )
    assert codes(found) == [("name", "01/0003")]


def test_proper_name_aliases_only():
    # "la fille" can be anyone: a lowercase alias never identifies a character in a tag
    assert check(chapter(("Hugues", "« Non. » ", "dit la fille."))) == []


def test_kinship_aliases_are_not_names():
    # "Papa" is someone else's father for each speaker
    assert check(chapter(("Odile", "« Non. » ", "souffla Papa."))) == []


def test_a_name_that_only_starts_like_an_alias_is_not_it():
    assert check(chapter(("Hugues", "« Non. » ", "dit Odilon."))) == []


def test_said_i_on_another_voice_than_the_narrator():
    found = check(
        chapter(("Odile", "« Oui. » ", "répondis-je."), ("Bastien", "« Oui. » ", "dis-je."))
    )
    assert codes(found) == [("first_person", "01/0001")]


def test_said_i_inside_a_passage_told_by_another_character():
    found = check(
        chapter(
            ("Odile", "« Oui. » ", "répondis-je.", "Odile"),
            ("Bastien", "« Oui. » ", "dis-je.", "Odile"),
        )
    )
    assert codes(found) == [("first_person", "01/0003")]


def test_pronoun_against_a_learned_gender():
    found = check(chapter(("Odile", "« Oui. » ", "dit-il.")), genders={"Odile": "f"})
    assert codes(found) == [("gender", "01/0001")]


def test_declared_gender_wins_and_any_is_never_judged():
    annotation = chapter(
        ("Corentin", "« Oui. » ", "dit-elle."),
        ("Masque", "« Oui. » ", "dit-elle."),
        ("Masque", "« Oui. » ", "dit-il."),
    )
    found = check(annotation, genders={"Corentin": "f", "Masque": "m"})
    assert codes(found) == [("gender", "01/0001")]


def test_agreement_in_the_line_against_the_gender():
    found = check(
        chapter(("Odile", "« Je suis désolé. » ", None), ("Odile", "« Je suis désolée. » ", None)),
        genders={"Odile": "f"},
    )
    assert codes(found) == [("agreement", "01/0001")]


def test_no_gender_known_no_gender_check():
    assert check(chapter(("Odile", "« Je suis désolé. » ", "dit-il."))) == []


def test_a_tag_in_another_paragraph_or_after_narration_is_not_read():
    annotation = Annotation(
        "vol01",
        "01",
        "fr",
        "x",
        (
            Segment("0001", 1, "quote", "« Oui. »", voice="Odile", family="calm"),
            Segment("0002", 2, "narr", "dit Hugues.", voice="narrator", family="calm"),
        ),
    )
    assert check(annotation) == []


def test_narrator_quotes_and_ignored_lines_are_skipped():
    annotation = chapter(("narrator", "« Oui. » ", "dit Odile."))
    assert check(annotation) == []


def test_keys_do_not_depend_on_segment_numbers():
    one = check(chapter(("Hugues", "« Assez ! » ", "s’écria Odile.")))
    two = check(
        chapter(("Odile", "« Bien. » ", None), ("Hugues", "« Assez ! » ", "s’écria Odile."))
    )
    assert one[0].key == two[0].key and one[0].where != two[0].where


def test_reattributing_the_line_changes_the_key():
    one = check(chapter(("Hugues", "« Assez ! » ", "s’écria Odile.")))
    two = check(chapter(("Corentin", "« Assez ! » ", "s’écria Odile.")))
    assert one[0].key != two[0].key


def test_genders_are_learned_from_three_tags_at_eighty_percent():
    many = chapter(*[("Odile", "« Oui. » ", "dit-elle.")] * 4, ("Odile", "« Oui. » ", "dit-il."))
    few = chapter(*[("Hugues", "« Oui. » ", "dit-il.")] * 2)
    split = chapter(*[("Corentin", "« Oui. » ", "dit-elle.")] * 3)
    mixed = chapter(
        *[("Bastien", "« Oui. » ", "dit-il.")] * 3, ("Bastien", "« Non. » ", "dit-elle.")
    )
    learned = learn_genders([many, few, split, mixed], CHARACTERS, FR.speech_tags)
    # Corentin is declared m; Masque is any; Bastien is 75 % only; Hugues has 2 tags
    assert learned == {"Odile": "f", "Corentin": "m"}


def test_a_finding_that_needs_a_gender_learned_past_the_boundary_is_marked():
    annotation = chapter(("Odile", "« Oui. » ", "dit-il."))
    found = check(annotation, genders={"Odile": "f"}, visible={})
    assert [f.beyond for f in found] == [True]
    same = check(annotation, genders={"Odile": "f"}, visible={"Odile": "f"})
    assert [f.beyond for f in same] == [False]


def test_details_never_name_the_character_an_alias_resolves_to():
    # the alias may belong to a character of a later volume: only the line's own words
    found = check(chapter(("Odile", "« Assez ! » ", "lança le Héraut.")))
    assert "Odile" in found[0].details and "le Héraut" in found[0].details
    assert "Hugues" not in found[0].details


def test_a_name_of_a_character_who_speaks_only_past_the_boundary_is_marked():
    annotation = chapter(("Odile", "« Assez ! » ", "lança le Héraut."))
    unknown = attribution_findings(annotation, CHARACTERS, FR.speech_tags, {}, {}, {"Odile"})
    assert [(f.check, f.beyond) for f in unknown] == [("name", True)]
    known = attribution_findings(
        annotation, CHARACTERS, FR.speech_tags, {}, {}, {"Odile", "Hugues"}
    )
    assert [(f.check, f.beyond) for f in known] == [("name", False)]


def test_said_i_is_not_judged_when_nobody_is_known_to_tell_the_story():
    # no narrator in characters.json and no pov: every "said I" would be a false alarm
    anonymous = parse_characters({"characters": [{"name": "Odile", "voices": "Odile"}]})
    annotation = chapter(("Odile", "« Oui. » ", "répondis-je."))
    assert attribution_findings(annotation, anonymous, FR.speech_tags, {}, {}) == []
    inside = chapter(("Odile", "« Oui. » ", "répondis-je.", "Hugues"))
    found = attribution_findings(inside, CHARACTERS, FR.speech_tags, {}, {})
    assert [f.check for f in found] == ["first_person"]


def test_a_tag_in_a_pov_run_made_by_apply_carries_the_pov():
    from fullcast.annotation.apply import apply_decisions
    from fullcast.annotation.draft import draft_for_language

    draft = draft_for_language("Chapitre\n\n« Oui », répondis-je.\n", "fr")
    assert [s.listing_kind for s in draft.segments] == ["narr", "quote", "tag"]

    def found(voice):
        decisions = (
            f"draft\t{draft.digest}\n0001\tnarrator\tcalm\n0002\t{voice}\tcalm\n"
            "0003\tOdile\tcalm\t\t\tpov=Odile\n"
        )
        annotation = apply_decisions(draft, decisions)
        assert annotation.segments[2].pov == "Odile"
        return [f.check for f in check(annotation)]

    assert found("Odile") == []
    assert found("Hugues") == ["first_person"]


def test_a_shared_alias_names_none_of_its_owners_only():
    family = parse_characters(
        {
            "narrator": "Bastien",
            "characters": [
                {"name": "Bastien", "voices": "Bastien"},
                {"name": "Odile", "aliases": ["Valcourt"], "voices": "Odile"},
                {"name": "Hugues", "aliases": ["Valcourt"], "voices": "Hugues"},
            ],
        }
    )

    def found(voice):
        annotation = chapter((voice, "« Assez ! » ", "dit Valcourt."))
        return [f.check for f in attribution_findings(annotation, family, FR.speech_tags, {}, {})]

    assert found("Hugues") == [] and found("Odile") == []
    assert found("Bastien") == ["name"]


def test_a_gender_only_the_read_volumes_give_is_used_for_a_read_volume():
    # later volumes blur the tags under 80 %: the read volumes still say "f"
    found = check(chapter(("Odile", "« Oui. » ", "dit-il.")), genders={}, visible={"Odile": "f"})
    assert [(f.check, f.beyond) for f in found] == [("gender", False)]


def test_keys_ignore_punctuation_and_spacing():
    one = check(chapter(("Hugues", "« Assez ! » ", "s’écria Odile.")))
    two = check(chapter(("Hugues", "« Assez… »  ", "s’écria Odile,")))
    assert one[0].key == two[0].key


def test_a_common_word_written_like_a_capitalised_alias_is_not_a_name():
    # "le Héraut" names Hugues; "dit héraut" in lower case is a common word (a title used
    # as a form of address), not that name
    assert check(chapter(("Odile", "« Non. » ", "dit héraut, l'air las."))) == []
    found = check(chapter(("Odile", "« Non. » ", "dit le Héraut.")))
    assert codes(found) == [("name", "01/0001")]
