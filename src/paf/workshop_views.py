"""The workshop's result pages (paf.results data): a verdict first, in one sentence, then what supports it, with game
icons and gain bars. The text output stays one click away (the log)."""

from __future__ import annotations

import re
from html import escape as e
from pathlib import Path

from paf import theme

SLOTS = {"head": "Head", "neck": "Neck", "shoulder": "Shoulders", "back": "Back", "chest": "Chest", "wrist": "Wrists",
         "hands": "Hands", "waist": "Waist", "legs": "Legs", "feet": "Feet", "finger": "Ring", "finger1": "Ring 1",
         "finger2": "Ring 2", "trinket": "Trinket", "trinket1": "Trinket 1", "trinket2": "Trinket 2",
         "main_hand": "Main hand", "off_hand": "Off hand", "two_hand": "Two-hand", "weapon": "Weapons", "rings": "Rings",
         "trinkets": "Trinkets"}
_RUNS = re.compile(r"^Runs(?: and best set)?:\s*(.+?)\s*$", re.M)



def _spaced(spec: str) -> str:
    """Warcraft Logs' "BeastMastery Hunter" as the game writes it: "Beast Mastery Hunter"."""
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", spec)

def run_dir(log: str) -> Path | None:
    m = list(_RUNS.finditer(log))
    return Path(m[-1].group(1)) if m else None


def _pct(v: float | None, digits: int = 1) -> str:
    return "&ndash;" if v is None else f"{v:+.{digits}f}%".replace("-", "&minus;")


def _bar(v: float, scale: float, signed: bool = True) -> str:
    """A gain bar from a centre line: right and green for a gain, left and red for a loss. Unsigned (a list with no
    loss in it): from the left edge, the whole width for the biggest."""
    if not signed:
        w = 0 if not scale else min(100.0, max(0.0, v) / scale * 100)
        return f"<span class='gbar u'><span class='g pos' style='width:{w:.1f}%'></span></span>"
    w = 0 if not scale else min(50.0, abs(v) / scale * 50)
    side = "pos" if v >= 0 else "neg"
    return f"<span class='gbar'><span class='g {side}' style='width:{w:.1f}%'></span></span>"


def _item_icons(rows: list[dict]) -> dict[int, str]:
    from paf.icons import icons_for

    refs = {str(r["item_id"]): f"item={r['item_id']}" for r in rows if r.get("item_id")}
    try:
        return {int(k): v for k, v in icons_for(refs).items()}
    except Exception:  # noqa: BLE001 - offline: no icons
        return {}


def _img(icon: str, cls: str = "it-ic") -> str:
    from paf import icons

    return icons.img(icon, "large", cls) if icon else f"<span class='{cls} none'></span>"


def _verdict(kind: str, title: str, text: str = "", big: str = "", pic: str = "") -> str:
    """The answer's block; `pic` (a spec's icon) in place of the round mark when the answer is about a player."""
    mark = pic or ("<span class='v-mark' aria-hidden='true'>"
                   + {"go": "&#10140;", "ok": "&#10003;", "warn": "!"}[kind] + "</span>")
    return (f"<div class='verdict {kind}'>{mark}<div><b>{title}</b>"
            + (f"<p>{text}</p>" if text else "") + "</div>" + (f"<span class='v-big'>{big}</span>" if big else "")
            + "</div>")


def _spell_icons(swaps: list) -> dict[str, str]:
    from paf.icons import icons_for

    refs = {t[0]: f"spell={t[1]}" for pair in swaps for t in pair if t and t[1]}
    try:
        return icons_for(refs)
    except Exception:  # noqa: BLE001 - offline: names without icons
        return {}


def _talent(t, icons: dict[str, str]) -> str:
    """A talent with its icon and its Wowhead tooltip; a dash when the other side has none."""
    if not t:
        return "<span class='tal none'>&mdash;</span>"
    name, sid = t
    pic = _img(icons.get(name, "")) if icons.get(name) else "<span class='tal-ic none'></span>"
    if not sid:
        return f"<span class='tal'>{pic}<span>{e(name)}</span></span>"
    from paf.wowhead import url

    href, data = url(f"spell={sid}")
    return (f"<a class='tal' href='{e(href)}' data-wowhead='{e(data)}' data-wh-icon-added='true' target='_blank' "
            f"rel='noopener'>{pic}<span>{e(name)}</span></a>")


def _unique(swaps: list) -> list:
    """The swaps once each: a pair listed twice (a name on two nodes) says nothing more the second time."""
    seen, out = set(), []
    for a, b in swaps:
        key = (tuple(a) if a else None, tuple(b) if b else None)
        if key not in seen:
            seen.add(key)
            out.append((a, b))
    return out


def _swaps(swaps: list, icons: dict[str, str]) -> str:
    return "<ul class='swaps'>" + "".join(
        f"<li class='sw'>{_talent(a, icons)}<span class='arr' aria-label='becomes'>&rarr;</span>{_talent(b, icons)}</li>"
        for a, b in _unique(swaps)) + "</ul>"


def _take_drop(swaps: list, icons: dict[str, str]) -> str:
    """A build's changes as two columns, what to take and what to drop: the pairs of a swap list are arbitrary when
    many talents change at once."""
    pairs = _unique(swaps)
    take = [b for _a, b in pairs if b]
    drop = [a for a, _b in pairs if a]

    def col(cls: str, title: str, lst: list) -> str:
        return (f"<div class='td-col {cls}'><span class='td-t'>{title}</span><ul>"
                + "".join(f"<li>{_talent(t, icons)}</li>" for t in lst) + "</ul></div>") if lst else ""
    return f"<div class='td'>{col('td-take', 'Take', take)}{col('td-drop', 'Drop', drop)}</div>"


def _row_swaps(r: dict) -> list:
    """The build's swaps; from its taken / dropped names for a result written before they were saved."""
    if "swaps" in r:
        return r["swaps"] or []
    from itertools import zip_longest

    both = set(r.get("take") or []) & set(r.get("drop") or [])  # a name on two nodes: not a change
    drop = [[x, 0] for x in r.get("drop") or [] if x not in both]
    take = [[x, 0] for x in r.get("take") or [] if x not in both]
    return [[a, b] for a, b in zip_longest(drop, take)]


def talents(d: dict) -> str:
    err = d.get("error") or 0.2
    noise = 2 * 2 ** 0.5 * err  # the difference of two sims of this error, at two standard deviations
    rows = [r for r in d.get("rows", []) if r.get("gain") is not None]
    icons = _spell_icons([p for r in rows for p in _row_swaps(r)])
    yours = next((r for r in rows if not _row_swaps(r)), None)
    others = [r for r in rows if r is not yours]
    best = max(others, key=lambda r: r["gain"], default=None)

    def copy(r: dict, label: str, cls: str = "btn ghost") -> str:
        return (f"<button type='button' class='{cls}' data-copy='{e(r['code'])}'>{label}</button>"
                if r.get("code") else "")
    same = f" {yours['players']} of the top players play exactly your build." if yours else ""
    go = bool(best and best["gain"] > noise)
    if go:  # the best build is said once, in the verdict with its Copy button: not again in the list
        others = [r for r in others if r is not best]
    if go:
        n = len(_row_swaps(best))
        head = _verdict("go", f"Change {n} talent{'s' if n != 1 else ''}",
                        f"Played by {best['players']} of the top players: {_pct(best['gain'], 1)} on you on this "
                        f"fight.{same}", _pct(best["gain"], 1))
        head += _swaps(_row_swaps(best), icons) + f"<div class='v-act'>{copy(best, 'Copy the talents', 'btn go')}</div>"
    else:
        head = _verdict("ok", "Keep your talents", f"No build of the top players does better with your character "
                                                   f"on this fight.{same}")
    lines = ""
    for r in sorted(others, key=lambda r: -r["gain"]):
        cls = "pos" if r["gain"] > noise else "neg" if r["gain"] < -noise else ""
        lines += (f"<li class='bd'><div class='bd-swaps'>{_swaps(_row_swaps(r), icons)}<small>played by "
                  f"{r['players']} top players</small></div><div class='bd-side'><span class='l-val {cls or 'same'}'>"
                  f"{_pct(r['gain'], 2 if abs(r['gain']) < 1 else 1) if cls else 'same'}</span>"  # two decimals near
                  f"{copy(r, 'Copy') if cls == 'pos' else ''}</div></li>")  # the noise; a losing build: nothing to copy
    lines = (f"<h3>The top players' other builds, on you</h3><ul class='glist builds'>{lines}</ul>" if lines else "")
    return (f"{head}{lines}"
            f"<p class='ws-fine'>Each build shown by what it changes from yours; "
            f"simmed on your character on {e(d.get('boss', 'the boss'))}. Differences under &plusmn;{noise:.2f}% "
            f"are noise and shown as \"same\".</p>")


def loot(d: dict) -> str:
    err = d.get("error") or 0.2
    rows = d.get("rows", [])
    icons = _item_icons(rows)
    good = [r for r in rows if r["gain"] > 2 * err]
    bad = [r for r in rows if r["gain"] <= 2 * err]
    from_ = list(dict.fromkeys(r["boss"] for r in good if r.get("boss"))) or d.get("bosses", [])  # where they drop
    where = ", ".join(from_[:3]) + ("…" if len(from_) > 3 else "")  # escaped below
    if good:
        head = _verdict("go", "1 item worth it for you" if len(good) == 1 else f"{len(good)} items worth it for you",
                        f"From {e(where)}, at item level {d.get('ilvl')}.", _pct(good[0]["gain"]))
    else:
        head = _verdict("ok", "Nothing here is an upgrade for you", f"From {e(where)}, at item level {d.get('ilvl')}: "
                              "what you wear is already as good or better.")
    def card(r: dict, scale: float, signed: bool = True) -> str:
        return (f"<li class='icard'>{_img(icons.get(r['item_id'], ''))}<span class='l-name'><b>{e(r['name'])}</b>"
                f"<small><span>{e(SLOTS.get(r['slot'], r['slot']))}</span> &middot; {e(r['boss'])}</small></span>"
                f"{_bar(r['gain'], scale, signed)}<span class='l-val {'pos' if r['gain'] > 2 * err else 'neg'}'>"
                f"{_pct(r['gain'])}</span></li>")
    def scale(lst: list[dict]) -> float:  # each list its own scale: a small gain is not lost next to big losses
        return max((abs(r["gain"]) for r in lst), default=1) or 1

    body = f"<ul class='glist items'>{''.join(card(r, scale(good), False) for r in good)}</ul>" if good else ""
    if bad and not good:  # nothing to farm: the closest ones, to see how far
        body += f"<ul class='glist items'>{''.join(card(r, scale(bad[:5])) for r in bad[:5])}</ul>"
    elif bad:  # the rest in a line, no fold (the owner): its count and the closest
        near = ", ".join(f"{e(r['name'])} ({_pct(r['gain'])})" for r in bad[:3])
        body += (f"<p class='ws-fine'>{len(bad)} other {'items are' if len(bad) > 1 else 'item is'} no upgrade; the "
                 f"closest: {near}.</p>")
    evs = [x for x in d.get("ev", []) if x["ev"] > 0]
    ev = ("<h3>Which boss is worth it</h3><p class='ws-fine'>What one kill brings you on average: each item's gain "
          "times its chance to drop.</p><ul class='glist'>" + "".join(
        f"<li><span class='l-name'><b>{e(x['boss'])}</b><small>{x['n']} items for you</small></span>"
        f"{_bar(x['ev'], max(y['ev'] for y in evs), False)}<span class='l-val pos'>{_pct(x['ev'], 2)}</span></li>"
        for x in evs) + "</ul>") if len(evs) > 1 else ""
    return (f"{head}{body}{ev}<p class='ws-fine'>Each item simmed in its slot on your character; differences under "
            f"&plusmn;{2 * err:.2f}% are noise.</p>")


def topgear(d: dict) -> str:
    err = d.get("error") or 0.2
    rows = d.get("rows", [])
    if not rows:
        return _verdict("warn", "Nothing to compare", "No item in your bags could replace what you wear: paste a "
                                "/simc export with your bags.")
    best = rows[0]
    icons = _item_icons([i for r in rows[:4] for c in r["changes"] for i in c["items"]])

    optional: set = set()  # the best set's items a set within the noise does without (a recraft for +0.1%)

    def item(slot: str, i: dict) -> str:
        meta = [SLOTS.get(slot, slot)] + ([str(i["ilvl"])] if i.get("ilvl") else [])
        meta += [i["source"]] if i.get("source") not in ("bags", "equipped", None) else []
        meta += ["optional: within the noise without it"] if (slot, i["name"]) in optional else []
        was = f"<small class='was'>replaces {e(i['was'])}</small>" if i.get("was") else ""
        return (f"<li class='icard'>{_img(icons.get(i.get('item_id') or 0, ''))}<span class='l-name'>"
                f"<b>{e(i['name'] or '?')}</b><small>{' &middot; '.join(f'<span>{e(m)}</span>' for m in meta)}</small>"
                f"{was}</span></li>")

    def new(r: dict) -> list[tuple[str, dict]]:  # what the set puts on; an item it keeps on is no change
        return [(c["slot"], i) for c in r["changes"] for i in c["items"] if i.get("source") != "equipped"]

    def changes(r: dict) -> str:
        return "".join(item(slot, i) for slot, i in new(r))
    good = best["gain"] > 2 * err
    if good:  # a set that puts on fewer of these items and is within the noise of the best: the rest is optional
        mine_ = {(slot, i["name"]) for slot, i in new(best)}
        fewer = [r for r in rows[1:] if best["gain"] - r["gain"] <= 2 * err
                 and {(slot, i["name"]) for slot, i in new(r)} < mine_]
        if fewer:
            least = min(fewer, key=lambda r: len(new(r)))
            optional = mine_ - {(slot, i["name"]) for slot, i in new(least)}
        head = _verdict("go", "Put on these items", f"The best set from your bags{' on ' + e(', '.join(d.get('fights', []))) if d.get('fights') else ''}.",
                        _pct(best["gain"], 2)) + f"<ul class='glist items'>{changes(best)}</ul>"
    else:
        head = _verdict("ok", "Keep what you wear", "No combination of your bags does better (the differences are "
                              "within the error).")
    mine = {(slot, i["name"]) for slot, i in new(best)} if good else set()

    def other(r: dict) -> str:  # a set said by what it does differently from the best one
        put = [(slot, i) for slot, i in new(r) if (slot, i["name"]) not in mine]
        kept = sorted({SLOTS.get(slot, slot) for slot, name in mine} - {SLOTS.get(slot, slot) for slot, _i in new(r)})
        said = [f"<b>{e(i['name'] or '?')}</b> <small>{e(SLOTS.get(slot, slot))}</small>" for slot, i in put]
        said += [f"keeps your {e(k.lower())}" for k in kept]
        return (f"<li><span class='l-val{' pos' if r['gain'] > 2 * err else ''}'>{_pct(r['gain'], 2)}</span>"
                f"<span>{' &middot; '.join(said) or 'the same items, placed otherwise'}</span></li>")
    others = [r for r in (rows[1:6] if good else rows[:5]) if r["changes"]]
    title = "Other good sets, said against the best one (gain over what you wear)" if good else \
        "The closest sets (within the error)"
    more = f"<ul class='glist alts'>{''.join(other(r) for r in others)}</ul>" if others else ""
    return (f"{head}" + (f"<h3>{title}</h3>{more}" if more else "")
            + f"<p class='ws-fine'>Differences under &plusmn;{2 * err:.2f}% are noise.</p>")


def cooldowns(d: dict) -> str:
    labels = {"boss": "For boss damage", "total": "For total damage (pad)", "adds": "On the adds",
              "secondary": "On the secondary targets"}
    out = ""
    for p in d.get("plans", []):
        worth = p["gain"] > 2 * (p.get("error") or 0.2)
        rules = "".join(f"<li><b>{e(r['cd'])}</b><span>{e(r['how'])}</span></li>" for r in p["rules"])
        body = (f"<ul class='rules'>{rules}</ul>" if worth and rules else
                "<p>Press your cooldowns as soon as they are ready: holding them gains nothing here.</p>")
        flags = "".join(f"<p class='ws-fine'>! {e(f)}</p>" for f in p.get("flags", []))
        out += (f"<div class='plan {'go' if worth else 'ok'}'><div class='p-head'><b>{e(labels.get(p['objective'], p['objective']))}</b>"
                f"<span class='v-big'>{_pct(p['gain'], 2) if worth else '&#10003;'}</span></div>{body}{flags}</div>")
    return out or _verdict("warn", "No plan", "The optimization found nothing to compare.")


def _pull(d: dict) -> str:
    """'Your raid's kill of 7:11, next to the top raids of this boss', from 'this boss, kill of 7:11'."""
    import re

    m = re.search(r"(kill|pull) of ([\d:]+)", d.get("fight", ""))
    what = (f"<span>Your raid's {m.group(1)}</span> <span class='num'>{m.group(2)}</span>" if m
            else "<span>Your raid's pull</span>")
    return f"{what} <span>next to the top raids of this boss.</span>"


def review(d: dict) -> str:
    """Who does what in the raid's pull: the targets first (your raid vs the top raids), then each player."""
    from paf import icons

    targets = d.get("targets", [])
    main = next((t["name"] for t in targets if t["main"]), "")
    players = d.get("players", [])
    moves = [p for p in players if p["verdict"] in ("to_target", "to_boss")]
    if moves:
        head = _verdict("go", "1 player can do better for the boss" if len(moves) == 1 else
                        f"{len(moves)} players can do better for the boss", _pull(d))
    else:
        head = _verdict("ok", "Your raid plays like the top raids", _pull(d))
    scale = max((max(t["raid"], t["tops"]) for t in targets), default=1) or 1
    rows = "".join(
        f"<li class='tg'><span class='l-name'><b>{e(t['name'])}</b><small>{'the boss' if t['main'] else ('covered' if t['covered'] else 'not enough')}"
        f"</small></span><span class='cov'><span class='c-raid {'ok' if t['covered'] else 'short'}' style='width:{t['raid'] / scale * 100:.1f}%'></span>"
        f"<span class='c-tops' style='left:{t['tops'] / scale * 100:.1f}%' title='top raids'></span></span>"
        f"<span class='l-val'>{t['raid']:.0%} <small>/ {t['tops']:.0%}</small></span></li>" for t in targets)

    def who(p: dict) -> str:
        ic = icons.spec_any(p["spec"])  # the spec's own icon (DPS round 47)
        mine, habit = p["shares"].get(p["target"], 0.0), p["habit"].get(p["target"], 0.0)
        # short pieces, each a whole text (the translation matches whole texts): numbers and names apart
        def line(target: str, you: float, tops: float) -> str:
            return (f"<span class='p-num'><b>{you:.0%}</b> <span>on</span> <i>{e(target)}</i></span>"
                    f"<span class='p-tops'><span>top players of the spec:</span> <b>{tops:.0%}</b></span>")
        if p["verdict"] == "to_boss":
            say = line(p["target"], mine, habit) + ("<small>Your raid already covers it: that damage is better on "
                                                    "the boss.</small>")
        elif p["verdict"] == "to_target":
            say = line(p["target"], mine, habit) + "<small>Your raid lacks damage there.</small>"
        else:
            say = (line(main, p["shares"].get(main, 0.0), p["habit"].get(main, 0.0)) if p["habit"]
                   else "<small>Spec not measured on this boss.</small>")
        return (f"<li class='pl {p['verdict']}'>{ic}<span class='l-name'><b>{e(p['name'])}</b><small>{e(_spaced(p['spec']))}</small>"
                f"</span><span class='p-say'>{say}</span></li>")
    groups = [("to_target", "Should go on a target"), ("to_boss", "Can move damage to the boss"),
              ("ok", "Play like the top players of their spec"), ("unknown", "Not measured")]
    blocks = ""
    for key, title in groups:
        lst = [p for p in players if p["verdict"] == key]
        if not lst:
            continue
        if key in ("ok", "unknown"):  # nothing to do for them: their names in sight, in one row (no fold)
            chips = "".join(f"<span class='who-chip' title='{e(_spaced(p['spec']))}'>{icons.spec_any(p['spec'])}"
                            f"<b>{e(p['name'])}</b></span>" for p in lst)
            blocks += f"<h3>{e(title)} ({len(lst)})</h3><div class='whos compact'>{chips}</div>"
        else:
            blocks += f"<h3>{e(title)}</h3><ul class='plist'>{''.join(who(p) for p in lst)}</ul>"
    return (f"{head}<h3>Where your raid's damage goes</h3><ul class='glist cov-list'>{rows}</ul>{blocks}"
            "<p class='ws-fine'>Your raid's share of damage on each target, the mark is the top raids'. This compares "
            "habits: it does not know your raid's assignments (a soak, a kick, an add someone must hold).</p>")


def comp(d: dict) -> str:
    """Who hits what: per target, the specs of the raid that do the most damage on it, and who should hit it."""
    from paf import icons

    boss = d.get("boss", "")
    targets = d.get("targets", [])

    def ic(spec: str, size: str = "medium") -> str:
        return icons.spec_any(spec, size)  # the spec's own icon (DPS round 47)

    def names(lst: list) -> str:
        return "".join(f"<span class='who-chip'>{ic(p['spec'])}<b>{e(p['name'])}</b></span>" for p in lst)

    def roster(t: dict) -> str:
        """One row of players, each with its state (fresh DPS review: three chip groups, a player in two): → put on
        it, ✓ on it in your pull, ✗ hardly hit it in your pull."""
        sets = {k: {p["name"] for p in t.get(k) or []} for k in ("proposed", "pulled", "missed")}
        people = list({p["name"]: p for k in ("proposed", "pulled", "missed") for p in t.get(k) or []}.values())
        top = t["ranking"][0] if t.get("ranking") else None  # its best spec's players put on another target: said
        away = {p["name"]: (p, o["name"]) for o in targets if o is not t for p in o.get("proposed") or []}
        sent = [(away[n][0], away[n][1]) for n in (top or {}).get("players", [])
                if n in away and n not in {p["name"] for p in people}]  # (fresh DPS review: Ixuu, 26k, no mark)
        if not people and not sent:
            return ""
        chips = []
        for p in people:
            n = p["name"]
            marks = [("go", "&rarr;", "put them on it")] if n in sets["proposed"] else []  # the pick always shown,
            # "→ ✓" when already there (fresh DPS review: the → count under the header's)
            marks += [("ok", "&#10003;", "on it in your pull")] if n in sets["pulled"] else []
            marks += [("warn", "&#10007;", "hardly hit it in your pull")] if n in sets["missed"] else []
            chips.append(f"<span class='who-chip st-{marks[0][0]}' title='{e(n)}: {', '.join(m[2] for m in marks)}'>"
                         f"{ic(p['spec'])}<b>{e(n)}</b>" + "".join(f"<i class='st {c}'>{g}</i>" for c, g, _w in marks)
                         + "</span>")
        for p, other in sent:
            chips.append(f"<span class='who-chip st-away' title='{e(p['name'])}: put on {e(other)}'>{ic(p['spec'])}"
                         f"<b>{e(p['name'])}</b><i class='st away'>&#8599; {e(other)}</i></span>")
        said = [(c, g, w) for c, g, w in (("go", "&rarr;", "put them on it"), ("ok", "&#10003;", "on it in your pull"),
                                          ("warn", "&#10007;", "hardly hit it"),
                                          ("away", "&#8599;", "put on another target"))
                if f"class='st {c}'" in "".join(chips)]
        key = " ".join(f"<span><i class='st {c}'>{g}</i> {w}</span>" for c, g, w in said)
        return f"<p class='lab roster-key'>{key}</p><div class='whos'>{''.join(chips)}</div>"

    assigned = [t for t in targets if t["players"]]
    if not targets:
        return _verdict("ok", "Nothing to assign on this boss", "<span>The top raids put their damage on the boss.</span>")
    if assigned:
        head = ("<p class='ws-lead'>The specs of your raid that do the most damage on "
                "each target, from the top kills of this boss.</p>")
    else:
        head = _verdict("ok", "No add assigned", "<span>No add is assigned in the top raids: the whole raid "
                        "switches.</span>")
    cards = ""
    for t in targets:
        ranking = "".join(
            f"<li>{ic(r['spec'])}<span class='l-name'><b>{e(_spaced(r['spec']))}</b><small>{e(', '.join(r['players']))}</small>"
            f"</span><span class='l-val'>{r['dps'] / 1000:,.0f}k</span></li>" for r in t["ranking"])
        if t["second_boss"]:
            kind = "Second boss"
            say = (f"<p><span>The top raids split their damage:</span> <b class='num'>{t['main']:.0%}</b> "
                   f"<span>on</span> <i>{e(boss)}</i>, <b class='num'>{t['tops']:.0%}</b> <span>on</span> "
                   f"<i>{e(t['name'])}</i>.</p><p class='lab'>The specs of your raid that hit both bosses the hardest"
                   "</p>")
        elif t["players"]:
            kind = "Whole raid" if t["whole_raid"] else "Assigned"
            say = (f"<p><span>{'Everyone hits it while it is up; in the top raids,' if t['whole_raid'] else 'In the top raids,'}"
                   f"</span> <b class='num'>{t['players']}</b> <span>players {'also ' if t['whole_raid'] else ''}"
                   "stay on it the whole time</span></p>"
                   "<p class='lab'>The specs of your raid that do the most damage on it</p>")
        else:
            kind = "Whole raid"
            say = ("<p>In the top raids, the whole raid hits it.</p>"
                   "<p class='lab'>The specs of your raid that do the most damage on it</p>")
        block = f"<ul class='rank'>{ranking}</ul>" if ranking else ""
        block += roster(t)
        cards += (f"<div class='job'><div class='j-head'><b>{e(t['name'])}</b><small>{kind}</small></div>{say}{block}"
                  "</div>")
    both = (" (those assigned to it for an assigned target" if any(t["players"] and not t["whole_raid"] for t in targets)
            else "")
    if any(t["second_boss"] for t in targets):
        both += "; on both bosses for a second boss" if both else " (on both bosses for a second boss"
    both += ")" if both else ""
    note = (f"DPS on the target of each spec&#39;s players in the top kills of this boss{both}. It compares specs, "
            "not your players&#39; skill, and does not know your strategy.")  # on hover (DPS rounds 46-51)
    return (f"{head}<div class='jobs wide'>{cards}</div><p class='ws-fine'><span class='pill' title='{note}'>"
            "? how it is read</span></p>")

def _mmss(t: float | None) -> str:
    if t is None or t == float("inf"):
        return "&ndash;"
    return f"{int(t // 60)}:{int(t % 60):02d}"


def wipe(d: dict) -> str:
    """The best pull in detail: when the boss would have died, the boss health curves, the deaths and their cost."""
    from paf import icons

    k = d.get("kill", {})
    longest = d.get("longest_kill") or 0
    big = _mmss(k.get("no_deaths_share"))
    head = _verdict("go", f"Boss at {d['left']:.1%} after {_mmss(d['duration'])}",
                    f"<span>Without the deaths, and with the top kills' share of damage on the boss:</span> "
                    f"<span>kill at</span> <span class='num'>{big}</span>.", big)
    tiles = "".join(
        f"<div class='kt {cls}'><small>{label}</small><b>{_mmss(k.get(key))}</b></div>"
        for key, label, cls in (("as_is", "As played", ""), ("no_deaths", "Without the deaths", ""),
                                ("no_deaths_share", "And the top kills' boss share", "go"),
                                ("like_tops", "Like the top players of each spec", "go")) if key in k)
    tiles += (f"<div class='kt'><small>Top kills</small><b>{_mmss(d.get('median_kill'))}</b>"
              f"<span><span>longest</span> {_mmss(longest)}</span></div>")
    # boss health curves over the pull
    curves = d.get("curves", {})
    n = max((len(v) for v in curves.values()), default=0)
    span = max(d["duration"], longest, 1)
    W, H, L, B = 640, 220, 40, 26

    def pts(vals: list[float]) -> str:
        return " ".join(f"{L + i * 15 / span * (W - L - 10):.1f},{10 + (1 - v) * (H - B - 20):.1f}"
                        for i, v in enumerate(vals))
    lines = ""
    for key, cls in (("as_is", "c-now"), ("no_deaths", "c-alive"), ("no_deaths_share", "c-best"),
                     ("like_tops", "c-tops")):
        if curves.get(key):
            lines += f"<polyline class='{cls}' points='{pts(curves[key])}'/>"
    xk = L + longest / span * (W - L - 10)
    ticks = "".join(f"<text x='{L + t / span * (W - L - 10):.1f}' y='{H - 6}' class='tk'>{int(t // 60)}:00</text>"
                    for t in range(0, int(span) + 1, 120))
    deaths = d.get("deaths", [])
    marks = "".join(f"<line class='dm' x1='{L + x['t'] / span * (W - L - 10):.1f}' x2='{L + x['t'] / span * (W - L - 10):.1f}' "
                    f"y1='10' y2='{H - B}'/>" for x in deaths)
    svg = (f"<svg class='hp' viewBox='0 0 {W} {H}' role='img' aria-label='Boss health over the pull'>"
           f"<line class='ax' x1='{L}' x2='{W - 10}' y1='{H - B}' y2='{H - B}'/>"
           f"<text x='4' y='16' class='tk'>100%</text><text x='4' y='{H - B}' class='tk'>0%</text>{ticks}{marks}"
           f"<line class='kl' x1='{xk:.1f}' x2='{xk:.1f}' y1='10' y2='{H - B}'/>{lines}</svg>"
           "<div class='legend'><span class='c-now'>As played</span><span class='c-alive'>Without the deaths</span>"
           "<span class='c-best'>And the top kills' boss share</span><span class='c-tops'>Like the top players of "
           "each spec</span><span class='kl'>Longest top kill</span>"
           "<span class='dm'>A death</span></div>") if n else ""

    def who(x: dict) -> str:
        ic = icons.spec_any(x["spec"])
        back = (f"<span>back at</span> {_mmss(x['back'])}" if x["back"] is not None else "<span>never back</span>")
        return (f"<li>{ic}<span class='l-name'><b>{e(x['name'])}</b><small><span>died at</span> {_mmss(x['t'])} "
                f"&middot; {back}</small></span><span class='l-val neg'>&minus;{x['lost']:.1%}</span></li>")
    lost = sum(x["lost"] for x in deaths)
    death_html = ""
    if deaths:
        death_html = (f"<h3>The deaths: <span class='num'>{lost:.1%}</span> of the boss's health</h3>"
                      f"<ul class='glist items three'>{''.join(who(x) for x in sorted(deaths, key=lambda x: -x['lost']))}</ul>")
    share = (f"<h3>The damage off the boss</h3><p><span>Your raid put</span> <b class='num'>{d['raid_share']:.0%}</b> "
             f"<span>of its damage on the boss, the top kills</span> <b class='num'>{d['tops_share']:.0%}</b>.</p>")
    culprits = [c for c in d.get("culprits", []) if c["lost_alive"] + c["lost_dead"] >= 0.002]

    def culprit(c: dict) -> str:
        ic = icons.spec_any(c["spec"])
        why = []
        if c["tops_dps"]:
            why.append(f"<span class='p-num'><span>on the boss while alive:</span> <b>{c['alive_dps'] / 1000:,.0f}k</b> "
                       f"<span>top players of the spec:</span> <b>{c['tops_dps'] / 1000:,.0f}k</b></span>")
        if c["lost_dead"] >= 0.001:
            why.append(f"<span class='p-tops'><span>deaths:</span> <b>&minus;{c['lost_dead']:.1%}</b></span>")
        chips = "".join(f"<span class='chip drop'>{e(t)}</span>" for t in c["pad_talents"])
        if chips:
            why.append(f"<span class='p-tops'>Talents the padders take more:</span><span class='chips'>{chips}</span>")
        chips = "".join(f"<span class='chip add'>{e(t)}</span>" for t in c["boss_talents"])
        if chips:
            why.append(f"<span class='p-tops'>Talents the boss top takes more:</span><span class='chips'>{chips}</span>")
        lost = c["lost_alive"] + c["lost_dead"]
        return (f"<li class='pl'>{ic}<span class='l-name'><b>{e(c['name'])}</b><small>&minus;{lost:.1%}</small></span>"
                f"<span class='p-say'>{''.join(why)}</span></li>")
    culprit_html = ""
    if culprits:
        culprit_html = ("<h3>Who lost the most boss damage</h3><p class='ws-fine'>Share of the boss's health, next to "
                        "the median boss DPS of the top kills' players of the same spec.</p><ul class='plist'>"
                        + "".join(culprit(c) for c in culprits) + "</ul>")
    return (f"{head}<div class='kts'>{tiles}</div>{svg}{culprit_html}{death_html}{share}<p class='ws-fine'>From your log, 15 s at a "
            "time. A dead player loses the boss damage they did per 15 s before dying, until a battle res; the deaths "
            "of the wipe itself are left out. The boss share part is an upper bound: a longer pull sees more adds. "
            "A kill past the end of the pull is extrapolated at the boss damage of its last minute.</p>")

def night(d: dict) -> str:
    """The raid night: per player, then per pull."""
    from paf import icons

    pulls = d.get("pulls", [])
    summary = d.get("summary", {})
    ic_of = d.get("icons", {})

    def ic(name: str) -> str:
        return icons.spec_any(ic_of[name]) if ic_of.get(name) else _img("")
    deaths = sum(v["deaths"] for v in summary.values())
    bare = sum(v["bare"] for v in summary.values())
    wipes = any(not r["kill"] for r in pulls)  # the deaths of a wipe itself are left out; a kill keeps them all
    said = (f"{deaths} {'death' if deaths == 1 else 'deaths'}{' before the wipes' if wipes else ''}" if deaths
            else "no death")
    head = _verdict("warn" if bare else "ok", f"{len(pulls)} {'pull' if len(pulls) == 1 else 'pulls'}, {said}",
                    f"<span>Died without a healthstone or a health potion first:</span> <span class='num'>{bare}</span>"
                    if bare else "")  # none: the title says it all (fresh DPS review: a restating line)
    rows = ""
    clean = [n for n, v in summary.items() if not (v["deaths"] or v["bare"] or v["healthstone"] or v["health"])
             and v["pulls_damage_potion"] >= len(pulls)]  # a row of zeros says nothing: one line for them (DPS
    # round 10: 20 rows, almost all zeros, for "1 pull, no death")
    for name, v in sorted(summary.items(), key=lambda x: (-x[1]["bare"], -x[1]["deaths"])):
        if name in clean:
            continue
        pot = v["pulls_damage_potion"]
        bare = v["bare"] >= 3 and v["bare"] * 2 >= v["deaths"]  # one rule a column, red only past it (a fresh review:
        few = pot * 2 < len(pulls)  # the whole column was red, and 0/35 red but 4/35 not)
        rows += (f"<tr><td class='who-c'>{ic(name)}<b>{e(name)}</b></td><td class='n'>{v['deaths']}</td>"
                 f"<td class='n {'bad' if bare else ''}'>{v['bare']}</td><td class='n'>{v['healthstone']}</td>"
                 f"<td class='n'>{v['health']}</td><td class='n {'bad' if few else ''}'>{pot}/{len(pulls)}</td></tr>")
    table = (f"<div class='scroll'><table class='night'><tr><th>Player</th><th class='n'>Deaths</th><th class='n'>Without a "
             f"healthstone or potion</th><th class='n'>Healthstones</th><th class='n'>Health potions</th><th class='n'>"
             f"Pulls with a damage potion</th></tr>{rows}"
             "</table></div><p class='ws-fine'>Red: half or more of a player's deaths (3 or more) with nothing "
             "pressed first; a damage potion in fewer than half the pulls.</p>") if rows else ""
    if clean:
        table += (f"<p class='night-ok'>&#10003; {len(clean)} {'player' if len(clean) == 1 else 'players'}: no death, "
                  "a damage potion every pull: <span class='whos'>"
                  + "".join(f"<span class='who-chip'>{ic(n)}<b>{e(n)}</b></span>" for n in sorted(clean)) + "</span></p>")
    detail = ""
    bosses = len({r["boss"] for r in pulls}) > 1  # one boss all night: its name on every card says nothing
    for i, r in enumerate(pulls, 1):
        dead = sorted(((min(p["deaths"]), n, p["bare"]) for n, p in r["players"].items() if p["deaths"]))
        end = ("<span class='kill'>Kill</span>" if r["kill"]
               else f"<span>wipe at</span> <span class='num'>{(r['left'] or 0):.0%}</span>")
        first = dead[0][0] if dead else 0

        def chip(t: float, n: str, b: bool, first: float = first) -> str:  # the first death (and who died with
            # it, in the same second): marked
            cls = " ".join(c for c in ("bare" if b else "", "first" if t - first < 1 else "") if c)
            return f"<span class='who-chip {cls}'>{ic(n)}<b>{e(n)}</b> {_mmss(t)}</span>"
        groups: list[list] = []  # three or more in the same second: one mechanic, one chip (a fresh review: 9 chips
        for x in dead:  # all ringed "first" at 0:44)
            if groups and x[0] - groups[-1][0][0] < 1:
                groups[-1].append(x)
            else:
                groups.append([x])
        who, shown = "", 0
        for g in groups:
            if len(g) >= 3:
                names = ", ".join(n for _t, n, _b in g)
                who += (f"<span class='who-chip{' first' if g[0][0] - first < 1 else ''}'><b>{len(g)} at once</b> "
                        f"{_mmss(g[0][0])}</span><small class='at-once'>{e(names)}</small>")
            else:
                who += "".join(chip(t, n, b) for t, n, b in g if (shown := shown + 1) <= 12)
        who += f"<span class='more-n'>+{shown - 12}</span>" if shown > 12 else ""
        title = f"Pull {i}" + (f" &middot; {e(r['boss'])}" if bosses else "")
        detail += (f"<li><div class='j-head'><b>{title}</b><small><span class='num'>{_mmss(r['duration'])}</span>"
                   f" &middot; {end}</small></div><div class='whos'>{who or '<small>no death</small>'}</div></li>")
    by_pull = (f"<h3>Pull by pull ({len(pulls)})</h3><p class='night-key'><span class='who-chip first'>"
               "<b>first</b></span><span>the first death of the pull</span><span class='who-chip bare'><b>red</b>"
               "</span><span>died without a healthstone or a health potion first</span></p>"
               f"<ul class='pulls'>{detail}</ul>"  # in sight, no fold
               if len(pulls) > 1 else "")  # one pull: the table above says it all
    return (f"{head}<h3>Over the night</h3>{table}{by_pull}<p class='ws-fine'>Read from the casts of the log: a damage "
            "potion counts from 10 s before the pull (the pre-pot). A wipe's deaths stop at the one that leaves half "
            "the raid dead: the rest is the wipe itself.</p>")

def _other_build(pl: dict) -> tuple[list[str], list[str]]:
    """The abilities that deal damage in one pull only, (B's, A's): another build (a talent, an item's effect), so the
    gap between the two pulls is not only how they were played. An ability counts from 2% of that pull's damage."""
    rows = pl.get("abilities") or []
    only_b = [r["name"] for r in rows if not r["a"] and r["b"] >= 0.02 * (pl.get("dps_b") or 1)]
    only_a = [r["name"] for r in rows if not r["b"] and r["a"] >= 0.02 * (pl.get("dps_a") or 1)]
    return only_b, only_a


def pulldiff(d: dict) -> str:
    """Two pulls side by side: another build first when there is one, the highlights, the boss health, then the
    player's detail. A and B are names, not good and bad: A outlined and dashed, B solid."""
    from paf import icons

    a, b = d.get("a", {}), d.get("b", {})
    pl = d.get("player")
    pulls = (f"<span class='pab a'>A</span> <span>{e(a.get('label', ''))}</span> &middot; "
             f"<span class='pab b'>B</span> <span>{e(b.get('label', ''))}</span>")
    only_b, only_a = _other_build(pl) if pl else ([], [])
    if only_b or only_a:  # the build first: the rest of the page reads differently
        took = ", ".join(e(n) for n in only_b) or "nothing new"
        head = _verdict("ok", f"{e(pl['name'])}: other talents in pull B",
                        f"<span class='pab b'>B</span> <b class='bd-new'>{took}</b>"
                        + (f" <span>instead of</span> <s>{', '.join(e(n) for n in only_a)}</s>" if only_a else "")
                        + f"</p><p>{pulls}")
    else:
        head = _verdict("ok", f"{e(pl['name'])}: pull B next to pull A" if pl else "Pull B next to pull A", pulls)
    hl = "".join(f"<li class='{h['kind']}'><span class='hm'>{'&#8593;' if h['kind'] == 'good' else '&#8595;'}</span>"
                 f"<span>{e(h['text'])}</span></li>" for h in d.get("highlights", []))
    out = head + (f"<h3>What changed, biggest first</h3><ul class='hl'>{hl}</ul>" if hl else "")
    curves = d.get("curves", {})
    span = max(a.get("duration", 0), b.get("duration", 0), 1)
    W, H, L, B, T = 1100, 240, 46, 26, 10
    vals = [v for k in ("a", "b") for v in curves.get(k, [])]
    lo = max(0.0, int(min(vals, default=0) * 10) / 10)  # the y axis from the 10% under the lowest point
    if lo >= 1:
        lo = 0.9

    def y(v: float) -> float:
        return T + (1 - v) / (1 - lo) * (H - B - T)

    def x(t: float) -> float:
        return L + t / span * (W - L - 10)

    def pts(vals: list[float]) -> str:
        return " ".join(f"{x(i * 15):.1f},{y(v):.1f}" for i, v in enumerate(vals))
    if curves:
        step = 30 if span < 300 else 60 if span < 600 else 120
        ticks = "".join(f"<text x='{x(t):.1f}' y='{H - 6}' class='tk' text-anchor='middle'>{_mmss(t)}</text>"
                        for t in range(0, int(span) + 1, step))
        grid = "".join(f"<line class='gl' x1='{L}' x2='{W - 10}' y1='{y(v / 10):.1f}' y2='{y(v / 10):.1f}'/>"
                       f"<text x='{L - 8}' y='{y(v / 10) + 4:.1f}' class='tk' text-anchor='end'>{v * 10}%</text>"
                       for v in range(round(lo * 10), 11))
        out += (f"<h3>The boss's health</h3><svg class='hp diff' viewBox='0 0 {W} {H}' role='img' "
                f"aria-label='Boss health'>{grid}<line class='ax' x1='{L}' x2='{W - 10}' y1='{H - B}' y2='{H - B}'/>"
                f"{ticks}<polyline class='c-a' points='{pts(curves.get('a', []))}'/>"
                f"<polyline class='c-b' points='{pts(curves.get('b', []))}'/></svg><div class='legend'>"
                "<span class='c-a'>Pull A</span><span class='c-b'>Pull B</span></div>")
    if not pl:
        return out + "<p class='ws-fine'>Pick a player to see their own damage, casts and buffs in both pulls.</p>"
    ic = icons.spec_any(pl["icon"]) if pl.get("icon") else ""

    def k(v: float | None) -> str:
        return "&ndash;" if v is None else f"{v / 1000:,.0f}k"

    def pct(v: float | None) -> str:
        return "&ndash;" if v is None else f"{v:.0%}"
    tiles = [("Damage per second", k(pl["dps_a"]), k(pl["dps_b"]))]
    if k(pl["boss_a"]) != k(pl["dps_a"]) or k(pl["boss_b"]) != k(pl["dps_b"]):  # all on the boss: one tile says it
        tiles.append(("On the bosses", k(pl["boss_a"]), k(pl["boss_b"])))
    tiles.append(("Active", pct(pl["active_a"]), pct(pl["active_b"])))

    def tile(label: str, va, vb) -> str:
        return f"<div class='kt'><small>{label}</small><b>{va} <span>&rarr;</span> {vb}</b></div>"
    out += (f"<h3 class='who-c'>{ic}<span>{e(pl['name'])}</span></h3><div class='kts'>"
            + "".join(tile(*t) for t in tiles) + "</div>")

    def table(title: str, head: tuple[str, str], rows: list[str], last_n: bool = True) -> str:
        return (f"<h3>{title}</h3><div class='scroll'><table class='night'><tr><th>{head[0]}</th><th class='n'>A</th>"
                f"<th class='n'>B</th><th{' class=n' if last_n else ''}>{head[1]}</th></tr>{''.join(rows)}"
                "</table></div>") if rows else ""

    def only(va: float, vb: float) -> bool:  # in one pull only (other talents): neither a gain nor a loss (a review)
        return (not va) != (not vb)

    def kk(v: float, other: float) -> str:
        return "&mdash;" if not v and other else k(v)

    def delta(va: float, vb: float) -> str:
        if only(va, vb):
            return f"<td class='n muted'>only in {'B' if vb else 'A'}</td>"
        cls = "pos" if vb > va else "neg" if vb < va else ""
        sign = "+" if vb > va else "&minus;" if vb < va else ""
        return f"<td class='n {cls}'>{sign}{abs(vb - va) / 1000:,.0f}k</td>"
    out += table("Damage per second of each ability", ("Ability", "Change"), [
        f"<tr><td>{e(r['name'])}</td><td class='n'>{kk(r['a'], r['b'])}</td><td class='n'>{kk(r['b'], r['a'])}</td>"
        f"{delta(r['a'], r['b'])}</tr>" for r in pl.get("abilities", [])])

    def times(ts: list[float], rate: float, dur: float) -> str:
        if ts:
            return " ".join(_mmss(t) for t in ts[:8])
        # no times read for this pull: its count, and says so (a fresh review read "2×" as a value)
        return f"{round(rate * dur / 60)}&times; <span class='muted'>(times not read)</span>" if rate else "&ndash;"

    def when(r: dict) -> str:
        return (f"<span class='pab-s a'>A</span> {times(r['times_a'], r['a'], a.get('duration', 0))} &middot; "
                f"<span class='pab-s b'>B</span> {times(r['times_b'], r['b'], b.get('duration', 0))}")
    out += table("Casts per minute (cooldowns: when)", ("Ability", "Cast at"), [
        f"<tr><td>{e(r['name'])}</td><td class='n'>{r['a']:.1f}</td><td class='n'>{r['b']:.1f}</td>"
        f"<td class='small'>{when(r) if r['cooldown'] else ''}</td></tr>"
        for r in pl.get("casts", [])[:12]], last_n=False)
    def buff(r: dict) -> str:  # a buff's uptime in each pull and its change; one in one pull only is neither
        a, b = (("&mdash;" if not v and only(r["a"], r["b"]) else f"{v:.0%}") for v in (r["a"], r["b"]))
        if only(r["a"], r["b"]):
            change = f"<td class='n muted'>only in {'B' if r['b'] else 'A'}</td>"
        else:
            change = (f"<td class='n {'pos' if r['b'] > r['a'] else 'neg'}'>"
                      + f"{(r['b'] - r['a']) * 100:+.0f} pts".replace("-", "&minus;") + "</td>")
        return f"<td class='n'>{a}</td><td class='n'>{b}</td>{change}"
    out += table("Uptime of your buffs and procs", ("Buff", "Change"), [
        f"<tr><td>{e(r['name'])}</td>{buff(r)}</tr>"
        for r in pl.get("buffs", [])])
    cons = pl.get("consumables", {})
    out += ("<h3>Consumables and deaths</h3><div class='kts'>"
            + "".join(tile(label, cons.get(key, [0, 0])[0], cons.get(key, [0, 0])[1])
                      for key, label in (("healthstone", "Healthstones"), ("health", "Health potions"),
                                         ("damage_potion", "Damage potions")))
            + tile("Deaths", len(pl["deaths"][0]), len(pl["deaths"][1])) + "</div>")
    why = ("the two pulls were played with other talents (abilities that deal damage in one pull only): the gap is "
           "not only gameplay" if only_b or only_a else "the gap is gameplay")
    return out + ("<p class='ws-fine'>Both pulls read from your log, 15 s at a time. The pulls compared by default are "
                  "your worst and your best by your own damage, among those where you did not die and of a similar "
                  f"length; {why}. Buffs that players of other classes also have (a healer's) are left out.</p>")

def _pressed_like_tops(text: str, d: dict) -> bool:
    """A cooldown's "you pressed it N times, it was ready M times" when the top players of the spec press it no more
    often than you: a movement or utility spell pressed when the fight asks, not a point to work on."""
    if ": you pressed it" not in text and ": you never pressed it" not in text:
        return False
    name = text.split(":")[0]
    casts = next((c["casts"] for c in d.get("cooldowns", []) if c["name"] == name), None)
    tops = next((f.get("tops") or "" for f in d.get("findings", [])
                 if f.get("kind") == "cooldown" and f.get("name") == name), "")
    m = re.search(r"press it ([\d.]+) times", tops)
    return casts is not None and m is not None and float(m.group(1)) <= casts


def rotation(d: dict) -> str:
    """A player's rotation: the points to work on, each context's spells next to the rotation's, DoTs, cooldowns."""
    from paf import icons

    ic = icons.spec_any(d.get("spec", ""), "large") if d.get("spec") else ""
    hl = [t for t in d.get("highlights", []) if not _pressed_like_tops(t, d)]
    out = _verdict("ok", f"{e(d['player'])}: your rotation",  # a reading, not an action to take: neutral
                   f"<span>{e(d.get('spec', ''))}</span> &middot; <span>{e(d.get('boss', ''))}</span> &middot; "
                   f"<span>{e(d.get('pull', ''))}</span> &middot; <span class='num'>{_mmss(d.get('duration'))}</span>",
                   pic=f"<span class='v-pic'>{ic}</span>" if ic else "")
    tops = d.get("tops") or {}
    if tops.get("who"):  # the best players say it: the default rotation's own list goes (one cause, one point)
        out += _points(tops, live=bool(d.get("live")))
    else:
        if tops.get("why"):
            out += f"<p class='ws-note'>{e(tops['why'])}</p>"
        if hl:
            out += ("<h3>To work on</h3><ol class='todo'>" + "".join(f"<li>{e(t)}</li>" for t in hl) + "</ol>")
        elif not d.get("live"):
            out += "<p>Nothing stands out next to the rotation: well played.</p>"
    if d.get("live"):
        return out
    cards = ""
    total = sum(c["seconds"] for c in d.get("contexts", [])) or 1
    for c in d.get("contexts", []):
        rows = ""
        for x in c["rows"][:9]:
            mark = x["sim"] if x.get("tops") is None else x["tops"]
            cls_ = "far" if abs(x["player"] - mark) >= 0.08 else ""
            rows += (f"<li class='{cls_}'><span class='l-name'><b>{e(x['name'])}</b><small>{x['per_min']:.1f}/min</small>"
                     f"</span><span class='cov'><span class='c-raid {'short' if cls_ else 'ok'}' "
                     f"style='width:{min(100, x['player'] * 100 / 0.6):.1f}%'></span><span class='c-tops' "
                     f"style='left:{min(100, mark * 100 / 0.6):.1f}%'></span></span>"
                     f"<span class='l-val'>{x['player']:.0%} <small>/ {mark:.0%}</small></span></li>")
        cards += (f"<div class='job ctx'><div class='j-head'><b>{e(c['label'])}</b><small><span class='num'>"
                  f"{_mmss(c['seconds'])}</span> &middot; {c['seconds'] / total:.0%}</small></div>"
                  f"<ul class='glist cov-list'>{rows}</ul></div>")
    if cards:
        whose = "the best players'" if tops.get("who") else "SimulationCraft's default rotation"
        out += (f"<h3>Your spells, by number of targets</h3><p class='ws-fine'>Bar: your share of casts in {e(d['pull'])}; "
                f"mark: {whose}; amber: 8 points or more away.</p>"
                f"<div class='jobs wide'>{cards}</div>")
    if tops.get("dots"):
        out += "<h3>Your DoTs on the main target</h3><ul class='glist cov-list'>" + "".join(
            f"<li><span class='l-name'><b>{e(x['name'])}</b></span><span class='cov'><span class='c-raid "
            f"{'short' if x['player'] < x['tops'] - 0.08 else 'ok'}' style='width:{x['player'] * 100:.1f}%'></span>"
            f"<span class='c-tops' style='left:{min(100, x['tops'] * 100):.1f}%'></span></span><span class='l-val'>"
            f"{x['player']:.0%} <small>/ {x['tops']:.0%}</small></span></li>" for x in tops["dots"]) + "</ul>"
    dots = [] if tops.get("dots") else d.get("dots", [])
    if dots:
        out += "<h3>Your DoTs</h3><ul class='glist items three'>" + "".join(
            f"<li><span class='dot-ic'>{x['uptime']:.0%}</span><span class='l-name'><b>{e(x['name'])}</b><small>"
            f"<span>refreshed too early</span> {x['early']}/{x['refreshes']} &middot; <span>median left</span> "
            f"{x['median_left']:.1f} s &middot; <span>window</span> {0.3 * x['duration']:.1f} s"
            + ("<br><span>as often as the rotation casts it: its own way</span>" if x.get("like_rotation") else "")
            + f"</small></span><span class='l-val {'neg' if not x.get('like_rotation') and x['early'] / x['refreshes'] >= 0.3 else ''}'>"
            f"{x['early'] / x['refreshes']:.0%}</span></li>" for x in dots if x["refreshes"]) + "</ul>"
    cds, held = d.get("cooldowns", []), set(d.get("held", []))
    if cds:
        out += "<h3>Your cooldowns</h3><ul class='glist items three cds'>" + "".join(
            f"<li><span class='pips'>{'&#9679;' * x['casts']}{'&#9675;' * max(0, x['possible'] - x['casts'])}</span>"
            f"<span class='l-name'><b>{e(x['name'])}</b><small><span>every</span> {x['cooldown']:.0f} s &middot; "
            f"{' '.join(_mmss(t) for t in x['times'][:8])}"
            + (" &middot; held like the best players" if x["name"] in held else "") + "</small></span><span class='l-val "
            f"{'' if x['name'] in held else 'neg' if x['casts'] < x['possible'] else 'pos'}'>{x['casts']}/{x['possible']}</span></li>"
            for x in cds) + "</ul>"
    buffs = d.get("buffs", [])
    if buffs:
        out += ("<h3>Your buffs next to the top players'</h3><ul class='glist cov-list'>" + "".join(
            f"<li><span class='l-name'><b>{e(b['name'])}</b><small><span>top players of your spec:</span> "
            f"{b['tops']:.0%}</small></span><span class='cov'><span class='c-raid "
            f"{'short' if b['player'] < b['tops'] else 'ok'}' style='width:{b['player'] * 100:.1f}%'></span>"
            f"<span class='c-tops' style='left:{b['tops'] * 100:.1f}%' title='top players'></span></span>"
            f"<span class='l-val'><small>you</small> {b['player']:.0%}</span></li>" for b in buffs[:8]) + "</ul>")
    waste = [w for w in d.get("waste", []) if w["capped"]]
    if waste:
        out += "<h3>Resource lost</h3><ul class='hl'>" + "".join(
            f"<li class='bad'><span class='hm'>!</span><span>{e(w['builder'])}: {w['capped']}/{w['casts']} "
            f"<span>at full</span> {e(w['resource'])}</span></li>" for w in waste) + "</ul>"
    return out + ("<p class='ws-fine'>A gap is a reading, not a fault: a mechanic, a movement or an assignment can "
                  "explain it.</p>")


def _number(kind: str, v: float) -> str:
    """A point's number as its unit says it: a share, presses a minute, seconds into the phase."""
    return f"{v:.1f}/min" if kind == "press" else f"{v:+.0f} s" if kind == "place" else f"{v:.0%}"


def _points(tops: dict, live: bool = False) -> str:
    """What to change, from the best players of the spec: at most five rows, what the sim confirms first."""
    from paf import icons

    pulls = tops.get("pulls") or 1
    out = (f"<h3>{'Next pull' if live else 'To work on'}</h3><p class='ws-fine'>Your {'last ' if live else ''}"
           f"{f'{pulls} pulls' if pulls > 1 else 'pull'} next to {e(tops['who'])}.</p>")
    rows = ""
    for p in tops.get("points", []):
        gain = p.get("gain")
        if gain is None:
            badge = "" if live else "<span class='pt-g none'>not simmed</span>"
        elif p.get("firm"):
            badge = f"<span class='pt-g pos' title='&plusmn;{p.get('noise') or 0:.1f}'>{_pct(gain)}<small>in the sim</small></span>"
        else:
            badge = "<span class='pt-g none'>no gain<small>in the sim</small></span>"
        seen = f"{p['pulls']}/{p['of']} pulls" if p.get("of", 1) > 1 else ""
        link = (f"<a href='{e(p['link'])}' target='_blank' rel='noopener'>pull {p['pull']} &#8599;</a>" if p.get("link")
                else "")
        art = icons.img(p.get("icon") or ("inv_misc_pocketwatch_01" if p["kind"] == "activity" else ""), "medium", "it-ic") or "<span class='it-ic none'></span>"
        rows += (f"<li>{badge}{art}<span class='pt-t'><b>{e(p['text'])}</b><span>Best players: <b>{e(p['tops'])}</b></span>"
                 f"</span><small>{' &middot; '.join(x for x in (seen, link) if x)}</small></li>")
    out += (f"<ol class='pts{' live' if live else ''}'>{rows}</ol>" if rows else
            "<p>You play it like the best players of your spec: nothing stands out.</p>")
    if tops.get("price") == "prepare":
        out += "<p class='ws-fine'><a href='/'>Prepare this boss</a> to put a % on when to press your cooldowns.</p>"
    elif tops.get("price") == "unconfirmed":
        out += ("<p class='ws-fine'>No % on when to press your cooldowns: this boss's damage window is not confirmed "
                "yet.</p>")
    if tops.get("progress"):
        when = "This pull against the ones before" if live else "Since your last night on this boss"
        out += f"<h3>{when}</h3><ul class='pt-p'>" + "".join(
            f"<li><b>{e(x['what'])}</b><span>{_number(x['kind'], x['before'])} &rarr; <b>{_number(x['kind'], x['now'])}"
            f"</b></span><small>best players: {e(x['tops'])}</small></li>" for x in tops["progress"]) + "</ul>"
    if tops.get("alike"):
        out += ("<p class='pt-ok'><b>Already like the best players, keep it:</b> " + ", ".join(map(e, tops["alike"]))
                + "</p>")
    if tops.get("dropped"):
        out += (f"<p class='ws-fine'>Simmed without {', '.join(SLOTS.get(x, x) for x in tops['dropped'])}: this "
                f"SimulationCraft does not know the item yet.</p>")
    return out


def bonusroll(d: dict) -> str:
    """Bonus rolls: each boss ranked by the mean gain of one roll (its usable items, losses as 0), its best item."""
    evs = sorted(d.get("ev", []), key=lambda x: -x["ev"])
    rows = d.get("rows", [])
    err = d.get("error") or 0.2
    try:  # the bosses' portraits (paf.bossimg), by name
        from paf.web import _encounters

        ids = {x.name: x.id for x in _encounters()}
    except Exception:  # noqa: BLE001 - offline: no portraits
        ids = {}
    if not evs or evs[0]["ev"] <= 0:
        return _verdict("ok", "No boss is worth a bonus roll for you",
                        "<span>Nothing they drop beats what you wear.</span>")
    top = evs[0]
    if top["ev"] < 2 * err:  # the best is within the noise of the sims: no boss stands out
        head = _verdict("ok", "No boss stands out for a bonus roll",
                        f"<span>The best mean gain of a roll is under the noise of the sims (&plusmn;{2 * err:.2f}%): "
                        "spend your rolls where you like, or try a higher difficulty.</span>", _pct(top["ev"], 2))
    else:
        head = _verdict("go", f"Bonus roll on {top['boss']} first",
                        "<span>The mean gain of one roll: every item it can give you counts, an item that is no "
                        "upgrade counts as 0.</span>", _pct(top["ev"], 2))
    scale = max(x["ev"] for x in evs) or 1
    out = ""
    for i, x in enumerate(evs, 1):
        mine = [r for r in rows if r["boss"] == x["boss"]]
        ups = [r for r in mine if r["gain"] > 2 * err]
        best = max(mine, key=lambda r: r["gain"], default=None)
        face = (f"<img class='br-face' src='/bossimg/{ids[x['boss']]}.png' alt='' loading='lazy' "
                f"onerror=\"this.remove()\">" if x["boss"] in ids else "")
        best_txt = (f"<span>best:</span> {e(best['name'])} <b class='pos'>{_pct(best['gain'])}</b>"
                    if best and best["gain"] > 2 * err else "<span>no real upgrade</span>")
        out += (f"<li class='br'><span class='br-rank'>{i}</span>{face}<span class='l-name'><b>{e(x['boss'])}</b>"
                f"<small><span>upgrades:</span> {len(ups)}/{x['n']} &middot; {best_txt}</small></span>"
                f"{_bar(x['ev'], scale, any(y['ev'] < 0 for y in evs))}<span class='l-val {'pos' if x['ev'] > 0 else ''}'>{_pct(x['ev'], 2)}</span>"
                "</li>")
    return (f"{head}<h3>Every boss, best roll first</h3><ul class='glist brs'>{out}</ul>"
            f"<p class='ws-fine'>Each item simmed in its slot on your character, at item level {d.get('ilvl')}; "
            f"a roll gives one item of the boss's loot for your spec, any of them alike. Gains under "
            f"&plusmn;{2 * err:.2f}% are noise.</p>")

def specgear(d: dict) -> str:
    """Which spec and which gear: the verdict, each spec on you in the top players' gear, your kills."""
    rows = [r for r in d.get("rows", []) if r.get("sim")]
    mine = next((r for r in rows if r["spec"] == d.get("mine")), None)
    others = [r for r in rows if r is not mine]
    best = max(others, key=lambda r: r["sim"], default=None)
    big = _pct(100 * (best["sim"] / mine["sim"] - 1)) if d.get("verdict") == "go" and best and mine else ""
    title, sentence = d.get("title") or "", d.get("sentence") or ""
    if sentence.startswith(title + ": "):  # "Stay Subtlety: it sims..." under the title "Stay Subtlety"
        sentence = sentence[len(title) + 2:]
        sentence = sentence[:1].upper() + sentence[1:]
    head = _verdict(d.get("verdict") or "ok", e(title), e(sentence), big)
    ilvl = d.get("ilvl", 334)
    lines = ""
    if mine:
        scale = max((abs(100 * (r["sim"] / mine["sim"] - 1)) for r in rows), default=1) or 1
        for r in sorted(rows, key=lambda r: -r["sim"]):
            gain = 100 * (r["sim"] / mine["sim"] - 1)
            noise = 2 * ((r.get("error") or 0) ** 2 + (mine.get("error") or 0) ** 2) ** 0.5
            tops = 100 * (r["tops"] / mine["tops"] - 1)
            who = "your spec" if r is mine else f"the top players {_pct(tops, 0)} against the top {e(mine['label'])}"
            lines += (f"<li><span class='l-name'><b>{e(r['label'])}</b><small>{r['sim']:,.0f} DPS on you &middot; "
                      f"{who}</small></span>{_bar(gain, scale)}<span class='l-val "
                      f"{'pos' if gain > noise else 'neg' if gain < -noise else ''}'>"
                      f"{'&ndash;' if r is mine else _pct(gain)}</span></li>")
    kills = d.get("kills") or {}
    now = d.get("now")

    def k(v: float) -> str:
        return f"{v / 1000:,.0f}k"
    tiles = ""
    if now and kills.get("n"):  # your sim, your kills and the top players' figure, side by side
        tiles = (f"<div class='kts'><div class='kt'><small>Your sim, as you are</small><b>{k(now)}</b></div>"
                 f"<div class='kt'><small>Your best kill here</small><b>{k(kills['best'])}</b><span>"
                 f"{kills['n']} ranked {'kill' if kills['n'] == 1 else 'kills'} &middot; {kills['best'] / now:.0%} of "
                 f"your sim</span></div>"
                 + (f"<div class='kt'><small>Top {e(mine['label'])} players</small><b>{k(mine['tops'])}</b>"
                    "<span>median of the top 100</span></div>" if mine and mine.get("tops") else "")
                 + "</div>")
    you = tiles or (f"<p>{e(d['kills_sentence'])}</p>" if d.get("kills_sentence") else "")
    if d.get("gear_sentence"):  # what the gear is worth, and where to act on it
        you += (f"<p class='sg-gear'><span>{e(d['gear_sentence'])}</span> <a class='btn ghost' href='/tool/gear'>"
                "What to equip and farm first</a></p>")
    notes = "".join(f"<p class='ws-fine'>{e(n)}</p>" for n in d.get("notes") or [])
    return (f"{head}<h3>Each spec on you, in the top players' gear at {ilvl}</h3><ul class='glist'>{lines}</ul>"
            f"<h3>You, your kills and your gear</h3>{you}{notes}"
            f"<p class='ws-fine'>Boss damage per second on the fight rebuilt from the top kills. The top players' "
            f"figure is the median of the top 100 of each spec. Each spec is simmed in the set its top "
            f"{d.get('gear_tops', 20)} players wear most, slot by slot, at item level {ilvl}, with the best of three "
            f"builds in the sim: the one its top players play most, the one SimulationCraft ships, and yours for "
            f"your spec.</p>")


def enchant_table(d: dict) -> str:
    """What to do slot by slot (a fresh review: a ✓ on 2 rows of 21 said neither what you wear nor what to put):
    "Hands: X → Y +0.44%" for each change the sims pick (beyond their noise), then the slots where yours is already
    the best or within the noise, in one line. The top players' other choices are losses on your set: not listed."""
    err = d.get("error") or 0

    def slot(r: dict) -> str:
        return SLOTS.get(r["slot"], r["slot"].replace("_", " ").capitalize()) if r["slot"] else "Every socket"
    by: dict[str, list[dict]] = {}
    for r in d["rows"]:
        by.setdefault(slot(r), []).append(r)
    moves, keep = [], []
    for name, rs in by.items():
        best = max(rs, key=lambda r: r["gain"] or 0)
        worn = next((r for r in rs if r["gain"] == 0), None)
        if best.get("pick"):
            was = f"<s>{e(worn['name'])}</s> &rarr; " if worn else ""
            moves.append((best["gain"], f"<li><span class='l-name'><b>{e(name)}</b><small>{was}<span title='worn by "
                                        f"{best['share']:.0%} of the top players'>{e(best['name'])}</span></small>"
                                        f"</span><span class='l-val pos'>{best['gain']:+.2f}%</span></li>"))
        else:
            keep.append(name)
    out = (f"<ul class='glist ench'>{''.join(m for _g, m in sorted(moves, key=lambda m: -m[0]))}</ul>" if moves
           else "<p class='ws-p'>Keep your enchants and gems: none of the top players' beats yours on your set.</p>")
    if keep and moves:
        out += f"<p class='ws-fine'>Keep yours: {e(', '.join(sorted(keep)))} (already the best, or within the noise).</p>"
    return out + f"<p class='ws-fine'>Simmed on your set; a change is shown beyond the sims' noise (&plusmn;{2 * err:.2f}%).</p>"


def by_targets(d: dict) -> str:
    """The Gear tool by target count (#43): a card for 1, 2 and 3+ targets, each with only what changes from what you
    wear, talents first, and its gain; a card that says what the one before it says points to it."""
    counts = d.get("counts") or []
    swaps = [p for c in counts for p in (c.get("talents") or {}).get("swaps") or []]
    icons = _spell_icons(swaps)
    items = _item_icons([i for c in counts for r in ((c.get("gear") or {}).get("rows") or [])[:1]
                         for x in r["changes"] for i in x["items"]])
    cards, before = [], None
    for c in counts:
        t = c.get("talents")
        rows = (c.get("gear") or {}).get("rows") or []
        err = (c.get("gear") or {}).get("error") or 0.2
        best = rows[0] if rows and rows[0]["gain"] > 2 * err else None
        if t:
            label = t["label"] or ""
            origin = (f"a build the top players play on {label[len('top players on '):]}"
                      if label.startswith("top players on ") else f"the {label}")
            talents = (f"<div class='bt-h'><b>Talents</b><button type='button' class='btn ghost' "
                       f"data-copy='{e(t['code'])}'>Copy this build, {_pct(t['gain'], 1)}</button></div>"
                       + (f"<p class='bt-hero'>Hero talents: <s>{e(t['hero'][0])}</s> &rarr; <b>{e(t['hero'][1])}"
                          f"</b></p>" if t.get("hero") else "")
                       + f"{_take_drop(t['swaps'], icons)}<small class='muted'>{e(origin)}</small>")
        else:
            talents = "<div class='bt-h'><b>Talents</b><span class='bt-keep'>yours</span></div>"
        if best:
            li = "".join(f"<li class='icard'>{_img(items.get(i.get('item_id') or 0, ''))}<span class='l-name'><b>"
                         f"{e(i['name'] or '?')}</b><small>{e(SLOTS.get(x['slot'], x['slot']))}"
                         f"{' &middot; ' + str(i['ilvl']) if i.get('ilvl') else ''}</small></span></li>"
                         for x in best["changes"] for i in x["items"])
            gear_ = (f"<div class='bt-h'><b>Gear</b><span class='l-val pos'>{_pct(best['gain'], 1)}</span></div>"
                     f"<ul class='glist items'>{li}</ul>")
        elif c.get("gear"):
            gear_ = "<div class='bt-h'><b>Gear</b><span class='bt-keep'>what you wear</span></div>"
        else:
            gear_ = ""
        said = ((t or {}).get("code"), tuple(str(x["items"]) for x in (best or {}).get("changes") or []))
        nothing = not t and not best
        same = not nothing and before is not None and said == before[1]
        wide = len(_unique((t or {}).get("swaps") or [])) > 6  # a long build: two columns of the grid
        if nothing:  # one line, not two headers that each say "yours"
            body = f"<p class='bt-none'>Nothing to change at {e(c['label'])}.</p>"
        elif same:
            body = f"<p class='muted'>Same as {e(before[0])}.</p>"
        else:
            body = talents + gear_
        cls = " same" if same or nothing else " wide" if wide else ""
        cards.append(f"<section class='bt-card{cls}'><h3>{e(c['label'])}</h3>{body}</section>")
        before = (c["label"], said) if not same and not nothing else before
    if any("bt-card wide" in c for c in cards):  # a long build takes twice the width; the cards around it stack in
        # one column each side, in their order (not a third column left empty under a short card)
        cols: list[list[str]] = []
        for c in cards:
            if "bt-card wide" in c or not cols or "bt-card wide" in cols[-1][0]:
                cols.append([c])
            else:
                cols[-1].append(c)
        grid = "<div class='bt-grid has-wide'>" + "".join(
            col[0] if "bt-card wide" in col[0] else f"<div class='bt-stack'>{''.join(col)}</div>" for col in cols)
    else:
        grid = f"<div class='bt-grid'>{''.join(cards)}"
    secs = d.get("length") or 300
    return (f"<p class='ws-lead'>Simmed on a training dummy, {secs // 60} min, targets alive all fight; 3+ on 5 "
            f"targets.</p>{grid}</div><p class='ws-fine'>Talents: yours, "
            f"SimulationCraft's and the top players' builds on the bosses you prepared, one taken beyond the noise "
            f"only. Gear: your bags and vault, with that card's talents.</p>")


def gear(d: dict) -> str:
    """What to equip (Top Gear), then what to farm (the drops on top of that set), on the fight picked."""
    from paf.results import fight_label

    if d.get("by_targets"):
        return by_targets(d["by_targets"])

    def said(name: str) -> str:  # "a training dummy, 1 target 3 min" or the boss's fight ("Nek Zali … Heroic")
        return fight_label(name) if name.startswith("dummy ") else name.replace("-", " ").title()
    fights = ", ".join(said(f) for f in d.get("fights") or [])
    out = f"<p class='ws-lead'>Simmed on {e(fights)}.</p>" if fights else ""
    if d.get("equip"):
        out += "<h2>Equip</h2>" + topgear(d["equip"])
    if (d.get("enchants") or {}).get("rows"):
        out += "<h2>Enchants and gems</h2>" + enchant_table(d["enchants"])
    if d.get("farm"):
        out += "<h2>Farm</h2>" + loot(d["farm"])
    return out or _verdict("ok", "Nothing to change", "<span>No item of your bags or of this loot beats what you "
                                                       "wear.</span>")


VIEWS = {"gear": gear, "talents": talents, "loot": loot, "topgear": topgear, "cooldowns": cooldowns, "review": review, "comp": comp, "wipe": wipe, "night": night, "diff": pulldiff, "rotation": rotation, "bonusroll": bonusroll, "specgear": specgear}


def render(data: dict) -> str | None:
    view = VIEWS.get(data.get("kind", ""))
    return view(data) if view else None


CSS = "<style>" + theme.style("workshop-views") + "</style>"
