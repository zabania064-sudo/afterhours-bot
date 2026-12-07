"""Levels assertion harness: the rank-role plan (Amendment K).

Standalone:  python3 tools/test_levels.py
The rank role must always match the level, in both directions: a
downgrade strips the old rank, a downgrade below the ladder strips
it and grants nothing, and non-ladder roles are never touched.
Exits non-zero on the first failed guarantee.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cogs.levels import rank_for_level, rank_role_plan  # noqa: E402

PASS = []


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError(f"FAIL: {name} {detail}")
    PASS.append(name)
    print(f"  ok: {name}")


def main():
    check("the ladder starts at level 5",
          rank_for_level(4) is None and rank_for_level(5) == "Lv 5 Night Owl")
    rank, strip = rank_role_plan(12, ["Lv 5 Night Owl"])
    check("climbing across a rank grants the new one and strips the old",
          rank == "Lv 10 Night Walker" and strip == ["Lv 5 Night Owl"])
    rank, strip = rank_role_plan(12, ["Lv 10 Night Walker"])
    check("holding the right rank is a no-op", rank == "Lv 10 Night Walker" and strip == [])
    rank, strip = rank_role_plan(7, ["Lv 10 Night Walker"])
    check("a downgrade across ranks strips the higher role",
          rank == "Lv 5 Night Owl" and strip == ["Lv 10 Night Walker"])
    rank, strip = rank_role_plan(3, ["Lv 5 Night Owl"])
    check("a downgrade below the ladder strips the role and grants nothing",
          rank is None and strip == ["Lv 5 Night Owl"])
    rank, strip = rank_role_plan(3, [])
    check("unranked with nothing held stays clean", rank is None and strip == [])
    rank, strip = rank_role_plan(3, ["Eternal Night"])
    check("legacy rank names are stripped on a deep downgrade too",
          rank is None and strip == ["Eternal Night"])
    rank, strip = rank_role_plan(3, ["Adventurer", "Lv 5 Night Owl"])
    check("non-ladder roles are never stripped",
          rank is None and strip == ["Lv 5 Night Owl"])
    rank, strip = rank_role_plan(25, ["Adventurer"])
    check("the Adventurer role survives a rank change untouched",
          strip == [] and rank == rank_for_level(25))
    print(f"\nALL {len(PASS)} CHECKS PASSED")


if __name__ == "__main__":
    main()
