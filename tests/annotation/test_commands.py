import json
import re

from epub_builder import build_epub, page
from fullcast import cli

STORY_WORDS = ("Quillon", "Marrowfen", "lantern", "Odessa", "Velk")


def make_book(tmp_path):
    return build_epub(
        tmp_path / "book.epub",
        [
            (
                "c1.xhtml",
                page(
                    "<p>Quillon lit the lantern in Marrowfen.</p>"
                    "<p>“Odessa,” said Quillon. “Bring the Velk.”</p>"
                ),
            )
        ],
        nav_links=[("c1.xhtml", "Quillon Wakes")],
    )


def run(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out + out.err


def decisions_for(project, volume, listing):
    digest = re.search(r"^draft\t(\w+)$", listing, re.M).group(1)
    ids = dict(re.findall(r"^(\d{4})\t(\w+)\t", listing, re.M))
    lines = [f"draft\t{digest}"]
    for ident, kind in ids.items():
        if ident == "0001":
            lines.append(f"{ident}\tnarrator\tcalm")
        elif kind == "quote":
            lines.append(f"{ident}\tQuillon\tcalm")
    path = project.annotations_dir / volume / "01_decisions.tsv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def full_run(project, tmp_path, capsys, volume):
    root = str(project.root)
    outputs = []
    code, out = run(capsys, "import", str(make_book(tmp_path)), volume, "--project", root)
    assert code == 0, out
    outputs.append(out)
    code, out = run(capsys, "annotate", "draft", volume, "1", "--project", root)
    assert code == 0, out
    outputs.append(out)
    listing = (project.build_dir / "annotate" / volume / "01_draft.tsv").read_text("utf-8")
    decisions_for(project, volume, listing)
    code, out = run(capsys, "annotate", "apply", volume, "01", "--project", root)
    assert code == 0, out
    outputs.append(out)
    code, out = run(capsys, "annotate", "validate", volume, "01", "--project", root)
    outputs.append(out)
    return code, outputs


def test_commands_chain_from_epub_to_a_valid_annotation(project, tmp_path, capsys):
    code, outputs = full_run(project, tmp_path, capsys, "vol01")
    assert code == 0
    assert "0 error(s)" in outputs[-1]
    annotation = json.loads((project.annotations_dir / "vol01" / "01.json").read_text("utf-8"))
    assert {s["voice"] for s in annotation["segments"]} == {"narrator", "Quillon"}


def test_no_story_word_reaches_the_console_past_the_boundary(project, tmp_path, capsys):
    (project.annotations_dir / "vol05").mkdir(parents=True)
    code, outputs = full_run(project, tmp_path, capsys, "vol05")
    # break the annotation so that validate has story text to report
    path = project.annotations_dir / "vol05" / "01.json"
    path.write_text(path.read_text("utf-8").replace("lantern", "lamp"), "utf-8")
    code, out = run(capsys, "annotate", "validate", "vol05", "01", "--project", str(project.root))
    assert code == 1
    outputs.append(out)
    listing = (project.build_dir / "annotate" / "vol05" / "01_draft.tsv").read_text("utf-8")
    digest = re.search(r"^draft\t(\w+)$", listing, re.M).group(1)
    (project.annotations_dir / "vol05" / "01_decisions.tsv").write_text(
        f"draft\t{digest}\nsplit\t0002\tMarrowfen lantern\n", "utf-8"
    )
    code, out = run(capsys, "annotate", "apply", "vol05", "01", "--project", str(project.root))
    assert code == 1
    outputs.append(out)
    for out in outputs:
        for word in STORY_WORDS:
            assert word not in out, (word, out)
    assert "build/private/" in outputs[-1]


def test_apply_refuses_to_drop_review_changes_without_force(project, tmp_path, capsys):
    full_run(project, tmp_path, capsys, "vol01")
    folder = project.annotations_dir / "vol01"
    (folder / "01_review.tsv").write_text(
        "id\tfield\tbefore\tafter\treason\tstatus\n0001\tfamily\tcalm\tworry\tdark\taccepted\n",
        "utf-8",
    )
    root = str(project.root)
    code, out = run(capsys, "annotate", "review", "vol01", "01", "--project", root)
    assert code == 0 and "1 review change(s) applied" in out
    code, out = run(capsys, "annotate", "review", "vol01", "01", "--project", root)
    assert "0 review change(s) applied" in out
    code, out = run(capsys, "annotate", "apply", "vol01", "01", "--project", root)
    assert code == 1 and "--force" in out
    code, out = run(capsys, "annotate", "apply", "vol01", "01", "--project", root, "--force")
    assert code == 0


def test_refusal_whose_details_echo_the_message_still_renders(project, tmp_path, capsys):
    """A family typed 'tender' is a substring of the family list in the message."""
    full_run(project, tmp_path, capsys, "vol01")
    root = str(project.root)
    path = project.annotations_dir / "vol01" / "01_decisions.tsv"
    text = path.read_text("utf-8").replace("0001\tnarrator\tcalm", "0001\tnarrator\ttender")
    path.write_text(text + "tag\t0002\tnarr\n", "utf-8")
    code, out = run(capsys, "annotate", "apply", "vol01", "01", "--project", root)
    assert code == 1
    assert "bad_family" in out and "Traceback" not in out


def test_misplaced_story_words_in_an_id_column_stay_hidden(project, tmp_path, capsys):
    (project.annotations_dir / "vol05").mkdir(parents=True)
    full_run(project, tmp_path, capsys, "vol05")
    root = str(project.root)
    path = project.annotations_dir / "vol05" / "01_decisions.tsv"
    path.write_text(path.read_text("utf-8") + "split\tMarrowfen lantern\t0002\n", "utf-8")
    code, out = run(capsys, "annotate", "apply", "vol05", "01", "--project", root)
    assert code == 1 and "Marrowfen" not in out
    path.write_text(path.read_text("utf-8").replace("split\tMarrowfen lantern\t0002\n", ""))
    run(capsys, "annotate", "apply", "vol05", "01", "--project", root)
    (project.annotations_dir / "vol05" / "01_review.tsv").write_text(
        "id\tfield\tbefore\tafter\treason\tstatus\nMarrowfen\tvoice\ta\tb\tc\taccepted\n", "utf-8"
    )
    code, out = run(capsys, "annotate", "review", "vol05", "01", "--project", root)
    assert code == 1 and "Marrowfen" not in out
