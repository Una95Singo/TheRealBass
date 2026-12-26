from bassbench.notation import TPBAR, Line, Note, Transcription
from bassbench.score import bar_taps, score

REF = [Note(0, 12, 28), Note(12, 12, 31), Note(24, 24, 33)]


def judge(notes, conf=1.0, ref=REF, bars=1):
    return score(Line("t", 120, bars, ref), Transcription(notes, [conf] * bars))


def test_perfect():
    r = judge(REF).rates()
    assert r["onset_f1"] == r["pitch"] == r["octave"] == r["duration"] == r["bars_right"] == 1
    assert r["taps_per_16_bars"] == 0


def test_octave_error_is_not_a_pitch_error():
    r = judge([Note(0, 12, 40), *REF[1:]]).rates()
    assert r["pitch"] == 1
    assert r["octave"] == 2 / 3
    assert r["bars_right"] == 0


def test_wrong_duration_does_not_touch_onset_or_pitch():
    r = judge([Note(0, 6, 28), *REF[1:]]).rates()
    assert (r["onset_f1"], r["pitch"], r["duration"]) == (1, 1, 2 / 3)


def test_late_by_one_sixteenth_is_an_onset_error():
    s = judge([Note(3, 9, 28), *REF[1:]])
    assert (s.hit, s.ref, s.est) == (2, 3, 3)


def test_confident_and_wrong_is_counted_only_when_shown():
    wrong = [Note(3, 9, 28), *REF[1:]]
    assert judge(wrong, 0.9).bars_shown_wrong_rhythm == 1
    assert judge(wrong, 0.2).bars_shown_wrong_rhythm == 0


def test_unplucked_slides_are_scored_apart():
    ref = [Note(0, 24, 28), Note(24, 24, 31, slide=True)]
    s = judge([Note(0, 24, 28)], ref=ref)
    assert (s.ref, s.hit, s.slide_ref, s.slide_hit) == (1, 1, 1, 0)
    s = judge(ref, ref=ref)
    assert (s.est, s.hit, s.slide_hit) == (1, 1, 1)


def test_taps():
    assert bar_taps(REF, REF) == 0
    assert bar_taps(REF, [Note(0, 12, 40), *REF[1:]]) == 2  # select, octave down
    assert bar_taps(REF, [Note(0, 12, 27), *REF[1:]]) == 2  # select, up a semitone
    assert bar_taps(REF, [*REF, Note(40, 8, 33)]) == 2  # select, delete


def test_copy_bar_caps_the_cost_of_a_repeat():
    ref = REF + [Note(n.start + TPBAR, n.dur, n.pitch) for n in REF]
    assert judge([], ref=ref, bars=2).taps == bar_taps(REF, []) + 2
