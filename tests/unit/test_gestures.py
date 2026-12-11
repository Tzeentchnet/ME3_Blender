"""Keyed gestures: a gesture track's keys laid out as clips (me3_io.gestures), and their parsing."""

import pytest

from me3_io.gestures import assign_tracks, gesture_clips
from me3_io.matinee import GestureKey, _gesture_keys, squad_package_names
from me3_io.properties import PropertyCollection

LENGTHS = {
    ("HMM_DL_StandingDefault", "DL_StopTwoHand"): 2.4,
    ("HMM_DL_HandChop", "DL_HandsFlat"): 2.97,
    ("HMM_AM_Talk", "AM_TalkPlead"): 5.73,
    ("HMM_DL_StandingDefault", "DL_LookLeft"): 4.37,
    ("HMM_DP_StandingDefault", "DL_NeutralPose01"): 3.0,
    ("HMM_DP_StandingDefault", "DL_NeutralPose01Enter"): 1.5,
    ("HMM_DL_StandingDefault", "DL_Idle"): 4.0,
}


def length_of(s, a):
    return LENGTHS.get((s, a))


def g(t, anim, s="HMM_DL_StandingDefault", **kw):
    return GestureKey(time=t, gesture_set=s, gesture_anim=anim, blend_in=kw.pop("blend_in", 0.1),
                      blend_out=kw.pop("blend_out", 0.1), **kw)


def test_chained_segments_split_one_sequence():
    # Aria's DL_StopTwoHand: three segments of one 2.4 s sequence, the second slowed to 0.09
    keys = [
        g(2.55, "DL_StopTwoHand", end_offset=1.72, blend_out=0.0),
        g(3.23, "DL_StopTwoHand", start_offset=0.68, end_offset=1.31, play_rate=0.09, blend_in=0.0, blend_out=0.0,
          chain_to_previous=True),
        g(7.77, "DL_StopTwoHand", start_offset=1.09, blend_in=0.0, chain_to_previous=True),
        g(7.96, "AM_TalkPlead", s="HMM_AM_Talk", play_rate=1.25, weight=0.6),
    ]
    out = gesture_clips(keys, length_of, 33.24)
    assert not out.missing
    a, b, c, d = out.clips
    # Each segment lasts (length - offsets) / rate: the time to the next key, to within a frame
    assert a.start == 2.55 and a.end == pytest.approx(3.23, abs=0.01) and (a.seq_from, a.seq_to) == (0.0, pytest.approx(0.68))
    assert b.end == pytest.approx(7.77, abs=0.03) and b.rate == 0.09 and b.fade_in == 0.0
    # The last segment is cut by the next gesture, cross-fading over its start blend
    assert c.end == pytest.approx(7.96 + 0.1) and c.fade_out == pytest.approx(0.1)
    assert d.weight == 0.6 and d.end == pytest.approx(7.96 + 5.73 / 1.25)
    assert d.fade_in == pytest.approx(0.1) and d.fade_out == pytest.approx(0.1)


def test_play_until_next_repeats_and_the_line_end_cuts():
    keys = [g(0.0, "DL_HandsFlat", s="HMM_DL_HandChop", play_until_next=True), g(10.0, "DL_LookLeft")]
    out = gesture_clips(keys, length_of, 12.0)
    first, last = out.clips
    assert first.repeats == pytest.approx(10.0 / 2.97) and first.end == pytest.approx(10.0) and first.fade_out == 0.0
    # The line ends 2 s into a 4.37 s gesture: cut there, without a fade
    assert last.end == pytest.approx(12.0) and last.fade_out == 0.0


def test_pose_change_plays_its_transition_then_holds():
    keys = [
        GestureKey(time=2.0, pose_set="HMM_DP_StandingDefault", pose_anim="DL_NeutralPose01",
                   transition_anim="DL_NeutralPose01Enter", blend_in=0.3),
        GestureKey(time=8.0, pose_set="HMM_DL_StandingDefault", pose_anim="DL_Idle", snap_to_pose=True,
                   transition_anim="Ignored", transition_blend=1.0, blend_in=0.1),
    ]
    out = gesture_clips(keys, length_of, 12.0)
    assert not out.missing
    tr, held, snapped = out.clips
    assert (tr.kind, tr.set_name, tr.start, tr.end, tr.fade_in) == ("transition", "HMM_DP_StandingDefault", 2.0, 3.5, 0.3)
    # Held from the transition's end until the next change has blended in over it
    assert (held.kind, held.start, held.end, held.fade_in) == ("pose", 3.5, pytest.approx(8.1), 0.0)
    # Snapped: no transition, blended in over the transition blend time
    assert (snapped.kind, snapped.start, snapped.end, snapped.fade_in) == ("pose", 8.0, 12.0, 1.0)


def test_missing_sequences_are_reported_and_still_replace():
    keys = [g(0.0, "DL_LookLeft"), g(1.0, "Nope"), g(5.0, "DL_StopTwoHand")]
    out = gesture_clips(keys, length_of, 10.0)
    assert out.missing == ["HMM_DL_StandingDefault.Nope"]
    first, last = out.clips
    # The missing gesture still ends the one before it
    assert first.end == pytest.approx(1.1) and last.start == 5.0


def test_tracks_keep_overlapping_clips_apart():
    keys = [
        g(0.0, "DL_LookLeft"), g(1.0, "DL_StopTwoHand", blend_in=0.3), g(2.0, "DL_HandsFlat", s="HMM_DL_HandChop"),
        GestureKey(time=0.5, pose_set="HMM_DP_StandingDefault", pose_anim="DL_NeutralPose01",
                   transition_anim="DL_NeutralPose01Enter"),
    ]
    out = gesture_clips(keys, length_of, 10.0)
    idx = assign_tracks(out.clips, 30.0)
    layers = [c.layer for c in out.clips]
    assert layers == ["pose", "pose", "gesture", "gesture", "gesture"]
    # The transition and the held pose follow each other on one track, under the gestures
    assert idx[:2] == [0, 0]
    # Cross-fading gestures alternate between two tracks
    assert idx[2:] == [1, 2, 1]


def test_parse_keys_pairs_by_index_and_skips_invalid():
    def pc(**kw):
        c = PropertyCollection([], 0)
        c.by_name.update(kw)
        return c

    props = pc(
        m_aGestures=[
            pc(nmGestureSet="HMM_DL_HandChop", nmGestureAnim="DL_HandsFlat", fPlayRate=0.8, fWeight=0.6,
               fStartBlendDuration=0.1, bChainToPrevious=True),
            pc(nmGestureSet="None", nmGestureAnim="None", bInvalidData=True),
            pc(nmPoseSet="HMM_DP_StandingDefault", nmPoseAnim="DL_NeutralPose01", nmTransitionAnim="DL_NeutralPose01Enter"),
        ],
        m_aTrackKeys=[pc(fTime=2.0), pc(fTime=1.0), pc(fTime=0.5)],
    )
    a, b = _gesture_keys(props)
    assert (a.time, a.pose_anim, a.transition_anim, a.gesture_anim) == (0.5, "DL_NeutralPose01", "DL_NeutralPose01Enter", "")
    assert (b.time, b.gesture_anim, b.play_rate, b.weight, b.chain_to_previous) == (2.0, "DL_HandsFlat", 0.8, 0.6, True)


def test_squad_package_names():
    assert squad_package_names("hench_liara") == ["BioH_liara_00", "BioH_liara"]
    assert squad_package_names("Hench_Marine") == ["BioH_Marine_00", "BioH_Marine"]
    # Not a squad mate's tag
    assert squad_package_names("global_wrex") == [] and squad_package_names("hench_") == []
