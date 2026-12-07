# AFTER HOURS RPG — Consolidated Spec (v1, 2026-12-06)

Base: the customer's development plan (format kept). Amendments: Grimm's decisions during the 2026-12-06 replan, recorded over the audit in RPG_PLAN_AUDIT.md. Status: design spec, NOT built. Items marked [OPEN] still need a decision or numbers. Items marked [MYU DRAFT] are Myu's proposals awaiting Grimm's verdict.

## 1. Shape of the game

- Single player. Each member plays their own RPG inside the bot; the only cross-player surfaces are the leaderboard, the unique titles/roles, and server broadcasts.
- Core loop: recruit characters, form a party, equip them, take a guild quest, watch an automatic battle, earn AHC and EXP, grow, climb ranks.
- The RPG is a sealed add-on: its own cog and tables, touching the existing bot only through the shared AHC balance. The existing bot does not change. The RPG shop sells from the SAME item catalogue as the main shop, fronted by vendor NPCs (shopkeeper, blacksmith).
- No second currency, no energy system, no crafting, no guild wars. RPG gear is flagged non-tradeable in the existing trading system.

## 2. Characters and party

- Original pixel-art characters created by us (the plan supplied no roster). Classes: Warrior (tank), Assassin (single-target damage/crit), Mage (magic damage + the party's healing).
- Rarity tiers: Common, Uncommon, Rare, Epic, Legendary. Rarity affects base stats/skill strength, but a well-equipped lower-rarity character stays useful.
- Recruitment model: players collect characters through recruitment and choose who fills the party slots. (Recruitment cost and rarity rates [OPEN].)
- Party = the player's main character + 2 NPC teammates. Slot 2 unlocks at level 20, slot 3 at level 40. Level cap 50.
- Every character needs a pixel sprite. Every enemy needs two: alive and corpse (victory display).

## 3. Stats, levels, HP

- Stats tracked: HP, ATK, DEF, SPD, CRIT. Level-up growth is automatic (growth values [OPEN]). Character EXP curve to 50 [OPEN].
- HP recovery, three routes that stack: slow regeneration while out of combat (rate [OPEN]); potions for instant recovery; Mage healing during battle.

## 4. Quests and ranks

- Ranks and level bands (from the plan): E 1-5, D 6-10, C 11-15, B 16-22, A 23-30, S 31-40, S+ 41-50.
- Higher ranks unlock by completing the previous rank's progression plus the level requirement. S+ boss access additionally requires an equipment threshold, shown before the attempt is spent.
- Encounters are composed from the rank's enemy pool; enemies per fight 1-3 [MYU DRAFT, unconfirmed]. Quest cooldowns / daily attempt limits [OPEN]. Defeat consequences (consolation EXP? attempt consumed?) [OPEN].

## 5. Payouts and the daily market

- Quest AHC payouts roll inside a per-rank band, then the daily market multiplier applies:
  - E: 100-500 | D: 550-1,000 | C: 1,200-3,000 [MYU DRAFT] | B: 3,500-8,000 [MYU DRAFT] | A: 10,000-25,000 [MYU DRAFT] | S: 50,000-150,000 [MYU DRAFT] | S+: 500,000-1,000,000 (special boss quest, extreme requirements only)
  - Anchors E, D and S+ are Grimm's; C through S are Myu's interpolation of his curve.
- EXP per rank [OPEN].
- Daily market: per-category price multipliers rolled once per day, seeded by the date (no mid-day reroll on restart), swing capped at roughly 0.7x to 1.5x. Applies to RPG gear prices AND quest payouts (high market = grind day, low market = buying day). RPG-only: it never touches fish/ore sell prices or the main economy. [OPEN: exact category list, and whether the payout uses one global market index or the category values.]

## 6. Battle engine

- Automatic turn-based battles, resolved instantly in one calculation burst and posted as one concise result (party HP, enemy HP, key events, outcome). No per-attack input, no action menu (Pokémon-style manual play was considered and rejected). SPD sets turn order; damage formula has a floor of 1; class behaviors: Warrior protects the lowest-HP ally or attacks, Assassin focuses the most vulnerable target, Mage heals a low ally when needed, else magic attack.
- Effect hooks built in from the start: checkpoints where special rules step in (damage about to land, spell cast, attack landed, HP threshold crossed, turn start). New boss effects plug into checkpoints instead of reopening the engine.
- Turn cap: 100 turns; at the cap, higher remaining HP percentage wins.
- One active battle per player; no equipment changes mid-battle; rewards processed exactly once.
- Victory display: the defeated enemy's pixel corpse sprite plus a victory message naming it ("Congratulations, you've defeated the dragon" style).
- Animation: launch is instant + summary. Later, an auto-play replay (message edits, no input) may be added, boss fights first. Manual animated battles are out.

## 7. Enemies and the monthly rotation

- Launch roster = the plan's 8 stat templates: Slime 30/5, Wild Goblin 50/8, Forest Wolf 75/12, Goblin Warrior 110/16, Skeleton Soldier 150/20, Orc Berserker 220/30, Dark Knight 350/45, Ancient Dragon 800/70 (HP/ATK). Enemy DEF values [OPEN]; EXP/AHC per enemy is superseded by the rank payout bands for AHC, EXP still [OPEN].
- Monthly rotation: every month the 8 templates get a new skin batch (new races, names, sprites): batch 1 = the defaults, batch 2 = mutated monsters and demons, a different batch each month after. Stats never change, so balance never needs retesting. Cost is art: 16 sprites per batch (alive + corpse x 8).
- Kill counters are tracked per stat template, not per skin, so a reskinned slime still counts as a slime kill.

## 8. Bosses and special effects

- S+ boss: the Ancient Dragon, carrying special effects that act as build checks, not stat checks: magic cancel, HP inflation, damage multiplier, damage reflect, stun, life drain, a second phase, and more in that family. Each effect punishes a one-dimensional party.
- Per-tier bosses: titles are granted for boss kills per tier (section 10), so each rank needs a designated boss [OPEN: only the S+ dragon is defined so far].

## 9. The Demon King (endgame special encounter)

- Above S+. There is no given trigger: the summoning must be discovered.
- Eligibility gates (per player): lifetime kill quotas spread ACROSS monthly batches (e.g. 200 slimes from batch 1, 150 monsters from a different month's batch, and so on; full quota list [OPEN]), the dragon killed at least 2 times, and specific required items and recruited characters owned (the hero's diary is the centerpiece required item).
- The clue chain: the RPG shopkeeper seeds lore across visits. Beat 1 (buying): 200 years ago (in-world scale: 200 years = 2 real months) a brave hero banished the Demon King alone, and the undead are rising from their graves again. Beat 2 (buying equipment): if he had the hero's diary, he could kill the Demon King, pointing players at the diary. Beat 3 (when the undead rotation month arrives): a powerful undead has been spotted holding a book. The lines loop until players kill that boss undead, which drops the adventurer's book, the hero's diary, whose story reveals the summoning.
- Rewards: the FIRST clearer in server history gets 3,000,000 AHC + the Fruit of Yggdrasil + the Demon's Crown + the titles "Hero" and "The Demon King Slayer" + the matching Discord roles, broadcast server-wide with the clearer mentioned. Every other clear pays 3,000,000 AHC only, claimable at most once per player per 2 months (cooldown starts on a clear). The Crown and Fruit never drop again for anyone.
- Demon King stats [OPEN: must sit above the dragon and assume the effect-hook toolkit].

## 10. Titles and roles

- Killing a tier's boss grants a title themed on what was killed. Titles grant the matching Discord role.
- Buffs only at the top: the S-tier title carries a stat buff (size [OPEN]); the two Demon King titles carry a small stats buff (size [OPEN]). All titles below S are cosmetic.
- One worn/active title at a time (implied by buff titles; [MYU DRAFT] reading, unconfirmed).
- "Hero" and "The Demon King Slayer" are unique: one holder in server history, the first Demon King clearer.

## 11. SSS items [MYU DRAFT stats, pending Grimm's verdict]

- Demon's Crown (accessory, one-of-one): +90 ATK, +20% damage against all entities, +8% CRIT. The entity-damage multiplier exists on no shop item.
- Fruit of Yggdrasil (consumable, one-of-one): eating it fully restores one character, cures all status, and permanently raises that character's base HP/ATK/DEF/SPD by 20%.

## 12. Vendor hint system

- The unique items are hinted subtly, as staged vendor dialogue triggered by CUMULATIVE lifetime purchases at that vendor (not single bulk buys). No item names stated as rewards, no checklist language.
- The potion seller teases the Fruit: at 50 lifetime potion purchases, "did u know theres a fruit that can make u almost immortal?"; at the next threshold (~30 more), "ye that fruit can cure anything and give u insane stats, too bad no one knows where is it" (Grimm's draft lines).
- The blacksmith gives the parallel tease for the Crown on weapon purchases (lines [OPEN: to be drafted in the same voice]).
- Threshold exactness [OPEN: stage counts per vendor].

## 13. Still open (the gap list)

1. Character EXP curve to 50, per-level stat growth, EXP awarded per rank.
2. Enemy DEF values; encounter group sizes (1-3 proposed).
3. Quest cooldowns / daily attempt limits per rank; defeat consequences.
4. Recruitment: cost, rarity rates, where it happens.
5. Per-tier bosses for ranks E through S (titles depend on them).
6. Demon King: full kill-quota list per monthly batch, required items/characters list, his own stats.
7. Buff sizes: S-tier title, the two legendary titles.
8. Out-of-combat HP regen rate.
9. Market: category list; payout index (global vs per-category).
10. Confirmation of the C, B, A, S payout bands and the SSS item stats (Myu drafts above).
11. Worn-title rule (one active title) confirmation.

---

## Amendment A (2026-12-06 15:23): monthly rotation, boss effect kits, gap decisions

Delegated by Grimm: Myu decides the monthly monster batches; Demon King and dragon effect kits capped (10 and 6) using common RPG boss design (researched: charm/corruption, life drain, summon adds, stat drain, silence, DoT, stun/petrify, multi-phase, enrage, near-total resistances are the genre standards); gap list answered with Myu's recommendations, pending Grimm's veto.

### Monthly batches (slots T1-T8 keep the template stats 30/5, 50/8, 75/12, 110/16, 150/20, 220/30, 350/45, 800/70)

- Month 1, Default: Slime, Wild Goblin, Forest Wolf, Goblin Warrior, Skeleton Soldier, Orc Berserker, Dark Knight, Ancient Dragon.
- Month 2, Mutated and Demons: Acid Ooze, Imp, Hellhound, Mutated Brute, Plague Revenant, Demon Marauder, Demon Knight, Pit Dragon.
- Month 3, Undead (the diary month; the shopkeeper rumor beat fires here): Zombie, Ghoul, Undead Wolf, Skeleton Warrior, Wraith Soldier, Revenant Berserker, Death Knight, Bone Dragon. The diary carrier is a special T7-class boss undead, the Archivist, whose drop is the hero's diary.
- Month 4, Wilds: Vine Ooze, Feral Goblin, Sabertooth, Headhunter, Stone Golem, Dire Bear, Beastlord, Forest Dragon.
- Month 5, Ancient Constructs: Oil Slime, Scrap Imp, Scrap Hound, Forge Guard, Rune Golem, Siege Golem, Clockwork Knight, Mecha Dragon.
- Month 6, Abyss: Void Ooze, Void Imp, Shadow Wolf, Void Cultist, Void Revenant, Abyss Berserker, Void Knight, Void Dragon.
- After month 6 the cycle can repeat or new batches get authored. Kills always count per slot, so every month's T8 counts toward the dragon-kills gate.

### S+ Ancient Dragon: 6 effects

1. Magic Cancel. 2. Damage Reflect. 3. Life Drain. 4. Stun (breath). 5. HP Inflation. 6. Second Phase (the old damage multiplier folds into phase 2, where his damage rises; it is not a separate 7th effect).

### Demon King: 10 effects

1. Magic Cancel. 2. Damage Reflect. 3. Life Drain (drains the party, heals him). 4. Silence (blocks the Mage's healing for 2 turns). 5. Curse (party ATK and DEF reduced). 6. Charm (one party member attacks allies for 2 turns). 7. Corruption (party-wide damage over time). 8. Summon Adds (calls 2 demon minions mid-fight). 9. Enrage (under 30% HP, damage ramps). 10. Second Phase (rises once at 0 HP, restored, full kit unleashed).
His base stats: HP 2,500, ATK 110, DEF 35 (above the dragon's 800/70/25).

### Gap decisions (Myu's recommendations)

1. EXP: character xp to next level = 100 + 45L + 5L^2. EXP per quest clear by rank: E 40, D 90, C 180, B 320, A 550, S 900, S+ 1,500. Stat growth per level, as % of base: HP +8, ATK +6, DEF +5, SPD +2, CRIT +0.1 (so level 50 is roughly 4-5x level 1, matching the enemy ladder).
2. Enemy DEF by slot T1-T8: 0, 2, 3, 5, 8, 12, 18, 25. Encounter sizes: E/D 1-2 enemies, C/B 2, A/S 2-3, boss fights solo.
3. Cooldowns per quest by rank: E 5m, D 10m, C 20m, B 30m, A 1h, S 2h; rank bosses 1/day; S+ dragon 1/day. Defeat: attempt consumed, cooldown halved, consolation EXP 25% of the clear value, no AHC.
4. Recruitment: 1,000 AHC per recruit. Rarity odds: Common 55%, Uncommon 28%, Rare 12%, Epic 4%, Legendary 1%. Pity: a Rare or better is guaranteed within 10 pulls. A duplicate converts into EXP for that same character.
5. Per-tier bosses and titles: E King Slime "Slimebane", D Goblin Warlord "Goblin Scourge", C Skeleton Captain "Bonebreaker", B Orc War Chief "Orcslayer", A Fallen Paladin "Knight's End", S Elder Wyvern "Wyvern Hunter", S+ Ancient Dragon "Dragonslayer".
6. Demon King gates, full list: 200 slimes (month 1 batch), 150 kills in the month 2 batch, 150 kills in the month 3 batch, dragon (any T8) killed 2 times, the hero's diary owned, Knight's Sword and Knight Armor owned, at least one Epic or better character recruited.
7. Title buffs: S-tier title +5% all stats while worn. "Hero": +5% all stats and +5% EXP gain. "The Demon King Slayer": +5% all stats and +10% damage against entities.
8. Out-of-combat regen: 5% of max HP per minute (near-death to full in about 20 minutes; potions stay relevant for back-to-back quests).
9. Market categories: Weapons, Armor, Accessories, Consumables, one multiplier each. Quest payouts use one global index: the average of the four.
10. The C, B, A, S payout bands and the SSS item stats stand as drafted in sections 5 and 11.
11. Worn title: one active title at a time, changeable anytime outside battle.

## Amendment B — the Hero's Diary, silent tracking, secret test command (Grimm, 2026-12-06 15:41)

### Build order
Grimm ordered the build on 2026-12-06 so he can test early. The pending 547-check deploy stays his separate call.

### The book rules (Grimm's clarification, supersedes any earlier gating read)
- Kill requirements track SILENTLY from the start. A player does NOT need the book to earn progress: kills count whether or not the player owns or has even heard of the diary.
- The Demon King QUEST (the summon/fight) is locked until the player has OBTAINED the diary AND READ it. Kills alone never open the fight.
- The diary renders per-player: each requirement is a passage of the hero's story in plain words while incomplete, and turns into a glyph/rune SEALED form once THAT PLAYER has completed it. Because tracking is silent, a player who killed 200 slimes before ever finding the book sees the slime passage already sealed the first time they open it.
- The diary's last page tells how the hero summoned the King: what he did, where, and what he carried to survive. The final line (the summoning words) stays glyph-sealed until ALL requirements are complete; when they are, it reads plain and the book offers the summon (the fight trigger lives in the book, no public Demon King command).
- SECRECY: the Demon King is Grimm's secret feature. The server owners do not know. No help text, command listing, or test output may mention it.

### Temporary test command (Grimm's order)
- A TEMPORARY, owner-only command (working name /rpg testreq) lists the requirements for everything Grimm needs to test: party slot unlocks, rank unlocks, each tier boss, the dragon, recruitment, titles.
- It must NOT include the Demon King requirement. Marked TEMPORARY in code, built to be deleted in one cut.

### The Hero's Diary — narrative text (written by Myu, placed in the book)

Opening page:
"If you are reading this, the book has chosen your hands after mine. I wrote what I did in plain words, so a stranger could walk the same road. But know this: the book remembers the reader. What you have already done, it will not say in words. For two hundred years the realm has known peace, ever since I drove him under. That peace is spent, and he has come again. And know this: when he is driven back, the peace he leaves behind lasts two hundred years, no longer. The circle always comes due." (Grimm, 2026-12-06: the 200 years IS the cooldown told as lore, 200 in-world years = 2 real months.)

Passage 1 — Slimes, 200 (batch 1):
Plain: "For a season I killed slimes in the wet fields, day and night, until my arms forgot how to tremble. The last tally I carved on my door was two hundred. He breaks bodies first. Mine would not break."
Sealed: "ᛋᛚᛁᛗᛖᛋ ⁂ ᛏᚹᛟ ᚺᚢᚾᛞᚱᛖᛞ ☽ ᛖᚾᛞᚢᚱᚨᚾᚲᛖ †"

Passage 2 — Mutated and demon-touched, 150 (batch 2):
Plain: "Then the twisted ones came, the mutated and the demon-touched, wearing his corruption like a second skin. I hunted one hundred and fifty of them, so that when his poison reached for me, it would find no stranger."
Sealed: "ᛞᛖᛗᚾᚾᛋ ⁂ ᚾᚾᛖ ᚺᚢᚾᛞᚱᛖᛞ ᚨᚾᛞ ᚠᛁᚠᛏᚤ ☽ ᚲᚾᚱᚱᚢᛈᛏᛁᚾᚾ †"

Passage 3 — Undead, 150 (batch 3):
Plain: "The dead rose next, and I put one hundred and fifty of them back into the ground. A man who fears graves will end up kneeling in one, and I had a king to meet."
Sealed: "ᚢᚾᛞᛖᚨᛞ ⁂ ᚾᚾᛖ ᚺᚢᚾᛞᚱᛖᛞ ᚨᚾᛞ ᚠᛁᚠᛏᚤ ☽ ᚾᚾ ᚠᛖᚨᚱ †"

Passage 4 — The dragon, twice (any T8):
Plain: "Twice I faced the great wyrm, and twice I walked out of its fire. Once is luck. Twice is a lesson, and he learns his lessons."
Sealed: "ᛞᚱᚨᚷᚾᚾ ⁂ ᛏᚹᛁᚲᛖ ☽ ᚠᛁᚱᛖ †"

Passage 5 — Knight's Sword and Knight Armor:
Plain: "I carried the Knight's own blade and wore the Knight's own armor, the steel that held the line on the night he was banished. His magic slides off what it already failed to break once."
Sealed: "ᛋᚹᚾᚱᛞ ᚨᚾᛞ ᛋᛏᛖᛖᛚ ⁂ ᛏᚺᛖ ᛚᛁᚾᛖ ᚺᛖᛚᛞ ☽ ᛋᚢᚱᚹᛁᚹᛖ †"

Passage 6 — A mighty companion (Epic or better recruited):
Plain: "Before the end I raised up a companion stronger than the war itself, blood-sworn to my banner, and then I sent them home. Some doors a man opens alone, but no man arrives at them alone."
Sealed: "ᚲᚾᛗᛈᚨᚾᛁᚾᚾ ⁂ ᛖᛈᛁᚲ ᛒᛚᚾᚾᛞ ☽ ᚨᛚᚾᚾᛖ ᚨᛏ ᛏᚺᛖ ᛞᚾᚾᚱ †"

Final page — the summoning:
"I called him myself. I went down alone to the drowned chapel beneath the town, where the old circle sleeps under black water, the ground where he was banished. I set the Knight's steel at the heart of the circle. I read my deeds aloud to the dark, every one of them, holding nothing back, because the circle weighs a man by what he has actually done. What I carried: the Knight's blade and armor, three red vials, and nothing I was not willing to lose. I have given my life to banish him, but I cannot guarantee his death, and I cannot guarantee he will not return. Then I spoke his name backwards, and the floor of the world opened."
(The backwards-name line is the glyph-sealed final line until all requirements are complete; then it renders plain and the summon opens.)

## Amendment C — the quest fortune die (Grimm, 2026-12-06)

Quests only; boss fights never roll. A quest fight the party wins on stats still faces a hidden d6 gate before it clears: the roll must land within the party's faces. Faces are weighted by the strength matchup (party power vs enemy power; power = ATK*5 + DEF*3 + SPD + HP/10): ratio >= 1.5 gives 5 faces, >= 0.9 gives 4, >= 0.6 gives 3, below that 2. Every consecutive defeat at that rank (stat loss or turned fight) adds +1 face, capped at 6, so a clear is guaranteed within a few attempts; a clear resets the streak to 0. A turned fight pays exactly like a stat defeat (cooldown halved, 25% consolation EXP, no AHC) and shows one authored line instead of the battle log; kills and HP from the fight still count, same as any defeat. The die is internal: no help text, summary, or player-facing copy mentions it. Pure logic: core/rpg.py quest_win_faces(); streaks persist in the rpg_quest_streaks table.

## Amendment D — the Guild Hall, the Guild Master, and the two seals (Grimm, 2026-12-06)

Decided in the 2026-12-06 design session, built in two stages. Stage 1 (this amendment's spec, the hall, the portraits, the registration welcome, the readiness check) is built now. Stage 2 (the breakout, the loose King, Fury, the Opening, the purge) is event machinery due before 2027-02-01.

### The Guild Master is the legendary hero

- The man behind the guild hall desk is the hero of Marlow's story: the one who banished the Demon King two hundred years ago, alone. He is still alive because he ate the Fruit of Yggdrasil. Marlow's fruit tease (50/80 lifetime purchases) is about him, and Marlow does not know it.
- He never introduces himself as the hero, and no player-facing copy names him as one. To every player he is "the Guild Master", an old man who stamps adventurer cards. His identity is a secret on the same level as the Demon King: no help text, guide, or summary may state it.
- The diary's confession line ("I have given my life to banish him") is read two ways, and both are true: he gave his life in service, two hundred years of it, bound to the hall and the circle. He did not die for the realm. He is still paying.
- The Fruit of Yggdrasil as a first-clear reward gains its weight from this: whoever takes it takes up his post. The Fruit does not just heal; it is what let him live long enough to become a gatekeeper.

### The two seals (supersedes the summon)

- The old design (Amendment B) said the diary's final page reveals how the hero summoned the King, and the book offers the summon when all gates are complete. That is SUPERSEDED: nobody summons the Demon King anymore. The final page now reveals the WAY to the circle and the rite words for reaching it; the fight trigger is the Opening below. The gates themselves (Amendment A section 6) are unchanged and now mean preparation, not a summon key.
- Outer seal: a time-lock. It fails on its own when the undead month opens, 2027-02-01. That is the breakout: the King gets loose into the ruins and starts attacking the server. The hero survives the breakout, weakened, and keeps his post.
- Inner seal: the soul-lock. The hero's soul is the lock of the seal, and only he can open it, for a prepared party, and opening it kills him. His death is a chosen sacrifice at the climax, a one-time server event with a public announcement, and it is his relief. After the first purge the way stands open for the farm era; the Opening is never needed again.
- Code note for Stage 2: render_diary's can_summon stays as the readiness flag (all six gates complete). Stage 2 rewires what the book's button does: it no longer offers a summon; it confirms the party is ready for the Opening.

### The breakout and the loose King (Stage 2 machinery)

- From 2027-02-01 until the first purge, the King is loose. Server-wide effects while he is loose: quest AHC reduced, shop prices raised, and periodic strikes that knock random active players' parties down. The exact debuff numbers are Stage 2 work.
- Unprepared ruins attempts feed him: each attempt at the ruins without full preparation adds one Fury stack, deepening the loose-King debuffs. Fury caps at 5 stacks. An attempt is gated behind diary ownership or S-rank, and one attempt per player per day. Only the purge resets Fury to zero.
- The guild master is the readiness check, in character: he wrote the book, so he can read a player's book state. A diary owner who opens the profile always finds the master on duty, and his line names how many of the six passages have already turned to runes. This is the only progress display for the gates; there is no checklist anywhere else.

### The purge and the farm era

- The first party to complete the preparation, have the master open the inner seal, and purge the King ends the attacks for everyone. First-clear rewards are unchanged: 3,000,000 AHC + the Fruit of Yggdrasil + the Demon's Crown + the titles "Hero" and "The Demon King Slayer" + the matching Discord roles, broadcast server-wide with the clearer mentioned.
- After the first purge the King is farmable once per player per 2-month cycle (the cooldown starts on a clear). Every later clear pays 3,000,000 AHC only.

### Registration (Stage 1, built)

- /rpg start becomes checking in at the guild hall: the player picks a class, and an ephemeral welcome embed follows, "Registered — The Guild Hall", with the guild master portrait and his greeting. It states Rank E, party slots earned at levels 20 and 40, quests on the board, the daily-moving market, and that the vendors talk and their talk is worth hearing.
- The welcome carries one subtle line, Grimm's pick, spoken by the master: "I wrote that board myself, every name on it. Count them sometime. Then ask yourself why a man would leave the last page blank." The four earlier clerk-voice candidates are superseded.

### The profile is the Guild Hall (Stage 1, built)

- /rpg profile (slash and prefix) now sends two embeds in one message: the Guild Hall card on top, the adventure card below. The hall card shows the on-duty speaker's portrait as its image and their line as a blockquote, with the speaker in the footer. The adventure card is unchanged (player sprite thumbnail, tier styling).
- The speaker rotates by day, seeded by the date so restarts cannot reroll who is on duty: the Guild Master on about 70% of days, the Desk Clerk on about 30%. The narrative has three stages, keyed to the monthly rotation: stage 1 in batch 1 (normal), stage 2 in batch 2 (strained), stage 3 from batch 3 onward (weakened; the cycle never rewinds him). Once the King is loose (Stage 2), there are no more clerk days.
- Diary owners always find the master on duty, and his line is progress-aware (see the readiness check above).
- Secrecy: no guild hall line, registration line, or progress line names the Demon King. Marlow's existing lore lines may name him (they already do) and are untouched.

## Amendment E — attack waves, challenge windows, and the Sword of Death (Grimm, 2026-12-07)

Decided 2026-12-07 after Grimm judged Amendment D's constant-pressure loose era unbalanced ("that would make everything unbalanced"). Spec only; all of it is Stage 2 build work, due before 2027-02-01 like the rest of Stage 2.

### Attack waves (supersedes Amendment D's loose-King paragraph)

- The breakout is unchanged: the outer seal fails on its own when the undead month opens, 2027-02-01, the hero survives weakened, and the King is loose in the ruins from then on.
- SUPERSEDED: the King no longer presses the server non-stop. He attacks in **waves**: the first wave starts at the breakout, and a wave is **one week** of server-wide effects — quest AHC reduced, shop prices raised, and periodic strikes that knock random active players' parties down (the Amendment D effect list; the exact numbers remain Stage 2 tuning). When the week ends, every effect lifts and the server is normal again.
- Waves repeat **every 2 months** from the breakout (2027-02-01, 2027-04-01, 2027-06-01, …) until the first purge. The purge ends the waves permanently; there is no wave after a purge.
- Fury carries over with one change of target: unprepared ruins attempts still add one Fury stack each (cap 5, gated behind diary ownership or S-rank, one attempt per player per day), but Fury now deepens the wave effects — the current wave if one is running, otherwise the next one. Only the purge resets Fury to zero.

### Challenge windows (new)

- Reaching the King is unchanged up to the door: full preparation (the six gates) and the Opening. The Opening still happens exactly once — the first prepared party's first attempt triggers it, the master opens the inner seal and dies, and the way stands open from then on. It is never needed again.
- A prepared player's **first attempt starts their own 3-day window**: inside those 3 days they may attempt the King as many times as they can. Attempts are not tied to attack waves — the waves are him attacking the server; a challenge is the players going to him.
- If a player's window lapses with no clear, that player is **locked out for 2 months**, then receives a fresh 3-day window. The cycle repeats until they clear him. **Preparation is never redone**: the gates, once sealed for a player, stay sealed for them permanently, windows and lockouts included.
- The first clear by anyone is the purge (Amendment D rewards and broadcast, plus the sword below). A purge closes every other player's open window; from then on the farm era rules apply to everyone (one clear per player per 2-month cycle, 3,000,000 AHC per later clear).

### New first-clear prize: the Demon King Sword of Death

- **Demon King Sword of Death** (`rpg_demon_king_sword`), a special item in the Crown/Fruit tier: granted to the first clearer in server history alongside the Fruit of Yggdrasil and the Demon's Crown. Exactly one exists. Later clears pay the 3,000,000 AHC only, as before.
- Slot: weapon. Soulbound and untradeable like the rest of the RPG gear; sold nowhere.
- Stats (Myu's pick, set against the current ladder — best shop weapon is the Dragonbone Blade at ATK +55, the Crown sits at ATK +90 / CRIT +8 / +20% damage): **ATK +100, CRIT +5, +10% damage**, plus its signature effect **Death's Drain: the wielder heals for 15% of the damage they deal** (the life-drain hook, the King's own trick turned against the world).
- Description line: "Black steel that does not reflect light. What it cuts, it keeps."

### Bram teases the sword (narrative)

- The blacksmith's hint track gains a **third stage at 100 lifetime blacksmith purchases**, after the two Crown stages (30 / 60). Bram never names the King, same as his Crown lines; the sword is "what he carried", the crown's owner. Draft lines (final polish at build):
  - "You ever ask yourself what he carried, the one who wore that crown? A sword. Black as a shut door. My grandfather's master saw it once, from a wall, and would not speak for a day."
  - "They say it drinks what it cuts. Whoever walks out of those ruins carrying it won't need my forge again. Hm. Don't tell the guild I said that."
- Secrecy holds as everywhere else in the endgame: the hints tease a black sword in the ruins; they never name the King, the gates, or the prize table.

## Amendment F — separate gates, the omen week, and the ten-minute attack (Grimm, 2026-12-07)

Same session, later: Grimm refined Amendment E's waves and the Opening. Spec only, Stage 2 build work, due before 2027-02-01.

### Confirmed: the sword is one-time only

- Grimm confirmed Amendment E's call: the Demon King Sword of Death follows the same rule as the Crown and the Fruit — **one time only**, first clearer in server history, exactly one exists.

### Separate gates, one King (supersedes the shared-Opening reading of Amendments D/E)

- **Every prepared player has their own gate.** Any player who has sealed all six gates can open their gate and go in; nobody's access waits on, or is consumed by, anybody else's. All the gates lead to the **one** Demon King.
- Because many players can hold access at once, the purge is a **race**: it belongs to whoever clears him first among them, and that clear closes every other player's open window (Amendment E) and ends the attacks for everyone.
- The guild master's death keeps its weight under per-player gates: he opens the **first** gate, for the first prepared player who comes to him, and dies doing it — the one-time server event and public announcement from Amendment D stand. The way he opened remains; each later player's own gate opens through it by their diary's rite, with no second death and no second Opening.
- Challenge windows are unchanged and fully personal (Amendment E): first attempt opens a 3-day unlimited window; a lapsed window means a 2-month personal lockout, then a fresh window; preparation is never redone.

### The attack event (supersedes Amendment E's one-week debuff waves)

The recurring server attack is a two-phase event that repeats **every 2 months** from the breakout until the purge. Attack days: 2027-02-01, 2027-04-01, 2027-06-01, …

- **Phase 1 — the omen week.** For the 7 days before each attack day (the first omen week runs 2027-01-25 to 01-31, while the seal is straining), the world reacts: the daily market swings hard and shop prices move with it, and monsters spawn with **abnormally high stats but pay out more** — questing that week is harder and richer at once. This is not a debuff week; it is a juiced, dangerous week, and it is the server's warning that he is coming.
- **Phase 2 — the attack.** On the attack day he strikes without further warning: **10 minutes, 5 waves**, one wave every 2 minutes. Each wave strikes the server's players who hold RPG characters — parties take direct damage outside any quest, scaling with Fury — and a hard wave can down parties across the whole server, his included: by the fifth wave, a full server wipe is possible. Downed parties recover by the normal rules (out-of-combat regen, revive paths); there is no permadeath.
- After the fifth wave he withdraws on his own — nobody drives him off — and the event closes with the broadcast line: **"The Demon King has returned to his realm."** Then the server is normal again until the next cycle.
- Fury (Amendments D/E, unchanged mechanics) deepens the whole event: stronger omen-week monsters and harder wave strikes. Only the purge resets it to zero.
- After the purge there are no more omen weeks and no more attacks; the farm era (Amendment D/E) is all that remains of him.

### How the attack is broadcast

- All event broadcasts post to the server's **notification channel** (the one set with `/setup notifications:`; fallback: the staff/board channel; if neither exists, the broadcast is skipped and only logged). The attack is a public event — once he is loose, his name is spoken openly in these messages; the secrecy rules still cover the gates, the rite, and how to reach him.
- **Omen week start:** one message when the omen week opens, in-world wording (the market has gone strange, the monsters are wrong) — the warning shot.
- **Each wave:** one message per wave during the 10 minutes, escalating, naming the wave and reporting the damage done (parties downed, or the server wiped if a wave manages it).
- **Close:** after the fifth wave, the final message is exactly: "The Demon King has returned to his realm."
- No mass @everyone ping in the default design; the messages land in the notification channel on the fixed schedule above. (Open knob for Grimm: whether wave 1 should carry a ping.)

## Amendment G — the strikes kill characters, and every death has a cause (Grimm, 2026-12-07)

Extends Amendment F's Phase 2. Spec only, Stage 2 build work.

### Who dies

- Each wave of the attack rolls against every player who holds RPG characters. The roll is random per player per wave: **1 party member dies, 2 die, or the whole party dies** — main character and recruited members alike, picked at random from the party. A full party can lose any slice of itself, up to everyone.
- Deaths cannot exceed the party: a player running a lone character can lose that one character, which is a full wipe for them. Fury and the later waves push the odds toward the heavier outcomes (exact weights are Stage 2 tuning), which is how a full server wipe stays possible by wave 5.
- A dead character is out of the party until recovered. **DECIDED (Grimm, 2026-12-07): death is NOT permanent** — no character is ever deleted by the attack. A killed character is dead (out of the party, no regen, cannot quest) until resurrected.
- **Resurrection (proposed by Myu, awaiting Grimm's word):** a dead character resurrects automatically after 24 hours, or instantly at the guild hall for an AHC fee scaled to the character's level (the fee is a Stage 2 tuning number). Note the current game has no death state at all — a quest wipe only drops the party's HP, and the 5%-per-minute out-of-combat regen brings them back — so this death/resurrection state is new machinery built for the attack. Whether ordinary quest wipes should use it too is a separate, bigger call, not yet made.

### The death notification

- The wave's broadcast in the notification channel carries the **kill feed**: each death is one line naming the player (mentioned, so the notification reaches them), the character, and the cause. No DMs.
- A cause is drawn at random per death from the pool below, no repeats inside one wave where the pool allows.

### The cause pool (first 30 — grows over time)

Grim:
1. was unmade by the Demon King's gaze.
2. charged the Demon King and did not come back.
3. was crushed beneath the Demon King's heel.
4. heard the Demon King speak their name. Once.
5. was split from shadow to soul by the black sword.
6. stood their ground. The ground lost.
7. was erased by a wave of the Demon King's hand.
8. burned in hellfire meant for the whole realm.
9. took a blow aimed at the guild hall.
10. was found afterwards, kneeling, turned to ash.
11. died buying the rest of the party ten more seconds.
12. was unraveled by the Demon King's curse.
13. met the Demon King's second phase. Briefly.
14. was struck down mid-prayer.
15. forgot what fear was for. The Demon King reminded them.

Funny:
16. tried to parley with the Demon King.
17. asked the Demon King for a rematch. Got it.
18. brought a wooden sword to a Demon King fight.
19. was last seen looting during the apocalypse.
20. taunted the Demon King. The Demon King accepted.
21. died doing a kickflip over the Demon King. Almost landed it.
22. tried to recruit the Demon King. He declined.
23. mistook the Demon King's attack for a light show.
24. was AFK at the worst possible time.
25. rolled a natural 1 against the Demon King.
26. tried to sell the Demon King a potion.
27. said "he can't hit all of us." He could.
28. challenged the Demon King to a dance-off. Lost catastrophically.
29. attempted to hug the Demon King.
30. was using the Demon King's shadow for cover.

## Amendment H — quest deaths on the die, and the five-hour resurrection (Grimm, 2026-12-07)

Supersedes Amendment G's proposed resurrection paragraph and answers its open question: yes, ordinary quests kill too.

### Deaths while adventuring

- Death is no longer the Demon King's alone. **Any character who ends a quest at 0 HP rolls the death die** — the same hidden d6 philosophy as the fortune die (Amendment C): no matter how strong the character is, if the die flops, they flop. Win or lose: a character downed in a fight the party still won rolls too, death-save style.
- Rolling the bottom face means the character **dies** instead of being knocked out. Everyone else is a normal knockout (0 HP, regen as today). Higher ranks and boss fights may widen the death faces — exact faces per rank are Stage 2 tuning. The die stays internal, like the fortune die: no player-facing copy mentions rolls; a quest death is reported as a death, with the battle as its plain cause. (The Demon King's kill feed keeps Amendment G's cause pool — his deaths are public theater, quest deaths are not.)

### The five-hour resurrection

- **Every death, from any source — quest, boss, or the Demon King's waves — resurrects automatically after 5 hours, at full health.** No fee, no item, no command: the character simply returns, whole.
- Until the 5 hours pass the character is dead: out of the active party, no regen, cannot quest, and (for the King's attack) cannot be struck again by later waves of the same attack.
- This replaces Amendment G's proposed 24-hour/instant-fee resurrection, which is dropped. If a paid instant resurrection is ever wanted back, it returns as its own ruling.

## Amendment I — every death has a cause, and the King's deaths arrive as a card (Grimm, 2026-12-07)

### Causes are universal

- **Every character death, from any source, is reported with a cause of death — no exceptions**, ridiculous or serious. Amendment G's pool covers the Demon King; quests and bosses draw from the quest pool below, templated with the killer: the enemy who dealt the final blow (fallback: the encounter's lead enemy). Boss deaths use the same pool with the boss's name — the name alone makes it serious.
- Quest pool, first draft (the cause is the predicate; the killer's name fills the end):
  1. was slain by {enemy}.
  2. picked a fight with {enemy} and lost the argument.
  3. underestimated {enemy}. Once.
  4. was last seen charging {enemy} alone.
  5. tripped mid-fight with {enemy}. It was enough.
  6. tried to pet {enemy}.
  7. brought the wrong weapon for {enemy}.
  8. took a critical hit from {enemy} and simply lay down.
  9. forgot to heal before {enemy}.
  10. died as they lived: pulling {enemy} first.
  11. was ambushed by {enemy} during a water break.
  12. looked at {enemy} wrong. {enemy} took it personally.
  13. held the line against {enemy} so the others could run.
  14. stood between {enemy} and the party. Once was enough.
  15. was found face-down after {enemy}, cause of death: {enemy}.

### The Demon King death notification is a card

- When the King's waves kill, **each victim gets their own notification card** in the notification channel, the player mentioned on the message so it reaches them. One card per player per wave, listing every character of theirs who died in that wave.
- Each death on the card states three things: **who** died (the character), **how** (the cause, from Amendment G's pool), and **by whom** (the Demon King).
- **The card carries the dead character's pixel art** — the corpse sprite (see the asset note). Multiple deaths on one card attach each corpse sprite as its own file.
- Quest deaths report inside the normal battle report instead: the death, its cause, and the killer, in the report's existing fields. No separate card.

### Asset note (honest debt)

- Corpse sprites do not exist yet for anyone — the enemy corpse sprites were already deferred debt from the base design. Stage 2 art list gains: **corpse sprites for the 3 player classes** (Warrior / Assassin / Mage; tier variants reuse the base corpse), which is what the notification cards need. Recruited characters use their class's corpse sprite, same as they use its living sprite.

## Amendment J — one RPG channel, one RPG role (Grimm, 2026-12-07)

Settles the broadcast question from Amendment F. Spec only, Stage 2 build work.

### The RPG channel

- A server can set **one RPG channel** (new setting `rpg_channel_id`, /edit-able, and settable through /setup like the other channels). Once set, **the RPG only works there**: every `/rpg` command and every `ahc rpg …` prefix mirror used anywhere else gets an ephemeral refusal pointing at the RPG channel. Unset means no restriction, as today.
- **All Demon King event traffic moves into the RPG channel**, superseding Amendment F's notification-channel routing: the omen week announcement, the five wave messages, the per-victim death cards (Amendment I), and the purge broadcast (clearer mentioned, as specced). The RPG channel is the game's home; the King performs there.

### The RPG role

- A server can set **one RPG role** (new setting `rpg_role_id`, /edit-able). /setup ensures it the way it already ensures the rank roles: if none is set, the bot creates an **Adventurer** role and uses it. Registering with `/rpg start` grants the role automatically — every adventurer holds it.
- The role is pinged exactly twice per attack: **when the Demon King comes** (the first wave message on the attack day) and **when he leaves** (the closing message, "The Demon King has returned to his realm."). The omen announcement does not ping; it is a week-long warning, not an arrival.
- This closes Amendment F's open knob: no @everyone, ever — the RPG role is the ping, and only the people playing get it.

## Amendment K — rank roles follow the level, both directions (Grimm, 2026-12-07)

A main-bot rule (the chat level system, not the RPG), recorded here because this is the living spec. Spec only.

- **A member's rank role always matches their current level's rank.** When an admin downgrades a member's level (e.g. /setlevel to a lower level), the rank role from the higher level is **removed**. There is no keeping a rank the level no longer supports.
- The role comes back only one way: **the member reaches that level again** (by leveling, or by an admin setting the level back up). No other path restores it.
- Downgrading below the first rank removes the rank role entirely — the member is unranked until they climb back into the ladder.
- Current state, honestly: level-ups and /setlevel already sync the role when the new level HAS a rank (other ladder roles are removed, the matching one granted). The gap this rule closes when built: the new level having **no** rank skips the sync today, so the old role survives a deep downgrade. The fix is to run the removal half of the sync even when the target rank is None.
- Scope: the chat rank ladder only. RPG title roles are earned by feats, not levels, and the Adventurer role is by registration — neither is touched by this rule.
