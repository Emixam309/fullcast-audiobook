"""``music_api.library_view`` is a filter by convention: route by route, nothing of a track but
its id leaves the server unless the titles rule lets its title show, and never its path, its
file or folder name, the text of its sheet or a plan's ``why``."""

from __future__ import annotations

import json

import pytest
from music_ui_builder import open_request, post, sheet
from request_builder import made_before_the_boundary
from transition_builder import transition_spec
from ui_client import call

from fullcast.music import paths
from fullcast.music.settings import DEFAULT_SETTINGS
from fullcast.review.requests import RequestStore
from fullcast.ui import music_api
from music_builder import cue, plan_data, write_decoded, write_plan, write_settings

# one witness word per thing that must not leak
TITLES = {"t0001": "Quokkatitle", "t0002": "Wombattitle"}
ENTRY = "wallabycoll"  # the [[tracks]] entry above the folder of both tracks: never shown
COLLECTION = "bilbyfolder"  # that folder: shown when both titles are
HIDDEN = ["numbatfile", ENTRY, "dingopath", "emusheet", "possumnote", "kiwiwhy",
          "dugongalbum"]  # fmt: skip


def write_library(project) -> None:
    tracks = []
    for number, (track_id, title) in enumerate(TITLES.items(), 1):
        tracks.append({
            "id": track_id, "name": f"numbatfile{number}.flac", "folder": "bilbyfolder",
            "title": title, "album": "dugongalbum",
            "files": [{"path": f"D:/dingopath/{ENTRY}/{COLLECTION}/numbatfile{number}.flac",
                       "sha256": f"{number}" * 64, "size": 10}],
            "seconds": 60.0,
            "decoded": {"rate": 48000, "channels": 2, "bits": 16, "samples": 48000,
                        "pcm_sha256": "d" * 64},
        })  # fmt: skip
    settings = paths.settings_path(project)
    entry = f'\n[[tracks]]\npath = "D:/dingopath/{ENTRY}"\n'
    settings.write_text(settings.read_text("utf-8") + entry, "utf-8")
    path = paths.library_path(project)
    path.write_text(json.dumps({"format": 1, "next": 3, "tracks": tracks}), encoding="utf-8")
    write_decoded(project, *TITLES)
    for track_id in TITLES:
        sheet(project, track_id, description="emusheet", notes="possumnote")
    write_plan(project, plan_data(cue(why="kiwiwhy")))
    write_plan(project, plan_data(cue(why="kiwiwhy"), volume="vol05", chapter="03"), "vol05",
               "03")  # fmt: skip
    open_request(project, "t0001", ["x00041"])
    open_request(project, "t0002", ["x00042"])


def everything(server, monkeypatch) -> str:
    monkeypatch.setattr(music_api.jobs, "start", lambda *a, **k: "id")
    said = [call(server, "/api/music/library").body.decode("utf-8"),
            call(server, "/api/music/to-listen").body.decode("utf-8"),
            post(server, "/api/music/record", {}).body.decode("utf-8")]  # fmt: skip
    return "\n".join(said)


def no_boundary(project) -> None:
    config = project.config_path
    config.write_text(config.read_text("utf-8").replace('read_up_to = "vol02"', ""), "utf-8")


@pytest.mark.parametrize("shown", ["[]", '["t0001"]', '"all"', None])
def test_nothing_of_a_track_leaks_but_what_the_titles_rule_allows(server, project, monkeypatch,
                                                                   shown):  # fmt: skip
    if shown is None:
        write_settings(project)
        no_boundary(project)
    else:
        write_settings(project, DEFAULT_SETTINGS.replace("shown = []", f"shown = {shown}"))
    write_library(project)
    text = everything(server, monkeypatch)
    for word in HIDDEN:
        assert word not in text, word
    wanted = {"[]": [], '["t0001"]': ["t0001"]}.get(shown, list(TITLES))
    for track_id, title in TITLES.items():
        assert (title in text) is (track_id in wanted), (shown, title)
    library = json.loads(text.split("\n")[0])
    labels = {t["id"]: t["label"] for t in library["tracks"]}
    assert labels == {i: (TITLES[i] if i in wanted else i) for i in TITLES}
    # the collection is named only when every one of its tracks may show its title
    named = len(wanted) == len(TITLES)
    assert (COLLECTION in text) is named, shown
    assert [t["collection"] for t in library["tracks"]] == [1, 1]
    assert library["collections"] == [{"number": 1, "label": COLLECTION if named else None}]


# a collection is a folder that directly holds files: the declared entries in their order, the
# folders of one by name in natural order; a track is listed once, under its first file there
FOLDERS = {
    "t0001": ["D:/racks/shelf/Album 10/one.flac"],
    "t0002": ["D:/racks/shelf/Album 2/two.flac"],
    "t0003": ["D:/racks/shelf/Box set/Disc 2/three.flac", "D:/racks/shelf/Album 2/three.flac"],
    "t0004": ["D:/racks/shelf/four.flac"],
    "t0005": ["D:/loose/five.flac", "D:/racks/Crate/Album 2/five.flac"],
    "t0006": ["D:/loose/six.flac"],
    "t0007": ["D:/RACKS/Shelf/album 2/seven.flac"],
}


@pytest.mark.parametrize("shown", ['"all"', '["t0001", "t0002", "t0003", "t0004"]'])
def test_a_collection_is_a_folder_that_holds_files(server, project, shown):
    write_settings(project, DEFAULT_SETTINGS.replace("shown = []", f"shown = {shown}"))
    tracks = [
        {"id": track_id, "name": "a.flac", "folder": "f", "title": "", "album": "",
         "files": [{"path": path, "sha256": f"{number}{index}" * 32, "size": 10}
                   for index, path in enumerate(files)],
         "seconds": 60.0}
        for number, (track_id, files) in enumerate(FOLDERS.items(), 1)
    ]  # fmt: skip
    settings = paths.settings_path(project)
    entries = "".join(f'\n[[tracks]]\npath = "D:/racks/{n}"\n' for n in ("shelf", "Crate"))
    settings.write_text(settings.read_text("utf-8") + entries, "utf-8")
    library = {"format": 1, "next": 8, "tracks": tracks}
    paths.library_path(project).write_text(json.dumps(library), encoding="utf-8")

    reply = call(server, "/api/music/library")
    seen = reply.json()
    assert reply.status == 200, seen

    names = ["Album 2", "Album 10", "Box set / Disc 2", "shelf", "Album 2"]
    if shown != '"all"':  # t0005 and t0007 keep their folders unnamed
        names[0] = names[4] = None
    assert seen["collections"] == [{"number": n, "label": name} for n, name in enumerate(names, 1)]
    assert {t["id"]: t["collection"] for t in seen["tracks"]} == {
        "t0001": 2,
        "t0002": 1,
        "t0003": 3,
        "t0004": 4,
        "t0005": 5,
        "t0006": 0,
        "t0007": 1,
    }
    assert [t["id"] for t in seen["tracks"]] == list(FOLDERS)


def test_a_transition_request_past_the_boundary_is_left_out(server, project, monkeypatch):
    """A request of a volume past ``read_up_to`` (not anonymous, left by a boundary moved
    since) never reaches the Music tab: neither its id nor its items in
    ``/api/music/to-listen``, nor a count in the library; the Requests tab counts it only."""
    write_settings(project)
    write_library(project)
    spec = transition_spec(project.root, volume="vol05", sound="x00043")
    spec.update(anonymous=False, title="Transitions of t0001")
    spec["items"][0].update(id="x00043", transition="x00043")
    spec["items"][0]["variants"][0].update(label="t0001", audio="build/music/listen/x00043.flac")
    hidden = made_before_the_boundary(project, spec)
    assert RequestStore(project).is_hidden(hidden)
    to_listen = call(server, "/api/music/to-listen").body.decode("utf-8")
    assert hidden not in to_listen and "x00043" not in to_listen
    assert len(json.loads(to_listen)["tracks"]) == 2  # the two open requests of vol01
    library = json.loads(call(server, "/api/music/library").body.decode("utf-8"))
    assert {t["id"]: t["to_listen"] for t in library["tracks"]} == {"t0001": 1, "t0002": 1}
    assert call(server, "/api/requests").json()["hidden"] == {"count": 1, "open": 1}


# -- the Volume part: a plan's reason, a cue's name and a plan's notes never leave; past the
# boundary, counts only ----------------------------------------------------------------------

PLAN_WORDS = ["kiwiwhy", "quollcue", "possumplan"]


def write_volume_plans(project) -> None:
    from music_builder import write_annotation

    for volume, chapter in (("vol01", "07"), ("vol05", "03")):
        write_annotation(project, ["0001", "0002"], volume, chapter, text="Quokkatitle said")
        data = plan_data(cue("quollcue", why="kiwiwhy"), volume=volume, chapter=chapter,
                         notes="possumplan")  # fmt: skip
        write_plan(project, data, volume, chapter)
        extract = paths.relisten_dir(project, volume, chapter) / "001-entry.flac"
        extract.parent.mkdir(parents=True, exist_ok=True)
        extract.write_bytes(b"fLaC")


@pytest.mark.parametrize("shown", ["[]", '["t0001"]', '"all"', None])
def test_the_volume_part_shows_labels_by_the_titles_rule_and_numbers_past_the_boundary(
    server, project, monkeypatch, shown
):
    if shown is None:
        write_settings(project)
        no_boundary(project)
    else:
        write_settings(project, DEFAULT_SETTINGS.replace("shown = []", f"shown = {shown}"))
    write_library(project)
    write_volume_plans(project)
    monkeypatch.setattr(music_api.jobs, "start", lambda *a, **k: "id")
    read = call(server, "/api/volumes/vol01/music").body.decode("utf-8")
    beyond = call(server, "/api/volumes/vol05/music").body.decode("utf-8")
    started = post(server, "/api/volumes/vol05/music/render", {"chapter": "03"})
    text = "\n".join([read, beyond, started.body.decode("utf-8")])
    for word in [*HIDDEN, *PLAN_WORDS]:
        assert word not in text, word
    cues = json.loads(read)["chapters"][0]["cues"]
    wanted = shown in ('["t0001"]', '"all"', None)
    assert cues[0]["label"] == ("Quokkatitle" if wanted else "t0001")
    if shown is None:  # no boundary: vol05 is read like any other
        assert json.loads(beyond)["restricted"] is False
        return
    for word in ("Quokkatitle", "t0001", "001-entry", "track_end"):
        assert word not in beyond, word
    assert json.loads(beyond) == {"chapters": 1, "bookends": 0, "plans": 1, "mixed": 0,
                                  "fresh": 0, "volume": "vol05", "restricted": True}  # fmt: skip
