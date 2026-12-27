"""Command-line entry point: ``paf <command>``."""

from __future__ import annotations

import argparse
import re
import subprocess
import time
from dataclasses import dataclass, replace

from paf import __version__
from paf.config import load_dotenv
from paf.corpus.analyze import main_boss
from paf.notes import load_fight
from paf.simc_install import find_simc, install_nightly


def _simc_version(exe) -> str:
    out = subprocess.run([str(exe)], capture_output=True, text=True, errors="replace", timeout=60)
    first = (out.stdout or out.stderr).strip().splitlines()
    return first[0].removeprefix("Nothing to sim!").strip() if first else "?"


def cmd_setup(args: argparse.Namespace) -> int:
    exe = install_nightly(force=args.force)
    print(f"simc ready: {exe}")
    print(f"  {_simc_version(exe)}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    import os

    ok = True
    exe = find_simc(args.simc)
    if exe:
        print(f"[ok] simc: {exe}\n     {_simc_version(exe)}")
    else:
        ok = False
        print("[!!] simc not found: run `paf setup`, or pass --simc / set PAF_SIMC")
    for key in ("WCL_CLIENT_ID", "WCL_CLIENT_SECRET"):
        if os.environ.get(key):
            print(f"[ok] {key} set")
        else:
            ok = False
            print(f"[!!] {key} missing: create a client at https://www.warcraftlogs.com/api/clients")
            print("     and put it in a .env file (see README)")
    if ok:
        from paf.wcl import WCLClient, WCLError

        try:
            rl = WCLClient().rate_limit()
            print(f"[ok] Warcraft Logs API: {rl['pointsSpentThisHour']:.0f} / {rl['limitPerHour']} points "
                  f"used this hour (reset in {rl['pointsResetIn'] // 60} min)")
        except (WCLError, OSError) as e:
            ok = False
            print(f"[!!] Warcraft Logs API: {e}")
    return 0 if ok else 1


def cmd_profile(args: argparse.Namespace) -> int:
    import sys
    from pathlib import Path

    from paf.profile import parse_simc_export

    if args.file == "-":
        text, origin = sys.stdin.read(), "stdin"
    elif args.file:
        path = Path(args.file.strip('"'))
        text, origin = path.read_text(encoding="utf-8-sig", errors="replace"), str(path)
    else:
        from paf.clipboard import read_clipboard

        text, origin = read_clipboard(), "clipboard"

    p = parse_simc_export(text)
    if not (p.class_name and p.equipped):
        print(f"No /simc export found in {origin}.")
        print("In game: /simc, Ctrl+A, Ctrl+C, then run `paf profile` again (or pass the saved file).")
        return 1

    print(f"{p.name} - {p.spec} {p.class_name}  (from {origin})")
    print(f"  equipped: {len(p.equipped)} slots")
    for source, label in (("bags", "bags"), ("vault", "great vault"), ("linked", "linked")):
        items = p.by_source(source)
        if items:
            print(f"  {label}: {len(items)} item(s)")
            for i in items:
                ilvl = f" ({i.ilvl})" if i.ilvl else ""
                print(f"    {i.slot:<10} {i.name or i.item_id}{ilvl}")
    if "main_hand" in p.equipped and "off_hand" not in p.equipped:
        print("  note: no off-hand equipped. If you play 1H + off-hand, redo /simc with it equipped.")

    from paf import characters, settings

    c = characters.save(text)
    print(f"Saved as your character {c.name} ({c.spec} {c.class_name}), now the active one")
    print(f"Analyzed spec: {settings.get('spec')} {settings.get('class')} (its own corpus of top players)")
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    from paf import settings

    if args.key and args.value is not None:
        try:
            v = settings.set_value(args.key, args.value)
        except (KeyError, ValueError) as e:
            print(e)
            return 1
        print(f"{args.key} = {v}")
        return 0
    values = settings.load()
    keys = [args.key] if args.key else list(settings.SETTINGS)
    for k in keys:
        if k not in settings.SETTINGS:
            print(f"unknown setting {k!r}")
            return 1
        s = settings.SETTINGS[k]
        choices = f" ({'/'.join(s.choices)})" if s.choices else ""
        print(f"{k:<12} = {values[k]!s:<12} {s.help}{choices}")
    return 0


def _encounter_and_difficulty(args: argparse.Namespace):
    from paf import settings
    from paf.encounters import find_encounter
    from paf.wcl import WCLClient

    client = WCLClient()
    enc = find_encounter(client, args.boss)
    diff_name = (args.difficulty or settings.get("difficulty")).lower()
    return client, enc, diff_name, settings.DIFFICULTIES[diff_name]


FIRST_SHEET = 100  # kills a first prep waits for (measured: the fight as with 200, talent rates within 3 points)


def _refine_later(con, enc, diff: int, sheet) -> None:
    """After a first prep from part of the corpus: a second pass of the same prep (`--refine`), detached, that
    downloads the rest of the corpus and makes the sheet again from all of it. It is a job of the app (its banner
    shows its progress; the sheet's page reloads when it is done); one per boss and difficulty."""
    import json
    import os
    import subprocess
    import sys
    import uuid

    from paf.config import data_dir

    pending = con.execute("SELECT COUNT(*) FROM fight WHERE encounter_id=? AND difficulty=? AND status='pending'",
                          (enc.id, diff)).fetchone()[0]
    if not pending:
        return
    folder = data_dir() / "web"
    folder.mkdir(parents=True, exist_ok=True)
    from paf.web import pid_alive

    for meta in folder.glob("job-*.json"):  # already refining this boss
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if "--refine" in m.get("args", []) and m.get("result") == str(sheet) and m.get("pid") and pid_alive(m["pid"]):
            return
    args = [x for x in sys.argv[1:] if x not in ("--refresh", "--open")] + ["--refine"]
    jid = uuid.uuid4().hex[:8]
    flags = 0x00000008 | 0x08000000 if sys.platform == "win32" else 0  # DETACHED_PROCESS, CREATE_NO_WINDOW
    with (folder / f"job-{jid}.log").open("w", encoding="utf-8") as out:
        proc = subprocess.Popen([sys.executable, "-m", "paf", *args], stdout=out, stderr=subprocess.STDOUT,
                                creationflags=flags, env={**os.environ, "PYTHONIOENCODING": "utf-8",
                                                          "PYTHONUNBUFFERED": "1"},
                                **({} if sys.platform == "win32" else {"start_new_session": True}))
    (folder / f"job-{jid}.json").write_text(json.dumps({"args": args, "result": str(sheet), "status": "running",
                                                        "started": time.time(), "pid": proc.pid}), encoding="utf-8")
    print(f"  {pending} more kills: the full analysis runs in the background; the sheet refreshes when it is done.")


def cmd_corpus(args: argparse.Namespace) -> int:
    from paf import settings
    from paf.corpus import db
    from paf.corpus.collect import collect, enumerate_kills, store_ranked

    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    cls, spec = settings.get("class"), settings.get("spec")
    count = args.kills or settings.get("corpus_size")
    con = db.connect()

    brackets: list[int | None] = [None]
    cohort = "top"
    pages = None
    if args.ilvl:
        b = enc.bracket_for_ilvl(args.ilvl)
        if b is None:
            print("This zone has no item level brackets; using the top cohort.")
        else:
            brackets = [x for x in (b - 1, b, b + 1) if x >= 1]
            cohort = f"ilvl{args.ilvl:g}"
            pages = [1, 3, 6, 10]
    print(f"{enc.name} ({enc.zone_name}), {diff_name}: collecting {count} {spec} {cls} kills, cohort {cohort}")
    kills = enumerate_kills(client, enc, diff, cls, spec, count=count, brackets=brackets, pages=pages,
                            region=settings.get("region"))
    new = store_ranked(con, enc, diff, cohort, kills)
    print(f"  {len(kills)} ranked kills found ({new} new)")
    if len(kills) < min(20, count):
        lower = {"mythic": "heroic", "heroic": "normal", "normal": "lfr"}.get(diff_name)
        hint = f" Try --difficulty {lower}." if lower else ""
        print(f"  Only {len(kills)} ranked {spec} kills on {diff_name}: analyses will be noisy.{hint}")
    if args.list_only:
        return 0
    if args.refetch:
        con.execute("UPDATE fight SET status='pending' WHERE encounter_id=? AND difficulty=?", (enc.id, diff))
        con.commit()
    from paf import settings as _settings

    # a prep the player waits for takes the whole quota; the background collection leaves the rest to the app
    full = getattr(args, "full_quota", False)
    stats = collect(client, con, enc, diff, retry_errors=args.retry, limit=getattr(args, "limit", None),
                    points_per_hour=3600 if full else _settings.get("corpus_points"))
    total = con.execute("SELECT COUNT(*) FROM fight WHERE encounter_id=? AND difficulty=? AND status='done'",
                        (enc.id, diff)).fetchone()[0]
    print(f"Done: {stats['done']} fetched, {stats['error']} skipped; {total} kills in the corpus ({db.db_path()})")
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    from paf import settings
    from paf.corpus import db
    from paf.corpus.analyze import analyze, format_report

    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    spec = settings.get("spec")
    con = db.connect()
    names = {}
    try:
        from paf.gamedata import talent_entry_names

        names = talent_entry_names()
    except OSError as e:
        print(f"(talent names unavailable: {e})")
    rep = analyze(con, enc.id, diff, main_boss(con, enc.id, diff, enc.name), spec, names)
    if rep.kills == 0:
        print(f"No kills in the corpus for {enc.name} {diff_name}: run `paf corpus \"{enc.name}\"` first.")
        return 1
    print(f"[{diff_name}] " + format_report(rep, spec))
    return 0


def _mmss(s: float) -> str:
    return f"{int(s // 60)}:{int(s % 60):02d}"


def cmd_template(args: argparse.Namespace) -> int:
    from paf import settings
    from paf.corpus import db
    from paf.corpus.template import build_template, template_path

    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    con = db.connect()
    from paf.corpus.analyze import boss_units, council
    from paf.corpus.units import fetch_boss_auras, fetch_council_stack, fetch_npc_stack, fetch_unit_windows

    boss = main_boss(con, enc.id, diff, enc.name)
    fetch_unit_windows(client, con, enc.id, diff, boss)  # secondary units' real windows (cheap, cached)
    if members := council(con, enc.id, diff) or boss_units(con, enc.id, diff):  # how many bosses are hit at once
        fetch_council_stack(client, con, enc.id, diff, members)
    fetch_boss_auras(client, con, enc.id, diff, boss)  # auras on the boss: possible damage amps
    fetch_npc_stack(client, con, enc.id, diff)  # adds that never die: how many the top players hit at once
    from paf.corpus.lust import fetch_lust

    fetch_lust(client, con, enc.id, diff)  # the raid's Bloodlust in every kill (~1 point a kill, once)
    fight, info = build_template(con, enc.id, diff, boss, settings.get("spec"), diff_name, title=enc.name)
    if info.kills == 0:
        print(f"No kills in the corpus for {enc.name} {diff_name}: run `paf corpus \"{enc.name}\"` first.")
        return 1
    path = template_path(enc.name, diff_name)
    if path.is_file():  # keep the calibrations done on the previous version
        from paf.fight import Fight

        old = Fight.load(path)
        fight.add_scale, fight.movement_scale = old.add_scale, old.movement_scale
    fight.save(path)
    print(f"{fight.name}: typical fight from {info.kills} kills, {_mmss(fight.duration)}")
    print(f"  bloodlust at {_mmss(fight.lust_time or 0)}; power infusion at "
          f"{', '.join(_mmss(t) for t in fight.power_infusion) or 'none'}")
    for w in fight.invulnerable:
        print(f"  boss not attackable {_mmss(w.start)}-{_mmss(w.start + w.duration)} (intermission)")
    for v in fight.vulnerable:
        print(f"  {_mmss(v.start)}-{_mmss(v.start + v.duration)}  {v.name}: shares the boss's health, "
              f"boss takes x{v.multiplier:g} damage ({v.source or 'measured in the logs'})")
    if fight.focus:
        print(f"  a council: {', '.join(dict.fromkeys(f.name for f in fight.focus))}, {fight.targets} of them "
              f"stacked (simulated as {fight.targets} bosses the whole fight); the top players mostly hit:")
        for f in fight.focus:
            print(f"    {_mmss(f.start):>5}-{_mmss(f.start + f.duration)}  {f.name} ({f.support:.0%} of the kills)")
    print("  targets besides the boss:")
    for w in fight.add_waves:
        print(f"    {_mmss(w.time):>5}  x{w.count:<3} alive {w.lifetime:3.0f}s  {w.name}")
    print(f"  movement: {settings.get('spec')} players move {info.moving_share:.0%} of the fight; by phase: "
          + ", ".join(f"{n.split(':')[0]} {v:.0%}" for n, v in info.movement_by_phase))
    if fight.movement:
        print("  movement windows shared by most players: "
              + ", ".join(f"{_mmss(w.start)} ({w.duration:.0f}s)" for w in fight.movement))
    print(f"Saved: {path}\n       {path.with_suffix('.simc')}")
    from paf.notes import refresh_notes

    npath = refresh_notes(path, fight)
    print(f"Boss notes (correct what the logs cannot tell, e.g. a damage amp): {npath}")
    return 0


def cmd_timeline(args: argparse.Namespace) -> int:
    import webbrowser

    from paf import settings
    from paf.config import data_dir
    from paf.corpus import db
    from paf.corpus.collect import backfill_npc_actors
    from paf.corpus.template import report_key
    from paf.corpus.timeline import build_timeline, render_html

    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    con = db.connect()
    backfill_npc_actors(client, con, enc.id, diff)
    tl = build_timeline(con, enc.id, diff, enc.name, diff_name, settings.get("spec"), top=args.top)
    if tl.kills == 0:
        print(f"No kills in the corpus for {enc.name} {diff_name}: run `paf corpus \"{enc.name}\"` first.")
        return 1
    out = data_dir() / "reports" / f"timeline-{report_key(enc.name, diff_name)}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_html(tl), encoding="utf-8")
    print(f"{len(tl.players)} players, {len(tl.abilities)} cooldowns detected: "
          + ", ".join(a.name for a in tl.abilities))
    print(f"Report: {out}")
    if args.open:
        webbrowser.open(out.as_uri())
    return 0


def _load_profile(path: str | None) -> tuple[str, str]:
    from pathlib import Path

    from paf.config import data_dir

    p = Path(path) if path else data_dir() / "profiles" / "current.simc"
    if not p.is_file():
        raise SystemExit("No profile: copy your /simc export and run `paf profile` (or pass --profile FILE).")
    return p.read_text(encoding="utf-8-sig"), str(p)


def cmd_sim(args: argparse.Namespace) -> int:
    from paf import simc
    from paf.corpus.template import template_path

    profile, origin = _load_profile(args.profile)
    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    fpath = template_path(enc.name, diff_name)
    if not fpath.is_file():
        print(f"No fight template for {enc.name} {diff_name}: run `paf template \"{enc.name}\"` first.")
        return 1
    fight = load_fight(fpath)
    root = simc.new_run_dir(label=f"sim-{fpath.stem}")
    print(f"Simming {origin} on {fight.name} ({_mmss(fight.duration)}) and on a Patchwerk of the same length...")
    real = simc.run(simc.build_input(profile, fight.to_simc()), root / "fight", target_error=args.error)
    dummy = simc.run(simc.build_input(profile, ["fight_style=Patchwerk", f"max_time={simc.fmt(fight.duration)}",
                                                "desired_targets=1"]), root / "patchwerk", target_error=args.error)
    d, b = real.baseline["dps"], real.baseline.get("prioritydps")
    p = dummy.baseline["dps"]
    print(f"  Patchwerk        {p.mean:10,.0f} dps")
    print(f"  {fight.name:<16} {d.mean:10,.0f} dps total ({(d.mean / p.mean - 1):+.1%} vs Patchwerk)")
    if b:
        print(f"  {'':<16} {b.mean:10,.0f} dps on the boss ({b.mean / d.mean:.0%} of your damage)")
    print(f"Runs: {root}")
    return 0


def _objective(raw: str) -> float:
    raw = raw.strip().lower()
    if raw in ("total", "pad", "dps"):
        return 0.0
    if raw in ("boss", "priority", "st"):
        return 1.0
    v = float(raw.removeprefix("mix:"))
    if not 0 <= v <= 1:
        raise argparse.ArgumentTypeError("objective must be total, boss or a boss weight between 0 and 1")
    return v


def _gear_fights(args: argparse.Namespace) -> list | None:
    """The fights a gear sim runs on: each boss's rebuilt fight (its prep's template), else a training dummy as the
    player sets it (targets, length: Raidbots' options), else the presets. None: a boss has no template yet."""
    from paf.corpus.template import template_path
    from paf.fight import PRESETS
    from paf.topgear import FightProfile

    fights: list[FightProfile] = []
    for boss in args.boss or []:
        _, enc, diff_name, _ = _encounter_and_difficulty(argparse.Namespace(boss=boss, difficulty=args.difficulty))
        fpath = template_path(enc.name, diff_name)
        if not fpath.is_file():
            print(f"No fight template for {enc.name} {diff_name}: prepare that boss first (or run `paf template "
                  f"\"{enc.name}\"`).")
            return None
        fights.append(FightProfile(fpath.stem, load_fight(fpath).to_simc()))
    if not fights and (getattr(args, "targets", None) or getattr(args, "length", None)) and not args.preset:
        n, secs = args.targets or 1, args.length or 300
        fights.append(FightProfile(f"dummy {n} target{'s' if n > 1 else ''} {secs // 60} min",  # a folder name too:
                                   # no comma or colon (simc reads its output paths as options)
                                   ["fight_style=Patchwerk", f"max_time={secs}", f"desired_targets={n}"]))
    for preset in args.preset or ([] if fights else ["patchwerk"]):
        fights.append(FightProfile(preset, PRESETS[preset]))
    return fights


def cmd_gear(args: argparse.Namespace) -> int:
    """What to equip, then what to farm (the owner, 2026-10-24: "a /simc, a fight, an hour if need be, then what to
    wear and what to farm"): Top Gear on your bags and vault, then every usable drop of the boss (or of the whole raid)
    simmed on top of that best set, on the fight picked."""
    from paf import results, settings, simc
    from paf.droptimizer import boss_ev, loot_ilvl, run_droptimizer, usable_loot
    from paf.encounters import find_encounter, raid_encounters
    from paf.gamedata import encounter_loot, item_classes, item_inventory_types, item_names, item_sets
    from paf.profile import parse_simc_export
    from paf.topgear import GearPool, best_set_simc, run_topgear
    from paf.wcl import WCLClient

    profile_text, origin = _load_profile(args.profile)
    profile = parse_simc_export(profile_text)
    if getattr(args, "by_targets", False) and not args.boss:
        return _gear_by_targets(args, profile_text, profile, origin)
    fights = _gear_fights(args)
    if fights is None:
        return 1
    weights = {f.name: f.weight for f in fights}
    root = simc.new_run_dir(label="gear")
    print(f"{profile.name} ({origin}); fights: {', '.join(f.name for f in fights)}")
    out: dict = {"fights": [f.name for f in fights]}
    from paf import crafts, enchants
    from paf.profile import wcl_class_spec
    from paf.topgear import Gear, _with_enchant

    client = WCLClient()
    encs = [find_encounter(client, b) for b in args.boss] if args.boss else raid_encounters(client)
    if not args.boss:
        zone = max(x.zone_id for x in encs)
        encs = [x for x in encs if x.zone_id == zone]
    cs = wcl_class_spec(profile)
    rows: list[dict] = []
    if cs and encs:  # the top players of your spec: their crafted pieces, enchants and gems are the candidates
        try:
            rows = enchants.tops_rows(client, encs[0].id, settings.DIFFICULTIES.get(
                args.difficulty or settings.get("difficulty"), 4), *cs)
        except Exception as ex:  # noqa: BLE001 - your own items still make a set
            print(f"  the top players' gear could not be read: {str(ex)[:120]}")
    pool = GearPool(profile, item_inventory_types(), item_sets())
    crafted = crafts.crafted_ids()
    names = item_names()
    def said(pair: tuple) -> str:  # "Crit/Mastery": the missive on the item's label
        return "/".join(crafts.STAT_NAMES.get(x, str(x)) for x in pair)
    for n, (slot, value, item, ilvl, pair) in enumerate(crafts.candidates(rows, crafted)):
        if not any(g.item_id == item and (g.ilvl or 0) >= (ilvl or 0)  # yours at that level: its recrafts below
                   for g in pool.equipped.values()):
            pool.candidates.append((slot, Gear(f"cr{n}", _with_enchant(value, profile.equipped.get(slot)),
                                               (names.get(item) or ("",))[0], ilvl or None,
                                               "craft" + (f", {said(pair)}" if pair else ""), item)))
    level = max([int(it.get("itemLevel") or 0) for r in rows for it in r.get("gear") or [] if it.get("id") in crafted]
                + [it.ilvl or 0 for it in profile.equipped.values() if (it.item_id or 0) in crafted])
    tried = {g.item_id for _s, g in pool.candidates} | {it.item_id for it in profile.equipped.values()}
    for slot, item, name in crafts.craftable(profile.class_name, profile.spec, crafted) if level else []:
        if item in tried:  # the top players' version or yours: already there, with its missives
            continue
        base = f",id={item},ilevel={level}"  # every other piece a profession makes, at the top craft level
        for k, pair in enumerate(crafts.pairs() if not slot.startswith("trinket") else [()]):  # a trinket: no
            pool.candidates.append((slot, Gear(f"ca{item}{k}", _with_enchant(  # missive
                crafts.with_stats(base, pair) if pair else base, profile.equipped.get(slot)), name, level,
                "craft" + (f", {said(pair)}" if pair else ""), item)))
    for slot, it in profile.equipped.items():  # your crafted pieces remade with each other missive
        for k, (value, pair) in enumerate(crafts.recrafts(it.line, crafted)):
            pool.candidates.append((slot, Gear(f"rc{slot}{k}", value, it.name, it.ilvl, f"recraft, {said(pair)}",
                                               it.item_id)))
    worn = profile_text
    if pool.candidates:
        print(f"== What to equip: Top Gear on your {len(pool.candidates)} items (crafts the top players wear "
              f"included)")
        thorough = getattr(args, "thorough", False)
        res = run_topgear(profile_text, pool, fights, root / "equip", objective=args.objective,
                          max_combos=max(args.max_combos, 20000) if thorough and args.max_combos == 1500 else
                          args.max_combos, crafted=crafted, thorough=thorough)
        out["equip"] = results.topgear(res, pool=pool)
        best = res.best()
        if best is not None and best.weighted(weights) > 0:
            worn = profile_text.rstrip() + "\n" + best_set_simc(pool, best)  # the drops simmed on top of it
            (root / "best_set.simc").write_text(best_set_simc(pool, best), encoding="utf-8")
    else:
        print("No items in bags or vault: export /simc with its bags to see what to equip.")
    if rows:  # enchants and gems: what the top players of your spec wear, simmed on your set
        try:
            choices, unique = enchants.candidates(rows), enchants.unique_gems(rows)
            if choices:
                print(f"== Enchants and gems: {len(choices)} the top {cs[1]} players wear")
                enchants.names(choices)
                err = enchants.run(worn, fights, root / "enchants", choices, unique, objective=args.objective)
                picks = enchants.best(choices, err)
                out["enchants"] = {"error": err, "rows": [
                    {"kind": c.kind, "slot": c.slot, "name": c.name, "id": c.item, "share": c.share, "gain": c.gain,
                     "pick": c in picks} for c in choices if c.gain is not None]}
                worn = enchants.apply(worn, picks, unique)  # the farm simmed on that set
        except Exception as ex:  # noqa: BLE001 - the set and the farm still stand
            print(f"  enchants and gems skipped: {str(ex)[:120]}")
    best_profile = parse_simc_export(worn)
    levels = [i.ilvl for i in best_profile.equipped.values() if i.ilvl]
    ilvl = loot_ilvl(levels, args.difficulty or settings.get("difficulty"))
    items = usable_loot([x.id for x in encs], profile.class_name, encounter_loot(), item_classes(), item_names(),
                        profile.spec, _primary()) if ilvl else []
    owned = {i.item_id: i.ilvl for i in best_profile.equipped.values() if i.item_id}
    items = [it for it in items if (owned.get(it.item_id) or 0) < ilvl]
    if items:
        print(f"== What to farm: {len(items)} drops of {', '.join(x.name for x in encs)} at item level {ilvl}")
        run_droptimizer(worn, best_profile, items, fights, root / "farm", ilvl, objective=args.objective)
        out["farm"] = results.loot(items, weights, boss_ev(items, weights), ilvl, [x.name for x in encs])
    results.write(root, "gear", out)
    print(f"Runs: {root}")
    return 0


def _gear_by_targets(args: argparse.Namespace, profile_text: str, profile, origin: str) -> int:
    """The Gear tool by target count (#43): the talents, then your set, on a dummy of 1, 2 and 3+ targets."""
    import sqlite3

    from paf import bytargets, results, simc
    from paf.corpus import db
    from paf.gamedata import item_inventory_types, item_sets
    from paf.profile import wcl_class_spec
    from paf.specgear import bundled_talents
    from paf.topgear import GearPool
    from paf.wcl import WCLClient

    cs = wcl_class_spec(profile)
    if cs is None:
        print("This profile has no class and spec: export /simc again.")
        return 1
    cls, spec = cs
    secs = args.length or 300
    root = simc.new_run_dir(label="gear-targets")
    print(f"{profile.name} ({origin}); training dummies of 1, 2 and 3+ targets, {secs // 60} min")
    tops: list = []
    path = db.db_path(cls, spec)
    if path.is_file():  # the top players' builds on the bosses you prepared
        try:
            from paf.encounters import raid_encounters
            from paf.talent_sim import fetch_codes

            client = WCLClient()
            try:
                bosses = {x.id: x.name for x in raid_encounters(client)}
            except Exception:  # noqa: BLE001 - offline: the bosses by number
                bosses = {}
            con = sqlite3.connect(path)
            con.row_factory = sqlite3.Row
            tops = bytargets.corpus_builds(con, spec, bosses, fetch=lambda bs: fetch_codes(client, con, bs))
        except Exception as ex:  # noqa: BLE001 - yours and simc's builds still compare
            print(f"  the top players' builds could not be read: {str(ex)[:120]}")
    builds = bytargets.candidates(profile_text, cls, tops, bundled_talents(cls, spec))
    pool = GearPool(profile, item_inventory_types(), item_sets())
    if not pool.candidates:
        print("No items in bags or vault: the talents only (export /simc with its bags for the gear).")
    out = bytargets.run(profile_text, pool, builds, secs, root, max_combos=args.max_combos, objective=args.objective,
                        log=lambda m: print(m, flush=True))
    print("By target count:")
    for line in bytargets.summary(out):
        print(line)
    results.write(root, "gear", {"by_targets": out})
    print(f"Runs: {root}")
    return 0


def cmd_topgear(args: argparse.Namespace) -> int:
    from paf import simc
    from paf.gamedata import item_inventory_types, item_sets
    from paf.profile import parse_simc_export
    from paf.topgear import GearPool, best_set_simc, format_result, run_topgear

    profile_text, origin = _load_profile(args.profile)
    profile = parse_simc_export(profile_text)
    pool = GearPool(profile, item_inventory_types(), item_sets())
    fights = _gear_fights(args)
    if fights is None:
        return 1
    n_cand = len(pool.candidates)
    tier = f", tier set {pool.tier_set}" if pool.tier_set else ""
    print(f"{profile.name} ({origin}): {n_cand} candidate items{tier}; fights: {', '.join(f.name for f in fights)}")
    if not n_cand:
        print("No items in bags / great vault / links: export /simc with 'Bags' ticked,")
        print("or link items in game with /simc [item].")
        return 1
    root = simc.new_run_dir(label="topgear")
    res = run_topgear(profile_text, pool, fights, root, pass1_error=args.pass1_error,
                      pass2_error=args.pass2_error, objective=args.objective, max_combos=args.max_combos,
                      min_tier=args.min_tier)
    report = format_result(res, pool, top=args.top)
    from paf import results

    results.write(root, "topgear", results.topgear(res, pool=pool))
    print()
    print(report)
    (root / "results.txt").write_text(report + "\n", encoding="utf-8")
    best = res.best()
    if best:
        (root / "best_set.simc").write_text(best_set_simc(pool, best), encoding="utf-8")
    print(f"\nRuns and best set: {root}")
    return 0


def _boss_fights(enc, diff_name: str) -> dict[str, list[str]]:
    """The boss template (if any) and a Patchwerk of the same length."""
    from paf import simc
    from paf.corpus.template import template_path

    fights: dict[str, list[str]] = {}
    fpath = template_path(enc.name, diff_name)
    duration = 300.0
    if fpath.is_file():
        fight = load_fight(fpath)
        fights[fpath.stem] = fight.to_simc()
        duration = fight.duration
    fights["patchwerk"] = ["fight_style=Patchwerk", f"max_time={simc.fmt(duration)}", "desired_targets=1"]
    return fights


def print_talents(tc) -> None:
    header = "  ".join(f"{n[:18]:>18}" for n in tc.fights)
    print(f"\n{'build':<12} {'players':>7} {'med.rank':>8}  {header}")
    print(f"{'your build':<12} {'':>7} {'':>8}  " + "  ".join(f"{'ref':>18}" for _ in tc.fights))
    for r in tc.rows:
        cols = []
        for f in tc.fights:
            if f not in r.per_fight:
                cols.append(f"{'n/a':>18}")
                continue
            tot, boss = r.per_fight[f]
            cell = f"{tot:+.2f}%" + (f" (boss {boss:+.1f}%)" if boss is not None else "")
            cols.append(f"{cell:>18}")
        print(f"{r.build.label:<12} {r.build.count:>7} {r.build.median_rank:>8.0f}  " + "  ".join(cols))
    print(f"\nStatistical error: about +/-{tc.error:.2f}% per value.")
    if any(r.add or r.drop for r in tc.rows):
        print("\nWhat each build changes compared to yours:")
        for r in tc.rows:
            if not r.add and not r.drop:
                print(f"  {r.build.label}: same talents as yours")
                continue
            print(f"  {r.build.label}: take {', '.join(r.add) or '-'}")
            print(f"  {'':<{len(r.build.label)}}  drop {', '.join(r.drop) or '-'}")


def cmd_talents(args: argparse.Namespace) -> int:
    from paf import settings, simc
    from paf.corpus import db
    from paf.talent_sim import compare_builds

    profile_text, origin = _load_profile(args.profile)
    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    spec = settings.get("spec")
    print(f"{enc.name} {diff_name}: most common {spec} builds simmed on your character ({origin})")
    tc = compare_builds(profile_text, db.connect(), client, enc.id, diff, spec, _boss_fights(enc, diff_name),
                        simc.new_run_dir(label="talents"), n=args.builds, target_error=args.error)
    if tc is None:
        print(f"No ranked {spec} players in the corpus for {enc.name} {diff_name}: run `paf corpus` first.")
        return 1
    print_talents(tc)
    from paf import results

    results.write(tc.run_dir, "talents", results.talents(tc, enc.name, diff_name))
    print(f"\nRuns: {tc.run_dir}")
    return 0


def cmd_specgear(args: argparse.Namespace) -> int:
    from paf import results, settings, simc, specgear

    profile_text, origin = _load_profile(args.profile)
    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    cls, spec = settings.get("class"), settings.get("spec")
    fights = _boss_fights(enc, diff_name)
    main = next((k for k in fights if k != "patchwerk"), None)
    if main is None:
        print(f"No rebuilt fight for {enc.name} {diff_name}: prepare this boss first.")
        return 1
    print(f"{enc.name} {diff_name}: the damage specs of your class among the top players, and your character "
          f"({origin}) in each, in their gear at item level {specgear.TOP_ILVL}")
    run_dir = simc.new_run_dir(label="specgear")
    r = specgear.compare(profile_text, client, enc, diff, diff_name, cls, spec, fights[main], run_dir,
                         character=_active_character(), target_error=args.error)
    print()
    for x in r.rows:
        sim = f"{x.sim:>10,.0f}" if x.sim else f"{'-':>10}"
        print(f"{specgear.spec_label(x.spec):<16} top players {x.tops:>10,.0f} ({x.tops_lo:,.0f}-{x.tops_hi:,.0f})"
              f"   you at {specgear.TOP_ILVL} {sim}")
    if r.now:
        print(f"{'You as you are':<16} {'':>34}   {r.now:>10,.0f}")
    print()
    for line in (specgear.verdict(r)[1], specgear.gear_sentence(r), specgear.kills_sentence(r), *r.notes):
        if line:
            print(line)
    print("Boss damage per second; the top players' figure is the median of the top 100 (90% interval in brackets).")
    results.write(run_dir, "specgear", specgear.to_json(r))
    print(f"\nRuns: {run_dir}")
    return 0


def print_plans(pc) -> None:
    for act, times in pc.cd_times.items():
        print(f"  {act}: top players use it at {', '.join(_mmss(t) for t in times) or '(no common timing)'}")
    print(f"\n{'plan':<26} {'total':>8} {'boss':>8}   on {pc.fight_name}")
    for p, tot, boss in pc.rows:
        print(f"{p.name:<26} {tot:+7.2f}% {boss:+7.2f}%   {p.description}")
    print(f"\nStatistical error: about +/-{pc.error:.2f}%. SimC evaluates these plans; it does not invent new ones.")


def cmd_cdplan(args: argparse.Namespace) -> int:
    from paf import settings, simc
    from paf.cdplan import compare_plans
    from paf.corpus import db
    from paf.corpus.template import template_path
    from paf.corpus.timeline import build_timeline

    profile_text, origin = _load_profile(args.profile)
    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    fpath = template_path(enc.name, diff_name)
    if not fpath.is_file():
        print(f"No fight template for {enc.name} {diff_name}: run `paf template \"{enc.name}\"` first.")
        return 1
    tl = build_timeline(db.connect(), enc.id, diff, enc.name, diff_name, settings.get("spec"), top=10_000)
    print(f"{enc.name} {diff_name}: cooldown plans for {origin}")
    pc = compare_plans(profile_text, tl, load_fight(fpath), simc.new_run_dir(label="cdplan"),
                       target_error=args.error, objective=args.objective)
    if pc is None:
        print("None of the top players' cooldowns match an action of the default APL.")
        return 1
    print_plans(pc)
    print(f"Runs: {pc.run_dir}")
    return 0


def cmd_calibrate(args: argparse.Namespace) -> int:
    from paf import settings, simc
    from paf.calibrate import calibrate, real_boss_share
    from paf.corpus import db
    from paf.corpus.template import template_path
    from paf.fight import Fight

    profile_text, origin = _load_profile(args.profile)
    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    fpath = template_path(enc.name, diff_name)
    if not fpath.is_file():
        print(f"No fight template for {enc.name} {diff_name}: run `paf template \"{enc.name}\"` first.")
        return 1
    spec = settings.get("spec")
    target = real_boss_share(db.connect(), enc.id, diff, main_boss(db.connect(), enc.id, diff, enc.name), spec)
    if target is None:
        print("No damage data for the ranked players in the corpus.")
        return 1
    raw = Fight.load(fpath)
    fight = load_fight(fpath, verbose=True)
    print(f"Top {spec} players do {target:.0%} of their damage to {enc.name}. Calibrating the add counts...")
    cal = calibrate(profile_text, fight, target, simc.new_run_dir(label="calibrate"))
    for s, share, dps in cal.points:
        print(f"  adds x{s:<4}  boss share {share:5.1%}  total {dps:10,.0f} dps")
    raw.add_scale = cal.scale
    raw.save(fpath)
    print(f"Add counts scaled by {cal.scale:g} in {fpath}")
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    import os

    from paf import simc
    from paf.corpus.template import template_path
    from paf.plan import apply_plan, mmss, optimize, parse_plan, plan_template

    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    fpath = template_path(enc.name, diff_name)
    if not fpath.is_file():
        print(f"No fight template for {enc.name} {diff_name}: run `paf template \"{enc.name}\"` first.")
        return 1
    fight = load_fight(fpath)
    ppath = fpath.with_suffix(".plan.txt")
    if not ppath.is_file():
        ppath.write_text(plan_template(fight), encoding="utf-8")
        print(f"Plan created: {ppath}\nEdit it (your moves, soaks, assignments), then run this command again "
              f"with --optimize.")
        if args.edit and os.name == "nt":
            os.startfile(ppath)  # noqa: S606 - opens the user's own text file in their editor
        return 0
    if args.edit and os.name == "nt":
        os.startfile(ppath)  # noqa: S606
        return 0
    try:
        plan = parse_plan(ppath.read_text(encoding="utf-8"))
    except ValueError as e:
        print(f"{ppath}: {e}")
        return 1
    profile_text, origin = _load_profile(args.profile)
    template_fight = fight
    if plan.assigns:
        from paf import settings
        from paf.assigns import apply_assigns, load_mechanics
        from paf.corpus import db

        mechs = load_mechanics(db.connect(), enc.id, diff, settings.get("spec"))
        fight, notes = apply_assigns(fight, mechs, plan.assigns)
        for n in notes:
            print(f"  assign: {n}")
    shiftable = [m for m in plan.moves if m.shiftable]
    print(f"{fight.name} with your plan ({len(plan.moves)} moves, {len(plan.assigns)} assignments, "
          f"{len(shiftable)} shiftable)")
    root = simc.new_run_dir(label="plan")
    mine = apply_plan(fight, plan)
    sets = {"template_only": template_fight.raid_event_lines()} if plan.moves or plan.assigns else {}
    res = simc.run(simc.build_input(profile_text, mine.to_simc(), sets), root / "plan", target_error=args.error)
    d = res.baseline["dps"]
    print(f"  your plan: {d.mean:,.0f} dps")
    for ps in res.profilesets:
        print(f"  without your moves: {res.delta_pct(ps):+.2f}% (cost of your moves: {-res.delta_pct(ps):.2f}%)")
    if args.optimize and shiftable:
        metric = "prioritydps" if args.objective >= 0.5 and "prioritydps" in res.baseline else "dps"
        opt = optimize(profile_text, fight, plan, root / "optimize", metric=metric, target_error=args.error)
        print(f"\nOptimizer ({opt.tried} placements tried, metric {metric}): {opt.gain_pct:+.2f}%")
        for i, off in opt.offsets.items():
            m = plan.moves[i]
            when = mmss(m.start + off)
            change = "keep it" if off == 0 else f"move it {abs(off):g}s {'later' if off > 0 else 'earlier'}"
            print(f"  line {m.line}: {mmss(m.start)} move {m.duration:g}s -> {when} ({change})")
    elif args.optimize:
        print("Nothing to optimize: mark moves as shiftable, e.g. `5:30 move 8 shift -5..+5`.")
    print(f"Plan: {ppath}\nRuns: {root}")
    return 0


def cmd_droptimizer(args: argparse.Namespace) -> int:

    from paf import simc
    from paf.corpus.template import template_path
    from paf.droptimizer import boss_ev, loot_ilvl, run_droptimizer, usable_loot
    from paf.encounters import find_encounter, raid_encounters
    from paf.fight import PRESETS
    from paf.gamedata import encounter_loot, item_classes, item_names
    from paf.profile import parse_simc_export
    from paf.topgear import FightProfile
    from paf.wcl import WCLClient

    profile_text, origin = _load_profile(args.profile)
    profile = parse_simc_export(profile_text)
    client = WCLClient()
    if args.boss:
        encs = [find_encounter(client, b) for b in args.boss]
    else:
        encs = raid_encounters(client)
        zone = max(e.zone_id for e in encs)
        encs = [e for e in encs if e.zone_id == zone]
    levels = [i.ilvl for i in profile.equipped.values() if i.ilvl]
    from paf import settings

    ilvl = args.ilvl or loot_ilvl(levels, getattr(args, "difficulty", None) or settings.get("difficulty"))
    if not ilvl:
        print("Your profile has no item levels: give one with --ilvl, or load your /simc export.")
        return 1
    items = usable_loot([e.id for e in encs], profile.class_name, encounter_loot(), item_classes(), item_names(),
                        profile.spec, _primary())
    owned = {i.item_id: i.ilvl for i in profile.equipped.values() if i.item_id}
    skipped = [it for it in items if (owned.get(it.item_id) or 0) >= ilvl]
    items = [it for it in items if it not in skipped]
    for it in skipped:
        print(f"  skipped {it.name}: already equipped at item level {owned[it.item_id]}")
    if not items:
        print("No usable loot found for these bosses.")
        return 1
    fights: list[FightProfile] = []
    for name in args.fight or []:
        _, enc, diff_name, _ = _encounter_and_difficulty(argparse.Namespace(boss=name, difficulty=args.difficulty))
        fpath = template_path(enc.name, diff_name)
        if not fpath.is_file():
            print(f"No fight template for {enc.name} {diff_name}: run `paf template \"{enc.name}\"` first.")
            return 1
        fights.append(FightProfile(fpath.stem, load_fight(fpath).to_simc()))
    for preset in args.preset or ([] if fights else ["patchwerk"]):
        fights.append(FightProfile(preset, PRESETS[preset]))
    print(f"{profile.name} ({origin}): loot of {', '.join(e.name for e in encs)}")
    root = simc.new_run_dir(label="droptimizer")
    run_droptimizer(profile_text, profile, items, fights, root, ilvl, target_error=args.error,
                    objective=args.objective)
    weights = {f.name: f.weight for f in fights}
    names = [f.name for f in fights]
    ranked = sorted(items, key=lambda i: -i.weighted(weights))
    print(f"\n{'item':<40} {'slot':<9} {'boss':<22} " + "  ".join(f"{n[:14]:>14}" for n in names))
    for it in ranked[:args.top]:
        cols = "  ".join(f"{it.deltas.get(n, float('nan')):+13.2f}%" for n in names)
        print(f"{it.name[:40]:<40} {it.slot:<9} {it.boss[:22]:<22} {cols}")
    print("\nExpected value per boss (mean gain of its items, losses count as 0):")
    for boss, ev, n in boss_ev(items, weights):
        print(f"  {ev:+6.2f}%  {boss} ({n} usable items)")
    err = max((i.error for i in ranked[:args.top]), default=0)
    from paf import results

    kind = "bonusroll" if getattr(args, "bonus", False) else "loot"  # the same numbers, ranked for bonus rolls
    results.write(root, kind, results.loot(items, weights, boss_ev(items, weights), ilvl, [e.name for e in encs]))
    print(f"\nStatistical error: about +/-{err:.2f}%. Items are simmed at item level {ilvl} (--ilvl to change).")
    print(f"Runs: {root}")
    return 0


def tops_alignment_safe(timeline, fight) -> list:
    from paf.optimize import tops_alignment

    try:
        return tops_alignment(timeline, fight)
    except (ValueError, ZeroDivisionError):
        return []


def _prep_tank(args: argparse.Namespace, profile=None) -> int:
    """A tank's prep from the logs of the top tanks of the spec (paf.tank): what hits you and when, the defensives
    and taunts of the top tanks, their mitigation, talents and trinkets, the Encounter Journal."""
    from paf import bossguide, healer, rotation, settings, tank
    from paf.config import data_dir
    from paf.corpus import db
    from paf.corpus.analyze import main_boss
    from paf.corpus.template import report_key
    from paf.corpus.timeline import build_timeline
    from paf.progress import Clock
    from paf.talent_sim import fetch_codes, top_builds

    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    cls, spec = settings.get("class"), settings.get("spec")
    clock = Clock()
    step = clock.step
    con = db.connect()
    done = con.execute("SELECT COUNT(*) FROM fight WHERE encounter_id=? AND difficulty=? AND status='done'",
                       (enc.id, diff)).fetchone()[0]
    if done < 20 or args.refresh or args.refine:
        step("Collecting the corpus from Warcraft Logs")
        cmd_corpus(argparse.Namespace(boss=args.boss, difficulty=args.difficulty, kills=None, ilvl=None,
                                      list_only=False, retry=False, refetch=False, full_quota=True,
                                      limit=None if args.refine else max(0, FIRST_SHEET - done)))
    step("Analyzing the corpus: what hits the top tanks, their defensives and swaps")
    tank.fetch_tank_damage(client, con, enc.id, diff)
    boss = main_boss(con, enc.id, diff, enc.name)
    # all the players read, every button a quarter of them press (Blessing of Sacrifice, 26%: "fewer than half")
    tl = build_timeline(con, enc.id, diff, boss, diff_name, spec, top=10_000, min_users=0.25)
    if not tl.kills:
        print(f"No kill of {enc.name} {diff_name} for {spec} {cls} yet.")
        return 1
    # a late stage's tank hits and presses lined up on its start (round 100), at this corpus' own stage starts: the
    # tank curve and swaps are its kills' (round 103: Stage Two at 2:58, every corpus', for its tanks' 2:36)
    from pathlib import Path

    from paf import stagetime

    clk = stagetime.clock(enc.id, diff, [Path(con.execute("PRAGMA database_list").fetchone()[2])])
    tls = stagetime.warp(tl, clk)
    curve, by, hitters = tank.tank_curves(con, enc.id, diff, max(tl.duration, tls.duration), clock=clk)
    found = tank.tank_busters(curve, by, top=3)  # its three biggest: five "biggest moments" lost the point
    healer.name_by_damage(found, by)  # by the window's share, as the raid's moments (a lone point named Slithering
    # Flame in Stage Two)
    swap_times, taunts = tank.swaps(con, enc.id, diff, clock=clk)
    from paf.defensives import is_defensive
    from paf.gamedata import is_mitigation, spell_cooldowns, weakens_enemy

    cds = spell_cooldowns()
    pressed = {n for (n, i) in con.execute(  # the spells the top tanks press themselves, short cooldowns only
        "SELECT DISTINCT a.name, a.id FROM player_cast c JOIN ranked r USING(report, fight_id) "
        "JOIN fight f USING(report, fight_id) JOIN ability a ON a.id=c.ability_id WHERE f.encounter_id=? "
        "AND f.difficulty=? AND c.actor_id=r.actor_id AND c.type='cast'", (enc.id, diff))
        if cds.get(i, (0.0, 1))[0] < 60}
    # active mitigation: a defensive buff (game data) from a spell they press, not a big cooldown (Avatar) nor a
    # talent's passive buff
    mitigation = sorted(((n, u) for sid, (n, u) in rotation.tops_buffs(con, enc.id, diff).items()
                         if u >= 0.3 and is_mitigation(sid) and n in pressed), key=lambda x: -x[1])[:6]
    # the short defensives most of them press: too frequent for a cooldown, too short for an uptime (Spell
    # Reflection's 5 s, Demoralizing Shout on the boss)
    kept = {n for n, _u in mitigation}
    from paf.healroles import on_cadence, press_moments

    def moments_of(a) -> list[float]:  # a short defensive is a timed answer too (Spell Reflection at 0:35); one
        casts = [p["casts"].get(a.name) or p["casts"].get(a.id) or [] for p in tls.players]  # on cooldown is not
        pulls = [(p.get("pull") or p["casts"]).get(a.name) or (p.get("pull") or p["casts"]).get(a.id) or []
                 for p in tls.players]  # its cadence in pull time, a cooldown's clock (round 101)
        every = on_cadence(pulls, a.per_kill, tls.duration)  # (Demoralizing Shout every 30 s): no moments
        lasts = [p.get("duration") or tls.duration for p in tls.players]  # a hit's share: of the kills reaching it
        if every:
            return [], every, [], casts, lasts
        times = press_moments(casts, max(1, round(a.per_kill)), tls.duration)[0]
        n = max(1, len(tls.players))  # each moment's share of the top players, as the cooldowns' chips
        return (times, 0.0, [sum(1 for ts in casts if any(abs(x - t) <= 8 for x in ts)) / n for t in times],
                casts, lasts)
    short_defs = sorted(((a.name, a.users, a.per_kill, *moments_of(a)) for a in tl.abilities
                         if a.users >= 0.5 and a.name not in kept
                         and (cds.get(a.id, (0.0, 1))[0] < healer.COOLDOWN_GAP
                              or a.per_kill > tl.duration / healer.COOLDOWN_GAP)
                         and (is_mitigation(a.id) or weakens_enemy(a.id))), key=lambda x: -x[1])[:4]
    builds = top_builds(con, enc.id, diff, spec, n=3)
    try:
        fetch_codes(client, con, builds)
    except Exception as ex:  # noqa: BLE001 - the import strings are a convenience
        print(f"  talent strings: skipped ({str(ex)[:80]})")
    from paf import healroles

    p = tank.TankPrep(
        enc.name, diff_name, healroles.pretty(cls, spec), tl.kills, tl.duration, curve, found, hitters,
        healer.cooldowns(tls, found), swap_times, taunts, mitigation,
        healer.build_rows(builds), healer.trinkets(con, enc.id, diff),
        bossguide.role_bullets(bossguide.load(enc.id, diff_name), "tank"), [(n, t) for n, t, _ in tls.phases],
        healroles.comps(con, enc.id, diff, role=healroles.TANKS),
        healroles.presence(con, enc.id, diff, role=healroles.TANKS),
        swap_after=tank.swap_causes(swap_times, tl.boss_casts), class_name=cls,
        rare=[c for c in healer.cooldowns(tls, found, min_users=0.25, max_users=0.5)
              if is_defensive(c.spell_id, c.name)],
        character=getattr(profile, "name", "") or "")
    p.staged = bool(clk)
    p.split, p.split_players = healer.contested(con, enc.id, diff, spec)
    if len(p.split) < 2:  # no talent 35-65%: the ones they differ on most, said as such
        p.split, p.split_players = healer.contested(con, enc.id, diff, spec, *healer.SPLIT, shown=6)
        p.split_wide = bool(p.split)
    p.builds = healer.build_rows(builds, p.split)  # the most played build's side of each split
    p.split_marks = healer.top_marks(builds, p.split, p.split_players)  # marked on the split rows (heal round 51)
    p.short_defs = short_defs
    p.hero = healer.hero_split(con, enc.id, diff, spec)
    p.no_taunt = [(n, t, *tank.reached(con, enc.id, diff, n))
                  for n, t in tank.taunt_immunity(bossguide.load(enc.id, diff_name), diff_name)]
    p.damage_kills = con.execute("SELECT COUNT(*) FROM tank_damage d JOIN fight f USING(report, fight_id) "
                                 "WHERE f.encounter_id=? AND f.difficulty=?", (enc.id, diff)).fetchone()[0]
    step("The stacks the top tanks swap at, and the deaths of each composition")
    tank.fetch_stacks(client, con, enc.id, diff)  # their stacking debuffs, a few kills
    from paf.gamedata import spell_names

    names = {**spell_names(), **dict(con.execute("SELECT id, name FROM ability").fetchall())}
    p.stacks = tank.stacks(con, enc.id, diff, names)
    roles = bossguide.ability_roles(bossguide.load(enc.id, diff_name))
    p.swap_debuff = tank.swap_debuff(p.stacks, {n for n, r in roles.items() if "tank" in r})
    healroles.fetch_heal_roles(client, con, enc.id, diff)  # each kill's deaths (and its healers), as for a healer
    p.presence = healroles.presence(con, enc.id, diff, role=healroles.TANKS)
    p.comps = healroles.comps(con, enc.id, diff, role=healroles.TANKS)
    also = {n: f"{s:.0%} of the damage the top tanks take" for n, s in hitters if round(s, 2) >= 0.05}  # another role's
    if p.swap_debuff in p.stacks:  # ability hitting the tanks too; the swap debuff as measured (the journal may say
        peak, secs = p.stacks[p.swap_debuff]  # "stacks" where heroic does not)
        hit = f"; {also[p.swap_debuff]}" if p.swap_debuff in also else ""
        also[p.swap_debuff] = ("measured on the top tanks: " + (
            f"they swap at about {peak} stacks, reached in about {secs:.0f} s" if peak >= 2 else
            f"they never take a second stack; the debuff lasts about {secs:.0f} s") + hit)
    p.abilities = _role_journal(enc.id, diff_name, "tank", tl, also, tls.phases,
                                hits=[m.t for m in found])
    out = data_dir() / "reports" / f"prep-{report_key(enc.name, diff_name)}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    healer.add_icons(p)
    try:  # the journal's icon for a name the journal has: one icon per ability per tab (round 45: Soul Transfer
        from paf.icons import icons_for  # two icons, bars and list)

        journal_ic = icons_for(bossguide.spell_refs(bossguide.load(enc.id, diff_name)))
        p.name_icons.update({n: ic for n, ic in journal_ic.items() if n in dict(p.hitters) and n != "Melee"})
    except Exception:  # noqa: BLE001 - offline: the spells' own icons
        pass
    out.write_text(tank.render_sheet(p), encoding="utf-8")
    for m in found:
        print(f"  tank buster at {healer._mmss(m.t)} ({m.ratio:.1f}x): {m.boss_spell}")
    print(f"  taunts: {taunts:.0f} a kill, at {', '.join(healer._mmss(t) for t in swap_times)}")
    step("Done")
    clock.save()
    print(f"\nPrep sheet: {out}")
    return 0


def _dispel_text(sections, name: str, diff_name: str) -> str:
    """What the dispelled ability does, from the journal or the spell's game data, with what it sets off (its
    children: Exploding Infection -> Caustic Explosion): the cost of the dispel, said next to it."""
    from paf import bossguide
    from paf.mechanics import walk

    def said(s) -> str:
        t = bossguide.readable(s.text, diff_name).strip() if s.text else ""
        return t or bossguide.readable(bossguide.describe(s.spell_id), diff_name).strip()
    for _, s in walk(sections):
        if s.kind == "ability" and s.title == name:  # the sentence on its removal, else its first one
            text = " ".join([said(s)] + [said(c) for c in s.children if c.kind == "ability"])
            sentences = re.split(r"(?<=[.!?])\s+", text)
            return next((x for x in sentences if re.search(r"\b(removal|removed|dispel)", x, re.I)), sentences[0])
    return ""


def _primary() -> dict:
    """Items' primary stats (paf.gamedata.item_primary), none offline: the loot then filters by class only."""
    try:
        from paf.gamedata import item_primary

        return item_primary()
    except Exception:  # noqa: BLE001 - offline
        return {}


def stage_time(t: float, pull: list[float], stage: list[float]) -> float:
    """A pull-time cast in stage time: its offset into its stage, from that stage's median start in stage time."""
    i = max((k for k, p0 in enumerate(pull) if p0 <= t), default=0)
    return round(t - pull[i] + stage[i], 1)


def _role_journal(encounter_id: int, diff_name: str, role: str, tl, also: dict[str, str] | None = None,
                  phases: list | None = None, shares: dict[str, float] | None = None,
                  hits: list[float] | None = None) -> str:
    """The Encounter Journal's stages for a healer's or a tank's sheet: that role's abilities in full, the others'
    named (paf.bossguide), with the boss's cast times from the top kills."""
    from paf import bossguide
    from paf.icons import icons_for

    sections = bossguide.load(encounter_id, diff_name)
    if not sections:
        return ""
    # the boss's casts up to the median kill: a later one is in a few kills only (round 95: Imbibe "4:36" on a
    # sheet whose median kill is 4:26)
    timings = {n: [t for t in ts if t <= tl.duration] for n, ts in tl.boss_casts}
    pull = sorted(t for _n, t, *_r in tl.phases)
    stage = sorted(t for _n, t, *_r in (phases or []))
    if len(pull) == len(stage) > 1 and pull != stage:  # a staged fight: each cast in stage time, the clock of its
        # big hits and of the fight tab (fresh heal review: Barrage drawn at 3:57, its hit at 3:50)
        timings = {n: [stage_time(t, pull, stage) for t in ts] for n, ts in timings.items()}
    return bossguide.abilities_html(sections, timings={n: ts for n, ts in timings.items() if ts},
                                    icon_map=icons_for(bossguide.spell_refs(sections)), role=role,
                                    difficulty=diff_name, also=also,  # the fight tab's stage starts (heal round
                                    phases=[(n, t) for n, t, *_r in (phases or tl.phases)],  # 12: 1:58 vs 1:49)
                                    shares=shares, duration=tl.duration, hits=hits)  # each stage's cast strip


def _prep_healer(args: argparse.Namespace, profile=None) -> int:
    """A healer's prep from the logs of the top healers of the spec (paf.healer): the raid damage and its big
    moments, when they press their healing cooldowns, their talents and trinkets, the Encounter Journal."""
    from paf import bossguide, healer, healroles, settings
    from paf.config import data_dir
    from paf.corpus import db
    from paf.corpus.analyze import main_boss
    from paf.corpus.template import report_key
    from paf.corpus.timeline import build_timeline
    from paf.progress import Clock
    from paf.talent_sim import fetch_codes, top_builds

    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    cls, spec = settings.get("class"), settings.get("spec")
    clock = Clock()
    step = clock.step
    con = db.connect()
    done = con.execute("SELECT COUNT(*) FROM fight WHERE encounter_id=? AND difficulty=? AND status='done'",
                       (enc.id, diff)).fetchone()[0]
    if done < 20 or args.refresh or args.refine:
        step("Collecting the corpus from Warcraft Logs")
        cmd_corpus(argparse.Namespace(boss=args.boss, difficulty=args.difficulty, kills=None, ilvl=None,
                                      list_only=False, retry=False, refetch=False, full_quota=True,
                                      limit=None if args.refine else max(0, FIRST_SHEET - done)))
    step("Analyzing the corpus: the raid damage and the top healers' cooldowns")
    healer.fetch_raid_damage(client, con, enc.id, diff)
    boss = main_boss(con, enc.id, diff, enc.name)
    # all the players read, every button a quarter of them press (Blessing of Sacrifice, 26%: "fewer than half")
    tl = build_timeline(con, enc.id, diff, boss, diff_name, spec, top=10_000, min_users=0.25)
    if not tl.kills:
        print(f"No kill of {enc.name} {diff_name} for {spec} {cls} yet.")
        return 1
    from paf import stagetime

    clk = stagetime.clock(enc.id, diff)  # a late stage's waves and answers lined up on its start (round 100)
    tls = stagetime.warp(tl, clk)        # the top players' presses in stage time, as the curve
    # one boss: its hits the same on every healer sheet
    curve = healer.raid_curve(con, enc.id, diff, tl.duration, pool=True, clock=clk)
    sections = bossguide.load(enc.id, diff_name)
    roles = bossguide.ability_roles(sections)
    from paf.mechanics import walk

    text = {s.title: bossguide.readable(s.text or bossguide.describe(s.spell_id), diff_name)  # as the boss tab
            for _, s in walk(sections) if s.kind == "ability"}
    tank_only = {n for n, r in roles.items() if r == ["tank"]}
    # a tank ability names a raid hit only when the journal says players take it (Nek'zali's Possession Barrage:
    # "damage to all players"); a bite on the tank every 30 s (Vashnik's Dripping Fangs) would name any wave
    skip = {n for n in tank_only if not re.search(r"\bplayers\b|\braid\b", text.get(n, ""), re.I)}
    raid = {n for n, t in text.items() if re.search(r"\ball players\b|\bthe raid\b", t, re.I)}
    found = healer.moments(curve, tl.boss_casts, skip=skip, raid=raid)
    by = healer.raid_by_ability(con, enc.id, diff, tl.duration, pool=True, clock=clk)
    if by:  # measured: what hits the raid there
        healer.name_by_damage(found, by)
        pull = sorted(t for _n, t, *_r in tl.phases)  # the casts on the hits' clock (stage time when staged)
        stage = sorted(t for _n, t, *_r in tls.phases)
        same = len(pull) != len(stage) or pull == stage
        healer.mark_unsure(found, {n: [t if same else stage_time(t, pull, stage) for t in ts if t <= tl.duration]
                                   for n, ts in tl.boss_casts})
    for m in found:
        if not by and m.boss_spell in tank_only:
            m.boss_spell += ", aimed at the tank"
    builds = top_builds(con, enc.id, diff, spec, n=3)
    try:
        fetch_codes(client, con, builds)
    except Exception as ex:  # noqa: BLE001 - the import strings are a convenience
        print(f"  talent strings: skipped ({str(ex)[:80]})")
    h = healer.HealerPrep(
        enc.name, diff_name, healroles.pretty(cls, spec), tl.kills, tl.duration, curve, found,
        healer.cooldowns(tls, found), healer.build_rows(builds),
        healer.trinkets(con, enc.id, diff), bossguide.role_bullets(bossguide.load(enc.id, diff_name), "healer"),
        [(n, t) for n, t, _ in tls.phases], class_name=cls, character=getattr(profile, "name", "") or "")
    h.staged = bool(clk)
    if by:  # the raid's damage taken by ability over the kills read: the boss tab's bars (fresh heal review)
        totals = {n: sum(v) for n, v in by.items()}
        whole = sum(totals.values()) or 1.0
        h.hitters = [(n, t / whole) for n, t in sorted(totals.items(), key=lambda x: (-x[1], x[0]))
                     if t / whole >= 0.03][:8]
    healer.two_step(tls, h.cooldowns, found)  # Stasis: its release and what it stores
    for c in h.cooldowns:
        if c.release is not None:
            c.stored = healer.stored_spells(con, enc.id, diff, c.name)
    h.abilities = _role_journal(enc.id, diff_name, "healer", tl, healer.moment_notes(found),
                                tls.phases, dict(h.hitters),  # each ability its share of the raid's damage
                                [m.t for m in found])  # the big hits on the stages' cast strips
    h.named_by_damage = bool(by)
    h.raid_kills = healer.raid_kills(con, enc.id, diff, pool=True)
    h.hero = healer.hero_split(con, enc.id, diff, spec)
    ext = [x for x in [*h.cooldowns, *h.rare] if healer._external(x.spell_id)]  # Life Cocoon: some on the Monk
    shares = healer.on_others(con, enc.id, diff, spec, [x.spell_id for x in ext])
    for x in ext:
        x.on_others = shares.get(x.spell_id, -1.0)
    h.casts = {n: len(ts) for n, ts in tl.boss_casts}
    h.split, h.split_players = healer.contested(con, enc.id, diff, spec)
    if len(h.split) < 2:  # one talent 35-65% or none: the ones they differ on most, said as such
        h.split, h.split_players = healer.contested(con, enc.id, diff, spec, *healer.SPLIT, shown=6)
        h.split_wide = bool(h.split)
    h.builds = healer.build_rows(builds, h.split)  # the most played build's side of each split
    h.split_marks = healer.top_marks(builds, h.split, h.split_players)  # marked on the split rows (heal round 51)
    from paf.gamedata import dispel_type
    from paf.mechanics import walk

    h.dispellable = []  # the journal's flags, else the spell's dispel type in the game data, at this difficulty
    for _, s in walk(sections):
        if s.kind != "ability" or not s.for_difficulty(diff_name):
            continue
        kind = next((f for f in s.flags if f in ("magic", "curse", "poison", "disease")), "")
        try:
            kind = kind or (dispel_type(s.spell_id) if s.spell_id else "")
        except OSError:
            pass
        if kind and (s.title, kind) not in h.dispellable:
            h.dispellable.append((s.title, kind))
    h.dispels_checked = True

    worn = {n for n, _i, _s in h.trinkets}
    # every long cooldown fewer than half of them press (Pain Suppression, 34%): 25-50% fell between the two lists
    # no potion (they crowded out Healing Tide Totem) nor spell on enemies; worn trinkets go to their own section
    worn_items = {n for n, _i, _s in h.trinkets}
    h.potions = [c for c in healer.cooldowns(tls, found, min_users=0.25) if healer._item(c.spell_id)
                 and c.name not in worn_items]  # a mana potion 43% drink: on the fight tab, as the tank's
    h.rare = sorted((c for c in healer.cooldowns(tls, found, min_users=0.02, max_users=0.5)
                     if c.name in worn or not (healer._item(c.spell_id) or healer._enemy(c.spell_id))),
                    key=lambda c: -c.users)[:5]
    step("The top raids' healers: their compositions and what each spec does here")
    healroles.fetch_heal_roles(client, con, enc.id, diff)
    from paf.gamedata import spell_names

    names = {**spell_names(), **dict(con.execute("SELECT id, name FROM ability").fetchall())}
    h.comps, h.presence = healroles.comps(con, enc.id, diff), healroles.presence(con, enc.id, diff)
    healroles.fetch_dispels(client, con, enc.id, diff)  # what the top healers really remove, a few kills
    h.dispelled, h.dispel_kills = healroles.dispelled(con, enc.id, diff, names)
    h.dispel_text = _dispel_text(sections, h.dispelled[0][0], diff_name) if h.dispelled else ""
    h.dispel_delay = healroles.dispel_delay(con, enc.id, diff, h.dispelled[0][0], names) if h.dispelled else None
    pool = healroles.pooled_kills(enc.id, diff)  # every corpus' kills of the boss: its sheets say the same numbers
    h.roles = healroles.roles(con, enc.id, diff, names, ranked=(cls, spec), pool=pool)
    n, own_dur, _dead = healroles.sample(con, enc.id, diff)
    h.own_kills, h.own_median, h.own_timed = n, own_dur, healroles.timed_in(con, enc.id, diff)
    h.own_sample = f"the {n} kills of the top {healroles.pretty(cls, spec)}s"
    import statistics as st

    pooled = [pool[1][k] for k in pool[0] if pool[1].get(k)]
    h.role_kills, h.role_median = len(pool[0]), (st.median(pooled) if pooled else 0.0)
    h.role_sample = (f"kills of the boss read for any spec's sheet, each kill's top-ranked player left out (its kill "
                     f"was picked for it), median {healer._mmss(h.role_median)}")
    for r in h.roles:
        print(f"  {r.spec} ({r.players} healers): {'; '.join(r.jobs)}")
    out = data_dir() / "reports" / f"prep-{report_key(enc.name, diff_name)}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    healer.add_icons(h)
    out.write_text(healer.render_sheet(h), encoding="utf-8")
    for m in found:
        print(f"  big raid damage at {healer._mmss(m.t)} ({m.ratio:.1f}x): {m.boss_spell}")
    for c in h.cooldowns:
        print(f"  {c.name}: {', '.join(healer._mmss(t) for t in c.times)}")
    step("Done")
    clock.save()
    print(f"\nPrep sheet: {out}")
    return 0


def cmd_lastraid(args: argparse.Namespace) -> int:
    """Read the last log of the characters ticked "read my logs at launch" (paf.lastraid; started by the app)."""
    from paf import lastraid

    return lastraid.run()


def cmd_raidlead(args: argparse.Namespace) -> int:
    """Read the raid's roster and its specs' talent rankings for the raid lead page (paf.raidlead; started by the
    app)."""
    from paf import raidlead

    return raidlead.run()


def cmd_raidqueue(args: argparse.Namespace) -> int:
    """Prepare every boss of the raid queue, one after the other (paf.raidqueue; started by the app)."""
    from paf import raidqueue

    return raidqueue.run()


def calibration_note(got: float, target: float, scale: float = 0.1) -> str:
    """What a boss share the sims cannot reach means for the numbers, in the direction it really goes."""
    where = "With every add wave at its full size" if scale >= 1 else "Even with the add waves counted at the minimum"
    head = (f"{where}, SimC's default priority list, in the top "
            f"players' gear, puts {got:.0%} of its damage on the boss vs {target:.0%} in their logs: ")
    if got > target:
        return (head + "SimC keeps single-target spells on the boss while real players also spend them on adds and "
                "burst targets. Boss-only numbers are optimistic, add damage pessimistic.")
    return (head + "SimC spreads more of it on the adds than real players do (cleave and AoE hit every add in range). "
            "Boss-only numbers are pessimistic, add damage optimistic.")


FIRST_PREP = "First prep of this boss for this spec on this computer: every sim runs."


def cmd_prep(args: argparse.Namespace) -> int:
    import webbrowser

    from paf import settings, simc
    from paf.calibrate import calibrate, real_boss_share
    from paf.cdplan import compare_plans
    from paf.config import data_dir
    from paf.corpus import db
    from paf.corpus.analyze import analyze
    from paf.corpus.template import _slug, build_template, report_key, template_path
    from paf.corpus.timeline import build_timeline, render_html
    from paf.gamedata import item_inventory_types, item_sets
    from paf.prep_report import PrepData, render, sheet_pickle
    from paf.profile import parse_simc_export
    from paf.talent_sim import compare as compare_builds
    from paf.topgear import FightProfile, GearPool, run_topgear

    profile_text, origin = _load_profile(args.profile)
    profile = parse_simc_export(profile_text)
    from pathlib import Path

    from paf.profile import role, use_profile_spec

    playing = Path(origin).resolve() == (data_dir() / "profiles" / "current.simc").resolve()
    use_profile_spec(profile, persist=playing)  # the corpus, timelines and talents are the loaded character's spec's
    if role(profile) == "healer":  # no SimulationCraft for healing: a prep from the logs only (issue #16)
        return _prep_healer(args, profile)
    if role(profile) == "tank":  # from the logs of the top tanks too (issue #15)
        return _prep_tank(args, profile)
    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    spec = settings.get("spec")
    con = db.connect()
    root = simc.new_run_dir(label=f"prep-{_slug(enc.name)}")

    from paf.progress import Clock

    clock = Clock()
    step = clock.step  # prints the step with its time: the app predicts the time left from it
    first = not (data_dir() / "reports" / f"prep-{report_key(enc.name, diff_name)}.html").is_file()
    if first:  # its steps' times are kept apart, and the app predicts the time left from them (paf.progress)
        print(FIRST_PREP, flush=True)

    from paf import pack

    cls = settings.get("class")
    partial = None  # a first pass from part of the corpus: (kills used, kills found)
    fresh = args.refresh or args.refine  # the second pass makes the pack again from the whole corpus
    pk = None if fresh else pack.load(enc.id, diff, cls, spec)
    if not fresh and (pk is None or pack.is_stale(pk.created)):
        shared = pack.fetch_shared(enc.id, diff, cls, spec)  # another player of the app may have made a fresh one
        if shared is not None and (pk is None or shared.created > pk.created):
            pk = shared
            print(f"Downloaded the shared prep pack of {spec} {cls} ({pk.created[:16].replace('T', ' ')} UTC).")
    if pk is not None and pack.is_stale(pk.created):
        print(f"Prep pack from {pk.created[:16].replace('T', ' ')} UTC: made before this week's reset, rebuilding it "
              f"from the logs.")
        pk = None
    if pk is not None:  # the corpus grew since (the background download after a first prep): a finer pack from it
        local = con.execute("SELECT COUNT(*) FROM fight WHERE encounter_id=? AND difficulty=? AND status='done' "
                            "AND COALESCE(cohort, '') != 'focus'", (enc.id, diff)).fetchone()[0]
        if local >= pk.kills + pack.GROWN:
            print(f"Your corpus has {local} kills, the prep pack {pk.kills}: making it again from the corpus.")
            pk = None
    if pk is not None:  # what the logs give, already computed: no corpus, no validation sims
        step(f"Using the prep pack ({pk.kills} top kills, {pk.created[:10]})")
        boss = pk.boss
        raw = pack.Fight.from_dict(pack.asdict(pk.fight))
        raw.movement_scale = 1.0  # as from the corpus: the adds are calibrated first, the movement scale comes after
        kills, phases, moving_share, add_share = pk.kills, pk.phases, pk.moving_share, pk.add_share_spec
    else:
        done = con.execute("SELECT COUNT(*) FROM fight WHERE encounter_id=? AND difficulty=? AND status='done' "
                           "AND COALESCE(cohort, '') != 'focus'",
                           (enc.id, diff)).fetchone()[0]
        if done < 20 or args.refresh or args.refine:
            # the sheet from the first FIRST_SHEET kills (paf.corpus: the fight is as precise as with 200, the
            # talents within 3 points), the whole quota; the rest of the corpus comes in the background afterwards
            step("Collecting the corpus from Warcraft Logs")
            cmd_corpus(argparse.Namespace(boss=args.boss, difficulty=args.difficulty, kills=None, ilvl=None,
                                          list_only=False, retry=False, refetch=False, full_quota=True,
                                          limit=None if args.refine else max(0, FIRST_SHEET - done)))
        mech_missing = con.execute(
            "SELECT COUNT(*) FROM fight f LEFT JOIN mech_status m USING(report, fight_id) "
            "WHERE f.encounter_id=? AND f.difficulty=? AND f.status='done' AND m.report IS NULL "
            "AND COALESCE(f.cohort, '') != 'focus'",
            (enc.id, diff)).fetchone()[0]
        if mech_missing:
            from paf.corpus.mechanics import fetch_mechanics

            step(f"Collecting who handles each mechanic ({mech_missing} kills)")
            with client.no_quota_wait():  # optional: never an hour's wait for it (issue #34)
                fetch_mechanics(client, con, enc.id, diff, [])

        if not args.refine:  # a first pass from part of the ranked kills: the sheet says so
            used, pending = (con.execute(f"SELECT COUNT(*) FROM fight WHERE encounter_id=? AND difficulty=? "
                                         f"AND status='{st}'", (enc.id, diff)).fetchone()[0]
                             for st in ("done", "pending"))
            partial = (used, used + pending) if pending else None
        step("Analyzing the corpus")
        boss = main_boss(con, enc.id, diff, enc.name)
        rep = analyze(con, enc.id, diff, boss, spec)
        from paf.corpus.analyze import boss_units, council
        from paf.corpus.units import fetch_boss_auras, fetch_council_stack, fetch_npc_stack, fetch_unit_windows

        fetch_unit_windows(client, con, enc.id, diff, boss)
        if members := council(con, enc.id, diff) or boss_units(con, enc.id, diff):  # bosses hit at once
            fetch_council_stack(client, con, enc.id, diff, members)
        fetch_boss_auras(client, con, enc.id, diff, boss)
        fetch_npc_stack(client, con, enc.id, diff)
        from paf import demands, encmodel

        try:  # the shields the game data shows (paf.encmodel): how fast the top raids break them
            shields = {w.spell for w in demands.from_model(encmodel.build(enc.id, diff_name)) if w.kind == "shield"}
            with client.no_quota_wait():
                demands.fetch_shields(client, con, enc.id, diff, shields)
        except Exception as ex:  # noqa: BLE001 - an extra of the sheet: never fails the prep
            print(f"  shields: skipped ({str(ex)[:120]})")
        from paf.corpus.lust import MAX_KILLS, fetch_lust

        if (n := MAX_KILLS - con.execute("SELECT COUNT(*) FROM raid_lust l JOIN fight f USING(report, fight_id) "
                                         "WHERE f.encounter_id=? AND f.difficulty=?",
                                         (enc.id, diff)).fetchone()[0]) > 0:
            print(f"  reading the top raids' Bloodlust (up to {n} kills, once)...", flush=True)
            with client.no_quota_wait():  # read once over several preps if need be
                fetch_lust(client, con, enc.id, diff)
        raw, info = build_template(con, enc.id, diff, boss, spec, diff_name, title=enc.name)
        kills, phases, moving_share = rep.kills, [(n, m) for n, _, m, _ in rep.phases], info.moving_share
        add_share = rep.ranked_add_share[1]
    from paf.notes import refresh_notes, with_notes

    refresh_notes(template_path(enc.name, diff_name), raw)
    fight = with_notes(raw, template_path(enc.name, diff_name), verbose=True)
    d = PrepData(enc.name, diff_name, spec, profile.name or origin, kills=kills, duration=fight.duration)
    d.partial = partial
    from paf.characters import is_imported

    d.imported = is_imported(profile_text)  # found on Warcraft Logs: no bags, the sheet asks for the /simc export
    d.phases = list(phases)
    from paf import raidlead
    from paf.corpus.lust import lust_spots

    spots = pk.lust_spots if pk is not None else lust_spots(con, enc.id, diff, list(phases), fight.duration)
    picked = next((s for s in spots if s.label == raidlead.lust_pick(enc.id, diff)), None)
    if picked is not None:  # the raid lead's spot (paf.raidlead), else the top raids' most used one (the fight's)
        fight.lust_time, d.lust_pick = picked.t, picked.label
        print(f"  Bloodlust: {picked.label.lower()}, your raid lead's pick")
    d.lust_spots = [(sp, None, None) for sp in spots]
    d.lust, d.pi, d.moving_share = fight.lust_time, fight.power_infusion, moving_share
    d.add_share_spec = add_share
    print(f"  {kills} kills, {len(fight.add_waves)} add waves / targets, duration {_mmss(fight.duration)}")

    step("Calibrating the fight on the logs")
    waves = {re.sub(r"\s*\([^)]*\)", "", w.name).strip() for w in fight.add_waves}
    local = real_boss_share(con, enc.id, diff, boss, spec, waves) if con is not None else None
    target = local if local is not None else pk.boss_share if pk is not None else None
    if local is None and pk is not None and not pk.boss_share_waves and any(not w.scalable for w in fight.add_waves):
        d.notes.append("The top players' boss share comes from an older prep pack that counts boss units played as "
                       "add waves (an Echo, a guardian) as the boss: the calibration leans toward fewer adds.")
    if target is not None:
        cal = calibrate(profile_text, fight, target, root / "calibrate")
        fight.add_scale = cal.scale
        d.boss_share_real, d.add_scale = target, cal.scale
        got = cal.achieved
        print(f"  top players: {target:.0%} of damage on the boss; add counts x{cal.scale:g}"
              + (f" (simulated: {got:.0%})" if got is not None else ""))
        if got is not None and abs(got - target) > 0.05:
            d.notes.append(calibration_note(got, target, cal.scale))
    if pk is not None:  # the pack's validation: the top players' characters were simmed when it was made
        fight.movement_scale = pk.fight.movement_scale
        d.validation = pk.validation
        if d.validation:
            print(f"  simulated / real DPS of the top players: {d.validation[1]:.2f} with movement "
                  f"x{fight.movement_scale:g} (from the pack)")
        if fight.movement_scale < 1:
            d.notes.append(f"Movement inferred from the top players' trajectories is scaled by "
                           f"{fight.movement_scale:g}: they keep casting while moving, which SimC's movement windows "
                           f"do not model.")
    elif not args.no_validate:
        from paf.validate import calibrate_movement, validate

        step("Validating the fight on the top players' own characters")
        checks = validate(con, client, enc.id, diff, spec, fight, root / "validate", players=4,
                          race=profile.header.get("race", "orc"))
        if checks:
            scale, points = calibrate_movement(checks, fight, root / "validate-movement")
            fight.movement_scale = scale
            ratio = dict(points).get(scale) or min(points, key=lambda p: abs(p[0] - scale))[1]
            d.validation = (min(r for _, r in points), ratio, max(r for _, r in points))
            print(f"  simulated / real DPS of the top players: {ratio:.2f} with movement x{scale:g}")
            defaults = [c.sim_default / c.real for c in checks if c.sim_default and c.real]
            if defaults:
                import statistics
                print(f"  (cooldowns held for the vulnerability windows like the tops; default APL, movement x0: "
                      f"{statistics.median(defaults):.2f})")
            if scale < 1:
                d.notes.append(f"Movement inferred from the top players' trajectories is scaled by {scale:g}: they "
                               f"keep casting while moving, which SimC's movement windows do not model.")
    raw.add_scale, raw.movement_scale = fight.add_scale, fight.movement_scale
    raw.save(template_path(enc.name, diff_name))
    pack_fight = pack.Fight.from_dict(pack.asdict(raw))  # for a new pack: the add scale is each player's own
    pack_fight.add_scale = 1.0
    # the logs' count, as the player sees it in game (the sim's own is scaled by add_scale: Nek'zali's 6 Restless
    # Amani read "2 x" on the fight tab, 6 on Dig deeper's chart; a review)
    d.waves = [(w.time, w.count, w.lifetime, w.name) for w in fight.add_waves]
    d.waves += [(v.start, 0, v.duration, f"{v.name}: boss takes x{v.multiplier:g} damage") for v in fight.vulnerable]
    d.waves.sort()
    described: list[str] = []
    planned, ppath = _fight_with_plan(enc, diff_name, described)
    if ppath is not None:
        fight = planned
        d.assigns = described or [f"from your plan {ppath.name}"]
    d.fight = fight
    try:  # what the fight demands: its DPS checks, its add bursts, its amps (paf.demands)
        from dataclasses import asdict

        from paf import demands, encmodel

        model = encmodel.build(enc.id, diff_name)  # the game data first, the logs place it (in the sims' time)
        wins = demands.place(demands.from_model(model), model, con, enc.id, diff, None, fight)
        d.demands = {"windows": [asdict(w) for w in wins], "damage": {}} if wins else None
    except Exception as ex:  # noqa: BLE001 - an extra of the sheet: never fails the prep
        print(f"  the fight's demands: skipped ({str(ex)[:120]})")

    if args.objective is not None:  # the player's own choice wins over the raid's log
        d.goal = "boss" if args.objective >= 0.5 else "total"
    raid_url = args.raid or _plan_raid(enc, diff_name)
    if raid_url or settings.get("guild"):
        step("Your raid and the adds")
        try:
            if not raid_url:
                from paf.raidneed import guild_report

                raid_url = guild_report(client, settings.get("guild"), settings.get("guild_server"),
                                        settings.get("guild_region"), enc.id, diff)
            d.raid = _raid_verdict(client, con, enc, diff, raid_url, profile, spec,
                                   types=pk.add_types if pk is not None else None)
            from paf import review
            from paf.wcl import WCLError

            try:  # your own pull in that log next to the top players': casting, moving
                activity = (pk.activity if pk is not None and pk.activity
                            else review.tops_activity(con, enc.id, diff, spec))  # an older pack: the local corpus
                d.review = review.review(client, raid_url, enc.id, diff, profile.name, [n for n, _ in d.phases],
                                         activity, profile.class_name) if activity and activity[0] is not None else None
            except (WCLError, ValueError, KeyError, TypeError) as ex:
                print(f"  your own pull could not be read: {str(ex)[:120]}")
            if d.review:
                r = d.review
                print(f"  your {r.fight}: casting {r.active:.0%} of the time (top players {r.tops_active or 0:.0%}), "
                      f"moving {r.moving:.0%} (top players {r.tops_moving or 0:.0%})")
            d.raid_tools = _raid_tools(client, con, enc, diff, raid_url,
                                       (profile.name or "", f"{spec} {settings.get('class') or ''}".strip()))
        except (ValueError, OSError, KeyError, TypeError) as ex:
            print(f"  could not read your raid's log: {ex}")
            d.notes.append(f"Your raid's log could not be read ({ex}).")
        if d.raid and d.raid.verdicts:
            for v in d.raid.verdicts:
                print(f"  {v.add.name}: {v.verdict} - {v.reason}")
            if args.objective is None:
                args.objective = 1.0 if d.raid.objective == "boss" else 0.0
                print(f"  -> cooldowns and gear for {'boss' if args.objective else 'total'} damage")
        elif d.raid:
            print("  no add type takes a real share of the damage on this boss: nothing to decide")
    if args.objective is None:
        args.objective = 0.0

    step("Simming your character on the fight")
    real = simc.run(simc.build_input(profile_text, fight.to_simc()), root / "fight", target_error=args.error)
    dummy = simc.run(simc.build_input(profile_text, ["fight_style=Patchwerk", f"max_time={simc.fmt(fight.duration)}",
                                                     "desired_targets=1"]), root / "patchwerk", target_error=args.error)
    d.sim_dps, d.patchwerk_dps = real.baseline["dps"].mean, dummy.baseline["dps"].mean
    d.sim_boss_dps = real.baseline["prioritydps"].mean if "prioritydps" in real.baseline else None
    from paf.fight import merged_movement

    strat_moves = [w for w in merged_movement(fight.movement) if not w.distance]
    moving_s = sum(w.duration for w in strat_moves)
    move_cost = None
    if moving_s >= 10:  # what moving without casting costs you: the fight without, then with its movement windows
        from paf import movement

        still = [line for line in fight.to_simc() if not line.startswith("raid_events")]
        res = simc.run(simc.build_input(profile_text, still + fight.raid_event_lines(movement_scale=0.0),
                                        {"moving": fight.raid_event_lines(movement_scale=1.0)}),
                       root / "movement", target_error=args.error)
        ps = next((p for p in res.profilesets if p.name == "moving"), None)
        if ps is not None:
            move_cost = movement.cost(res.baseline["dps"].mean, ps.dps.mean, moving_s)
            print(f"  10 s of movement without casting: -{move_cost:.2f}% DPS"
                  f" (the top players lose x{fight.movement_scale:g} of that)")

    others = [sp for sp in spots if sp.t != fight.lust_time]
    if others:  # what each of the top raids' other Bloodlust spots would give you, against the fight's
        res = simc.run(simc.build_input(profile_text, fight.to_simc(), {
            f"lust{i}": ["override.bloodlust=0"] if sp.t is None else [f"bloodlust_time={simc.fmt(sp.t)}",
                                                                       "override.bloodlust=1"]
            for i, sp in enumerate(others)}), root / "lust", target_error=args.error)
        gains = {}
        for i, sp in enumerate(others):
            ps = next((x for x in res.profilesets if x.name == f"lust{i}"), None)
            if ps is not None:
                gains[sp.label] = (res.delta_pct(ps), res.delta_pct(ps, "prioritydps")
                                   if "prioritydps" in ps.metrics and "prioritydps" in res.baseline else None)
        d.lust_spots = [(sp, *gains.get(sp.label, (0.0, 0.0) if sp.t == fight.lust_time else (None, None)))
                        for sp in spots]
        base = res.baseline["dps"]
        d.lust_noise = round(base.error / base.mean * 100 * 2 ** 0.5, 2) if base.mean else 0.0  # one spot vs another
        for sp, tot, _b in d.lust_spots:
            if tot is not None:
                print(f"  Bloodlust {sp.label.lower()} ({sp.share:.0%} of the top raids): {tot:+.2f}% DPS")

    step("Cooldown timelines of the top players")
    if pk is not None:
        tl, tl_all = pk.timeline, pk.timeline_all
    else:
        from paf.corpus.collect import backfill_npc_actors

        backfill_npc_actors(client, con, enc.id, diff)
        tl = build_timeline(con, enc.id, diff, enc.name, diff_name, spec, top=25)
        tl_all = build_timeline(con, enc.id, diff, enc.name, diff_name, spec, top=10_000)
    reports = data_dir() / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    tl_file = reports / f"timeline-{report_key(enc.name, diff_name)}.html"
    tl_file.write_text(render_html(tl), encoding="utf-8")
    d.timeline_file = tl_file.name
    from paf import movement

    d.movement = movement.Movement(movement.mobility(tl_all, strat_moves), move_cost, fight.movement_scale,
                                   d.moving_share)

    fights = {"boss fight": fight.to_simc(),
              "patchwerk": ["fight_style=Patchwerk", f"max_time={simc.fmt(fight.duration)}", "desired_targets=1"]}
    step("Talent builds of the top players")
    if pk is not None:
        builds = pk.builds
    else:
        from paf.talent_sim import fetch_codes, top_builds

        builds = top_builds(con, enc.id, diff, spec)
        fetch_codes(client, con, builds)
    d.talents = compare_builds(profile_text, builds, fights, root / "talents", target_error=args.error)
    for r in d.talents.rows if d.talents else []:  # the swapped talents: icons and Wowhead tooltips on the sheet
        for side in r.swaps:
            for t in side:
                if t and t[1]:
                    d.links.setdefault(t[0], f"spell={t[1]}")
    from paf import specgear

    # the specs you ticked in the guide (the owner, 2026-11-12: "the ones I am OK to play"); none: no comparison
    others = {x for x in (getattr(args, "specs", "") or "").split(",") if x in specgear.DAMAGE_SPECS.get(cls, ())
              and x != spec}
    if others and spec in specgear.DAMAGE_SPECS.get(cls, ()):
        step("Your class's specs on this boss")
        try:  # your character in each damage spec of your class, on this fight with your assignments (paf.specgear)
            from paf.prep_report import wanted

            role = wanted(d) or "boss"  # padding: total damage; else boss damage
            sg = specgear.compare(profile_text, client, enc, diff, diff_name, cls, spec, fight.to_simc(),
                                  root / "specs", character=_active_character(), target_error=args.error,
                                  metric="dps" if role == "total" else "bossdps", log=lambda m: print(m, flush=True),
                                  specs=others)
            d.specs = specgear.to_json(sg) | {"role": role, "assigns": len(d.assigns)}
            print(f"  {d.specs['sentence']}")
            timelines = {r.spec: r.timeline for r in sg.rows if r.timeline}
            if d.demands and len(timelines) > 1:  # each spec's damage in the fight's windows: what decides a spec
                wins = [demands.Window(**w) for w in d.demands["windows"]]
                d.demands["damage"] = demands.compare(wins, timelines)
        except Exception as ex:  # noqa: BLE001 - an extra of the prep: never fails it
            print(f"  your class's specs: skipped ({str(ex)[:120]})")
    from paf.prep_report import _key as cd_key_of

    for ab in tl_all.abilities:  # when the top players cast each cooldown (for the plan timelines)
        d.tops_casts[cd_key_of(ab.name)] = [t for p in tl_all.players for t in p["casts"].get(ab.id, [])]
    d.tops_players = len(tl_all.players)
    from paf.wowhead import profile_refs, spell_ref

    d.links.update(profile_refs(profile))
    for ab in tl_all.abilities:
        d.links.setdefault(ab.name, spell_ref(ab.id))
        d.links.setdefault(cd_key_of(ab.name), spell_ref(ab.id))  # cooldown keys of the plans
    for ab in tl_all.abilities:
        d.cd_names.setdefault(cd_key_of(ab.name), ab.name)
    for slot in ("trinket1", "trinket2", "main_hand"):
        it = profile.equipped.get(slot)
        if it and it.name:
            d.cd_names[slot] = d.cd_names[f"use_item:{slot}"] = it.name
        if it and it.name in d.links:
            d.links[f"use_item:{slot}"] = d.links[it.name]
    d.alignment = tops_alignment_safe(tl_all, fight)
    mechs = _boss_guide(d, con, enc, diff, diff_name, spec, tl_all, fight, pk)
    d.mech_times = {m.name: [round(t, 1) for t in m.times] for m in mechs or [] if m.times}  # when each one lands
    from paf import defensives

    d.defensives = pk.defensives if pk is not None else defensives.analyze(con, enc.id, diff, spec)
    for m in d.defensives.moments if d.defensives else []:
        for name, sid, _ in m.spells:
            d.links.setdefault(name, spell_ref(sid))
        if m.boss_ability and m.boss_spell_id:
            d.links.setdefault(m.boss_ability, spell_ref(m.boss_spell_id))
    if pk is None:  # share what the logs gave, computed: the next prep of this spec and boss skips the corpus
        from paf import raidneed
        from paf import review as review_mod

        new = pack.PackData(enc.id, diff, cls, spec, pack.now_utc(), kills, boss, pack_fight, list(phases), add_share,
                            moving_share, target, d.validation, tl, tl_all, builds,
                            raidneed.add_types(con, enc.id, diff), mechs, d.actions, d.defensives,
                            review_mod.tops_activity(con, enc.id, diff, spec), boss_share_waves=True,
                            lust_spots=spots)
        print(f"  prep pack saved: {pack.save(new)}")
        if settings.get("share_packs") == "on" and new.validation:
            print(f"  prep pack {pack.publish(new)}")
    slow = _slow_fight(con, enc, diff, diff_name, spec, boss, fight, d, spots)
    if args.no_optimize:
        step("Cooldown plans")
        d.plans = compare_plans(profile_text, tl_all, fight, root / "cdplan", target_error=args.error / 2,
                                objective=args.objective)
    else:
        from paf.optimize import mrt_note, optimize_all

        step("Ideal cooldown plan per objective, with sensitivity checks")
        d.optimized, cds = optimize_all(profile_text, fight, root / "optimize", target_error=args.error,
                                        alignment=d.alignment, validation=d.validation[1] if d.validation else None,
                                        extra_variants={slow.label: slow.fight} if slow else None)
        d.mrt = {p.objective: mrt_note(enc.name, p, fight, d.cd_names) for p in d.optimized}
        for p in d.optimized:  # the opener's spells: their icons and Wowhead links (issue #39)
            for _t, n, sid in [*p.opener, *p.default_opener]:
                d.links.setdefault(n, f"spell={sid}")
            for notes in (p.notes, p.default_notes):  # what is up at a press, the burst split (issue #41)
                for sid, n in (notes.names if notes else {}).items():
                    d.links.setdefault(n, f"spell={sid}")
        if d.defensives and d.defensives.moments:  # the defensive moments go in every note
            extra = defensives.mrt_lines(d.defensives)
            d.mrt = {o: n + "\n" + "\n".join(extra) for o, n in d.mrt.items()}
        from paf.optimize import nsrt_note

        spell_ids = {n.lower(): int(r.split("=", 1)[1]) for n, r in d.links.items()
                     if r.startswith("spell=") and r.split("=", 1)[1].isdigit()}
        player = profile.name or "everyone"
        d.nsrt = {p.objective: nsrt_note(enc.id, p, fight, d.game_phases or d.phases, player, spell_ids, d.cd_names)
                  for p in d.optimized}
        if d.defensives and d.defensives.moments:
            extra = defensives.nsrt_lines(d.defensives, enc.id, d.game_phases or d.phases, player)
            d.nsrt = {o: n + ("\n" + "\n".join(extra) if extra else "") for o, n in d.nsrt.items()}
        raid_notes = [n for o, n in d.mrt.items() if o != "adds"]  # "damage to adds" is not a raid plan
        (reports / f"mrt-{report_key(enc.name, diff_name)}.txt").write_text("\n\n".join(raid_notes) + "\n",
                                                                         encoding="utf-8")

    # the fight (and the cooldown plan to follow) as simc lines, to sim it on Raidbots
    from paf.export import fight_lines
    from paf.prep_report import wanted

    title = f"{enc.name} {diff_name}"
    d.export = {"": fight_lines(title, fight)}
    goal = wanted(d) or ("boss" if args.objective is not None and args.objective >= 0.5 else "total")
    plan = next((p for p in d.optimized if p.objective == goal and p.gain > 2 * p.error), None)
    from paf.cdplan import action_name, dump_apl, parse_apl

    apl = parse_apl(dump_apl(profile_text, root / "apl-export"))
    # what the priority list casts before the pull (Stormkeeper...): the sheet says to precast it
    d.precast = list(dict.fromkeys(d.cd_names[n] for n in (action_name(a) for a in apl.get("precombat", []))
                                   if n in d.cd_names))
    if plan is not None:
        from paf.optimize import apply_rules

        label = "boss damage" if goal == "boss" else "total damage (pad)"
        d.export[label] = fight_lines(title, fight, label, apply_rules(apl, plan.choice))
    (reports / f"fight-{report_key(enc.name, diff_name)}.simc").write_text(
        list(d.export.values())[-1], encoding="utf-8")

    if not args.no_gear:
        pool = GearPool(profile, item_inventory_types(), item_sets())
        gear_profile = profile_text
        if pool.candidates:
            want = "boss" if args.objective >= 0.5 else "total"
            from paf.simple import fallen

            plan = next((p for p in d.optimized if p.objective == want), None)
            if plan is not None and any(r.name != "default" for r in plan.choice.values()) and not fallen(plan):
                # (a plan the fight tab does not play is no gear's context: DPS confirm round 5)
                # the best items depend on how cooldowns are played: sim them with the chosen plan
                from paf.cdplan import dump_apl, parse_apl
                from paf.optimize import apply_rules

                apl = parse_apl(dump_apl(profile_text, root / "apl-gear"))
                gear_profile = "\n".join([profile_text.rstrip(), *apply_rules(apl, plan.choice)])
                d.gear_plan = f"with the cooldown plan for {want} damage"
            step(f"Top Gear with your {len(pool.candidates)} items {d.gear_plan}".rstrip())
            gear_fights = [FightProfile("boss fight", fight.to_simc())]
            res = run_topgear(gear_profile, pool, gear_fights, root / "topgear", objective=args.objective,
                              max_combos=args.max_combos, pass2_error=0.3)
            weights = {f.name: f.weight for f in gear_fights}
            ranked = sorted(res.combos, key=lambda c: -c.weighted(weights))
            d.gear = [("; ".join(f"{o.fam}: {o.label()}" for o in c.options.values()), c.scores, c.weighted(weights))
                      for c in ranked[:8]]
            d.gear_fights = [f.name for f in gear_fights]
            d.gear_error = max((err for c in ranked[:8] for err in c.errors.values()), default=0.0)
        # no "What this boss drops" since 2026-11-12 (the owner: "we don't really care"): the Gear tool says what
        # to farm

    from paf.icons import CLASS_ICON, icons_for

    d.class_name = profile.class_name
    d.icons = {**d.icons, **icons_for(d.links)}
    from paf import i18n

    if i18n.language() != "en":  # the game's names and journal in the player's language (applied when shown)
        from paf import names

        names.build(enc.id, diff_name, d.links, i18n.wow_locale())
    from paf.icons import spec_icon

    d.icons["__spec__"] = (spec_icon(f"{spec} {profile.class_name}")  # the spec's own (DPS round 50)
                           or CLASS_ICON.format(cls=profile.class_name.lower()))
    out = reports / f"prep-{report_key(enc.name, diff_name)}.html"
    slow_out = out.with_name(f"{out.stem}-slow.html")
    if slow is not None and d.optimized:  # two kill times, two sheets: the fight tab switches between them
        d.kill_times = [("the median top kill", d.duration, out.name),
                        (slow.cut.short, slow.fight.duration, slow_out.name)]
    out.write_text(render(d), encoding="utf-8")
    if d.kill_times:
        step("A raid like yours")
        _slow_sheet(d, slow, con, enc, diff, diff_name, spec, boss, profile_text, root, cds, tl_all, slow_out)
    else:
        slow_out.unlink(missing_ok=True)
    try:  # the sheet's data, to render it again (design work) without a new prep; local only, never shared
        (root / "prepdata.pickle").write_bytes(sheet_pickle(d))
    except Exception as exc:  # noqa: BLE001 - only a convenience
        print(f"  (the sheet's data was not saved for a later render: {str(exc)[:120]})")
    import json

    from paf.prep_report import suggestions

    top = next((s for s in suggestions(d) if s.gain is not None and s.severity != "info"), None)
    what = re.sub(r"<[^>]+>", "", re.sub(r"<span class='pill[^']*'>.*?</span>", "", top.title)) if top else ""
    summary = {"gain": round(top.gain, 1), "what": what.strip()} if top else {}
    if any(tot is not None for _s, tot, _b in d.lust_spots):  # for the raid lead page: each spot, for this spec
        summary["lust"] = {"spec": d.spec, "picked": d.lust_pick, "noise": d.lust_noise, "kill": d.duration, "spots": {
            sp.label: [None if tot is None else round(tot, 2), None if b is None else round(b, 2)]
            for sp, tot, b in d.lust_spots}}
    out.with_suffix(".json").write_text(json.dumps(summary), encoding="utf-8")  # headline for the app's home
    step("Done")
    clock.save(first)
    if pk is None and not args.refine and not args.queued:  # a queue runs the full pass itself (paf.raidqueue)
        _refine_later(con, enc, diff, out)
    from paf.prep_report import headline

    for line in headline(d):
        print(f"  - {line}")
    print(f"\nPrep sheet: {out}\nRuns: {root}")
    if args.open:
        webbrowser.open(out.as_uri())
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    """Who does what in your raid's pull, next to the top raids (paf.raidreview)."""
    from paf import raidreview, results, settings, simc
    from paf.corpus import db
    from paf.raidneed import guild_report, raid_from_report

    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    con = db.connect()
    boss = main_boss(con, enc.id, diff, enc.name)
    targets, habits = raidreview.references(con, enc.id, diff, boss)
    if not targets:
        print(f"No kill of {enc.name} {diff_name} in the corpus yet: prepare this boss first.")
        return 1
    url = args.raid or _plan_raid(enc, diff_name)
    if not url and settings.get("guild"):
        url = guild_report(client, settings.get("guild"), settings.get("guild_server"), settings.get("guild_region"),
                           enc.id, diff)
    if not url:
        print("Give a log of your raid (--raid <link>) or set your guild in the settings.")
        return 1
    rc = raid_from_report(client, url, enc.id, diff)
    if not rc.same_boss:
        print(f"This log has no pull of {enc.name}.")
        return 1
    r = raidreview.review(rc, targets, habits, boss)
    print(f"{enc.name} {diff_name}: your raid's {rc.fight}, next to the top raids")
    for t in r.targets:
        print(f"  {t.name:<30} your raid {t.raid_share:6.1%}  top raids {t.tops_share:6.1%}"
              + ("" if t.covered else "  <- short"))
    words = {"to_target": "should go on", "to_boss": "can move to the boss what goes on", "ok": "plays like the tops",
             "unknown": "spec not measured"}
    for p in r.players:
        what = f" {p.target} ({p.moved:+.0%} of their damage)" if p.target else ""
        print(f"  {p.name:<16} {p.spec:<26} {words[p.verdict]}{what}")
    root = simc.new_run_dir(label="review")
    results.write(root, "review", raidreview.to_dict(r))
    print(f"Runs: {root}")
    return 0


def cmd_comp(args: argparse.Namespace) -> int:
    """Who hits what in your raid: the targets the top raids cannot skip, and who takes them (paf.comp)."""
    from paf import comp, raidreview, results, settings, simc
    from paf.corpus import db
    from paf.raidneed import guild_report, raid_from_report

    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    con = db.connect()
    boss = main_boss(con, enc.id, diff, enc.name)
    targets, _habits = raidreview.references(con, enc.id, diff, boss)
    if not targets:
        print(f"No kill of {enc.name} {diff_name} in the corpus yet: prepare this boss first.")
        return 1
    url = args.raid or _plan_raid(enc, diff_name)
    if not url and settings.get("guild"):
        url = guild_report(client, settings.get("guild"), settings.get("guild_server"), settings.get("guild_region"),
                           enc.id, diff)
    if not url:
        print("Give a log of your raid (--raid <link>) or set your guild in the settings.")
        return 1
    rc = raid_from_report(client, url, enc.id, diff)
    if not rc.same_boss:
        print(f"This log has no pull of {enc.name}.")
        return 1
    refs = comp.references(con, enc.id, diff, targets)
    rows = comp.assign(rc, refs)
    print(f"{enc.name} {diff_name}, your raid's pull ({rc.fight}): who hits what")
    for a in rows:
        kind = ("second boss" if a.second_boss else
                "whole raid" + (f" + {a.players} assigned" if a.players else "") if a.whole_raid else
                f"{a.players} assigned" if a.players else "a few players")
        print(f"  {a.target} ({kind}; your raid {a.raid_share:.0%}, top raids {a.tops_share:.0%})")
        print("    most damage on it: " + ", ".join(f"{s} {d / 1000:,.0f}k" for s, d, _ in a.ranking[:4]))
        if a.proposed:
            print("    on it: " + ", ".join(f"{n} ({s})" for n, s in a.proposed))
        if a.missed:
            print("    missed it: " + ", ".join(f"{n} {x:.0%} (their spec {h:.0%})" for n, _, x, h in a.missed))
    if not rows:
        print("  Nothing but the boss: no add to assign.")
    root = simc.new_run_dir(label="comp")
    results.write(root, "comp", comp.to_dict(boss, rc.fight, rows))
    print(f"Runs: {root}")
    return 0


def cmd_wipe(args: argparse.Namespace) -> int:
    """Your best pull of a boss not killed yet, in detail: the deaths, the damage off the boss, and when it would have
    died without them (paf.wipe)."""
    import statistics as st

    from paf import comp, raidreview, results, settings, simc, wipe
    from paf.corpus import db
    from paf.raidneed import guild_report, report_code

    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    con = db.connect()
    boss = main_boss(con, enc.id, diff, enc.name)
    targets, _habits = raidreview.references(con, enc.id, diff, boss)
    main = next((t for t in targets if t.main), None)
    durations = sorted(r[0] for r in con.execute(
        "SELECT duration_s FROM fight WHERE encounter_id=? AND difficulty=? AND status='done'", (enc.id, diff)))
    if not main or not durations:
        print(f"No kill of {enc.name} {diff_name} in the corpus yet: prepare this boss first.")
        return 1
    url = args.raid or _plan_raid(enc, diff_name)
    if not url and settings.get("guild"):
        url = guild_report(client, settings.get("guild"), settings.get("guild_server"), settings.get("guild_region"),
                           enc.id, diff)
    if not url:
        print("Give a log of your raid (--raid <link>) or set your guild in the settings.")
        return 1
    code = report_code(url)
    fight = wipe.best_wipe(client, code, enc.id, diff)
    if not fight:
        print(f"No wipe on {enc.name} {diff_name} in this log.")
        return 1
    print(f"Reading your best pull of {enc.name} {diff_name}, 15 s at a time...", flush=True)
    p = wipe.analyze(client, code, fight, boss, main.tops_share, comp.boss_dps(con, enc.id, diff, {boss}))
    wipe.add_talents(client, code, p, enc.id, diff)

    def mmss(t: float) -> str:
        return "never" if t == float("inf") else f"{int(t // 60)}:{int(t % 60):02d}"
    print(f"Best pull: {mmss(p.duration)}, boss at {p.boss_left:.1%}. Top kills: {mmss(st.median(durations))} "
          f"(longest {mmss(durations[-1])}).")
    print(f"Kill estimated at {mmss(p.kill_time())} as played, {mmss(p.kill_time('no_deaths'))} without the deaths, "
          f"{mmss(p.kill_time('no_deaths_share'))} with the top kills' boss share too, "
          f"{mmss(p.kill_time('like_tops'))} playing like the top players of each spec.")
    print(f"Boss damage share {p.raid_share:.0%} (top kills {p.tops_share:.0%}). Boss damage lost per player:")
    for c in p.culprits:
        h = p.health or 1
        ref = f"{c.tops_dps / 1000:,.0f}k" if c.tops_dps else "?"
        extra = (f"; padding talents: {', '.join(c.pad_talents)}" if c.pad_talents else "") + (
            f"; boss talents missing: {', '.join(c.boss_talents)}" if c.boss_talents else "")
        print(f"  {c.spec:24} {c.lost / h:5.1%} (dead {c.lost_dead / h:.1%}, alive {c.alive_dps / 1000:,.0f}k vs "
              f"{ref}){extra}")
    root = simc.new_run_dir(label="wipe")
    results.write(root, "wipe", wipe.to_dict(p, enc.name, durations[-1], st.median(durations)))
    print(f"Runs: {root}")
    return 0


def _active_character() -> tuple[str, str, str]:
    """(name, server, region) of the active character, from its /simc export."""
    import re

    from paf.config import data_dir

    path = data_dir() / "profiles" / "current.simc"
    text = path.read_text(encoding="utf-8-sig") if path.is_file() else ""

    def field(key: str) -> str:
        m = re.search(rf'^{key}="?([^"\n]+)"?\s*$', text, re.M)
        return m.group(1).strip() if m else ""
    m = re.search(r'^(?:deathknight|demonhunter|druid|evoker|hunter|mage|monk|paladin|priest|rogue|shaman|warlock|'
                  r'warrior)="?([^"\n]+)"?', text, re.M)
    return (m.group(1).strip() if m else ""), field("server"), field("region")


def cmd_night(args: argparse.Namespace) -> int:
    """Your raid night, pull by pull: deaths, healthstones, health and damage potions (paf.tracker)."""
    from paf import results, settings, simc, tracker
    from paf.raidneed import GUILD_REPORTS_QUERY, report_code, server_slug
    from paf.wcl import WCLClient

    client = WCLClient()
    code = report_code(args.raid) if args.raid else None
    name, server, region = _active_character()
    if not code and name and server:  # your character's latest log: tonight's, live too
        code = tracker.character_report(client, name, server, region)
        if code:
            print(f"The latest log of {name}.")
    if not code and settings.get("guild"):
        data = client.query(GUILD_REPORTS_QUERY, {"name": settings.get("guild"),
                                                  "server": server_slug(settings.get("guild_server")),
                                                  "region": settings.get("guild_region").upper()}, cache_ttl=300)
        reports = (data["reportData"]["reports"] or {}).get("data") or []
        code = reports[0]["code"] if reports else None
    if not code:
        print("Give a log of your raid (--raid <link>), load your character, or set your guild in the settings.")
        return 1
    root = simc.new_run_dir(label="night")
    seen, quiet_since = -1, time.time()
    while True:
        print("Reading the pulls of the log...", flush=True)
        rows, icons = tracker.night(client, code, live=args.live)
        if len(rows) != seen:
            seen, quiet_since = len(rows), time.time()
            if rows:
                results.write(root, "night", tracker.to_dict(code, rows, icons))
                print(f"Runs: {root}", flush=True)  # the page shows the night so far
                print(f"{len(rows)} pulls so far.", flush=True)
        if not args.live:
            break
        if time.time() - quiet_since > 30 * 60:
            print("No new pull for 30 minutes: the night is over.")
            break
        time.sleep(90)
    if not rows:
        print("No boss pull in this log.")
        return 1
    s = tracker.summary(rows)
    print(f"{len(rows)} pulls. Per player: deaths (without a healthstone or health potion first), healthstones, "
          f"health potions, pulls with a damage potion")
    for pname, v in sorted(s.items(), key=lambda x: (-x[1]["bare"], -x[1]["deaths"])):
        print(f"  {pname:<16} {icons.get(pname, ''):<24} deaths {v['deaths']:2} ({v['bare']} bare)  "
              f"healthstones {v['healthstone']:2}  health potions {v['health']:2}  "
              f"damage potion {v['pulls_damage_potion']}/{len(rows)}")
    print(f"Runs: {root}")
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    """Two pulls of a boss side by side, for the raid and for one player (paf.pulldiff)."""
    from paf import characters, pulldiff, results, settings, simc, tracker
    from paf.corpus import db
    from paf.raidneed import guild_report, report_code

    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    con = db.connect()
    boss = main_boss(con, enc.id, diff, enc.name)
    url = args.raid or _plan_raid(enc, diff_name)
    if not url and settings.get("guild"):
        url = guild_report(client, settings.get("guild"), settings.get("guild_server"), settings.get("guild_region"),
                           enc.id, diff)
    if not url:
        print("Give a log of your raid (--raid <link>) or set your guild in the settings.")
        return 1
    code = report_code(url)
    fights, actors = pulldiff.pulls(client, code, enc.id, diff)
    rows = {r.fight: r for r in tracker.night(client, code, enc.id)[0]}
    who = args.player or next((c.name for c in characters.all_characters() if c.current), "")
    actor = next((a for n, a in actors.items() if n.lower() == who.lower()), None) if who else None
    if who and not actor:
        print(f"{who} is not in this log: the raid only.")
    if args.pulls:
        ids = [int(x) for x in args.pulls.replace(" ", "").split(",")]
        by_id = {f["id"]: f for f in fights}
        pair = (by_id.get(ids[0]), by_id.get(ids[-1])) if len(ids) == 2 else None
        if not pair or None in pair:
            print(f"Pulls of {enc.name} {diff_name} in this log: {', '.join(str(f['id']) for f in fights)}")
            return 1
    else:
        pair = (pulldiff.player_pair(client, code, fights, actor["name"], rows) if actor else None) or \
            pulldiff.default_pair(fights)
    if not pair:
        print(f"Fewer than two pulls of {enc.name} {diff_name} to compare in this log.")
        return 1
    print("Reading both pulls, 15 s at a time...", flush=True)
    others = list(actors.values())
    a, b = (pulldiff.side(client, code, f, boss, rows.get(f["id"]), actor, others) for f in pair)
    d = pulldiff.to_dict(boss, a, b)
    print(f"{enc.name} {diff_name}: A = {a.label} (pull {a.fight}), B = {b.label} (pull {b.fight})")
    for h in d["highlights"]:
        print(f"  {'+' if h['kind'] == 'good' else '-'} {h['text']}")
    root = simc.new_run_dir(label="diff")
    results.write(root, "diff", d)
    print(f"Runs: {root}")
    return 0


def _rotation_tops(client, enc, diff: int, cls: str, spec: str, code: str, fights: list[dict], actor: dict,
                   details: dict | None, most: int = 0):
    """Your pulls and the references of your spec (paf.topplay): (your plays, references, the spells of the rotation,
    why there is no comparison)."""
    from paf import apl, topplay
    from paf.gamedata import talent_entry_names
    from paf.wcl import quota_left

    left, minutes = quota_left(client)
    if left < 500:
        return [], None, set(), (f"Warcraft Logs quota nearly used up for this hour: back in {minutes:.0f} min, run it "
                                 f"again then.")
    tree = ((details or {}).get("combatantInfo") or {}).get("talentTree") or []
    entries = [int(t["id"]) for t in tree if t.get("id")]
    names, role = talent_entry_names(), topplay.role_of(cls, spec)
    print(f"Reading your {len(fights)} pulls...", flush=True)
    mine = topplay.pulls_of(client, code, fights, enc.id, actor["id"], role,
                            sorted({names.get(x, "") for x in entries} - {""}))
    refs = topplay.references(client, enc, diff, cls, spec, topplay.hero_of(entries), skip=actor["name"],
                              most=most or topplay.REFS,
                              healers=max((p.healers for p in mine), default=0) if role == "healer" else 0)
    rotation = topplay.pressed_by_most(refs.plays) if role == "healer" else apl.spells(apl.default_apl(cls, spec))
    if not refs.enough():
        near = f" ({refs.close} near the best on this boss)" if refs.close else ""
        return mine, None, rotation, f"Too few top players with your hero talents to compare with{near}."
    return mine, refs, rotation or topplay.pressed_by_most(refs.plays), ""


def _placement_fight(enc, diff_name: str, diff: int, refs):
    """(a one-target fight as long as the references' kills with the boss's known damage amps and Bloodlust where its
    phases put them, phase id -> its start, ""), from the boss's prep; (None, {}, why) without one. The phases come
    from every corpus with this boss: it is the same for every spec."""
    import sqlite3
    import statistics as st

    from paf.config import data_dir
    from paf.corpus.analyze import kills_filter
    from paf.corpus.template import template_path
    from paf.fight import Fight

    path = template_path(enc.name, diff_name)
    if not path.is_file():
        return None, {}, "prepare"
    prepared = Fight.load(path)
    there: dict[int, list[float]] = {}
    where, params = kills_filter(enc.id, diff)
    for file in sorted(data_dir().glob("corpus-*.sqlite")):
        con = sqlite3.connect(f"file:{file}?mode=ro", uri=True)
        try:
            for pid, t in con.execute(f"SELECT p.phase_id, p.t_start FROM phase p JOIN fight f "
                                      f"USING(report, fight_id) WHERE {where}", params):
                there.setdefault(pid, []).append(t)
        except sqlite3.OperationalError:  # a corpus from an older version, without the table
            continue
        finally:
            con.close()
    starts = {pid: st.median(ph[2] for p in refs for ph in p.phases if ph[0] == pid)
              for pid in {ph[0] for p in refs for ph in p.phases}}
    old = {pid: st.median(v) for pid, v in there.items() if pid in starts}

    def moved(t: float) -> float | None:
        before = [pid for pid, s in old.items() if s <= t + 10]
        return max(0.0, t - old[pid := max(before, key=old.get)] + starts[pid]) if before else None
    amps = [replace(v, start=at) for v in prepared.vulnerable if (at := moved(v.start)) is not None]
    if not amps:
        return None, {}, "unconfirmed" if prepared.candidate_vulnerable else ""
    lust = moved(prepared.lust_time) if prepared.lust_time is not None else None
    return Fight(enc.name, st.median(p.duration for p in refs), lust_time=lust, vulnerable=amps), starts, ""


def _rotation_live(args, client, enc, diff: int, code: str, who: str) -> int:
    """The points of the last pulls, after each one, while the raid uploads its log. No sim."""
    from paf import pulldiff, results, rotation, simc, topplay
    from paf.gamedata import spell_cooldowns

    root = simc.new_run_dir(label="rotation")
    seen: list[int] = []
    mine, refs, spells, why, quiet = [], None, set(), "", time.time()
    cls = spec = ""
    while time.time() - quiet < 30 * 60:
        fights, actors = pulldiff.pulls(client, code, enc.id, diff, ttl=45)
        actor = next((a for n, a in actors.items() if n.lower() == who.lower()), None)
        new = [f for f in fights if actor and actor["id"] in (f.get("friendlyPlayers") or []) and f["id"] not in seen
               and f["endTime"] - f["startTime"] >= 60_000]
        if new:
            quiet = time.time()
            seen += [f["id"] for f in new]
            details = rotation.player_details(client, code, new[-1], actor["id"])
            if refs is None and not why:
                cls, spec = rotation.spec_of(details)
                mine, refs, spells, why = _rotation_tops(client, enc, diff, cls, spec, code, new, actor, details)
                if not mine:  # no quota yet: tried again with the next pull
                    why = ""
            else:
                mine += topplay.pulls_of(client, code, new, enc.id, actor["id"], topplay.role_of(cls, spec),
                                         mine[-1].talents if mine else [])
            if mine:
                results.write(root, "rotation", dict(
                    player=actor["name"], spec=f"{spec} {cls}", boss=enc.name, live=True,
                    pull=f"pull {len(fights)}", duration=mine[-1].duration,
                    tops=topplay.live(mine, refs, spells, spell_cooldowns()) if refs else {"why": why}))
                print(f"Runs: {root}", flush=True)
                print(f"{len(seen)} pulls read.", flush=True)
        time.sleep(90)
    print("No new pull for 30 minutes: the night is over.")
    return 0


def cmd_rotation(args: argparse.Namespace) -> int:
    """A player's rotation over a night, next to the best players of their spec and to SimulationCraft's list."""
    import tempfile
    from pathlib import Path

    from paf import characters, pulldiff, results, rotation, settings, simc, topplay, tracker
    from paf.gamedata import spell_cooldowns, spell_durations
    from paf.icons import icons_for
    from paf.raidneed import guild_report, report_code

    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    url = args.raid or _plan_raid(enc, diff_name)
    who = args.player or next((c.name for c in characters.all_characters() if c.current), "")
    if args.live and not args.raid:  # tonight's log, not the one the plan was made with
        name, server, region = _active_character()
        latest = tracker.character_report(client, name, server, region) if name and server else None
        url = f"https://www.warcraftlogs.com/reports/{latest}" if latest else url
    if not url and settings.get("guild"):
        url = guild_report(client, settings.get("guild"), settings.get("guild_server"), settings.get("guild_region"),
                           enc.id, diff)
    if not url:
        print("Give a log of your raid (--raid <link>) or set your guild in the settings.")
        return 1
    code = report_code(url)
    if args.live:
        return _rotation_live(args, client, enc, diff, code, who)
    fights, actors = pulldiff.pulls(client, code, enc.id, diff)
    actor = next((a for n, a in actors.items() if n.lower() == who.lower()), None) if who else None
    if not actor:
        print(f"{who or 'Nobody'} is not in this log: give the player with --player.")
        return 1
    if args.pull:
        fight = next((f for f in fights if f["id"] == args.pull), None)
    else:  # their best pull without a death, else the kill / the best wipe
        rows = {r.fight: r for r in tracker.night(client, code, enc.id)[0]}
        pair = pulldiff.player_pair(client, code, fights, actor["name"], rows) or pulldiff.default_pair(fights)
        fight = pair[1] if pair else (fights[0] if fights else None)
    if not fight:
        print(f"No pull of {enc.name} {diff_name} in this log.")
        return 1
    details = rotation.player_details(client, code, fight, actor["id"])
    cls, spec = rotation.spec_of(details)
    print(f"Reading {actor['name']}'s pull {fight['id']} ({spec} {cls})...", flush=True)
    root = simc.new_run_dir(label="rotation")
    night = [fight] if args.pull or args.best_pull else [
        f for f in fights if f["endTime"] - f["startTime"] >= topplay.LONG * 1000
        and actor["id"] in (f.get("friendlyPlayers") or [])] or [fight]
    mine, refs, spells, why = _rotation_tops(client, enc, diff, cls, spec, code, night, actor, details,
                                             topplay.FEW_REFS if args.best_pull else 0)
    cooldowns, role = spell_cooldowns(), topplay.role_of(cls, spec)
    points, alike = topplay.compare(mine, refs.plays, spells, cooldowns, role) if refs and mine else ([], [])
    best = next((p for p in mine if p.pull == fight["id"]), None)
    log = rotation.fetch(client, code, fight, actor["id"], actor["name"], best.duration if best else None)
    r = rotation.review(log, actor["name"], f"{spec} {cls}", f"pull {fight['id']}", cooldowns, spell_durations(),
                        spells)
    profile = rotation.profile_from_pull(client, code, fight, actor) if role != "healer" else None
    dropped: list[str] = []
    if profile and spells:
        try:
            profile, dropped = rotation.known_items(profile, root)
            print("Simulating the same character with the default rotation on 1, 3 and 5 targets...", flush=True)
            windows = rotation.targets_per_window(client, code, fight, actor["id"])
            sims = {k: rotation.sim_casts(profile, n, Path(tempfile.mkdtemp(prefix="paf-rot-")))
                    for k, n in rotation.SIM_TARGETS.items()}
            r.contexts = rotation.contexts(log, windows, sims, spells)
            if refs:
                rotation.with_tops(r.contexts, {c.key: topplay.shares(refs.plays, c.key, spells) for c in r.contexts})
        except simc.SimcError as ex:  # the comparison with the top players needs no sim: it stays
            print(f"  the sims: skipped ({str(ex)[:120]})")
            profile = None
    elif role != "healer":
        print("  no SimulationCraft comparison: the log lacks this player's gear or talents, or simc has no list")
    placed, ids = "", {n: i for p in (refs.plays if refs else []) for n, i in p.ids.items()}
    if refs and best:
        r.buffs = rotation.buff_rows(best.buffs, topplay.buffs(refs.plays))
        r.waste = []  # a resource at its cap is one of the points, against theirs: energy fills by itself
    if profile and points:
        print("Simulating the top players' way against yours...", flush=True)
        fight_model, starts, placed = _placement_fight(enc, diff_name, diff, refs.plays)
        try:
            rotation.habit_values(profile, points, root, fight_model, starts,
                                  {n: cooldowns[i][0] for n, i in ids.items() if i in cooldowns})
        except simc.SimcError as ex:  # unpriced, the points stay
            print(f"  not priced ({str(ex)[:120]})")
    values, missed = {}, [c.name for c in r.cooldowns if c.possible > c.casts]
    if refs and best:  # held as the top players hold it: nothing missed
        missed = [n for n in missed if topplay.expected(n, refs.plays, best)
                  > next(c.casts for c in r.cooldowns if c.name == n) + 0.5]
    if profile and missed:
        print("Pricing the cooldowns not pressed (SimulationCraft, the same character)...", flush=True)
        try:
            values = rotation.cooldown_values(profile, missed, log.duration, root)
        except Exception as ex:  # noqa: BLE001 - unpriced, the points stay
            print(f"  cooldown values: skipped ({str(ex)[:100]})")
    by_id = {f["id"]: f for f in fights}

    def link(pull: int | None, at: float | None) -> str:
        return rotation.log_link(code, by_id[pull], actor["id"], at) if pull in by_id else ""
    tops = {"why": why}
    if refs and mine:
        points = topplay.in_order(points)
        tops = {"who": refs.label(), "pulls": len(mine), "alike": alike, "dropped": dropped,
                "points": [topplay.say(p, link) for p in points[:topplay.SHOWN]],
                "dots": topplay.dots(mine, refs.plays),
                "price": "" if not any(p.kind == "place" and p.gain is None for p in points) else placed}
        art = icons_for({p["name"]: f"spell={i}" for p in tops["points"]
                         if (i := ids.get(p["name"].split(", ")[0]))})
        for p in tops["points"]:
            p["icon"] = art.get(p["name"], "")
        at = _report_start(client, code)
        who_key = (actor["name"], cls, spec, enc.id, diff)
        if at and len(mine) == len(night) and not args.pull and not args.best_pull:
            last = topplay.last_night(*who_key, before=at)
            if last:
                old = topplay.compare(last[1], refs.plays, spells, cooldowns, role)[0]
                tops["before"], tops["progress"] = last[0], topplay.progress(old[:topplay.SHOWN], last[1], mine)
            topplay.keep_night(*who_key, code, at, mine)
    held = {c.name for c in r.cooldowns if c.possible > c.casts} - set(missed) if refs and best else set()
    found = [f for f in rotation.findings(r, log, None, {}, values) if not (f.kind == "cooldown" and f.name in held)
             and not (refs and f.text.split(":")[0] in held)]
    for p in tops.get("points", []):
        gain = "" if p["gain"] is None else f"{p['gain']:+.1f}% in the sim: "
        print(f"  {gain}{p['text']} (top players: {p['tops']})")
    findings = [dict(vars(f), link=rotation.log_link(code, fight, actor["id"], f.at)) for f in found]
    firm = [dict(cost=p["gain"] if p["firm"] else None, noise=p["noise"], text=p["text"],
                 tops=f"the best players: {p['tops']}", at=p["at"],
                 link=p["link"], kind=p["kind"], name=p["name"], weight=1.0, approx=False)
            for p in tops.get("points", []) if p["firm"] or not p["tested"]]
    results.write(root, "rotation", dict(rotation.to_dict(r), boss=enc.name, kill=bool(fight["kill"]), tops=tops,
                                         held=sorted(held), findings=firm + findings))
    print(f"Runs: {root}")
    return 0


def _report_start(client, code: str) -> float:
    """When a log starts (seconds since 1970), 0 when Warcraft Logs does not say."""
    rep = client.query("query($c:String!){ reportData { report(code:$c) { startTime } } }", {"c": code},
                       cache_ttl=86400)["reportData"]["report"] or {}
    return (rep.get("startTime") or 0) / 1000


def cmd_raid(args: argparse.Namespace) -> int:
    from paf import settings
    from paf.corpus import db
    from paf.profile import parse_simc_export

    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    con = db.connect()
    if not con.execute("SELECT COUNT(*) FROM fight WHERE encounter_id=? AND difficulty=? AND status='done'",
                       (enc.id, diff)).fetchone()[0]:
        print(f"No kill of {enc.name} {diff_name} in the corpus yet: run `paf corpus \"{enc.name}\"` first.")
        return 1
    url = args.raid or _plan_raid(enc, diff_name)
    if not url:
        if not settings.get("guild"):
            print("Give a log of your raid (--raid <link>) or set your guild once: `paf config guild \"<name>\"`, "
                  "`paf config guild_server <server>`, `paf config guild_region eu`.")
            return 1
        from paf.raidneed import guild_report

        url = guild_report(client, settings.get("guild"), settings.get("guild_server"), settings.get("guild_region"),
                           enc.id, diff)
    try:
        profile = parse_simc_export(_load_profile(args.profile)[0])
    except SystemExit:
        from paf.profile import Profile

        profile = Profile()
    r = _raid_verdict(client, con, enc, diff, url, profile, settings.get("spec"), fill=args.fill)
    print(f"{enc.name} ({diff_name}), your raid from log {r.report} ({r.fight}, {r.players} players)")
    print(f"you: {r.you[0]}, {r.you[1] / 1000:,.0f}k DPS" + ("" if r.you_found else " (not in that log: raid median)"))
    if not r.verdicts:
        print("No add takes a real share of the damage on this boss: play for the boss.")
        return 0
    print("\nYour raid's damage on the adds, as a share of the top raids' (median = 100%):")
    print(f"{'Adds':24} {'without you':>12} {'with you':>9} {'top raids, weakest quarter':>27}")
    for v in r.verdicts:
        print(f"{v.add.name:24} {v.without_you:11.0%} {v.with_you:9.0%} {v.low:27.0%}")
        print(f"  -> {v.verdict}: {v.reason}")
    for kind, players in r.archetypes.items():
        if players:
            print(f"\n{kind} on this boss ({len(players)}): " + ", ".join(players))
    if r.estimated:
        print(f"\n(estimated from their rankings, too rare in the corpus: {', '.join(r.estimated)})")
    if r.your_profile:
        p = r.your_profile
        print(f"\nYour spec's top 100: {p.dps / 1000:,.0f}k total DPS, {p.boss_dps / 1000:,.0f}k boss DPS "
              f"({p.boss_share:.0%} on the boss), {p.same_players} players in both")
        if p.pad_talents or p.boss_talents:
            print(f"  pad build takes: {', '.join(p.pad_talents) or '-'}; boss build takes: "
                  f"{', '.join(p.boss_talents) or '-'}")
        else:
            print("  same talents in both: no separate pad build")
    print(f"\n=> {'Stay on the boss' if r.objective == 'boss' else 'Pad the adds'}: "
          f"`paf prep \"{enc.name}\"` will use the cooldown plan and gear for "
          f"{'boss' if r.objective == 'boss' else 'total'} damage.")
    return 0


@dataclass
class _Slow:
    """A raid like yours (paf.killtime): its fight, rebuilt from the slower kills, and what it is rebuilt from."""
    cut: object  # paf.killtime.SlowCut
    fight: object  # paf.fight.Fight
    report: object  # paf.corpus.analyze.Report of those kills
    spots: list

    @property
    def label(self) -> str:
        return f"a slower {_mmss(self.fight.duration)} kill"


def _slow_fight(con, enc, diff: int, diff_name: str, spec: str, boss: str, fight, d, spots) -> _Slow | None:
    """The fight of a raid that kills slower (issue #26), with the main fight's calibration and Bloodlust spot, or
    None when the top kills are all about as long."""
    from paf import killtime, lastraid
    from paf.corpus.analyze import analyze, slower_kills
    from paf.corpus.lust import lust_spots
    from paf.corpus.template import build_template, template_path
    from paf.notes import with_notes

    cut = killtime.slow_cut(killtime.corpus_durations(con, enc.id, diff), lastraid.kill_time(enc.id, diff_name))
    if cut is None:
        return None
    with slower_kills(cut.min_duration):
        raw, _info = build_template(con, enc.id, diff, boss, spec, diff_name, title=enc.name)
        rep = analyze(con, enc.id, diff, boss, spec)
        slow_spots = lust_spots(con, enc.id, diff, [(n, m) for n, _, m, _ in rep.phases], raw.duration)
    f = with_notes(raw, template_path(enc.name, diff_name))
    f.add_scale, f.movement_scale = fight.add_scale, fight.movement_scale
    played = d.lust_pick or (spots[0].label if spots else "")  # the same spot as the main sheet, placed on it
    f.lust_time = next((s.t for s in slow_spots if s.label == played), f.lust_time)
    print(f"  a raid like yours: kills around {_mmss(f.duration)}, {cut.why} ({cut.kills} kills)")
    return _Slow(cut, f, rep, slow_spots)


def _slow_sheet(d, slow: _Slow, con, enc, diff: int, diff_name: str, spec: str, boss: str, profile_text: str,
                root, cds, tl_all, out) -> None:
    """The sheet for a raid like yours: the same plans and notes, on the fight of the slower kills (its phases,
    waves, boss casts, Bloodlust and the plans' presses replayed on it)."""
    import pickle

    from paf import defensives, movement
    from paf.corpus.analyze import slower_kills
    from paf.corpus.timeline import build_timeline, immune_phases, looped_phases
    from paf.fight import merged_movement
    from paf.optimize import dump_apl, mrt_note, nsrt_note, parse_apl, play_by_play
    from paf.prep_report import render, sheet_pickle

    f = slow.fight
    d2 = pickle.loads(sheet_pickle(d))
    d2.fight, d2.duration, d2.lust, d2.kill_now = f, f.duration, f.lust_time, 1
    d2.kills = slow.cut.kills
    d2.phases = [(n, m) for n, _, m, _ in slow.report.phases]
    d2.waves = [(w.time, w.count, w.lifetime, w.name) for w in f.add_waves]  # the logs' count (above)
    d2.lust_spots = [(sp, None, None) for sp in slow.spots]
    with slower_kills(slow.cut.min_duration):
        tl = build_timeline(con, enc.id, diff, boss, diff_name, spec)
        d2.defensives = defensives.analyze(con, enc.id, diff, spec)
    shown = {n for n, _ts in d.boss_casts}  # the casts the main sheet shows (the journal's), on the slower kills
    d2.boss_casts = [(n, ts) for n, ts in tl.boss_casts if n in shown]
    d2.game_phases, d2.phases = d2.phases, looped_phases(d2.phases, tl.boss_casts, d2.duration)
    d2.phases = immune_phases(d2.phases, [(w.start, w.duration) for w in f.invulnerable])
    d2.mech_times = {}  # the mechanics' times come from all the kills: not placed on a slower one
    moves = [w for w in merged_movement(f.movement) if not w.distance]
    d2.movement = movement.Movement(movement.mobility(tl_all, moves), d.movement.cost_10s if d.movement else None,
                                    f.movement_scale, d.moving_share)
    apl = parse_apl(dump_apl(profile_text, root / "slow" / "apl"))
    for p, p2 in zip(d.optimized, d2.optimized, strict=True):  # the plans' own rules, played on this fight
        p2.timeline = play_by_play(profile_text, apl, p, f, root / "slow", cds)
    d2.mrt = {p.objective: mrt_note(enc.name, p, f, d.cd_names) for p in d2.optimized}
    spell_ids = {n.lower(): int(r.split("=", 1)[1]) for n, r in d.links.items()
                 if r.startswith("spell=") and r.split("=", 1)[1].isdigit()}
    tag = re.search(r";tag:([^;]+);", next(iter(d.nsrt.values()), "")) if d.nsrt else None
    player = tag[1] if tag else "everyone"
    d2.nsrt = {p.objective: nsrt_note(enc.id, p, f, d2.game_phases or d2.phases, player, spell_ids, d.cd_names)
               for p in d2.optimized}
    if d2.defensives and d2.defensives.moments:
        d2.mrt = {o: n + "\n" + "\n".join(defensives.mrt_lines(d2.defensives)) for o, n in d2.mrt.items()}
        extra = defensives.nsrt_lines(d2.defensives, enc.id, d2.game_phases or d2.phases, player)
        d2.nsrt = {o: n + ("\n" + "\n".join(extra) if extra else "") for o, n in d2.nsrt.items()}
    out.write_text(render(d2), encoding="utf-8")
    print(f"  {out}")


def _boss_guide(d, con, enc, diff: int, diff_name: str, spec: str, tl, fight, pk=None) -> list:
    """The boss in 60 seconds (Encounter Journal) with the logs' timings and assignment stats. pk: a prep pack
    (its mechanics and actions instead of the corpus). Returns the mechanics (for a new pack)."""
    from paf import bossguide
    from paf.icons import icons_for

    sections = bossguide.load(enc.id, diff_name)
    if pk is not None:
        mechs = pk.mechanics
    else:
        try:
            from paf.assigns import load_mechanics

            mechs = load_mechanics(con, enc.id, diff, spec)
        except Exception:  # noqa: BLE001 - the guide works without the assignment stats
            mechs = []
    # the boss's spells and when (the simple view's vertical timeline): the Encounter Journal's, else the rare ones
    journal = set(bossguide.spell_refs(sections)) if sections else set()
    d.boss_casts = [(n, ts) for n, ts in (tl.boss_casts if tl is not None else [])
                    if (n in journal if journal else len(ts) <= 12)]
    from paf.corpus.timeline import immune_phases, looped_phases

    if tl is not None:  # a stage that loops back is shown as windows; NSRT counts the game's own stages
        d.game_phases, d.phases = d.phases, looped_phases(d.phases, tl.boss_casts, d.duration)
    d.game_phases = d.game_phases or list(d.phases)  # NSRT counts the game's stages, not these windows
    d.phases = immune_phases(d.phases, [(w.start, w.duration) for w in fight.invulnerable])
    if not sections:
        return mechs
    burst = {v.name.split(" (")[0]: v.multiplier for v in fight.vulnerable}
    gicons = icons_for(bossguide.spell_refs(sections))
    d.icons.update(gicons)
    d.guide_summary = bossguide.summary_html(sections, "damage", "#boss")
    d.role_bullets = bossguide.role_bullets(sections, "damage")
    d.ability_roles = bossguide.ability_roles(sections)
    if pk is not None:
        from dataclasses import replace as _with

        # a pack's words as the prep writes them now (round 37: a week-old pack kept "Tick it on the boss page")
        d.actions = [_with(a, text=a.text.replace(" Tick it on the boss page if it is yours.",
                                                  " If it is yours, tick it in the app (the boss's prep page)."))
                     for a in pk.actions]
    else:
        _corpus_actions(d, con, enc, diff, spec, sections, mechs)
    d.guide_abilities = bossguide.abilities_html(sections, timings=dict(tl.boss_casts), mechanics=mechs,
                                                 burst=burst, icon_map=gicons, role="damage", difficulty=diff_name,
                                                 phases=[(n, t) for n, t, _ in tl.phases])
    return mechs


def _corpus_actions(d, con, enc, diff: int, spec: str, sections, mechs) -> None:
    """What the top players do on this boss (kill, kick, soak...), from the corpus."""
    try:
        from paf import raidneed, settings
        from paf.actions import actions

        label = f"{spec} {settings.get('class')}"
        focus = {t.name: t.focus[label] for t in raidneed.add_types(con, enc.id, diff) if label in t.focus}
        skip = {r[0] for r in con.execute("SELECT name FROM npc WHERE is_boss=1")}
        from paf.actions import contact_debuffs
        from paf.mechanics import walk

        def own(section) -> list[str]:  # the unit's own abilities, not those of the units it contains
            out = []
            for c in section.children:
                if c.kind == "ability":
                    out.append(c.title)
                    out += own(c)
            return out

        units = {s.title: own(s) for _, s in walk(sections) if s.kind == "creature"}
        contact = contact_debuffs(con, enc.id, diff, units)
        d.actions = actions(con, enc.id, diff, spec, mechs, focus, skip, contact)
    except Exception as ex:  # noqa: BLE001 - the guide works without them
        print(f"  actions from the logs skipped: {ex}")


def cmd_raidplan(args: argparse.Namespace) -> int:
    """The raid's comp: which spec each player brings and who pads, for the most boss damage with the adds
    covered like in the top raids (paf.raidplan)."""
    from paf import raidneed, raidplan, settings
    from paf.config import data_dir
    from paf.corpus import db
    from paf.corpus.template import _slug

    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    con = db.connect()
    if not con.execute("SELECT COUNT(*) FROM fight WHERE encounter_id=? AND difficulty=? AND status='done'",
                       (enc.id, diff)).fetchone()[0]:
        print(f"No kill of {enc.name} {diff_name} in the corpus yet: run `paf corpus \"{enc.name}\"` first.")
        return 1
    url = args.raid or _plan_raid(enc, diff_name)
    if not url and settings.get("guild"):
        url = raidneed.guild_report(client, settings.get("guild"), settings.get("guild_server"),
                                    settings.get("guild_region"), enc.id, diff)
    if not url:
        print("Give a log of your raid (--raid <link>) or set your guild (`paf config guild ...`).")
        return 1
    rc = raidneed.raid_from_report(client, url, enc.id, diff)
    # everyone on the spec they play: the plan never asks a player to change spec
    members = [raidplan.Member(name, spec, dps, [spec]) for name, spec, dps in rc.players]
    print(f"{len(members)} players from log {rc.report} ({rc.fight}); reading the top 100 of "
          f"{len({s for m in members for s in m.options})} specs...", flush=True)
    profiles = raidneed.spec_profiles(client, enc.id, diff, [s for m in members for s in m.options])
    shares = raidplan.add_shares(con, enc.id, diff)
    _median, low = raidplan.required_adds(con, enc.id, diff)
    p = raidplan.plan(members, profiles, shares, low)
    print(f"\nBoss damage {p.boss / 1000:,.0f}k/s vs {p.current_boss / 1000:,.0f}k/s for the comp of the log "
          f"({(p.boss / p.current_boss - 1) * 100 if p.current_boss else 0:+.1f}%); adds {p.adds / 1000:,.0f}k/s "
          f"for {low / 1000:,.0f}k/s needed ({'covered' if p.covered else 'NOT covered'})")
    for c in sorted(p.choices, key=lambda c: (c.member.role != "damage", not c.pad, -c.boss)):
        role = c.member.role if c.member.role != "damage" else ("PAD" if c.pad else "boss")
        swap = f"  (swap from {c.member.current})" if c.spec != c.member.current else ""
        print(f"  {c.member.name:18} {c.spec:26} {role:6} boss {c.boss / 1000:6,.0f}k  "
              f"adds {c.adds / 1000:5,.0f}k{swap}")
    for n in p.notes:
        print("  " + n)
    bosses = {r[0] for r in con.execute("SELECT name FROM npc WHERE is_boss=1")}
    played = raidplan.what_happened(rc, bosses, shares)
    if played:
        print("\nIn this pull (boss / adds DPS, share on adds vs the top players of the spec):")
        for x in played:
            tops = f"tops {x.tops_share:.0%}" if x.tops_share is not None else ""
            print(f"  {x.name:18} {x.spec:26} boss {x.boss / 1000:6,.0f}k  adds {x.adds / 1000:5,.0f}k  "
                  f"{x.share:4.0%} {tops:9} {x.verdict}")
    out = data_dir() / "reports" / f"raidplan-{_slug(enc.name)}-{diff_name}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(raidplan.render(p, enc.name, diff_name, rc.report, rc.fight, played), encoding="utf-8")
    print(f"\nRaid plan: {out}")
    return 0


def _plan_raid(enc, diff_name: str) -> str:
    """The `raid <log link>` line of the boss plan, if any."""
    from paf.corpus.template import template_path
    from paf.plan import parse_plan

    p = template_path(enc.name, diff_name).with_suffix(".plan.txt")
    try:
        return parse_plan(p.read_text(encoding="utf-8-sig")).raid if p.is_file() else ""
    except ValueError:
        return ""


def _raid_tools(client, con, enc, diff: int, url: str, me: tuple[str, str] = ("", "")) -> dict:
    """For the "Your raid" tab of the prep: who hits what (paf.comp), the best pull if the boss is not dead in that
    log (paf.wipe), this boss's pulls of the night (paf.tracker). Each one on its own: a failure only skips it."""
    import statistics as st

    from paf import comp, raidreview, tracker, wipe
    from paf.raidneed import raid_from_report, report_code

    out: dict = {}
    code = report_code(url)
    boss = main_boss(con, enc.id, diff, enc.name)
    targets, _ = raidreview.references(con, enc.id, diff, boss)  # empty with a prep pack and no local corpus
    rc, logged = None, {}
    if targets:
        try:
            rc = raid_from_report(client, url, enc.id, diff)
            logged = {n: sp for n, sp, _d in rc.players}  # as played: the night's chips show the log's spec
            if me[0] and me[1]:  # your character as the spec you prepare, as the raid verdict counts it (fresh DPS
                rc.players = [(n, me[1] if n.lower() == me[0].lower() else sp, dps)  # review: you listed as your
                              for n, sp, dps in rc.players]  # rogue on the Elemental's sheet)
            if rc.same_boss:
                refs = comp.references(con, enc.id, diff, targets)
                rows = comp.assign(rc, refs)
                for a in rows:  # your pull as you played it: not judged as the spec you prepare (fresh DPS review:
                    a.pulled = [x for x in a.pulled if x[0].lower() != me[0].lower()]  # "Hardly hit it" listed you
                    a.missed = [x for x in a.missed if x[0].lower() != me[0].lower()]  # as an Elemental)
                out["comp"] = comp.to_dict(boss, rc.fight, rows)
        except Exception as ex:  # noqa: BLE001 - an extra of the prep: never fails it
            print(f"  who hits what: skipped ({str(ex)[:100]})")
        try:
            main = next(t for t in targets if t.main)
            fight = wipe.best_wipe(client, code, enc.id, diff)
            durations = sorted(r[0] for r in con.execute(
                "SELECT duration_s FROM fight WHERE encounter_id=? AND difficulty=? AND status='done'", (enc.id, diff)))
            if fight and durations:
                p = wipe.analyze(client, code, fight, boss, main.tops_share, comp.boss_dps(con, enc.id, diff, {boss}))
                wipe.add_talents(client, code, p, enc.id, diff)
                out["wipe"] = wipe.to_dict(p, enc.name, durations[-1], st.median(durations))
                t = p.kill_time("no_deaths")
                print(f"  best pull: boss at {p.boss_left:.1%}, kill estimated at {int(t // 60)}:{int(t % 60):02d} "
                      f"without the deaths")
        except Exception as ex:  # noqa: BLE001
            print(f"  best pull: skipped ({str(ex)[:100]})")
    try:
        rows, icons = tracker.night(client, code, enc.id)
        known = logged if rc is not None else {}  # the log's specs, as played (your rogue stays a rogue there)
        icons = {n: (known.get(n, ic) if "-" not in (ic or "") else ic) for n, ic in icons.items()}  # a class: its
        # spec from the raid's comp, as who hits what shows it (DPS round 48: a Retribution Paladin's class icon)
        if rows:
            out["night"] = tracker.to_dict(code, rows, icons)
    except Exception as ex:  # noqa: BLE001
        print(f"  the night's pulls: skipped ({str(ex)[:100]})")
    return out


def _raid_verdict(client, con, enc, diff: int, url: str, profile, spec: str, fill: bool = False, types=None):
    """Pad the adds or stay on the boss, from your raid's composition and DPS (paf.raidneed). fill: fetch a few
    ranked kills of the specs of your raid that are too rare in the corpus to be measured. types: the add types
    of a prep pack (else read from the corpus)."""
    import statistics as st

    from paf import raidneed, settings
    from paf.prep_report import RaidInfo
    from paf.wcl import WCLError

    rc = raidneed.raid_from_report(client, url, enc.id, diff)
    cls = (profile.class_name or "").replace("_", "").lower()
    me = next((p for p in rc.players if profile.name and p[0].lower() == profile.name.lower()
               and (not cls or p[1].rpartition(" ")[2].lower() == cls)), None)  # a namesake of another class is not you
    # you play one character in the raid: a namesake of another class is your other character, swapped out for
    # this one, never counted beside it (a review: the Subtlety Ixuu kept, an Elemental added: 15 players for 14)
    others = [(s, dps) for n, s, dps in rc.players if not (profile.name and n.lower() == profile.name.lower())]
    logged = ""
    if me is not None and spec and not me[1].startswith(f"{spec} "):  # logged as another spec of yours (your
        # Assassination for this Subtlety sheet, DPS round 10): your DPS, read with the spec you prepare, said so
        logged, label = me[1], f"{spec} {me[1].rpartition(' ')[2]}"
        rc.players = [(n, label if (n, s) == me[:2] else s, dps) for n, s, dps in rc.players]
        me = (me[0], label, me[2])
    in_log = len(rc.players)  # the log's players, your alt in it too: as the night table counts them (review 36)
    other = next((p for p in rc.players if me is None and profile.name and p[0].lower() == profile.name.lower()), None)
    if other is not None:  # your character of another class in that log: swapped out of every list, said (DPS
        logged = other[1]  # round 13: Ixuu (Subtlety Rogue) still listed on the Elemental sheet)
        rc.players = [p for p in rc.players if p is not other]
    if me is not None:
        you, found = (me[1], me[2]), True
    else:  # not in that log: a damage dealer of your spec at the raid's median DPS among damage dealers
        tanks = {"Blood DeathKnight", "Blood Death Knight", "Vengeance DemonHunter", "Vengeance Demon Hunter",
                 "Guardian Druid", "Brewmaster Monk", "Protection Paladin", "Protection Warrior"}
        dealers = [dps for _, s, dps in rc.players if s not in raidneed.HEALERS and s not in tanks]  # the median
        # of the damage dealers, as it says (DPS round 13: the top half's median read the 4th best of 14)
        you, found = (f"{spec} {settings.get('class')}", st.median(dealers) if dealers else 0.0), False
    if types is None:
        types = raidneed.add_types(con, enc.id, diff)
    missing = sorted({s for _, s, _ in rc.players if types and s not in types[0].focus and s not in raidneed.HEALERS})
    if missing and fill and con is not None:  # optional: measure the rare specs on real kills, not estimates
        from paf.corpus.collect import add_focus_kills, collect

        print(f"  not measured on this boss yet: {', '.join(missing)}; fetching ~20 ranked kills of each "
              f"(about 10 quota points per kill)", flush=True)
        for label in missing:
            spec_name, _, cls = label.rpartition(" ")
            try:
                add_focus_kills(client, con, enc, diff, cls, spec_name)
            except (WCLError, KeyError, TypeError) as ex:
                print(f"  {label}: {ex}")
        collect(client, con, enc, diff)
        types = raidneed.add_types(con, enc.id, diff)
    # every spec of the raid (and yours): total-DPS vs boss-DPS rankings, a few quota points per spec
    print("  reading the total-DPS and boss-DPS rankings of your raid's specs...", flush=True)
    profiles = raidneed.spec_profiles(client, enc.id, diff, [s for _, s, _ in rc.players] + [you[0]])
    types = [raidneed.with_profiles(t, profiles) for t in types]
    vs = raidneed.verdicts(types, others, you)
    return RaidInfo(rc.report, rc.fight, in_log, you, found, vs, raidneed.overall(vs),
                    raidneed.best_cleavers(types, rc.players), raidneed.archetypes(types, rc.players),
                    raidneed.archetype(types[0], you[0]) if types else "", profiles.get(you[0]),
                    sorted(types[0].estimated) if types else [], logged)


def _fight_with_plan(enc, diff_name: str, described: list[str] | None = None):
    """The boss template with the user's plan file applied (moves, lust, PI, assignments), if there is one.
    `described` receives what was applied, in the player's words."""
    from paf.corpus.template import template_path
    from paf.plan import apply_plan, describe_plan, parse_plan

    fpath = template_path(enc.name, diff_name)
    if not fpath.is_file():
        return None, None
    fight = load_fight(fpath)
    ppath = fpath.with_suffix(".plan.txt")
    if ppath.is_file():
        plan = parse_plan(ppath.read_text(encoding="utf-8"))
        if not plan.empty:
            fight = apply_plan(fight, plan)
            notes = []
            if plan.assigns:
                from paf import settings
                from paf.assigns import apply_assigns, load_mechanics
                from paf.corpus import db

                mechs = load_mechanics(db.connect(), enc.id, settings.DIFFICULTIES[diff_name], settings.get("spec"))
                fight, notes = apply_assigns(fight, mechs, plan.assigns)
                for n in notes:
                    print(f"  assign: {n}")
            if described is not None:
                described += [f"Assignment: {n}" for n in notes] + describe_plan(plan)
            return fight, ppath
    return fight, None


def cmd_assigns(args: argparse.Namespace) -> int:
    from paf import settings
    from paf.assigns import MIN_SAMPLES, assigns_template, load_mechanics
    from paf.corpus import db
    from paf.corpus.template import template_path
    from paf.fight import Fight
    from paf.plan import plan_template

    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    spec = settings.get("spec")
    con = db.connect()
    have = con.execute("SELECT COUNT(*) FROM mech_status m JOIN fight f USING(report, fight_id) "
                       "WHERE f.encounter_id=? AND f.difficulty=?", (enc.id, diff)).fetchone()[0]
    if not have:
        _mechanics_from_corpus(enc, diff_name)
    mechs = load_mechanics(con, enc.id, diff, spec)
    if not mechs:
        print("No assignable mechanic found in the corpus.")
        return 1
    print(f"{enc.name} {diff_name}: mechanics players get assigned to (cost measured on {spec} players)\n")
    for m in mechs:
        when = ", ".join(_mmss(t) for t in m.times[:8]) + (" ..." if len(m.times) > 8 else "")
        what = "kick" if m.kind == "interrupt" else f"{m.players_per_kill:.0f}/kill"
        cost = f"{m.cost:g}s" + ("" if m.samples >= MIN_SAMPLES else " (default)")
        print(f"  {m.name:<28} {what:<8} cost {cost:<14} at {when}")
    fpath = template_path(enc.name, diff_name)
    if fpath.is_file():
        ppath = fpath.with_suffix(".plan.txt")
        text = ppath.read_text(encoding="utf-8") if ppath.is_file() else plan_template(Fight.load(fpath))
        # refresh the commented suggestions, keep everything the user wrote (uncommented `assign` lines too)
        kept = [line for line in text.splitlines()
                if not line.startswith("# assign ") and not line.startswith("# Boss mechanics you may be assigned")]
        while kept and not kept[-1].strip():
            kept.pop()
        ppath.write_text("\n".join(kept) + "\n" + assigns_template(mechs, spec), encoding="utf-8")
        print(f"\nIn your plan (uncomment the `# assign ...` lines of your assignments): {ppath}")
    return 0


def print_optimized(plans, fight) -> None:
    from paf.optimize import fight_context

    labels = {"boss": "boss damage", "total": "total damage", "adds": "damage to adds",
              "secondary": "damage to secondary targets"}
    for p in plans:
        others = ", ".join(f"{o} {v:+.2f}%" for o, v in p.totals.items() if o != p.objective)
        print(f"\n## Best plan for {labels[p.objective]}: {p.gain:+.2f}% (+/-{p.error:.2f}%) vs the default APL"
              + (f"  [{others}]" if others else ""))
        changed = {k: r for k, r in p.choice.items() if r.name != "default"}
        if not changed:
            print("  the default APL is already the best for this objective")
        for k, r in changed.items():
            print(f"  {k.replace('use_item:', ''):<22} {r.description}")
        if p.sensitivity:
            print("  sensitivity: " + ", ".join(f"{v} {g:+.1f}%" for v, g in p.sensitivity.items())
                  + ("  -> robust" if p.robust else "  -> NOT robust"))
        for flag in p.flags:
            print(f"  ! check: {flag}")
        if p.timeline:
            print("  play-by-play (one simulated pull):")
            for t, label in p.timeline:
                ctx = fight_context(fight, t)
                print(f"    {_mmss(t):>5}  {label:<24} {ctx}")


def print_alignment(enc, diff_name: str, diff: int, fight) -> None:
    """What the top players actually do with their cooldowns, to check the simulated plans against."""
    from paf import settings
    from paf.corpus import db
    from paf.corpus.timeline import build_timeline
    from paf.optimize import tops_alignment

    tl = build_timeline(db.connect(), enc.id, diff, enc.name, diff_name, settings.get("spec"), top=10_000)
    rows = tops_alignment(tl, fight)
    if not rows:
        return
    a0 = rows[0]
    print(f"\n## What the top players do (casts after the opener; add waves cover {a0.adds_cover:.0%} of the fight, "
          f"secondary targets {a0.units_cover:.0%}):")
    for a in rows:
        held = []
        if a.in_adds > a.adds_cover * 1.5 and a.in_adds - a.adds_cover > 0.1:
            held.append("held for adds")
        if a.units_cover and a.in_units > a.units_cover * 1.5 and a.in_units - a.units_cover > 0.1:
            held.append("held for secondary targets")
        print(f"  {a.ability:<24} {a.in_adds:5.0%} during adds, {a.in_units:5.0%} on secondary targets"
              f"   {' / '.join(held) or 'no clear hold'}")


def cmd_optimize(args: argparse.Namespace) -> int:
    from paf import simc
    from paf.config import data_dir
    from paf.corpus.template import _slug, report_key
    from paf.optimize import OBJECTIVES, mrt_note, optimize_all

    profile_text, origin = _load_profile(args.profile)
    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    fight, ppath = _fight_with_plan(enc, diff_name)
    if fight is None:
        print(f"No fight template for {enc.name} {diff_name}: run `paf template \"{enc.name}\"` first.")
        return 1
    objectives = OBJECTIVES if args.objective == "all" else (args.objective,)
    print(f"{enc.name} {diff_name}: optimizing cooldowns for {', '.join(objectives)} ({origin})"
          + (f", with your plan {ppath}" if ppath else ""))
    root = simc.new_run_dir(label=f"optimize-{_slug(enc.name)}")
    from paf import settings
    from paf.corpus import db
    from paf.corpus.timeline import build_timeline
    from paf.optimize import tops_alignment

    tl = build_timeline(db.connect(), enc.id, diff, enc.name, diff_name, settings.get("spec"), top=10_000)
    plans, _ = optimize_all(profile_text, fight, root, objectives=objectives, target_error=args.error,
                            alignment=tops_alignment(tl, fight))
    print_optimized(plans, fight)
    from paf import results

    results.write(root, "cooldowns", results.cooldowns(plans, enc.name, diff_name))
    print_alignment(enc, diff_name, diff, fight)
    notes = data_dir() / "reports" / f"mrt-{report_key(enc.name, diff_name)}.txt"
    notes.parent.mkdir(parents=True, exist_ok=True)
    notes.write_text("\n\n".join(mrt_note(enc.name, p, fight) for p in plans) + "\n", encoding="utf-8")
    print(f"\nMRT notes: {notes}\nRuns: {root}")
    return 0


def cmd_mechanics(args: argparse.Namespace) -> int:
    from paf import settings
    from paf.encounters import find_encounter
    from paf.mechanics import encounter_sections, format_sections
    from paf.wcl import WCLClient

    enc = find_encounter(WCLClient(), args.boss)
    diff_name = (args.difficulty or settings.get("difficulty")).lower()
    sections = encounter_sections(enc.id)
    if not sections:
        print(f"No Encounter Journal entry found for {enc.name}.")
        return 1
    print(f"{enc.name} ({diff_name}), from the in-game Encounter Journal:\n")
    print(format_sections(sections, diff_name, width=args.width))
    if args.corpus:
        _mechanics_from_corpus(enc, diff_name)
    return 0


def _mechanics_from_corpus(enc, diff_name: str) -> None:
    from paf import settings
    from paf.corpus import db
    from paf.corpus.mechanics import fetch_mechanics, mechanic_stats
    from paf.gamedata import spell_names
    from paf.mechanics import abilities, encounter_sections
    from paf.wcl import WCLClient

    diff = settings.DIFFICULTIES[diff_name]
    spec = settings.get("spec")
    con = db.connect()
    print("\nFetching who handles each mechanic in the corpus (interrupts, debuffs on players)...")
    # debuffs are not filtered by the journal ids: logged spell ids often differ from the journal's
    fetch_mechanics(WCLClient(), con, enc.id, diff, [])
    names = {**spell_names(), **dict(con.execute("SELECT id, name FROM ability").fetchall())}
    from paf.mechanics import walk

    sections = encounter_sections(enc.id)
    journal = {s.title.lower(): s for s in abilities(sections, diff_name)}
    # keep boss mechanics only: names from the journal, or abilities cast by enemies in the logs
    boss_names = {s.title.lower() for _, s in walk(sections)}
    boss_names |= {(names.get(r[0]) or "").lower() for r in con.execute(
        "SELECT DISTINCT e.ability_id FROM enemy_cast e JOIN fight f USING(report, fight_id) "
        "WHERE f.encounter_id=? AND f.difficulty=?", (enc.id, diff))}
    stats = [m for m in mechanic_stats(con, enc.id, diff, spec, names)
             if m.kind == "interrupt" or m.name.lower() in boss_names]
    if not stats:
        print("No mechanic data.")
        return
    print(f"\nWho handles what in the top kills ({spec} = share of kills where one of them does it):")
    print(f"  {'mechanic':<32} {'type':<9} {'players':>7} {spec[:8]:>8}  handled by")
    for m in stats:
        if m.kind == "debuff" and m.players_per_kill > 12:
            continue  # raid-wide
        j = journal.get(m.name.lower())
        tag = f" [{', '.join(j.flags)}]" if j and j.flags else ""
        who = ", ".join(f"{s} {v:.0%}" for s, v in m.specs[:3])
        kind = "kick" if m.kind == "interrupt" else ("assigned" if m.assigned else "several")
        print(f"  {m.name[:32]:<32} {kind:<9} {m.players_per_kill:>7.0f} {m.my_spec_rate:>8.0%}  {who}{tag}")
    raid_wide = [m.name for m in stats if m.kind == "debuff" and m.players_per_kill > 12]
    if raid_wide:
        print(f"  raid-wide (everyone): {', '.join(raid_wide[:10])}")


def cmd_validate(args: argparse.Namespace) -> int:
    from paf import settings, simc
    from paf.corpus import db
    from paf.corpus.template import _slug, template_path
    from paf.fight import Fight
    from paf.profile import parse_simc_export
    from paf.validate import summary, validate

    client, enc, diff_name, diff = _encounter_and_difficulty(args)
    fpath = template_path(enc.name, diff_name)
    if not fpath.is_file():
        print(f"No fight template for {enc.name} {diff_name}: run `paf template \"{enc.name}\"` first.")
        return 1
    raw = Fight.load(fpath)
    fight = load_fight(fpath, verbose=True)
    race = "orc"
    try:
        race = parse_simc_export(_load_profile(None)[0]).header.get("race", race)
    except SystemExit:
        pass
    print(f"Simming the top {settings.get('spec')} players' own characters (gear and talents from their logs) "
          f"on the rebuilt {fight.name}...")
    checks = validate(db.connect(), client, enc.id, diff, settings.get("spec"), fight,
                      simc.new_run_dir(label=f"validate-{_slug(enc.name)}"), players=args.players, race=race)
    for c in checks:
        print(f"  rank {c.rank:<4} real {c.real:>9,.0f}  simulated {c.sim:>9,.0f}  ratio {c.ratio:5.2f}"
              + (f"  (default APL {c.sim_default / c.real:.2f})" if c.sim_default and c.real else ""))
    if args.calibrate and checks:
        from paf.validate import calibrate_movement

        print("\nCalibrating the inferred movement on these players...")
        scale, points = calibrate_movement(checks, fight, simc.new_run_dir(label="validate-movement"))
        for s_, ratio in points:
            print(f"  movement x{s_:<5} simulated / real {ratio:.2f}")
        raw.movement_scale = scale
        raw.save(fpath)
        print(f"Movement durations scaled by {scale:g} in {fpath}")
    s = summary(checks)
    if s:
        lo, med, hi = s
        print(f"\nSimulated / real DPS: median {med:.2f} (range {lo:.2f}-{hi:.2f}).")
        if med < 0.9:
            print("The rebuilt fight is harder than reality (too much movement or too few targets?).")
        elif med > 1.1:
            print("The rebuilt fight is easier than reality (too many targets, too little movement?).")
        else:
            print("The rebuilt fight is in line with the logs (within 10%).")
        print("Race is not in the logs (yours is used); secondary stats are the players' real ones from the logs.")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from paf.web import serve

    serve(args.port, open_browser=not args.no_browser)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="paf", description="prep-a-fight: prepare a boss fight from top logs.")
    p.add_argument("--version", action="version", version=f"paf {__version__}")
    p.add_argument("--simc", help="path to simc executable (default: installed nightly, PAF_SIMC, PATH)")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("setup", help="download the latest SimulationCraft nightly (Windows)")
    s.add_argument("--force", action="store_true", help="re-download even if already installed")
    s.set_defaults(func=cmd_setup)

    d = sub.add_parser("doctor", help="check that simc and Warcraft Logs credentials are available")
    d.set_defaults(func=cmd_doctor)

    pr = sub.add_parser(
        "profile",
        help="load your /simc export (from the clipboard, a file, or stdin) as the current profile",
    )
    pr.add_argument("file", nargs="?", help="export file (drag it onto the terminal); '-' = stdin; "
                    "default = clipboard")
    pr.set_defaults(func=cmd_profile)

    cf = sub.add_parser("config", help="show or change settings (e.g. `paf config difficulty mythic`)")
    cf.add_argument("key", nargs="?")
    cf.add_argument("value", nargs="?")
    cf.set_defaults(func=cmd_config)

    co = sub.add_parser("corpus", help="collect ranked kills of a boss from Warcraft Logs (resumable)")
    co.add_argument("boss", help="boss name (partial is fine) or encounter id")
    co.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    co.add_argument("--kills", type=int, help="number of kills (default: `paf config corpus_size`)")
    co.add_argument("--ilvl", type=float, help="cohort of players around this item level instead of the top")
    co.add_argument("--list-only", action="store_true", help="only list ranked kills, fetch nothing")
    co.add_argument("--retry", action="store_true", help="retry kills that failed before")
    co.add_argument("--refetch", action="store_true", help="fetch again kills already in the corpus")
    co.set_defaults(func=cmd_corpus)

    an = sub.add_parser("analyze", help="fight shape, add waves, who hits adds, talents (from the corpus)")
    an.add_argument("boss")
    an.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    an.set_defaults(func=cmd_analyze)

    tp = sub.add_parser("template", help="build the typical fight of a boss from the corpus (for SimC)")
    tp.add_argument("boss")
    tp.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    tp.set_defaults(func=cmd_template)

    sm = sub.add_parser("sim", help="sim your profile on the typical fight of a boss vs a Patchwerk")
    sm.add_argument("boss")
    sm.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    sm.add_argument("--profile", help="simc profile (default: the one loaded with `paf profile`)")
    sm.add_argument("--error", type=float, default=0.2, help="target error in %% (default 0.2)")
    sm.set_defaults(func=cmd_sim)

    tl = sub.add_parser("timeline", help="HTML page with the cooldown timelines of the top players (Lorrgs-like)")
    tl.add_argument("boss")
    tl.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    tl.add_argument("--top", type=int, default=25, help="players shown one per row (default 25)")
    tl.add_argument("--open", action="store_true", help="open the page in the browser")
    tl.set_defaults(func=cmd_timeline)

    tg = sub.add_parser("topgear", help="best combination of your items, on real boss fights and/or presets")
    tg.add_argument("--boss", action="append", help="boss whose fight template to use (repeatable)")
    tg.add_argument("--preset", action="append", choices=["patchwerk", "cleave2", "aoe5"],
                    help="standard fight to add (repeatable; default patchwerk when no --boss)")
    tg.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    tg.add_argument("--targets", type=int, choices=[1, 2, 3, 5, 8], help="training dummy: how many targets")
    tg.add_argument("--length", type=int, help="training dummy: the fight's length in seconds (default 300)")
    tg.add_argument("--objective", type=_objective, default=0.0,
                    help="total (default), boss (boss-only damage) or a boss weight like 0.7")
    tg.add_argument("--profile", help="simc profile (default: the one loaded with `paf profile`)")
    tg.add_argument("--pass1-error", type=float, default=0.3)
    tg.add_argument("--pass2-error", type=float, default=0.15)
    tg.add_argument("--max-combos", type=int, default=1500)
    tg.add_argument("--min-tier", type=int, help="minimum tier pieces (default: as many as equipped, up to 4)")
    tg.add_argument("--top", type=int, default=10)
    tg.set_defaults(func=cmd_topgear)

    ge = sub.add_parser("gear", help="what to equip from your bags, then what to farm, on one fight")
    ge.add_argument("--boss", action="append", help="sim on this boss's rebuilt fight (its prep); its drops only")
    ge.add_argument("--preset", action="append", choices=["patchwerk", "cleave2", "aoe5"])
    ge.add_argument("--targets", type=int, choices=[1, 2, 3, 5, 8], help="training dummy: how many targets")
    ge.add_argument("--length", type=int, help="training dummy: the fight's length in seconds (default 300)")
    ge.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    ge.add_argument("--objective", type=_objective, default=0.0)
    ge.add_argument("--profile", help="simc profile (default: your character's)")
    ge.add_argument("--max-combos", type=int, default=1500)
    ge.add_argument("--by-targets", action="store_true",
                    help="no boss: talents and gear for a dummy of 1, 2 and 3+ targets, one answer each")
    ge.add_argument("--thorough", action="store_true",
                    help="more items kept, 20000 sets, the best ones at a fine error, then a local search (up to an "
                         "hour on a desktop)")
    ge.set_defaults(func=cmd_gear)

    ta = sub.add_parser("talents", help="sim the most common talent builds of the top players on your character")
    ta.add_argument("boss")
    ta.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    ta.add_argument("--builds", type=int, default=6, help="number of builds compared (default 6)")
    ta.add_argument("--profile", help="simc profile (default: the one loaded with `paf profile`)")
    ta.add_argument("--error", type=float, default=0.2)
    ta.set_defaults(func=cmd_talents)

    sg = sub.add_parser("specgear", help="the damage specs of your class among the top players, and your character "
                                         "simmed in each in their gear at the season's top item level")
    sg.add_argument("boss")
    sg.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    sg.add_argument("--profile", help="simc profile (default: the one loaded with `paf profile`)")
    sg.add_argument("--error", type=float, default=0.2)
    sg.set_defaults(func=cmd_specgear)

    cp = sub.add_parser("cdplan", help="compare cooldown plans (default APL, on cooldown, hold for adds, "
                                       "top players' timings) on the boss fight")
    cp.add_argument("boss")
    cp.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    cp.add_argument("--objective", type=_objective, default=0.0, help="total (default), boss, or a boss weight")
    cp.add_argument("--profile", help="simc profile (default: the one loaded with `paf profile`)")
    cp.add_argument("--error", type=float, default=0.1)
    cp.set_defaults(func=cmd_cdplan)

    ca = sub.add_parser("calibrate", help="scale the fight's add counts so your boss damage share matches "
                                          "the top players' logs")
    ca.add_argument("boss")
    ca.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    ca.add_argument("--profile", help="simc profile (default: the one loaded with `paf profile`)")
    ca.set_defaults(func=cmd_calibrate)

    pl = sub.add_parser("plan", help="your own plan on the fight (moves, soaks, lust, PI) and its optimizer")
    pl.add_argument("boss")
    pl.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    pl.add_argument("--edit", action="store_true", help="open the plan file in your text editor")
    pl.add_argument("--optimize", action="store_true", help="find the best timing of the shiftable moves")
    pl.add_argument("--objective", type=_objective, default=0.0, help="total (default) or boss")
    pl.add_argument("--profile", help="simc profile (default: the one loaded with `paf profile`)")
    pl.add_argument("--error", type=float, default=0.2)
    pl.set_defaults(func=cmd_plan)

    dr = sub.add_parser("droptimizer", help="value of every item the bosses drop, on the fights you choose")
    dr.add_argument("--boss", action="append", help="boss whose loot to test (repeatable; default: whole raid)")
    dr.add_argument("--fight", action="append", help="boss fight template to sim on (repeatable)")
    dr.add_argument("--preset", action="append", choices=["patchwerk", "cleave2", "aoe5"])
    dr.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    dr.add_argument("--ilvl", type=int, help="item level of the drops (default: median of your equipped items)")
    dr.add_argument("--objective", type=_objective, default=0.0)
    dr.add_argument("--profile", help="simc profile (default: the one loaded with `paf profile`)")
    dr.add_argument("--error", type=float, default=0.2)
    dr.add_argument("--top", type=int, default=25)
    dr.set_defaults(func=cmd_droptimizer)

    br = sub.add_parser("bonusroll", help="where to use your bonus rolls: each boss of the raid ranked by the gain a "
                                          "bonus roll brings you on average")
    br.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    br.add_argument("--ilvl", type=int, help="item level of the drops (default: median of your equipped items)")
    br.add_argument("--objective", type=_objective, default=0.0)
    br.add_argument("--profile", help="simc profile (default: the one loaded with `paf profile`)")
    br.add_argument("--error", type=float, default=0.2)
    br.set_defaults(func=cmd_droptimizer, boss=None, fight=None, preset=None, top=25, bonus=True)

    me = sub.add_parser("mechanics", help="boss mechanics from the Encounter Journal (roles, interrupts, mythic)")
    me.add_argument("boss")
    me.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    me.add_argument("--width", type=int, default=110, help="characters of description shown")
    me.add_argument("--corpus", action="store_true",
                    help="also show who handles each mechanic in the corpus kills (fetches ~2 points per kill)")
    me.set_defaults(func=cmd_mechanics)

    asg = sub.add_parser("assigns", help="boss mechanics you can be assigned to, with timings and cost from logs")
    asg.add_argument("boss")
    asg.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    asg.set_defaults(func=cmd_assigns)

    rp = sub.add_parser("raidplan", help="the raid's plan: who pads the adds and who stays on the boss")
    rp.add_argument("boss")
    rp.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    rp.add_argument("--raid", help="link to one of your raid's logs (default: the boss plan's or your guild's)")
    rp.set_defaults(func=cmd_raidplan)

    cp = sub.add_parser("comp", help="who hits what in your raid: the adds the top raids cannot skip and who takes "
                                     "them")
    cp.add_argument("boss")
    cp.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    cp.add_argument("--raid", help="link to one of your raid's logs (default: the boss plan's or your guild's)")
    cp.set_defaults(func=cmd_comp)

    wp = sub.add_parser("wipe", help="your best pull of a boss not killed yet: what the deaths and the damage off the "
                                     "boss cost, and when it would have died without them")
    wp.add_argument("boss")
    wp.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    wp.add_argument("--raid", help="link to one of your raid's logs (default: the boss plan's or your guild's)")
    wp.set_defaults(func=cmd_wipe)

    nt = sub.add_parser("night", help="your raid night, pull by pull: deaths, healthstones, health and damage "
                                      "potions")
    nt.add_argument("--raid", help="link to the log (default: your active character's latest, else your guild's)")
    nt.add_argument("--live", action="store_true", help="follow a live log: read the new pulls every 90 s until 30 "
                                                        "minutes pass without one")
    nt.set_defaults(func=cmd_night)

    df = sub.add_parser("diff", help="two pulls of a boss side by side: what went better, for the raid and for a "
                                      "player")
    df.add_argument("boss")
    df.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    df.add_argument("--raid", help="link to one of your raid's logs (default: the boss plan's or your guild's)")
    df.add_argument("--player", help="the player to compare (default: your active character)")
    df.add_argument("--pulls", help="two pull numbers of the log, A,B (default: the player's worst and best pulls "
                                    "without a death, else the best wipe and the kill)")
    df.set_defaults(func=cmd_diff)

    ro = sub.add_parser("rotation", help="a player's rotation over a night, next to the best players of their "
                                         "spec and to SimulationCraft's default rotation")
    ro.add_argument("boss")
    ro.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    ro.add_argument("--raid", help="link to one of your raid's logs (default: the boss plan's or your guild's)")
    ro.add_argument("--player", help="the player (default: your active character)")
    ro.add_argument("--pull", type=int, help="one pull number of the log (default: every pull of the night over "
                                             "2 min)")
    ro.add_argument("--best-pull", action="store_true", help=argparse.SUPPRESS)  # your last raid: one pull a boss
    ro.add_argument("--live", action="store_true", help="during the raid: after each pull, what to change in the next")
    ro.set_defaults(func=cmd_rotation)

    rd = sub.add_parser("raid", help="pad the adds or stay on the boss, from your raid's composition and DPS")
    rd.add_argument("boss")
    rd.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    rd.add_argument("--raid", help="link to one of your raid's logs (default: your guild's latest log, "
                                   "see `paf config guild`)")
    rd.add_argument("--profile", help="simc profile (default: the one loaded with `paf profile`)")
    rd.add_argument("--fill", action="store_true",
                    help="measure the specs of your raid that are too rare in the corpus on ~20 of their ranked kills "
                         "each (~10 quota points per kill) instead of estimating them from their rankings")
    rd.set_defaults(func=cmd_raid)
    rv = sub.add_parser("review", help="who does what in your raid's pull (boss, adds, secondary targets), next to "
                                       "the top raids")
    rv.add_argument("boss")
    rv.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    rv.add_argument("--raid", help="link to one of your raid's logs (default: your guild's latest log)")
    rv.set_defaults(func=cmd_review)

    va = sub.add_parser("validate", help="sim the top players' own characters on the rebuilt fight and compare "
                                         "with their real DPS")
    va.add_argument("boss")
    va.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    va.add_argument("--players", type=int, default=6)
    va.add_argument("--calibrate", action="store_true",
                    help="scale the inferred movement so the top players' simulated DPS matches their real DPS")
    va.set_defaults(func=cmd_validate)

    op = sub.add_parser("optimize", help="ideal cooldown plan and play-by-play on the fight, per objective")
    op.add_argument("boss")
    op.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    op.add_argument("--objective", choices=["all", "boss", "total", "adds", "secondary"], default="all")
    op.add_argument("--profile", help="simc profile (default: the one loaded with `paf profile`)")
    op.add_argument("--error", type=float, default=0.2)
    op.set_defaults(func=cmd_optimize)

    sv = sub.add_parser("serve", help="local web UI: paste your /simc, pick a boss, tick your assignments")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--no-browser", action="store_true")
    sv.set_defaults(func=cmd_serve)

    pr2 = sub.add_parser("prep", help="everything for one boss, as a one-page HTML prep sheet")
    pr2.add_argument("boss")
    pr2.add_argument("--difficulty", choices=["lfr", "normal", "heroic", "mythic"])
    pr2.add_argument("--objective", type=_objective, default=None,
                     help="total, boss, or a boss weight (default: from your raid's log if given, else total)")
    pr2.add_argument("--raid", help="link to one of your raid's logs: composition and DPS decide whether you pad "
                                    "the adds (default: the `raid` line of the boss plan)")
    pr2.add_argument("--profile", help="simc profile (default: the one loaded with `paf profile`)")
    pr2.add_argument("--error", type=float, default=0.2)
    pr2.add_argument("--ilvl", type=int, help="item level of the drops (default: median of your equipped items)")
    pr2.add_argument("--max-combos", type=int, default=300, help="Top Gear combination budget (default 300)")
    pr2.add_argument("--no-gear", action="store_true", help="skip Top Gear and loot (faster)")
    pr2.add_argument("--specs", default="",
                     help="the other damage specs of your class you would play here, comma-separated (BeastMastery,"
                          "Survival): each simmed, in the top players' gear and in your items; none: no comparison")
    pr2.add_argument("--no-optimize", action="store_true",
                     help="simple cooldown plans instead of the full optimizer (faster)")
    pr2.add_argument("--no-validate", action="store_true",
                     help="skip the validation on the top players' characters (no movement calibration)")
    pr2.add_argument("--refresh", action="store_true", help="collect new kills first")
    pr2.add_argument("--open", action="store_true", help="open the sheet in the browser")
    pr2.add_argument("--refine", action="store_true", help=argparse.SUPPRESS)  # the second pass, run by the first
    pr2.add_argument("--queued", action="store_true", help=argparse.SUPPRESS)  # run by the raid queue
    pr2.set_defaults(func=cmd_prep)
    rq = sub.add_parser("raidqueue", help="prepare the queued bosses one after the other (the app starts it)")
    rq.set_defaults(func=cmd_raidqueue)
    lr = sub.add_parser("lastraid", help="read your characters' last raid log: what to clean (the app starts it)")
    lr.set_defaults(func=cmd_lastraid)
    rl = sub.add_parser("raidlead", help="read your raid's roster for the raid lead page (the app starts it)")
    rl.set_defaults(func=cmd_raidlead)
    return p


def main(argv: list[str] | None = None) -> int:
    import sys

    for stream in (sys.stdout, sys.stderr):  # names from logs can be CJK; never crash on a cp1252 console
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    load_dotenv()
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    finally:
        from paf.cache import prune_all
        try:
            prune_all()
        except OSError:
            pass
