# What a Warcraft Logs log says about a player's resources

Measured 2026-12-27 on one well ranked mythic kill per spec (26 damage specs, one tank, one healer). It is about the
format of the data, not about how anyone plays. Used by `paf.topplay`.

## Where a resource is written

- A cast event (`dataType:Casts`, `includeResources:true`) carries `classResources`: type, amount **before** the cost,
  max, and `cost` on a spell that pays. A spec with two resources shows the second one only on the casts that pay it
  (combo points on a finisher, holy power on Final Verdict): reading the first entry alone misses it.
- `dataType:Resources` lists the gains: `resourceChange`, `waste`, the ability that gave it.
- `fake: true` marks a second copy of a press (Mutilate's off-hand): it is not a cast.
- An automatic trigger can be logged as a cast or only as a gain (Thistle Tea: both exist among top players).

## Units

| Resource (type) | Unit in the log | Gains logged |
|---|---|---|
| combo points (4), holy power (9), chi (12) | points | yes, in points |
| soul shards (7) | tenths on casts | whole shards; Destruction's fragments are not logged |
| runes (5), essence (19) | points | only the extra ones, not the passive regeneration |
| arcane charges (16) | not on casts | yes |
| rage (1), runic power (6), astral power (8) | tenths on casts | whole points |
| insanity (13) | hundredths on casts | whole points |
| energy (3), focus (2), fury (17), maelstrom (11) | points | yes; passive regeneration is not logged |

## Points between two spenders, rebuilt (last amount - cost + gains) against the next logged amount

| Spec | Same |
|---|---|
| Rogue (the three specs), Feral, Affliction, Demonology | all |
| Retribution | 161 of 162 |
| Windwalker | 67 of 168 |
| Destruction | 45 of 138 |
| Death Knight (runes) | 29 to 31 % |
| Evoker (essence) | none |

So the code checks the rebuilt amount against the log at each run, and only then says what is pressed at N points.
Otherwise it keeps what is logged: the amount when a spender is pressed. Enhancement (Maelstrom Weapon), Fire and Frost
Mage keep their resource in buffs: nothing about it here.

## Cost

About 3 points for the casts with resources and 1 for each other read (gains, damage, debuffs, buffs, deaths): 10 points
a player. 15 top players: about 150. The quota is 3,600 an hour.
