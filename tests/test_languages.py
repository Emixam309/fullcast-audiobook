from fullcast.languages.registry import LANGUAGES, describe_languages


def test_registry_has_the_thirty_languages():
    assert len(LANGUAGES) == 30
    assert LANGUAGES["fr"] == "French"
    assert LANGUAGES["zh"] == "Chinese"
    assert all(len(code) == 2 and code.islower() for code in LANGUAGES)


def test_describe_languages_lists_every_code():
    text = describe_languages()
    for code, name in LANGUAGES.items():
        assert f"{code} ({name})" in text
