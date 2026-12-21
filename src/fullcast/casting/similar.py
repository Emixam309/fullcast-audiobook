"""The voices of the cast too close to each other (``fullcast cast check --similar``).

A listener may take one voice for another when their timbres are close. Only the voices that
read a line of the volume are compared, and voices with the same recordings are one. Each
voice's centre is the one the take check compares with (``quality.judge.voice_profile``): the
mean of the normalised ECAPA embeddings of its references. The pairs of centres whose cosine
similarity goes over ``[engine] similar_voices`` are listed, closest first, with the similarity
of each of their references to both centres: a reference nearer the other voice's centre is the
first to replace. The embeddings come from the worker (``embed``); the rest is standard library
only.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import Any

# Default of ``[engine] similar_voices``. Provisional: set from one real cast, where the pairs
# of different recordings were 644 over 0.4, 33 over 0.7 and 10 over 0.8. The list is one of
# candidates to listen to, closest first.
SIMILAR = 0.7

Vector = Sequence[float]


@dataclass(frozen=True)
class RefSimilarity:
    """A reference of ``voice``, its similarity to its own centre and to the other voice's."""

    voice: str
    path: Path
    own: float
    other: float

    @property
    def misplaced(self) -> bool:
        return self.other > self.own


@dataclass(frozen=True)
class ClosePair:
    first: str
    second: str
    similarity: float  # cosine, between the two centres
    refs: tuple[RefSimilarity, ...]


@dataclass(frozen=True)
class Similar:
    pairs: tuple[ClosePair, ...]  # closest first
    compared: int  # voices with a centre
    shared: int  # of those, voices whose recordings are another's too
    speaking: int  # voices of the cast that read a line of the volume
    # name in ``ClosePair`` (or in ``left_out``) -> the voices it stands for
    members: Mapping[str, tuple[str, ...]]
    left_out: tuple[tuple[str, Path], ...]  # (name, reference) without an embedding


def _unit(vector: Vector) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector))
    return [x / norm for x in vector]


def _dot(a: Vector, b: Vector) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def centre(vectors: Sequence[Vector]) -> list[float]:
    """Unit-length mean of unit-length ``vectors`` (as ``quality.voice_drift.centre``)."""
    return _unit([sum(values) / len(vectors) for values in zip(*vectors, strict=True)])


def close_pairs(voices: Mapping[str, Mapping[Path, Vector]], limit: float) -> list[ClosePair]:
    """The pairs of ``voices`` (reference -> embedding) whose centres are more similar than
    ``limit``, closest first."""
    units = {name: {p: _unit(v) for p, v in refs.items()} for name, refs in voices.items() if refs}
    centres = {name: centre(list(refs.values())) for name, refs in units.items()}
    out = []
    for a, b in combinations(sorted(centres), 2):
        similarity = _dot(centres[a], centres[b])
        if similarity <= limit:
            continue
        refs = tuple(
            RefSimilarity(own, path, _dot(unit, centres[own]), _dot(unit, centres[other]))
            for own, other in ((a, b), (b, a))
            for path, unit in sorted(units[own].items())
        )
        out.append(ClosePair(a, b, similarity, refs))
    return sorted(out, key=lambda p: (-p.similarity, p.first, p.second))


def similar_voices(
    project: Any, volume: str, cast: Any, annotations: Iterable[Any], *, session: Any
) -> Similar:
    """Compare the voices of ``cast`` that read the lines of ``annotations`` (those of
    ``volume``), voices with the same set of references under one name, all the references
    embedded in one worker request."""
    from fullcast.casting.needs import speaking_voices  # needs imports project, which imports us

    speaking = speaking_voices(annotations, cast)
    same: dict[frozenset[Path], list[str]] = {}
    for name in sorted(speaking):
        paths = frozenset(cast.ref_path(r) for r in cast.voices[name].refs.values())
        same.setdefault(paths, []).append(name)
    members = {", ".join(names): tuple(names) for names in same.values()}
    files = {", ".join(names): sorted(paths) for paths, names in same.items()}
    every = sorted({f for paths in files.values() for f in paths if f.is_file()})
    vectors: dict[Path, Vector] = {}
    if every:
        root = Path(project.root).resolve()
        outside = [p for f in every if not (p := f.resolve()).is_relative_to(root)]
        with session(project, volume, outside=outside) as worker:
            for result in worker.embed(every):
                if result.ok:
                    vectors[Path(result.source)] = result.data.vector
    voices = {n: {f: vectors[f] for f in paths if f in vectors} for n, paths in files.items()}
    heard = [len(members[name]) for name, refs in voices.items() if refs]
    return Similar(
        pairs=tuple(close_pairs(voices, project.volume_settings(volume).similar_voices)),
        compared=sum(heard),
        shared=sum(n for n in heard if n > 1),
        speaking=len(speaking),
        members=members,
        left_out=tuple((n, f) for n, paths in files.items() for f in paths if f not in vectors),
    )
