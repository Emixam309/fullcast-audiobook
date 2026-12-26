import json
import re
from pathlib import Path

from cast_builder import seg
from fullcast.casting.cast import Cast
from fullcast.casting.resolve import resolve

DOC = Path(__file__).resolve().parents[2] / "skills" / "reference" / "casting.md"


def test_examples_of_the_casting_page_load_and_resolve(project):
    text = DOC.read_text(encoding="utf-8")
    characters, cast = (json.loads(b) for b in re.findall(r"```json\n(.*?)```", text, re.S))
    tsv = re.search(r"```\n(# nuance.*?)```", text, re.S).group(1)
    (project.root / "characters.json").write_text(json.dumps(characters), "utf-8")
    (project.root / "cast.json").write_text(json.dumps(cast), "utf-8")
    (project.root / "nuances.tsv").write_text(tsv, "utf-8")
    loaded = Cast.load(project, "vol05")
    assert resolve(seg(family="anger"), loaded).ref.name == "anger-hoarse.wav"
    assert resolve(seg(family="tension"), loaded).fallback is True
    assert resolve(seg(family="joy", nuance="quiet grief"), loaded).key == "grave"
    assert Cast.load(project, "vol02").voice_name("Ilse") == "Ilse (child)"
