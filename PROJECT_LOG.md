# After Hours Bot — Project Log

The complete build record of the AHC Bot for the After Hours Discord server.
Built 2026-12-03 to 2026-12-07 by Myu, directed and tested by Grimm (as Vince J., "Bot Engineer").
191 commits. Final state: live on Wispbyte, 99 top-level slash commands, 785 automated checks green.

Repo: https://github.com/zabania064-sudo/afterhours-bot

---

## Origin

Theo and a friend were talking about building a Discord bot for the server, but nobody in the group knew how to develop one. The friend suggested Theo build it with Claude; Grimm, knowing the free tier's limits would not carry a build like this, offered to build it with Myu instead. He specced it out that same night, and the build started on Dec 3. The ₱200 marriage-system commission, received on Dec 7, was the first sale of Grimm's business.

## The arc

- **Dec 3** — v1 in a day: economy, levels, shop, staff tooling, request boards. Phase-gated loading so only approved phases run.
- **Dec 4** — identity: renamed to AHC, Theo's 11-rank night ladder, coinflip art, chat revive.
- **Dec 5** — the big build day: gambling completion, Phase 4 (fishing/mining/inventory/trading), the full prefix layer, Phase 5 (marriage and family), 28 interact commands, UI overhaul, design pass, family round 2, rings, the item registry, pickaxes, catalogue.
- **Dec 6** — Phase 6: the RPG. Then the deploy-night stack: shop book, gambling animations, /setup, quiz tiers, /edit expansion, the command-cap boot fix. Deployed to Wispbyte and live in the After Hours server the same night.
- **Dec 7** — live-server polish (boards, channels, numbering), the announcement, and RPG Stage 2: the sealed endgame (Amendments D to K), built and shipped in one day.

---

## What was built

### Core economy
- AHC currency: wallet + bank (bank is the safe store), /balance, /deposit, /withdraw.
- Income: /daily (streak bonuses), /weekly, /work shifts, chat XP and chat rewards.
- /pay and /transfer: member sends land in the receiver's BANK (fixed Dec 6; /give, the staff mint, also lands in the bank; /take still pulls from the wallet).
- Levels and Theo's 11-rank night ladder (Lv 5 to 100), rank roles auto-granted; /setlevel for staff; rank roles follow the level in BOTH directions (Amendment K, Dec 7): a downgrade strips the old rank, it returns only when the level is earned again.
- /missions (3 daily, Manila day), 14 /achievements, /leaderboard, drawn profile and rank cards (Pillow, MEE6/Tatsu style), podium leaderboards.
- /chatrevive with a server-wide cooldown, also policed on @-mention of the revive role; cooldown editable by owner/Key only.

### Shop, items, trading
- Shop with categories and a staff-approval flow: requests land on a self-updating board in the staff channel, approve/deny with full refunds on denial.
- /shop became a paged BOOK (Dec 6): one category per chapter, 3 items per page, opener-only page turns. /catalogue browses everything through one item registry (core/items.py): every buy surface resolves through it by #number, id, or name.
- Personal roles and colors: Role Color and Gradient Role Color items with a self-claim flow (buyers pick a role only they wear, no staff step); /linkrole registers manually created roles; personal roles auto-lift above the rank block so a rank color never overrides them.
- Collectibles, /inventory (stackable goods), /sell, /sellall, /trade: member-to-member offers settled by ONE atomic transaction at accept time (both wallets and stacks re-validated inside the commit).
- Staff boards render as monospace tables (ui.table): shop board trimmed to ID / Buyer / Item; family board at phone width (47 display columns) with decorated names cleaned.
- Board numbering = queue positions (Dec 7): the next request on an empty board is #1 again. /board shows both boards on demand. /boardwipe (Dec 7, staff-only, confirm tap) clears the family board and returns proposers' rings; shop requests are excluded on purpose (they hold buyer money; /deny is the refund path).
- Pickaxes: per-tier stack rows with durability; luck scales only the above-median half of loot weights.

### Gambling (all animated, slash + prefix)
- Coinflip (real spinning coin GIF, win double), slots, dice vs the house, high-low (1 to 100), blackjack (pays 3:2), roulette (2x colors/even/odd, 36x single number), mines (3x3, fixed 3 mines, Grimm's fixed multiplier table 1.43x to 29.93x).
- Max bet unified at 300,000 AHC; over-limit bets clamp instead of rejecting; mines payout cap follows the table (9,000,000).

### Minigames
- Quiz with tiers (Easy 50 AHC / 20s, Medium 100 / 15s, Hard 250 / 10s), a 62-question bank, visible countdown bars, difficulty pick card that burns no cooldown until a tier is chosen.
- Riddle with a visible timer, tic-tac-toe (PvP), reaction. All on anti-farm cooldowns.

### Fishing and mining (Phase 4)
- /fish and /mining on config loot tables with rarities and sell prices, gather levels, XP, mission and achievement hooks, staff-editable cooldowns.

### Marriage and family (Phase 5, the ₱200 commission system)
- Rings: per-instance provenance in their own table (owner, giver, pre-transfer source), a seven-tier ladder; proposals send a ring you OWN; the ring gate runs BEFORE the cheating penalty path, so a ringless proposal is free. Rings gift on filing, return on decline/timeout/failed ceremony, stay gifted through divorce.
- /marryrequest files on the family board; requirements gate AT FILING (Dec 7): level 10+, bank minimums (15,000 proposer / 5,000 partner) checked before anything is filed; a refusal is a private notice listing what is missing, and the ring never moves.
- Weddings: staff run /marryusers (by board number or by name); both partners press their own "I do"; the couple is pinged; the wedding spectator ping system was built and then REMOVED on Grimm's call (Dec 7).
- /mergebank: one shared bank for spouses, routed through one effective-bank accessor so merged and unmerged couples share the code path.
- Children: /havechild, /adopt with consent flows; /disown; siblings: /sibling (consent), /disownsibling (unilateral: consent gates formation, never dissolution).
- /familytree: drawn lineage cards (Pillow), focal-relative labels stamped at build time, gendered words only from recorded union roles; siblings ride as their own units beside the focal, couples get a union line, children drop from its midpoint. Three layout corrections landed the same day from Grimm's live screenshots.
- Divorce: /divorcerequest files, staff mediate, the filer pays the penalty; /divorceusers names a spouse directly. Post-divorce remarriage cooldown: 7 days, both entry points.
- Cheating: proposing while married is blocked, fined, and restricts games; the restriction is a duration (30s/15m/2h/1d formats) set by staff; /penaltyreset clears it.

### Interact
- 28 GIF commands (kiss, hug, bonk, bully, yeet, and the rest), config-driven with counters, generated slash + prefix forms.
- GIF source sweep (Dec 6): 26 of 28 healthy; waifu.pics was down, killing bonk and bully. Bonk moved to nekos.best; bully keeps waifu primary with a nekos "baka" fallback.

### The RPG (Phase 6 + Stage 2)
- Sealed add-on: its own cog and tables, only the AHC wallet shared, rip-out-able. Original characters, pixel-art style.
- 3 classes (Warrior / Assassin / Mage; the Mage heals), main character + 2 recruit slots unlocking at levels 20 and 40, level cap 50.
- Quests ranked E to S+ with level bands, per-rank bosses with titles (titles grant Discord roles; the S-tier title adds +5% all stats while worn), instant auto-battles with a summary report, 100-turn cap with HP-% tiebreak, effect hooks in the engine.
- Recruitment: 1,000 AHC a pull, Common 55% to Legendary 1%, pity Rare-or-better within 10 pulls, duplicates feed XP.
- The fortune die (Grimm's system): a hidden weighted d6 decides whether a quest clear sticks; faces scale with the power gap, +1 face per consecutive defeat at the rank up to a guaranteed clear; bosses never roll; no player-facing copy mentions it.
- Daily market: date-seeded prices (0.7x to 1.5x swing) across two split shops. Marlow (accessories + consumables, warm storyteller) and Bram (weapons + armor, blunt). Vendor hint lines fire on lifetime purchase counts.
- Portraits and profile: class sprites with silver/gold tier frames, profile flash tiers (Novice to Legend), the two-card profile (Guild Hall card on top, adventure card below) after five layout iterations with Grimm.
- The Guild Hall: the Guild Master and the Desk Clerk rotate on a day seed; registration is framed as guild registration with a private welcome.
- Monster rotation: 6 monthly batches on the same 8 stat templates; December 2026 is month 1 (Default).
- Stage 2, the sealed endgame (Amendments D to K, specced and built Dec 6 to 7): the Guild Master's secret, the hero's diary as a per-player preparation record, personal gates and challenge windows (3 days open, 2-month lockout on a lapse, preparation never redone), the one-time Opening, ruins ventures, a server-wide Fury that deepens the King's effects and is never named to players, the first-clear purge with its one-of-one rewards (3,000,000 AHC, the Fruit, the Crown, the Sword of Death, two secret titles) and the 2-month farm cycle after.
- Character death (Amendments G/H/I): quests and bosses can kill on the hidden die; every death from any source is reported with a cause (a 15-line quest pool naming the killer, a 30-line pool for the King's strikes); the dead return at full health after 5 hours, no fee, no item, no command. Death is NOT permanent (Grimm's decision).
- The attack event (Amendments E/F/J): an omen week (market swings 0.5 to 1.9, monsters stronger and richer, one announcement, no ping), then on attack days (every 2 months from 2027-02-01) a 10-minute, 5-wave strike at 20:00 Manila, driven by a scheduler loop whose firings are marked in the database BEFORE posting so restarts can never double-fire. Per-victim death cards carry corpse sprites (generated from the living sprites with Pillow). The Adventurer role is pinged exactly twice per attack: arrival and the closing line. The purge ends the cycle.
- RPG channel and role (Amendment J): /rpg commands work only in the set RPG channel; registration grants the Adventurer role automatically, with backfill for earlier registrants.

### Staff and admin tooling
- /setup: one-shot server preparation (rank roles, staff channel, both boards, RPG channel and role), idempotent, ephemeral checklist of what only a human can fix. Boards move ONLY when the channel param is named outright (fixed Dec 7 after a double /setup dragged the boards into the wrong channel).
- /settings and /edit: 202 staff-editable values in a sectioned registry with autocomplete and range validation; /editprice, /resetsetting.
- Access tiers: staff roles, mod roles (purchase duty only), and one Key Role that overrides everything; the owner always retains key management as the recovery path. The six staff role commands were merged into three (/staffrole, /modrole, /keyrole) after the bot hit Discord's 100-command cap and crashed on boot.
- Notification routing: level-ups to a set level channel, other bot notifications to a set notification channel; marriage/family posts and RPG event traffic deliberately excluded (RPG events live in the RPG channel).
- TEMP test tools (owner-gated): /rpg testmax, testreq, testbatch, ahc testlevel. Kept in the build at project close, fenced and owner-only.

---

## Notable fixes

- **Boot crash at exactly 100 commands** (Dec 6): CommandLimitReached in setup_hook; fixed by merging six staff role commands into three. Final count: 99 top-level.
- **/shop 400** (Dec 6): a category field broke Discord's 1,024-char cap; categories now split into continuation fields. /help was 20 chars from the same failure and got chunked too.
- **/setup dragging the boards** (Dec 7): running /setup in a second channel moved the staff boards there; boards now move only on an explicit channel param, and a move deletes the old board messages.
- **/settings crash on null defaults** (Dec 7): null-valued settings (channel IDs) died on numeric formatting; they render "not set".
- **Rank announced on every level-up** (Dec 6): a rank is now announced only when the rank actually changed.
- **Pay/give landing in the wallet** (Dec 6): both now credit the receiver's bank.
- **/setupranks role reorder 400/50013** (Dec 4): roles now reorder one by one to position 1; the rank block parks at the bottom automatically.
- **Dead interact GIFs** (Dec 6): waifu.pics outage; bonk moved, bully gained a fallback source.
- **Family tree label overlap** (Dec 5): unbreakable spaceless names spilled across cards; the wrap layer hard-breaks wide tokens and ellipsizes honestly.
- **Double command registration** (Dec 3): dev mode syncs guild-only while TEST_GUILD_ID is set; Testing Ground's stale guild commands were bulk-cleared on Dec 7 (99 to 0, global intact).
- **Silent failures** (Dec 3): the tree error handler explains permission failures; /setupranks and /approve defer first and self-heal duplicate roles.

---

## Deployment and launch

- Hosting: Wispbyte free tier, ~42MB of 512MB; pushing to master auto-deploys (free tier caps deploys per hour; the newest commit wins).
- The bot joined the customer's After Hours server on 2026-12-06 (after "Requires OAuth2 Code Grant" was turned off). Commands sync globally.
- The bot holds Administrator in both After Hours and the Testing Ground.
- PATCH 1.0.0.1 announcement posted by the bot into #⚠️Announcement⚠️ on 2026-12-07 (3 messages, Grimm's edits applied: Bot Engineer sign-off, Family Tree bullet, no Other Changes section), with a vague Demon King teaser inserted below the RPG section on Grimm's order, the tale set in quotes and italics.

## Verification

- Six test suites, all green at close: 785 checks (RPG 166, prefix 254, marriage 246, interact 59, phase4 51, levels 9).
- Real-loader check: 99 top-level commands, 115 walked including subcommands.
- pyflakes clean across cogs and core.

## Left open at close (Grimm's hands, by his call)

- Set the RPG channel and Adventurer role on the live server (/setup params or /edit) before the first omen week opens 2027-01-25.
- Theo's feedback and number rebalancing after live play.
- The TEMP test tools stay in, owner-gated; no keep-or-delete ruling was made.
- /take still pulls from the wallet; no ruling on moving it to the bank.

## Process notes

- Every phase shipped with its own assertion harness; the test total was the definition of done.
- Grimm directed in short live verdicts; several systems (profile layout, family tree, board shapes) went through same-day rebuild rounds driven by his screenshots.
- One process lesson is recorded plainly: on 2026-12-07 a channel was created in the customer's server without asking first. The standing rule since: no state-changing actions in any Discord server without Grimm's explicit permission. Read-only checks are fine.

*Project closed by Grimm, 2026-12-07.*

## Patch — 2026-12-08 (post-close, Grimm's order)

- **Diagnosis first:** the "commands only work in one channel" report was Discord's own application-command permissions on the customer server (all commands denied in all channels except #Bots, set in the Integrations menu), not bot code. Discord blocks bots from editing those permissions ("Bots cannot use this endpoint"), so the unlock is a server-admin flip in the Integrations menu; enforcement of the split moved into the code below.
- **Games channel gate:** new per-guild setting `games_channel_id` (/edit registry + `/setup games_channel:` param). When set, the Gambling cog's slash commands refuse anywhere else with a private pointer at the channel, and the prefix layer gates its gambling names (cf, slots, dice, hl, bj, roulette, mine) the same way. Shared helper `games_channel_block` in core/settings.py, twin of the existing RPG channel gate. Unset = gambling runs anywhere, as before.
- **/choke:** new targeted interact action (29 total). No GIF pool exists for it on nekos.best or waifu.pics, so the interact engine gained a "static" source: the spec carries 4 hand-picked, frame-verified Tenor GIF URLs and the fetcher picks from the list. Prefix form `ahc choke` included.
- **Staff-channel gate (same day, Grimm's follow-up order):** a global gate on the command tree (GateTree in bot.py). Any command carrying a core.staff predicate (staff_check, key_check, purchase_check, plus revive's owner/Key editor check, which registers itself) runs only in the guild's staff channel (the existing `shop.staff_channel_id` setting) once one is set. Exemptions on Grimm's word: /board (the ephemeral board view opens anywhere for a mod or admin) and /marryusers + /divorceusers (marrying users is a public act, not desk work). Safety: unset staff channel means anywhere, and if the set channel is deleted the gate opens rather than locking staff out. The tree error handler also learned to stay silent when a gate already sent its pointer, so a channel bounce no longer stacks a misleading generic "staff-only" followup on top (this fixes the same wart on the RPG and games gates).
- **Verification:** seven suites green, 826 checks (tools/test_gambling.py is now the channel-gate harness, 37: games gate, prefix set, staff gate with exemptions, error handler). pyflakes clean. Command count note: /choke takes the global registry to exactly 100, Discord's cap — no headroom for new top-level commands without removing or grouping one.
- **Go-live split (Grimm's hands):** restart to deploy; in each server set `games_channel_id` and `rpg_channel_id` to its games channel (#Bots on the customer server; #ahc-bot-center stays staff-only and untouched); then, customer server only, allow all channels for the app in Server Settings → Integrations → AHC. Socials then work everywhere; gambling and /rpg stay at the tables.
- **Go-live status (2026-12-08, evening):** code deployed and the staff gate verified live (Grimm's /setup from #Bots bounced to #ahc-bot-center with the single pointer message). The flip itself is BLOCKED on Theo: Grimm's admin in the customer server is temporary, his mod role cannot reach the Integrations screen, and the bot's role (position 71) sits above every human role, so he cannot kick/re-add it either — and a re-add would not reset the bot's own settings anyway. Workarounds weighed and rejected the same day: deleting #ahc-bot-center (would open the staff gate by design, but burns the boards' home) and removing the bot (impossible for him, and pointless). Full spec + runbook: CHANNEL_GATES.md. **Apply tomorrow, 2026-12-09, when Theo is around (Grimm's call).**

## 2026-12-08 (later) — Core Pipe pilot: the five gate-era bug fixes

The first full run of the Core-Skill Programming System (core-pipe + stage skills, built the same day) took the five code bugs from the morning audit through Intake, the Director Gate (Grimm's "Go for it"), Design, Build, Review, Security, and Report. Run record: ~/workspace/core-pipe-runs/2026-12-08-afterhours-bugfix-pilot/.

- **Threads:** new `gate_channel_id` resolver in core/settings.py — a thread is judged by its parent channel — applied at all five gate sites (gambling slash + prefix, RPG slash + prefix, GateTree staff gate). Only parent-matched threads pass; everything else still bounces.
- **Startup sync:** setup_hook's global sync is guarded. A failure prints a loud GLOBAL SYNC FAILED line and the bot boots on previously registered commands instead of never logging in.
- **/help:** /choke added; a regression test now asserts every interact action appears in help, so the next action cannot be forgotten silently.
- **/choke repeats:** the static fetcher takes an `avoid` URL (the last one shown for that guild+action) and excludes it when the pool has more than one entry.
- **Bounce logging:** every gate refusal prints one GATE-BOUNCE console line (kind, guild, from -> to).
- **Verification:** 842 checks green across 9 suites (two new: tools/test_channel_gates.py, tools/test_startup_sync.py), pyflakes clean. Review's first pass caught 4 defects in the new code itself, including the sync guard's missing datetime import (would have crashed inside its own handler); all fixed and re-run. Security pass on the diff: zero confirmed findings (thread pass-through does not widen any audience — a thread's viewers never exceed its parent channel's).
- **Deploy:** ships on the next restart; fold it into tomorrow's go-live restart with Theo rather than spending a separate deploy.

## 2026-12-08 (evening) — Two-tier role redesign (CSPS run, Grimm's proposal)

Grimm's model, run through the Core-Skill Programming System (run record: ~/workspace/core-pipe-runs/2026-12-08-ahc-two-tier-roles/): **the Key Role holds the editing system** (settings, prices, setup, role assignment; giftable to any member recognized as trustworthy) and **the Staff Role holds the managing system** (give/take, setlevel, boards, purchase duty). **The mod role is removed** — two tiers suffice. This also settles the /board question: the board is a managing tool, so staff-role holders open it; the customer server's one mod role becomes the staff role via /staffrole.

- core/staff.py rewritten: key_check = owner / key holders / (no key set yet) the managing tier as bootstrap; staff_check = owner / key holders / staff-role holders / Manage Server only when nothing is configured. The owner passes both tiers ALWAYS now (the old code let a set key exclude the owner from plain staff commands). is_mod + purchase_check deleted.
- Editing tier (moved to key_check): /setupranks, /setup, /settings, /edit, /editprice, /resetsetting, /staffrole, /linkrole, /setstaffchannel, /setreviverole (/keyrole and /revivecooldown were already key-gated). Managing tier (staff_check): /give, /take, /setlevel, /board, /requests, /approvepurchase, /deny, /boardwipe, /marryusers, /divorceusers, /penaltyreset.
- /modrole command deleted with its config key, parser case, /setup field and /help entry — the registry drops to 99 commands, one slot of headroom back. Copy in /setup, /settings and /help now describes the two tiers. A stored mod_role_ids override on any guild goes inert (no error); that role must be re-set as a staff role.
- Verification: 856 checks green across 10 suites (new tools/test_staff_tiers.py walks the 4 configuration states, 14 checks), pyflakes clean. Security pass on the permission core: zero confirmed findings; one informational property — while no Key Role is set, staff can set the first key (bootstrap), owner-recoverable at any time. Operational note: set the Key Role promptly in the go-live sitting.
- Deploy: next restart, folded into the 2026-12-09 go-live. After it: /keyrole for the trusted role, /staffrole naming the server's mod role as staff.

## 2026-12-08 (night) — GO-LIVE COMPLETE on the customer server

The channel-gate go-live landed a day early. Theo granted Grimm the permissions, and Grimm ran the whole sequence himself: bot restarted (both Dec 8 builds deployed: gate fixes f0c73be + two-tier roles f36b5ce, registry now 99 commands), Integrations flipped to all channels, games_channel_id and rpg_channel_id both set to #Bots (1545761169619419167) via /edit from #ahc-bot-center, Staff Role set to Senior Mod, Key Role ending on a role Grimm holds. Verification set passed: /slots bounces outside #Bots and plays inside it, /board opens anywhere for staff, /choke fires.

Field notes from the night, all verified live:
- The Discord MOBILE app's Integrations screen shows only Webhooks and Channels Followed — bot command permissions are not editable there at all. The workaround that worked: discord.com in the phone browser with Desktop site on, where Bots and Apps appears.
- The lockout loop (three times in one sitting): once any role is configured in the bot, the Manage Server fallback switches off, and access follows ONLY the roles on the account running the command. Grimm had configured roles on everyone except his own account, so the bot treated its admin as a stranger ("only staff can do this command"). Recovery each time was the designed one: the server owner passes every check unconditionally (an owner-ID check in core/staff.py, deliberately before all role logic — ownership is a status, not a permission, and cannot be granted), or a configured role gets assigned to the locked-out account. Durable lesson: the operator's own account gets the staff role FIRST, before any other role is configured.
- The two-tier split behaved exactly as specced under fire: with the key unset, the staff tier carried editing through the bootstrap; once the key was set, editing closed to everyone but its holders and the owner.

Remaining, not tonight: the Testing Ground server needs the same treatment with its own channel IDs when someone wants it (flip + its games/rpg channel settings; its role setup is independent).

## 2026-12-08 (night) — BUG CLOSED: commands trapped in #Bots

The channel-access bug is FIXED and verified live on the customer server, per Grimm ("Bug is finally fixed", 21:28 Manila). The arc: Discord's app-command permissions had every AHC command denied in every channel except #Bots, and bots cannot edit those permissions (API 403, code 20001). The fix replaced reliance on Discord's layer with the bot's own gates (9431b98, 18806eb), hardened them through the Core Pipe pilot (f0c73be), finished the two-tier role model (f36b5ce), and went live tonight: commands now run server-wide, gambling + RPG bounce to #Bots from any other channel (confirmed live by Grimm for /slots and /rpg boss, GATE-BOUNCE lines in console), staff tools bounce to #ahc-bot-center, /board opens anywhere for staff and key holders. Bug closed.

## 2026-12-11 — /edit price editor (CSPS run 2026-12-11-ahc-price-editor)

Grimm's design, Director Gate "Go" 2026-12-11. One /edit command, selection picker: rpg-price (RPG gear buy bases + fishing/mining loot sell bases), server-price (shop catalog), economy (cooldowns/rewards/bet limits; RPG entries out of that list per spec — note: non-price RPG values like recruit cost and rank pay no longer have an edit surface, flagged to Grimm). Items autocomplete pins "★ All items" first; price and multiplier both optional, at least one required; multiplier clamped x2-x10, x1 clears. Markets structurally independent: server price:/servermult:, RPG rpgprice:/rpgmult:. Legacy dotted price overrides (rpg.gear.N.price, fishing.catches.N.sell_price, mining.ores.N.sell_price) read as base until the item is edited, then fold into rpgprice: and clear. Final prices resolve into effective config (core/prices.py apply_to_cfg), so shop, catalogue, sell picker, inventory, catch worth, and RPG shop (base x daily swing x multiplier) all show/charge final. /editprice removed (registry 99 -> 98). Every edit + reset writes price_audit (who, market, item, field, old, new); All-items stamps are one transaction with per-item attributable rows. Verification: 901 checks green (856 baseline + 45 new tools/test_price_editor.py), pyflakes clean, independent review/security pass: no P0/P1; 4 P2 + 5 P3 fixed in-run except the RPG-economy surface note above. Deploy: Grimm restarts Wispbyte.

## 2026-12-11 (night) — /log bot log + second Key Role slot

Grimm's Director Gate "Go ahead and build it" 2026-12-11 20:32. Two features, registry 98 -> 99.

**/log** (Theo's ask: see who used what from the bot). One command, category picker, prefix-tagged lines: [CMD] commands (every slash invocation via on_interaction + prefix commands via on_command: who, command, channel, guild), [MOD] moderation (audit-log bans/kicks/timeouts/role updates observed via on_audit_log_entry_create, plus keyrole set/remove), [ECO] economy (every wallet movement in db.add_wallet + gambling wager/payout/net in record_game), [ERR] errors (unhandled command errors from the tree error handler). One bot_log table (core/botlog.py); price_audit stays separate. Key-role gated like /edit, staff-channel gate applies. Optional user filter, limit 1-50, newest first, ephemeral. Every log write is failure-proof: a log error never breaks the command or movement being logged.

**Second Key Role slot, Grimm's alone** (his instruction). /keyrole gains a slot picker (1 = server Key Role, 2 = Grimm's key); either slot passing means key access; owner always passes; bootstrap (managing tier can edit) only while BOTH slots are empty; clearing one slot leaves the other holding the key. Stored as key_role2_id override; core/staff.key_role_ids reads both; revive cooldown gate honors both; /settings Roles & access shows both slots.

Verification: 927 checks green (901 baseline + 26 new tools/test_log_keyrole.py: log write/read/filter/tags/failure-proof, economy instrumentation, /log gate + render, both-slot key checks, bootstrap, clear-slot), pyflakes clean, registry verified 99/100 by loading all cogs. Deploy: Grimm restarts Wispbyte. After restart: Theo uses /log category:[CMD] (optional user filter); Grimm sets his key with /keyrole action:Set slot:Slot 2 role:<his role>.

## Translator feature discussion 2026-12-21 (Theo request, not built)
- Grimm decision: stack Google free endpoint (gtx, unofficial, auto-detect, tested live) + MyMemory (human translation memory, 50K chars/day with email) as the engines; doubts AHC volume will exhaust limits; deal with breakage later if it breaks. Gemini Flash-Lite (500/day free) and Argos (~100MB/direction, 200-500MB RAM/model, tl pairs exist) discussed as later fallbacks, not v1. Urban Dictionary /slang offered, undecided.
- Design agreed in chat: right-click Translate + /translate, cache, per-user cooldown, 500-char cap, mentions stripped, circuit breaker between engines.
- Awaiting Grimm/Theo go to build. No Discord server actions taken.
- BUILT 2026-12-21 same day on Grimm go: cogs/translate.py + core/translate.py double stack, /translate (83rd slash slot) + Translate context menu, phase 3, help updated. Mock/unit/tree tests green. Live: engines worked earlier today; VM egress then 429/CAPTCHA-walled from burst testing, production (Wispbyte) live retest pending deploy. Deploy/restart not done (Grimm/Theo call). Set config translate_contact_email for MyMemory 50k tier.
- DEPLOY RULE (Grimm, 2026-12-21): every commit/push auto-restarts the Wispbyte AHC server; he turned that setting on. No manual deploy step; pushing master = live. AI pass only gates Myu's MCP management, not the auto-deploy.
- VERIFIED LIVE 2026-12-21 ~18:05 Manila: Grimm tested translator in production after auto-restart deploy, "It works perfectly." Wispbyte egress clean for engines; VM 429/CAPTCHA was local-IP only. Theo request closed.
- BUG 2026-12-21 (found in post-build review): commit 92e72c6 (10s cooldown) accidentally moved the Translate context-menu registration into unreachable code inside _cooldown_left, so right-click Translate stopped registering after that auto-restart; /translate and reply ahc translate were unaffected. Fix restores registration in __init__; verified offline: ctx_menu registered once, real bot tree holds both /translate (Command) and Translate (ContextMenu), cooldown/aliases/unload green, py_compile OK.

- 2026-12-21: Order ping feature. /setorderping (up to 5 roles, manually selected, none clears) stores order_ping_role_ids; shop request notifications ping those roles in staff channel, buyer no longer pinged. Fixed _notify_staff to use per-guild staff_channel_id via cfg_for instead of static CONFIG. Mock test passed. Pushed live same day as commit 54dfa3a on Grimm's go; pending Grimm running /setorderping to choose the roles.
- 2026-12-21: /setorderping exceeded Discord 100 slash-command cap (bot was at exactly 100), RPG cog failed to load. Folded ping roles into /setstaffchannel as ping_role1..5; all cogs load again at cap.
- 2026-12-21: Order ping roles moved into /setup as ping_role1..5 per Grimm (set only when named; re-running /setup never wipes them). /setstaffchannel back to channel-only.
- 2026-12-21: /setup ping options renamed ping_role1..5 -> boardroleping1..5 per Grimm.
- 2026-12-21: Shop board removed per Grimm (order ping makes it redundant): /board and /setstaffchannel deleted, board refresh gone, staff channel + boardroleping via /setup only. Order notification gains Buyer ID, Next step field removed. Marriage family board untouched.
- 2026-12-21: /boardwipe removed per Grimm (command, confirm view, wipe helper). Family board itself remains.
- 2026-12-21: Order notification ID is Purchase ID #n (not user ID). Marriage/divorce filings ping boardroleping roles in staff channel like shop orders. /setup boardroleping_clear:true clears ping roles; /settings shows current board role pings.
- 2026-12-21: /setstaffchannel restored per Grimm (channel-only; mods pinged in staff channel only). Board itself stays removed.
- 2026-12-21: /linkrole restored — it was accidentally deleted with the shop board section in 17129d1 (caught by guidelines audit).
