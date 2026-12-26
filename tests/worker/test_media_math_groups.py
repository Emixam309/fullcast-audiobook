"""Pure computations of mode groups: clustering, merging across media items, nearest, attaching."""

import numpy as np

from fullcast.worker import media_math

LINK = 0.45


def voices(count: int, seed: int = 0) -> np.ndarray:
    """``count`` well-separated voice directions (orthogonal ones)."""
    rng = np.random.default_rng(seed)
    basis, _ = np.linalg.qr(rng.normal(size=(64, count)))
    return basis.T


def around(base: np.ndarray, count: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return base + 0.05 * rng.normal(size=(count, len(base)))


def test_three_voices_over_two_media_items_give_three_groups():
    bases = voices(3)
    media_items = [np.concatenate([around(b, 4, 10 * e + k) for k, b in enumerate(bases)])
                for e in range(2)]  # fmt: skip
    centres = []
    for rows in media_items:
        labels = media_math.agglomerate(rows, LINK)
        assert labels.tolist() == [0] * 4 + [1] * 4 + [2] * 4
        found = media_math.centres_by(rows, labels.tolist())
        centres += [found[label] for label in sorted(found)]
    assert media_math.merge_across(np.stack(centres), LINK).tolist() == [0, 1, 2, 0, 1, 2]


def test_close_voices_merge_under_link_and_stay_apart_over_it():
    a, b = voices(2)
    near = np.stack([a, a + 0.3 * b])  # distance about 0.04
    assert media_math.agglomerate(near, LINK).tolist() == [0, 0]
    assert media_math.agglomerate(near, 0.01).tolist() == [0, 1]
    assert media_math.agglomerate(near[:1], LINK).tolist() == [0]


def test_the_input_order_does_not_change_the_partition():
    bases = voices(3)
    rows = np.concatenate([around(b, 5, k) for k, b in enumerate(bases)])
    labels = media_math.agglomerate(rows, LINK)
    order = np.random.default_rng(3).permutation(len(rows))
    shuffled = media_math.agglomerate(rows[order], LINK)
    same = {tuple(sorted(order[shuffled == g])) for g in np.unique(shuffled)}
    assert same == {tuple(np.flatnonzero(labels == g)) for g in np.unique(labels)}


def test_nearest_gives_the_closest_known_centres_in_order():
    a, b, c = voices(3)
    known = {"group-0002": b, "group-0001": a + 0.2 * b, "group-0003": c}
    found = media_math.nearest(a, known, 2)
    assert [name for name, _ in found] == ["group-0001", "group-0002"]
    assert found[0][1] < found[1][1]


def test_attach_loose_leaves_a_far_vector_out():
    a, b, c = voices(3)
    attached = media_math.attach_loose(np.stack([b + 0.05 * a, c]), np.stack([a, b]), LINK)
    assert attached.tolist() == [1, -1]
