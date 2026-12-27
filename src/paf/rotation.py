"""Rotation review, generic for every spec (issue #14): what a player's own log says about their rotation, with no
analyzer written per spec.

From one pull of the log (the player's casts with their main resource, their buffs, the debuffs they put on enemies):
- DoTs refreshed too early: for each debuff the player puts with a spell they cast (same name), its duration (game
  data, else the 90th percentile of its applications that ended in the log: adds dying shorten the others), and a
  refresh made by casting that spell on that target (within 0.3 s: not by another spell, like Seed of Corruption
  spreading Corruption) with more than 30% of it left (past the pandemic window) wastes part of the previous one;
  also its uptime on the target it was on the most;
- resource wasted: each ability is a builder or a spender from the player's resource before and after its casts (the
  next cast's reading); a builder cast at 95% or more of the maximum wastes what it builds;
- cooldowns: for each spell of the spec's default APL (paf.apl: utility and defensives left out) with a cooldown of
  30 s or more (game data, shortened to the shortest gap the player left between two casts when talents shorten it)
  and its charges, the casts the pull allowed against the casts made.
- the contexts: the pull cut into 5 s windows by the number of enemies the player hit (each enemy taking 5% or more
  of their damage in the window; adds of one kind told apart by their instance): single target (1), cleave (2-3), AoE
  (4+). In each, the share of the player's casts that goes to each spell of the APL (a share: movement and
  mechanics lower every spell's casts per minute alike), next to SimulationCraft's: their own character (gear and
  talents of that pull, paf.validate.profile_from_log) with the default APL on 1, 3 and 5 targets.
- buffs: the uptime of each of the player's buffs and procs next to the top players' of the spec on this boss (their
  median, from the corpus's buff events), when the corpus of the spec has this boss; matched by spell id.
Each finding comes with its numbers: a reading, not a verdict (a strategy, an assignment or a movement can explain a
gap).
"""

from __future__ import annotations

import re
import statistics as st
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from paf.cdplan import Plan

EVENTS = """query($c:String!,$f:[Int]!,$t:EventDataType!,$s:Int,$h:HostilityType,$x:String,$a:Float,$e:Float){
  reportData { report(code:$c) { events(fightIDs:$f, dataType:$t, sourceID:$s, hostilityType:$h, filterExpression:$x,
    startTime:$a, endTime:$e, limit:10000, includeResources:true) { data nextPageTimestamp } } } }"""
DETAILS = """query($c:String!,$f:[Int]!){ reportData { report(code:$c) {
  playerDetails(fightIDs:$f, includeCombatantInfo:true) } } }"""
IMPORT = """query($c:String!,$f:[Int]!,$a:Int!){ reportData { report(code:$c) {
  fights(fightIDs:$f) { talentImportCode(actorID:$a) } } } }"""
ABILITIES = """query($c:String!){ reportData { report(code:$c) { masterData { abilities { gameID name } } } } }"""

PANDEMIC = 0.3
CAP = 0.95
MIN_COOLDOWN = 30.0  # seconds: shorter ones are the rotation, not cooldowns
MIN_REFRESHES = 4
WINDOW = 5.0  # seconds, for the contexts
CONTEXTS = (("st", "Single target", 1, 1), ("cleave", "Cleave (2-3 targets)", 2, 3), ("aoe", "AoE (4+ targets)", 4, 99))
SIM_TARGETS = {"st": 1, "cleave": 3, "aoe": 5}
RESOURCES = {0: "mana", 1: "rage", 2: "focus", 3: "energy", 4: "combo points", 5: "runes", 6: "runic power",
             7: "soul shards", 8: "astral power", 9: "holy power", 11: "maelstrom", 12: "chi", 13: "insanity",
             17: "fury", 18: "pain", 19: "essence"}


@dataclass
class Cast:
    t: float
    ability: int
    resource: tuple[int, float, float] | None  # (type, amount, max) before the cast
    target: int = 0  # actor id x 1000 + instance: adds of one kind share their actor id


@dataclass
class Log:
    duration: float
    casts: list[Cast]
    debuffs: list[tuple[float, str, int, int]]  # (t, type, ability, target)
    names: dict[int, str]
    begins: list[tuple[float, int]] = field(default_factory=list)  # (t, ability) of the casts with a cast time


@dataclass
class DotFinding:
    name: str
    duration: float
    refreshes: int
    early: int  # refreshed with more than the pandemic window left
    median_left: float  # seconds left at a refresh
    uptime: float  # on the target it was on the most


@dataclass
class WasteFinding:
    resource: str
    builder: str
    casts: int
    capped: int  # cast at 95% of the maximum or more


@dataclass
class CooldownFinding:
    name: str
    cooldown: float
    charges: int
    casts: int
    possible: int
    times: list[float]


@dataclass
class ContextRow:
    name: str
    player: float  # share of the player's casts in that context
    sim: float  # SimulationCraft's, same character, same number of targets
    per_min: float = 0.0  # the player's casts per minute there
    tops: float | None = None  # the best players', None without references (paf.topplay)


@dataclass
class Context:
    key: str  # st | cleave | aoe
    label: str
    seconds: float
    rows: list[ContextRow] = field(default_factory=list)


@dataclass
class BuffRow:
    name: str
    player: float  # uptime share of the pull
    tops: float  # median of the top players of the spec on this boss


@dataclass
class Review:
    player: str
    spec: str
    pull: str
    duration: float
    dots: list[DotFinding] = field(default_factory=list)
    waste: list[WasteFinding] = field(default_factory=list)
    cooldowns: list[CooldownFinding] = field(default_factory=list)
    contexts: list[Context] = field(default_factory=list)
    buffs: list[BuffRow] = field(default_factory=list)


def _events(client, code: str, fight: dict, kind: str, ttl: float | None = 86400, **ids) -> list[dict]:
    out, start = [], fight["startTime"]
    while start is not None:
        ev = client.query(EVENTS, {"c": code, "f": [fight["id"]], "t": kind, "a": start, "e": fight["endTime"], **ids},
                          cache_ttl=ttl)["reportData"]["report"]["events"]
        out += ev.get("data") or []
        start = ev.get("nextPageTimestamp")
    return out


def fetch(client, code: str, fight: dict, actor_id: int, actor_name: str, until: float | None = None) -> Log:
    """until: seconds into the pull, their death: what follows says nothing of how they play."""
    t0 = fight["startTime"]
    last = min(until or float("inf"), (fight["endTime"] - t0) / 1000)
    casts, begins = [], []
    for e in _events(client, code, fight, "Casts", s=actor_id):
        if (e["timestamp"] - t0) / 1000 > last or e.get("fake"):  # fake: Warcraft Logs' copy of a press (Mutilate)
            continue
        if e.get("type") == "begincast" and e.get("sourceID") == actor_id:
            begins.append(((e["timestamp"] - t0) / 1000, e["abilityGameID"]))
        if e.get("type") != "cast" or e.get("sourceID") != actor_id:
            continue
        res = next((r for r in e.get("classResources") or [] if r.get("type") != 0), None) or \
            next(iter(e.get("classResources") or []), None)
        casts.append(Cast((e["timestamp"] - t0) / 1000, e["abilityGameID"],
                          (res["type"], float(res["amount"]), float(res["max"])) if res and res.get("max") else None,
                          e.get("targetID", 0) * 1000 + (e.get("targetInstance") or 0)))
    debuffs = [((e["timestamp"] - t0) / 1000, e["type"], e["abilityGameID"],
                e.get("targetID", 0) * 1000 + (e.get("targetInstance") or 0))
               for e in _events(client, code, fight, "Debuffs", h="Enemies",
                                x="source.name = '" + actor_name.replace("'", "\\'") + "'")
               if e.get("sourceID") == actor_id and (e["timestamp"] - t0) / 1000 <= last]
    names = {a["gameID"]: a["name"] for a in client.query(ABILITIES, {"c": code}, cache_ttl=86400)[
        "reportData"]["report"]["masterData"]["abilities"] or []}
    return Log(last, casts, debuffs, names, begins)


def _norm(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def dots(log: Log, base: dict[int, float] | None = None) -> list[DotFinding]:
    """base: spell id -> base duration (paf.gamedata.spell_durations)."""
    cast_names = {_norm(log.names.get(c.ability, "")) for c in log.casts}
    cast_times: dict[tuple[str, int], list[float]] = defaultdict(list)  # (spell, target) -> cast times
    for c in log.casts:
        cast_times[(_norm(log.names.get(c.ability, "")), c.target)].append(c.t)
    by: dict[tuple[int, int], list[tuple[float, str]]] = defaultdict(list)
    for t, kind, ability, target in sorted(log.debuffs):
        by[(ability, target)].append((t, kind))
    out = []
    for ability in {a for a, _ in by}:
        name = log.names.get(ability, "")
        if _norm(name) not in cast_names:  # put by a proc or a talent, not by a spell the player casts
            continue
        natural = []  # application or refresh -> removal, with no refresh in between
        for (ab, _), evs in by.items():
            if ab != ability:
                continue
            last = None
            for t, kind in evs:
                if kind in ("applydebuff", "refreshdebuff"):
                    last = (t, kind)
                elif kind == "removedebuff" and last and last[1] == "applydebuff":
                    natural.append(t - last[0])
                    last = None
        natural = sorted(x for x in natural if x >= 3)
        duration = (base or {}).get(ability) or (natural[int(len(natural) * 0.9)] if len(natural) >= 3 else 0.0)
        if duration < 3:
            continue

        lefts, uptimes = [], {}
        for (ab, target), evs in by.items():
            if ab != ability:
                continue
            end, up, start = None, 0.0, None
            for t, kind in evs:
                if kind == "applydebuff":
                    end, start = t + duration, t
                elif kind == "refreshdebuff" and end is not None:
                    left = max(0.0, end - t)
                    if any(abs(t - x) <= 0.3 for x in cast_times[(_norm(name), target)]):  # by casting it on it
                        lefts.append(left)
                    end = t + min(duration + left, duration * (1 + PANDEMIC))
                elif kind == "removedebuff" and start is not None:
                    up += t - start
                    end = start = None
            if start is not None:
                up += min(log.duration, end or log.duration) - start
            uptimes[target] = up / log.duration if log.duration else 0.0
        if len(lefts) < MIN_REFRESHES:
            continue
        early = sum(left > PANDEMIC * duration + 0.5 for left in lefts)
        out.append(DotFinding(name, duration, len(lefts), early, st.median(lefts), max(uptimes.values(), default=0.0)))
    return sorted(out, key=lambda d: -d.early / d.refreshes)


def waste(log: Log) -> list[WasteFinding]:
    """Builders cast at the resource's cap."""
    change: dict[int, list[float]] = defaultdict(list)
    for c, nxt in zip(log.casts, log.casts[1:], strict=False):
        if c.resource and nxt.resource and c.resource[0] == nxt.resource[0] and nxt.t - c.t < 3:
            change[c.ability].append(nxt.resource[1] - c.resource[1])
    builders = {a for a, v in change.items() if len(v) >= 5 and st.median(v) > 0}
    out: dict[int, WasteFinding] = {}
    for c in log.casts:
        if c.ability in builders and c.resource and c.resource[0] != 0:
            f = out.setdefault(c.ability, WasteFinding(RESOURCES.get(c.resource[0], "resource"),
                                                       log.names.get(c.ability, str(c.ability)), 0, 0))
            f.casts += 1
            f.capped += c.resource[1] >= CAP * c.resource[2]
    return sorted((f for f in out.values() if f.casts >= 5), key=lambda f: -f.capped / f.casts)


def cooldowns(log: Log, base: dict[int, tuple[float, int]], rotation: set[str] | None = None
              ) -> list[CooldownFinding]:
    """base: ability -> (cooldown in s, charges) from the game data (paf.gamedata.spell_cooldowns); rotation: the
    spells of the spec's default APL (paf.apl.spells): the others are utility or defensives, left out."""
    times: dict[int, list[float]] = defaultdict(list)
    for c in log.casts:
        times[c.ability].append(c.t)
    out = []
    for ability, ts in times.items():
        if ability not in base or (rotation and _norm(log.names.get(ability, "")) not in rotation):
            continue
        cd, charges = base[ability]
        gaps = [b - a for a, b in zip(ts, ts[1:], strict=False)]
        if charges <= 1 and len(gaps) >= 2:
            cd = min(cd, min(gaps))  # a talent shortens it: the player's shortest gap shows how much
        if cd < MIN_COOLDOWN:
            continue
        possible = charges + int(max(0.0, log.duration - 1) // cd)
        out.append(CooldownFinding(log.names.get(ability, str(ability)), cd, charges, len(ts), possible, ts))
    return sorted(out, key=lambda f: -(f.possible - f.casts) / f.possible)


def targets_per_window(client, code: str, fight: dict, actor_id: int) -> list[int]:
    """Enemies the player hit in each 5 s window (window_targets)."""
    return window_targets([e for e in _events(client, code, fight, "DamageDone", s=actor_id)
                           if e.get("sourceID") == actor_id],
                          fight["startTime"], (fight["endTime"] - fight["startTime"]) / 1000)


def window_targets(damage: list[dict], t0: float, duration: float) -> list[int]:
    """Enemies hit in each 5 s window (taking 5% or more of the player's damage there), from their damage events."""
    n = int(duration // WINDOW) + 1
    hits: list[dict[int, float]] = [defaultdict(float) for _ in range(n)]
    for e in damage:
        if e.get("type") != "damage" or e.get("targetIsFriendly"):
            continue
        w = int((e["timestamp"] - t0) / 1000 // WINDOW)
        if 0 <= w < n:
            hits[w][e.get("targetID", 0) * 1000 + (e.get("targetInstance") or 0)] += e.get("amount", 0) or 0
    return [sum(v >= 0.05 * sum(h.values()) for v in h.values()) if h else 0 for h in hits]


def context_of(count: int) -> str:
    return next((key for key, _, lo, hi in CONTEXTS if lo <= count <= hi), "")


def player_details(client, code: str, fight: dict, actor_id: int) -> dict | None:
    """Warcraft Logs' details of the player in that pull: type (class), specs, combatantInfo (gear, talents, stats)."""
    data = client.query(DETAILS, {"c": code, "f": [fight["id"]]}, cache_ttl=86400)["reportData"]["report"]
    pd = data.get("playerDetails") or {}
    pd = (pd.get("data") or pd).get("playerDetails") or pd if isinstance(pd, dict) else {}
    return next((x for role in ("dps", "healers", "tanks") for x in pd.get(role) or [] if x.get("id") == actor_id),
                None)


def spec_of(me: dict | None) -> tuple[str, str]:
    """(class, spec) as Warcraft Logs writes them ("Rogue", "Assassination")."""
    me = me or {}
    spec = ((me.get("specs") or [{}])[0].get("spec") or (me.get("icon") or "-").partition("-")[2]).replace(" ", "")
    return me.get("type") or "", spec


def profile_from_pull(client, code: str, fight: dict, actor: dict) -> str | None:
    """The player's SimulationCraft profile from that pull: gear, talents, secondary stats (as paf.character)."""
    from paf.validate import STAT_OPTIONS, profile_from_log

    me = player_details(client, code, fight, actor["id"])
    info = (me or {}).get("combatantInfo") or {}
    if not me or not info.get("gear"):
        return None
    spec = spec_of(me)[1]
    fights = client.query(IMPORT, {"c": code, "f": [fight["id"]], "a": actor["id"]},
                          cache_ttl=86400)["reportData"]["report"]["fights"] or []
    talents = fights[0].get("talentImportCode") if fights else None
    if not spec or not talents:
        return None
    profile = profile_from_log(actor["name"], me.get("type") or "", spec, "human", talents, info["gear"])
    stats = info.get("stats") or {}
    return profile + "".join(f"{opt}={int(stats[k]['max'])}\n" for k, opt in STAT_OPTIONS.items()
                             if (stats.get(k) or {}).get("max"))


def known_items(profile: str, run_dir) -> tuple[str, list[str]]:
    """The profile without the items this SimC build does not know (a drop of a new patch), and their slots: one new
    ring stopped every sim of the tool."""
    from paf import simc

    dropped: list[str] = []
    while True:
        try:
            simc.run(simc.build_input(profile, ["fight_style=Patchwerk", "max_time=10"]), run_dir / "items",
                     iterations=1, cache=False)
        except simc.SimcError as ex:
            bad = re.search(r"Slot '(\w+)': Error retrieving item", str(ex))
            if not bad or len(dropped) >= 4:
                raise
            dropped.append(bad[1])
            profile = "\n".join(x for x in profile.splitlines() if not x.startswith(f"{bad[1]}=")) + "\n"
        else:
            return profile, dropped


def sim_casts(profile: str, targets: int, run_dir) -> dict[str, tuple[str, float]]:
    """Normalized name -> (name, casts per minute) of each spell of the character with the default APL on `targets`
    targets."""
    from paf import simc

    r = simc.run(simc.build_input(profile, ["fight_style=Patchwerk", f"desired_targets={targets}", "max_time=180"]),
                 run_dir, target_error=0.5)
    player = (r.raw.get("sim", {}).get("players") or [{}])[0]
    minutes = ((player.get("collected_data") or {}).get("fight_length") or {}).get("mean", 180) / 60
    out: dict[str, tuple[str, float]] = {}
    for st_ in player.get("stats") or []:
        n = (st_.get("num_executes") or {}).get("mean") or 0
        name = st_.get("spell_name") or st_.get("name") or ""
        if n:
            k = _norm(name)
            out[k] = (out.get(k, (name, 0.0))[0], out.get(k, (name, 0.0))[1] + n / minutes)
    return out


def contexts(log: Log, windows: list[int], sims: dict[str, dict[str, tuple[str, float]]], rotation: set[str]
             ) -> list[Context]:
    """Per context, the share of the player's casts on each spell of the APL next to the sim's."""
    out = []
    for key, label, _, _ in CONTEXTS:
        ws = {w for w, n in enumerate(windows) if context_of(n) == key}
        seconds = len(ws) * WINDOW
        if seconds < 20 or key not in sims:
            continue
        counts: dict[str, int] = defaultdict(int)
        shown: dict[str, str] = {}
        for c in log.casts:
            name = log.names.get(c.ability, "")
            if int(c.t // WINDOW) in ws and _norm(name) in rotation:
                counts[_norm(name)] += 1
                shown[_norm(name)] = name
        sim = {k: v for k, v in sims[key].items() if k in rotation}
        total, sim_total = sum(counts.values()) or 1, sum(v for _, v in sim.values()) or 1
        rows = [ContextRow(shown.get(k) or sim.get(k, (k, 0))[0], counts.get(k, 0) / total,
                           sim.get(k, ("", 0.0))[1] / sim_total, counts.get(k, 0) / (seconds / 60))
                for k in set(counts) | set(sim)]
        rows = [r for r in rows if max(r.player, r.sim) >= 0.02]
        out.append(Context(key, label, seconds, sorted(rows, key=lambda r: -abs(r.player - r.sim))))
    return out


def with_tops(found: list[Context], shares: dict[str, dict[str, float]]) -> list[Context]:
    """The contexts with the best players' share of each spell (context -> normalized spell -> share), the widest gap
    to them first; what neither you nor they press goes."""
    for c in found:
        if theirs := shares.get(c.key):
            for x in c.rows:
                x.tops = theirs.get(_norm(x.name), 0.0)
            c.rows = sorted((x for x in c.rows if max(x.player, x.tops) >= 0.02), key=lambda x: -abs(x.player - x.tops))
    return found


BUFF_GAP = 0.10  # uptime points
BUFF_PRESENT = 0.5  # a buff the top players have in at least this share of the kills (else a talent of some)


def tops_buffs(con, encounter_id: int, difficulty: int) -> dict[int, tuple[str, float]]:
    """Spell id -> (name, median uptime) of the buffs of the corpus's ranked players on this boss, for the buffs most
    of them have (a buff from a talent few take is left out)."""
    from paf.corpus.analyze import kills_filter

    where, params = kills_filter(encounter_id, difficulty)
    dur = {(r[0], r[1]): r[2] for r in con.execute(f"SELECT report, fight_id, duration_s FROM fight f WHERE {where}",
                                                   params)}
    names = {r[0]: r[1] for r in con.execute("SELECT id, name FROM ability")}
    up: dict[int, dict[tuple[str, int], float]] = defaultdict(lambda: defaultdict(float))
    since: dict[tuple[str, int, int], float] = {}
    for rep, fid, ab, kind, t in con.execute(
            f"SELECT b.report, b.fight_id, b.ability_id, b.type, b.t FROM player_buff b JOIN fight f "
            f"USING(report, fight_id) WHERE {where} ORDER BY b.report, b.fight_id, b.t", params):
        key = (rep, fid, ab)
        if kind == "applybuff":
            since[key] = t
        elif kind == "removebuff" and key in since:
            up[ab][(rep, fid)] += t - since.pop(key)
    for (rep, fid, ab), t in since.items():  # still up at the end of the kill
        up[ab][(rep, fid)] += max(0.0, dur.get((rep, fid), t) - t)
    kills = len(dur) or 1
    out = {}
    for ab, per in up.items():
        if len(per) / kills < BUFF_PRESENT:
            continue
        shares = [v / dur[k] for k, v in per.items() if dur.get(k)]
        if shares:
            out[ab] = (names.get(ab) or str(ab), st.median(shares))
    return out


def buff_rows(player: dict[int, tuple[str, float]], tops: dict[int, tuple[str, float]]) -> list[BuffRow]:
    """The buffs whose uptime differs from the top players' (both ways), biggest gap first."""
    rows = [BuffRow(tops[ab][0], player.get(ab, ("", 0.0))[1], tops[ab][1]) for ab in tops]
    rows = [r for r in rows if abs(r.player - r.tops) >= BUFF_GAP and max(r.player, r.tops) >= 0.2]
    return sorted(rows, key=lambda r: -abs(r.player - r.tops))


def review(log: Log, player: str, spec: str, pull: str, base: dict[int, tuple[float, int]],
           durations: dict[int, float] | None = None, rotation: set[str] | None = None) -> Review:
    return Review(player, spec, pull, log.duration, dots(log, durations), waste(log),
                  cooldowns(log, base, rotation))


GAP = 0.08  # a spell's share of casts this far from the rotation's
EARLY = 0.3  # share of refreshes made too early
CAPPED = 0.1


def rotation_like(r: Review) -> set[str]:
    """Spells the player casts about as often as the rotation does: their early refreshes are the rotation's own
    (some spells are meant to be cast again before the window), not a fault."""
    return {_norm(x.name) for c in r.contexts for x in c.rows if x.player <= x.sim * 1.25}


def highlights(r: Review, limit: int = 5) -> list[tuple[float, str]]:
    """The points to work on, biggest first: (weight, sentence)."""
    out: list[tuple[float, str]] = []
    for c in r.contexts:
        weight = c.seconds / (r.duration or 1)
        for x in c.rows:
            if x.tops is not None and abs(x.player - x.tops) < GAP:
                continue  # pressed as the best players press it: SimC counts some spells its own way (Slice and Dice
            if abs(x.player - x.sim) >= GAP:  # refreshed by Envenom read as 29% of the casts)
                more = "more" if x.player > x.sim else "less"
                out.append((abs(x.player - x.sim) * weight * 2,
                            f"{c.label}: you cast {x.name} {more} often than the default rotation ({x.player:.0%} of "
                            f"your casts, against {x.sim:.0%})."))
    as_often = rotation_like(r)
    for d in r.dots:
        if d.refreshes and d.early / d.refreshes >= EARLY and _norm(d.name) not in as_often:
            out.append((d.early / d.refreshes * 0.3, f"{d.name} refreshed too early {d.early} times out of "
                                                     f"{d.refreshes} (median {d.median_left:.1f} s left; refresh "
                                                     f"under {PANDEMIC * d.duration:.1f} s)."))
    for c in r.cooldowns:
        if c.possible - c.casts >= 1 and c.casts < c.possible:
            pressed = "you never pressed it" if not c.casts else \
                f"you pressed it {c.casts} {'time' if c.casts == 1 else 'times'}"
            out.append(((c.possible - c.casts) / c.possible * 0.5,
                        f"{c.name}: {pressed}, it was ready {c.possible} times in the pull."))
    for b in r.buffs[:3]:
        if b.player < b.tops - 0.15:
            had = "you never had it" if b.player < 0.01 else f"you had it {b.player:.0%} of the pull"
            out.append(((b.tops - b.player) * 0.8, f"{b.name}: {had}; the top players of your spec keep it up "
                                                   f"{b.tops:.0%} of the fight."))
    for w in r.waste:
        if w.casts and w.capped / w.casts >= CAPPED:
            out.append((w.capped / w.casts * 0.3, f"{w.builder} cast at full {w.resource} {w.capped} times out of "
                                                   f"{w.casts}: what it builds is lost."))
    return sorted(out, key=lambda x: -x[0])[:limit]


def to_dict(r: Review) -> dict:
    return {"player": r.player, "spec": r.spec, "pull": r.pull, "duration": r.duration,
            "highlights": [t for _, t in highlights(r)],
            "dots": [dict(vars(d), like_rotation=_norm(d.name) in rotation_like(r)) for d in r.dots],
            "waste": [vars(w) for w in r.waste],
            "cooldowns": [vars(c) for c in r.cooldowns],
            "contexts": [{"key": c.key, "label": c.label, "seconds": c.seconds, "rows": [vars(x) for x in c.rows]}
                         for c in r.contexts],
            "buffs": [vars(b) for b in r.buffs]}


# --- what each point costs (issue #24) ----------------------------------------------------------------------------

@dataclass
class Finding:
    """One thing to clean in a pull, with what it costs when the sim or the top players can say it."""
    cost: float | None  # % of the player's DPS, None when nothing prices it
    text: str  # what happened
    tops: str = ""  # what the top players of the spec do instead
    at: float | None = None  # seconds into the pull: where to look in the log
    weight: float = 0.0  # the order of the points nothing prices
    approx: bool = False  # an estimate (time not casting as damage lost), not a sim
    noise: float | None = None  # +- % of a sim's cost
    kind: str = ""  # activity | cooldown | "" (the review's other points)
    name: str = ""  # the spell, for a cooldown


def activity(log: Log) -> tuple[float, list[tuple[float, float]]]:
    """The share of the pull the player was casting, and their longest stretches without casting (paf.review)."""
    from paf import review

    events = sorted([("begincast", a, t) for t, a in log.begins] + [("cast", c.ability, c.t) for c in log.casts],
                    key=lambda x: x[2])
    spans = review.busy(events)
    return review.share(spans, 0.0, log.duration), review.idle_gaps(spans, log.duration)


def idle_windows(f: CooldownFinding, duration: float) -> list[tuple[float, float]]:
    """(start, length) of the stretches a cooldown sat ready without being pressed, longest first."""
    out, ready = [], 0.0
    for t in [*f.times, duration]:
        if t - ready >= 5:
            out.append((round(ready, 1), round(t - ready, 1)))
        ready = t + f.cooldown
    return sorted(out, key=lambda w: -w[1])


def cooldown_values(profile: str, names: list[str], duration: float, run_dir) -> dict[str, tuple[float, float]]:
    """% of the character's DPS one cast of each cooldown is worth, with its noise: the default list on a single
    target for the pull's length, against the same with that cooldown never pressed, divided by its casts."""
    from paf import simc
    from paf.cdplan import apl_lines, dump_apl, parse_apl
    from paf.optimize import Rule, apply_rules, cd_key

    apl = parse_apl(dump_apl(profile, run_dir / "apl"))
    keys = {k for acts in apl.values() for a in acts if (k := cd_key(a))}
    wanted = {_norm(n): n for n in names}
    match = {k: wanted[_norm(k.replace("_", " "))] for k in keys if _norm(k.replace("_", " ")) in wanted}
    if not match:
        return {}
    never = Rule("never", "never pressed", lambda _old: "0")
    sets = {f"no_{k}": apply_rules(apl, {k: never}) for k in match}
    base = "\n".join([profile.rstrip(), *apl_lines(apl)])
    res = simc.run(simc.build_input(base, ["fight_style=Patchwerk", "desired_targets=1",
                                           f"max_time={simc.fmt(round(duration))}"], sets),
                   run_dir / "values", target_error=0.3)
    player = (res.raw.get("sim", {}).get("players") or [{}])[0]
    casts = {_norm(st_.get("name") or ""): (st_.get("num_executes") or {}).get("mean") or 0
             for st_ in player.get("stats") or []}
    out = {}
    for ps in res.profilesets:
        k = ps.name.removeprefix("no_")
        n = casts.get(_norm(k.replace("_", " "))) or casts.get(_norm(k)) or 0
        if k in match and n >= 1:  # (value of a cast, its noise): both runs' errors, as a share of the DPS
            base = res.baseline["dps"]
            err = ((base.error ** 2 + ps.dps.error ** 2) ** 0.5) / base.mean * 100 if base.mean else 0.0
            out[match[k]] = (max(0.0, -res.delta_pct(ps)) / n, err / n)
    return out


SIM_RESOURCES = {4: "combo_points", 5: "rune", 7: "soul_shard", 9: "holy_power", 12: "chi", 16: "arcane_charges",
                 19: "essence"}


def habit_plans(apl, point) -> tuple[Plan, Plan] | None:
    """What the top players do and what you do, as two changes of the default list, for a point the sim can try: a
    spender pressed from N points against from your usual count, a spell pressed when ready against never. None when
    the list has no such action."""
    from paf.cdplan import Plan, action_name, snake

    test = point.test
    key = snake(test.get("spell") or "")
    if key not in {action_name(a) for acts in apl.values() for a in acts}:
        return None
    if test["kind"] == "spend":
        name = SIM_RESOURCES.get(test["resource"])
        if not name or test["yours"] <= test["at"]:
            return None
        return (Plan("tops", "", {key: lambda _old: f"{name}>={test['at']}"}),
                Plan("you", "", {key: lambda _old: f"{name}>={test['yours']}"}))
    if test["kind"] == "press":
        return Plan("tops", "", {key: lambda _old: None}), Plan("you", "", {key: lambda _old: "0"})
    return None


def place_plans(apl, point, start: float, cooldowns: dict[str, float]) -> tuple[Plan, Plan] | None:
    """The cooldowns of a point pressed as late into the phase (which starts at `start`) as the top players do, and as
    late as you do: kept from one cooldown before the phase so that they are ready, pressed then whatever the default
    list waits for, free the rest of the fight."""
    from paf.cdplan import Plan, action_name, snake

    present = {action_name(a) for acts in apl.values() for a in acts}
    keys = {snake(n): cooldowns.get(n, 0.0) for n in point.test["spells"] if snake(n) in present}
    if not keys or point.test["yours"] < 0:
        return None

    def held(delay: float) -> dict:
        at = start + delay
        return {k: (lambda old, cd=cd: (f"(({old})&(" if old else "((")
                    + f"time<{max(0.0, start - cd):.0f}|time>={at:.0f}))|(time>={at:.0f}&time<{at + PRESSED:.0f})")
                for k, cd in keys.items()}
    return Plan("tops", "", held(point.test["tops"])), Plan("you", "", held(point.test["yours"]))


PRESSED = 6.0  # seconds: pressed this close to the moment asked, a placement was played


def _plays_at(text: str, spells: list[str], at: float, run_dir) -> bool:
    """Whether SimC presses these cooldowns at that moment, read in the log of one fight: its lists keep some for
    another condition (Vanish at the pull), both ways then play the same and their gap is only noise."""
    from paf import simc
    from paf.cdplan import snake

    simc.run(text, run_dir, target_error=0, iterations=1, threads=1, cache=False, extra=["log=1", "deterministic=1"])
    log = run_dir / "simc.log"
    times: dict[str, list[float]] = defaultdict(list)
    with log.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            if m := re.match(r"([\d.]+) .*performs Action '(\w+)'", line):
                times[m[2]].append(float(m[1]))
    log.unlink()  # several MB
    return all(any(at - 1 <= t <= at + PRESSED for t in times[snake(s)]) for s in spells)


BROKEN = 25.0  # % of DPS: no habit is worth this much, the list stopped playing


def _played(apl, plan: Plan, filler: str) -> list[str]:
    """The whole list with a plan's changes. filler: what you press instead, last of the default list: without it the
    character stands still where the list expected the action that changed (Envenom kept until 7 points: nothing
    builds from 5 to 7, and the change read +56%)."""
    from paf.cdplan import action_name, apl_lines, snake, split_if, with_condition

    out = apl.copy()
    for name, actions in apl.items():
        out[name] = [with_condition(a, plan.rewrite[action_name(a)](split_if(a)[1])) if action_name(a) in plan.rewrite
                     else a for a in actions]
    present = {action_name(a) for acts in apl.values() for a in acts}
    if filler and snake(filler) in present:
        out[""] = [*out.get("", []), snake(filler)]
    return apl_lines(out)


def habit_values(profile: str, points: list, run_dir, fight=None, starts: dict[int, float] | None = None,
                 cooldowns: dict[str, float] | None = None, limit: int = 6, **run) -> None:
    """Fills each point's gain: % DPS of the top players' way over yours, your character, SimC playing the default
    list with that one change. One target, or two; a cooldown's placement on `fight` (its phases start at `starts`)."""
    from paf import simc
    from paf.cdplan import dump_apl, parse_apl

    apl = parse_apl(dump_apl(profile, run_dir / "habits"))
    tried: dict[str, list[tuple[int, object, tuple]]] = defaultdict(list)
    for i, p in enumerate(points):
        kind = p.test.get("kind")
        if kind == "place":
            start = (starts or {}).get(p.test["phase"])
            plans = place_plans(apl, p, start, cooldowns or {}) if fight and start is not None else None
            where = "fight"
        else:
            plans, where = (habit_plans(apl, p) if kind else None), str(p.test.get("targets", 1))
        if plans and sum(map(len, tried.values())) < limit:
            tried[where].append((i, p, plans))
    for where, rows in tried.items():
        try:
            _price(profile, apl, where, rows, run_dir, fight, starts or {}, run)
        except simc.SimcError as ex:  # these points stay unpriced, not the others
            print(f"  not simmed on {'the fight' if where == 'fight' else where + ' target(s)'}: {str(ex)[-160:]}")


def _price(profile: str, apl, where: str, rows: list[tuple], run_dir, fight, starts: dict[int, float],
           run: dict) -> None:
    from paf import simc
    from paf.cdplan import apl_lines

    lines = fight.to_simc() if where == "fight" else ["fight_style=Patchwerk", f"desired_targets={where}",
                                                      "max_time=300"]
    if where == "fight":
        rows = [(i, p, plans) for i, p, plans in rows if all(
            _plays_at(simc.build_input("\n".join([profile.rstrip(), *_played(apl, plan, "")]), lines),
                      p.test["spells"], starts[p.test["phase"]] + p.test[key], run_dir / f"moment_{key}_{i}")
            for plan, key in zip(plans, ("tops", "yours"), strict=True))]
        if not rows:
            return
    base = "\n".join([profile.rstrip(), *apl_lines(apl)])
    sets = {f"{plan.name}_{i}": _played(apl, plan, p.test.get("filler", "")) for i, p, plans in rows for plan in plans}
    res = simc.run(simc.build_input(base, lines, sets), run_dir / f"habits_{where}", **{"target_error": 0.2, **run})
    dps = {ps.name: ps.dps for ps in res.profilesets}
    for i, p, _ in rows:
        a, b = dps.get(f"tops_{i}"), dps.get(f"you_{i}")
        if a and b and b.mean and abs(gain := (a.mean / b.mean - 1) * 100) <= BROKEN:
            p.gain, p.noise = gain, (a.error ** 2 + b.error ** 2) ** 0.5 / b.mean * 100


ACTIVITY_GAP = 0.02  # casting this much less of the pull than the top players is worth a point


def findings(r: Review, log: Log, tops_busy: float | None, tops_casts: dict[str, float],
             values: dict[str, float]) -> list[Finding]:
    """The points of a pull, the priced ones first by what they cost, then the others by weight. tops_busy: the
    share of the fight the top players of the spec cast (paf.review.tops_activity); tops_casts: their casts a kill
    of each spell (normalized name); values: % DPS of one cast of each cooldown (cooldown_values)."""
    out: list[Finding] = []
    mine, gaps = activity(log)
    if tops_busy and mine < tops_busy - ACTIVITY_GAP:
        gap = gaps[0] if gaps else None
        out.append(Finding(round((tops_busy - mine) / tops_busy * 100, 1),
                           f"You were casting {mine:.0%} of the pull"
                           + (f"; your longest stretch without casting: {gap[1]:.0f} s at {_mmss(gap[0])}"
                              if gap else "") + ".",
                           f"the top players of your spec, {tops_busy:.0%} of theirs; an upper bound: some of this "
                           f"time is movement the fight forces",
                           gap[0] if gap else None, approx=True, kind="activity"))
    for c in r.cooldowns:
        missed = c.possible - c.casts
        if missed < 1:
            continue
        idle = idle_windows(c, log.duration)
        rate = tops_casts.get(_norm(c.name))
        value, noise = values.get(c.name, (None, None))
        tops_n = rate * log.duration / 60 if rate else None
        held = f"held {idle[0][1]:.0f} s from {_mmss(idle[0][0])}" if idle else ""
        text = (f"{c.name}: you pressed it {c.casts} {'time' if c.casts == 1 else 'times'}; {c.possible} fit in this "
                f"pull" + (f" ({held})" if held else "") + ".")
        out.append(Finding(round(missed * value, 1) if value is not None else None, text,
                           f"the top players of your spec press it {tops_n:.1f} times in a pull this long"
                           if tops_n is not None else "", idle[0][0] if idle else None, missed / c.possible * 0.5,
                           noise=round(missed * noise, 1) if noise is not None else None, kind="cooldown",
                           name=c.name))
    for w, text in highlights(r, limit=10):
        if any(f.text.split(":")[0] == text.split(":")[0] for f in out):
            continue  # a cooldown already priced above
        out.append(Finding(None, text, weight=w))
    priced = sorted((f for f in out if f.cost is not None), key=lambda f: -f.cost)
    return priced + sorted((f for f in out if f.cost is None), key=lambda f: -f.weight)


def _mmss(t: float) -> str:
    return f"{int(t // 60)}:{int(t % 60):02d}"


def log_link(code: str, fight: dict, actor_id: int, at: float | None) -> str:
    """The pull's casts on Warcraft Logs, from a few seconds before `at`."""
    url = f"https://www.warcraftlogs.com/reports/{code}#fight={fight['id']}&type=casts&source={actor_id}"
    if at is None:
        return url
    start = fight["startTime"] + max(0.0, at - 5) * 1000
    return url + f"&start={int(start)}&end={int(min(fight['endTime'], start + 30_000))}"


def tops_casts(con, encounter_id: int, difficulty: int, spec: str) -> dict[str, float]:
    """Normalized spell name -> the median casts a minute of the corpus' ranked players of the spec (0 when absent):
    their kills are shorter or longer than the player's pull, a rate compares."""
    import statistics as stats

    from paf.corpus.analyze import kills_filter

    where, params = kills_filter(encounter_id, difficulty)
    per: dict[str, dict[tuple[str, int], int]] = defaultdict(lambda: defaultdict(int))
    minutes: dict[tuple[str, int], float] = {}
    for rep, fid, name, dur in con.execute(
            f"SELECT c.report, c.fight_id, a.name, f.duration_s FROM player_cast c "
            f"JOIN ranked r USING(report, fight_id) "
            f"JOIN fight f USING(report, fight_id) JOIN ability a ON a.id=c.ability_id WHERE {where} "
            f"AND c.actor_id=r.actor_id AND r.spec=? AND c.type='cast'", (*params, spec)):
        minutes[(rep, fid)] = max(1.0, (dur or 60) / 60)
        per[_norm(name or "")][(rep, fid)] += 1
    return {k: stats.median([v.get(x, 0) / m for x, m in minutes.items()]) for k, v in per.items()} if minutes else {}
