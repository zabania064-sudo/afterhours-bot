# After Hours — Discord Economy Bot 🌙

A full server economy + progression bot in Python (discord.py): virtual currency
(**AHC / AHC**), wallet & bank, daily/weekly streaks, jobs, gambling,
XP levels with rank roles, leaderboards, profiles and reputation.

## Phases (the owner's test plan)

Features unlock phase by phase. `config.json` → `enabled_phases` controls which
phases are live; a phase's commands don't exist in the server until it's approved.

- **Phase 1 — economy core (BUILT, ready to test):** chat activity rewards
  (AHC + XP, per-user cooldowns, anti-spam), **/daily** with streak bonuses,
  **/weekly**, **/work** (random night jobs), **wallet & bank**
  (/balance, /deposit, /withdraw, /pay), **leveling** with level-up bonuses and
  automatic rank roles (Lvl 5 Regular → Lvl 100 Eternal Night), staff tools
  (/give, /take for event rewards, /setupranks), **live settings editing** —
  /settings (sectioned: Economy, Fishing & mining, Marriage & family,
  Minigames, RPG, Achievements & missions, Shop prices, Roles & access),
  /edit (every cooldown and economy value in the bot: rewards, XP rates,
  bet limits, minigame prizes and timers, catch/ore sell prices, pickaxe
  stats, marriage costs, and the RPG's quest payouts, market swing, regen,
  recruit and gear prices), /editprice (shop prices), /resetsetting; edits
  are per-server, apply instantly, and survive restarts (stored as
  overrides over config.json)
- **Phase 2 — shop & profiles (BUILT):** shop with categories (Personalization,
  Roles), /buy with details, personal roles
  and role colors, custom nicknames via a staff-approval queue (/requests, /approvepurchase, /deny — denials
  refund in full), owned items shown on /profile. The catalog (names, prices,
  categories) lives in `config.json` under `shop.items`; set
  `shop.staff_channel_id` to get request notifications in a staff channel.
- **Phase 3 — gambling & rankings:** /coinflip, /slots, /dice, /highlow
  *(built)*, blackjack + roulette *(not yet)*, leaderboards *(built)*,
  achievements and missions *(not yet)*, **/help — a full command index
  grouped by category (economy, leveling, shop, gambling, staff) that only
  lists commands from phases that are switched on** *(not yet)*,
  **/colors — a preset color list (names + hex codes, tap-to-copy) so members
  can pick a personal-role color without hunting hex codes themselves**
  *(not yet)*
- **Phase 4 — activities:** /fish and /mining on cooldowns feed a stackable
  /inventory of catches and ores (config loot tables with rarities and sell
  prices), /sell and /sellall convert them to AHC, and /trade swaps items
  and AHC between members — the other side accepts or declines, and the
  swap itself is one atomic database transaction *(built)*
- **Pickaxes (2026-12-05):** six shop tiers (Wooden → Obsidian, the
  `mining.pickaxes` table) scale mining: the best owned tier swings
  automatically with a shorter cooldown, an XP multiplier and luck that
  fattens the rare half of the ore table. Pickaxes are consumable
  stacks: each has a durability in swings (25 → 800), at zero it breaks
  mid-output and the next one takes over; bare hands keep the old base
  rates. /inventory shows each stack's count and the active one's
  remaining uses; the catalogue lists them under Tools.
- **Phase 5 — marriage, family & interact (BUILT 2026-12-05):** the
  marriage system (a customer's spec): /marryrequest files a request —
  with the requirements printed on it — to the staff board; a mod runs
  the ceremony with /marryusers (both partners press their own "I do",
  the /setweddingrole spectator role is pinged to watch, big public
  announcement). Trying to marry while already married is cheating:
  blocked, fined (wallet first, then bank), and restricted from games.
  Proposing takes a wedding ring from the shop — seven tiers, from
  the Ivory Moon Pearl Ring (10 AHC) to the Obsidian Crown Diamond
  Ring (10,000,000 AHC); any tier works, and filing always sends the
  proposer's default pick (a shop-bought ring first, then the oldest
  held) — there is no way to name a tier. Filing sends the ring to
  the partner, labeled "<Tier Name> - @proposer" on their profile; it
  settles there when the wedding completes and returns to
  the proposer when it doesn't (a ringless proposal is refused before
  the cheating check, so it never draws the penalty).
  /mergebank joins a couple's banks (deposits, withdrawals, /balance
  and family checks all read the joint bank; a divorce splits it evenly,
  odd remainder to the wife). /havechild (married couples) and /adopt
  run on consent only — private in-server pings with ephemeral
  Agree/Decline, never DMs. /divorcerequest + staff-mediated
  /divorceusers (staff pick either spouse — the bot finds the open
  request) settle the penalty (paid by the requester) and the
  children. /disown lets a parent cut a child's links to both parents
  (their own marriage and children stay), and /sibling bonds two
  unrelated members as brother or sister by consent (level gate only).
  Either sibling can end the bond with /disownsibling.
  /familytree draws the family as a PNG (avatars, pink wife
  cards, blue husband cards). Every number is owner-editable in
  /settings. Plus **28 interact commands** (/kiss, /hug, /slap, /dance…)
  with random anime GIFs (nekos.best; waifu.pics for bonk/bully) and
  per-pair counters — and the **UI overhaul**: one house style
  (`core/ui.py`, moonlight-violet accent, 🌙 footer, boxed results)
  across every cog.
- **Phase 6 — the RPG (BUILT 2026-12-06):** a sealed add-on (`cogs/rpg.py`,
  its own `rpg_*` tables, design in `RPG_SPEC.md`) that touches the rest
  of the bot only through the shared AHC wallet. /rpg start picks a class
  (Warrior / Assassin / Mage — the Mage heals); characters level to 50 on
  their own EXP curve, party slots open at levels 20 and 40, and
  /rpg recruit pulls from a 15-character roster (five rarities, a Rare+
  guaranteed within 10 pulls, duplicates convert to EXP). /rpg quest runs
  instant auto-battles across ranks E–S (level band + the previous rank's
  boss to unlock), /rpg boss holds the per-tier bosses and their titles
  (titles grant matching Discord roles; the S-tier title buffs the party
  while worn). The /rpg shop is fronted by two vendors over the shared
  catalogue with a daily market — prices and quest payouts ride
  date-seeded multipliers (0.7x–1.5x), so a restart can never reroll the
  day — and the vendors keep lifetime counters and long memories. Enemy
  names rotate monthly across six batches on fixed stat templates; kills
  are counted per template, never per skin. RPG gear sits in the
  catalogue under its own shelf and is soulbound: it cannot be traded.
  Prefix mirrors: `ahc rpg profile`, `ahc rpg quest e`, `ahc rpg shop`,
  `ahc rpg recruit`, …
- **Prefix commands** *(built, alongside slash)*: typing `ahc <command>` in
  chat runs the same code as the slash version. Every member-facing
  command has a prefix form:
  - Gambling: `ahc cf 200 heads` (side defaults to heads), `ahc bj 200`,
    `ahc roulette 200 red` (or a number 0–36), `ahc slots 200`,
    `ahc dice 200`, `ahc hl 200 higher`, `ahc mine 200`
  - Economy: `ahc bal [@user]`, `ahc daily`, `ahc weekly`, `ahc work`,
    `ahc pay @user 200`, `ahc deposit 200`, `ahc withdraw 200`, `ahc rank`
  - Gathering & trading: `ahc fish`, `ahc mining`, `ahc inv`,
    `ahc sell moonfish 2`, `ahc sellall`,
    `ahc trade @user moonfish x2, 500 ahc for coal x5` (the `for` side is
    optional — without it the offer is a gift)
  - Minigames: `ahc ttt @user`, `ahc quiz`, `ahc reaction`, `ahc riddle`
  - Info & shop: `ahc profile [@user]`, `ahc rep @user`,
    `ahc lb [richest|level|earned|active|won|rep]`, `ahc missions`,
    `ahc ach`, `ahc colors`, `ahc help`, `ahc shop [category]`,
    `ahc catalogue [category|search]`,
    `ahc buy <item> [details…]` (e.g. `ahc buy role_color #DCB45F`)
  - Marriage & interact: `ahc marryrequest @partner`, `ahc mergebank`,
    `ahc havechild @member`, `ahc adopt @member`, `ahc divorcerequest`,
    `ahc familytree [@user]`, `ahc disown @member`,
    `ahc sibling @member brother`, `ahc disownsibling @member`, and every
    interact action
    (`ahc kiss @user`, `ahc dance`, …)
  Unknown commands get no reply, and prefix messages earn no chat XP.
  Staff-only commands stay slash-only. One difference: a first-time
  role-color buy needs the private role-picker menu, so `ahc buy
  role_color` points those buyers at `/buy` for that one step (nothing
  is charged). The layer lives in `cogs/prefix.py` + `core/prefix.py`
  and only answers for phases that are switched on.
- **Parked ideas** *(not scheduled, not built)*: — (marriage & family
  tree moved up into Phase 5; the output UI polish shipped with it)
- **Cards & optimization (2026-12-05):** /profile and /rank now render
  drawn Pillow cards (`core/cards.py`) — circular avatar with accent
  ring, gradient XP bar, stat grid, family line — in the MEE6/Tatsu
  rank-card style; leaderboards give the top 3 medals and the #1
  member's avatar as thumbnail. Under the hood: one shared aiohttp
  session (`core/http.py`), settings/config caching with write
  invalidation, hot-path DB indexes, and SQL-sorted boards
  (`tools/bench_opt.py` measures the message-path hot spots).
- **Item catalogue (2026-12-05):** `core/items.py` is the single item
  registry — it aggregates the shop catalog, the seven ring tiers, the
  fishing catches and the mining ores from `config.json` into one
  normalized list (id, name, category, buy/sell price, source), so no
  surface keeps its own copy of an item. Every entry also carries a
  **catalogue number** — its position in the listing (Shop, Rings,
  Fishing, Mining, Tools; config order inside each), stable across restarts.
  **/catalogue** (prefix `ahc catalogue [category|search]`) browses it
  in a paged embed with category and search filters; each page is one
  monospace table (the staff-board format) — #number, name, price (or
  "sells X" for loot) and a one-word Get column (Shop / Rings / Tools /
  Fish / Mine). /buy's autocomplete reads "Name (#n)", and both /buy and
  `ahc buy` resolve a #number, an exact id, an exact name or a unique
  partial name through the registry — an ambiguous partial lists the
  matches with their numbers and charges nothing, and a non-sold item
  refuses with how it is actually obtained. The registry is the
  foundation the planned RPG will read — a new item kind lands in
  config + the registry and every surface sees it.

## Setup

1. **Create the bot application** at https://discord.com/developers/applications
   → New Application → Bot → copy the token.
   Under Bot → Privileged Gateway Intents, enable **Server Members** and
   **Message Content**.
2. **Invite the bot** to your server (replace YOUR_CLIENT_ID):
   `https://discord.com/oauth2/authorize?client_id=YOUR_CLIENT_ID&permissions=469847120&scope=bot%20applications.commands`
3. **Configure:**
   ```bash
   cp .env.example .env   # paste the token into .env — never commit this file
   ```
   All economy numbers (rewards, cooldowns, bet limits, rank ladder, job list)
   live in `config.json` — edit freely, no code changes needed.
4. **Run:**
   ```bash
   python -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   python bot.py
   ```
5. In Discord, a staff member runs **/setupranks** once, then drags the bot's
   role above the rank roles in Server Settings → Roles.

## Hosting (24/7)

The bot is a single Python process with a local SQLite database (`data/economy.db`)
— any always-on machine works: a home PC / Raspberry Pi, an Oracle Cloud
Always Free VM, or a cheap bot host. Run it under a process supervisor
(systemd, pm2, or Docker) so it restarts itself after crashes and reboots.

## Notes

- Balances are stored per-server; the same bot can serve multiple servers.
- Gambling only ever touches the **wallet** — bank deposits are always safe.
