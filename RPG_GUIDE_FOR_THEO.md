# After Hours RPG — The Complete Guide

Everything in the RPG as it stands now: every system, every number, and how they fit together. Written for Theo, who co-tests and rebalances. If a number here ever disagrees with the live bot, the bot wins and this doc gets fixed.

The RPG is a sealed add-on inside the After Hours bot. It has its own characters, levels, shops and battles, and touches the rest of the bot through exactly one surface: the shared AHC wallet. It is single-player (your main character plus recruited companions); the leaderboard is the only cross-player surface. Every command exists as a slash command and as an `ahc rpg ...` prefix mirror.

---

## 1. Starting out

`/rpg start` creates your main character. Three classes:

| Class | HP | ATK | DEF | SPD | CRIT |
|---|---|---|---|---|---|
| Warrior | 120 | 14 | 10 | 6 | 5% |
| Assassin | 90 | 18 | 6 | 12 | 20% |
| Mage | 85 | 17 | 5 | 9 | 8% |

The Mage is the party's healer. There is no Priest class, on purpose. Your main character is always in the party.

Character level is separate from the bot's user level. **Cap is 50.**

- EXP to next level: `100 + 45L + 5L²` (level 1 needs 150, level 49 needs over 14,000).
- Stat growth per level, as a percent of base: HP +8, ATK +6, DEF +5, SPD +2, CRIT +0.1. A level 50 character is roughly 4 to 5 times its level 1 self.
- **Leveling up fully heals that character.**
- Out of combat, characters regenerate **5% of max HP per minute** (about 20 minutes from near-death to full). HP carries between fights, so going in hurt is a real risk.
- Potions heal outside the grind loop too (`/rpg use`).

## 2. Your profile, and how it gets flashier

`/rpg profile` is your adventure screen: class sprite in the top corner, a status block (HP and XP as bars, ATK / DEF / SPD / CRIT in one row), your party with HP bars, and your wallet.

The screen itself levels up with your main character. The higher the level, the flashier the profile:

| Main level | Rank name | What changes |
|---|---|---|
| 1–9 | Novice | The clean base screen |
| 10–19 | Adventurer | The embed bar turns steel blue |
| 20–29 | Veteran | Violet bar, finer glyphs, sprite gets a silver frame |
| 30–39 | Elite | Bronze bar, and a **PWR** line appears in the status block (one number for total strength: ATK + DEF + SPD + CRIT×5 + HP÷10) |
| 40–49 | Master | Gold bar and headers, sprite gets a gold frame |
| 50 | Legend | Bright gold, and the footer becomes a MAX LEVEL · LEGEND banner |

Your rank name always shows next to your level, so the climb is visible in any screenshot.

## 3. Party and recruitment

Party of 3: your main plus 2 recruited companions.

- **Slot 2 unlocks at main level 20. Slot 3 at main level 40.**
- `/rpg party` picks who fills the unlocked slots from your roster.
- Recruitment (`/rpg recruit`) is a pull system: **1,000 AHC per pull**.
- Rarity odds: Common 55%, Uncommon 28%, Rare 12%, Epic 4%, Legendary 1%.
- **Pity: a Rare-or-better is guaranteed within 10 pulls.**
- A duplicate character converts into EXP for that character, so no pull is ever wasted.
- Rarity raises a character's base stats; class decides the shape (see the table above).

## 4. Quests

`/rpg quest <rank>` sends your party on an auto-battle against enemies of that rank. The ladder:

| Rank | Levels | Enemies | Pay (AHC) | EXP | Cooldown |
|---|---|---|---|---|---|
| E | 1–5 | 1–2 | 100–500 | 40 | 5 min |
| D | 6–10 | 1–2 | 550–1,000 | 90 | 10 min |
| C | 11–15 | 2 | 1,200–3,000 | 180 | 20 min |
| B | 16–22 | 2 | 3,500–8,000 | 320 | 30 min |
| A | 23–30 | 2–3 | 10,000–25,000 | 550 | 1 hour |
| S | 31–40 | 2–3 | 50,000–150,000 | 900 | 2 hours |
| S+ | 41–50 | 1 (the dragon) | 500,000–1,000,000 | 1,500 | 24 hours |

- The pay band is rolled per clear, then the daily market index applies on top (see section 8).
- A rank unlocks when your main is in its level band **and** you have beaten the previous rank's boss.
- **Defeat:** no AHC, 25% of the EXP as consolation, and the cooldown is cut in half so you can retry sooner. Kills and HP damage from the fight still count.
- Enemy strength comes from 8 fixed templates (HP/ATK 30/5 up to 800/70 for the dragon slot); each rank draws from its own slice of the templates.

### 4.1 The fortune die (read this one twice)

Winning the fight is not always the same as clearing the quest. Every quest clear also has to survive a **hidden six-sided die roll**. This is deliberate: it is the D&D rule. No matter how strong you are, if the die flops, you flop too.

How it works:

1. Your party's strength is compared to the enemy party's strength. Strength (called power) is `ATK×5 + DEF×3 + SPD + HP÷10`, summed over the whole side.
2. The matchup sets how many faces of the die are yours:

| Matchup (your power ÷ enemy power) | Faces you win on |
|---|---|
| 1.5x or more (dominant) | 5 of 6 |
| 0.9x to 1.5x (even match) | 4 of 6 |
| 0.6x to 0.9x (stretched) | 3 of 6 |
| Under 0.6x (outmatched) | 2 of 6 |

3. Roll inside your faces, the clear sticks. Roll outside them, **the fight turns**: the report shows the party driven back at the brink, and the quest pays out exactly like a defeat (halved cooldown, 25% consolation EXP, no AHC). Kills and HP from the fight still count.
4. **Persistence pays.** Every defeat at a rank, whether you lost the fight or the die turned it, adds **+1 face** to your next roll at that rank. The faces cap at 6, which is a guaranteed clear. An outmatched party is guaranteed by its 5th attempt at the latest, an even party by its 3rd. A clear resets that rank's streak back to zero.
5. The die only gates fights you **won**. If your party gets wiped on stats, the die never gets a say.
6. **Boss fights never roll the die.** Bosses are pure stat fights, start to finish (next section).

What this means for balance: quests always carry risk, even hard overleveled ones (a dominant party still turns 1 time in 6 before the streak builds), and nobody is ever hard-walled by a quest, because attempts literally get luckier until the clear is forced.

## 5. How a battle actually runs

- Battles are **instant auto-battles**. No per-attack input; the fight resolves as one calculation and posts a summary: what happened (key events), rounds, party HP after, rewards.
- Turn order is by SPD, highest first. Crits roll per attack from each combatant's CRIT.
- The Mage heals the most-hurt ally instead of attacking when someone is low.
- Warriors can guard allies; effects like stun, silence and charm exist on the boss layer.
- **Round cap: 100.** If neither side has fallen by then, the side with the higher remaining HP percentage wins. A wall you cannot out-damage beats you there even if nobody died.
- Bosses are built on an **effect-hook system**: checkpoints inside the engine where special rules step in (damage reflect, life drain, magic cancel, second phases, and more). The S+ dragon carries 6 effects. Boss difficulty is mechanics, not just bigger numbers.

## 6. Bosses and titles

`/rpg boss` shows the board; one attempt per boss per day (24 hours from the attempt). Beating a rank's boss opens the next rank. Each boss grants a title on kill:

| Rank | Boss | Title |
|---|---|---|
| E | King Slime | Slimebane |
| D | Goblin Warlord | Goblin Scourge |
| C | Skeleton Captain | Bonebreaker |
| B | Orc War Chief | Orcslayer |
| A | Fallen Paladin | Knight's End |
| S | Elder Wyvern | Wyvern Hunter |
| S+ | Ancient Dragon | Dragonslayer |

- A boss kill pays its rank's band (scaled by the market) and double that rank's quest EXP.
- You wear **one title at a time** (`/rpg titles`). Titles below S are cosmetic. **The S-tier title gives +5% to all stats while worn.** Every title also grants a matching Discord role.
- During the undead month (batch 3, section 7) the board also carries a special boss, **the Archivist**, a top-tier undead encounter that needs S-rank unlocked.

## 7. The monthly monster rotation

The 8 enemy templates never change stats. Every month they reskin: new races and names on the same numbers, so balance is stable and kills are counted per template, never per skin. A reskin never resets anyone's progress.

| Month | Batch | The eight, weakest to strongest |
|---|---|---|
| 1 | Default | Slime, Wild Goblin, Forest Wolf, Goblin Warrior, Skeleton Soldier, Orc Berserker, Dark Knight, Ancient Dragon |
| 2 | Mutated & Demons | Acid Ooze, Imp, Hellhound, Mutated Brute, Plague Revenant, Demon Marauder, Demon Knight, Pit Dragon |
| 3 | Undead | Zombie, Ghoul, Undead Wolf, Skeleton Warrior, Wraith Soldier, Revenant Berserker, Death Knight, Bone Dragon |
| 4 | Wilds | Vine Ooze, Feral Goblin, Sabertooth, Headhunter, Stone Golem, Dire Bear, Beastlord, Forest Dragon |
| 5 | Ancient Constructs | Oil Slime, Scrap Imp, Scrap Hound, Forge Guard, Rune Golem, Siege Golem, Clockwork Knight, Mecha Dragon |
| 6 | Abyss | Void Ooze, Void Imp, Shadow Wolf, Void Cultist, Void Revenant, Abyss Berserker, Void Knight, Void Dragon |

After month 6 the cycle repeats, or new batches get authored. Every month's strongest slot counts as the dragon for S+ purposes.

## 8. Shops and the daily market

`/rpg shop` opens on **Marlow's General Store**: accessories and consumables (potions). The **Forge** button walks you to **Bram's Forge**: weapons and armor. The button then reads **Shopkeeper** and walks you back. One vendor on screen at a time, his portrait in the corner, and the Buy list only ever shows the wares of the shop you are standing in.

- **Daily market:** each category (Weapons, Armor, Accessories, Consumables) gets a multiplier for the day, swinging about **0.7x to 1.5x**, seeded by the date so a restart can never reroll it. The board at the top of the shop shows today's rates.
- Gear prices move with their category. Quest payouts move with the **market index**, the average of the four categories. High market day is grind day; low market day is buy day.
- The gear ladder (base prices, before the market): swords from Wooden (+5 ATK, 100) through Iron, Steel and Knight's Sword up to Dragonbone Blade (+55 ATK, 3,500); armor from Cloth (+3 DEF, 100) up to Dragonscale (+40 DEF, 3,500); accessories like the Copper Ring (+3 ATK), Vitality Pendant (+50 HP) and Lucky Charm (+2% CRIT); and three potions, from a small heal to a full restore.
- **All RPG gear is soulbound.** It cannot be traded; the trading system refuses it.
- The vendors talk. Their lines change with the market, and with how much you have bought from them over your lifetime. Some of it is just flavor. Probably.

## 9. Leaderboard

`/rpg leaderboard` ranks the server by main character. It is the only place players compare directly; there is no PvP and no co-op.

## 10. Every command

| Command | What it does |
|---|---|
| `/rpg start` | Create your main character (class buttons), or see your profile |
| `/rpg profile` | Adventure screen: status, party, wallet |
| `/rpg characters` | Your whole roster with levels, rarity and gear |
| `/rpg party` | See and set who fills your party slots |
| `/rpg recruit` | Pull a character (1,000 AHC, pity shown) |
| `/rpg quest <rank>` | Run a quest of that rank |
| `/rpg boss` | The boss board; `/rpg boss <name>` fights one |
| `/rpg shop` | Marlow's store, with the Forge button to Bram's |
| `/rpg equip` / `/rpg unequip` | Move gear on and off your characters |
| `/rpg use` | Use a potion or consumable |
| `/rpg titles` | Your titles; wear one |
| `/rpg leaderboard` | Server rankings by main character |

Owner-only test tools (Grimm's account only, temporary, deleted before launch): `/rpg testreq` (the full requirement sheet), `/rpg testbatch <0-6>` (pin the monster rotation), `/rpg testmax [level]` (jump the main character to a level to preview the profile tiers).

## 11. Not in yet

- Enemy sprites in battle reports, including a corpse sprite on victory. Portraits exist for the vendors and class sprites for profiles; battle art is still to come.
- Animated battle replays. Battles are instant summaries for now; replays are planned boss-first.
- RPG achievements hooked into the bot's achievements system.

---

*Balance questions and tuning calls are Theo's department after live play. The fortune die math in 4.1 is exact; if it ever feels wrong in practice, that section is the one to argue with.*
