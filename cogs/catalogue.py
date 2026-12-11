"""Item catalogue: browse every item in the bot in one place.

The entries come straight from core/items.py — the single registry that
aggregates the shop catalog, the ring tiers, the fishing catches and
the mining ores — so the catalogue can never drift from what /buy, /sell
and the future RPG read. Each page renders as one monospace table (the
staff-board format): the catalogue number leads every row and is the
buy key on this surface — feed it (or the plain name, or the item_id)
into /buy or `ahc buy` and the purchase lands on the same item.
"""
import discord
from discord import app_commands
from discord.ext import commands

from core import items, ui


def parse_query(args: list[str]) -> tuple[str | None, str | None]:
    """Split prefix-catalogue args into (category, search): a leading
    category word (shop / rings / fishing / mining / all) picks the
    bucket, everything else is search text. Pure, so both surfaces and
    the harness share one reading of the words."""
    words = list(args)
    category = None
    if words and words[0].lower() in ("all", *(c.lower() for c in items.CATEGORIES)):
        word = words.pop(0).lower()
        category = None if word == "all" else next(c for c in items.CATEGORIES if c.lower() == word)
    search = " ".join(words).strip() or None
    return category, search


# The catalogue table (ui.table, the staff-board format): the number
# leads, the price column carries the buy price or "sells X" for loot,
# and Get is the one-word source. Column widths fit the longest name
# and price in the registry today; longer values truncate with an
# ellipsis, like the boards.
_COLUMNS = [("#", 4), ("Item", 27), ("Price", 11, "r"), ("Get", 5)]
_GET = {"Shop": "Shop", "Rings": "Rings", "Tools": "Tools",
        "Fishing": "Fish", "Mining": "Mine", "RPG": "RPG"}


def _row(entry: dict) -> tuple[str, str, str, str]:
    """One catalogue entry as a table row: #number, name, price
    (the buy price, or "sells X" when it isn't sold), and the short
    source word."""
    if entry["buy_price"] is not None:
        price = f"{entry['buy_price']:,}"
    elif entry["sell_price"] is not None:
        price = f"sells {entry['sell_price']:,}"
    else:
        price = "not sold"
    return (f"#{entry['number']}", entry["name"], price, _GET[entry["source"]])


class CatalogueView(discord.ui.View):
    """Paged browser for a frozen catalogue listing: arrow buttons flip
    pages like a book (the /requests pattern); only the member who
    opened it can turn its pages."""

    PER_PAGE = 8

    def __init__(self, entries, author_id: int, heading: str):
        super().__init__(timeout=300)
        self.entries = entries
        self.author_id = author_id
        self.heading = heading
        self.page = 0

    @property
    def max_page(self) -> int:
        return max(0, (len(self.entries) - 1) // self.PER_PAGE)

    def embed(self) -> discord.Embed:
        start = self.page * self.PER_PAGE
        chunk = self.entries[start:start + self.PER_PAGE]
        block, _hidden = ui.table(_COLUMNS, [_row(e) for e in chunk])
        embed = ui.embed(title="📖 Item catalogue",
                         description=f"{self.heading} · **{len(self.entries)}** items\n{block}")
        embed.set_footer(text=f"Page {self.page + 1} of {self.max_page + 1} • "
                              f"Buy with /buy — a name, an id or the #number all work. "
                              f"Fish and ores aren't sold — the Get column says how to get them")
        self.prev_button.disabled = self.page <= 0
        self.next_button.disabled = self.page >= self.max_page
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=ui.result("This is someone else's list — run /catalogue to open your own.", refused=True),
                ephemeral=True)
            return False
        return True

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page -= 1
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        await interaction.response.edit_message(embed=self.embed(), view=self)


class Catalogue(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def heading_for(self, category: str | None, search: str | None) -> str:
        parts = [category or "All items"]
        if search:
            parts.append(f"matching “{search}”")
        return " · ".join(parts)

    @app_commands.command(name="catalogue", description="Browse every item in the bot — shop goods, rings, fish and ores, with their ids")
    @app_commands.choices(category=[app_commands.Choice(name="All", value="All")]
                          + [app_commands.Choice(name=c, value=c) for c in items.CATEGORIES])
    async def catalogue(self, interaction: discord.Interaction,
                        category: app_commands.Choice[str] | None = None,
                        search: str | None = None):
        cat = None if category is None or category.value == "All" else category.value
        entries = items.search(search, cat, interaction.guild_id)
        if not entries:
            await interaction.response.send_message(
                embed=ui.result("No items match that — try another word, or open /catalogue with no filters.",
                                refused=True, title="📖 Item catalogue"),
                ephemeral=True)
            return
        view = CatalogueView(entries, interaction.user.id, self.heading_for(cat, search))
        await interaction.response.send_message(embed=view.embed(), view=view)


async def setup(bot: commands.Bot):
    await bot.add_cog(Catalogue(bot))
