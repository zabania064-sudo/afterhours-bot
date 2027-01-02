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

from core import db, detect, logring, ui, watchdog_ai, watchdog_redact
from core.settings import cfg_for
from core.staff import staff_check

COOLDOWN_SHADOW_S = 60
COOLDOWN_LIVE_S = 600


class Watchdog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.windows = defaultdict(lambda: deque(maxlen=15))
        self.last_alert = {}
        self.mode = "shadow"  # shadow | live | off
        self.last_seen = None  # (ts, channel_name, heat)
        self.reactions = {}  # message_id -> {user_id: emoji}

    def _configured(self, guild_id):
        ov = db.get_overrides(guild_id)
        return bool(ov.get("watchdog_alert_channel_id")
                    and ov.get("watchdog_watch_channels"))

    def _alert_channel(self, guild):
        raw = db.get_overrides(guild.id).get("watchdog_alert_channel_id")
        return guild.get_channel(int(raw)) if raw else None

    def _watched(self, guild_id, channel_id):
        raw = db.get_overrides(guild_id).get("watchdog_watch_channels", "")
        ids = [int(x) for x in raw.split(",") if x.strip().isdigit()]
        return channel_id in ids

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author.bot or not message.guild or self.mode == "off":
            return
        if not self._configured(message.guild.id):
            return
        if not self._watched(message.guild.id, message.channel.id):
            return
        entry = {"id": message.id, "ts": time.time(), "author_id": message.author.id, "text": message.content,
                 "name": message.author.display_name,
                 "reply_to": (message.reference.resolved.author.id
                              if message.reference and message.reference.resolved
                              and hasattr(message.reference.resolved, "author")
                              else None)}
        self.windows[message.channel.id].append(entry)
        window = list(self.windows[message.channel.id])
        for e in window:
            e["reactions"] = self.reactions.get(e.get("id"), {})
        heat, signals = detect.score_window(window)
        self.last_seen = (time.time(), message.channel.name, heat)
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
        cooldown = (COOLDOWN_SHADOW_S if self.mode == "shadow"
                    else COOLDOWN_LIVE_S)
        if time.time() - self.last_alert.get(key, 0) < cooldown \
                and detect.band(score) != "urgent":
            return
        self.last_alert[key] = time.time()
        channel = self._alert_channel(message.guild)
        if not channel:
            return
        # AI context verdict: redacted, fail-closed. Joke verdict with
        # low score suppresses non-urgent alerts (the KYS-slang case).
        # AI down or uncertain redaction: software alert stands.
        import asyncio
        # AI only when software cannot read it confidently:
        # watch-band candidates, or low signal diversity. Clear
        # alert/urgent with strong signals stays software-only,
        # preserving free-tier quota (429 observed 2026-12-31).
        strong = len(set(signals)) >= 3 or detect.band(score) == "urgent"
        need_ai = ai_only or not strong
        transcript, _map, ok = watchdog_redact.redact(window[-15:])
        verdict = None
        if ok and need_ai:
            verdict = await asyncio.to_thread(
                watchdog_ai.verdict, transcript, score, signals)
        if verdict and verdict.get("verdict") == "joke" \
                and float(verdict.get("score", 10)) < 4 \
                and detect.band(score) != "urgent":
            logring.log(f"suppressed joke-context {category} heat {score:.0f}")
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
        logring.log(f"alert {category} heat {score:.0f} "
                    f"ai={'yes' if verdict else 'no'} mode={self.mode}")
        shadow = self.mode == "shadow"
        case = ui.embed(
            title=f"{'SHADOW · ' if shadow else ''}{category}",
            description="\n".join(
                f"**{m['name']}:** {detect.redact_pii(m['text'])[:160]}"
                for m in window[-8:]))
        case.add_field(name="Channel", value=message.channel.mention,
                       inline=True)
        case.add_field(name="Heat", value=f"{score:.0f}", inline=True)
        case.add_field(name="Signals",
                       value=", ".join(sorted(set(signals))) or category,
                       inline=False)
        if verdict:
            case.add_field(
                name="AI",
                value=f"{verdict.get('verdict')} {verdict.get('score')}/10"
                      + (f" · {verdict['reason']}"
                         if verdict.get("reason") else ""),
                inline=False)
            if verdict.get("translated"):
                case.add_field(
                    name="Translated",
                    value=detect.redact_pii(verdict["translated"])[:300],
                    inline=False)
        case.add_field(name="Message",
                       value=f"[Jump]({message.jump_url})", inline=True)
        ping = ""
        if not shadow:
            ov = db.get_overrides(message.guild.id)
            role_ids = [x for x in ov.get(
                "watchdog_ping_role_ids", "").split(",") if x.strip()]
            threshold = 70  # auto-ping threshold, fixed
            if role_ids and score >= threshold:
                ping = " ".join(f"<@&{r}>" for r in role_ids) + " "
        if ping:
            # Header card above the case, Guild Hall pattern: the
            # summons card rides on top, the case card below it,
            # one message (Grimm, 2026-12-31).
            header = ui.embed(
                title="Watchdog Summons",
                description=f"Heat {score:.0f} · {message.channel.mention}",
                color=0xC19A3D)
            await channel.send(
                content=ping, embeds=[header, case],
                allowed_mentions=discord.AllowedMentions(roles=True))
        else:
            await channel.send(embed=case)


    watchdog = app_commands.Group(
        name="watchdog",
        description="Watchdog (staff)")

    @watchdog.command(name="setup",
                      description="Configure Watchdog")
    @app_commands.check(staff_check)
    @app_commands.describe(
        channel_alert="Alert channel",
        channel_monitor="Monitored channels, comma-separated mentions",
        mode="shadow, live, or off",
        ping_roles="Ping roles, comma-separated mentions")
    @app_commands.choices(mode=[app_commands.Choice(name=m, value=m)
                                for m in ("shadow", "live", "off")])
    async def wd_setup(self, interaction,
                       channel_alert: app_commands.AppCommandChannel = None,
                       channel_monitor: str = None,
                       mode: app_commands.Choice[str] = None,
                       ping_roles: str = None):
        guild = interaction.guild
        if channel_alert is not None:
            resolved = guild.get_channel(channel_alert.id)
            if resolved is None or not hasattr(resolved, "send"):
                await interaction.response.send_message(
                    embed=ui.embed(
                        title="Watchdog",
                        description=f"Cannot post in "
                                    f"<#{channel_alert.id}>. Grant View "
                                    "Channel and Send Messages."),
                    ephemeral=True)
                return
            db.set_override(guild.id, "watchdog_alert_channel_id",
                            str(channel_alert.id))
        if channel_monitor is not None:
            import re
            found = re.findall(r"<#(\d+)>|(\d{15,})", channel_monitor)
            ids = [a or b for a, b in found]
            ids = [i for i in ids if guild.get_channel(int(i))]
            if not ids:
                await interaction.response.send_message(
                    embed=ui.embed(
                        title="Watchdog",
                        description="No valid channels. "
                                    "Example: #general, #chat"),
                    ephemeral=True)
                return
            db.set_override(guild.id, "watchdog_watch_channels",
                            ",".join(ids))
        if mode is not None:
            self.mode = mode.value
        if ping_roles is not None:
            import re
            found = re.findall(r"<@&(\d+)>|(\d{15,})", ping_roles)
            ids = [a or b for a, b in found]
            ids = [i for i in ids if guild.get_role(int(i))]
            if not ids:
                await interaction.response.send_message(
                    embed=ui.embed(
                        title="Watchdog",
                        description="No valid roles. "
                                    "Example: @Mod, @Admin"),
                    ephemeral=True)
                return
            db.set_override(guild.id, "watchdog_ping_role_ids",
                            ",".join(ids))
        await interaction.response.send_message(
            embed=self._status_embed(guild), ephemeral=True)

    @watchdog.command(name="status", description="Settings")
    @app_commands.check(staff_check)
    async def wd_status(self, interaction):
        await interaction.response.send_message(
            embed=self._status_embed(interaction.guild), ephemeral=True)

    @watchdog.command(name="logs", description="Internal watchdog log lines (staff)")
    @app_commands.check(staff_check)
    @app_commands.describe(lines="How many lines, default 30, max 50")
    async def wd_logs(self, interaction, lines: int = 30):
        n = max(1, min(lines, 50))
        body = "\n".join(logring.tail(n)) or "No log lines yet since restart."
        await interaction.response.send_message(
            embed=ui.embed("Watchdog Logs", f"```\n{body[-3800:]}\n```"),
            ephemeral=True)

    @watchdog.command(name="mode", description="shadow, live, or off")
    @app_commands.check(staff_check)
    @app_commands.choices(mode=[app_commands.Choice(name=m, value=m)
                                for m in ("shadow", "live", "off")])
    async def wd_mode(self, interaction, mode: app_commands.Choice[str]):
        self.mode = mode.value
        await interaction.response.send_message(
            embed=self._status_embed(interaction.guild), ephemeral=True)

    @watchdog.command(name="unwatch",
                      description="Remove a monitored channel")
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
            embed=self._status_embed(guild), ephemeral=True)

    def _enabled_rules(self, guild_id):
        raw = db.get_overrides(guild_id).get("watchdog_rules", "")
        return {x for x in raw.split(",") if x}

    @watchdog.command(name="rules",
                      description="Toggle a rule")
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
            embed=self._status_embed(guild), ephemeral=True)

    @watchdog.command(name="unping",
                      description="Remove a ping role")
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
            embed=self._status_embed(guild), ephemeral=True)

    def _status_embed(self, guild):
        ov = db.get_overrides(guild.id)
        alert = ov.get("watchdog_alert_channel_id")
        watch = [i for i in ov.get("watchdog_watch_channels", "").split(",") if i]
        roles = [r for r in ov.get("watchdog_ping_role_ids", "").split(",") if r]
        rules = sorted(self._enabled_rules(guild.id))
        e = ui.embed(title="Watchdog")
        e.add_field(name="Status",
                    value="Active" if self._configured(guild.id)
                    else "Not configured", inline=True)
        e.add_field(name="Mode", value=self.mode, inline=True)
        e.add_field(name="Alert channel",
                    value=f"<#{alert}>" if alert else "Not set",
                    inline=False)
        e.add_field(name="Monitored",
                    value=", ".join(f"<#{i}>" for i in watch) or "Not set",
                    inline=False)
        e.add_field(name="Ping roles",
                    value=", ".join(f"<@&{r}>" for r in roles) or "Not set",
                    inline=False)
        e.add_field(name="Rules",
                    value=", ".join(rules) or "None", inline=False)
        if self.last_seen:
            ts, ch, heat = self.last_seen
            e.add_field(name="Last reading",
                        value=f"#{ch} · heat {heat:.0f} · <t:{int(ts)}:R>",
                        inline=False)
        else:
            e.add_field(name="Last reading", value="None yet",
                        inline=False)
        return e

async def setup(bot):
    await bot.add_cog(Watchdog(bot))


    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload):
        if not payload.guild_id or payload.user_id == self.bot.user.id:
            return
        self.reactions.setdefault(payload.message_id, {})[
            payload.user_id] = str(payload.emoji)
        if len(self.reactions) > 500:
            self.reactions.pop(next(iter(self.reactions)))
