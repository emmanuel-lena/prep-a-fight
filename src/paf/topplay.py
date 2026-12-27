"""How the best players of your spec play a boss next to how you play it, from logs only and for every spec alike (no
rule written per spec): what is pressed at full resource, the spells they press and you do not, their cooldowns in each
phase, their spells by number of targets, their DoTs.

- The references: the best ranked kills of the spec on this boss and difficulty (REFS at most), within CLOSE of the
  third one's DPS, with your hero talents. Being in the logs is not being good: under MIN_REFS of them there is no
  comparison, never a weaker player to fill up.
- A play (Play) is one player's pull, reduced: read the same way for them and for you, until the player's death.
- A point (Point) needs AGREE of the references on the same side of you, and a gap worth saying. It is a fact with its
  numbers and a candidate for the sim (paf.rotation.habit_values), not a verdict.
What the logs give for each resource: docs/research/log-resources.md.
"""

from __future__ import annotations

import json
import re
import statistics as st
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field

from paf.config import data_dir

REFS = 15
MIN_REFS = 5
CLOSE = 0.10  # a reference's DPS, at most this far under the third ranked
AGREE = 0.8
KEEP = 7 * 86400
VERSION = 1  # of the stored plays: another version is read again

POINTS = {4: 1, 5: 1, 7: 10, 9: 1, 12: 1, 16: 1, 19: 1}  # resources counted in points: the log's unit for one
EXACT = 0.95  # share of the rebuilt amounts equal to the logged ones for the points between two spenders to be used
TWIN = 0.25  # seconds: the same spell again this soon is the same press

HEAD = """query($c:String!,$f:[Int]!){ reportData { report(code:$c) {
  fights(fightIDs:$f) { id startTime endTime size friendlyPlayers phaseTransitions { id startTime } }
  phases { encounterID phases { id name } }
  masterData { actors(type:"Player") { id name subType } abilities { gameID name } } } } }"""
DEATHS = """query($c:String!,$f:[Int]!){ reportData { report(code:$c) { table(fightIDs:$f, dataType:Deaths) } } }"""


@dataclass
class Play:
    """One player's pull, reduced to what is compared. Times in seconds from the pull."""
    duration: float  # until the player's death
    active: float  # seconds casting
    phases: list[tuple[int, str, float, float, float]] = field(default_factory=list)  # (id, name, start, end, active s)
    presses: list[tuple[float, str]] = field(default_factory=list)
    ids: dict[str, int] = field(default_factory=dict)  # spell name -> id
    # resource type -> points -> [spenders pressed, builders pressed]
    points: dict[int, dict[int, list[int]]] = field(default_factory=dict)
    rebuilt: dict[int, list[int]] = field(default_factory=dict)  # resource -> [amounts as logged, amounts checked]
    spenders: dict[int, dict[str, int]] = field(default_factory=dict)  # resource -> spell -> presses
    levels: dict[int, list[float]] = field(default_factory=dict)  # resource -> share of the maximum at each spender
    maximum: dict[int, float] = field(default_factory=dict)
    effects: list[str] = field(default_factory=list)  # names seen on the player: gains and buffs of their own
    dots: dict[str, float] = field(default_factory=dict)  # uptime on the target it was on the most
    buffs: dict[int, tuple[str, float]] = field(default_factory=dict)  # spell id -> (name, uptime)
    seconds: dict[str, float] = field(default_factory=dict)  # context (st, cleave, aoe) -> seconds
    casts: dict[str, dict[str, int]] = field(default_factory=dict)  # context -> spell -> presses
    talents: list[str] = field(default_factory=list)
    dps: float = 0.0
    rank: int = 0
    pull: int = 0

    @classmethod
    def load(cls, d: dict) -> Play:
        """From JSON: its keys that are numbers come back as strings."""
        num = {k: {int(a): b for a, b in (d.get(k) or {}).items()}
               for k in ("points", "rebuilt", "spenders", "levels", "maximum", "buffs")}
        num["points"] = {r: {int(n): v for n, v in x.items()} for r, x in num["points"].items()}
        return cls(**{**d, **num})


@dataclass
class Point:
    kind: str  # points | full | press | place | dot | activity
    name: str  # the spell (or the resource)
    text: str  # what you do
    tops: str  # what they do
    gap: float  # how far apart, 0 to 1: the order among the points nothing prices
    pulls: int = 0  # your pulls it is seen in
    of: int = 0
    pull: int | None = None  # where it shows the most
    at: float | None = None
    test: dict = field(default_factory=dict)  # what the sim can try (paf.rotation.habit_values)
    gain: float | None = None  # % in the sim
    noise: float | None = None


# --- one pull, reduced ------------------------------------------------------------------------------------------------

def _press_list(casts: list[dict], names: dict[int, str], t0: float, until: float) -> list[tuple[dict, float, str]]:
    out: list[tuple[dict, float, str]] = []
    last: dict[str, float] = {}
    for e in casts:
        t = (e["timestamp"] - t0) / 1000
        if e.get("type") != "cast" or e.get("fake") or t > until:
            continue
        name = names.get(e["abilityGameID"], "")
        if not name or t - last.get(name, -9.0) < TWIN:
            continue
        last[name] = t
        out.append((e, t, name))
    return out


def _resources(play: Play, presses: list[tuple[dict, float, str]], gains: list[dict], names: dict[int, str], t0: float
               ) -> None:
    """Fills what the play says of its resources: the level at each spender, and between two spenders for a resource
    counted in points (the last logged amount, less its cost, plus the gains)."""
    paid: dict[int, float] = {}
    for e, _, name in presses:
        for r in e.get("classResources") or []:
            if r.get("type") and r.get("cost") and r.get("max"):
                kind = r["type"]
                paid[kind] = r["max"]
                play.spenders.setdefault(kind, Counter())[name] += 1
                play.levels.setdefault(kind, []).append(round(r["amount"] / r["max"], 3))
    play.maximum = {k: m / POINTS.get(k, 1) for k, m in paid.items()}
    play.spenders = {k: dict(v) for k, v in play.spenders.items()}
    for kind in [k for k in paid if k in POINTS]:
        unit, cap = POINTS[kind], play.maximum[kind]
        got = sorted(((g["timestamp"] - t0) / 1000, g.get("resourceChange") or 0, names.get(g.get("abilityGameID"), ""))
                     for g in gains if g.get("resourceChangeType") == kind)
        builders = {n for _, x, n in got if x > 0}
        table: dict[int, list[int]] = defaultdict(lambda: [0, 0])
        level, i, same, seen = None, 0, 0, 0
        for e, t, name in presses:
            while i < len(got) and got[i][0] < t:
                if level is not None:
                    level = min(cap, level + got[i][1])
                i += 1
            r = next((r for r in e.get("classResources") or [] if r.get("type") == kind and r.get("cost")), None)
            if r:
                logged = r["amount"] / unit
                if level is not None:
                    seen += 1
                    same += abs(level - logged) < 0.51
                table[int(logged)][0] += 1
                level = logged - r["cost"] / unit
            elif name in builders and level is not None:
                table[int(level + 0.01)][1] += 1
        play.points[kind], play.rebuilt[kind] = {n: list(v) for n, v in table.items()}, [same, seen]


def _uptimes(debuffs: list[tuple[float, str, int, int]], names: dict[int, str], pressed: set[str], until: float
             ) -> dict[str, float]:
    """Name -> uptime, on the target it was on the most, of the debuffs put by a spell the player presses."""
    up: dict[tuple[int, int], float] = defaultdict(float)
    since: dict[tuple[int, int], float] = {}
    for t, kind, ability, target in sorted(debuffs):
        key = (ability, target)
        if kind in ("applydebuff", "refreshdebuff") and t <= until:
            since.setdefault(key, t)
        elif kind == "removedebuff" and key in since:
            up[key] += min(t, until) - since.pop(key)
    for key, t in since.items():
        up[key] += until - t
    out: dict[str, float] = {}
    for (ability, _), s in up.items():
        name = names.get(ability, "")
        if name in pressed:
            out[name] = max(out.get(name, 0.0), round(s / until, 3))
    return out


def reduce(casts: list[dict], gains: list[dict], damage: list[dict], debuffs: list[dict], auras: list[dict],
           names: dict[int, str], phases: list[tuple[int, str, float]], start: float, end: float,
           died: float | None = None) -> Play:
    """The events of one player (their own only) -> their play. died: seconds into the pull."""
    from paf import review
    from paf.rotation import WINDOW, context_of, window_targets

    whole = (end - start) / 1000
    until = min(whole, died) if died else whole
    presses = _press_list(casts, names, start, until)
    events = sorted([(e["type"], e["abilityGameID"], (e["timestamp"] - start) / 1000) for e in casts
                     if e.get("type") in ("begincast", "cast") and not e.get("fake")], key=lambda x: x[2])
    spans = review.busy([x for x in events if x[2] <= until])
    play = Play(until, round(review.share(spans, 0, until) * until, 1))
    first: dict[int, tuple[str, float]] = {}
    for pid, name, t in sorted(phases, key=lambda p: p[2]):
        first.setdefault(pid, (name, t))  # a phase that comes back: its first start
    order = sorted(first.items(), key=lambda x: x[1][1])
    for i, (pid, (name, a)) in enumerate(order):
        b = min(until, order[i + 1][1][1] if i + 1 < len(order) else until)
        if b - a >= 1:
            play.phases.append((pid, name, round(a, 1), round(b, 1), round(review.share(spans, a, b) * (b - a), 1)))
    play.presses = [(round(t, 1), n) for _, t, n in presses]
    play.ids = {n: e["abilityGameID"] for e, _, n in presses}
    _resources(play, presses, gains, names, start)
    pressed = set(play.ids)
    play.effects = sorted({names.get(g.get("abilityGameID"), "") for g in gains}
                          | {a.get("name", "") for a in auras} - {""})
    play.dots = _uptimes([((e["timestamp"] - start) / 1000, e["type"], e["abilityGameID"],
                           e.get("targetID", 0) * 1000 + (e.get("targetInstance") or 0)) for e in debuffs],
                         names, pressed, until)
    play.buffs = {a["guid"]: (a.get("name", ""), round((a.get("totalUptime") or 0) / 1000 / whole, 3))
                  for a in auras if a.get("guid")}
    ctx = [context_of(n) for n in window_targets(damage, start, whole)]
    seconds: Counter = Counter(c for i, c in enumerate(ctx) if c and i * WINDOW < until)
    play.seconds = {c: n * WINDOW for c, n in seconds.items()}
    by: dict[str, Counter] = defaultdict(Counter)
    for t, n in play.presses:
        if (c := ctx[min(len(ctx) - 1, int(t // WINDOW))]):
            by[c][n] += 1
    play.casts = {c: dict(v) for c, v in by.items()}
    return play


def read(client, code: str, fight_id: int, encounter_id: int, *, actor_id: int | None = None, name: str = "",
         cls: str = "", ttl: float | None = 86400) -> Play | None:
    """The play of one player in one pull (about 10 Warcraft Logs points). By actor id, else by name and class."""
    from paf.pulldiff import SOURCE_TABLE
    from paf.rotation import _events

    rep = client.query(HEAD, {"c": code, "f": [fight_id]}, cache_ttl=ttl)["reportData"]["report"]
    f = rep["fights"][0]
    actors = [a for a in rep["masterData"]["actors"] or [] if a["id"] in (f.get("friendlyPlayers") or [a["id"]])]
    if actor_id is None:
        actor_id = next((a["id"] for a in actors if a["name"] == name and a.get("subType") == cls), None)
    who = next((a for a in actors if a["id"] == actor_id), None)
    if who is None:
        return None
    names = {a["gameID"]: a["name"] for a in rep["masterData"]["abilities"] or []}
    phase_names = {p["id"]: p["name"] for x in rep.get("phases") or [] if x["encounterID"] == encounter_id
                   for p in x["phases"]}
    phases = [(p["id"], phase_names.get(p["id"], f"P{p['id']}"), (p["startTime"] - f["startTime"]) / 1000)
              for p in f.get("phaseTransitions") or []] or [(1, "", 0.0)]
    dead = client.query(DEATHS, {"c": code, "f": [fight_id]}, cache_ttl=ttl)["reportData"]["report"]["table"]
    died = min(((x["timestamp"] - f["startTime"]) / 1000 for x in (dead.get("data", dead) or {}).get("entries") or []
                if x.get("id") == actor_id), default=None)
    casts = [e for e in _events(client, code, f, "Casts", ttl=ttl, s=actor_id) if e.get("sourceID") == actor_id]
    gains = [e for e in _events(client, code, f, "Resources", ttl=ttl, s=actor_id) if e.get("targetID") == actor_id]
    damage = [e for e in _events(client, code, f, "DamageDone", ttl=ttl, s=actor_id)
              if e.get("sourceID") == actor_id]
    debuffs = [e for e in _events(client, code, f, "Debuffs", ttl=ttl, h="Enemies",
                                  x="source.name = '" + who["name"].replace("'", "\\'") + "'")
               if e.get("sourceID") == actor_id]
    table = client.query(SOURCE_TABLE, {"c": code, "f": [fight_id], "s": actor_id, "d": "Buffs"},
                         cache_ttl=ttl)["reportData"]["report"]["table"] or {}
    play = reduce(casts, gains, damage, debuffs, (table.get("data", table) or {}).get("auras") or [], names, phases,
                  f["startTime"], f["endTime"], died)
    play.pull = fight_id
    return play


# --- the references ---------------------------------------------------------------------------------------------------

@dataclass
class References:
    plays: list[Play]
    ranked: int = 0  # ranked kills looked at
    close: int = 0  # of them, near the best
    hero: str = ""

    def enough(self) -> bool:
        return len(self.plays) >= MIN_REFS

    def label(self) -> str:
        """Who they are, without a name."""
        if not self.plays:
            return ""
        dps, ranks = [p.dps for p in self.plays], [p.rank for p in self.plays]
        return (f"{len(self.plays)} players, ranks {min(ranks)}-{max(ranks)}, {min(dps) / 1000:.0f}-"
                f"{max(dps) / 1000:.0f}k" + (f", {self.hero}" if self.hero else ""))


def hero_of(entries: list[int]) -> str:
    """The hero talent tree of a build, from its talent entry ids ("" when it has none)."""
    from paf.gamedata import hero_trees

    trees = hero_trees()
    seen = Counter(trees[x] for x in entries if x in trees)
    return seen.most_common(1)[0][0] if seen else ""


def _entries(row: dict) -> list[int]:
    return [int(t["talentID"]) for t in row.get("talents") or [] if t.get("talentID")]


def pick(kills: list, hero: str, skip: str = "") -> tuple[list, int]:
    """The ranked kills (paf.corpus.collect.RankedKill) that are references, best first, and how many are near the
    best whatever their hero talents."""
    kills = sorted((k for k in kills if k.row.get("amount") and k.row.get("name") != skip),
                   key=lambda k: -float(k.row["amount"]))
    if not kills:
        return [], 0
    floor = (1 - CLOSE) * float(kills[min(2, len(kills) - 1)].row["amount"])
    near = [k for k in kills if float(k.row["amount"]) >= floor]
    return [k for k in near if not hero or hero_of(_entries(k.row)) == hero][:REFS], len(near)


def _store(cls: str, spec: str, encounter_id: int, difficulty: int, hero: str):
    slug = re.sub(r"[^a-z0-9]+", "-", f"{cls}-{spec}-{encounter_id}-{difficulty}-{hero}".lower()).strip("-")
    return data_dir() / "plays" / f"{slug}.json"


def references(client, enc, difficulty: int, cls: str, spec: str, hero: str = "", *, skip: str = "",
               ttl: float | None = None, log: Callable[[str], None] = print) -> References:
    """The references of a spec on a boss, read once a week and kept without a name."""
    from paf.corpus.collect import enumerate_kills
    from paf.gamedata import talent_entry_names
    from paf.wcl import WCLError

    path = _store(cls, spec, enc.id, difficulty, hero)
    if path.is_file():
        d = json.loads(path.read_text(encoding="utf-8"))
        if d.get("version") == VERSION and time.time() - d.get("at", 0) < KEEP:
            return References([Play.load(p) for p in d["plays"]], d["ranked"], d["close"], hero)
    kills = enumerate_kills(client, enc, difficulty, cls, spec, count=100, log=log)
    chosen, close = pick(kills, hero, skip)
    out = References([], len(kills), close, hero)
    if len(chosen) < MIN_REFS:
        return out
    log(f"Reading how {len(chosen)} top players of your spec play this boss (once a week)...")
    talents = talent_entry_names()

    def one(k) -> Play | None:
        try:
            p = read(client, k.report, k.fight_id, enc.id, name=k.row["name"], cls=cls, ttl=ttl)
        except (WCLError, KeyError, IndexError, TypeError) as ex:  # a private or broken log: one reference fewer
            log(f"  one of them could not be read ({str(ex)[:80]})")
            return None
        if p:
            p.dps, p.rank, p.pull = float(k.row["amount"]), k.pos, 0
            p.talents = sorted({talents.get(x, "") for x in _entries(k.row)} - {""})
        return p
    with ThreadPoolExecutor(max_workers=4) as pool:
        out.plays = [p for p in pool.map(one, chosen) if p]
    if out.enough():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": VERSION, "at": time.time(), "ranked": out.ranked, "close": out.close,
                                    "plays": [asdict(p) for p in out.plays]}), encoding="utf-8")
    return out


# --- the comparison ---------------------------------------------------------------------------------------------------

SPEND_GAP = 0.20  # share of the presses at N points that are spenders
MIN_CHOICES = 15  # presses at N points for a player's share to mean something
SHARE_GAP = 0.08  # a spell's share of the presses in a context
MIN_CONTEXT = 30.0  # seconds
RARE = 0.5  # a spell pressed at most this part of the references' rate is one you hardly press
DOT_GAP = 0.08
ACTIVE_GAP = 0.05
FULL = 0.9  # share of a large resource's maximum
FULL_GAP = 0.15
TOGETHER, LATE = 10.0, 6.0  # seconds: the references press it within TOGETHER; you, LATE from their median
PLACED = 0.7  # share of the references within TOGETHER
MIN_COOLDOWN = 45.0
WORDS = {3: "energy", 1: "rage", 2: "focus", 4: "combo points", 5: "runes", 6: "runic power", 7: "soul shards",
         8: "astral power", 9: "holy power", 11: "maelstrom", 12: "chi", 13: "insanity", 16: "arcane charges",
         17: "fury", 18: "pain", 19: "essence"}


def agree(mine: float, refs: list[float]) -> bool:
    """Most references are on the same side of you."""
    if len(refs) < MIN_REFS:
        return False
    return max(sum(r > mine for r in refs), sum(r < mine for r in refs)) >= AGREE * len(refs)


def _spend_share(plays: list[Play], kind: int, at: int) -> tuple[float, int]:
    """Share of the spenders among what is pressed at `at` points, over these plays, and how many presses."""
    cells = [p.points[kind][at] for p in plays if at in p.points.get(kind, {})]
    spent, built = sum(c[0] for c in cells), sum(c[1] for c in cells)
    return (spent / (spent + built) if spent + built else 0.0), spent + built


def _filler(mine: list[Play], rotation: set[str], without: str, ctx: str = "") -> str:
    """The spell you press the most that pays no points: what you press instead (in a context, or overall)."""
    from paf.apl import norm

    paid = {n for p in mine for k, by in p.spenders.items() if k in POINTS for n in by}
    n: Counter = Counter()
    for p in mine:
        for c, by in p.casts.items():
            if ctx in ("", c):
                n.update({x: k for x, k in by.items() if norm(x) in rotation and x not in paid and x != without})
    return n.most_common(1)[0][0] if n else ""


def _exact(plays: list[Play], kind: int) -> bool:
    same, seen = (sum(p.rebuilt.get(kind, [0, 0])[i] for p in plays) for i in (0, 1))
    return seen > 0 and same / seen >= EXACT


def _main_spender(plays: list[Play], kind: int) -> str:
    total: Counter = Counter()
    for p in plays:
        total.update(p.spenders.get(kind, {}))
    return total.most_common(1)[0][0] if total else ""


def _per_minute(p: Play, kind: int) -> float:
    return sum(p.spenders.get(kind, {}).values()) / max(p.duration, 1) * 60


def _worst(plays: list[Play], value: Callable[[Play], float | None], high: bool = False) -> int | None:
    """The pull where a number is the furthest: the lowest (or the highest) of your pulls."""
    seen = [(v, p.pull) for p in plays if (v := value(p)) is not None]
    return (max(seen) if high else min(seen))[1] if seen else None


def spending(mine: list[Play], refs: list[Play], rotation: set[str]) -> list[Point]:
    """What is pressed once there are enough points for a spender. The count is the references' own: the lowest at
    which they spend at least half of the time."""
    out = []
    for kind in sorted({k for p in refs for k in p.points}):
        if not _exact(refs, kind) or not _exact(mine, kind):
            continue
        for at in range(1, int(max(p.maximum.get(kind, 0) for p in refs)) + 1):
            each = [s for p in refs if (s := _spend_share([p], kind, at))[1] >= MIN_CHOICES / 3]
            if len(each) < MIN_REFS or st.median(s[0] for s in each) < 0.5:
                continue
            you, n = _spend_share(mine, kind, at)
            tops = st.median(s[0] for s in each)
            if n < MIN_CHOICES or tops - you < SPEND_GAP or not agree(you, [s[0] for s in each]):
                continue
            def low(p: Play, kind=kind, at=at) -> float | None:
                share, count = _spend_share([p], kind, at)
                return share if count >= 5 else None
            shares = [x for p in mine if (x := low(p)) is not None]
            rate = sum(_per_minute(p, kind) * p.duration for p in mine) / max(1, sum(p.duration for p in mine))
            theirs = st.median(_per_minute(p, kind) for p in refs)
            spell, word = _main_spender(refs, kind), "finisher" if kind == 4 else "spender"
            yours = (st.median(x for p in mine for x in p.levels.get(kind, []))
                     * max(p.maximum.get(kind, 0) for p in mine))
            out.append(Point(
                "points", spell, f"At {at} {WORDS[kind]} you press a {word} {you:.0%} of the time "
                f"({rate:.1f} {word}s a minute).",
                f"{tops:.0%} of the time ({theirs:.1f} a minute)", tops - you,
                sum(x < tops - SPEND_GAP / 2 for x in shares), len(shares), _worst(mine, low),
                test={"kind": "spend", "spell": spell, "resource": kind, "at": at,
                      "yours": round(yours), "filler": _filler(mine, rotation, spell)}))
            break  # the first count where they spend: the next ones say the same
    return out


def full(mine: list[Play], refs: list[Play]) -> list[Point]:
    """Spenders pressed when a resource is nearly full, for the resources not rebuilt between two spenders."""
    out = []
    for kind in sorted({k for p in refs for k in p.levels} - {0}):
        if kind in POINTS and _exact(refs, kind) and _exact(mine, kind):
            continue
        cut = FULL if kind not in POINTS else 1.0

        def share(p: Play, kind=kind, cut=cut) -> float | None:
            v = p.levels.get(kind) or []
            return sum(x >= cut for x in v) / len(v) if len(v) >= 8 else None
        theirs = [x for p in refs if (x := share(p)) is not None]
        pulls = [x for p in mine if (x := share(p)) is not None]
        levels = [x for p in mine for x in p.levels.get(kind, [])]
        if len(theirs) < MIN_REFS or not pulls or len(levels) < MIN_CHOICES:
            continue
        you, tops = sum(x >= cut for x in levels) / len(levels), st.median(theirs)
        if you - tops < FULL_GAP or not agree(you, theirs):
            continue
        spell = _main_spender(refs, kind)
        out.append(Point("full", spell, f"{you:.0%} of your spenders come with your "
                         f"{WORDS.get(kind, 'resource')} full: what you build meanwhile is lost.",
                         f"{tops:.0%}", you - tops, sum(x > tops + FULL_GAP / 2 for x in pulls), len(pulls),
                         _worst(mine, share, high=True)))
    return out


CONTEXT_WORDS = {"st": "one target", "cleave": "2-3 targets", "aoe": "4 targets or more"}


def _ids(refs: list[Play]) -> dict[str, int]:
    return {n: i for p in refs for n, i in p.ids.items()}


def never_pressed(mine: list[Play], refs: list[Play], long: set[str]) -> list[Point]:
    """The cooldowns the references press in the time you were alive and you do not press at all."""
    alive = [p for p in mine if p.duration >= 60]
    out = []
    for name in sorted(long):
        if not alive or any(n == name for p in mine for _, n in p.presses) or _automatic(name, mine, refs):
            continue
        each = [sum(n == name for _, n in p.presses) / p.duration * 60 for p in refs]
        if sum(x > 0 for x in each) >= AGREE * len(refs):
            out.append(Point("press", name, f"{name}: you never press it.", f"{st.median(each):.1f} a minute", 0.5,
                             len(alive), len(alive), alive[-1].pull, None,
                             {"kind": "press", "spell": name, "targets": 1}))
    return out


def _automatic(name: str, mine: list[Play], refs: list[Play]) -> bool:
    """For a spell you never press: it triggers by itself for you, or it is a talent you do not have."""
    talents = {n for p in mine for n in p.talents}
    return any(name in p.effects for p in mine) or (
        bool(talents) and name not in talents and any(name in p.talents for p in refs))


def spells(mine: list[Play], refs: list[Play], rotation: set[str]) -> list[Point]:
    """The spells of the rotation you press much less than the references: said once each, where it shows the most
    (one target, 2-3 targets, more). rotation: normalized names, long cooldowns left out (placement says them)."""
    from paf.apl import norm

    names = {n for p in refs for c in p.casts.values() for n in c if norm(n) in rotation}
    out = []
    for name in sorted(names):
        if not any(name in c for p in mine for c in p.casts.values()) and _automatic(name, mine, refs):
            continue
        best: Point | None = None
        for ctx, words in CONTEXT_WORDS.items():
            def share(plays: list[Play], ctx=ctx, name=name) -> tuple[float, float, float]:
                n = sum(p.casts.get(ctx, {}).get(name, 0) for p in plays)
                every = sum(c for p in plays for x, c in p.casts.get(ctx, {}).items() if norm(x) in rotation)
                secs = sum(p.seconds.get(ctx, 0) for p in plays)
                return n / every if every else 0.0, n / secs * 60 if secs else 0.0, secs
            you, per_min, secs = share(mine)
            each = [share([p]) for p in refs if p.seconds.get(ctx, 0) >= MIN_CONTEXT]
            if secs < MIN_CONTEXT or len(each) < MIN_REFS:
                continue
            tops, their_min = st.median(x[0] for x in each), st.median(x[1] for x in each)
            rare = their_min >= 0.5 and per_min <= RARE * their_min
            if not (rare or tops - you >= SHARE_GAP) or not agree(per_min, [x[1] for x in each]):
                continue
            weight = secs / sum(sum(p.seconds.values()) for p in mine)
            low = [p for p in mine if p.seconds.get(ctx, 0) >= MIN_CONTEXT]
            did = f"{per_min:.1f} a minute" if per_min else "never"
            point = Point("press", name, f"{name}: you press it {did} on {words}.",
                          f"{their_min:.1f} a minute", max(tops - you, 0.02) * (0.5 + weight),
                          sum(share([p])[1] <= 0.75 * their_min for p in low), len(low),
                          _worst(low, lambda p: share([p])[1]),
                          test={"kind": "press", "spell": name, "targets": 1 if ctx == "st" else 2,
                                "filler": _filler(mine, rotation, name, ctx)})
            if best is None or point.gap > best.gap:
                best = point
        if best:
            out.append(best)
    return out


def _first(p: Play, name: str, a: float, b: float) -> float | None:
    return next((t - a for t, n in p.presses if n == name and a <= t < b), None)


def moments(refs: list[Play], long: set[str]) -> dict[tuple[int, str], tuple[list[float], float, str]]:
    """(phase id, cooldown) -> (their delays after the phase starts, the end of the TOGETHER seconds most of them press
    it in, the phase's name): only where they agree."""
    out = {}
    for pid in {ph[0] for p in refs for ph in p.phases}:
        there = [(p, ph) for p in refs for ph in p.phases if ph[0] == pid]
        if len(there) < MIN_REFS:
            continue
        for name in sorted(long):
            delays = sorted(d for p, ph in there if (d := _first(p, name, ph[2], ph[3])) is not None)
            if len(delays) < PLACED * len(there):
                continue
            lo = max(delays, key=lambda x: sum(x <= d <= x + TOGETHER for d in delays))
            inside = [d for d in delays if lo <= d <= lo + TOGETHER]
            if len(inside) >= PLACED * len(there):
                out[(pid, name)] = (delays, lo + TOGETHER, there[0][1][1])
    return out


def placement(mine: list[Play], refs: list[Play], cooldowns: dict[int, tuple[float, int]], long: set[str]
              ) -> tuple[list[Point], list[str]]:
    """The cooldowns you press at another moment of a phase than the references (one point per phase: a burst is
    pressed together), and those you place like them in every pull."""
    late: dict[int, dict[str, list[tuple[Play, float, float]]]] = defaultdict(lambda: defaultdict(list))
    seen: dict[tuple[int, str], int] = Counter()
    spots, ids = moments(refs, long), _ids(refs)
    for (pid, name), (delays, hi, _) in spots.items():
        median = st.median(delays)
        for p in mine:
            ph = next((x for x in p.phases if x[0] == pid), None)
            if ph is None or ph[3] - ph[2] < hi + LATE:
                continue  # the phase ended before it says anything
            before = [t for t, n in p.presses if n == name and t < ph[2]]
            cd = cooldowns.get(p.ids.get(name, 0), (0.0, 1))[0]
            if before and before[-1] + cd > ph[2] + median + LATE:
                continue  # not ready yet at their moment: an earlier phase that ended sooner, not a choice here
            seen[(pid, name)] += 1
            delay = _first(p, name, ph[2], ph[3])
            if delay is None or (abs(delay - median) > LATE and agree(delay, delays)):
                late[pid][name].append((p, delay if delay is not None else -1.0, median))
    out = []
    for pid, by in late.items():
        phase = next(v[2] for k, v in spots.items() if k[0] == pid)
        lead = max(by, key=lambda n: (len(by[n]), cooldowns.get(ids[n], (0, 1))[0]))
        names = sorted((n for n in by if len(by[n]) == len(by[lead])), key=lambda n: (n != lead, n))[:3]
        cases = by[lead]
        said = sorted({f"+{d:.0f} s" if d >= 0 else "not pressed" for _, d, _ in cases})
        worst = max(cases, key=lambda c: abs(c[1] - c[2]) if c[1] >= 0 else 99)
        start = next(ph[2] for ph in worst[0].phases if ph[0] == pid)
        far = abs(worst[1] - worst[2]) if worst[1] >= 0 else 30
        out.append(Point("place", ", ".join(names),
                         f"{', '.join(names)}: {', '.join(said)} into {phase or 'the pull'}.", f"+{worst[2]:.0f} s",
                         0.1 + 0.4 * min(1.0, far / 30) * len(cases) / seen[(pid, lead)], len(cases),
                         seen[(pid, lead)], worst[0].pull, round(start + worst[2], 1),
                         test={"kind": "place", "spells": names, "phase": pid, "yours": worst[1], "tops": worst[2]}))
    missed = {n for by in late.values() for n in by}
    return out, sorted({n for (_, n), k in seen.items() if k and n not in missed})


def uptimes(mine: list[Play], refs: list[Play]) -> list[Point]:
    out = []
    long = [p for p in mine if p.duration >= 90]
    for name in sorted({n for p in refs for n in p.dots}):
        theirs = [p.dots.get(name, 0.0) for p in refs]
        tops = st.median(theirs)
        if tops < 0.5 or not long:
            continue
        you = sum(p.dots.get(name, 0.0) * p.duration for p in long) / sum(p.duration for p in long)
        if tops - you >= DOT_GAP and agree(you, theirs) and any(name in p.dots for p in long):
            out.append(Point("dot", name, f"{name}: on your main target {you:.0%} of the time.", f"{tops:.0%}",
                             tops - you, sum(p.dots.get(name, 0) < tops - DOT_GAP / 2 for p in long), len(long),
                             _worst(long, lambda p, name=name: p.dots.get(name, 0.0))))
    return out


def activity(mine: list[Play], refs: list[Play]) -> list[Point]:
    """Time spent casting, phase by phase: a phase where everyone stops hitting is no fault of yours."""
    def shares(plays: list[Play], pid: int) -> list[float]:
        return [ph[4] / (ph[3] - ph[2]) for p in plays for ph in p.phases if ph[0] == pid and ph[3] - ph[2] >= 15]
    theirs = {pid: st.median(v) for pid in {ph[0] for p in refs for ph in p.phases}
              if len(v := shares(refs, pid)) >= MIN_REFS}
    rows = []
    for p in mine:
        known = [ph for ph in p.phases if ph[0] in theirs and ph[3] - ph[2] >= 15]
        if known:
            total = sum(ph[3] - ph[2] for ph in known)
            rows.append((p, sum(ph[4] for ph in known), sum(theirs[ph[0]] * (ph[3] - ph[2]) for ph in known), total))
    if not rows:
        return []
    total = sum(r[3] for r in rows)
    you, tops = sum(r[1] for r in rows) / total, sum(r[2] for r in rows) / total
    each = [p.active / p.duration for p in refs]
    if tops - you < ACTIVE_GAP or not agree(you, [x + tops - st.median(each) for x in each]):
        return []
    worst = min(rows, key=lambda r: (r[1] - r[2]) / r[3])
    return [Point("activity", "", f"You cast {you:.0%} of the time you were alive.", f"{tops:.0%} in the same phases",
                  tops - you, sum(r[2] - r[1] >= ACTIVE_GAP / 2 * r[3] for r in rows), len(rows), worst[0].pull)]


def compare(mine: list[Play], refs: list[Play], rotation: set[str], cooldowns: dict[int, tuple[float, int]]
            ) -> tuple[list[Point], list[str]]:
    """The points, the widest gap first, and the cooldowns you place like the references. One cause, one point: a
    spender already said at N points is not said again as a spell pressed too little. The defensives SimC's lists press
    (Anti-Magic Shell for its runic power, Mirror Image) are the fight's business, left out."""
    from paf.apl import norm
    from paf.defensives import DEFENSIVES

    ids = _ids(refs)
    rotation = rotation - {norm(n) for n, i in ids.items() if i in DEFENSIVES or n in DEFENSIVES.values()}
    long = {n for n, i in ids.items() if norm(n) in rotation and cooldowns.get(i, (0, 1))[0] >= MIN_COOLDOWN}
    points = spending(mine, refs, rotation) + full(mine, refs)
    said = {p.name for p in points}
    placed, alike = placement(mine, refs, cooldowns, long)
    points += [p for p in spells(mine, refs, rotation - {norm(n) for n in long}) if p.name not in said]
    points += never_pressed(mine, refs, long) + placed + uptimes(mine, refs)
    pressed = {p.name for p in points if p.kind == "press"}
    points = [p for p in points if not (p.kind == "dot" and p.name in pressed)] + activity(mine, refs)
    return sorted(points, key=lambda p: -p.gap), alike
