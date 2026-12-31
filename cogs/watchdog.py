"""Watchdog: argument radar + doxxing + directed-hate detection.
SHADOW MODE default: alerts to staff channel marked SHADOW, no ping,
never punishes, never deletes, never DMs flagged users.
Owner permission confirmed by Grimm 2026-12-31. Local only until
Grimm says commit (push = live deploy on Wispbyte)."""
import time
from collections import defaultdict, deque

import discord
from discord import app_commands
from discord.ext import commands

from core import db, detect, ui, watchdog_ai, watchdog_redact
from core.settings import cfg_for
from core.staff import staff_check

COOLDOWN_S = 600


class Watchdog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.windows = defaultdict(lambda: deque(maxlen=15))
        self.last_alert = {}
        self.mode = "shadow"  # shadow | live | off

    def _alert_channel(self, guild):
        raw = db.get_overrides(guild.id).get("watchdog_alert_channel_id")
        if raw:
            return guild.get_channel(int(raw))
        raw = cfg_for(guild.id).get("shop", {}).get("staff_channel_id")
        return guild.get_channel(int(raw)) if raw else None

    def _watched(self, guild_id, channel_id):
        raw = db.get_overrides(guild_id).get("watchdog_watch_channels", "")
        ids = [int(x) for x in raw.split(",") if x.strip().isdigit()]
        return not ids or channel_id in ids  # empty = watch all

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author.bot or not message.guild or self.mode == "off":
            return
        entry = {"author_id": message.author.id, "text": message.content,
                 "name": message.author.display_name,
                 "reply_to": (message.reference.resolved.author.id
                              if message.reference and message.reference.resolved
                              and hasattr(message.reference.resolved, "author")
                              else None)}
        self.windows[message.channel.id].append(entry)
        window = list(self.windows[message.channel.id])
        heat, signals = detect.score_window(window)
        cats = detect.detect_message(message.content)
        enabled = self._enabled_rules(message.guild.id)
        rule_hits = detect.check_rules(message.content, enabled)
        # spam/disruption velocity shapes
        recent_author = [m for m in window
                         if m["author_id"] == message.author.id]
        if "spam-pings" in enabled and (
                len(message.mentions) >= 6 or message.mention_everyone):
            rule_hits.append(("spam-pings",
                              "Conduct 6 · Pings and Spam", 60))
        if "disruption" in enabled and len(recent_author) >= 8:
            rule_hits.append(("disruption",
                              "Rule 2 · Server Disruption", 60))
        # Single-message categories alert on their own strength;
        # argument heat needs the window band.
        category, score = None, heat
        for cat, (s, _sig) in cats.items():
            if s >= 45:
                category, score = cat, max(score, s)
        if rule_hits:
            rid, rname, rscore = max(rule_hits, key=lambda h: h[2])
            category, score = rname, max(score, rscore)
            signals.append(f"rule: {rid}")
        if category is None and detect.band(heat) in ("alert", "urgent"):
            category = "argument"
        ai_only = False
        if category is None and detect.band(heat) == "watch":
            # Possible non-English violation patterns missed: let the
            # redacted AI translate-then-judge before deciding.
            category, ai_only = "argument", True
        if category is None:
            return
        key = f"{message.channel.id}:{category}"
        if time.time() - self.last_alert.get(key, 0) < COOLDOWN_S \
                and detect.band(score) != "urgent":
            return
        self.last_alert[key] = time.time()
        if not self._watched(message.guild.id, message.channel.id):
            return
        channel = self._alert_channel(message.guild)
        if not channel:
            return
        # AI context verdict: redacted, fail-closed. Joke verdict with
        # low score suppresses non-urgent alerts (the KYS-slang case).
        # AI down or uncertain redaction: software alert stands.
        import asyncio
        transcript, _map, ok = watchdog_redact.redact(window[-15:])
        verdict = None
        if ok:
            verdict = await asyncio.to_thread(
                watchdog_ai.verdict, transcript, score, signals)
        if verdict and verdict.get("verdict") == "joke" \
                and float(verdict.get("score", 10)) < 4 \
                and detect.band(score) != "urgent":
            print(f"Watchdog suppressed joke-context {category} "
                  f"heat {score:.0f}", flush=True)
            return
        if ai_only:
            # Watch-band candidate: alert only if AI confirms a real
            # category or scores it heated. No verdict = stay silent.
            if not verdict or (
                    verdict.get("category") in (None, "none")
                    and float(verdict.get("score", 0)) < 7):
                return
            if verdict.get("category") not in (None, "none"):
                category = verdict["category"]
                score = max(score, 65)
        shadow = self.mode == "shadow"
        title = (f"{'SHADOW · ' if shadow else ''}👁️ Watchdog · {category} "
                 f"in #{message.channel.name} · heat {score:.0f}")
        lines = [f"**Why:** {', '.join(sorted(set(signals))) or category}"]
        lines.append("\n".join(
            f"**{m['name']}:** {detect.redact_pii(m['text'])[:160]}"
            for m in window[-8:]))
        if verdict:
            lines.append(f"**AI verdict:** {verdict.get('verdict')} "
                         f"{verdict.get('score')}/10 · "
                         f"{verdict.get('reason', '')}")
            if verdict.get("translated"):
                lines.append(f"**Translated:** "
                             f"{detect.redact_pii(verdict['translated'])[:300]}")
        lines.append(f"[Jump to message]({message.jump_url})")
        lines.append("Shadow mode: no ping, no action taken. "
                     "Label real/false in staff chat to tune."
                     if shadow else
                     "No auto action taken. Mods decide.")
        ping = ""
        if not shadow:
            ov = db.get_overrides(message.guild.id)
            role_ids = [x for x in ov.get(
                "watchdog_ping_role_ids", "").split(",") if x.strip()]
            threshold = 70  # auto-ping threshold, fixed
            if role_ids and score >= threshold:
                ping = " ".join(f"<@&{r}>" for r in role_ids) + " "
        case = ui.result(title + "\n\n" + "\n\n".join(lines))
        if ping:
            # Header card above the case, Guild Hall pattern: the
            # summons card rides on top, the case card below it,
            # one message (Grimm, 2026-12-31).
            header = ui.embed(
                description=(
                    "**Watchdog Summons**\n"
                    f"> *Heat {score:.0f} in #{message.channel.name}. "
                    "Staff presence requested. The case is below.*"),
                color=0xC19A3D)
            header.set_author(name="❖ Watchdog")
            await channel.send(
                content=ping, embeds=[header, case],
                allowed_mentions=discord.AllowedMentions(roles=True))
        else:
            await channel.send(embed=case)


    watchdog = app_commands.Group(
        name="watchdog",
        description="Argument, doxxing, directed-hate detection (staff)")

    @watchdog.command(name="setup",
                      description="Set alert channel, watched channel, mode")
    @app_commands.check(staff_check)
    @app_commands.describe(
        channel_alert="Staff channel where alerts land",
        channel_monitor="Channel to watch (run again to add more; none = all)",
        mode="shadow (default, no ping), live, or off")
    @app_commands.choices(mode=[app_commands.Choice(name=m, value=m)
                                for m in ("shadow", "live", "off")])
    async def wd_setup(self, interaction,
                       channel_alert: app_commands.AppCommandChannel = None,
                       channel_monitor: app_commands.AppCommandChannel = None,
                       mode: app_commands.Choice[str] = None,
                       ping_role: discord.Role = None):
        guild = interaction.guild
        if channel_alert is not None:
            resolved = guild.get_channel(channel_alert.id)
            if resolved is None or not hasattr(resolved, "send"):
                await interaction.response.send_message(
                    f"⚠️ I cannot see or post in {channel_alert.name}. "
                    "Grant my role View Channel + Send Messages there.",
                    ephemeral=True)
                return
            db.set_override(guild.id, "watchdog_alert_channel_id",
                            str(channel_alert.id))
        if channel_monitor is not None:
            raw = db.get_overrides(guild.id).get(
                "watchdog_watch_channels", "")
            ids = [x for x in raw.split(",") if x.strip().isdigit()]
            if str(channel_monitor.id) not in ids:
                ids.append(str(channel_monitor.id))
            db.set_override(guild.id, "watchdog_watch_channels",
                            ",".join(ids))
        if mode is not None:
            self.mode = mode.value
        if ping_role is not None:
            raw = db.get_overrides(guild.id).get(
                "watchdog_ping_role_ids", "")
            ids = [x for x in raw.split(",") if x.strip().isdigit()]
            if str(ping_role.id) not in ids:
                ids.append(str(ping_role.id))
            db.set_override(guild.id, "watchdog_ping_role_ids",
                            ",".join(ids))
        await interaction.response.send_message(
            self._status_text(guild), ephemeral=True)

    @watchdog.command(name="status", description="Current watchdog settings")
    @app_commands.check(staff_check)
    async def wd_status(self, interaction):
        await interaction.response.send_message(
            self._status_text(interaction.guild), ephemeral=True)

    @watchdog.command(name="mode", description="shadow, live, or off")
    @app_commands.check(staff_check)
    @app_commands.choices(mode=[app_commands.Choice(name=m, value=m)
                                for m in ("shadow", "live", "off")])
    async def wd_mode(self, interaction, mode: app_commands.Choice[str]):
        self.mode = mode.value
        await interaction.response.send_message(
            self._status_text(interaction.guild), ephemeral=True)

    @watchdog.command(name="unwatch",
                      description="Stop watching a channel (none = watch all)")
    @app_commands.check(staff_check)
    async def wd_unwatch(self, interaction,
                         channel: app_commands.AppCommandChannel = None):
        guild = interaction.guild
        if channel is None:
            db.set_override(guild.id, "watchdog_watch_channels", "")
        else:
            raw = db.get_overrides(guild.id).get(
                "watchdog_watch_channels", "")
            ids = [x for x in raw.split(",")
                   if x.strip().isdigit() and x != str(channel.id)]
            db.set_override(guild.id, "watchdog_watch_channels",
                            ",".join(ids))
        await interaction.response.send_message(
            self._status_text(guild), ephemeral=True)

    def _enabled_rules(self, guild_id):
        raw = db.get_overrides(guild_id).get("watchdog_rules", "")
        return {x for x in raw.split(",") if x}

    @watchdog.command(name="rules",
                      description="Opt rules in/out of enforcement (staff)")
    @app_commands.check(staff_check)
    @app_commands.describe(rule="Rule to toggle", state="on or off")
    @app_commands.choices(
        rule=[app_commands.Choice(name=r["name"][:100], value=r["id"])
              for r in detect.SERVER_RULES],
        state=[app_commands.Choice(name=m, value=m) for m in ("on", "off")])
    async def wd_rules(self, interaction, rule: app_commands.Choice[str],
                       state: app_commands.Choice[str]):
        guild = interaction.guild
        enabled = self._enabled_rules(guild.id)
        if state.value == "on":
            enabled.add(rule.value)
        else:
            enabled.discard(rule.value)
        db.set_override(guild.id, "watchdog_rules", ",".join(sorted(enabled)))
        await interaction.response.send_message(
            self._status_text(guild), ephemeral=True)

    @watchdog.command(name="unping",
                      description="Remove a ping role (none = clear all)")
    @app_commands.check(staff_check)
    async def wd_unping(self, interaction, role: discord.Role = None):
        guild = interaction.guild
        if role is None:
            db.set_override(guild.id, "watchdog_ping_role_ids", "")
        else:
            raw = db.get_overrides(guild.id).get(
                "watchdog_ping_role_ids", "")
            ids = [x for x in raw.split(",")
                   if x.strip().isdigit() and x != str(role.id)]
            db.set_override(guild.id, "watchdog_ping_role_ids",
                            ",".join(ids))
        await interaction.response.send_message(
            self._status_text(guild), ephemeral=True)

    def _status_text(self, guild):
        ov = db.get_overrides(guild.id)
        alert = ov.get("watchdog_alert_channel_id")
        watch = ov.get("watchdog_watch_channels", "")
        return (f"👁️ Watchdog · mode **{self.mode}**\n"
                f"Alerts: {f'<#{alert}>' if alert else 'staff channel (default)'}\n"
                f"Watching: {', '.join(f'<#{i}>' for i in watch.split(',') if i) if watch else 'all channels'}\n"
                "Radar: argument heat 40 watch · 65 alert · 85 urgent, "
                "plus doxxing and directed-hate detection. "
                f"Ping: {', '.join(f'<@&{r}>' for r in ov.get('watchdog_ping_role_ids','').split(',') if r) or 'none set'} "
                f"auto-pings at heat 70+ (live only)\n"
                f"Rules enforced (opt-in): "
                f"{', '.join(sorted(self._enabled_rules(guild.id))) or 'none'}\n"
                "Shadow = marked SHADOW, no ping. Never punishes.")


async def setup(bot):
    await bot.add_cog(Watchdog(bot))
