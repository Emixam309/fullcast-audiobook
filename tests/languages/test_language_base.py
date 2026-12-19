"""Rules shared by every language: tokens, sentences, prepare, syllables, chunks, sections.

Every sentence here is invented for the test.
"""

import re

import pytest

from fullcast.languages import LANGUAGES, Language, get_language
from fullcast.project import ConfigError

# One invented sentence per language, in its own script.
OWN_SCRIPT = {
    "ar": "ينام القط على السطح.",
    "my": "ကြောင်က အိပ်နေတယ်။",
    "zh": "小猫在屋顶上睡觉。",
    "da": "Katten sover på taget.",
    "nl": "De kat slaapt op het dak.",
    "en": "The cat sleeps on the roof.",
    "fi": "Kissa nukkuu katolla.",
    "fr": "Le chat dort sur le toit.",
    "de": "Die Katze schläft auf dem Dach.",
    "el": "Η γάτα κοιμάται στη στέγη.",
    "he": "החתול ישן על הגג.",
    "hi": "बिल्ली छत पर सो रही है।",
    "id": "Kucing itu tidur di atap.",
    "it": "Il gatto dorme sul tetto.",
    "ja": "猫が屋根で寝ている。",
    "km": "ឆ្មាដេកលើដំបូល។",
    "ko": "고양이가 지붕에서 잔다.",
    "lo": "ແມວນອນຢູ່ເທິງຫຼັງຄາ",
    "ms": "Kucing itu tidur di atas bumbung.",
    "no": "Katten sover på taket.",
    "pl": "Kot śpi na dachu.",
    "pt": "O gato dorme no telhado.",
    "ru": "Кошка спит на крыше.",
    "es": "El gato duerme en el tejado.",
    "sw": "Paka analala juu ya paa.",
    "sv": "Katten sover på taket.",
    "tl": "Natutulog ang pusa sa bubong.",
    "th": "แมวนอนบนหลังคา",
    "tr": "Kedi çatıda uyuyor.",
    "vi": "Con mèo ngủ trên mái nhà.",
}


def test_every_language_has_a_sample():
    assert set(OWN_SCRIPT) == set(LANGUAGES)


@pytest.mark.parametrize("code", sorted(LANGUAGES))
def test_no_language_returns_empty_tokens_for_its_own_script(code):
    lang = get_language(code)
    text = OWN_SCRIPT[code]
    assert lang.tokens(text)
    assert lang.prepare(text)
    assert lang.tokens(lang.prepare(text)) == lang.tokens(text)
    assert lang.sentences(text) == [text]
    assert lang.syllables(text) >= 1
    assert lang.max_chunk_chars > 0
    assert lang.whisper_code == code
    assert lang.code == code and lang.name == LANGUAGES[code]


def test_unknown_code_gives_the_project_loader_error():
    with pytest.raises(
        ConfigError, match=r"language 'xx' is not supported; expected one of: ar \(Arabic\)"
    ):
        get_language("xx")


def test_get_language_returns_a_language():
    assert isinstance(get_language("en"), Language)
    assert get_language("en") is get_language("en")


def test_spaced_is_false_only_for_scripts_written_without_spaces():
    unspaced = {code for code in LANGUAGES if not get_language(code).spaced}
    assert unspaced == {"zh", "ja", "th", "lo", "km", "my"}


# --- tokens ---------------------------------------------------------------------------------------


def test_tokens_casefold_and_split_on_punctuation():
    assert get_language("en").tokens("Don't STOP—the rain!") == ["don", "t", "stop", "the", "rain"]
    assert get_language("de").tokens("Die Straße, bitte.") == ["die", "strasse", "bitte"]
    assert get_language("ru").tokens("Ёлка, Дом!") == ["ёлка", "дом"]


def test_tokens_normalise_digits_of_other_scripts_to_ascii():
    assert get_language("ar").tokens("٣ قطط") == ["3", "قطط"]
    assert get_language("hi").tokens("२०२४ में") == ["2024", "में"]
    assert get_language("ja").tokens("１２匹") == ["12", "匹"]


def test_tokens_drop_arabic_harakat_and_tatweel():
    assert get_language("ar").tokens("ذَهَبَ الوَلَدُ") == ["ذهب", "الولد"]
    assert get_language("ar").tokens("كـتاب") == ["كتاب"]


def test_tokens_drop_hebrew_niqqud():
    assert get_language("he").tokens("שָׁלוֹם עוֹלָם") == ["שלום", "עולם"]


def test_tokens_keep_combining_marks_with_their_letter():
    assert get_language("hi").tokens("नमस्ते दुनिया") == ["नमस्ते", "दुनिया"]
    assert get_language("th").tokens("หลังคา") == ["ห", "ลั", "ง", "ค", "า"]


def test_tokens_one_per_character_for_unspaced_scripts_keeping_latin_words():
    assert get_language("ja").tokens("猫がVoxCPMで寝た。") == [
        "猫",
        "が",
        "voxcpm",
        "で",
        "寝",
        "た",
    ]
    assert get_language("zh").tokens("小猫睡觉") == ["小", "猫", "睡", "觉"]


def test_tokens_one_per_korean_syllable_block_keeping_latin_words():
    # Whisper's Korean spacing differs from the book's
    assert get_language("ko").tokens("고양이가 잔다.") == ["고", "양", "이", "가", "잔", "다"]
    assert get_language("ko").tokens("고양이 VoxCPM 12") == ["고", "양", "이", "voxcpm", "12"]


def test_tokens_normalise_composed_and_decomposed_forms_alike():
    assert get_language("vi").tokens("nga\u0300y") == get_language("vi").tokens("ngày")


# --- sentences ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "text", "expected"),
    [
        ("en", 'He said "Stop." Then he left.', ['He said "Stop."', "Then he left."]),
        ("en", "It costs 3.5 coins. Fine.", ["It costs 3.5 coins.", "Fine."]),
        (
            "fr",
            "« Tu viens ? » demanda-t-il. Il partit.",
            ["« Tu viens ? » demanda-t-il.", "Il partit."],
        ),
        ("fr", "« Oui. » Puis il partit.", ["« Oui. »", "Puis il partit."]),
        ("fr", "Je… je ne sais pas.", ["Je… je ne sais pas."]),
        ("de", "„Komm her!“ Er lachte.", ["„Komm her!“", "Er lachte."]),
        ("ru", "Он ушёл. Она осталась.", ["Он ушёл.", "Она осталась."]),
        ("ar", "هل أنت هنا؟ نعم.", ["هل أنت هنا؟", "نعم."]),
        ("hi", "मैं घर गया। वह सो रहा था।", ["मैं घर गया।", "वह सो रहा था।"]),
        (
            "ja",
            "雨が降った。「行こう！」彼女は笑った。",
            ["雨が降った。", "「行こう！」", "彼女は笑った。"],
        ),
        ("zh", "下雨了。我们回家吧！", ["下雨了。", "我们回家吧！"]),
        ("ko", "비가 온다. 집에 가자!", ["비가 온다.", "집에 가자!"]),
        ("th", "ฝนตก แมวหลับ", ["ฝนตก", "แมวหลับ"]),
        ("el", "Πού πας; Στο σπίτι.", ["Πού πας;", "Στο σπίτι."]),
        ("el", "Πού πας\u037e Στο σπίτι.", ["Πού πας\u037e", "Στο σπίτι."]),
        ("km", "ភ្លៀងធ្លាក់។ ឆ្មាដេក។", ["ភ្លៀងធ្លាក់។", "ឆ្មាដេក។"]),
    ],
)
def test_sentences_split_on_the_ends_of_each_script(code, text, expected):
    assert get_language(code).sentences(text) == expected


@pytest.mark.parametrize("code", sorted(LANGUAGES))
def test_sentences_never_lose_a_character(code):
    text = f"  {OWN_SCRIPT[code]} « 12 » {OWN_SCRIPT[code]}\n\n{OWN_SCRIPT[code]}… ok?! "
    joined = "".join(get_language(code).sentences(text))
    assert re.sub(r"\s", "", joined) == re.sub(r"\s", "", text)


def test_sentences_of_empty_text():
    assert get_language("en").sentences("  ") == []


# --- prepare --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "text", "expected"),
    [
        ("en", "He said “wait” and left", 'He said "wait" and left.'),
        ("en", "Really ?", "Really?"),
        ("en", "— Come here", "Come here."),
        ("en", "The lamp went out,", "The lamp went out."),
        ("en", ", she said.", "she said."),
        ("en", "Hello ♪~", "Hello."),
        ("en", "Is it you; really?", "Is it you; really?"),
        ("de", "„Komm her“, sagte er", '"Komm her", sagte er.'),
        ("de", "Er rief »Halt« und lief", 'Er rief "Halt" und lief.'),
        ("ru", "«Иди сюда», — сказал он", '"Иди сюда", — сказал он.'),
        ("ar", "هل أنت هنا؟", "هل أنت هنا؟"),
        ("ar", "ذهبت إلى السوق،", "ذهبت إلى السوق."),
        ("hi", "मैं घर गया", "मैं घर गया।"),
        ("th", "แมวนอนบนหลังคา", "แมวนอนบนหลังคา"),
        ("ja", "「行こう」と言った", '"行こう"と言った。'),
        ("zh", "我们走吧，", "我们走吧。"),
        ("zh", "他说：“走吧。”", '他说："走吧。"'),
        ("ko", "그는 “가자”라고 했다", '그는 "가자"라고 했다.'),
        ("es", "¿Vienes?", "¿Vienes?"),
        ("es", "¡Vamos", "¡Vamos."),
        ("el", "Πού πας;", "Πού πας;"),
        ("sv", "”Kom hit” sa hon", '"Kom hit" sa hon.'),
        ("sv", "»Kom hit« sa hon, »nu«", '"Kom hit" sa hon, "nu"'),
        ("sv", "»Kom hit» sa hon, »nu»", '"Kom hit" sa hon, "nu"'),
        ("fi", "»Tule tänne« hän sanoi", '"Tule tänne" hän sanoi.'),
        ("hi", "मैं घर गया ।", "मैं घर गया।"),
        ("ar", "ذهبت ؛ ثم عدت", "ذهبت؛ ثم عدت."),
        ("my", "ကြောင် ။", "ကြောင်။"),
        ("km", "ឆ្មា ។", "ឆ្មា។"),
    ],
)
def test_prepare_base_rules(code, text, expected):
    assert get_language(code).prepare(text) == expected


@pytest.mark.parametrize(
    ("code", "text", "expected"),
    [
        # a speech tag ending on a semicolon or a colon was sent as "said she;." to the engine
        ("fr", "dit-elle ;", "dit-elle."),
        ("fr", "dit le garde :", "dit le garde."),
        ("en", "she said;", "she said."),
        ("en", "she said:", "she said."),
        ("en", "she said, ;", "she said."),
        ("de", "sagte sie:", "sagte sie."),
        ("ar", "قالت؛", "قالت."),
        ("zh", "他说：", "他说。"),
        ("zh", "他说；", "他说。"),
        ("ja", "と言った、", "と言った。"),
        # a mark that ends a sentence in the language stays as it is (a Greek question)
        ("el", "Πού πας;", "Πού πας;"),
    ],
)
def test_a_line_ending_on_a_pause_mark_ends_on_a_full_stop_alone(code, text, expected):
    prepared = get_language(code).prepare(text)
    assert prepared == expected


@pytest.mark.parametrize("code", ["en", "de", "es", "ru"])
def test_french_only_rules_do_not_apply_elsewhere(code):
    lang = get_language(code)
    assert lang.prepare("Mmh? Pff; ok") == "Mmh? Pff; ok."
    assert lang.prepare("T-tea") == "T-tea."


def test_prepare_returns_empty_when_nothing_is_left_to_say():
    assert get_language("en").prepare("… ♪") == ""
    assert get_language("ja").prepare("「……」") == ""


# --- syllables ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "text", "expected"),
    [
        ("en", "The cat sleeps", 3),
        ("de", "Die Katze schläft", 4),
        ("ru", "Кошка спит", 3),
        ("ja", "ねこがねた", 5),
        ("ja", "きょう", 2),
        ("zh", "小猫睡觉", 4),
        ("ko", "고양이가 잔다", 6),
        ("vi", "Con mèo ngủ", 3),
    ],
)
def test_syllables_estimate(code, text, expected):
    assert get_language(code).syllables(text) == expected


@pytest.mark.parametrize("code", sorted(LANGUAGES))
def test_syllables_at_least_one_for_non_empty_text(code):
    assert get_language(code).syllables("!") >= 1
    assert get_language(code).syllables(OWN_SCRIPT[code][:2]) >= 1


# --- chunk size -----------------------------------------------------------------------------------


def test_french_chunk_size_is_the_value_tuned_by_ear():
    assert get_language("fr").max_chunk_chars == 220


def test_chunk_size_is_smaller_for_dense_scripts():
    assert get_language("zh").max_chunk_chars < get_language("ja").max_chunk_chars
    assert get_language("ja").max_chunk_chars < get_language("en").max_chunk_chars


# --- skipped sections -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "title"),
    [
        ("en", "Contents"),
        ("en", "TABLE OF CONTENTS"),
        ("en", "Copyright"),
        ("en", "Acknowledgments"),
        ("en", "About the Author"),
        ("fr", "Table des matières"),
        ("fr", "Remerciements"),
        ("fr", "À propos de l’auteur"),
        ("fr", "Copyright"),
        ("de", "Inhaltsverzeichnis"),
        ("ja", "目次"),
        ("zh", "目录"),
        ("tr", "İÇİNDEKİLER"),
        ("lo", "Copyright"),
    ],
)
def test_front_and_back_matter_is_skipped(code, title):
    assert get_language(code).is_skipped_section(title)


@pytest.mark.parametrize(
    ("code", "title"),
    [
        ("en", "The Contents of the Box"),
        ("en", "Prologue"),
        ("en", "Epilogue"),
        ("en", "Chapter 1: Copyright Law"),
        ("fr", "Les remerciements du roi"),
        ("fr", "Préface"),
    ],
)
def test_story_titles_are_kept(code, title):
    assert not get_language(code).is_skipped_section(title)


QUOTE_MARKS = "«»“”„「」『』〝〞"


@pytest.mark.parametrize("code", sorted(LANGUAGES))
def test_no_quote_mark_survives_prepare(code):
    text = f"{OWN_SCRIPT[code]} «a» “b” „c“ „d” 「e」 『f』 〝g〞 »h« ”i”"
    prepared = get_language(code).prepare(text)
    assert not any(mark in prepared for mark in QUOTE_MARKS)


@pytest.mark.parametrize(
    "text", ["‘We should go.’", "(He left without a word.)", "[It was over.]", "He said: “Go!”"]
)
def test_no_extra_stop_after_a_closed_sentence(text):
    prepared = get_language("en").prepare(text)
    assert not prepared.endswith((").", "].", "’.", '".'))


def test_french_keeps_its_stop_after_a_closing_bracket():
    assert get_language("fr").prepare("(Il partit sans un mot.)") == "(Il partit sans un mot.)."


def test_turkish_dotted_and_dotless_i_compare_alike():
    tr = get_language("tr")
    assert tr.tokens("İZMİR") == tr.tokens("izmir")
    assert tr.tokens("KIRMIZI") == tr.tokens("kırmızı")


@pytest.mark.parametrize(
    ("code", "text", "expected"),
    [
        ("ja", "3～5人が来た", "3から5人が来た。"),
        ("ja", "3〜5人が来た", "3から5人が来た。"),
        ("zh", "3~5个人来了", "3到5个人来了。"),
        ("ko", "3~5명이 왔다", "3~5명이 왔다."),
        ("en", "Read pages 10~20", "Read pages 10 to 20."),
        ("en", "Read pages 10 ~ 20", "Read pages 10 to 20."),
        ("en", "Hello~", "Hello."),
        ("en", "Hello ~ there", "Hello there."),
        ("ja", "ねえ～", "ねえ。"),
        ("en", "a~b", "a~b."),
    ],
)
def test_tildes_are_decorations_but_ranges_stay_readable(code, text, expected):
    assert get_language(code).prepare(text) == expected


@pytest.mark.parametrize(
    ("code", "text", "expected"),
    [
        ("es", "—Vamos ya", "Vamos ya."),
        ("ja", "――そうか", "そうか。"),
        ("en", "--Wait", "Wait."),
        ("en", "-5 degrees outside", "-5 degrees outside."),
        ("en", "–5 degrees outside", "–5 degrees outside."),
    ],
)
def test_leading_dialogue_dash_is_removed_even_when_glued(code, text, expected):
    assert get_language(code).prepare(text) == expected


@pytest.mark.parametrize(
    ("code", "text", "expected"),
    [
        ("es", "—Hola —dijo ella—. ¿Vienes?", "Hola, dijo ella. ¿Vienes?"),
        ("es", "—¿Vienes? —preguntó ella.", "¿Vienes? preguntó ella."),
        ("es", "—Espera —dijo él— y no te muevas.", "Espera, dijo él, y no te muevas."),
        ("pt", "—Olá —disse ele— e saiu.", "Olá, disse ele, e saiu."),
        ("pt", "—Vamos! —gritou ela.", "Vamos! gritou ela."),
    ],
)
def test_spanish_and_portuguese_incise_dashes_are_not_voiced(code, text, expected):
    assert get_language(code).prepare(text) == expected


@pytest.mark.parametrize(
    "code, text",
    [
        ("fr", "Je voulais crier « Assez ! » , mais je me tus."),
        ("fr", "Il hurla : Au feu ! ; personne ne bougea."),
        ("en", 'She whispered "Run!" , and we ran.'),
        ("en", "He waved (Look over there!) ) at nobody."),
        ("ja", "止まれ！、と彼は叫んだ。"),
        ("zh", "停下！，他喊道。"),
        ("ar", "توقف! ، صاح الحارس."),
    ],
)
def test_a_sentence_never_starts_with_a_comma_or_a_closing_mark(code, text):
    # pieces of one voice joined in one take can leave "! , but": a comma never starts a
    # sentence, and a take cut there started with it
    assert get_language(code).sentences(text) == [text]
