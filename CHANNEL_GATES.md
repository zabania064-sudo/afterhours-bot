# Channel Gates — Spec and Go-Live Runbook

*Written 2026-12-08, after the day the slash commands "vanished." This is
the standing spec for which commands may run in which channels, why the
enforcement lives where it lives, and the exact steps that finish the
go-live once Theo (server owner) is around to flip one Discord setting.*

## What actually went wrong (the diagnosis, for the record)

Three separate things stacked into one confusing morning:

1. **The commands "not showing" for Grimm** was his Discord client
   holding a stale cached command list after a bot restart and global
   re-sync. The registry held all commands the whole time and other
   members' commands were landing in the console log. Clients refresh
   on their own schedule, up to about an hour.
2. **The real lock** was Discord's own application-command permissions
   on the After Hours server (Server Settings → Integrations → AHC):
   every command denied in all channels except #Bots
   (1545761169619419167), plus an allow for the AHC BOT role. That one
   app-wide entry trapped socials, economy, and staff tools alike.
3. **Bots cannot edit those permissions.** The API endpoint rejects bot
   tokens outright ("Bots cannot use this endpoint", code 20001). Only
   a human with Manage Server can change them, in the Discord UI.

Ruled out the same day: removing and re-adding the bot (the bot's role
sits at position 71, above every human role in the server, so only the
owner could kick it; re-adding needs Manage Server; and the bot's data
and settings live in its own database, so a re-add would reset only the
Discord permissions and nothing else). Deleting the staff channel
would work (see the safety properties) but burns the boards' home to
dodge a 30-second settings flip.

## The policy (Grimm, 2026-12-08)

| Commands | Where they run |
| --- | --- |
| Interactions (incl. /choke), marriage and family, /pay, /transfer, /trade, /tictactoe, /rep | Any channel |
| Look-ups: /profile, /rank, /balance, /inventory, /achievements, /familytree | Any channel |
| Everything else member-facing: /daily, /weekly, /work, /fish, /shop, /missions, ... | Any channel |
| Gambling: /coinflip, /slots, /dice, /highlow, /blackjack, /roulette, /mine (+ `ahc` prefix forms) | The games channel only (#Bots) |
| /rpg (the whole group) | The games channel only (#Bots) — games and RPG share one channel |
| Staff tools: anything carrying a staff/mod/key predicate (/setup, /edit, /give, /take, /requests, /keyrole, /staffrole, /modrole, /boardwipe, /revivecooldown, ...) | The staff channel only (#ahc-bot-center) |
| Exempt from the staff gate: /board (the ephemeral board view opens wherever a mod is standing), /marryusers, /divorceusers (marrying users is a public act, not desk work) | Any channel |

## How it is enforced (three layers, in order)

1. **Discord's app-command permissions** decide whether a command is
   offered at all. After the go-live flip they allow all channels, and
   this layer stops being the policy — it is only the on/off switch.
2. **Code gates** refuse with a single private pointer message naming
   the right channel:
   - Gambling: `Gambling.interaction_check` (slash) and the prefix
     dispatch gate, both reading the shared `games_channel_block`
     helper in core/settings.py against the `games_channel_id` setting.
   - RPG: the group's own `interaction_check` against `rpg_channel_id`
     (pre-existing pattern the games gate mirrors).
   - Staff: `GateTree.interaction_check` in bot.py. A command counts as
     a staff tool when it, or any group above it, carries a predicate
     from `core.staff.STAFF_CHECKS` (staff_check, key_check;
     revive's owner/Key editor check registers itself).
     The gate reads the existing `shop.staff_channel_id` setting and
     skips the names in `STAFF_GATE_EXEMPT`.
   - The tree error handler stays silent when a gate already sent its
     pointer, so a bounce is exactly one message, never a pointer plus
     a generic refusal.
3. **Role checks** (core/staff.py) still decide WHO may run staff
   tools, independently of where — two tiers since 2026-12-08: the
   Key Role holds the editing system (settings, prices, setup, role
   assignment) and the Staff Role holds the managing system
   (give/take, boards, purchase duty); the owner passes both, the
   Manage Server fallback applies only when nothing is configured,
   and there is no mod role anymore.

### Safety properties (deliberate, do not remove)

- A gate whose setting is unset is OPEN. Nothing changes on a server
  that never names its channels.
- A gate whose channel has been DELETED is OPEN. Staff can never lock
  themselves out of their own tools; the fix is always reachable.
- Gates explain themselves once, privately, with a pointer. No public
  shaming, no stacked errors.

### Settings involved

| Setting | Set by | Meaning |
| --- | --- | --- |
| `games_channel_id` | `/setup games_channel:` or `/edit` | Gambling runs only there. 0/null = anywhere. |
| `rpg_channel_id` | `/setup rpg_channel:` or `/edit` | /rpg runs only there. 0/null = anywhere. |
| `shop.staff_channel_id` | `/setup channel:` | Staff tools run only there; the boards live there. |

## Go-live runbook (apply when Theo is around)

State at spec time: the new code is deployed and the staff gate is
already armed on the customer server (its staff channel was set long
ago), so staff tools currently bounce to #ahc-bot-center while
Discord's permissions still trap all commands in #Bots. Members are
unaffected; the server behaves exactly as it did before the patch.

1. **Theo flips the switch** (owner only, ~30 seconds): Server
   Settings → Integrations → AHC → the permissions entry that allows
   only the Bots channel → allow all channels. (Message Grimm already
   has, ready to paste to Theo, explains it in one breath.)
2. **Grimm arms the games gate** from #ahc-bot-center, where staff
   tools now work:
   - `/edit` setting `games_channel_id`, value `1545761169619419167`
   - `/edit` setting `rpg_channel_id`, value `1545761169619419167`
   (Typing the IDs sidesteps the channel picker, which cannot search
   the fancy unicode name of the #Bots channel.)
3. **Verify the split** (two minutes):
   - /hug in Main Chat works. /daily works anywhere.
   - /slots in Main Chat bounces privately to #Bots; /slots in #Bots plays.
   - `ahc cf 100` outside #Bots bounces the same way.
   - /setup works in #ahc-bot-center and bounces from #Bots.
   - /board opens in any channel (staff only, as always).
   - /choke works on someone. For science.
4. **Testing Ground**, when convenient: same three settings with that
   server's own channel IDs (Developer Mode → long-press channel →
   Copy ID), same checklist.

## Known limits

- The bot now has exactly **100 global commands**, Discord's hard cap.
  The next new top-level command requires removing one or folding
  commands into a group first.
- The Testing Ground and the customer server run the same single bot
  instance; there is no staging deploy. Per-server behavior differs
  only through the per-guild settings above, which is what makes
  test-first possible at all.
