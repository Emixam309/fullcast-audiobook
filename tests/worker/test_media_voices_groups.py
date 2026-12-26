"""The media_voices op in mode groups: voices nobody is named for, clustered by likeness."""

import io
import json

import numpy as np
import pytest

from fullcast.worker import media_voices
from fullcast.worker.main import Channel, RequestContext, Worker
from fullcast.worker.protocol import MediaVoicesParams, VoiceClip, VoicesDone, VoicesItem, from_dict

OUT = "build/media/dubs/dub/groups.json"
LINK = 0.45


class Sink(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


@pytest.fixture
def worker(tmp_path):
    sink = Sink()
    yield Worker(Channel(io.BytesIO(), sink), {}, root=tmp_path), sink


BASES, _ = np.linalg.qr(np.random.default_rng(0).normal(size=(64, 6)))
BASES = BASES.T  # well-separated voice directions


def write_media_item(tmp_path, name: str, per_voice: int, seed: int, voices=(0, 1, 2)):
    """Clips of three voices in one media item; one ``.npz`` per media item."""
    rng = np.random.default_rng(seed)
    embeddings = f"build/media/sources/src/{name}/emb.npz"
    prints, clips = {}, []
    for voice in voices:
        for k in range(per_voice):
            cid = f"src_{name}_{voice}{k:06d}"
            prints[cid] = BASES[voice] + 0.05 * rng.normal(size=64)
            clips.append(VoiceClip(cid, embeddings, f"src:{name}", -20.0, 200.0, 1500.0))
    path = tmp_path / embeddings
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, **prints)
    return clips


def run(worker, *items: VoicesItem) -> list[dict]:
    w, sink = worker
    media_voices.media_voices(RequestContext(w, "r1"), MediaVoicesParams(items, 0.6, 0.5, 0.25))
    return sink.messages()


def groups_item(
    clips,
    loose=(),
    known="",
    link=LINK,
    name="dub",
    loose_link=LINK,
    min_group_units=1,
    centre_link=LINK,
) -> VoicesItem:
    return VoicesItem(
        name, "groups", tuple(clips), OUT, known=known, link=link, loose=tuple(loose),
        loose_link=loose_link, min_group_units=min_group_units, centre_link=centre_link,
    )  # fmt: skip


def test_three_unnamed_voices_give_three_groups_and_loose_clips_attach(worker, tmp_path):
    clips = write_media_item(tmp_path, "e01", 4, 1) + write_media_item(tmp_path, "e02", 3, 2)
    short = write_media_item(tmp_path, "e03", 1, 3, voices=(1, 3))  # voice 3 is nobody's
    messages = run(worker, groups_item(clips, loose=short))
    done = [from_dict(VoicesDone, m["data"]) for m in messages if m["type"] == "result"]
    assert done == [VoicesDone(OUT, len(clips), 3)]
    record = json.loads((tmp_path / OUT).read_text(encoding="utf-8"))
    assert record["format"] == 1 and len(record["clusters"]) == 3
    by_voice = {c["clips"][0].split("_")[2][0]: c for c in record["clusters"]}
    assert set(by_voice) == {"0", "1", "2"}
    for voice, cluster in by_voice.items():
        assert {cid.split("_")[2][0] for cid in cluster["clips"]} == {voice}
        assert cluster["media_items"] == {"src:e01": 4, "src:e02": 3}
        assert len(cluster["distances"]) == 7 and max(cluster["distances"]) < LINK
        assert cluster["nearest"] == []
    assert by_voice["1"]["loose"] == [short[0].id]
    assert not by_voice["0"]["loose"] and not by_voice["2"]["loose"]
    assert not list(tmp_path.rglob("*.part"))


def test_each_group_lists_its_two_nearest_known_centres(worker, tmp_path):
    clips = write_media_item(tmp_path, "e01", 4, 1)
    known = {"group-0007": BASES[0].tolist(), "group-0009": BASES[1].tolist()}
    (tmp_path / "media").mkdir()
    (tmp_path / "media" / "known.json").write_text(json.dumps(known), encoding="utf-8")
    run(worker, groups_item(clips, known="media/known.json"))
    record = json.loads((tmp_path / OUT).read_text(encoding="utf-8"))
    for cluster in record["clusters"]:
        assert len(cluster["nearest"]) == 2
        assert cluster["nearest"][0][1] <= cluster["nearest"][1][1]
    first = {c["clips"][0][8]: c["nearest"][0][0] for c in record["clusters"]}
    assert first["0"] == "group-0007" and first["1"] == "group-0009"


def test_a_missing_prints_file_fails_its_item_alone(worker, tmp_path):
    clips = write_media_item(tmp_path, "e01", 2, 1)
    gone = [VoiceClip("x", "build/media/gone.npz", "src:e09", -20.0, 200.0, 1500.0)]
    messages = run(worker, groups_item(gone, name="lost"), groups_item(clips))
    assert {m["item"]: m["code"] for m in messages if m["type"] == "item_error"} == {
        "lost": "missing_file"
    }
    assert [m["item"] for m in messages if m["type"] == "result"] == ["dub"]


def test_groups_with_a_link_of_zero_are_refused(worker, tmp_path):
    clips = write_media_item(tmp_path, "e01", 2, 1)
    messages = run(worker, groups_item(clips, link=0.0))
    assert [m["code"] for m in messages if m["type"] == "item_error"] == ["bad_request"]
    assert not (tmp_path / OUT).exists()


def write_vectors(tmp_path, name: str, vectors: dict[str, np.ndarray]) -> list[VoiceClip]:
    """One clip per vector of ``vectors``, by clip id."""
    embeddings = f"build/media/sources/src/{name}/emb.npz"
    path = tmp_path / embeddings
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, **vectors)
    return [VoiceClip(i, embeddings, f"src:{name}", -20.0, 200.0, 1500.0) for i in vectors]


def away(voice: int, other: int, distance: float) -> np.ndarray:
    """A vector at ``distance`` (cosine) of the direction of ``voice``."""
    near = 1.0 - distance
    return near * BASES[voice] + np.sqrt(1.0 - near**2) * BASES[other]


def clusters(tmp_path) -> list[dict]:
    return json.loads((tmp_path / OUT).read_text(encoding="utf-8"))["clusters"]


def test_long_outliers_and_short_units_found_no_group_they_are_attached_or_left_out(
    worker, tmp_path
):
    long = write_media_item(tmp_path, "e01", 4, 1)
    outliers = write_vectors(tmp_path, "e02", {"near": away(1, 3, 0.62), "far": away(2, 4, 0.85)})
    short = write_media_item(tmp_path, "e03", 4, 2, voices=(0,))
    item = groups_item(long + outliers, loose=short, link=0.55, loose_link=0.70, min_group_units=3)
    messages = run(worker, item)
    done = [from_dict(VoicesDone, m["data"]) for m in messages if m["type"] == "result"]
    assert done == [VoicesDone(OUT, len(long) + 2, 3)]
    by_voice = {c["clips"][0].split("_")[2][0]: c for c in clusters(tmp_path)}
    assert set(by_voice) == {"0", "1", "2"}
    assert all(len(c["clips"]) == 4 for c in by_voice.values())
    assert by_voice["0"]["loose"] == [c.id for c in short]
    assert by_voice["1"]["loose"] == ["near"]
    assert by_voice["2"]["loose"] == []  # "far" is over loose_link


@pytest.mark.parametrize(("smallest", "sizes"), [(3, [4]), (2, [4, 2])])
def test_a_group_under_min_group_units_is_dissolved(worker, tmp_path, smallest, sizes):
    long = write_media_item(tmp_path, "e01", 4, 1, voices=(0,))
    pair = write_media_item(tmp_path, "e01b", 2, 2, voices=(1,))
    run(worker, groups_item(long + pair, min_group_units=smallest))
    assert [len(c["clips"]) for c in clusters(tmp_path)] == sizes
    assert all(c["loose"] == [] for c in clusters(tmp_path))


def test_the_size_of_a_group_counts_the_units_of_every_media_item(worker, tmp_path):
    clips = write_media_item(tmp_path, "e01", 2, 1, voices=(0,)) + write_media_item(
        tmp_path, "e02", 1, 2, voices=(0,)
    )
    run(worker, groups_item(clips, min_group_units=3))
    assert [len(c["clips"]) for c in clusters(tmp_path)] == [3]


def test_when_no_group_is_left_every_unit_is_left_out_without_an_error(worker, tmp_path):
    clips = write_media_item(tmp_path, "e01", 1, 1)
    messages = run(worker, groups_item(clips, min_group_units=2))
    done = [from_dict(VoicesDone, m["data"]) for m in messages if m["type"] == "result"]
    assert done == [VoicesDone(OUT, 3, 0)]
    assert clusters(tmp_path) == []
    assert not [m for m in messages if m["type"] == "item_error"]


@pytest.mark.parametrize(
    "change", [{"loose_link": 0.0}, {"min_group_units": 0}, {"centre_link": 0.0}]
)
def test_groups_without_a_value_of_the_settings_are_refused(worker, tmp_path, change):
    clips = write_media_item(tmp_path, "e01", 2, 1)
    messages = run(worker, groups_item(clips, **change))
    assert [m["code"] for m in messages if m["type"] == "item_error"] == ["bad_request"]
    assert not (tmp_path / OUT).exists()


def spread_cluster(tmp_path, name: str, centre: np.ndarray, first: int) -> list[VoiceClip]:
    """Four clips around ``centre``, each 0.18 away from it in a direction of its own."""
    near = 0.82  # 0.18 away
    off = np.sqrt(1.0 - near**2)
    vectors = {
        f"{name}{k}": near * centre + sign * off * BASES[axis]
        for k, (sign, axis) in enumerate(((1, first), (-1, first), (1, first + 1), (-1, first + 1)))
    }
    return write_vectors(tmp_path, name, vectors)


@pytest.mark.parametrize(("centre_link", "sizes"), [(0.25, [4, 4]), (0.45, [8])])
def test_the_centres_of_groups_are_joined_under_a_threshold_of_their_own(
    worker, tmp_path, centre_link, sizes
):
    # two media items; their centres are 0.35 apart, their clips over ``link`` from each other
    one = spread_cluster(tmp_path, "one", BASES[0], 2)
    two = spread_cluster(tmp_path, "two", away(0, 1, 0.35), 4)
    run(worker, groups_item(one + two, link=0.55, centre_link=centre_link))
    assert [len(c["clips"]) for c in clusters(tmp_path)] == sizes


def test_one_voice_of_two_media_items_is_joined_by_its_centres(worker, tmp_path):
    one = spread_cluster(tmp_path, "one", BASES[0], 2)
    two = spread_cluster(tmp_path, "two", away(0, 1, 0.1), 4)
    run(worker, groups_item(one + two, link=0.55, centre_link=0.25))
    assert [c["media_items"] for c in clusters(tmp_path)] == [{"src:one": 4, "src:two": 4}]
