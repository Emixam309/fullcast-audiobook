"""Language data and text rules: ``get_language(code)`` gives the rules of one language."""

from fullcast.languages.base import Language
from fullcast.languages.registry import LANGUAGES, describe_languages, get_language

__all__ = ["LANGUAGES", "Language", "describe_languages", "get_language"]
