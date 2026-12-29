# Changelog

What changes for the players, release by release. Fixes and features land under "Unreleased" as they are done;
the weekly release (Tuesday) publishes that section as its patch notes (`python tools/release.py next --weekly`).

## Unreleased

- "Your rotation, spell by spell" now reads your whole night on a boss, for every spec, and compares it with the best players of your spec who play your hero talents (15 at most, near the top of the rankings, never the whole ladder): the resource you sit on, the spells you never press, the cooldowns you press later than they do in a phase, your DoTs and the time you spend casting. Five points at most, each with a link to the pull that shows it best.
- Each point is tested on your character when the sim can: their way against yours, "+3% in the sim" or "no gain". Damage cooldowns are tested on the boss's own damage window once the boss is prepared.
- A cooldown you hold for a phase like the best players do is no longer counted as missed.
- The next night on the same boss shows what changed since the last one.
- "Live, during the raid": after each pull, two points at most for the next one.
- Tanks also see the big hits they take without a defensive, and healers their cooldowns against the raid's big damage and the mana they have left. Healing done is never held against you.
- SimulationCraft now updates by itself: after each game patch, else once a week. Until now it stayed as it was on the day you installed the app, so your class was simmed as it was back then. It never changes in the middle of a prep.
- A new install works again: when the game data site lacks a table for the latest game patch, the previous patch's is used (most tools stopped with "HTTP Error 400").
- An item too new for SimulationCraft no longer stops the rotation tool: it is simmed without it, and says so.

## 0.8.32 (2026-12-09)

- The tools that name spells (talents, rotation, the sheet's builds) no longer stop with "HTTP Error 400" when the game data site cannot serve a table after a game patch: the last copy is kept until it can.

## 0.8.31 (2026-11-16)

- "Are you assigned to something?" lists only what you choose to do: the soaks (found by the mark the game
  puts on whoever soaked) and the kicks; what the boss targets you with (Dreadmarch, Venomfang) is gone. A soak has a box
  per time: tick the ones your group takes (Guillotine's groups take turns), the sim moves you only then and the
  cooldown plan knows you are free at the others.
- A sheet's "Edit & re-run" link is now "Prepare again".
- The fight tab is redone: the whole pull on one screen, a lane per spell of yours with bars as long as they last,
  the adds you kill, then only the boss spells that concern you (one you answer, one the top players move for, a small
  runner on its icon, one that may target you, one the journal names); a sentence on top says when you burst. Below: where your plan and the top players differ, and the
  MRT note. Following the pull live is one button (L): a big clock, what to press now, what comes next.
- Gear, without a boss: a new "1 · 2 · 3+" target choice answers for each target count at once, a card each: the
  talents to play (yours, SimulationCraft's, or the top players' builds on the bosses you prepared, taken only beyond
  the noise) and the set from your bags and vault with those talents, only what changes from what you wear (#43).
- The tools have their own place in the side bar and read better: each form beside what it gives and how long it takes, only the choices that count (a training dummy's targets hide once a boss is picked), "Prepare <boss> →" when the boss has no sheet yet; renamed for what they answer (Should you switch spec?, Best talents for this boss, What the deaths cost...). The Gear result says what each item replaces and shows its other sets and drops without folds.
- Tool results read at a glance: two pulls played with other talents say so first, the raid night numbers its pulls
  and marks each one's first death, a long build is two columns (take, drop) with its Copy button on top, enchants
  within the noise are muted, and nothing hides behind a click any more.
- The prep sheet is cleaner and says each thing once: Dig deeper is less than half as long (your raid's night and
  best pull as one line each, linked to their tools; no repeats of the other tabs), "keep yours" gear and talents show
  the closest three, the boss's defensives are grouped by the ability they answer, and every tab's headings match.
- The main pages are tidier: the home board only rings a boss green when it is ready in the difficulty you picked, your
  last raid sits beside "Prepare a boss", and only your own sheets light up "to redo"; Raid lead turns a boss with
  nothing to change into one line and counts players to retalent; Reclear says what your best clean pull did better;
  Characters puts the export's age on its update button; Settings says whether you read Warcraft Logs with a key or
  your account.
- Your class's other specs with your items: a spec that cannot fight with your main hand (an Outlaw with your Subtlety daggers: -58%) is now simmed with the main hand its top players use, at your weapon's item level, and says so under its tile.
- The sheet no longer contradicts itself: the boss's casts at the same times on every tab, the add counts of the same kill, one noise threshold said everywhere ("+0.56%, under the ±0.58% noise"), only the cooldown plan the fight tab plays can be copied, and a unit whose cast you kick says "kick its cast, don't kill it".

## 0.8.30 (2026-11-12)

- After an update, the app opens again by itself (it closed and stayed closed).
- A boss's page is now a short guide alone on the page, in large: your raid's log (your last guild raid already
  filled in), what you are assigned to (when the logs know this boss), then prepare. No goal to pick: your raid's log
  decides between the boss and the adds. The boss's abilities and your own plan are one link away.
- "What this fight demands", on the What to change tab, read first from the game data, before any log: the shields
  to break (an absorb an enemy puts on itself, within the cast it comes under: Veil of Twilight within Eternal
  Nightfall's 17 s), the units to kill to reach the boss (Echo of Jawae), the damage amps, the adds a spell brings,
  with Blizzard's own warning severity. The logs only place them in the fight and say how fast the top raids break a
  shield and its size. With other specs ticked, each one's damage in each of them against yours (Twin Fangs mythic:
  Outlaw +16% on the whole fight, Subtlety the best on the Spawn of Vexhul).
- The guide asks which specs of your class you would play on this boss: a box per damage spec, yours ticked. Only
  the ones you tick are simmed (in your items and in the top players'); none ticked, no spec comparison (faster).
- The prep no longer sims what the boss drops for you (faster; the Gear tool still says what to farm).
- Faster preps: Top Gear and the cooldown plan race their candidates (all at a coarse precision, then only the
  ones still in the running at the full one), the movement calibration and the cooldown plan's final check need a quarter of their sims.
- The time a prep takes is predicted better: a boss you never prepared is no longer predicted from the preps that
  reused their sims (it said 6 min for 12), and every step counts.
- "Your last raid" reads only your guild's raids: a pick-up raid's log is no longer analysed at launch.

## 0.8.29 (2026-11-12)

- The opener reads as a guide writes it: what you cast before the pull, then your presses in order, numbered, to
  your last big cooldown (framed: a long cooldown from the game data, your potion, your items; no more Shuriken
  Storm among them), then "your rotation".
- Each stage of the fight tab is a small strip instead of a sentence: the moves as bars, the add waves (their count
  on the icon) and boss units at their time, Bloodlust and the boss's immunity as bands, each one's words on hover.
- The opener says what a guide adds: the shards (combo points, holy power...) you hold on a spender's or a big
  cooldown's icon, what of yours is up under a big cooldown (the Tyrant: your Imp Lord and Dreadstalkers), and what
  the sim presses more inside your cooldowns and between them (#41).
- Raid lead: change your roster on the page. Add a player who was not in the log, set a player's spec (their
  talents then count as unknown), or paste another log's link to read its roster; a click still benches (#42).
- A bug report's log no longer fills up with the download's progress lines.

## 0.8.28 (2026-10-25)

- The opener lists your presses only: a Frost Mage's Frozen Orb and Flurry bolts (which SimC schedules like casts)
  no longer show as dozens of orbs on a one-minute cooldown. (#40)
- The opener is a timeline now, at the top of the fight tab: what you cast before the pull, your cooldowns on their
  own lane, your rotation under them, each icon at its time on a 40-second axis, Bloodlust as a band.

## 0.8.27 (2026-10-25)

- Settings, "Send a summary of each run" (off unless you turn it on): at the end of each prep or tool run, the app
  sends the maintainers how long each step took and the error if it failed, with your computer's CPU and memory; no
  character, guild, log or file name. It tells us what is slow or broken on players' computers.

## 0.8.26 (2026-10-25)

- The Gear tool tries every crafted piece your spec can wear in every slot, each in every Thalassian Missive (the
  stat pair read from the game data), and your own crafted pieces remade with each other missive: the item says
  which missive to craft ("craft, Crit/Mastery", "recraft, Haste/Versatility").
- The Gear tool's "Thorough" depth: more items kept per slot, up to 20,000 sets, the best ones simmed again at a fine
  error, then every swap tried from the best set until none gains (up to an hour on a desktop).

## 0.8.25 (2026-10-24)

- The fight tab shows the opener: every cast of the first 40 seconds in order, as SimulationCraft plays your plan,
  each with its icon and time (and whether Bloodlust goes out at the pull). (#39)
- Your class's other specs are compared with your own items: each spec's best set from your bags (the items of its
  main stat), against you as you are; the top players' set at 334 stays on the tile's hover as the ceiling. (#35)
- New "Gear" tool, in the side bar: paste a /simc (or use your character), pick a fight (a training dummy with 1 to 8
  targets and 3, 5 or 7 minutes, or a boss you prepared: its real fight), and it tells you what to equip from your
  bags and vault (with the crafted pieces the top players of your spec wear, at your crafts' stats), which of the
  enchants and gems they wear to change, then which drops of that boss (or the whole raid) to farm, ranked by their
  gain on top of that set. Top Gear gets the same dummy options and the paste box.
- When Warcraft Logs is down, a prep no longer waits out every retry on each kill (it once took 55 min for one
  step): it stops that step with one line and reads the rest on a later prep. (#36)
- When the hour's Warcraft Logs quota runs out, the optional steps (who handles each mechanic, the raids' Bloodlust)
  no longer wait up to an hour for it: they stop, the prep finishes, and the rest is read on the next prep. (#34)
- A character whose /simc export is a week old or more shows its age, on the home page, on its card and on its
  picture in the side bar, with a link to update it. (#32)
- A prep done while you play: its notification now waits in the Windows notification center until you come back
  (Windows holds notifications back during a game), and the app's taskbar button lights up. (#33)
- Less to read, more to see: the healer and tank sheets show the big hits as a table with spell icons and size bars,
  shorter cards with one legend, and the other healers' answers as one table; the home page shows every sheet in
  one table (a spec a row, a boss a column); the goal choices carry an icon, and the raid lead page says the
  tanks and healers once, beside the roster. The DPS sheet's other talent builds of the top players say "other
  build · N talents apart" instead of listing 40 talents; its plans keep the MRT note and the NSRT copy button
  without the play-by-play table; the settings' help lines show on hover.
- More to see on the sheets: the healer chart draws a lane for each of your long cooldowns and trinkets, fainter
  where fewer top players press it; Your job on the DPS fight tab reads as time chips and badges (pre-pull, ⟲ a
  cadence, 🛡 a defensive, the boss immune); the boss tab's assignments and mechanics as chips (players hit, your
  odds, movement), each sentence on hover; Dig deeper's numbers as tiles. The healer and tank charts now draw
  every press (fainter where fewer top players press it, two rhythms as two lanes, Stasis's stores and releases),
  so the cooldown cards keep only what the chart cannot say (a press tied to a hit, "or", varying); each journal
  stage draws the boss's casts on a strip; the journal reads in two columns on a wide screen; talent builds
  within the sims' noise of yours are dimmed.
- Talents to take or drop no longer ask you to change a button the sim's rotation never presses (Purge, Tremor
  Totem, Blind, Tranquilizing Shot): they are set apart, in grey, as your choice, on the sheet and on the raid lead
  page.
- The boss pages open on the fight as one strip: the add waves with their count, the boss away, your moves and
  Bloodlust, on a timeline of the kill.
- The boss pages tell the Encounter Journal's words only for the abilities it flags for your role; the others keep
  their name, icon, tags and times, the name a Wowhead link to read them.
- What a boss drops for you is valued at the item level it can reach: at most 321 on heroic (the Hero track's top),
  334 on mythic, not at your own gear's level when it is higher.
- Best gear from your bags no longer drops a dual-wielder's off-hand weapon: a Rogue's sets all simmed one-handed
  (about -54%). A set list where everything loses more than 5% now says it is a failed sim.
- The fight tab says how many adds come as the logs count them (Nek'zali's 6, then 14 Restless Amani), not the
  sim's own scaled number (2, then 4).
- What a boss drops for you no longer lists items of another spec's main stat (an agility or strength weapon on an
  Elemental Shaman's sheet, at -17%).
- A cooldown plan whose small gain turns into a loss on a slower kill is no longer what the fight tab plays: it
  plays SimC's default list (Dig deeper still shows the plan and its checks).
- With your raid: when your character is in the raid's log as another spec (your alt), it is swapped for the one
  you prepare, never counted twice.
- Your class's other specs, when you pad the adds: the tiles compare total damage, as their heading says (they
  showed the boss-damage gap: Enhancement -12% for +4% in total).
- When your raid's log has you on another spec or another character, the sheet says so with a badge, reads you with
  the spec you prepare, and stands in for you at your raid's median damage dealer (not its fourth best).
- A defensive is never moved later than the top players press it (a Feint ran out before the hit it was for).
- A cooldown plan not robust enough to be played keeps its own MRT note and NSRT times on its card; gear and drops
  inside the sims' noise are no longer coloured as gains.
- Times read the same everywhere (cut to the second, as the MRT timers), and durations match the times shown.
