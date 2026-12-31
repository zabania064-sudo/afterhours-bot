# Watchdog Sheet — After Hours

Detection for arguments, doxxing, directed hate, and server-rule
breaks. Shadow first, opt-in rules, never punishes by itself.

## Commands (staff only)
- `/watchdog setup channel-alert:#staff channel-monitor:#general mode:shadow ping-role:@Mod`
  Set only what you name. Run again to add more monitored channels
  or ping roles.
- `/watchdog mode mode:live` — shadow / live / off
- `/watchdog status` — current settings
- `/watchdog rules rule:<rule> state:on|off` — opt a rule in or out
- `/watchdog unwatch channel:#x` — stop watching (none = watch all)
- `/watchdog unping role:@Mod` — remove ping role (none = clear all)

## Modes
- **Shadow**: detection on, alerts marked SHADOW in the alert
  channel, no ping. Tuning period, label real vs false alarm.
- **Live**: alerts real, ping roles auto-ping at heat 70+.
- **Off**: no detection.

## Heat bands
- 40 watch · 65 alert · **70 auto-ping (live)** · 85 urgent

## Rules (all OFF until opted in)
Rule 4 Scams · Rule 5 Private Information · Conduct 1 Harassment ·
Conduct 2 Hate · Conduct 3 Minor Safety (urgent, human action) ·
Conduct 4 Self-Harm Bait · Conduct 6 Pings and Spam ·
Rule 2 Disruption. Ban evasion stays human.

## Privacy
Identities stripped before AI, PII fails closed, GLM via Decart ZDR,
evidence in alerts PII-redacted, translation shown redacted.
Never deletes, never DMs flagged members, never auto-punishes.
