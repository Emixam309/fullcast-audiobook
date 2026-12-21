"""``placing.place_lines``: where the lines of an opening or an ending fall in its track."""

from fullcast.music.placing import (
    ENDING_LEAD,
    LINE_MARGIN,
    OPENING_DEFAULT,
    RATE,
    place_lines,
)

S = RATE


def lines(*seconds):
    """Lines of these lengths, one after the other in the voice chapter (0.5 s apart)."""
    found, at = [], 0
    for length in seconds:
        found.append((at, at + round(length * S)))
        at += round(length * S) + S // 2
    return found


def test_the_opening_line_held_by_the_passage_starts_at_its_start():
    placed = place_lines("opening", lines(3.0), [0], 60 * S, [(4 * S, 12 * S)])
    assert placed.starts == (4 * S,) and placed.overflow == 0


def test_never_before_one_second_into_the_track():
    placed = place_lines("opening", lines(3.0), [0], 60 * S, [(0, 12 * S)])
    assert placed.starts == (OPENING_DEFAULT,)


def test_an_opening_line_the_passage_cannot_hold_starts_one_second_in():
    placed = place_lines("opening", lines(15.0), [0], 60 * S, [(0, 12 * S)])
    assert placed.starts == (OPENING_DEFAULT,)
    assert place_lines("opening", lines(3.0), [0], 60 * S, []).starts == (OPENING_DEFAULT,)


def test_the_next_opening_lines_follow_with_the_assembly_pause():
    voice = lines(3.0, 2.0, 4.0)
    placed = place_lines("opening", voice, [S // 2, S, 0], 60 * S, [(0, 4 * S)])
    first = OPENING_DEFAULT
    second = first + 3 * S + S // 2
    assert placed.starts == (first, second, second + 2 * S + S)  # on the singing after 4 s


def test_the_ending_fills_the_passages_and_the_leftovers_end_with_the_last():
    voice = lines(3.0, 3.0, 3.0)
    free = [(5 * S, 9 * S), (30 * S, 34 * S)]
    placed = place_lines("ending", voice, [S, S, 0], 60 * S, free)
    first = 5 * S + LINE_MARGIN
    block = 34 * S - LINE_MARGIN - (3 * S + S + 3 * S)
    assert placed.starts == (first, block, block + 3 * S + S)
    assert first - 5 * S >= LINE_MARGIN and 9 * S - (first + 3 * S) >= LINE_MARGIN


def test_a_passage_without_room_for_the_margins_is_passed_by():
    free = [(5 * S, 8 * S + S // 2), (20 * S, 30 * S), (40 * S, 50 * S)]
    placed = place_lines("ending", lines(3.0), [0], 60 * S, free)
    assert placed.starts == (20 * S + LINE_MARGIN,)


def test_a_long_credit_list_ends_with_the_last_passage_instead_of_spilling_over():
    voice = lines(*[3.0] * 6)
    free = [(0, 8 * S), (95 * S, 110 * S)]
    placed = place_lines("ending", voice, [S] * 5 + [0], 112 * S, free)
    assert placed.starts[0] == ENDING_LEAD and placed.overflow == 0
    assert placed.starts[-1] + 3 * S == 110 * S - LINE_MARGIN


def test_the_opening_tries_the_next_passages_of_the_intro():
    placed = place_lines("opening", lines(3.0), [0], 60 * S, [(0, 2 * S), (10 * S, 20 * S)])
    assert placed.starts == (11 * S,)


def test_a_song_sung_from_its_start_has_its_announcement_one_second_in():
    placed = place_lines("opening", lines(3.0, 2.0), [S, 0], 120 * S, [(60 * S, 61 * S)])
    assert placed.starts == (OPENING_DEFAULT, OPENING_DEFAULT + 4 * S)


def test_a_line_past_the_end_of_the_track_is_counted():
    placed = place_lines("ending", lines(4.0, 4.0), [S, 0], 10 * S, [])
    assert placed.starts == (ENDING_LEAD, ENDING_LEAD + 5 * S) and placed.overflow == 1


def test_no_line_before_the_mix_starts():
    placed = place_lines("opening", lines(2.0), [0], 60 * S, [(0, 20 * S)], offset=10 * S)
    assert placed.starts[0] >= 10 * S
    placed = place_lines("ending", lines(2.0), [0], 60 * S, [(0, 20 * S)], offset=10 * S)
    assert placed.starts[0] >= 10 * S
