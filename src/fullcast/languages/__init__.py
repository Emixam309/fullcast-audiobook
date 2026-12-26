"""Language data and text rules: ``get_language(code)`` gives the rules of one language,
``project_language(project)`` those of a project, with its settings."""

from fullcast.languages.base import Language
from fullcast.languages.registry import (
    LANGUAGES,
    describe_languages,
    get_language,
    project_language,
)

__all__ = ["LANGUAGES", "Language", "describe_languages", "get_language", "project_language"]
