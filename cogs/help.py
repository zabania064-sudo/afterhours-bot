"""/help (only shows commands from enabled phases) and /colors (the preset
role-color palette with tap-to-copy hexes). Both are Phase 3 additions."""
import discord
from discord import app_commands
from discord.ext import commands

from core import ui
from core.config import CONFIG

SECTIONS = [
    (1, "💰 Economy", ["/balance", "/daily", "/weekly", "/work", "/deposit", "/withdraw", "/pay"]),
    (1, "⭐ Leveling", ["/rank"]),
    (2, "🛒 Shop & Profile", ["/shop", "/buy", "/catalogue", "/profile", "/rep"]),
    (3, "🎲 Gambling", ["/coinflip", "/slots", "/dice", "/highlow", "/blackjack", "/roulette", "/mine"]),
    (3, "🏆 Progress", ["/leaderboard", "/achievements", "/missions"]),
    (3, "🎨 Colors", ["/colors"]),
    (3, "💬 Community", ["/chatrevive", "/setreviverole", "/revivecooldown"]),
    (3, "🎮 Minigames", ["/tictactoe", "/quiz", "/reaction", "/riddle"]),
    (4, "🎣 Gathering", ["/fish", "/mining"]),
    (4, "🎒 Inventory", ["/inventory", "/sell", "/sellall"]),
    (4, "🤝 Trading", ["/trade"]),
    (5, "💒 Marriage & Family", ["/marryrequest", "/marryusers", "/mergebank", "/havechild", "/adopt",
                                 "/divorcerequest", "/divorceusers", "/familytree", "/setweddingrole",
                                 "/disown", "/sibling", "/disownsibling", "/penaltyreset"]),
    (5, "💞 Interact", ["/kiss", "/hug", "/cuddle", "/iloveu", "/handhold", "/feed", "/pat", "/slap",
                        "/punch", "/kick", "/bonk", "/bite", "/bully", "/yeet", "/poke", "/tickle",
                        "/highfive", "/wave", "/wink", "/stare", "/cry", "/blush", "/laugh", "/dance",
                        "/pout", "/smug", "/facepalm", "/sleep"]),
    (6, "⚔️ RPG", ["/rpg start", "/rpg profile", "/rpg characters", "/rpg party", "/rpg recruit",
                    "/rpg quest", "/rpg boss", "/rpg shop", "/rpg equip", "/rpg use", "/rpg titles",
                    "/rpg leaderboard"]),
    (1, "🛠️ Staff", ["/give", "/take", "/setlevel", "/setupranks", "/setup", "/settings", "/edit", "/editprice", "/resetsetting",
                     "/requests", "/approvepurchase", "/deny", "/setstaffchannel", "/board", "/linkrole",
                     "/addstaffrole", "/removestaffrole", "/addmodrole", "/removemodrole",
                     "/setkeyrole", "/removekeyrole"]),
]


class Help(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def help_embed(self) -> discord.Embed:
        """The full command index, shared by /help and the prefix command."""
        enabled = set(CONFIG["enabled_phases"])
        embed = ui.embed(title="🌙 After Hours — commands",
                         description="Earn AHC by chatting, working and playing. Spend them in /shop.")
        for phase, title, cmds in SECTIONS:
            if phase in enabled:
                embed.add_field(name=title, value=" ".join(f"`{c}`" for c in cmds), inline=False)
        # Prefix commands ("ahc cf 200") mirror the slash ones — list
        # only the groups whose phase is on, like the sections above.
        prefix_examples = []
        if 1 in enabled:
            prefix_examples += ["ahc bal", "ahc daily", "ahc weekly", "ahc work", "ahc rank",
                                "ahc pay @user 200", "ahc deposit 200", "ahc withdraw 200"]
        if 2 in enabled:
            prefix_examples += ["ahc shop", "ahc buy night_vip", "ahc catalogue", "ahc profile", "ahc rep @user"]
        if 3 in enabled:
            prefix_examples += ["ahc cf 200 heads", "ahc bj 200", "ahc roulette 200 red", "ahc slots 200",
                                "ahc dice 200", "ahc hl 200 higher", "ahc mine 200",
                                "ahc lb", "ahc missions", "ahc ach", "ahc colors", "ahc help",
                                "ahc ttt @user", "ahc quiz", "ahc reaction", "ahc riddle"]
        if 4 in enabled:
            prefix_examples += ["ahc fish", "ahc mining", "ahc inv", "ahc sell moonfish 2", "ahc sellall",
                                "ahc trade @user moonfish x2 for 500"]
        if 5 in enabled:
            prefix_examples += ["ahc marryrequest @partner",
                                "ahc mergebank", "ahc havechild @member",
                                "ahc adopt @member", "ahc divorcerequest", "ahc familytree",
                                "ahc disown @member", "ahc sibling @member brother",
                                "ahc disownsibling @member",
                                "ahc kiss @member", "ahc hug @member", "ahc slap @member", "ahc dance"]
        if 6 in enabled:
            prefix_examples += ["ahc rpg profile", "ahc rpg quest e", "ahc rpg shop", "ahc rpg recruit"]
        if prefix_examples:
            # The joined list rides at ~1000 chars today, one field's
            # cap is 1024 — chunk it like the shop does so the next
            # added command cannot 400 the whole help embed.
            chunks, current = [], ""
            for c in prefix_examples:
                tok = f"`{c}`"
                candidate = f"{current} · {tok}" if current else tok
                if len(candidate) > 970 and current:
                    chunks.append(current)
                    current = tok
                else:
                    current = candidate
            if current:
                chunks.append(current)
            for i, chunk in enumerate(chunks):
                embed.add_field(
                    name="⌨️ Prefix commands (no slash needed)" if i == 0
                         else "⌨️ Prefix commands (cont.)",
                    value=f"Type them straight in chat: {chunk}" if i == 0 else chunk,
                    inline=False)
        embed.set_footer(text="🌙 After Hours • Staff commands only work for staff roles (or the Key Role, when one is set).")
        return embed

    def colors_embed(self) -> discord.Embed:
        """The preset color palette, shared by /colors and the prefix command."""
        embed = ui.embed(title="🎨 Role color presets",
                         description="Tap a hex to copy it, then use it with **/buy role_color** "
                                       "(or two of them with **/buy gradient_color**).")
        presets = CONFIG["color_presets"]
        for i in range(0, len(presets), 8):
            chunk = presets[i:i + 8]
            embed.add_field(name="Presets" if i == 0 else "More presets",
                            value="\n".join(f"**{p['name']}** — `{p['hex']}`" for p in chunk), inline=True)
        return embed

    @app_commands.command(name="help", description="Every After Hours command, grouped")
    async def help(self, interaction: discord.Interaction):
        await interaction.response.send_message(embed=self.help_embed(), ephemeral=True)

    @app_commands.command(name="colors", description="Preset role colors — tap a hex to copy it, then /buy role_color")
    async def colors(self, interaction: discord.Interaction):
        await interaction.response.send_message(embed=self.colors_embed(), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Help(bot))
