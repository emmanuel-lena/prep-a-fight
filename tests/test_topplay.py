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
    assert len(points) == 1 and points[0].text == "Burst: 25 s into Two." and points[0].tops == "9 s"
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
    assert a.rewrite["finish"]("buff.x.up") == "((buff.x.up)&(time<80|time>=208))|(time>=208&time<214)"
    assert b.rewrite["finish"](None) == "((time<80|time>=220))|(time>=220&time<226)"


def test_a_placement_simc_does_not_play_is_not_a_sim_result(monkeypatch, tmp_path):
    from paf import simc

    def run(text, run_dir, **kw):
        run_dir.mkdir()
        (run_dir / "simc.log").write_text("0.000 Player 'x' performs Action 'finish' (1)\n209.100 Player 'x' performs "
                                          "Action 'burst' (2)\n")
    monkeypatch.setattr(simc, "run", run)
    assert rotation._plays_at("", ["Burst"], 208.0, tmp_path / "a")
    assert not rotation._plays_at("", ["Burst"], 220.0, tmp_path / "b")
    assert not rotation._plays_at("", ["Burst", "Finish"], 208.0, tmp_path / "c")
    assert not (tmp_path / "a" / "simc.log").exists()


def test_a_buff_your_raid_gives_is_not_yours_to_keep_up():
    up = {1: ("Burst", 0.6), 2: ("Ebon Might", 0.9), 3: ("Mood", 0.8)}
    refs = [play([(5.0, "Burst")], buffs=up) for _ in range(6)]
    assert set(topplay.buffs(refs)) == {1}


def test_your_dots_next_to_theirs_leave_a_cooldown_s_mark_out():
    refs = [play([], dots={"Bleed": 0.95, "Mark": 0.1}) for _ in range(6)]
    assert topplay.dots([play([], dots={"Bleed": 0.8, "Mark": 0.1})], refs) == [
        {"name": "Bleed", "tops": 0.95, "player": 0.8}]


def test_a_spell_pressed_as_the_best_press_it_is_no_fault_whatever_the_sim_counts():
    rows = [rotation.ContextRow("Slice", 0.0, 0.29), rotation.ContextRow("Strike", 0.5, 0.4),
            rotation.ContextRow("X", 0.2, 0.2)]
    ctx = rotation.Context("st", "Single target", 100, rows)
    r = rotation.Review("p", "s", "pull 1", 100, contexts=rotation.with_tops([ctx], {"st": {"strike": 0.48, "x": 0.4}}))
    assert [x.name for x in ctx.rows] == ["X", "Strike"]  # Slice: neither you nor they press it
    assert rotation.highlights(r) == []


def test_from_one_night_to_the_next(monkeypatch, tmp_path):
    monkeypatch.setattr(topplay, "data_dir", lambda: tmp_path)
    refs, me = [pull(5) for _ in range(6)], ("Me", "Rogue", "Any", 1, 5)
    topplay.keep_night(*me, "old", 1_000_000, [pull(7)])
    topplay.keep_night(*me, "tonight", 2_000_000, [pull(5)])
    at, before = topplay.last_night(*me, before=2_000_000)
    assert at == 1_000_000 and topplay.last_night(*me, before=1_000_000) is None
    points = topplay.spending(before, refs, ROTATION)
    row = topplay.progress(points, before, [pull(5)])[0]
    assert row["what"] == "Finish at 5 combo points" and row["before"] < 0.1 and row["now"] == 1.0


def test_what_the_sim_confirms_comes_first_and_what_it_finds_useless_last():
    def p(name, gap, gain=None):
        return Point("press", name, "", "", gap, gain=gain, noise=0.3)
    rows = topplay.in_order([p("no", 0.9, 0.1), p("untested", 0.5), p("small", 0.2, 1.0), p("big", 0.1, 4.0)])
    assert [x.name for x in rows] == ["big", "small", "untested", "no"]


def test_a_tank_answers_the_big_hits_like_the_best_tanks():
    refs = [play([], hits=[("Slam", 10, 8)]) for _ in range(6)]
    assert topplay.tanking([play([], hits=[("Slam", 10, 8)])], refs) == []
    bare = topplay.tanking([play([], hits=[("Slam", 10, 2)], pull=4)], refs)
    assert bare[0].text == "20% of the big hits find a defensive up; most often bare: Slam." and bare[0].tops == "80%"


def test_a_healer_is_read_on_their_cooldowns_and_mana_never_on_healing():
    good = [(9.0, "Burst"), (50.0, "Burst"), (99.0, "Burst")]
    long = ((1, "One", 0.0, 200.0, 180.0),)
    mana = [(180.0, 0.1)]
    refs = [play(good, long, big=[10.0, 52.0, 100.0], mana=mana) for _ in range(6)]
    late = [(30.0, "Burst"), (75.0, "Burst"), (130.0, "Burst"), (140.0, "Burst"), (150.0, "Burst")]
    found = topplay.healing([play(late, long, big=[10.0, 52.0, 100.0], mana=[(180.0, 0.6)])], refs, {"Burst"})
    assert [p.kind for p in found] == ["heal", "mana"] and found[0].text.startswith("0% of your cooldowns")
    assert topplay.healing([refs[0]], refs, {"Burst"}) == []


def test_a_small_set_of_references_is_completed_when_more_are_asked(monkeypatch, tmp_path):
    from paf import gamedata
    from paf.corpus import collect

    kills = [SimpleNamespace(row={"amount": 400 - i, "name": f"p{i}", "talents": []}, pos=i, report="r", fight_id=i)
             for i in range(20)]
    reads = []
    monkeypatch.setattr(topplay, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(collect, "enumerate_kills", lambda *a, **k: kills)
    monkeypatch.setattr(gamedata, "talent_entry_names", dict)
    monkeypatch.setattr(topplay, "read", lambda *a, name, **k: reads.append(name) or play([(5.0, "Burst")]))
    enc = SimpleNamespace(id=1)

    def asked(most):
        return len(topplay.references(None, enc, 5, "Rogue", "Any", most=most, log=lambda _: None).plays)
    assert asked(8) == 8 and asked(8) == 8 and len(reads) == 8  # kept for a week
    assert asked(15) == 15 and asked(8) == 15 and len(reads) == 23
    assert "p0" not in next((tmp_path / "plays").glob("*.json")).read_text(encoding="utf-8")  # no name kept
