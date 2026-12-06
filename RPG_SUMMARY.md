# After Hours RPG — Build Summary (Phase 6)

Everything that was added to the bot, the specs it was built from, what was followed, what was changed, and what is deferred. Committed as `3878dae` (plus follow-ups `300d2d8`, `16c9974`) on master. **646 automated checks, all green** (547 pre-existing + 99 new RPG checks in `tools/test_rpg.py`). Not yet deployed — deployment is a separate step.

---

## 1. What was added

A complete OwO-style character RPG as a **sealed add-on** inside the existing bot:

- New cog `cogs/rpg.py` — the `/rpg` command group (15 commands) plus `ahc rpg …` prefix mirrors.
- New logic module `core/rpg.py` — levels, growth, market, rotation, recruitment, titles data.
- New battle engine `core/rpg_battle.py` — instant auto-battles with an effect-hook system.
- 9 new `rpg_*` tables in `core/db.py`. The RPG is guild-scoped and touches the rest of the bot through exactly one surface: the shared AHC wallet. It can be ripped out without breaking the economy bot.
- RPG gear lives in the shared item registry (`core/items.py`) with a `tradeable: False` flag; `cogs/trading.py` refuses soulbound items.

## 2. Systems and how they work

### Characters and classes
- `/rpg start` creates the player's main character, one of 3 classes from the plan: **Warrior, Assassin, Mage**. The Mage is the party's healer (there is no Priest class, by design decision).
- Character level is separate from the existing bot user level. Cap **50**.
- EXP to next level: `100 + 45L + 5L²`. Stat growth per level, as a percent of base: HP +8, ATK +6, DEF +5, SPD +2, CRIT +0.1 (a level 50 character is roughly 4–5x its level 1 self).
- Leveling up fully heals that character. Out of combat, characters regenerate **5% of max HP per minute** (about 20 minutes from near-death to full).

### Party and recruitment
- Party of 3: the main character plus 2 recruited companions. **Slot 2 unlocks at main level 20, slot 3 at level 40.**
- Recruitment is a pull system: **1,000 AHC per pull**. Rarity odds: Common 55%, Uncommon 28%, Rare 12%, Epic 4%, Legendary 1%. **Pity: a Rare-or-better is guaranteed within 10 pulls.** Duplicate characters convert into EXP for that character.
- Players pick who fills the unlocked slots from their roster (`/rpg party`).

### Quests and ranks
- Rank ladder exactly as the plan: **E, D, C, B, A, S, S+**, with the plan's level bands: E 1–5, D 6–10, C 11–15, B 16–22, A 23–30, S 31–40, S+ 41–50. A rank's boss must be beaten to open the next rank.
- Payouts (AHC, rolled inside the band, then the daily market multiplier applies on top):
  E 100–500 · D 550–1,000 · C 1,200–3,000 · B 3,500–8,000 · A 10,000–25,000 · S 50,000–150,000 · S+ 500,000–1,000,000 (the dragon quest).
- Quest EXP: E 40, D 90, C 180, B 320, A 550, S 900, S+ 1,500.
- Cooldowns: E 5m, D 10m, C 20m, B 30m, A 1h, S 2h. Bosses and the dragon: once per 24h from the attempt.
- Defeat still consumes the attempt but halves the cooldown and pays 25% of the clear EXP as consolation. No AHC on a loss.
- Encounter sizes scale with rank: E/D 1–2 enemies, C/B 2, A/S 2–3, bosses always solo.

### The battle engine
- Battles are **instant auto-battles**: no per-attack player input, the fight resolves as one calculation and posts a concise summary with the defeated enemy shown.
- The engine is built on **effect hooks**: 8 checkpoints inside the fight (turn start, attack declared, damage landing, spell cast, attack landed, HP threshold crossed, phase change, fight end) where special rules can step in. Bosses are built from hooks, not bigger numbers.
- **Turn cap: 100 turns.** If neither side falls, the side with the higher remaining HP percentage wins.
- The S+ dragon carries **6 special effects**: Magic Cancel, Damage Reflect, Life Drain, Stun (breath), HP Inflation, and a Second Phase (its damage multiplier lives inside phase 2).

### Enemies and the monthly rotation
- 8 stat templates (HP/ATK): T1 30/5, T2 50/8, T3 75/12, T4 110/16, T5 150/20, T6 220/30, T7 350/45, T8 800/70 (the dragon slot). Template DEF: 0, 2, 3, 5, 8, 12, 18, 25.
- **Every month the monsters reskin** onto the same 8 templates: new races, names and (when art exists) sprites. Stats and balance never change. Kills are counted per template slot, never per skin, so a reskin never resets anyone's progress.
- The six batches: Month 1 Default (Slime, Wild Goblin, Forest Wolf, Goblin Warrior, Skeleton Soldier, Orc Berserker, Dark Knight, Ancient Dragon) · Month 2 Mutated & Demons (Acid Ooze, Imp, Hellhound, Mutated Brute, Plague Revenant, Demon Marauder, Demon Knight, Pit Dragon) · Month 3 Undead (Zombie, Ghoul, Undead Wolf, Skeleton Warrior, Wraith Soldier, Revenant Berserker, Death Knight, Bone Dragon) · Month 4 Wilds (Vine Ooze, Feral Goblin, Sabertooth, Headhunter, Stone Golem, Dire Bear, Beastlord, Forest Dragon) · Month 5 Ancient Constructs (Oil Slime, Scrap Imp, Scrap Hound, Forge Guard, Rune Golem, Siege Golem, Clockwork Knight, Mecha Dragon) · Month 6 Abyss (Void Ooze, Void Imp, Shadow Wolf, Void Cultist, Void Revenant, Abyss Berserker, Void Knight, Void Dragon). After month 6 the cycle repeats or new batches get authored. Every month's T8 counts as the dragon.

### Bosses and titles
- One boss per tier, each with a title for whoever kills it:
  E King Slime "Slimebane" · D Goblin Warlord "Goblin Scourge" · C Skeleton Captain "Bonebreaker" · B Orc War Chief "Orcslayer" · A Fallen Paladin "Knight's End" · S Elder Wyvern "Wyvern Hunter" · S+ Ancient Dragon "Dragonslayer".
- The undead rotation also carries a special boss encounter, **the Archivist** (T7 class, needs S-rank unlocked).
- Titles: a player wears **one title at a time** (changeable anytime outside battle). Titles below S are cosmetic. **The S-tier title gives +5% to all stats while worn.** Every title also grants a matching **Discord role** (same pattern the bot already uses for level roles).

### The shop and the daily market
- `/rpg shop` is one message: a market board on top, then two vendor sections, then the player's balance. The shopkeeper (Marlow) fronts potions and sundries; the blacksmith (Bram) fronts weapons and armor. Both sell from the shared catalogue behind the counter, and both have flavor dialogue that changes as a player's lifetime purchases with them grow.
- **Daily market:** four category multipliers (Weapons, Armor, Accessories, Consumables), rolled from the date so restarts can never reroll mid-day, swinging roughly **0.7x–1.5x**. Prices shown are base price struck through next to today's price. Quest payouts use one global index: the average of the four categories. High market day = grind day; low market day = buy day.
- Gear ladder follows the plan (swords +5 ATK at 100 AHC up to +55, armor, Copper Ring +3 ATK, Vitality Pendant +50 HP, Lucky Charm +2% CRIT, 3 potions), priced off the base catalogue and moved by the market. All RPG gear is **soulbound** (non-tradeable).

### Leaderboard
- `/rpg leaderboard` ranks players by their main character. It is the only cross-player surface; the RPG is otherwise single-player (your main character + your recruited companions, no co-op or PvP).

## 3. Every command

| Command | What it does |
|---|---|
| `/rpg start` | Create your main character (class buttons) or see your profile |
| `/rpg profile` | Your main character, party and wallet in one embed |
| `/rpg characters` | Every character you have recruited, with levels and rarity |
| `/rpg party` | See and set who fills your unlocked party slots |
| `/rpg recruit` | Pull a new character (1,000 AHC, pity counter shown) |
| `/rpg quest <rank>` | Take a guild quest of that rank and auto-battle it |
| `/rpg boss` | The boss board, or `/rpg boss <name>` to fight one |
| `/rpg shop` | The shop: market board, both vendors, buy buttons |
| `/rpg equip` | Equip a gear item on one of your characters |
| `/rpg unequip` | Take a worn item back into your pack |
| `/rpg use` | Use a potion or other consumable from your pack |
| `/rpg titles` | Your earned titles; wear one |
| `/rpg leaderboard` | Top main characters in the server |
| `/rpg testreq` | TEMPORARY owner-only test tool: the full requirement sheet (slots, ranks, bosses, recruitment, titles) |
| `/rpg testbatch <0–6>` | TEMPORARY owner-only test tool: pin the monster rotation to a batch (0 = back to automatic) |

Every `/rpg` command also has an `ahc rpg …` prefix mirror, matching the bot's existing dual interface. The two test tools are gated to the configured test owner (by user ID **or** username) or the bot's application owner, live in one clearly fenced block at the end of `cogs/rpg.py`, and are built to be deleted in one cut before launch.

## 4. Specs we followed

- The customer plan's game format, taken as-is: 3 classes, party of 3, rarity Common→Legendary, rank ladder E→S+ with the plan's exact level bands, level cap 50, auto-battles with concise results (no manual per-attack play), AHC as the currency, the plan's gear ladder and prices as the base catalogue.
- The add-on stays sealed: own cog, own tables, only the wallet is shared; it reuses the existing shop catalogue, trading and role systems instead of rebuilding them, and follows the bot's slash-first + prefix-mirror interface.
- Party slots earned by leveling, at 20 and 40. Mage does the healing, no fourth class.
- Payout ladder anchored at E 100–500, D 550–1,000, S+ 500,000–1,000,000, interpolated between.
- Daily market inside the RPG, date-seeded, capped swing, moving both gear prices and quest payouts.
- Boss special effects as build checks on engine hooks, with a hard cap of 6 effects on the dragon.
- Monthly monster rotation on fixed stat templates; titles per boss kill with the S-tier title carrying a stat buff; titles grant Discord roles; boss clears are server moments, not private results.
- Shop presentation follows the approved mock: banner art, market board first, two named vendors, struck-through base prices, balance footer, Buy / Forge / Inventory / Leave buttons.

## 5. Specs we changed, and why

- **Gear is sold only in `/rpg shop`, not the general `/buy`.** The plan audit said reuse `/buy`, but `/buy` has a fixed price and would bypass the daily market in the approved shop design. Gear still lives in the shared registry and catalogue; `/buy` points players to the RPG shop for it.
- **Boss cooldown is 24h from the attempt**, not a calendar-day reset (spec was silent; attempt-based is harder to game across timezones).
- **Level-up fully heals** the character (spec was silent; standard RPG feel, and it keeps quest chains moving).
- Two assertions in the older test files were updated because they hard-coded the old item-registry total; the values they protect are unchanged.

## 6. What is NOT in yet (deferred)

- **Pixel sprites**, including the defeated-enemy corpse sprite on the victory message. No art assets exist yet; battles currently post text summaries. Every enemy will need an alive + corpse sprite (16 per monthly batch) when art production starts.
- **Animated battle replays** (auto-playing message edits). Launch battles are instant summaries; replays are planned boss-first later.
- **RPG achievements** hooks into the existing achievements system.
