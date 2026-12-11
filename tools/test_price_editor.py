"""Price editor harness: /edit selection routing, multiplier clamp,
All-items stamping, market independence, base rescaling, audit rows,
non-staff refusal. Throwaway DB, never production data/."""
import asyncio
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import db  # noqa: E402

SCRATCH = tempfile.mkdtemp(prefix="ahc-test-", dir=str(Path.home() / "workspace"))
db.DB_PATH = Path(SCRATCH) / "test.db"

from core import prices  # noqa: E402
from core.settings import cfg_for  # noqa: E402
from core.staff import key_check  # noqa: E402
from cogs.admin import Admin, economy_choices, item_choices  # noqa: E402

G = 888001
OWNER, PLAIN = 1, 5
checks = 0
failures = []


def check(name, cond, extra=""):
    global checks
    checks += 1
    if not cond:
        failures.append(f"{name} {extra}")


class FakeResponse:
    def __init__(self):
        self.sent = []

    async def send_message(self, embed=None, ephemeral=False, **kw):
        self.sent.append(embed)

    def is_done(self):
        return bool(self.sent)


def interaction(uid=OWNER, selection=None):
    user = SimpleNamespace(id=uid, roles=[],
                           guild_permissions=SimpleNamespace(manage_guild=False))
    guild = SimpleNamespace(id=G, owner_id=OWNER)
    ns = SimpleNamespace(selection=selection)
    return SimpleNamespace(guild=guild, guild_id=G, user=user,
                           response=FakeResponse(), namespace=ns)


def run_edit(**kw):
    inter = interaction()
    asyncio.run(Admin.edit.callback(Admin(None), inter, **kw))
    embed = inter.response.sent[-1]
    return (embed.title or "") + " " + (embed.description or "")


# autocomplete shape
rpg_picks = item_choices("rpg-price", "")
check("rpg autocomplete caps at 25", 0 < len(rpg_picks) <= 25)
check("All items is first and unmistakable",
      rpg_picks[0].value == prices.ALL_ITEMS and "All items" in rpg_picks[0].name)
check("rpg autocomplete finds gear by name",
      any(p.value == "rpg_iron_sword" for p in item_choices("rpg-price", "iron sword")))
check("rpg autocomplete finds loot by name",
      any(p.value == "moonfish" for p in item_choices("rpg-price", "moonfish")))
srv_picks = item_choices("server-price", "")
check("server autocomplete lists shop items only",
      any(p.value == "personal_role" for p in srv_picks)
      and not any(p.value.startswith("rpg_") for p in srv_picks))
eco = economy_choices("")
check("economy autocomplete caps at 25", len(eco) == 25)
check("economy list has no RPG entries",
      not any(p.value.startswith("rpg.") or "sell_price" in p.value
              or ".price" in p.value for p in economy_choices("rpg"))
      and economy_choices("rpg gear") == [])

# multiplier clamp + refusal
before = dict(db.get_overrides(G))
out = run_edit(selection="rpg-price", items="rpg_iron_sword", multiplier=11)
check("multiplier above x10 refused", "between" in out.lower() or "x2" in out)
check("refused multiplier writes nothing", db.get_overrides(G) == before)
out = run_edit(selection="rpg-price", items="rpg_iron_sword", multiplier=1.5)
check("multiplier between x1 and x2 refused", db.get_overrides(G) == before)
out = run_edit(selection="rpg-price", items="rpg_iron_sword")
check("neither price nor multiplier refused", db.get_overrides(G) == before)
out = run_edit(selection="rpg-price", items="rpg_iron_sword", price=-5)
check("negative price refused", db.get_overrides(G) == before)
out = run_edit(selection="rpg-price", items="personal_role", multiplier=2)
check("server item refused in RPG market", db.get_overrides(G) == before)
out = run_edit(selection="rpg-price", items="x'; DROP TABLE settings;--", multiplier=2)
check("injection-shaped item id refused, no key written",
      db.get_overrides(G) == before)

# base edit + multiplier + rescaling (gear buy side)
run_edit(selection="rpg-price", items="rpg_iron_sword", price=400, multiplier=2)
st = prices.state(G, "rpg-price", "rpg_iron_sword")
check("base price stored in RPG namespace",
      db.get_overrides(G).get("rpgprice:rpg_iron_sword") == "400")
check("multiplier stored in RPG namespace",
      db.get_overrides(G).get("rpgmult:rpg_iron_sword") == "2")
check("final pre-swing price = base x multiplier", st["final"] == 800, str(st))
gear = {g["id"]: g for g in cfg_for(G)["rpg"]["gear"]}
check("effective config gear price carries base x multiplier",
      gear["rpg_iron_sword"]["price"] == 800)
run_edit(selection="rpg-price", items="rpg_iron_sword", price=500)
st = prices.state(G, "rpg-price", "rpg_iron_sword")
check("base edit rescales final price", st["final"] == 1000, str(st))

# loot sell side + legacy fold
db.set_override(G, "fishing.catches.11.sell_price", "900")  # moonfish legacy
check("legacy loot override reads as base",
      prices.state(G, "rpg-price", "moonfish")["base"] == 900)
run_edit(selection="rpg-price", items="moonfish", multiplier=3)
check("loot final sell = base x multiplier",
      prices.state(G, "rpg-price", "moonfish")["final"] == 2700)
from core import loot  # noqa: E402
check("sell catalog pays final price",
      loot.catalog_for(G)["moonfish"]["sell_price"] == 2700)
run_edit(selection="rpg-price", items="moonfish", price=1000)
check("editing loot clears legacy key (one authority)",
      "fishing.catches.11.sell_price" not in db.get_overrides(G)
      and db.get_overrides(G).get("rpgprice:moonfish") == "1000")

# x1 clears
run_edit(selection="rpg-price", items="rpg_iron_sword", multiplier=1)
check("x1 clears multiplier override",
      "rpgmult:rpg_iron_sword" not in db.get_overrides(G)
      and prices.state(G, "rpg-price", "rpg_iron_sword")["final"] == 500)

# All items stamps whole RPG market only
srv_before = {k: v for k, v in db.get_overrides(G).items()
              if k.startswith(("price:", "servermult:"))}
run_edit(selection="rpg-price", items=prices.ALL_ITEMS, multiplier=4)
check("All items stamps every RPG item",
      all(prices.state(G, "rpg-price", i["id"])["multiplier"] == 4
          for i in prices.catalog("rpg-price")))
check("All RPG stamp does not move server market",
      {k: v for k, v in db.get_overrides(G).items()
       if k.startswith(("price:", "servermult:"))} == srv_before)
run_edit(selection="rpg-price", items=prices.ALL_ITEMS, multiplier=1)
check("All items x1 clears every RPG multiplier",
      all(prices.state(G, "rpg-price", i["id"])["multiplier"] == 1
          for i in prices.catalog("rpg-price")))

# server market independence (reverse direction)
rpg_before = {k: v for k, v in db.get_overrides(G).items()
              if k.startswith(("rpgprice:", "rpgmult:"))}
run_edit(selection="server-price", items="personal_role", price=6000, multiplier=2)
check("server final = base x multiplier",
      prices.state(G, "server-price", "personal_role")["final"] == 12000)
shop = {i["id"]: i for i in cfg_for(G)["shop"]["items"]}
check("effective shop price is final", shop["personal_role"]["price"] == 12000)
check("server edit does not move RPG market",
      {k: v for k, v in db.get_overrides(G).items()
       if k.startswith(("rpgprice:", "rpgmult:"))} == rpg_before)

# economy still works, RPG keys refused there
run_edit(selection="economy", setting="daily.base", value="250")
check("economy edit writes", cfg_for(G)["daily"]["base"] == 250)
out = run_edit(selection="economy", setting="rpg.recruit_cost", value="5")
check("RPG key refused under economy", cfg_for(G)["rpg"]["recruit_cost"] != 5)

# audit rows
rows = db.price_audit_rows(G)
check("audit rows written", len(rows) >= 8, str(len(rows)))
check("audit row carries who/market/item/old/new",
      any(r["actor_id"] == OWNER and r["market"] == "rpg-price"
          and r["item_id"] == "rpg_iron_sword" and r["field"] == "multiplier"
          for r in rows))
check("audit rows for ALL stamp attributable",
      any(r["field"].endswith("(ALL)") and r["item_id"] == "rpg_iron_sword"
          for r in db.price_audit_rows(G)))

# non-staff refusal (key_check is the command gate)
check("plain member fails key_check", key_check(interaction(PLAIN)) is False)
check("/edit carries key_check", key_check in Admin.edit.checks)
check("/editprice command removed", not hasattr(Admin, "editprice"))


# --- review fixes: cross-params, bogus market, corrupt rows, reset audit ---
out = run_edit(selection="rpg-price", items="rpg_iron_sword", price=100, setting="daily.reward", value="5")
check("cross-selection params refused", "leave setting/value empty" in out)
out = run_edit(selection="economy", setting="daily.reward", value="500", price=100)
check("economy cross params refused", "leave items" in out)
text, refused = prices.apply_edit(G, 1, "bogus-market", "x", 1, None)
check("bogus market refused, no crash", refused)
db.set_override(G, "rpgmult:rpg_iron_sword", "nan")
check("corrupt stored multiplier reads as default", prices.state(G, "rpg-price", "rpg_iron_sword")["multiplier"] == 1)
db.clear_override(G, "rpgmult:rpg_iron_sword")
from cogs.inventory import sell_choices
base = prices.state(G, "rpg-price", "moonfish")["base"]
run_edit(selection="rpg-price", items="moonfish", multiplier=4)
labels = [c.name for c in sell_choices(G, "moon")]
check("sell picker shows final price", any(f"{base * 4:,}" in label for label in labels))
run_edit(selection="rpg-price", items="moonfish", multiplier=1)
legacy_key = prices._legacy_key("moonfish")
db.set_override(G, legacy_key, "777")
run_edit(selection="rpg-price", items="moonfish", price=555)
db.set_override(G, legacy_key, "777")
class FakeResp2:
    async def send_message(self, **kw): self.kw = kw
class FakeInter2:
    guild_id = G
    user = type("U", (), {"id": 4242})()
    response = FakeResp2()
asyncio.run(Admin.resetsetting.callback(Admin(None), FakeInter2(), "rpgprice:moonfish"))
ov = db.get_overrides(G)
check("reset clears namespaced + legacy pair", "rpgprice:moonfish" not in ov and legacy_key not in ov)
check("reset audited", any(r["field"] == "reset" for r in db.price_audit_rows(G)))

print(f"{checks - len(failures)}/{checks} checks passed")
for f in failures:
    print("FAIL:", f)
sys.exit(1 if failures else 0)
