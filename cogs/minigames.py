"""Minigames: /tictactoe (PvP), /quiz, /reaction, /riddle.

Solo games pay small AHC prizes from the house and sit on per-user
cooldowns so they cannot be farmed. Tic-tac-toe is member vs member;
the winner's prize has its own longer cooldown for the same reason.
"""
import asyncio
import random
import secrets
import time
from types import SimpleNamespace

import discord
from discord import app_commands
from discord.ext import commands

from core import db, ui
from core.config import CONFIG
from core.family import is_restricted, restriction_text
from core.settings import cfg_for

CODE = CONFIG["currency_code"]

# The shipped defaults for the minigame economy. The live values are
# per-server settings (config.json "minigames", editable with /edit);
# the cog resolves them through cfg_for at play time and these stay as
# the fallback shape the views and tests build against.
QUIZ_TIERS = {
    "easy": {"label": "Easy", "reward": 50, "time": 20},
    "medium": {"label": "Medium", "reward": 100, "time": 15},
    "hard": {"label": "Hard", "reward": 250, "time": 10},
}
RIDDLE_REWARD = 100
TICTACTOE_PRIZE = 100
SOLO_COOLDOWN = 300        # quiz / riddle / reaction, seconds per user
TTT_PRIZE_COOLDOWN = 600   # winner-prize cooldown per user
RIDDLE_TIME = 120          # seconds to submit a riddle answer

# Reaction payouts by speed bracket: (under this many ms, reward, label),
# fastest first, then the base reward for anything slower.
REACTION_BRACKETS = [
    (200, 100, "⚡ Inhuman."),
    (280, 75, "🔥 Godlike."),
    (360, 50, "💨 Fast."),
    (500, 25, "👍 Solid."),
]
REACTION_BASE = (10, "🐢 The chat believes in you.")

# The quiz bank, one pool per difficulty, wide scope on purpose:
# science, space, history, geography, tech, games, anime, math,
# sports, food and literature all mixed so back-to-back runs rarely
# feel like the same quiz twice.
QUIZ_BANK = {
    "easy": [
        ("Which planet is known as the Red Planet?", ["Mars", "Venus", "Jupiter", "Mercury"], "Mars"),
        ("How many sides does a hexagon have?", ["6", "5", "7", "8"], "6"),
        ("What type is Pikachu?", ["Electric", "Fire", "Water", "Grass"], "Electric"),
        ("What is the largest ocean on Earth?", ["Pacific", "Atlantic", "Indian", "Arctic"], "Pacific"),
        ("How many continents are there on Earth?", ["7", "5", "6", "8"], "7"),
        ("What is the fastest land animal?", ["Cheetah", "Lion", "Horse", "Gazelle"], "Cheetah"),
        ("Who painted the Mona Lisa?", ["Leonardo da Vinci", "Vincent van Gogh", "Pablo Picasso", "Claude Monet"], "Leonardo da Vinci"),
        ("What is the main ingredient in guacamole?", ["Avocado", "Tomato", "Onion", "Pepper"], "Avocado"),
        ("Which language is mainly spoken in Brazil?", ["Portuguese", "Spanish", "French", "Italian"], "Portuguese"),
        ("What is the capital of France?", ["Paris", "London", "Rome", "Berlin"], "Paris"),
        ("What is the chemical formula for water?", ["H2O", "CO2", "O2", "NaCl"], "H2O"),
        ("How many days are there in a leap year?", ["366", "365", "364", "367"], "366"),
        ("What is the largest mammal in the world?", ["Blue whale", "African elephant", "Giraffe", "Hippopotamus"], "Blue whale"),
        ("How many legs does a spider have?", ["8", "6", "10", "12"], "8"),
        ("At what temperature Celsius does water boil at sea level?", ["100", "90", "80", "120"], "100"),
        ("The Great Wall is in which country?", ["China", "Japan", "India", "Mongolia"], "China"),
        ("What is the capital of Japan?", ["Tokyo", "Seoul", "Beijing", "Bangkok"], "Tokyo"),
        ("What is the currency of Japan?", ["Yen", "Won", "Yuan", "Dollar"], "Yen"),
        ("How many letters are in the English alphabet?", ["26", "24", "25", "27"], "26"),
        ("What is the chemical symbol for gold?", ["Au", "Ag", "Gd", "Go"], "Au"),
    ],
    "medium": [
        ("What does CPU stand for?", ["Central Processing Unit", "Computer Personal Unit", "Central Program Utility", "Core Processing Utility"], "Central Processing Unit"),
        ("What does RAM stand for?", ["Random Access Memory", "Rapid Action Module", "Read And Modify", "Remote Access Machine"], "Random Access Memory"),
        ("What does 'www' stand for?", ["World Wide Web", "World Web Window", "Wide World Web", "Web World Wide"], "World Wide Web"),
        ("Who wrote Romeo and Juliet?", ["William Shakespeare", "Charles Dickens", "Jane Austen", "Mark Twain"], "William Shakespeare"),
        ("What year was the first iPhone released?", ["2007", "2005", "2010", "2003"], "2007"),
        ("Which anime features Goku as the main character?", ["Dragon Ball", "Naruto", "One Piece", "Bleach"], "Dragon Ball"),
        ("Which ancient country invented paper?", ["China", "Egypt", "Greece", "India"], "China"),
        ("How many minutes are there in a full day?", ["1440", "1240", "1600", "1340"], "1440"),
        ("What is 15% of 200?", ["30", "20", "25", "35"], "30"),
        ("What year did humans first land on the Moon?", ["1969", "1972", "1965", "1975"], "1969"),
        ("How many hearts does an octopus have?", ["3", "1", "2", "4"], "3"),
        ("In which game do you fight the Ender Dragon?", ["Minecraft", "Terraria", "Roblox", "Fortnite"], "Minecraft"),
        ("Which of these consoles came out first?", ["Sega Genesis", "PlayStation", "Xbox", "Nintendo Switch"], "Sega Genesis"),
        ("In chess, which piece moves in an L shape?", ["Knight", "Bishop", "Rook", "Queen"], "Knight"),
        ("What gas do plants absorb from the air?", ["Carbon dioxide", "Oxygen", "Nitrogen", "Hydrogen"], "Carbon dioxide"),
        ("How many players of one soccer team are on the field at once?", ["11", "9", "10", "12"], "11"),
        ("Which metal is liquid at room temperature?", ["Mercury", "Lead", "Tin", "Aluminum"], "Mercury"),
        ("Which is the smallest planet in our solar system?", ["Mercury", "Venus", "Mars", "Pluto"], "Mercury"),
        ("Who wrote the Harry Potter books?", ["J.K. Rowling", "J.R.R. Tolkien", "C.S. Lewis", "Roald Dahl"], "J.K. Rowling"),
        ("How many bones are in the adult human body?", ["206", "186", "226", "250"], "206"),
        ("What is the capital of Australia?", ["Canberra", "Sydney", "Melbourne", "Perth"], "Canberra"),
        ("What shape is a DNA molecule?", ["Double helix", "Single strand", "Triple helix", "Flat sheet"], "Double helix"),
    ],
    "hard": [
        ("What is the chemical symbol for tungsten?", ["W", "Tu", "Tg", "Tn"], "W"),
        ("In what year did the Berlin Wall fall?", ["1989", "1991", "1985", "1979"], "1989"),
        ("What is the smallest bone in the human body?", ["Stapes", "Phalanx", "Incus", "Hyoid"], "Stapes"),
        ("Who was the first person in space?", ["Yuri Gagarin", "Neil Armstrong", "Alan Shepard", "Valentina Tereshkova"], "Yuri Gagarin"),
        ("What is the largest moon of Saturn?", ["Titan", "Europa", "Ganymede", "Enceladus"], "Titan"),
        ("Who wrote The Odyssey?", ["Homer", "Virgil", "Sophocles", "Plato"], "Homer"),
        ("Approximately how fast does sound travel in air?", ["343 m/s", "150 m/s", "500 m/s", "1,225 m/s"], "343 m/s"),
        ("An HTTP 404 status means what?", ["Not Found", "Server Error", "Redirect", "Forbidden"], "Not Found"),
        ("What is the number 10 in binary?", ["1010", "1001", "1100", "1011"], "1010"),
        ("What is the deepest ocean trench on Earth?", ["Mariana Trench", "Tonga Trench", "Java Trench", "Puerto Rico Trench"], "Mariana Trench"),
        ("What is the capital of Iceland?", ["Reykjavik", "Oslo", "Helsinki", "Tallinn"], "Reykjavik"),
        ("In what year did World War I begin?", ["1914", "1918", "1939", "1905"], "1914"),
        ("What is the rarest human blood type?", ["AB negative", "O negative", "B negative", "A negative"], "AB negative"),
        ("The chemical symbol Fe stands for which element?", ["Iron", "Lead", "Fluorine", "Zinc"], "Iron"),
        ("Which planet has the longest day?", ["Venus", "Mercury", "Jupiter", "Neptune"], "Venus"),
        ("What is the hardest naturally occurring substance?", ["Diamond", "Quartz", "Titanium", "Obsidian"], "Diamond"),
        ("What is the largest organ of the human body?", ["Skin", "Liver", "Heart", "Brain"], "Skin"),
        ("Who developed the theory of general relativity?", ["Albert Einstein", "Isaac Newton", "Niels Bohr", "Galileo Galilei"], "Albert Einstein"),
        ("The mitochondria is known as the what of the cell?", ["Powerhouse", "Brain", "Skeleton", "Skin"], "Powerhouse"),
        ("How many squares are on a standard chessboard?", ["64", "72", "56", "48"], "64"),
    ],
}

RIDDLES = [
    ("I speak without a mouth and hear without ears. I have no body, but I come alive with wind. What am I?", ["echo"]),
    ("The more of me you take, the more you leave behind. What am I?", ["footsteps", "steps", "footprints"]),
    ("What has keys but can't open a single lock?", ["piano"]),
    ("What gets wetter the more it dries?", ["towel"]),
    ("I have cities but no houses, forests but no trees, and rivers without water. What am I?", ["map"]),
    ("What runs but never walks, has a mouth but never talks, has a bed but never sleeps?", ["river"]),
    ("What has a head and a tail but no body?", ["coin"]),
    ("What comes once in a minute, twice in a moment, but never in a thousand years?", ["letter m", "m"]),
    ("What has many teeth but can't bite?", ["comb"]),
    ("What belongs to you, but everyone else uses it more than you do?", ["your name", "name"]),
    ("What can you catch, but never throw?", ["cold", "a cold"]),
    ("What gets bigger the more you take away from it?", ["hole"]),
    ("What has one eye but can't see?", ["needle"]),
    ("What goes up but never comes down?", ["age", "your age"]),
    ("What has hands but can't clap?", ["clock"]),
    ("What can fill a room but takes up no space?", ["light"]),
    ("What has words but never speaks?", ["book", "a book"]),
    ("What is full of holes but still holds water?", ["sponge"]),
    ("What begins with T, ends with T, and has T in it?", ["teapot"]),
    ("The person who makes me has no need of me; the person who buys me has no use for me; the person who uses me can neither see nor feel me. What am I?", ["coffin"]),
]


def _norm(text: str) -> str:
    s = text.strip().lower().rstrip(".! ")
    for prefix in ("the ", "a ", "an "):
        if s.startswith(prefix):
            s = s[len(prefix):]
    return s


def _pay(guild_id: int, user_id: int, amount: int) -> None:
    if amount <= 0:
        return
    user = db.get_user(guild_id, user_id)
    db.add_wallet(guild_id, user_id, amount)
    db.update(guild_id, user_id, total_won=user["total_won"] + amount)


class Minigames(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._cd: dict[tuple[int, int, str], float] = {}

    def _cooldown_left(self, guild_id: int, user_id: int, game: str, seconds: int) -> int:
        last = self._cd.get((guild_id, user_id, game), 0.0)
        left = int(last + seconds - time.time())
        return max(0, left)

    def _stamp(self, guild_id: int, user_id: int, game: str) -> None:
        self._cd[(guild_id, user_id, game)] = time.time()

    @staticmethod
    def _ctx(guild_id: int, user):
        """A minimal interaction stand-in for the game views, which only
        read guild_id and user — the same duck-typing the gambling views
        use. `user` is the full member object (the views mention them)."""
        return SimpleNamespace(guild_id=guild_id, user=user)

    @staticmethod
    def cooldown_text(game: str, left: int) -> str:
        return f"⏳ You played {game} too recently — try again in **{left // 60}m {left % 60}s**."

    async def _cd_reject(self, interaction: discord.Interaction, game: str, left: int):
        await interaction.response.send_message(
            embed=ui.result(self.cooldown_text(game, left), refused=True), ephemeral=True)

    # ---- per-server values (config "minigames", /edit-able) ----

    @staticmethod
    def _games_cfg(guild_id: int) -> dict:
        return cfg_for(guild_id)["minigames"]

    def tiers_for(self, guild_id: int) -> dict:
        """Quiz tier specs at this server's settings: the shipped
        labels over the configured rewards and time limits."""
        tiers = self._games_cfg(guild_id)["quiz"]["tiers"]
        return {name: {"label": QUIZ_TIERS[name]["label"],
                       "reward": tiers[name]["reward"],
                       "time": tiers[name]["time_seconds"]}
                for name in QUIZ_TIERS}

    def solo_cooldown(self, guild_id: int) -> int:
        return self._games_cfg(guild_id)["solo_cooldown_seconds"]

    def ttt_prize(self, guild_id: int) -> int:
        return self._games_cfg(guild_id)["tictactoe"]["prize"]

    def reaction_table(self, guild_id: int):
        """(brackets, base) for the reaction game at this server's
        settings: the shipped speed labels over configured thresholds
        and rewards."""
        cfg = self._games_cfg(guild_id)["reaction"]
        brackets = [(cfg[f"tier{i}_ms"], cfg[f"tier{i}_reward"], REACTION_BRACKETS[i - 1][2])
                    for i in range(1, 5)]
        return brackets, (cfg["base_reward"], REACTION_BASE[1])

    # ---- shared starters (slash + prefix commands) ----
    # Each returns (error, view): the caller sends the view with its
    # intro text and stores the sent message on view.message.

    def start_quiz(self, guild_id: int, user, tier: str | None = None):
        """No tier: hand back the difficulty pick card (the cooldown is
        only checked, not stamped — picking is free). With a tier,
        serve the question straight away."""
        if is_restricted(guild_id, user.id):
            return restriction_text(guild_id, user.id), None
        left = self._cooldown_left(guild_id, user.id, "quiz", self.solo_cooldown(guild_id))
        if left:
            return self.cooldown_text("quiz", left), None
        if tier is None:
            return None, DifficultyView(self, self._ctx(guild_id, user),
                                        self.tiers_for(guild_id))
        return self.serve_quiz(guild_id, user, tier)

    def serve_quiz(self, guild_id: int, user, tier: str):
        """Stamp the cooldown and deal a question from the tier's pool.
        Called by the direct paths and by the difficulty pick itself,
        so the checks run here too in case the state moved on."""
        if is_restricted(guild_id, user.id):
            return restriction_text(guild_id, user.id), None
        left = self._cooldown_left(guild_id, user.id, "quiz", self.solo_cooldown(guild_id))
        if left:
            return self.cooldown_text("quiz", left), None
        self._stamp(guild_id, user.id, "quiz")
        question, options, answer = secrets.choice(QUIZ_BANK[tier])
        return None, QuizView(self, self._ctx(guild_id, user), tier, question, options,
                              answer, self.tiers_for(guild_id)[tier])

    def start_riddle(self, guild_id: int, user):
        if is_restricted(guild_id, user.id):
            return restriction_text(guild_id, user.id), None
        left = self._cooldown_left(guild_id, user.id, "riddle", self.solo_cooldown(guild_id))
        if left:
            return self.cooldown_text("riddle", left), None
        self._stamp(guild_id, user.id, "riddle")
        riddle_text, answers = secrets.choice(RIDDLES)
        cfg = self._games_cfg(guild_id)["riddle"]
        return None, RiddleView(self, self._ctx(guild_id, user), riddle_text, answers,
                                reward=cfg["reward"], time_seconds=cfg["time_seconds"])

    def start_reaction(self, guild_id: int, user):
        if is_restricted(guild_id, user.id):
            return restriction_text(guild_id, user.id), None
        left = self._cooldown_left(guild_id, user.id, "reaction", self.solo_cooldown(guild_id))
        if left:
            return self.cooldown_text("reaction", left), None
        self._stamp(guild_id, user.id, "reaction")
        return None, ReactionView(self, self._ctx(guild_id, user))

    def challenge_tictactoe(self, guild_id: int, challenger, opponent):
        if is_restricted(guild_id, challenger.id):
            return restriction_text(guild_id, challenger.id), None
        if opponent.id == challenger.id:
            return "You can't play against yourself.", None
        if opponent.bot:
            return "Bots don't play. Challenge a human.", None
        return None, ChallengeView(self, self._ctx(guild_id, challenger), opponent)

    # ---------- quiz ----------

    @app_commands.command(name="quiz", description="Answer a trivia question under a time limit for AHC")
    @app_commands.choices(difficulty=[
        app_commands.Choice(name="Easy", value="easy"),
        app_commands.Choice(name="Medium", value="medium"),
        app_commands.Choice(name="Hard", value="hard"),
    ])
    async def quiz(self, interaction: discord.Interaction,
                   difficulty: app_commands.Choice[str] | None = None):
        tier = difficulty.value if difficulty is not None else None
        err, view = self.start_quiz(interaction.guild_id, interaction.user, tier)
        if err:
            return await interaction.response.send_message(embed=ui.result(err, refused=True), ephemeral=True)
        if isinstance(view, DifficultyView):
            await interaction.response.send_message(
                embed=quiz_pick_embed(self.tiers_for(interaction.guild_id)), view=view)
        else:
            await interaction.response.send_message(embed=view.embed(), view=view)
        view.message = await interaction.original_response()
        if isinstance(view, QuizView):
            view.start_timer()

    # ---------- riddle ----------

    @app_commands.command(name="riddle", description="Solve a randomized riddle for AHC")
    async def riddle(self, interaction: discord.Interaction):
        err, view = self.start_riddle(interaction.guild_id, interaction.user)
        if err:
            return await interaction.response.send_message(embed=ui.result(err, refused=True), ephemeral=True)
        await interaction.response.send_message(embed=view.embed(), view=view)
        view.message = await interaction.original_response()
        view.start_timer()

    # ---------- reaction ----------

    @app_commands.command(name="reaction", description="Test your reaction speed — click the instant it turns green")
    async def reaction(self, interaction: discord.Interaction):
        err, view = self.start_reaction(interaction.guild_id, interaction.user)
        if err:
            return await interaction.response.send_message(embed=ui.result(err, refused=True), ephemeral=True)
        await interaction.response.send_message("🎯 **Reaction test** — click the button the instant it turns green...", view=view)
        view.message = await interaction.original_response()
        view.start()

    # ---------- tic-tac-toe ----------

    @app_commands.command(name="tictactoe", description="Challenge another member to tic-tac-toe")
    async def tictactoe(self, interaction: discord.Interaction, opponent: discord.Member):
        err, view = self.challenge_tictactoe(interaction.guild_id, interaction.user, opponent)
        if err:
            return await interaction.response.send_message(embed=ui.result(err, refused=True), ephemeral=True)
        await interaction.response.send_message(
            f"🎮 {interaction.user.mention} challenges {opponent.mention} to **tic-tac-toe**! "
            f"Winner takes **{self.ttt_prize(interaction.guild_id):,}** {CODE}.", view=view)
        view.message = await interaction.original_response()


# ---------------- quiz ----------------

class _Countdown:
    """Visible-countdown plumbing shared by the timed minigame cards:
    a monotonic deadline plus a background task that re-renders the
    card as its time bar drains. The view's own timeout still owns
    the final time-up edit; this only keeps the clock on screen.
    The host view provides `settled`, `message` and `embed()`."""

    _deadline: float | None = None
    _timer_task: asyncio.Task | None = None

    def _seconds_left(self, total: int) -> int:
        if self._deadline is None:
            return total
        return max(0, round(self._deadline - time.monotonic()))

    @staticmethod
    def _bar(left: int, total: int) -> str:
        filled = max(0, min(10, round(left / total * 10))) if total else 0
        return "█" * filled + "░" * (10 - filled)

    def _begin_countdown(self, total: int, interval: int):
        if self._timer_task is not None or self.message is None:
            return
        self._deadline = time.monotonic() + total
        self._timer_task = asyncio.ensure_future(self._tick(total, interval))

    async def _tick(self, total: int, interval: int):
        try:
            while not self.settled:
                await asyncio.sleep(interval)
                if self.settled or self._seconds_left(total) <= 0:
                    return
                try:
                    await self.message.edit(embed=self.embed(), view=self)
                except discord.HTTPException:
                    return
        except asyncio.CancelledError:
            pass


def quiz_pick_embed(tiers: dict | None = None) -> discord.Embed:
    """The difficulty pick card: what each tier pays and how long it
    gives, so the choice is an informed gamble. Defaults to the
    shipped tiers; callers pass the server's resolved ones."""
    tiers = tiers if tiers is not None else QUIZ_TIERS
    e = ui.embed(title="❓ Quiz — pick your difficulty")
    lines = [f"**{spec['label']}** — pays {ui.money(spec['reward'])}, {spec['time']} seconds to answer"
             for spec in tiers.values()]
    e.description = "\n".join(lines) + "\n\nHarder questions, bigger prize, less time."
    return e


class DifficultyView(discord.ui.View):
    """The quiz difficulty pick: three buttons, one per tier. Picking
    one deals the question into the same message; letting it sit for
    30 seconds just retires the buttons, no cooldown burned."""

    def __init__(self, cog: Minigames, interaction: discord.Interaction,
                 tiers: dict | None = None):
        super().__init__(timeout=30)
        self.cog = cog
        self.guild_id = interaction.guild_id
        self.user_id = interaction.user.id
        self.tiers = tiers if tiers is not None else QUIZ_TIERS
        self.message: discord.Message | None = None
        styles = {"easy": discord.ButtonStyle.secondary,
                  "medium": discord.ButtonStyle.primary,
                  "hard": discord.ButtonStyle.danger}
        for tier, spec in self.tiers.items():
            btn = discord.ui.Button(label=f"{spec['label']} · {spec['reward']:,} {CODE}",
                                    style=styles[tier])
            btn.callback = self._make_callback(tier)
            self.add_item(btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                embed=ui.result("This isn't your quiz — start your own with /quiz.", refused=True),
                ephemeral=True)
            return False
        return True

    def _make_callback(self, tier: str):
        async def cb(interaction: discord.Interaction):
            err, qview = self.cog.serve_quiz(self.guild_id, interaction.user, tier)
            if err:
                await interaction.response.send_message(
                    embed=ui.result(err, refused=True), ephemeral=True)
                return
            self.stop()
            await interaction.response.edit_message(embed=qview.embed(), view=qview)
            qview.message = interaction.message
            qview.start_timer()
        return cb

    async def on_timeout(self):
        for child in self.children:
            child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class QuizView(_Countdown, discord.ui.View):
    def __init__(self, cog: Minigames, interaction: discord.Interaction, tier: str,
                 question: str, options: list[str], answer: str,
                 spec: dict | None = None):
        spec = spec if spec is not None else QUIZ_TIERS[tier]
        super().__init__(timeout=spec["time"])
        self.cog = cog
        self.guild_id = interaction.guild_id
        self.user_id = interaction.user.id
        self.tier = tier
        self.tier_label = spec["label"]
        self.reward = spec["reward"]
        self.time_limit = spec["time"]
        self.question = question
        self.answer = answer
        self.settled = False
        self.message: discord.Message | None = None
        shuffled = list(options)
        random.shuffle(shuffled)
        for opt in shuffled:
            btn = discord.ui.Button(label=opt, style=discord.ButtonStyle.secondary)
            btn.callback = self._make_callback(opt)
            self.add_item(btn)

    def embed(self, result: str = "", state: str = "open") -> discord.Embed:
        """The quiz as a designed card: tier and question up top, the
        prize under it, and while the clock runs a draining time bar
        so the limit is visible instead of just stated. Settled
        states swap the bar for the result line and take its color."""
        color = ui.SUCCESS if state == "won" else ui.ERROR if state in ("wrong", "timeout") else ui.ACCENT
        e = ui.embed(title=f"❓ Quiz — {self.tier_label}", color=color)
        e.description = f"**{self.question}**\n\nCorrect answer pays **{self.reward:,}** {CODE}."
        if result:
            e.description += f"\n\n{result}"
        if state == "open":
            left = self._seconds_left(self.time_limit)
            e.add_field(name="⏳ Time left",
                        value=f"{self._bar(left, self.time_limit)}  **{left}s**",
                        inline=False)
        return e

    def start_timer(self):
        self._begin_countdown(self.time_limit, 3)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(embed=ui.result("This isn't your quiz — start your own with /quiz.", refused=True), ephemeral=True)
            return False
        return True

    def _make_callback(self, opt: str):
        async def cb(interaction: discord.Interaction):
            if self.settled:
                return
            self.settled = True
            for child in self.children:
                child.disabled = True
                if isinstance(child, discord.ui.Button) and child.label == self.answer:
                    child.style = discord.ButtonStyle.success
                elif isinstance(child, discord.ui.Button) and child.label == opt:
                    child.style = discord.ButtonStyle.danger
            self.stop()
            if opt == self.answer:
                _pay(self.guild_id, self.user_id, self.reward)
                result = f"✅ **Correct!** You won **{self.reward:,}** {CODE}."
                await interaction.response.edit_message(embed=self.embed(result, "won"), view=self)
            else:
                result = f"❌ Wrong — the answer was **{self.answer}**."
                await interaction.response.edit_message(embed=self.embed(result, "wrong"), view=self)
        return cb

    async def on_timeout(self):
        if self.settled:
            return
        self.settled = True
        for child in self.children:
            child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(
                    embed=self.embed(f"⏰ Time's up — the answer was **{self.answer}**.", "timeout"),
                    view=self)
            except discord.HTTPException:
                pass


# ---------------- riddle ----------------

class RiddleModal(discord.ui.Modal, title="Your answer"):
    guess = discord.ui.TextInput(label="Answer", placeholder="Type your answer...", max_length=60)

    def __init__(self, view: "RiddleView"):
        super().__init__()
        self.view_ref = view

    async def on_submit(self, interaction: discord.Interaction):
        await self.view_ref.submit_answer(interaction, str(self.guess))


class RiddleView(_Countdown, discord.ui.View):
    def __init__(self, cog: Minigames, interaction: discord.Interaction, riddle_text: str,
                 answers: list[str], reward: int = RIDDLE_REWARD,
                 time_seconds: int = RIDDLE_TIME):
        super().__init__(timeout=time_seconds)
        self.cog = cog
        self.guild_id = interaction.guild_id
        self.user_id = interaction.user.id
        self.riddle_text = riddle_text
        self.answers = answers
        self.reward = reward
        self.time_limit = time_seconds
        self.settled = False
        self.message: discord.Message | None = None

    def embed(self, result: str = "", state: str = "open") -> discord.Embed:
        """The riddle as a designed card, same treatment as the quiz:
        the riddle set apart in italics, how to answer under it, and
        a draining time bar while the clock runs."""
        color = ui.SUCCESS if state == "won" else ui.ERROR if state in ("wrong", "timeout") else ui.ACCENT
        e = ui.embed(title="🧩 Riddle", color=color)
        e.description = (f"*{self.riddle_text}*\n\nPress **Answer** and type yours. "
                         f"Correct pays **{self.reward:,}** {CODE}.")
        if result:
            e.description += f"\n\n{result}"
        if state == "open":
            left = self._seconds_left(self.time_limit)
            clock = f"{left // 60}m {left % 60:02d}s" if left >= 60 else f"{left}s"
            e.add_field(name="⏳ Time left",
                        value=f"{self._bar(left, self.time_limit)}  **{clock}**",
                        inline=False)
        return e

    def start_timer(self):
        self._begin_countdown(self.time_limit, 10)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(embed=ui.result("This isn't your riddle — start your own with /riddle.", refused=True), ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Answer", style=discord.ButtonStyle.primary)
    async def answer_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(RiddleModal(self))

    async def submit_answer(self, interaction: discord.Interaction, guess: str):
        if self.settled:
            await interaction.response.send_message(embed=ui.result("This riddle is already over.", refused=True), ephemeral=True)
            return
        self.settled = True
        for child in self.children:
            child.disabled = True
        self.stop()
        if _norm(guess) in {_norm(a) for a in self.answers}:
            _pay(self.guild_id, self.user_id, self.reward)
            result = f"✅ **Correct!** It was **{self.answers[0]}**. You won **{self.reward:,}** {CODE}."
            state = "won"
        else:
            result = f"❌ Not quite — the answer was **{self.answers[0]}**."
            state = "wrong"
        await interaction.response.defer()
        if self.message is not None:
            try:
                await self.message.edit(embed=self.embed(result, state), view=self)
            except discord.HTTPException:
                pass

    async def on_timeout(self):
        if self.settled:
            return
        self.settled = True
        for child in self.children:
            child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(
                    embed=self.embed(f"⏰ Time's up — the answer was **{self.answers[0]}**.", "timeout"),
                    view=self)
            except discord.HTTPException:
                pass


# ---------------- reaction ----------------

def reaction_reward(ms: float, brackets=None, base=None) -> tuple[int, str]:
    """(reward, label) for a reaction time: the first bracket whose
    threshold beats the time wins; anything slower takes the base.
    Defaults are the shipped table; the cog passes the server's."""
    brackets = REACTION_BRACKETS if brackets is None else brackets
    base = REACTION_BASE if base is None else base
    for threshold, reward, label in brackets:
        if ms < threshold:
            return reward, label
    return base


class ReactionView(discord.ui.View):
    def __init__(self, cog: Minigames, interaction: discord.Interaction):
        super().__init__(timeout=30)
        self.cog = cog
        self.guild_id = interaction.guild_id
        self.user_id = interaction.user.id
        self.ready_at: float | None = None
        self.settled = False
        self.message: discord.Message | None = None
        self.button = discord.ui.Button(label="Wait for it...", style=discord.ButtonStyle.secondary, disabled=True)
        self.button.callback = self._clicked
        self.add_item(self.button)

    def start(self):
        asyncio.create_task(self._arm())

    async def _arm(self):
        await asyncio.sleep(random.uniform(2.5, 6.0))
        if self.settled:
            return
        self.ready_at = time.perf_counter()
        self.button.disabled = False
        self.button.label = "CLICK!"
        self.button.style = discord.ButtonStyle.success
        if self.message is not None:
            try:
                await self.message.edit(content="🎯 **Reaction test** — NOW!", view=self)
            except discord.HTTPException:
                pass

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(embed=ui.result("This isn't your test — start your own with /reaction.", refused=True), ephemeral=True)
            return False
        return True

    async def _clicked(self, interaction: discord.Interaction):
        if self.settled or self.ready_at is None:
            return
        self.settled = True
        ms = (time.perf_counter() - self.ready_at) * 1000
        brackets, base = self.cog.reaction_table(self.guild_id)
        reward, label = reaction_reward(ms, brackets, base)
        _pay(self.guild_id, self.user_id, reward)
        self.button.disabled = True
        self.stop()
        await interaction.response.edit_message(
            content=f"🎯 **{ms:.0f} ms.** {label} You earned **{reward:,}** {CODE}.", view=self)

    async def on_timeout(self):
        if self.settled:
            return
        self.settled = True
        self.button.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(content="🎯 Too slow — the moment passed. No prize this time.", view=self)
            except discord.HTTPException:
                pass


# ---------------- tic-tac-toe ----------------

TTT_LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]


def ttt_winner(board: list[str]) -> str | None:
    for a, b, c in TTT_LINES:
        if board[a] and board[a] == board[b] == board[c]:
            return board[a]
    return None


class ChallengeView(discord.ui.View):
    def __init__(self, cog: Minigames, interaction: discord.Interaction, opponent: discord.Member):
        super().__init__(timeout=60)
        self.cog = cog
        self.guild_id = interaction.guild_id
        self.challenger = interaction.user
        self.opponent = opponent
        self.settled = False
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.opponent.id:
            await interaction.response.send_message(embed=ui.result("Only the challenged player can answer this.", refused=True), ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success)
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.settled:
            return
        self.settled = True
        self.stop()
        board = TictactoeView(self.cog, self.guild_id, self.challenger, self.opponent)
        await interaction.response.edit_message(content=board.text(), view=board)
        board.message = interaction.message

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.settled:
            return
        self.settled = True
        for child in self.children:
            child.disabled = True
        self.stop()
        await interaction.response.edit_message(
            content=f"🎮 {self.opponent.mention} declined the tic-tac-toe challenge from {self.challenger.mention}.", view=self)

    async def on_timeout(self):
        if self.settled:
            return
        self.settled = True
        for child in self.children:
            child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(content="🎮 The tic-tac-toe challenge expired unanswered.", view=self)
            except discord.HTTPException:
                pass


class TictactoeView(discord.ui.View):
    def __init__(self, cog: Minigames, guild_id: int, challenger, opponent):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id
        self.players = {"❌": challenger, "⭕": opponent}
        self.turn = "❌"
        self.board: list[str] = [""] * 9
        self.settled = False
        self.message: discord.Message | None = None
        self.cells: list[discord.ui.Button] = []
        for i in range(9):
            btn = discord.ui.Button(label="·", style=discord.ButtonStyle.secondary, row=i // 3)
            btn.callback = self._make_callback(i)
            self.cells.append(btn)
            self.add_item(btn)

    def text(self, result: str = "") -> str:
        current = self.players[self.turn]
        base = f"🎮 **Tic-tac-toe** — ❌ {self.players['❌'].mention} vs ⭕ {self.players['⭕'].mention}\nTurn: {self.turn} ({current.mention})"
        return base + (f"\n\n{result}" if result else "")

    def _make_callback(self, idx: int):
        async def cb(interaction: discord.Interaction):
            if self.settled:
                return
            if interaction.user.id != self.players[self.turn].id:
                await interaction.response.send_message(embed=ui.result("Not your turn.", refused=True), ephemeral=True)
                return
            if self.board[idx]:
                await interaction.response.send_message(embed=ui.result("That cell is taken.", refused=True), ephemeral=True)
                return
            self.board[idx] = self.turn
            btn = self.cells[idx]
            btn.label = self.turn
            btn.style = discord.ButtonStyle.primary if self.turn == "❌" else discord.ButtonStyle.danger
            btn.disabled = True
            winner = ttt_winner(self.board)
            if winner:
                await self._end(interaction, winner)
            elif all(self.board):
                await self._end(interaction, None)
            else:
                self.turn = "⭕" if self.turn == "❌" else "❌"
                await interaction.response.edit_message(content=self.text(), view=self)
        return cb

    async def _end(self, interaction: discord.Interaction, winner: str | None):
        self.settled = True
        for btn in self.cells:
            btn.disabled = True
        self.stop()
        if winner is None:
            result = "🤝 **Draw.** No prize — run it back."
        else:
            champ = self.players[winner]
            ttt = cfg_for(self.guild_id)["minigames"]["tictactoe"]
            left = self.cog._cooldown_left(self.guild_id, champ.id, "ttt_prize",
                                           ttt["prize_cooldown_seconds"])
            if left:
                result = f"🏆 {winner} {champ.mention} **wins!** (Winner prize is on cooldown for them — glory only this time.)"
            else:
                self.cog._stamp(self.guild_id, champ.id, "ttt_prize")
                _pay(self.guild_id, champ.id, ttt["prize"])
                result = f"🏆 {winner} {champ.mention} **wins {ttt['prize']:,}** {CODE}!"
        await interaction.response.edit_message(content=self.text(result), view=self)

    async def on_timeout(self):
        if self.settled:
            return
        self.settled = True
        for btn in self.cells:
            btn.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(content=self.text("⏰ Game timed out — abandoned."), view=self)
            except discord.HTTPException:
                pass


async def setup(bot: commands.Bot):
    await bot.add_cog(Minigames(bot))
