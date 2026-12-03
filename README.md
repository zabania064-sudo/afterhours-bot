# After Hours — Discord Economy Bot 🌙

A full server economy + progression bot in Python (discord.py): virtual currency
(**AH Credits / AHC**), wallet & bank, daily/weekly streaks, jobs, gambling,
XP levels with rank roles, leaderboards, profiles and reputation.

## What's in v1 (built)

- **Chat activity rewards** — chatting earns AHC + XP, with per-user cooldowns and
  anti-spam (minimum message length, repeated-message filter)
- **/daily** with streak bonuses, **/weekly**, **/work** (random night jobs, 1h cooldown)
- **Wallet & bank** — /balance, /deposit, /withdraw, /pay
- **Leveling** — XP curve with level-up AHC bonuses and automatic **rank roles**
  (Lvl 5 Regular → Lvl 100 Eternal Night; run /setupranks once as staff)
- **Gambling (wallet money only)** — /coinflip, /slots, /dice, /highlow,
  with min/max bets and per-user cooldowns
- **/profile** and **/rank** cards, **/rep** (one reputation point per day)
- **Leaderboards** — richest, highest level, top earners, most active,
  biggest gambling winners, most reputation
- **Staff tools** — /give and /take for event rewards (Manage Server permission)

## Roadmap (specced, not yet built)

- Blackjack and roulette
- Shop system with categories (Personalization, Roles, Privileges, Collectibles,
  Seasonal) + staff-approval request queue for role/nickname/voice-channel perks
- Fishing & mining with inventory, item trading, achievements, missions/quests

## Setup

1. **Create the bot application** at https://discord.com/developers/applications
   → New Application → Bot → copy the token.
   Under Bot → Privileged Gateway Intents, enable **Server Members** and
   **Message Content**.
2. **Invite the bot** to your server (replace YOUR_CLIENT_ID):
   `https://discord.com/oauth2/authorize?client_id=YOUR_CLIENT_ID&permissions=139586790464&scope=bot%20applications.commands`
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
