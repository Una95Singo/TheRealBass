from pathlib import Path

import pytest

from bassbench.notation import Note, load_abc, parse_abc

HEAD = "X:1\nM:4/4\nL:1/16\nQ:1/4=100\nK:{k} clef=bass\n"
REPO = Path(__file__).resolve().parents[2]


def line(body, k="C", q="1/4=100"):
    return parse_abc(HEAD.format(k=k).replace("Q:1/4=100", f"Q:{q}") + body)


def test_written_pitch_sounds_an_octave_lower():
    got = line("E,,4 A,,4 D,4 G,4 |]")
    assert [n.pitch for n in got.notes] == [28, 33, 38, 43]
    assert line("B,,,16 |]").notes[0].pitch == 23


def test_ties_join_across_barlines_and_rests_leave_gaps():
    got = line("C,12 C,4- | C,4 z4 C,8 |]")
    assert [(n.start, n.dur) for n in got.notes] == [(0, 36), (36, 24), (72, 24)]


def test_accidentals_last_one_bar_in_one_octave():
    got = line("^F,,4 F,,4 F,4 F,,4 | F,,16 |]")
    assert [n.pitch for n in got.notes] == [30, 30, 41, 30, 29]


def test_accidental_carries_over_a_tied_barline():
    got = line("C,8 ^F,8- | F,16 |]")
    assert [(n.pitch, n.dur) for n in got.notes] == [(36, 24), (42, 72)]


def test_key_signature():
    assert [n.pitch for n in line("F,,8 C,8 |]", k="D").notes] == [30, 37]
    assert line("B,,16 |]", k="Dm").notes[0].pitch == 34


def test_swing_puts_offbeats_on_the_triplet():
    got = line("C,2 C,2 C,4 C,8 |]", q='1/4=110 "swing 8ths"')
    assert [(n.start, n.dur) for n in got.notes] == [(0, 8), (8, 4), (12, 12), (24, 24)]


def test_marks():
    got = line('"Am"!style=x!A,,4 !slide!C,4 !~(!D,4!~)!E,4 |]')
    assert [(n.ghost, n.slide) for n in got.notes] == [(True, False), (False, False), (False, False), (False, True)]


@pytest.mark.parametrize("body", ["C,8 |]", "C,20 |]", "C,8 [CE]8 |]"])
def test_bad_input_is_refused(body):
    with pytest.raises(ValueError):
        line(body)


@pytest.mark.parametrize(
    "path",
    sorted((REPO / "bench/testset/lines").glob("*.abc")) + sorted((REPO / "gate1/keys").glob("*.abc")),
    ids=lambda p: p.stem,
)
def test_every_answer_key_reads(path):
    got = load_abc(path)
    assert got.bars in (8, 16)
    assert all(isinstance(n, Note) and 23 <= n.pitch <= 60 for n in got.notes)
    assert all(a.end <= b.start for a, b in zip(got.notes, got.notes[1:]))
