"""Game data tables from wago.tools (DB2 exports as CSV), cached locally."""

from __future__ import annotations

import csv
import io
import json
import time
import urllib.error
import urllib.request
from functools import cache
from pathlib import Path

from paf.config import data_dir

WAGO_CSV = "https://wago.tools/db2/{table}/csv"
WAGO_BUILDS = "https://wago.tools/api/builds"
OLDER_BUILDS = 8  # game builds tried when the latest lacks a table
MAX_AGE = 7 * 86400


def _get(url: str, timeout: int) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "prep-a-fight"}),
                                timeout=timeout) as resp:
        return resp.read()


@cache
def _older_builds() -> list[str]:
    try:
        return [b["version"] for b in json.loads(_get(WAGO_BUILDS, 30)).get("wow", [])][1:OLDER_BUILDS + 1]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _download(url: str, timeout: int) -> bytes:
    """A table of the latest game build, else of the newest one that has it: wago.tools answers 400 for weeks when an
    export failed (SpellName on 12.1.7.71586, December 2026), and a new install has no copy to fall back on."""
    try:
        return _get(url, timeout)
    except urllib.error.HTTPError as ex:
        if ex.code not in (400, 404):
            raise
        for build in _older_builds():
            try:
                return _get(f"{url}{'&' if '?' in url else '?'}build={build}", timeout)
            except urllib.error.HTTPError:
                continue
        raise


def _table_path(table: str, locale: str = "") -> Path:
    return data_dir() / "gamedata" / (f"{table}.{locale}.csv" if locale else f"{table}.csv")


def table_rows(table: str, max_age: float = MAX_AGE, locale: str = "") -> list[dict[str, str]]:
    """A DB2 table; locale (frFR, deDE...): its texts in that language (default: English)."""
    p = _table_path(table, locale)
    if not p.is_file() or time.time() - p.stat().st_mtime > max_age:
        url = WAGO_CSV.format(table=table) + (f"?locale={locale}" if locale else "")
        try:
            data = _download(url, 120)
        except OSError:  # wago.tools down or without the table on a new game build (SpellName on 12.1.7, 2026-12-06,
            if not p.is_file():  # every tool that names a spell broke): last week's copy, refreshed next time
                raise
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
    text = p.read_text(encoding="utf-8-sig", errors="replace")
    return list(csv.DictReader(io.StringIO(text)))


@cache
def spell_names(locale: str = "") -> dict[int, str]:
    return {int(r["ID"]): r["Name_lang"] for r in table_rows("SpellName", locale=locale) if r.get("ID", "").isdigit()}


@cache
def same_name_spells() -> dict[str, list[int]]:
    """Spell name -> every spell id of that name: a cast whose effect is a script (Divine Steed, a dummy) and the
    buff it applies share a name."""
    out: dict[str, list[int]] = {}
    for i, n in spell_names().items():
        out.setdefault(n, []).append(i)
    return out


def is_speed(spell_id: int) -> bool:
    """A movement button: it, or its buff of the same name, raises run speed (aura 31) and changes no spell nor
    damage (Divine Steed; not Avenging Wrath)."""
    name = spell_names().get(spell_id)
    ids = {spell_id, *(same_name_spells().get(name, []) if name else [])}
    rows = [r for i in ids for r in _filtered_rows("SpellEffect", "SpellID", i)]
    auras, effects = {r.get("EffectAura") for r in rows}, {r.get("Effect") for r in rows}
    # spell mods, damage done, haste, a periodic effect (Celestial Conduit's channel: it heals as you move), or a
    # heal or damage of the same name: throughput, not a move
    return ("31" in auras and not auras & {"108", "107", "79", "129", "23", "8", "3", "226"}
            and not effects & {"2", "10", "136"})


def is_ramp_kind(spell_id: int) -> bool:
    """A button that heals nothing itself and changes other spells (aura 108): Evangelism, Rapture, Spirit Shell, a
    ramp's finisher. Not a channel or a heal (Celestial Conduit), nor haste (Avenging Wrath, aura 129)."""
    name = spell_names().get(spell_id)
    rows = [r for i in {spell_id, *(same_name_spells().get(name, []) if name else [])}
            for r in _filtered_rows("SpellEffect", "SpellID", i)]
    auras, effects = {r.get("EffectAura") for r in rows}, {r.get("Effect") for r in rows}
    return "108" in auras and not auras & {"23", "8", "3", "226", "129"} and not effects & {"2", "10", "136", "28"}


def is_utility(spell_id: int) -> bool:
    """A utility button, no healing cooldown: a pure dispel (effect 38, Mass Dispel), a knockback (effects 98, 144 in
    the spells of its name, Ring of Peace) with no heal nor damage, or a movement button (is_speed)."""
    own = {r.get("Effect") for r in _filtered_rows("SpellEffect", "SpellID", spell_id)}
    name = spell_names().get(spell_id)
    rows = [r for i in {spell_id, *(same_name_spells().get(name, []) if name else [])}
            for r in _filtered_rows("SpellEffect", "SpellID", i)]
    effects = {r.get("Effect") for r in rows}
    # nothing but the dispel (Mass Dispel: dispel, trigger, dummy); Revival dispels and heals, Blessing of
    # Sacrifice dispels and protects
    return (("38" in own and own <= {"38", "64", "3"})
            or (bool(effects & {"98", "144"}) and not effects & {"2", "10", "136"}) or is_speed(spell_id))


@cache
def passive_spells() -> frozenset[int]:
    """The spells the game marks passive (SpellMisc attribute 0x40): a talent that is no button."""
    return frozenset(int(r["SpellID"]) for r in table_rows("SpellMisc")
                     if r.get("SpellID", "").isdigit() and r.get("DifficultyID") in (None, "", "0")
                     and int(r.get("Attributes_0") or 0) & 0x40)


def is_throughput(spell_id: int) -> bool:
    """A spell that deals or heals (directly or over time), or raises damage or haste: Rend, Shiv, Storm Bolt."""
    # its own effects and the spells it triggers; not the spells of the same name (Purge: an NPC's Purge deals damage)
    rows = _filtered_rows("SpellEffect", "SpellID", spell_id)
    rows += [x for r in list(rows) if r.get("Effect") == "64" and int(r.get("EffectTriggerSpell") or 0)
             for x in _filtered_rows("SpellEffect", "SpellID", int(r["EffectTriggerSpell"]))]
    return (bool({r.get("Effect") for r in rows} & {"2", "10", "136"})
            or bool({r.get("EffectAura") for r in rows} & {"3", "8", "79", "138", "193"}))


@cache
def talent_entry_names() -> dict[int, str]:
    """TraitNodeEntry id (what Warcraft Logs reports as talentID) -> talent name."""
    spells = spell_names()
    defs: dict[int, str] = {}
    for r in table_rows("TraitDefinition"):
        name = r.get("OverrideName_lang") or ""
        if not name:
            sid = int(r.get("SpellID") or 0)
            name = spells.get(sid, "")
        if r.get("ID", "").isdigit():
            defs[int(r["ID"])] = name
    out: dict[int, str] = {}
    for r in table_rows("TraitNodeEntry"):
        if r.get("ID", "").isdigit():
            out[int(r["ID"])] = defs.get(int(r.get("TraitDefinitionID") or 0), "")
    return out


@cache
def talent_entries() -> dict[int, tuple[str, int, int, float, float]]:
    """TraitNodeEntry id -> (talent name, spell id, node id, x, y): to show a talent (icon, Wowhead tooltip) and to
    pair the talents two builds swap (the same choice node, else the nearest in the tree)."""
    spells = spell_names()
    defs: dict[int, tuple[str, int]] = {}
    for r in table_rows("TraitDefinition"):
        if r.get("ID", "").isdigit():
            sid = int(r.get("SpellID") or 0)
            defs[int(r["ID"])] = (r.get("OverrideName_lang") or spells.get(sid, ""), sid)
    node_of = {int(r["TraitNodeEntryID"]): int(r["TraitNodeID"]) for r in table_rows("TraitNodeXTraitNodeEntry")
               if r.get("TraitNodeEntryID", "").isdigit() and r.get("TraitNodeID", "").isdigit()}
    pos = {int(r["ID"]): (float(r.get("PosX") or 0), float(r.get("PosY") or 0)) for r in table_rows("TraitNode")
           if r.get("ID", "").isdigit()}
    out: dict[int, tuple[str, int, int, float, float]] = {}
    for r in table_rows("TraitNodeEntry"):
        if r.get("ID", "").isdigit():
            eid = int(r["ID"])
            name, sid = defs.get(int(r.get("TraitDefinitionID") or 0), ("", 0))
            node = node_of.get(eid, 0)
            x, y = pos.get(node, (0.0, 0.0))
            out[eid] = (name, sid, node, x, y)
    return out


@cache
def hero_trees() -> dict[int, str]:
    """TraitNodeEntry id -> its hero talent tree's name ("Colossus"), for the entries of a hero tree only."""
    names = {int(r["ID"]): r.get("Name_lang") or "" for r in table_rows("TraitSubTree") if r.get("ID", "").isdigit()}
    sub_of = {int(r["ID"]): int(r.get("TraitSubTreeID") or 0) for r in table_rows("TraitNode")
              if r.get("ID", "").isdigit()}
    out = {}
    for r in table_rows("TraitNodeXTraitNodeEntry"):
        if r.get("TraitNodeEntryID", "").isdigit() and r.get("TraitNodeID", "").isdigit():
            tree = names.get(sub_of.get(int(r["TraitNodeID"]), 0), "")
            if tree:
                out[int(r["TraitNodeEntryID"])] = tree
    return out


# InventoryType values (Item.db2)
INV_ONE_HAND = 13
INV_SHIELD = 14
INV_RANGED = 15
INV_TWO_HAND = 17
INV_MAIN_HAND = 21
INV_OFF_HAND = 22
INV_HOLDABLE = 23
INV_RANGED_RIGHT = 26


@cache
@cache
def item_spells() -> frozenset[int]:
    """The spells an item casts when used (potions, flasks, trinkets): no class cooldown."""
    return frozenset(int(r["SpellID"]) for r in table_rows("ItemEffect") if (r.get("SpellID") or "0").isdigit()
                     and int(r["SpellID"]))


@cache
def worn_item_spells() -> frozenset[int]:
    """The spells an equipped item casts (a trinket: InventoryType set), apart from a potion's or a healthstone's
    (a consumable, InventoryType 0): ItemEffect -> ItemXItemEffect -> Item."""
    spell_of = {r["ID"]: int(r["SpellID"]) for r in table_rows("ItemEffect") if (r.get("SpellID") or "0").isdigit()}
    inv = item_inventory_types()
    return frozenset(spell_of[r["ItemEffectID"]] for r in table_rows("ItemXItemEffect")
                     if r.get("ItemEffectID") in spell_of and inv.get(int(r.get("ItemID") or 0), 0))


def item_inventory_types() -> dict[int, int]:
    return {int(r["ID"]): int(r["InventoryType"] or 0) for r in table_rows("Item") if r.get("ID", "").isdigit()}


@cache
def item_sets() -> dict[int, tuple[int, str]]:
    """item id -> (set id, set name) for every item that belongs to a set (tier sets)."""
    out: dict[int, tuple[int, str]] = {}
    for r in table_rows("ItemSet"):
        if not r.get("ID", "").isdigit():
            continue
        for i in range(17):
            v = r.get(f"ItemID_{i}") or "0"
            if v.isdigit() and int(v):
                out[int(v)] = (int(r["ID"]), r.get("Name_lang", ""))
    return out


AURA_MOD_DAMAGE_PERCENT_TAKEN = 87
# Difficulty ids of the game data (Difficulty.db2)
GAME_DIFFICULTY = {"lfr": 17, "normal": 14, "heroic": 15, "mythic": 16}


@cache  # read once a process: a short id's file holds every id it prefixes (1 -> 100002, 10001...), a second
def _filtered_rows(table: str, column: str, value: int, locale: str = "") -> list[dict[str, str]]:
    """A few rows of a big DB2 table, fetched with the wago.tools filter (cached per value); locale: its texts in
    that language."""
    suffix = f"-{locale}" if locale else ""
    p = data_dir() / "gamedata" / "filtered" / f"{table}-{column}-{value}{suffix}.csv"
    if not p.is_file():
        url = WAGO_CSV.format(table=table) + f"?filter[{column}]={value}" + (f"&locale={locale}" if locale else "")
        data = _download(url, 60)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    text = p.read_text(encoding="utf-8-sig", errors="replace")
    if text.lstrip().startswith("{"):  # {"errors": ...}
        return []
    # wago.tools' filter matches a prefix: SpellID 100 (Charge) also brings 100002, 10001... (2,710 rows, and Charge
    # read as a defensive); only the rows of this value
    return [r for r in csv.DictReader(io.StringIO(text)) if r.get(column) == str(value)]


def damage_taken_amp(spell_id: int, difficulty: str = "heroic") -> float | None:
    """Multiplier of damage taken applied by a spell (aura 'mod damage % taken'), from the game data:
    e.g. Venomous Heart +100% -> 2.0. Difficulty-specific effects win over the default ones."""
    mult = damage_taken_multiplier(spell_id, difficulty)
    return mult if mult is not None and mult > 1 else None


def damage_taken_multiplier(spell_id: int, difficulty: str = "heroic") -> float | None:
    """Like damage_taken_amp, reductions included: the Sentinels' Vitriolic Stasis -99% -> 0.01."""
    rows = [r for r in _filtered_rows("SpellEffect", "SpellID", spell_id)
            if r.get("EffectAura") == str(AURA_MOD_DAMAGE_PERCENT_TAKEN)]
    if not rows:
        return None
    want = str(GAME_DIFFICULTY.get(difficulty, 15))
    row = next((r for r in rows if r.get("DifficultyID") == want), None) or \
        next((r for r in rows if r.get("DifficultyID") in ("0", "")), None)
    if row is None:
        return None
    try:
        pct = float(row.get("EffectBasePointsF") or row.get("EffectBasePoints") or 0)
    except ValueError:
        return None
    return round(1 + pct / 100, 2) if pct else None


MITIGATION_AURAS = {"69", "87", "51", "47", "49", "268"}  # absorb, damage taken, block, parry, dodge, armor by stat


def is_mitigation(spell_id: int) -> bool:
    """A buff the game data gives a defensive effect: Shield Block, Ignore Pain, Ironfur, Shield of the Righteous,
    Demon Spikes, Bone Shield, Shuffle, Blood Shield. Not an offensive buff a tank keeps up (Seeing Red)."""
    rows = _filtered_rows("SpellEffect", "SpellID", spell_id)
    # a cast that only triggers its buff (Spell Reflection 23920 -> 385391): the buff says it
    return any(r.get("EffectAura") in MITIGATION_AURAS for r in rows) or any(
        r.get("Effect") == "64" and int(r.get("EffectTriggerSpell") or 0) and any(
            x.get("EffectAura") in MITIGATION_AURAS
            for x in _filtered_rows("SpellEffect", "SpellID", int(r["EffectTriggerSpell"]))) for r in rows)


ALLY_TARGETS = {"21", "57"}  # implicit targets: the ally (or raid member) the spell is cast on
PROTECTIVE_AURAS = MITIGATION_AURAS | {"39", "81", "118"}  # + immunity, damage shared away, healing received
PROTECTIVE_EFFECTS = {"10", "67", "136"}  # heal, heal to full, heal a share of the health
DAMAGE_AURAS = {"79", "138", "193"}  # damage done, haste, haste (Power Infusion)


def external_kind(spell_id: int) -> str:
    """What a spell cast on another player gives them, from the game data: "protective" (Life Cocoon, Ironbark,
    Guardian Spirit, Blessing of Sacrifice, Lay on Hands), "damage" (Power Infusion), or "" when the spell is no
    buff on an ally (Touch of Death or Ultimate Penitence on the boss, a battle res, Leap of Faith)."""
    ally = [r for r in _filtered_rows("SpellEffect", "SpellID", spell_id) if r.get("ImplicitTarget_0") in ALLY_TARGETS]
    if any(r.get("EffectAura") in PROTECTIVE_AURAS or r.get("Effect") in PROTECTIVE_EFFECTS for r in ally):
        return "protective"
    if any(r.get("EffectAura") in DAMAGE_AURAS for r in ally):
        return "damage"
    return ""


ENEMY_TARGETS = {"6", "15", "16"}  # an enemy, the enemies around the caster or a spot


def enemy_only(spell_id: int) -> bool:
    """A spell whose every effect lands on enemies (Holy Word: Chastise): no healing cooldown. A dummy effect without
    a target does not count."""
    rows = [r for r in _filtered_rows("SpellEffect", "SpellID", spell_id) if r.get("ImplicitTarget_0") not in ("", "0")]
    return bool(rows) and all(r.get("ImplicitTarget_0") in ENEMY_TARGETS for r in rows)


def is_taunt(spell_id: int) -> bool:
    """A taunt (the game data's "attack me" effect, 114): the swaps section says them, not a cooldown list."""
    return any(r.get("Effect") == "114" for r in _filtered_rows("SpellEffect", "SpellID", spell_id))


def weakens_enemy(spell_id: int) -> bool:
    """A debuff lowering the damage its enemy targets deal (Demoralizing Shout): a defensive cast on the boss."""
    for r in _filtered_rows("SpellEffect", "SpellID", spell_id):
        try:
            low = float(r.get("EffectBasePointsF") or 0) < 0
        except ValueError:
            low = False
        if r.get("EffectAura") == "79" and low and r.get("ImplicitTarget_0") not in ("1", "21", "57"):
            return True
    return False


def known_not_amp(spell_id: int, depth: int = 2) -> bool:
    """True when the game data has the spell and neither it nor the spells it triggers changes damage taken:
    a boss aura measured in the logs is then not an amp (Vexhul's Uncoiled Wrath raises the survivor's damage done)."""
    rows = _filtered_rows("SpellEffect", "SpellID", spell_id)
    if not rows:
        return False
    for r in rows:
        if r.get("EffectAura") == str(AURA_MOD_DAMAGE_PERCENT_TAKEN):
            return False
        trig = int(r.get("EffectTriggerSpell") or 0)
        if trig and depth and not known_not_amp(trig, depth - 1) and _filtered_rows("SpellEffect", "SpellID", trig):
            return False
    return True


DISPEL_TYPES = {"1": "magic", "2": "curse", "3": "disease", "4": "poison"}


def dispel_type(spell_id: int, depth: int = 2) -> str:
    """'magic', 'curse', 'disease' or 'poison' when the spell, or a spell it triggers (the debuff of a cast), can be
    dispelled; '' otherwise (game data: SpellCategories.DispelType)."""
    for r in _filtered_rows("SpellCategories", "SpellID", spell_id):
        if r.get("DispelType") in DISPEL_TYPES:
            return DISPEL_TYPES[r["DispelType"]]
    if depth:
        for r in _filtered_rows("SpellEffect", "SpellID", spell_id):
            trig = int(r.get("EffectTriggerSpell") or 0)
            if trig and (found := dispel_type(trig, depth - 1)):
                return found
    return ""


def spell_description(spell_id: int, locale: str = "") -> str:
    rows = _filtered_rows("Spell", "ID", spell_id, locale)
    return (rows[0].get("Description_lang") or "") if rows else ""


@cache
def item_names() -> dict[int, tuple[str, int]]:
    """item id -> (name, AllowableClass bitmask; -1 = every class)."""
    out: dict[int, tuple[str, int]] = {}
    for r in table_rows("ItemSearchName"):
        if r.get("ID", "").isdigit():
            try:
                allow = int(r.get("AllowableClass") or -1)
            except ValueError:
                allow = -1
            out[int(r["ID"])] = (r.get("Display_lang", ""), allow)
    return out


@cache
def item_classes() -> dict[int, tuple[int, int, int]]:
    """item id -> (ClassID, SubclassID, InventoryType)."""
    return {int(r["ID"]): (int(r["ClassID"] or 0), int(r["SubclassID"] or 0), int(r["InventoryType"] or 0))
            for r in table_rows("Item") if r.get("ID", "").isdigit()}


@cache
def item_primary() -> dict[int, set[str]]:
    """item id -> the primary stats it carries ({"agi"}, {"int"}, {"str", "agi", "int"}...); none for a ring, a
    trinket, a neck (ItemSparse's bonus stat types: 3 agility, 4 strength, 5 intellect, 71-74 their mixes)."""
    kinds = {"3": {"agi"}, "4": {"str"}, "5": {"int"}, "71": {"str", "agi", "int"}, "72": {"str", "agi"},
             "73": {"agi", "int"}, "74": {"str", "int"}}
    out: dict[int, set[str]] = {}
    for r in table_rows("ItemSparse"):
        if not r.get("ID", "").isdigit():
            continue
        got = set().union(*(kinds.get(r.get(f"StatModifier_bonusStat_{i}") or "", set()) for i in range(10)))
        if got:
            out[int(r["ID"])] = got
    return out


@cache
def encounter_loot() -> dict[int, tuple[str, list[int]]]:
    """Warcraft Logs / DungeonEncounter id -> (boss name, item ids of its Encounter Journal loot table)."""
    journal: dict[int, tuple[int, str]] = {}
    for r in table_rows("JournalEncounter"):
        if r.get("DungeonEncounterID", "").lstrip("-").isdigit() and r.get("ID", "").isdigit():
            journal[int(r["ID"])] = (int(r["DungeonEncounterID"]), r.get("Name_lang", ""))
    out: dict[int, tuple[str, list[int]]] = {}
    for r in table_rows("JournalEncounterItem"):
        if not r.get("JournalEncounterID", "").isdigit():
            continue
        je = journal.get(int(r["JournalEncounterID"]))
        if je:
            out.setdefault(je[0], (je[1], []))[1].append(int(r["ItemID"]))
    return out


def spell_cooldowns() -> dict[int, tuple[float, int]]:
    """Spell id -> (cooldown in seconds, charges): the longest of the spell's own and category cooldowns, or the
    recharge time of its charges. Base values: talents may shorten them."""
    cats = {r["ID"]: r for r in table_rows("SpellCategory")}
    charge_of = {r["SpellID"]: cats.get(r.get("ChargeCategory") or "") for r in table_rows("SpellCategories")
                 if r.get("ChargeCategory") not in (None, "", "0")}
    out: dict[int, tuple[float, int]] = {}
    for r in table_rows("SpellCooldowns"):
        if r.get("DifficultyID") not in (None, "", "0") or not r.get("SpellID", "").isdigit():
            continue
        cd = max(int(r.get("RecoveryTime") or 0), int(r.get("CategoryRecoveryTime") or 0)) / 1000
        if cd > 0:
            out[int(r["SpellID"])] = (cd, 1)
    for sid, cat in charge_of.items():
        if not cat or not sid.isdigit() or not int(cat.get("ChargeRecoveryTime") or 0):
            continue
        charges = int(cat.get("MaxCharges") or 0)
        recharge = int(cat["ChargeRecoveryTime"]) / 1000
        # several charges, the spell's only cooldown (Spirit Link Totem), or a charge longer than its own short
        # cooldown (Shield Wall: one charge of 180 s, an 8 s lockout; it read 8 s and fell out of every cooldown list)
        if charges > 1 or int(sid) not in out or recharge > out[int(sid)][0]:
            out[int(sid)] = (recharge, max(1, charges))
    return out


def spell_durations() -> dict[int, float]:
    """Spell id -> base duration of its aura in seconds (spells whose duration grows with a resource, like a
    finisher's with combo points, are left out: their duration is read in the log)."""
    durations = {r["ID"]: r for r in table_rows("SpellDuration")}
    out: dict[int, float] = {}
    for r in table_rows("SpellMisc"):
        d = durations.get(r.get("DurationIndex") or "")
        if not d or not r.get("SpellID", "").isdigit() or r.get("DifficultyID") not in (None, "", "0"):
            continue
        if int(d.get("DurationPerResource") or 0) or int(d.get("Duration") or 0) <= 0:
            continue
        out[int(r["SpellID"])] = int(d["Duration"]) / 1000
    return out


def boss_display_ids() -> dict[int, int]:
    """Encounter id (Warcraft Logs' / DungeonEncounter) -> creature display id of its first boss in the Encounter
    Journal (for a portrait)."""
    journal = {r["ID"]: int(r["DungeonEncounterID"]) for r in table_rows("JournalEncounter")
               if (r.get("DungeonEncounterID") or "").isdigit()}
    out: dict[int, tuple[int, int]] = {}
    for r in table_rows("JournalEncounterCreature"):
        enc = journal.get(r.get("JournalEncounterID") or "")
        disp = int(r.get("CreatureDisplayInfoID") or 0)
        order = int(r.get("OrderIndex") or 0)
        if enc and disp and (enc not in out or order < out[enc][1]):
            out[enc] = (disp, order)
    return {k: v[0] for k, v in out.items()}


PHYSICAL = 1  # the physical bit of a school mask


@cache
def _school_masks() -> dict[int, int]:
    out: dict[int, int] = {}
    for r in table_rows("SpellMisc"):
        if r.get("SpellID", "").isdigit() and r.get("DifficultyID") in (None, "", "0"):
            out[int(r["SpellID"])] = int(r.get("SchoolMask") or 0)
    return out


def physical_only(name: str) -> bool:
    """An ability whose every spell of that name hits physical only (a boss's "Melee" swing; Rending Bite)."""
    if name == "Melee":
        return True
    masks = [_school_masks().get(i, 0) for i in same_name_spells().get(name, [])]
    return bool(masks) and all(m == PHYSICAL for m in masks)


def magic_only(spell_id: int, depth: int = 2) -> bool:
    """A defensive whose damage reduction leaves physical damage out: Spell Reflection's buff (385391) cuts magic
    damage taken by 20% (school mask 126), Shield Wall all of it (127). Read on the spell and the spells it triggers."""
    rows = _filtered_rows("SpellEffect", "SpellID", spell_id)
    cuts = [int(r.get("EffectMiscValue_0") or 0) for r in rows
            if r.get("EffectAura") == str(AURA_MOD_DAMAGE_PERCENT_TAKEN) and float(r.get("EffectBasePointsF") or 0) < 0]
    if cuts:
        return all(m and not m & PHYSICAL for m in cuts)
    if depth:
        return any(magic_only(int(r["EffectTriggerSpell"]), depth - 1) for r in rows
                   if r.get("Effect") == "64" and int(r.get("EffectTriggerSpell") or 0))
    return False


RAID_EFFECTS = {"10", "136", "28"}  # heal, heal a share of health, summon (a totem: Spirit Link, Healing Tide)
RAID_AURAS = {"8", "69", "87", "23", "108"}  # periodic heal, absorb, damage taken, periodic trigger, spell modifier


def raid_kind(spell_id: int, depth: int = 1) -> bool:
    """A button that heals, shields or cuts the raid's damage, by the game data: Spirit Link Totem (a summon, -% damage
    taken), Tranquility, Rewind, Apotheosis; not Innervate (mana regeneration and haste), whose presses in a hit say
    nothing of it."""
    rows = _filtered_rows("SpellEffect", "SpellID", spell_id)
    if any(r.get("Effect") in RAID_EFFECTS or r.get("EffectAura") in RAID_AURAS for r in rows):
        return True
    return bool(depth) and any(raid_kind(int(r["EffectTriggerSpell"]), depth - 1) for r in rows
                               if int(r.get("EffectTriggerSpell") or 0))
