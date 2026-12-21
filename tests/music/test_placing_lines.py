"""``placing.place_lines``: where the lines of an opening or an ending fall in its track."""

from fullcast.music.placing import (
    ENDING_LEAD,
    LINE_MARGIN,
    OPENING_DEFAULT,
    RATE,
    Take,
    Voice,
    held_takes,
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


def test_lines_held_together_go_whole_in_one_passage():
    voice = lines(3.0, 2.0, 2.0, 2.0, 3.0)
    free = [(0, 9 * S), (30 * S, 40 * S), (90 * S, 100 * S)]
    placed = place_lines("ending", voice, [S] * 4 + [0], 102 * S, free, together=(1, 3))
    block = 30 * S + LINE_MARGIN  # 8 s with its pauses: not in what the first passage has left
    assert placed.starts == (ENDING_LEAD, block, block + 3 * S, block + 6 * S,
                             100 * S - LINE_MARGIN - 3 * S)  # fmt: skip
    alone = place_lines("ending", voice, [S] * 4 + [0], 102 * S, free)
    assert alone.starts[1] == ENDING_LEAD + 4 * S  # else parted by the singing


def test_lines_held_together_that_no_passage_holds_join_the_last_block():
    voice = lines(3.0, 2.0, 2.0, 2.0, 3.0)
    free = [(0, 9 * S), (30 * S, 36 * S), (90 * S, 100 * S)]
    placed = place_lines("ending", voice, [S] * 4 + [0], 102 * S, free, together=(1, 3))
    first = 100 * S - LINE_MARGIN - 12 * S  # 2 + 1 + 2 + 1 + 2 + 1 + 3
    assert placed.starts == (ENDING_LEAD, first, first + 3 * S, first + 6 * S, first + 9 * S)


def test_a_group_past_the_lines_is_ignored():
    voice, free = lines(3.0, 2.0), [(0, 9 * S), (30 * S, 40 * S)]
    usual = place_lines("ending", voice, [S, 0], 60 * S, free)
    assert place_lines("ending", voice, [S, 0], 60 * S, free, together=(1, 2)) == usual


def test_the_takes_of_the_lines_held_together():
    takes = [Take(i * S, i * S + 1, (ident,)) for i, ident in enumerate("abbcd")]
    voice = Voice(9 * S, tuple(takes))  # the second line, too long, is cut in two takes
    assert held_takes(voice, [1, 2]) == (1, 3)
    assert held_takes(voice, [2, 3]) == (3, 4)
    assert held_takes(voice, [2, 4]) is None and held_takes(voice, None) is None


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
