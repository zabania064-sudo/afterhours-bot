"""Phase 5 marriage assertion harness: requirement checks, ceremony
consent state, cheating penalty + game restriction, mergebank routing,
divorce math (penalty order, even split, odd remainder to the wife),
child records, family requests, tree data assembly.

Standalone:  .venv/bin/python tools/test_marriage.py   (needs
discord.py + Pillow). Uses a throwaway SQLite DB in a temp dir — never
the production data/. Exits non-zero on the first failed guarantee.
"""
import asyncio
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import db  # noqa: E402

SCRATCH = tempfile.mkdtemp(prefix="ahc-test-", dir=str(Path.home() / "workspace"))
db.DB_PATH = Path(SCRATCH) / "test.db"

from core import family, tree, ui  # noqa: E402
from core.config import CONFIG  # noqa: E402
from core.prefix import canonical, is_command  # noqa: E402
from cogs.economy import Economy  # noqa: E402
from cogs.gambling import Gambling  # noqa: E402
from cogs.marriage import ConsentView, Marriage  # noqa: E402
from cogs.minigames import Minigames  # noqa: E402

G = 222
PASS = []
MC = CONFIG["marriage"]


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError(f"FAIL: {name} {detail}")
    PASS.append(name)
    print(f"  ok: {name}")


def member(uid, name="Tester", bot=False):
    return SimpleNamespace(id=uid, display_name=name, mention=f"<@{uid}>", bot=bot,
                           display_avatar=SimpleNamespace(url="https://example.com/a.png"), roles=[])


def set_user(uid, *, level=None, bank=None, wallet=None, xp=None):
    fields = {}
    if level is not None:
        fields["level"] = level
    if bank is not None:
        fields["bank"] = bank
    if wallet is not None:
        fields["wallet"] = wallet
    if xp is not None:
        fields["xp"] = xp
    db.get_user(G, uid)
    if fields:
        db.update(G, uid, **fields)


def bank(uid):
    return db.get_user(G, uid)["bank"]


def wallet(uid):
    return db.get_user(G, uid)["wallet"]


def main():
    print("== marriage requirement checks ==")
    H, W = 5001, 5002
    set_user(H, level=10, bank=15000)
    set_user(W, level=10, bank=5000)
    check("exact thresholds pass", family.check_marry(G, H, W) == [])
    set_user(H, level=9)
    probs = family.check_marry(G, H, W)
    check("husband one level short fails on level", len(probs) == 1 and "husband" in probs[0] and "level" in probs[0], str(probs))
    set_user(H, level=10, bank=14999)
    probs = family.check_marry(G, H, W)
    check("husband 1 AHC short fails on bank", len(probs) == 1 and "husband" in probs[0] and "bank" in probs[0], str(probs))
    set_user(H, bank=15000)
    set_user(W, bank=4999)
    probs = family.check_marry(G, H, W)
    check("wife 1 AHC short fails on her lower bank bar", len(probs) == 1 and "wife" in probs[0], str(probs))
    set_user(W, bank=5000, level=3)
    probs = family.check_marry(G, H, W)
    check("wife low level fails", len(probs) == 1 and "wife" in probs[0] and "level" in probs[0], str(probs))
    set_user(W, level=10)
    check("thresholds pass again after fixes", family.check_marry(G, H, W) == [])

    print("== marriage records ==")
    mid = db.create_marriage(G, H, W, time.time())
    m = db.get_marriage(G, H)
    check("marriage found from the husband's side", m is not None and m["id"] == mid and m["wife_id"] == W)
    check("marriage found from the wife's side", db.get_marriage(G, W)["id"] == mid)
    check("an outsider has no marriage", db.get_marriage(G, 5999) is None)
    check("spouse_of resolves both ways", family.spouse_of(m, H) == W and family.spouse_of(m, W) == H)

    print("== cheating penalty + restriction ==")
    C = 5003
    set_user(C, wallet=30000, bank=40000)
    taken, until = family.apply_cheat_penalty(G, C)
    check("fine takes wallet first, then bank", taken == MC["cheat_fine"] == 50000
          and wallet(C) == 0 and bank(C) == 20000, f"taken={taken} w={wallet(C)} b={bank(C)}")
    left = family.restricted_seconds(G, C)
    check("restriction runs about a day", 86000 < left <= 86400, f"left={left}")
    err, _bet, _res, _txt = Gambling(None).flip_coin(G, C, "heads", 100)
    check("gambling refuses while restricted", err is not None and "restricted" in err.lower()
          and wallet(C) == 0, str(err))
    err, view = Minigames(None).start_quiz(G, member(C))
    check("minigames refuse while restricted", err is not None and "restricted" in err.lower() and view is None)
    D = 5004
    set_user(D, wallet=100, bank=0)
    taken, _ = family.apply_cheat_penalty(G, D)
    check("fine takes only what exists", taken == 100 and wallet(D) == 0)
    check("restriction applies even when the fine can't be paid", family.is_restricted(G, D))

    print("== mergebank + joint routing ==")
    H2, W2 = 5011, 5012
    set_user(H2, level=10, bank=10000, wallet=1000)
    set_user(W2, level=10, bank=7000, wallet=0)
    db.create_marriage(G, H2, W2, time.time())
    m2 = db.get_marriage(G, H2)
    total = family.merge_banks(G, m2)
    check("merge pools both banks", total == 17000 and bank(H2) == 0 and bank(W2) == 0)
    check("effective bank reads the joint for both spouses",
          family.effective_bank(G, H2) == 17000 and family.effective_bank(G, W2) == 17000)
    text, refused = Economy(None).do_deposit(G, H2, 500)
    check("deposit routes into the joint bank", not refused
          and family.effective_bank(G, H2) == 17500 and wallet(H2) == 500)
    text, refused = Economy(None).do_withdraw(G, W2, 2000)
    check("the other spouse withdraws from the same joint bank", not refused
          and family.effective_bank(G, W2) == 15500 and wallet(W2) == 2000)
    m2 = db.get_marriage(G, H2)
    check("re-merge is a no-op", family.merge_banks(G, m2) == 15500)

    print("== divorce: age gate ==")
    cfg = family.marriage_cfg(G)
    young = SimpleNamespace(married_at=time.time() - 3 * 86400)
    ready, days_left = family.divorce_ready(young, cfg)
    check("3-day marriage can't divorce yet", not ready and days_left == 4, f"days_left={days_left}")
    old = SimpleNamespace(married_at=time.time() - 8 * 86400)
    ready, _ = family.divorce_ready(old, cfg)
    check("8-day marriage can divorce", ready)

    print("== divorce: penalty order + odd split to the wife ==")
    H3, W3 = 5021, 5022
    set_user(H3, level=10, bank=10000, wallet=5000)
    set_user(W3, level=10, bank=7001, wallet=0)
    db.create_marriage(G, H3, W3, time.time() - 30 * 86400)
    m3 = db.get_marriage(G, H3)
    family.merge_banks(G, m3)  # joint = 17001
    summary = family.execute_divorce(G, db.get_marriage(G, H3), H3, "none")
    check("penalty paid in full", summary["penalty_paid"] == MC["divorce_penalty"] == 20000, str(summary))
    check("penalty drained wallet, then the joint",
          wallet(H3) == 0 and bank(H3) == 1000 and bank(W3) == 1001,
          f"w={wallet(H3)} hb={bank(H3)} wb={bank(W3)}")
    check("odd remainder of the split went to the wife",
          summary["split"] == {"husband": 1000, "wife": 1001}, str(summary["split"]))
    check("marriage closed", db.get_marriage(G, H3) is None)

    print("== divorce: children choices ==")
    H4, W4, K1, K2, K3 = 5031, 5032, 5033, 5034, 5035
    for uid in (H4, W4):
        set_user(uid, level=10, bank=0, wallet=0)
    db.create_marriage(G, H4, W4, time.time() - 30 * 86400)
    db.add_child(G, K1, H4, W4)
    db.add_child(G, K2, H4, W4)
    db.add_child(G, K3, H4, None)  # H4's own adoptee — not the couple's child
    family.execute_divorce(G, db.get_marriage(G, H4), W4, "dissolve")
    check("dissolve removes the couple's child links", db.get_children_of_couple(G, H4, W4) == [])
    check("dissolved children have no parents", db.get_parents(G, K1) is None and db.get_parents(G, K2) is None)
    check("a spouse's own adoptee is untouched by the divorce",
          db.get_parents(G, K3) is not None and db.get_parents(G, K3)["parent_a"] == H4)

    H5, W5, K4 = 5041, 5042, 5043
    for uid in (H5, W5):
        set_user(uid, level=10, bank=0, wallet=0)
    db.create_marriage(G, H5, W5, time.time() - 30 * 86400)
    db.add_child(G, K4, H5, W5)
    family.execute_divorce(G, db.get_marriage(G, H5), H5, "keep", keeper_id=W5)
    row = db.get_parents(G, K4)
    check("keep moves the child under the chosen parent",
          row is not None and row["parent_a"] == W5 and row["parent_b"] is None, str(dict(row) if row else None))

    print("== remarriage cooldown ==")
    check("cooldown default is 7 days", MC["divorce_remarry_cooldown_days"] == 7)
    stamp = db.last_divorced_at(G, H3)
    check("divorce stamps divorced_at for both ex-spouses",
          stamp > 0 and abs(stamp - time.time()) < 120 and db.last_divorced_at(G, W3) > 0,
          f"stamp={stamp}")
    closed = db.find_marriage_between(G, H3, W3)
    check("the closed marriage row carries the stamp",
          closed["status"] == "divorced" and closed["divorced_at"] > 0)
    check("never-married users have no divorce on record", db.last_divorced_at(G, 5999) == 0.0)
    left_h = family.remarry_cooldown_left(G, H3)
    left_w = family.remarry_cooldown_left(G, W3)
    check("both ex-spouses are on cooldown right after the divorce",
          6 * 86400 < left_h <= 7 * 86400 and 6 * 86400 < left_w <= 7 * 86400,
          f"h={left_h} w={left_w}")
    check("cooldown text explains the wait", "cooldown" in (family.remarry_block_text(G, H3) or ""))
    check("never-married users are never on cooldown",
          family.remarry_cooldown_left(G, 5999) == 0 and family.remarry_block_text(G, 5999) is None)
    mid_left = family.remarry_cooldown_left(G, H3, at=time.time() + 3 * 86400)
    check("cooldown burns down with time", 3 * 86400 < mid_left <= 4 * 86400, f"mid={mid_left}")
    check("cooldown is over a week after the divorce",
          family.remarry_cooldown_left(G, H3, at=time.time() + 8 * 86400) == 0)

    print("== remarriage cooldown: entry points ==")
    cog = Marriage(None)
    fake_guild = SimpleNamespace(id=G)
    text, refused = asyncio.run(cog.file_marry_request(
        fake_guild, member(H3, "ExHusband"), member(5090, "NewPartner")))
    check("marryrequest refuses the just-divorced filer",
          refused and "cooldown" in text and f"<@{H3}>" in text, text)
    text, refused = asyncio.run(cog.file_marry_request(
        fake_guild, member(5091, "FreshFace"), member(W3, "ExWife")))
    check("marryrequest refuses when the PARTNER is on cooldown",
          refused and "cooldown" in text and f"<@{W3}>" in text, text)
    refusal = cog._cooldown_refusal(G, member(H3, "ExHusband"), member(W3, "ExWife"))
    check("marryusers gate names both people on cooldown",
          refusal is not None and "ExHusband" in refusal and "ExWife" in refusal, str(refusal))

    conn = db._connect()  # age every divorce in the guild past the cooldown
    conn.execute("UPDATE marriages SET divorced_at = ? WHERE guild_id = ? AND status = 'divorced'",
                 (time.time() - 8 * 86400, G))
    conn.commit()
    check("cooldown gone once the wait has passed",
          family.remarry_cooldown_left(G, H3) == 0 and family.remarry_cooldown_left(G, W3) == 0)
    check("marryusers gate opens after the cooldown",
          cog._cooldown_refusal(G, member(H3, "ExHusband"), member(W3, "ExWife")) is None)
    text, refused = asyncio.run(cog.file_marry_request(
        fake_guild, member(H3, "ExHusband"), member(5092, "NewPartner")))
    check("marryrequest files again after the cooldown", not refused and "filed" in text, text)
    filed = db.find_pending_family_request(G, "marriage", H3, 5092)
    db.set_family_request_status(filed["id"], "done")  # keep the queue clean for later sections

    print("== adoption requirements + child candidate ==")
    A1 = 5051
    set_user(A1, level=14, bank=99999)
    check("adopt level gate", len(family.check_adopt(G, A1)) == 1)
    set_user(A1, level=15, bank=19999)
    check("adopt bank gate", len(family.check_adopt(G, A1)) == 1)
    set_user(A1, bank=20000)
    check("adopt thresholds pass", family.check_adopt(G, A1) == [])
    KID = 5052
    check("a parent can't be their own child",
          family.check_child_candidate(G, A1, (A1,)) is not None)
    db.add_child(G, KID, A1, None)
    check("adoptee recorded under a single parent",
          db.get_parents(G, KID)["parent_a"] == A1 and db.get_parents(G, KID)["parent_b"] is None)
    check("a child with a family can't be re-adopted",
          family.check_child_candidate(G, KID, (5099,)) is not None)
    check("a free member can be a candidate",
          family.check_child_candidate(G, 5098, (A1,)) is None)

    print("== consent view state machine ==")
    view = ConsentView(member(5061, "Partner"), "detail")
    check("consent starts undecided", view.result is None and not view.event.is_set())
    view.resolve(True)
    check("agree resolves the flow", view.result is True and view.event.is_set())
    view2 = ConsentView(member(5062, "Partner"), "detail")
    view2.resolve(False)
    view2.resolve(True)  # a second answer must not flip the first
    check("the first answer sticks", view2.result is False)

    print("== family requests ==")
    r1 = db.create_family_request(G, "marriage", 5071, 5072)
    found = db.find_pending_family_request(G, "marriage", 5072, 5071)
    check("pending request found from either direction", found is not None and found["id"] == r1)
    db.set_family_request_status(r1, "done")
    check("handled request leaves the pending list",
          db.find_pending_family_request(G, "marriage", 5071, 5072) is None
          and db.pending_family_requests(G) == [])

    print("== tree data assembly ==")
    GP1, GP2, C1, S1, GC, C2 = 7001, 7002, 7003, 7004, 7005, 7006
    db.create_marriage(G, GP1, GP2, time.time() - 900 * 86400)
    db.add_child(G, C1, GP1, GP2)
    db.add_child(G, C2, GP1, GP2)
    db.create_marriage(G, C1, S1, time.time() - 300 * 86400)
    db.add_child(G, GC, C1, S1)
    t = tree.build_tree(G, C1)
    check("tree tops at the parents' union", t["a"] == GP1 and t["b"] == GP2)
    check("roles come from the marriage record",
          t["roles"][GP1] == "husband" and t["roles"][GP2] == "wife")
    check("everyone is in the tree", tree.persons(t) == {GP1, GP2, C1, S1, GC, C2}, str(tree.persons(t)))
    placements, connectors, w, h = tree.layout(t)
    gens = {p[0]: p[3] for p in placements}
    check("generations stack: grandparents 0, couple 1, grandchild 2",
          gens[GP1] == 0 and gens[C1] == 1 and gens[S1] == 1 and gens[C2] == 1 and gens[GC] == 2, str(gens))
    check("connectors are drawn", len(connectors) >= 4)
    png = tree.render_png(t, {u: f"User {u}" for u in tree.persons(t)}, {})
    check("tree renders a PNG", png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 2000, f"bytes={len(png)}")

    print("== tree generation cap ==")
    chain = [7100 + i for i in range(9)]  # 9 generations of single parents
    for i in range(8):
        db.add_child(G, chain[i + 1], chain[i], None)
    t2 = tree.build_tree(G, chain[0])
    placements, _, _, _ = tree.layout(t2)
    deepest = max(p[3] for p in placements)
    check("expansion stops at the generation cap", deepest == tree.MAX_GEN, f"deepest={deepest}")

    print("== prefix wiring ==")
    for word in ("marryrequest", "havechild", "adopt", "divorcerequest", "familytree", "mergebank"):
        check(f"ahc {word} resolves", canonical(word) == word)
    check("ahc marry is short for marryrequest", canonical("marry") == "marryrequest")
    check("ahc divorce is short for divorcerequest", canonical("divorce") == "divorcerequest")
    check("marriage prefix lines count as commands", is_command("ahc adopt @x") and is_command("ahc mergebank"))
    check("alias lines count as commands too", is_command("ahc marry @x") and is_command("ahc divorce"))
    check("phase 5 enabled", 5 in CONFIG["enabled_phases"])
    check("marriage numbers live in config",
          MC["marry_level"] == 10 and MC["marry_husband_bank"] == 15000 and MC["marry_wife_bank"] == 5000
          and MC["adopt_level"] == 15 and MC["adopt_bank"] == 20000 and MC["divorce_penalty"] == 20000
          and MC["divorce_min_days"] == 7 and MC["cheat_fine"] == 50000 and MC["cheat_restrict_days"] == 1)

    print("== design pass: request filings are structured embeds ==")
    cog = Marriage(None)
    fake_guild = SimpleNamespace(id=G)
    H9, W9 = 7201, 7202
    text, refused = asyncio.run(cog.file_marry_request(
        fake_guild, member(H9, "Filer"), member(W9, "Partner")))
    box = cog.marry_request_embed(G, member(H9, "Filer"), member(W9, "Partner"), text, refused)
    fields = {f.name: f.value for f in box.fields}
    check("marry filing title carries the request id",
          not refused and box.title is not None and "filed" in box.title and "#" in box.title,
          str(box.title))
    check("marry filing has Couple / Requirements / Next step fields",
          {"Couple", "Requirements", "Next step"} <= set(fields), str(set(fields)))
    check("marry filing lists requirements one per line",
          "level **10**" in fields["Requirements"] and "15,000" in fields["Requirements"]
          and "5,000" in fields["Requirements"] and fields["Requirements"].count("\n") >= 3,
          fields.get("Requirements", ""))
    check("marry filing names the couple",
          f"<@{H9}>" in fields["Couple"] and f"<@{W9}>" in fields["Couple"], fields.get("Couple", ""))
    filed = db.find_pending_family_request(G, "marriage", H9, W9)
    db.set_family_request_status(filed["id"], "done")  # keep the queue clean
    text, refused = asyncio.run(cog.file_marry_request(
        fake_guild, member(H9, "Filer"), member(H9, "Filer")))
    box = cog.marry_request_embed(G, member(H9, "Filer"), member(H9, "Filer"), text, refused)
    check("refused filing is a red result box carrying the reason",
          refused and box.color == ui.ERROR and box.description == text,
          f"{box.color} {box.description}")
    H10, W10, X10 = 7211, 7212, 7213
    set_user(H10, wallet=60000)
    db.create_marriage(G, H10, W10, time.time())
    text, refused = asyncio.run(cog.file_marry_request(
        fake_guild, member(H10, "Married"), member(X10, "Third")))
    box = cog.marry_request_embed(G, member(H10, "Married"), member(X10, "Third"), text, refused)
    fields = {f.name: f.value for f in box.fields}
    check("cheating notice is a titled box with a Penalties field",
          not refused and box.title is not None and "cheating" in box.title
          and f"<@{H10}>" in fields.get("Penalties applied", ""),
          f"{box.title} {fields}")
    H11, W11 = 7221, 7222
    db.create_marriage(G, H11, W11, time.time() - 30 * 86400)
    text, refused = asyncio.run(cog.file_divorce_request(fake_guild, member(H11, "Leaver")))
    box = cog.divorce_request_embed(fake_guild, member(H11, "Leaver"), text, refused)
    fields = {f.name: f.value for f in box.fields}
    check("divorce filing is structured: couple, cost, next step",
          not refused and box.title is not None and "filed" in box.title
          and f"<@{H11}>" in fields.get("Couple", "") and f"<@{W11}>" in fields.get("Couple", "")
          and "20,000" in fields.get("Cost", "") and "Next step" in fields,
          f"{box.title} {fields}")

    print(f"\nALL {len(PASS)} CHECKS PASSED")


if __name__ == "__main__":
    try:
        main()
    finally:
        import shutil
        shutil.rmtree(SCRATCH, ignore_errors=True)
