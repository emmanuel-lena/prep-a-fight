"""The comparison with the top players (paf.topplay): the rules the owner set, on made-up plays."""

import json
from dataclasses import asdict
from types import SimpleNamespace

from paf import rotation, topplay
from paf.topplay import Play, Point

NAMES = {1: "Strike", 2: "Finish", 3: "Burst", 4: "Shout", 5: "Tea"}
ROTATION = {"strike", "finish", "burst", "tea"}
COOLDOWNS = {3: (120.0, 1), 5: (60.0, 1)}


def cast(t, ability, points=None, cost=0, **more):
    res = [{"type": 3, "amount": 100, "max": 200, "cost": 30}]
    if points is not None:
        res.append({"type": 4, "amount": points, "max": 7, "cost": cost})
    return {"type": "cast", "timestamp": 1000 + t * 1000, "abilityGameID": ability, "classResources": res, **more}


def gain(t, n, ability=1):
    return {"timestamp": 1000 + t * 1000 + 20, "resourceChangeType": 4, "resourceChange": n, "abilityGameID": ability}


def pull(at, cycles=20, **more):
    """A player who builds 1 point a Strike and presses Finish at `at` points."""
    casts, gains, t = [cast(0, 2, 0, 0)], [], 1.0
    casts[0]["classResources"][1].update(amount=5, cost=5)
    for _ in range(cycles):
        for _ in range(at):
            casts.append(cast(t, 1))
            gains.append(gain(t, 1))
            t += 1
        casts.append(cast(t, 2, at, at))
        t += 1
    return topplay.reduce(casts, gains, [], [], [], NAMES, [(1, "One", 0.0)], 1000, 1000 + t * 1000, **more)


def test_points_between_two_finishers_are_rebuilt_and_checked_against_the_log():
    p = pull(5)
    assert p.rebuilt[4] == [20, 20] and p.points[4][5] == [21, 0] and p.points[4][4] == [0, 20]
    assert p.spenders[4] == {"Finish": 21} and 3 in p.spenders  # the second resource of a cast is not lost


def test_a_finisher_kept_past_the_count_the_tops_spend_at_is_one_point():
    refs = [pull(5) for _ in range(6)]
    found = topplay.spending([pull(7)], refs, ROTATION)
    assert len(found) == 1 and found[0].test["at"] == 5 and found[0].test["yours"] == 7
    assert "At 5 combo points you press a finisher 5% of the time" in found[0].text  # the opening one
    assert found[0].test["filler"] == ""  # no context read here: nothing to press instead
    assert topplay.spending([pull(5)], refs, ROTATION) == []
    assert topplay.spending([pull(7)], refs[:4], ROTATION) == []  # too few references: silence


def test_a_resource_the_log_does_not_rebuild_is_not_counted_between_two_spenders():
    odd = [pull(5) for _ in range(6)]
    for p in odd:
        p.rebuilt[4] = [5, 20]  # runes, essence: they come back without an event
    assert topplay.spending([pull(7)], odd, ROTATION) == []


def test_a_copy_of_a_press_and_what_follows_your_death_do_not_count():
    casts = [cast(1, 1), cast(1, 1, fake=True), cast(1.1, 1), cast(5, 1), cast(50, 1)]
    p = topplay.reduce(casts, [], [], [], [], NAMES, [(1, "One", 0.0)], 1000, 61000, died=20.0)
    assert [t for t, _ in p.presses] == [1.0, 5.0] and p.duration == 20.0


def test_references_are_the_best_players_of_your_hero_talents(monkeypatch):
    monkeypatch.setattr(topplay, "hero_of", lambda ids: "A" if 1 in ids else "B")
    kills = [SimpleNamespace(row={"amount": a, "name": n, "talents": [{"talentID": h}]}, pos=i)
             for i, (a, n, h) in enumerate([(400, "x", 1), (395, "me", 1), (390, "y", 2), (380, "z", 1),
                                            (300, "w", 1)])]
    chosen, near = topplay.pick(kills, "A", skip="me")
    assert [k.row["name"] for k in chosen] == ["x", "z"] and near == 3  # 300 is a weak player, y plays another build


def play(presses, phases=((1, "One", 0.0, 100.0, 90.0), (2, "Two", 100.0, 140.0, 35.0)), **more):
    end = phases[-1][3]
    return Play(end, 0.9 * end, list(phases), presses, {"Burst": 3, "Tea": 5, "Strike": 1}, **more)


def test_a_cooldown_held_like_the_tops_is_no_point_and_a_late_one_is():
    refs = [play([(5.0, "Burst"), (108.0 + i % 3, "Burst")]) for i in range(8)]
    same, late = play([(5.0, "Burst"), (109.0, "Burst")], pull=1), play([(5.0, "Burst"), (125.0, "Burst")], pull=2)
    points, alike = topplay.placement([same], refs, {3: (90.0, 1)}, {"Burst"})
    assert points == [] and alike == ["Burst"]
    points, alike = topplay.placement([same, late], refs, {3: (90.0, 1)}, {"Burst"})
    assert len(points) == 1 and points[0].text == "Burst: +25 s into Two." and points[0].tops == "+9 s"
    assert (points[0].pulls, points[0].of, points[0].pull) == (1, 2, 2) and alike == []


def test_a_phase_too_short_or_a_cooldown_not_ready_says_nothing():
    refs = [play([(5.0, "Burst"), (120.0, "Burst")]) for _ in range(8)]
    short = play([(5.0, "Burst")], ((1, "One", 0.0, 100.0, 90.0), (2, "Two", 100.0, 125.0, 20.0)))
    assert topplay.placement([short], refs, {3: (90.0, 1)}, {"Burst"})[0] == []
    busy = play([(70.0, "Burst")])
    assert all("Two" not in p.text for p in topplay.placement([busy], refs, {3: (120.0, 1)}, {"Burst"})[0])


def test_a_spell_that_triggers_by_itself_is_never_one_you_do_not_press():
    refs = [play([(9.0, "Tea")]) for _ in range(8)]
    assert [p.name for p in topplay.never_pressed([play([])], refs, {"Tea"})] == ["Tea"]
    assert topplay.never_pressed([play([], effects=["Tea"])], refs, {"Tea"}) == []
    known = [play([(9.0, "Tea")], talents=["Tea"]) for _ in range(8)]
    assert topplay.never_pressed([play([], talents=["Other"])], known, {"Tea"}) == []  # a talent you do not have


def test_a_stop_everyone_makes_is_not_time_you_lost():
    stop = ((1, "One", 0.0, 100.0, 40.0),)
    refs = [Play(100.0, 40.0, list(stop)) for _ in range(6)]
    assert topplay.activity([Play(100.0, 40.0, list(stop))], refs) == []
    slow = topplay.activity([Play(100.0, 20.0, [(1, "One", 0.0, 100.0, 20.0)], pull=3)], refs)
    assert slow[0].text.startswith("You cast 20%") and slow[0].pull == 3


def test_a_play_survives_its_file():
    p = pull(5)
    p.buffs = {7: ("Mood", 0.5)}
    back = Play.load(json.loads(json.dumps(asdict(p))))
    assert back.points == p.points and back.levels == p.levels and back.buffs[7][1] == 0.5


def test_the_sim_plays_your_habit_with_what_you_press_instead():
    from paf.cdplan import parse_apl

    apl = parse_apl("actions=finish,if=buff.x.up\nactions+=/strike,if=combo_points<5\n")
    point = Point("points", "Finish", "", "", 1, test={"kind": "spend", "spell": "Finish", "resource": 4, "at": 5,
                                                       "yours": 7, "filler": "Strike"})
    tops, you = rotation.habit_plans(apl, point)
    assert rotation._played(apl, you, "Strike") == [
        "actions=finish,if=combo_points>=7", "actions+=/strike,if=combo_points<5", "actions+=/strike"]
    assert rotation._played(apl, tops, "Strike")[0] == "actions=finish,if=combo_points>=5"
    point.test["yours"] = 5
    assert rotation.habit_plans(apl, point) is None  # your habit is theirs: nothing to try
    late = Point("place", "Finish", "", "", 1, test={"kind": "place", "spells": ["Finish"], "phase": 2, "yours": 20.0,
                                                     "tops": 8.0})
    a, b = rotation.place_plans(apl, late, 200.0, {"Finish": 120.0})
    assert a.rewrite["finish"]("buff.x.up") == "(buff.x.up)&(time<80|time>=208)"
    assert b.rewrite["finish"](None) == "(time<80|time>=220)"
