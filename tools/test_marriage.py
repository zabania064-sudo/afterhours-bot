"""Phase 5 marriage assertion harness: requirement checks, ceremony
consent state, cheating penalty + game restriction, mergebank routing,
divorce math (penalty order, even split, odd remainder to the wife),
child records, family requests, tree data assembly.

Standalone:  .venv/bin/python tools/test_marriage.py   (needs
discord.py + Pillow). Uses a throwaway SQLite DB in a temp dir — never
the production data/. Exits non-zero on the first failed guarantee.
"""
import asyncio
import inspect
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
from cogs.marriage import CeremonyView, ConsentView, Marriage, _date  # noqa: E402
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
    db.add_ring(G, H3)    # proposals take a ring now — the gate precedes the cooldown
    db.add_ring(G, 5091)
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
    set_user(H3, level=10, bank=15000)  # the requirements gate: both must qualify
    set_user(5092, level=10, bank=5000)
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
          and MC["divorce_min_days"] == 7 and MC["cheat_fine"] == 50000 and MC["cheat_restrict_seconds"] == 86400)

    print("== design pass: request filings are structured embeds ==")
    cog = Marriage(None)
    fake_guild = SimpleNamespace(id=G)
    H9, W9 = 7201, 7202
    db.add_ring(G, H9)
    set_user(H9, level=10, bank=15000)  # the requirements gate: both must qualify
    set_user(W9, level=10, bank=5000)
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
    db.add_ring(G, H10)  # ringed, so the filing reaches the cheating path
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

    print("== divorceusers: staff name a person, not a request number ==")
    cog = Marriage(None)
    req, marriage, error = cog.resolve_divorce(G, 5999)
    check("an unmarried member resolves to the no-marriage refusal",
          req is None and marriage is None and error is not None and "active marriage" in error,
          str(error))
    H20, W20 = 7301, 7302
    db.create_marriage(G, H20, W20, time.time() - 30 * 86400)
    req, marriage, error = cog.resolve_divorce(G, H20)
    check("a married member with no filing resolves to the no-request refusal",
          req is None and error is not None and "no divorce request" in error, str(error))
    text, refused = asyncio.run(cog.file_divorce_request(fake_guild, member(H20, "Filer")))
    check("the divorce filing itself still works", not refused, text)
    req, marriage, error = cog.resolve_divorce(G, W20)
    check("resolving via the OTHER spouse finds the same open request",
          error is None and req is not None and req["user_id"] == H20
          and marriage is not None and marriage["husband_id"] == H20,
          f"req={req} error={error}")
    db.set_family_request_status(req["id"], "done")  # keep the queue clean

    print("== disown: upward links cut, the child's own family stays ==")
    P1, P2, KID, KSP, GK = 7311, 7312, 7313, 7314, 7315
    db.add_child(G, KID, P1, P2)
    db.create_marriage(G, KID, KSP, time.time())
    db.add_child(G, GK, KID, KSP)
    text, refused = cog.do_disown(G, member(7399, "Stranger"), member(KID, "Kid"))
    check("a non-parent can't disown", refused and "isn't your recorded child" in text, text)
    text, refused = cog.do_disown(G, member(P1, "Parent"), member(P1, "Parent"))
    check("self-disown is refused", refused and "yourself" in text, text)
    text, refused = cog.do_disown(G, member(P2, "OtherParent"), member(KID, "Kid"))
    check("either recorded parent can disown", not refused, text)
    check("the child's links to BOTH parents are gone",
          db.get_parents(G, KID) is None
          and all(r["child_id"] != KID for r in db.get_children(G, P1))
          and all(r["child_id"] != KID for r in db.get_children(G, P2)))
    check("the disowned child's own children keep their parents",
          db.get_parents(G, GK) is not None and db.get_parents(G, GK)["parent_a"] == KID)
    check("the disowned child's marriage is untouched", db.get_marriage(G, KID) is not None)
    text, refused = cog.do_disown(G, member(P1, "Parent"), member(KID, "Kid"))
    check("disowning twice is refused — no longer their child", refused, text)

    print("== siblings: the level gate and the relation guards ==")
    check("sibling level default is 10", MC["sibling_level"] == 10)
    S1, S2 = 7321, 7322
    set_user(S1, level=9)
    set_user(S2, level=10)
    problem = family.check_sibling(G, S1, S2)
    check("asker below the level gate refuses", problem is not None and "level" in problem, str(problem))
    set_user(S1, level=10)
    set_user(S2, level=9)
    problem = family.check_sibling(G, S1, S2)
    check("target below the level gate refuses", problem is not None and "level" in problem, str(problem))
    set_user(S2, level=10)
    check("both at the gate pass", family.check_sibling(G, S1, S2) is None)
    HS, WS = 7333, 7334
    set_user(HS, level=10)
    set_user(WS, level=10)
    db.create_marriage(G, HS, WS, time.time())
    problem = family.check_sibling(G, HS, WS)
    check("spouses can't also be siblings", problem is not None and "married" in problem, str(problem))
    PG, CG = 7331, 7332
    set_user(PG, level=10)
    set_user(CG, level=10)
    db.add_child(G, CG, PG, None)
    problem = family.check_sibling(G, PG, CG)
    check("a parent can't sibling their child", problem is not None and "child" in problem, str(problem))
    problem = family.check_sibling(G, CG, PG)
    check("a child can't sibling their parent", problem is not None and "parent" in problem, str(problem))
    db.add_sibling(G, S1, S2, "brother")
    problem = family.check_sibling(G, S2, S1)
    check("already siblings refuses, from either side",
          problem is not None and "already siblings" in problem, str(problem))
    link = db.get_sibling_link(G, S2, S1)
    check("the link stores asker, target and the chosen word",
          link is not None and link["user_a"] == S1 and link["user_b"] == S2
          and link["relation"] == "brother", str(dict(link) if link else None))
    check("get_siblings lists the bond for both members",
          len(db.get_siblings(G, S1)) == 1 and len(db.get_siblings(G, S2)) == 1
          and db.sibling_other(db.get_siblings(G, S2)[0], S2) == S1)

    print("== siblings: consent flow, accept and decline at the DB level ==")

    class FakeMessage:
        def __init__(self, content=None, kwargs=None):
            self.content = content
            self.kwargs = kwargs or {}

        async def edit(self, **kwargs):
            self.kwargs.update(kwargs)

    class FakeChannel:
        def __init__(self):
            self.guild = SimpleNamespace(id=G)
            self.sent = []

        async def send(self, content=None, **kwargs):
            msg = FakeMessage(content, kwargs)
            self.sent.append(msg)
            return msg

    async def drive_sibling(asker, target, relation, answer):
        chan = FakeChannel()
        task = asyncio.create_task(cog._sibling_flow(chan, asker, target, relation))
        view = None
        for _ in range(200):
            await asyncio.sleep(0)
            for m in chan.sent:
                if m.kwargs.get("view") is not None:
                    view = m.kwargs["view"]
                    break
            if view is not None:
                break
        check("the consent ping went out with its view", view is not None)
        view.resolve(answer)
        await task
        return chan

    A1, B1 = 7341, 7342
    set_user(A1, level=10)
    set_user(B1, level=10)
    chan = asyncio.run(drive_sibling(member(A1, "Asker"), member(B1, "Asked"), "sister", True))
    link = db.get_sibling_link(G, A1, B1)
    check("an accepted ask records the bond with the chosen word",
          link is not None and link["relation"] == "sister", str(dict(link) if link else None))
    check("the accept path posts the announcement box",
          any(m.kwargs.get("embed") is not None and "Siblings" in (m.kwargs["embed"].title or "")
              for m in chan.sent))
    A2, B2 = 7343, 7344
    set_user(A2, level=10)
    set_user(B2, level=10)
    asyncio.run(drive_sibling(member(A2, "Asker2"), member(B2, "Asked2"), "brother", False))
    check("a declined ask records nothing", db.get_sibling_link(G, A2, B2) is None)
    refusal = asyncio.run(cog.begin_sibling(FakeChannel(), member(7321, "Ok"), member(7345, "New"), "brother"))
    check("begin_sibling refuses while the target is under the gate",
          refusal is not None and "level" in refusal, str(refusal))
    set_user(7345, level=10)
    refusal = asyncio.run(cog.begin_sibling(FakeChannel(), member(7322, "Ok"), member(7345, "New"), "brother"))
    check("begin_sibling passes the gate for two level-10 members", refusal is None, str(refusal))

    print("== siblings: profile field + card line ==")
    fields = dict(family.family_fields(G, A1))
    check("family_fields gains a Siblings field naming the other member",
          "Siblings" in fields and f"<@{B1}>" in fields["Siblings"], str(fields))
    from cogs.profile import Profile
    data = Profile(None).profile_data(fake_guild, member(A1, "Asker"))
    check("the profile card line carries the siblings",
          data["family_line"] is not None and "Siblings:" in data["family_line"],
          str(data["family_line"]))

    print("== siblings: no parents, nobody married — the focal's row, under a sibling bar ==")
    F1, SB, SB2 = 7351, 7353, 7354
    db.add_sibling(G, F1, SB, "brother")
    db.add_sibling(G, SB2, F1, "sister")
    t = tree.build_tree(G, F1)
    check("recorded siblings join the tree's persons",
          SB in tree.persons(t) and SB2 in tree.persons(t), str(tree.persons(t)))
    check("a parentless unmarried group keeps siblings as row units",
          [u.get("person") for u in t["row_units"]] == [SB, SB2]
          and t["row_side"] == "right", str(t.get("row_units")))
    placements, connectors, _, _ = tree.layout(t)
    placed = {p[0]: p for p in placements}
    check("the sibling cards share the focal member's row",
          all(placed[u][3] == placed[F1][3] == 0 and placed[u][2] == placed[F1][2]
              for u in (SB, SB2)), str(placements))
    bar = [c for c in connectors if c[0][1] == c[1][1] and c[0][1] < placed[F1][2]]
    check("a sibling bar runs above the row, focal to farthest sibling",
          any(c[0][0] == placed[F1][1] and c[1][0] == placed[SB2][1] for c in bar),
          str(connectors))
    check("drop ticks join the bar to every card top in the row",
          all(((placed[u][1], bar[0][0][1]), (placed[u][1], placed[u][2])) in connectors
              for u in (F1, SB, SB2)), str(connectors))

    print("== siblings: no parents, married focal — siblings share the focal's row ==")
    DF, DSP, DC = 7371, 7372, 7373
    DS1, DS1P, DSC, DS2 = 7374, 7375, 7376, 7377
    db.create_marriage(G, DF, DSP, time.time() - 100 * 86400)
    db.add_child(G, DC, DF, DSP)
    db.create_marriage(G, DS1, DS1P, time.time() - 50 * 86400)
    db.add_child(G, DSC, DS1, DS1P)
    db.add_sibling(G, DF, DS1, "brother")   # focal asked: the word names DS1
    db.add_sibling(G, DS2, DF, "sister")    # DS2 asked: the word names DF
    t = tree.build_tree(G, DF)
    placements, connectors, _, _ = tree.layout(t)
    placed = {p[0]: p for p in placements}
    check("a married focal's siblings are row units, never children of the union",
          len(t["row_units"]) == 2 and len(t["children"]) == 1
          and any(u.get("person") == DS2 for u in t["row_units"])
          and any(u.get("a") == DS1 for u in t["row_units"])
          and t["children"][0].get("person") == DC, str(t.get("row_units")))
    check("the siblings share the focal couple's generation, children below their own parents",
          placed[DF][3] == placed[DSP][3] == placed[DS1][3] == placed[DS1P][3] == placed[DS2][3] == 0
          and placed[DC][3] == 1 and placed[DSC][3] == 1, str(placements))
    check("siblings park on the side away from the focal's spouse",
          t["row_side"] == "left"
          and placed[DS1][1] < placed[DF][1] < placed[DSP][1]
          and placed[DS2][1] < placed[DF][1], str(placements))
    bar = [c for c in connectors if c[0][1] == c[1][1] and c[0][1] < placed[DF][2]]
    check("a sibling bar runs above the row, focal to farthest sibling",
          any(c[0][0] == placed[DS2][1] and c[1][0] == placed[DF][1] for c in bar),
          str(connectors))
    check("bar ticks land on the focal and each sibling, never on a spouse",
          all(((placed[u][1], bar[0][0][1]), (placed[u][1], placed[u][2])) in connectors
              for u in (DF, DS1, DS2))
          and ((placed[DSP][1], bar[0][0][1]), (placed[DSP][1], placed[DSP][2])) not in connectors
          and ((placed[DS1P][1], bar[0][0][1]), (placed[DS1P][1], placed[DS1P][2])) not in connectors,
          str(connectors))
    uy = placed[DF][2] + tree.CARD_H / 2
    check("the union line joins the focal couple's cards",
          ((placed[DF][1], uy), (placed[DSP][1], uy)) in connectors, str(connectors))
    check("no parent-child drop lands on a sibling card (the bar tick is the only arrival)",
          sum(1 for c in connectors if c[1] == (placed[DS2][1], placed[DS2][2])) == 1
          and sum(1 for c in connectors if c[1] == (placed[DS1][1], placed[DS1][2])) == 1,
          str(connectors))
    check("each child drops under its own parents only",
          any(c[1] == (placed[DC][1], placed[DC][2]) and c[0][1] > placed[DF][2] for c in connectors)
          and any(c[1] == (placed[DSC][1], placed[DSC][2]) and c[0][1] > placed[DS1][2]
                  for c in connectors), str(connectors))
    labels = {p[0]: p[5] for p in placements}
    check("row siblings keep their focal-relative labels",
          labels[DS1] == "Brother" and labels[DS2] == "Sibling"
          and labels[DC] == "Child" and labels[DSC] == "Relative", str(labels))
    SF, SS, SSP, SSC = 7391, 7392, 7393, 7394
    db.create_marriage(G, SS, SSP, time.time() - 10 * 86400)
    db.add_child(G, SSC, SS, SSP)
    db.add_sibling(G, SF, SS, "brother")
    t = tree.build_tree(G, SF)
    placements, connectors, _, _ = tree.layout(t)
    placed = {p[0]: p for p in placements}
    check("a married sibling is a row unit beside a single focal, not its child",
          len(t["row_units"]) == 1 and t["row_units"][0].get("a") == SS
          and t["children"] == [], str(t.get("row_units")))
    check("the sibling couple shares the single focal's generation, on the outer side",
          placed[SF][3] == 0 and placed[SS][3] == placed[SSP][3] == 0
          and placed[SS][1] > placed[SF][1], str(placements))
    check("the sibling's child hangs under the sibling's union, not the focal's",
          placed[SSC][3] == 1
          and placed[SSC][1] == (placed[SS][1] + placed[SSP][1]) / 2, str(placements))

    print("== siblings: the live screenshot case — couple + one sibling, nothing below ==")
    TF, TW, TS = 7451, 7452, 7453
    db.create_marriage(G, TF, TW, time.time() - 30 * 86400)
    db.add_sibling(G, TF, TS, "brother")
    t = tree.build_tree(G, TF)
    placements, connectors, _, _ = tree.layout(t)
    placed = {p[0]: p for p in placements}
    check("the sibling sits beside the husband, away from the wife, all one row",
          placed[TS][3] == placed[TF][3] == placed[TW][3] == 0
          and placed[TS][1] < placed[TF][1] < placed[TW][1], str(placements))
    uy = placed[TF][2] + tree.CARD_H / 2
    check("the union line joins husband and wife",
          ((placed[TF][1], uy), (placed[TW][1], uy)) in connectors, str(connectors))
    check("nothing hangs below the couple's cards",
          not any(max(c[0][1], c[1][1]) > placed[TF][2] + tree.CARD_H for c in connectors),
          str(connectors))
    check("the sibling's only incoming connector is the bar tick",
          sum(1 for c in connectors if c[1] == (placed[TS][1], placed[TS][2])) == 1,
          str(connectors))

    print("== siblings: focal is the wife — the sibling sits on her outer side ==")
    WH, WF, WS2 = 7461, 7462, 7463
    db.create_marriage(G, WH, WF, time.time() - 60 * 86400)
    db.add_sibling(G, WF, WS2, "sister")
    t = tree.build_tree(G, WF)
    placements, connectors, _, _ = tree.layout(t)
    placed = {p[0]: p for p in placements}
    check("the wife's siblings park right, away from her husband",
          t["row_side"] == "right"
          and placed[WH][1] < placed[WF][1] < placed[WS2][1]
          and placed[WH][3] == placed[WF][3] == placed[WS2][3] == 0, str(placements))
    bar = [c for c in connectors if c[0][1] == c[1][1] and c[0][1] < placed[WF][2]]
    check("the bar joins the wife to her sibling and never touches the husband",
          all(((placed[u][1], bar[0][0][1]), (placed[u][1], placed[u][2])) in connectors
              for u in (WF, WS2))
          and ((placed[WH][1], bar[0][0][1]), (placed[WH][1], placed[WH][2])) not in connectors,
          str(connectors))
    uy = placed[WH][2] + tree.CARD_H / 2
    check("the union line joins the husband to the focal wife",
          ((placed[WH][1], uy), (placed[WF][1], uy)) in connectors, str(connectors))

    print("== siblings: with parents — the children row, like birth siblings ==")
    PP1, PP2, FC, FS, RS = 7361, 7362, 7363, 7364, 7365
    db.create_marriage(G, PP1, PP2, time.time() - 900 * 86400)
    db.add_child(G, FC, PP1, PP2)
    db.add_child(G, FS, PP1, PP2)
    db.add_sibling(G, FC, FS, "sister")
    db.add_sibling(G, FC, RS, "brother")
    t = tree.build_tree(G, FC)
    placements, connectors, _, _ = tree.layout(t)
    placed = {p[0]: p for p in placements}
    check("a sibling already in the tree by birth isn't duplicated",
          sum(1 for p in placements if p[0] == FS) == 1, str(placements))
    check("a recorded sibling hangs in the parents' children row",
          RS in placed and placed[RS][3] == placed[FC][3] == 1
          and placed[RS][2] == placed[FC][2], str(placements))
    check("the recorded sibling is a child node of the parents' union",
          any(c.get("person") == RS for c in t["children"]), str(t["children"]))
    check("no row units remain when parents are recorded",
          t["row_units"] == [], str(t.get("row_units")))
    check("a drop line from the parents' bus lands on the recorded sibling",
          any(c[1][0] == placed[RS][1] and c[1][1] == placed[RS][2] and c[0][1] < c[1][1]
              for c in connectors), str(connectors))
    uy = placed[PP1][2] + tree.CARD_H / 2
    check("the union line joins the parents' cards",
          ((placed[PP1][1], uy), (placed[PP2][1], uy)) in connectors, str(connectors))

    print("== tree labels: everyone is labeled relative to the focal ==")
    GH, GW, PA, PB = 7401, 7402, 7403, 7404
    F, BS, SP = 7405, 7406, 7407
    CS, CW, CL, GC2 = 7408, 7409, 7410, 7413
    SB, SB2 = 7411, 7412
    db.create_marriage(G, GH, GW, time.time() - 900 * 86400)
    db.add_child(G, PA, GH, GW)
    db.create_marriage(G, PA, PB, time.time() - 600 * 86400)
    db.add_child(G, F, PA, PB)
    db.add_child(G, BS, PA, PB)
    db.create_marriage(G, F, SP, time.time() - 300 * 86400)
    db.add_child(G, CS, F, SP)
    db.add_child(G, CL, F, SP)
    db.create_marriage(G, CS, CW, time.time() - 100 * 86400)
    db.add_child(G, GC2, CS, CW)
    db.add_sibling(G, F, SB, "sister")     # focal asked: the word names SB from F's side
    db.add_sibling(G, SB2, F, "brother")   # SB2 asked: the word names F, not SB2
    t = tree.build_tree(G, F)
    placements, connectors, _, _ = tree.layout(t)
    placed = {p[0]: p for p in placements}
    labels = {p[0]: p[5] for p in placements}
    check("the focal is Self and the spouse takes her marriage role",
          labels[F] == "Self" and labels[SP] == "Wife", str(labels))
    check("parents are Father and Mother from their recorded roles",
          labels[PA] == "Father" and labels[PB] == "Mother", str(labels))
    check("a child recorded as a husband in his own marriage is Son",
          labels[CS] == "Son", str(labels))
    check("a child with no recorded role stays Child", labels[CL] == "Child", str(labels))
    check("a birth sibling with no bond is Sibling", labels[BS] == "Sibling", str(labels))
    check("a recorded sibling in the children row takes the stored word when the focal asked",
          labels[SB] == "Sister", str(labels))
    check("a recorded sibling falls back to Sibling when they asked the focal",
          labels[SB2] == "Sibling", str(labels))
    check("a grandchild is Grandchild and every card carries a label",
          labels[GC2] == "Grandchild" and all(labels.values()), str(labels))
    sb_leaf = next(c for c in t["children"] if c.get("person") == SB)
    check("labels live on the nodes, not just the layout",
          t["labels"][PA] == "Father" and t["labels"][PB] == "Mother"
          and sb_leaf["label"] == "Sister" and t["row_units"] == [],
          str(t.get("row_units")))
    f_node = next(c for c in t["children"] if c.get("a") == F)
    check("with parents recorded, no sibling hangs under the married focal's couple",
          SB not in tree.persons(f_node) and SB2 not in tree.persons(f_node)
          and {c.get("person") or c.get("a") for c in f_node["children"]} == {CS, CL},
          str(f_node))
    uy = placed[F][2] + tree.CARD_H / 2
    check("the married focal's union line renders inside the parents' tree",
          ((placed[F][1], uy), (placed[SP][1], uy)) in connectors, str(connectors))
    check("grandparents follow the same role rule",
          tree.relation_label(G, F, GH, "husband") == "Grandfather"
          and tree.relation_label(G, F, GW, "wife") == "Grandmother"
          and tree.relation_label(G, F, GH) == "Grandparent")
    PA2, F2 = 7421, 7422
    db.add_child(G, F2, PA2, None)
    t2 = tree.build_tree(G, F2)
    labels2 = {p[0]: p[5] for p in tree.layout(t2)[0]}
    check("a lone parent with no recorded role is Parent",
          labels2[PA2] == "Parent" and labels2[F2] == "Self", str(labels2))
    png = tree.render_png(t, {u: f"User {u}" for u in tree.persons(t)}, {})
    check("a labeled tree still renders a valid PNG",
          png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 2000, f"bytes={len(png)}")

    print("== prefix wiring: disown + sibling ==")
    check("ahc disown resolves", canonical("disown") == "disown")
    check("ahc sibling resolves", canonical("sibling") == "sibling")
    check("the new prefix lines count as commands",
          is_command("ahc disown @x") and is_command("ahc sibling @x brother"))

    print("== cheat restriction duration: parser, seconds enforcement, formats ==")
    check("duration parser: suffixed units",
          family.parse_duration("30s") == 30 and family.parse_duration("15m") == 900
          and family.parse_duration("2h") == 7200 and family.parse_duration("1d") == 86400)
    check("duration parser: bare number means seconds, case/space tolerant",
          family.parse_duration("90") == 90 and family.parse_duration(" 15M ") == 900)
    check("duration parser: invalid input refused",
          family.parse_duration("abc") is None and family.parse_duration("10x") is None
          and family.parse_duration("") is None and family.parse_duration("-5m") is None
          and family.parse_duration("1.5h") is None and family.parse_duration(None) is None)
    check("duration formats read humanly from seconds",
          family.fmt_duration(45) == "45s" and family.fmt_duration(8100) == "2h 15m"
          and family.fmt_duration(9000) == "2h 30m" and family.fmt_duration(86400) == "1d")
    DG = 555001
    db.set_override(DG, "marriage.cheat_restrict_seconds", "90")
    CHEAT = 8801
    db.get_user(DG, CHEAT)
    _taken, until = family.apply_cheat_penalty(DG, CHEAT)
    left = family.restricted_seconds(DG, CHEAT)
    check("seconds-scale duration is what enforcement applies",
          0 < left <= 90 and 0 < until - time.time() <= 90 and family.is_restricted(DG, CHEAT),
          f"left={left}")
    db.clear_override(DG, "marriage.cheat_restrict_seconds")

    print("== /penaltyreset: clears the timer only, never the fine ==")
    check("penaltyreset command is registered", Marriage.penaltyreset.name == "penaltyreset")
    from core.staff import staff_check as _staff_check
    check("penaltyreset is staff-gated", _staff_check in Marriage.penaltyreset.checks)
    db.update(DG, CHEAT, wallet=1234)
    remaining = family.clear_restriction(DG, CHEAT)
    check("active restriction cleared, remaining time reported",
          remaining > 0 and not family.is_restricted(DG, CHEAT)
          and family.restricted_seconds(DG, CHEAT) == 0, f"remaining={remaining}")
    check("clearing the restriction does not touch the wallet",
          db.get_user(DG, CHEAT)["wallet"] == 1234)
    check("no active restriction: clear is a no-op returning 0",
          family.clear_restriction(DG, CHEAT) == 0)

    print("== family board: pending requests as a table ==")

    def board_lines(desc):
        return desc.split("```")[1].strip("\n").split("\n")

    BG = 987651
    empty = Marriage(None)._board_embed(BG)
    check("family board empty state stays the clean queue message",
          len(empty.fields) == 1 and empty.fields[0].name == "Queue"
          and empty.fields[0].value == "No family requests waiting.")
    r1 = db.create_family_request(BG, "marriage", 101, 102)
    r2 = db.create_family_request(BG, "divorce", 103, 101)
    names = {101: "Alice", 102: "Bob", 103: "Carol"}
    board = Marriage(None)._board_embed(BG, names=names)
    lines = board_lines(board.description)
    rows = {r["id"]: r for r in db.pending_family_requests(BG)}
    check("family board renders a code-block table",
          "```" in board.description and lines[0].startswith("ID") and "Couple" in lines[0]
          and "Filed" in lines[0] and set(lines[1]) <= {"-", " "})
    check("family board rows are all one width (aligned columns)",
          len({len(line) for line in lines}) == 1, str([len(line) for line in lines]))
    line1 = next(line for line in lines if line.startswith("#1"))
    line2 = next(line for line in lines if line.startswith("#2"))
    check("family board shows couples, types and filed dates",
          "Alice + Bob" in line1 and "Marriage" in line1 and _date(rows[r1]["created_at"]) in line1
          and "Carol + Alice" in line2 and "Divorce" in line2)
    check("family board footer carries the handling commands",
          "/marryusers" in board.footer.text and "/divorceusers" in board.footer.text)
    cog = Marriage(None)
    req_ok, err_ok = cog.resolve_marry_request(BG, 1)
    check("marry request resolves by board number",
          err_ok is None and req_ok["id"] == r1 and req_ok["user_id"] == 101)
    _r, err_kind = cog.resolve_marry_request(BG, 2)
    check("marry request refuses a divorce number", err_kind is not None)
    _r, err_missing = cog.resolve_marry_request(BG, 999999)
    check("marry request refuses an unknown number", err_missing is not None)
    crazy_names = {301: "˗ˏˋ ✘ komi ˣʰ ₊(˶ᵔᵕᵔ˶) + †|¯", 302: "Normal Name"}
    db.create_family_request(BG, "marriage", 301, 302)
    board4 = Marriage(None)._board_embed(BG, names={**names, **crazy_names})
    lines4 = board_lines(board4.description)
    check("family board survives a decorated name: rows aligned in display width",
          len({ui.display_width(line) for line in lines4}) == 1 and "komi" in board4.description,
          str([ui.display_width(line) for line in lines4]))
    BG4 = 987654
    q1 = db.create_family_request(BG4, "marriage", 401, 402)
    q2 = db.create_family_request(BG4, "divorce", 403, 404)
    board5 = Marriage(None)._board_embed(BG4, names={401: "A", 402: "B", 403: "C", 404: "D"})
    lines5 = board_lines(board5.description)
    check("board numbers its rows from 1 in filing order",
          lines5[2].startswith("#1") and lines5[3].startswith("#2"))
    db.set_family_request_status(q1, "done")
    db.set_family_request_status(q2, "done")
    q3 = db.create_family_request(BG4, "marriage", 405, 406)
    board6 = Marriage(None)._board_embed(BG4, names={405: "E", 406: "F"})
    lines6 = board_lines(board6.description)
    check("an emptied board starts numbering at 1 again",
          len(lines6) == 3 and lines6[2].startswith("#1"))
    req6, err6 = Marriage(None).resolve_marry_request(BG4, 1)
    check("the restarted #1 resolves to the new request",
          err6 is None and req6["id"] == q3)
    BG5 = 987655
    db.add_ring(BG5, 501)
    w1 = db.create_family_request(BG5, "marriage", 501, 502)
    family.give_proposal_ring(BG5, db.get_family_request(w1))
    db.create_family_request(BG5, "divorce", 503, 504)
    check("pre-wipe: the proposal ring sits with the partner",
          family.ring_count(BG5, 502) == 1 and family.ring_count(BG5, 501) == 0)
    wiped_m, wiped_d = Marriage(None).wipe_family_board(BG5)
    check("boardwipe cancels both kinds and counts them",
          (wiped_m, wiped_d) == (1, 1) and db.pending_family_requests(BG5) == [])
    check("boardwipe hands the proposal ring back",
          family.ring_count(BG5, 501) == 1 and family.ring_count(BG5, 502) == 0)
    w2 = db.create_family_request(BG5, "marriage", 505, 506)
    check("after a wipe the next request is #1 again",
          db.family_board_number(BG5, w2) == 1)
    long_names = {201: "A" * 40, 202: "B" * 40}
    db.create_family_request(BG, "marriage", 201, 202)
    board2 = Marriage(None)._board_embed(BG, names={**names, **long_names})
    lines2 = board_lines(board2.description)
    check("family board truncates long names with an ellipsis, rows stay aligned",
          "…" in board2.description and len({len(line) for line in lines2}) == 1)
    BG2 = 987652
    for i in range(30):
        db.create_family_request(BG2, "marriage", 1000 + i, 2000 + i)
    board3 = Marriage(None)._board_embed(BG2)
    lines3 = board_lines(board3.description)
    check("family board caps at 25 rows and reports the overflow",
          len(lines3) == 27 and "+5 more pending" in board3.description,
          f"lines={len(lines3)}")

    print("== wedding rings: the seven-tier catalog ==")
    from core.settings import items_for
    from cogs.profile import Profile
    from cogs.shop import Shop
    items = items_for(G)
    check("the old single wedding_ring item is retired", "wedding_ring" not in items)
    LADDER = [("ring_ivory_pearl", "Ivory Moon Pearl Ring", 10),
              ("ring_azure_sapphire", "Azure Cascade Sapphire Ring", 100),
              ("ring_red_ruby", "Red Bloom Ruby Ring", 1000),
              ("ring_violet_amethyst", "Violet Hour Amethyst Ring", 10000),
              ("ring_emerald_court", "Emerald Court Ring", 100000),
              ("ring_golden_topaz", "Golden Hour Topaz Ring", 1000000),
              ("ring_obsidian_diamond", "Obsidian Crown Diamond Ring", 10000000)]
    check("all seven tiers are in the catalog with their names, prices and the instant ring kind",
          all(items.get(t) is not None and items[t]["name"] == n and items[t]["price"] == p
              and items[t]["kind"] == "wedding_ring" for t, n, p in LADDER),
          str([items.get(t) for t, _n, _p in LADDER]))
    check("family's tier catalog matches the ladder, gem words included",
          family.RING_TIER_IDS == [t for t, _n, _p in LADDER]
          and all(family.RING_TIER_NAMES[t] == n for t, n, _p in LADDER)
          and family.RING_TIER_WORDS == {"pearl": "ring_ivory_pearl",
                                         "sapphire": "ring_azure_sapphire",
                                         "ruby": "ring_red_ruby",
                                         "amethyst": "ring_violet_amethyst",
                                         "emerald": "ring_emerald_court",
                                         "topaz": "ring_golden_topaz",
                                         "diamond": "ring_obsidian_diamond"})
    check("/marryrequest has no ring option — the ring you own is the ring that goes",
          [p.name for p in Marriage.marryrequest.parameters] == ["partner"])
    db.set_override(G, "price:ring_red_ruby", "12000")
    check("a tier's price is staff-editable like every item's",
          items_for(G)["ring_red_ruby"]["price"] == 12000)
    db.clear_override(G, "price:ring_red_ruby")
    check("the requirements carry the any-tier ring line, prose and list forms",
          "Wedding Ring (any tier)" in family.requirements_text(G)
          and any("Wedding Ring (any tier)" in line for line in family.requirements_lines(G)))

    print("== wedding rings: buying tiers lands them; labels group per tier ==")
    RB = 7501
    set_user(RB, wallet=110)
    text, refused, view = asyncio.run(Shop(None).purchase(
        fake_guild, member(RB, "RingBuyer"), "ring_azure_sapphire", None))
    check("a ring purchase is instant — no staff, no picker",
          not refused and view is None, text)
    check("the purchase charges the tier's config price", wallet(RB) == 10, f"wallet={wallet(RB)}")
    check("the bought ring lands on the buyer, unlabeled, at its tier",
          family.ring_count(G, RB) == 1 and db.get_rings(G, RB)[0]["source_id"] is None
          and db.get_rings(G, RB)[0]["tier"] == "ring_azure_sapphire")
    set_user(RB, wallet=10)
    asyncio.run(Shop(None).purchase(fake_guild, member(RB, "RingBuyer"), "ring_ivory_pearl", None))
    check("buying a second, different tier lands both",
          family.ring_count(G, RB) == 2
          and {r["tier"] for r in db.get_rings(G, RB)} == {"ring_azure_sapphire", "ring_ivory_pearl"})
    check("shop-bought rings label per tier, cheapest tier first",
          family.ring_labels(G, RB) == ["Ivory Moon Pearl Ring", "Azure Cascade Sapphire Ring"],
          str(family.ring_labels(G, RB)))
    set_user(RB, wallet=10)
    asyncio.run(Shop(None).purchase(fake_guild, member(RB, "RingBuyer"), "ring_ivory_pearl", None))
    check("two bought rings of one tier group into a counted entry",
          family.ring_labels(G, RB) == ["Ivory Moon Pearl Ring ×2", "Azure Cascade Sapphire Ring"],
          str(family.ring_labels(G, RB)))

    print("== wedding ring: a ringless proposal is refused, never a penalty ==")
    NP, NQ = 7511, 7512
    text, refused = asyncio.run(cog.file_marry_request(
        fake_guild, member(NP, "NoRing"), member(NQ, "Partner")))
    check("proposing without a ring is refused, naming the shop fix",
          refused and "Wedding Ring" in text and "/shop" in text, text)
    check("a ringless refusal files nothing",
          db.find_pending_family_request(G, "marriage", NP, NQ) is None)
    CM, CS, CT = 7521, 7522, 7523
    set_user(CM, wallet=60000, bank=0)
    db.create_marriage(G, CM, CS, time.time())
    text, refused = asyncio.run(cog.file_marry_request(
        fake_guild, member(CM, "Married"), member(CT, "Third")))
    check("a married proposer WITHOUT a ring gets the ring refusal, not the cheating path",
          refused and "Wedding Ring" in text, text)
    check("no fine was taken and no restriction was recorded",
          wallet(CM) == 60000 and not family.is_restricted(G, CM),
          f"wallet={wallet(CM)} restricted={family.is_restricted(G, CM)}")
    check("the blocked proposal filed nothing",
          db.find_pending_family_request(G, "marriage", CM, CT) is None)

    print("== requirements gate: an unready couple never reaches the board ==")
    GQ, GR = 7591, 7592
    db.add_ring(G, GQ)
    text, refused = asyncio.run(cog.file_marry_request(
        fake_guild, member(GQ, "Hopeful"), member(GR, "Partner")))
    check("filing below the requirements is refused, naming what is missing",
          refused and "Not filed" in text and "level" in text, text)
    check("the refused filing never reached the board",
          db.find_pending_family_request(G, "marriage", GQ, GR) is None)
    check("the proposer's ring stayed put", family.ring_count(G, GQ) == 1)
    set_user(GQ, level=10, bank=15000)
    set_user(GR, level=10, bank=5000)
    text, refused = asyncio.run(cog.file_marry_request(
        fake_guild, member(GQ, "Hopeful"), member(GR, "Partner")))
    check("the same couple files once the requirements are met",
          not refused and "Marriage request #" in text, text)
    filed = db.find_pending_family_request(G, "marriage", GQ, GR)
    db.set_family_request_status(filed["id"], "done")  # keep the queue clean

    print("== wedding ring: filing gifts it, labeled; a failed ceremony returns it ==")
    PP, PQ = 7531, 7532
    db.add_ring(G, PP)
    set_user(PP, level=10, bank=15000)  # the requirements gate: both must qualify
    set_user(PQ, level=10, bank=5000)
    text, refused = asyncio.run(cog.file_marry_request(
        fake_guild, member(PP, "Proposer"), member(PQ, "Proposed")))
    check("a ringed proposal files", not refused and "filed" in text, text)
    check("the ring left the proposer at filing", family.ring_count(G, PP) == 0)
    rings_q = db.get_rings(G, PQ)
    check("the partner holds the ring, labeled with the proposer",
          len(rings_q) == 1 and rings_q[0]["source_id"] == PP, str([dict(r) for r in rings_q]))
    check("a ring minted without a tier reads as the legacy Azure tier",
          rings_q[0]["tier"] == "ring_azure_sapphire", str(dict(rings_q[0])))
    req = db.find_pending_family_request(G, "marriage", PP, PQ)
    check("the request remembers which ring it moved",
          req is not None and req["ring_id"] == rings_q[0]["id"])
    box = cog.marry_request_embed(G, member(PP, "Proposer"), member(PQ, "Proposed"), text, refused)
    req_fields = {f.name: f.value for f in box.fields}
    check("the filed request's requirements include the ring line",
          "Wedding Ring" in req_fields.get("Requirements", ""), str(req_fields))
    check("the partner's ring labels read <Tier> - @proposer",
          family.ring_labels(G, PQ) == [f"Azure Cascade Sapphire Ring - <@{PP}>"],
          str(family.ring_labels(G, PQ)))
    prof = Profile(None).profile_embed(fake_guild, member(PQ, "Proposed"))
    prof_fields = {f.name: f.value for f in prof.fields}
    check("the labeled ring shows in the profile collection",
          f"Azure Cascade Sapphire Ring - <@{PP}>" in prof_fields.get("Collectibles", ""),
          prof_fields.get("Collectibles", ""))
    view = CeremonyView(cog, fake_guild, member(PP, "Proposer"), member(PQ, "Proposed"), timeout=300)
    asyncio.run(view.on_timeout())
    check("a timed-out ceremony returns the ring to the proposer",
          family.ring_count(G, PP) == 1 and family.ring_count(G, PQ) == 0)
    back = db.get_rings(G, PP)[0]
    check("the returned ring is the same ring, unlabeled again (it was shop-bought)",
          back["id"] == rings_q[0]["id"] and back["source_id"] is None)
    cog._ceremony_ring(G, PP, PQ, completed=True)
    check("a completed ceremony settles the ring with the recipient",
          family.ring_count(G, PQ) == 1 and db.get_rings(G, PQ)[0]["source_id"] == PP
          and db.get_rings(G, PQ)[0]["prev_source_id"] is None)
    db.set_family_request_status(req["id"], "done")  # _complete's other half; queue stays clean

    print("== wedding ring: the Decline button hands it back too ==")
    DP, DQ = 7551, 7552
    db.add_ring(G, DP)
    set_user(DP, level=10, bank=15000)  # the requirements gate: both must qualify
    set_user(DQ, level=10, bank=5000)
    text, refused = asyncio.run(cog.file_marry_request(
        fake_guild, member(DP, "Proposer"), member(DQ, "Proposed")))
    check("the second couple's proposal files", not refused, text)

    class FakeResponse:
        def __init__(self):
            self.edits = []

        async def edit_message(self, **kwargs):
            self.edits.append(kwargs)

        async def send_message(self, *args, **kwargs):
            pass

    async def drive_decline():
        v = CeremonyView(cog, fake_guild, member(DP, "Proposer"), member(DQ, "Proposed"), timeout=300)
        interaction = SimpleNamespace(user=member(DQ, "Proposed"), response=FakeResponse())
        await v.decline.callback(interaction)
        return v

    asyncio.run(drive_decline())
    check("a declined ceremony returns the ring to the proposer",
          family.ring_count(G, DP) == 1 and family.ring_count(G, DQ) == 0)
    req2 = db.find_pending_family_request(G, "marriage", DP, DQ)
    db.set_family_request_status(req2["id"], "done")  # keep the queue clean

    print("== wedding ring: provenance follows the current giver ==")
    PR = 7544
    set_user(PQ, bank=15000)  # proposing now: the gate reads the proposer as husband
    set_user(PR, level=10, bank=5000)
    text, refused = asyncio.run(cog.file_marry_request(
        fake_guild, member(PQ, "Proposed"), member(PR, "Third")))
    check("a gifted ring can be proposed with", not refused, text)
    check("the new recipient's label names the tier and the new giver",
          family.ring_labels(G, PR) == [f"Azure Cascade Sapphire Ring - <@{PQ}>"],
          str(family.ring_labels(G, PR)))
    cog._ceremony_ring(G, PQ, PR, completed=False)
    restored = db.get_rings(G, PQ)
    check("when that wedding falls through, the ring returns with its original label",
          len(restored) == 1 and restored[0]["source_id"] == PP,
          str([dict(r) for r in restored]))
    req3 = db.find_pending_family_request(G, "marriage", PQ, PR)
    db.set_family_request_status(req3["id"], "done")  # keep the queue clean

    print("== wedding ring: divorce never moves it; remarrying takes a fresh one ==")
    DH, DW = 7541, 7542
    set_user(DH, level=10, bank=20000, wallet=0)
    set_user(DW, level=10, bank=10000, wallet=0)
    db.add_ring(G, DH)
    text, refused = asyncio.run(cog.file_marry_request(
        fake_guild, member(DH, "Groom"), member(DW, "Bride")))
    reqd = db.find_pending_family_request(G, "marriage", DH, DW)
    cog._ceremony_ring(G, DH, DW, completed=True)
    db.set_family_request_status(reqd["id"], "done")
    db.create_marriage(G, DH, DW, time.time() - 30 * 86400)
    family.execute_divorce(G, db.get_marriage(G, DH), DH, "none")
    check("the marriage is over", db.get_marriage(G, DH) is None)
    check("divorce does not move the ring — it was a gift",
          family.ring_count(G, DW) == 1 and db.get_rings(G, DW)[0]["source_id"] == DH)
    text, refused = asyncio.run(cog.file_marry_request(
        fake_guild, member(DH, "Groom"), member(7543, "NewFlame")))
    check("a fresh proposal after divorce needs a fresh ring",
          refused and "Wedding Ring" in text, text)

    print("== wedding rings: no tier to name — the default pick goes ==")
    check("file_marry_request takes no ring tier anymore",
          "ring_tier" not in inspect.signature(cog.file_marry_request).parameters)
    TP, TQ = 7561, 7562
    set_user(TP, level=10, bank=15000)  # the requirements gate: both must qualify
    set_user(TQ, level=10, bank=5000)
    db.add_ring(G, TP, tier="ring_ivory_pearl")
    db.add_ring(G, TP, tier="ring_red_ruby")
    text, refused = asyncio.run(cog.file_marry_request(
        fake_guild, member(TP, "Tiered"), member(TQ, "Partner")))
    check("a proposal with two tiers owned still files", not refused and "filed" in text, text)
    check("the filing text names the ring that went", "Ivory Moon Pearl Ring" in text, text)
    rings_tq = db.get_rings(G, TQ)
    check("the default pick is the ring that moved — a bought one, the oldest held",
          len(rings_tq) == 1 and rings_tq[0]["tier"] == "ring_ivory_pearl"
          and rings_tq[0]["source_id"] == TP, str([dict(r) for r in rings_tq]))
    check("the proposer's grander tier stays home",
          family.ring_count(G, TP) == 1 and db.get_rings(G, TP)[0]["tier"] == "ring_red_ruby")
    check("the gifted label carries the tier name",
          family.ring_labels(G, TQ) == [f"Ivory Moon Pearl Ring - <@{TP}>"],
          str(family.ring_labels(G, TQ)))
    reqt = db.find_pending_family_request(G, "marriage", TP, TQ)
    db.set_family_request_status(reqt["id"], "done")  # keep the queue clean

    print("== disown sibling: either side ends the bond, guards hold ==")
    check("disownsibling command is registered", Marriage.disownsibling.name == "disownsibling")
    DS1, DS2, DS3 = 8101, 8102, 8103
    text, refused = cog.do_disown_sibling(G, member(DS1, "First"), member(DS2, "Second"))
    check("ending a bond that doesn't exist is refused",
          refused and "isn't your recorded sibling" in text, text)
    text, refused = cog.do_disown_sibling(G, member(DS1, "First"), member(DS1, "First"))
    check("self-disown-sibling is refused", refused and "yourself" in text, text)
    text, refused = cog.do_disown_sibling(G, member(DS1, "First"), member(8105, "Bot", bot=True))
    check("bots can't be disowned as siblings", refused and "Bots" in text, text)
    db.add_sibling(G, DS1, DS2, "brother")
    db.add_sibling(G, DS1, DS3, "sister")
    text, refused = cog.do_disown_sibling(G, member(DS2, "Second"), member(DS1, "First"))
    check("the target side can end the bond too", not refused, text)
    check("the bond is gone from the DB",
          db.get_sibling_link(G, DS1, DS2) is None and db.get_siblings(G, DS2) == [])
    check("the actor's other bonds are untouched",
          len(db.get_siblings(G, DS1)) == 1
          and db.sibling_other(db.get_siblings(G, DS1)[0], DS1) == DS3)
    text, refused = cog.do_disown_sibling(G, member(DS1, "First"), member(DS2, "Second"))
    check("ending the same bond twice is refused", refused, text)
    check("remove_sibling reports its rowcount",
          db.remove_sibling(G, DS3, DS1) == 1 and db.remove_sibling(G, DS3, DS1) == 0)
    check("ahc disownsibling resolves", canonical("disownsibling") == "disownsibling")
    check("the disownsibling prefix line counts as a command",
          is_command("ahc disownsibling @x"))

    print(f"\nALL {len(PASS)} CHECKS PASSED")


if __name__ == "__main__":
    try:
        main()
    finally:
        import shutil
        shutil.rmtree(SCRATCH, ignore_errors=True)
