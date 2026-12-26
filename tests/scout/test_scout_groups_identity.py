"""Who a group found is: the known group it keeps the number of, a new one, or a doubt."""

from __future__ import annotations

from fullcast.media.config import GroupSettings
from fullcast.scout.groups import Group, Match, identify, representatives

SETTINGS = GroupSettings()


def cluster(*clips: str, nearest=()):
    return {"centre": [1.0, 0.0], "clips": list(clips), "loose": [], "nearest": list(nearest)}


def test_a_group_near_one_known_centre_keeps_its_number_a_new_one_takes_a_new_one():
    known = {"group-0001": (1.0, 0.0), "group-0002": (0.0, 1.0)}
    found = [
        cluster("s_e01_0000100", nearest=[["group-0001", 0.05], ["group-0002", 0.9]]),
        cluster("s_e01_0000500", nearest=[["group-0001", 0.6], ["group-0002", 0.7]]),
    ]
    assert identify(found, known, [], set(), SETTINGS) == [
        Match(0, "group-0001", False),
        Match(1, None, False),
    ]


def test_a_group_sharing_most_of_its_clips_with_one_of_the_run_before_keeps_its_number():
    before = [Group("group-0003", (1.0, 0.0), ("a_e01_0000100", "a_e01_0000300"), {}, 2.0, ())]
    found = [cluster("a_e01_0000100", "a_e01_0000300", "a_e02_0000100")]
    assert identify(found, {}, before, set(), SETTINGS) == [Match(0, "group-0003", False)]


def test_a_named_group_with_no_group_near_or_with_two_is_doubtful():
    known = {"group-0001": (1.0, 0.0), "group-0002": (0.9, 0.1)}
    two_near = [cluster("s_e01_0000100", nearest=[["group-0001", 0.05], ["group-0002", 0.08]])]
    assert identify(two_near, known, [], {"group-0001"}, SETTINGS) == [
        Match(0, None, False),
        Match(-1, "group-0001", True),
    ]
    none_near = [cluster("s_e01_0000100", nearest=[["group-0001", 0.5]])]
    assert Match(-1, "group-0001", True) in identify(none_near, known, [], {"group-0001"}, SETTINGS)


def test_a_named_group_two_groups_take_is_doubtful_the_closer_keeps_it():
    known = {"group-0001": (1.0, 0.0)}
    found = [
        cluster("s_e01_0000100", nearest=[["group-0001", 0.2]]),
        cluster("s_e01_0000500", nearest=[["group-0001", 0.1]]),
    ]
    assert identify(found, known, [], {"group-0001"}, SETTINGS) == [
        Match(0, None, False),
        Match(1, "group-0001", True),
    ]


def test_representatives_come_from_readable_media_items_only_one_per_media_item_first():
    found = {
        "clips": ["s_e01_0000100", "s_e01_0000200", "s_e02_0000100", "s_e03_0000100"],
        "distances": [0.1, 0.05, 0.2, 0.01],
    }
    chosen = representatives(found, {"s:e01", "s:e02"}, 3)
    assert chosen == ("s_e01_0000200", "s_e02_0000100", "s_e01_0000100")
    assert not any("_e03_" in clip for clip in chosen)
