"""After Hours RPG — the instant auto-battle engine (pure, seeded).

Battles resolve in one calculation burst: combatants act by SPD with
fixed class behaviors (Warrior guards a hurt ally, Assassin focuses
the weakest enemy, Mage heals a low ally else casts), and boss fights
bend the rules through EFFECT HOOKS — checkpoints where a special
rule steps in:

    battle_start   HP inflation, curses
    turn_start     corruption DoT, silence/charm schedules, enrage
    outgoing       damage about to land (magic cancel zeroes it)
    damage_dealt   life drain
    damage_taken   damage reflect
    after_damage   HP thresholds (second phases, summon adds)
    boss_action    a boss spends its turn on a special move (stun breath)
    on_death       rising again (the King's second phase)

New boss effects plug into these checkpoints instead of reopening the
engine. Hard turn cap: 100 rounds; at the cap the side with the
higher remaining HP percentage wins. The log holds KEY events only
(effects, deaths, heals, phase changes) — the cog posts a summary.
"""
import random

from core import rpg

TURN_CAP = 100


class Combatant:
    def __init__(self, name, side, cls, stats, *, ref=None, dmg_pct=0):
        self.name = name
        self.side = side                # "party" or "enemy"
        self.cls = cls                  # warrior / assassin / mage / monster
        self.ref = ref                  # char_id (party) or (slot, batch) (enemy)
        self.max_hp = max(1, int(stats["hp"]))
        self.hp = float(self.max_hp)
        self.atk = float(stats["atk"])
        self.defense = float(stats["def"])
        self.spd = float(stats["spd"])
        self.crit = float(stats["crit"])
        self.dmg_pct = dmg_pct          # +% damage dealt (gear / titles)
        self.effects = []               # boss effects riding on this combatant
        self.stunned = 0
        self.silenced = 0               # Mage healing blocked while > 0
        self.charmed = 0
        self.guarding = None            # the ally this Warrior protects
        self.guard_rounds = 0
        self.last_hit_by = None         # name of the last combatant to hurt this one
        self.atk_mult = 1.0
        self.def_mult = 1.0

    @property
    def alive(self):
        return self.hp > 0

    @property
    def hp_pct(self):
        return self.hp / self.max_hp if self.max_hp else 0.0


# ---------------- effects ----------------

class Effect:
    name = "effect"

    def battle_start(self, battle, owner):
        pass

    def turn_start(self, battle, owner, round_no):
        pass

    def outgoing(self, battle, attacker, defender, dmg, kind):
        return dmg

    def damage_dealt(self, battle, attacker, defender, dmg, kind):
        pass

    def damage_taken(self, battle, owner, attacker, dmg, kind):
        pass

    def after_damage(self, battle, owner):
        pass

    def boss_action(self, battle, owner):
        return False

    def on_death(self, battle, owner):
        return False


class MagicCancel(Effect):
    """The boss's aura eats spells: party MAGIC attacks deal nothing.
    Healing is not an attack and still works — the Mage becomes the
    party's lifeline instead of a cannon."""
    name = "Magic Cancel"

    def outgoing(self, battle, attacker, defender, dmg, kind):
        if kind == "magic" and attacker.side == "party":
            if not battle.flags.get("magic_cancel_logged"):
                battle.flags["magic_cancel_logged"] = True
                battle.log(f"✦ {defender.name}'s aura swallows the spell — magic does nothing here.")
            return 0.0
        return dmg


class DamageReflect(Effect):
    name = "Damage Reflect"

    def __init__(self, pct=0.30):
        self.pct = pct

    def damage_taken(self, battle, owner, attacker, dmg, kind):
        if kind in ("reflect", "dot") or dmg <= 0 or not attacker.alive:
            return
        back = dmg * self.pct
        battle.raw_damage(attacker, back, "reflect", source=owner)
        battle.log(f"✦ {owner.name} reflects {back:.0f} damage back at {attacker.name}.")


class LifeDrain(Effect):
    name = "Life Drain"

    def __init__(self, pct=0.50):
        self.pct = pct

    def damage_dealt(self, battle, attacker, defender, dmg, kind):
        if dmg > 0 and attacker.alive:
            healed = min(attacker.max_hp - attacker.hp, dmg * self.pct)
            if healed > 0:
                attacker.hp += healed
                battle.log(f"✦ {attacker.name} drains {healed:.0f} HP from the wound.")


class StunBreath(Effect):
    """Every third boss turn is a breath weapon instead of a bite:
    light damage to the whole party and a chance to stun each member."""
    name = "Stun Breath"

    def boss_action(self, battle, owner):
        if battle.round_no % 3 != 0:
            return False
        battle.log(f"✦ {owner.name} rears back and breathes a stunning blast!")
        for member in list(battle.party):
            if not member.alive:
                continue
            battle.deal_damage(owner, member, owner.atk * 0.5, "physical")
            if member.alive and battle.rng.random() < 0.35:
                member.stunned = max(member.stunned, 1)
                battle.log(f"✦ {member.name} is stunned!")
        return True


class HPInflation(Effect):
    name = "HP Inflation"
    MULT = 1.6

    def battle_start(self, battle, owner):
        owner.max_hp = round(owner.max_hp * self.MULT)
        owner.hp = float(owner.max_hp)
        battle.log(f"✦ {owner.name} swells to an unnatural size — {owner.max_hp:,} HP.")


class DragonSecondPhase(Effect):
    name = "Second Phase"

    def after_damage(self, battle, owner):
        if not battle.flags.get("dragon_phase2") and owner.alive and owner.hp_pct <= 0.5:
            battle.flags["dragon_phase2"] = True
            owner.atk_mult *= 1.3
            battle.log(f"✦ Wounded past bearing, {owner.name} fights with desperate fury — its damage rises!")


class Silence(Effect):
    """Rounds 1, 6, 11, ...: the party's Mage cannot heal for 2 turns."""
    name = "Silence"

    def turn_start(self, battle, owner, round_no):
        if (round_no - 1) % 5 != 0:
            return
        for member in battle.party:
            if member.cls == "mage" and member.alive:
                member.silenced = max(member.silenced, 2)
                battle.log(f"✦ A hush falls over {member.name} — their healing is silenced.")


class Curse(Effect):
    name = "Curse"

    def battle_start(self, battle, owner):
        for member in battle.party:
            member.atk_mult *= 0.85
            member.def_mult *= 0.85
        battle.log("✦ A curse settles on the party — attack and defense weakened.")


class Charm(Effect):
    """Rounds 4, 10, 16, ...: one party member turns on their allies."""
    name = "Charm"

    def turn_start(self, battle, owner, round_no):
        if round_no < 4 or (round_no - 4) % 6 != 0:
            return
        targets = [m for m in battle.party if m.alive]
        if not targets:
            return
        victim = battle.rng.choice(targets)
        victim.charmed = max(victim.charmed, 2)
        battle.log(f"✦ {owner.name}'s whisper finds {victim.name} — they turn on their own party!")


class Corruption(Effect):
    name = "Corruption"

    def turn_start(self, battle, owner, round_no):
        for member in list(battle.party):
            if member.alive:
                battle.raw_damage(member, member.max_hp * 0.01, "dot", source=owner)


class SummonAdds(Effect):
    name = "Summon Adds"

    def after_damage(self, battle, owner):
        for threshold in (0.66, 0.33):
            key = f"adds_{int(threshold * 100)}"
            if not battle.flags.get(key) and owner.alive and owner.hp_pct <= threshold:
                battle.flags[key] = True
                for _ in range(2):
                    minion = Combatant("Demon Minion", "enemy", "monster",
                                       {"hp": 220, "atk": 30, "def": 12, "spd": 8, "crit": 5})
                    battle.enemies.append(minion)
                battle.log(f"✦ {owner.name} tears the dark open — two demons answer the call!")


class Enrage(Effect):
    name = "Enrage"

    def turn_start(self, battle, owner, round_no):
        if owner.alive and owner.hp_pct < 0.30:
            owner.atk_mult += 0.05
            if not battle.flags.get("enrage_logged"):
                battle.flags["enrage_logged"] = True
                battle.log(f"✦ Below a third of his strength, {owner.name} begins to rage — his blows keep growing.")


class KingSecondPhase(Effect):
    name = "Second Phase"

    def on_death(self, battle, owner):
        if battle.flags.get("king_phase2"):
            return False
        battle.flags["king_phase2"] = True
        owner.hp = owner.max_hp * 0.5
        owner.atk_mult *= 1.2
        battle.log("✦ The King falls — and rises again, crown unbroken, fury doubled in his eyes.")
        return True


def dragon_effects():
    """The Ancient Dragon's kit — exactly 6 effects."""
    return [MagicCancel(), DamageReflect(0.30), LifeDrain(0.50),
            StunBreath(), HPInflation(), DragonSecondPhase()]


def king_effects():
    """The King's kit — exactly 10 effects. His reflect and drain run
    gentler than the dragon's (0.20 / 0.35): with ten rules stacked,
    full-strength copies made the fight a wall no party could climb."""
    return [MagicCancel(), DamageReflect(0.20), LifeDrain(0.35), Silence(),
            Curse(), Charm(), Corruption(), SummonAdds(), Enrage(),
            KingSecondPhase()]


# ---------------- the battle ----------------

class Battle:
    def __init__(self, party, enemies, rng):
        self.party = party
        self.enemies = enemies
        self.rng = rng
        self.log_lines = []
        self.flags = {}
        self.round_no = 0

    def log(self, text):
        if len(self.log_lines) < 60:
            self.log_lines.append(text)

    def all_combatants(self):
        return self.party + self.enemies

    def effects_of(self, combatant):
        return combatant.effects

    def boss_effects(self, side):
        out = []
        for c in (self.enemies if side == "enemy" else self.party):
            out.extend(c.effects)
        return out

    # -- damage plumbing: every point of damage in the game flows
    #    through deal_damage (attacks) or raw_damage (reflect / DoT) --

    def deal_damage(self, attacker, defender, raw_atk, kind):
        """An attack: mitigation, crit, hooks, then application."""
        dmg = raw_atk * (100 / (100 + defender.defense * defender.def_mult))
        dmg *= self.rng.uniform(0.9, 1.1)
        if attacker.side == "party":
            dmg *= 1 + attacker.dmg_pct / 100
        crit = self.rng.uniform(0, 100) < attacker.crit
        if crit:
            dmg *= 1.5
        dmg = max(1.0, dmg)
        for effect in self.boss_effects(defender.side):
            dmg = effect.outgoing(self, attacker, defender, dmg, kind)
        if dmg <= 0:
            return 0.0
        defender.hp -= dmg
        defender.last_hit_by = attacker.name
        for effect in attacker.effects:
            effect.damage_dealt(self, attacker, defender, dmg, kind)
        for effect in defender.effects:
            effect.damage_taken(self, defender, attacker, dmg, kind)
        self._after_damage(defender)
        self._check_death(defender)
        return dmg

    def raw_damage(self, target, amount, kind, source=None):
        """True damage that skips mitigation and outgoing hooks
        (reflect, corruption) — it can still trigger thresholds/death."""
        if amount <= 0 or not target.alive:
            return
        target.hp -= amount
        if source is not None:
            target.last_hit_by = source.name
        self._after_damage(target)
        self._check_death(target)

    def _after_damage(self, combatant):
        for effect in combatant.effects:
            effect.after_damage(self, combatant)

    def _check_death(self, combatant):
        if combatant.hp > 0 or combatant in self.flags.get("dead", []):
            return
        for effect in combatant.effects:
            if effect.on_death(self, combatant):
                return  # something raised them again
        combatant.hp = 0.0
        self.flags.setdefault("dead", []).append(combatant)
        self.log(f"✖ {combatant.name} falls.")

    # -- actions --

    def _pick_enemy_target(self, actor):
        alive = [e for e in self.enemies if e.alive]
        if not alive:
            return None
        if actor.cls == "assassin":
            return min(alive, key=lambda e: e.hp)
        if actor.cls == "warrior":
            return max(alive, key=lambda e: e.hp)
        return self.rng.choice(alive)

    def _pick_ally_target(self, actor):
        """Who an enemy (or a charmed member) hits: a guarding
        Warrior's ward redirects the blow to the Warrior, blunted."""
        alive = [m for m in self.party if m.alive]
        if not alive:
            return None, 1.0
        target = self.rng.choice(alive)
        for member in alive:
            if member.guarding is target and member.guard_rounds > 0 and member.alive:
                return member, 0.6
        return target, 1.0

    def _party_act(self, actor):
        if actor.charmed > 0:
            allies = [m for m in self.party if m.alive and m is not actor]
            if allies:
                target = self.rng.choice(allies)
                self.deal_damage(actor, target, actor.atk * actor.atk_mult, "physical")
            return
        if actor.cls == "mage":
            hurt = [m for m in self.party if m.alive and m.hp_pct < 0.65]
            if hurt and actor.silenced <= 0:
                target = min(hurt, key=lambda m: m.hp_pct)
                amount = actor.atk * 1.2 * self.rng.uniform(0.9, 1.1)
                healed = min(target.max_hp - target.hp, amount)
                target.hp += healed
                if healed >= 1:
                    self.log(f"✚ {actor.name} heals {target.name} for {healed:.0f} HP.")
                return
            target = self._pick_enemy_target(actor)
            if target is not None:
                self.deal_damage(actor, target, actor.atk * actor.atk_mult, "magic")
            return
        if actor.cls == "warrior":
            hurt = [m for m in self.party if m.alive and m is not actor and m.hp_pct < 0.4]
            if hurt and actor.guard_rounds <= 0:
                ward = min(hurt, key=lambda m: m.hp_pct)
                actor.guarding = ward
                actor.guard_rounds = 2
                self.log(f"▸ {actor.name} steps in front of {ward.name}.")
                return
        target = self._pick_enemy_target(actor)
        if target is not None:
            self.deal_damage(actor, target, actor.atk * actor.atk_mult, "physical")

    def _enemy_act(self, actor):
        for effect in actor.effects:
            if effect.boss_action(self, actor):
                return
        target, mult = self._pick_ally_target(actor)
        if target is not None:
            self.deal_damage(actor, target, actor.atk * actor.atk_mult * mult, "physical")

    def run(self):
        for combatant in self.all_combatants():
            for effect in combatant.effects:
                effect.battle_start(self, combatant)
        winner = None
        for round_no in range(1, TURN_CAP + 1):
            self.round_no = round_no
            if not any(e.alive for e in self.enemies) or not any(m.alive for m in self.party):
                break
            for combatant in self.all_combatants():
                for effect in combatant.effects:
                    effect.turn_start(self, combatant, round_no)
            order = sorted((c for c in self.all_combatants() if c.alive),
                           key=lambda c: -c.spd)
            for actor in order:
                if not actor.alive:
                    continue
                if not any(e.alive for e in self.enemies) or not any(m.alive for m in self.party):
                    break
                if actor.stunned > 0:
                    actor.stunned -= 1
                    self.log(f"✦ {actor.name} is stunned and loses the turn.")
                    continue
                if actor.side == "party":
                    self._party_act(actor)
                else:
                    self._enemy_act(actor)
            for combatant in self.all_combatants():
                combatant.silenced = max(0, combatant.silenced - 1)
                combatant.charmed = max(0, combatant.charmed - 1)
                combatant.guard_rounds = max(0, combatant.guard_rounds - 1)
                if combatant.guard_rounds == 0:
                    combatant.guarding = None
        party_alive = any(m.alive for m in self.party)
        enemies_alive = any(e.alive for e in self.enemies)
        if party_alive and not enemies_alive:
            winner = "party"
        elif enemies_alive and not party_alive:
            winner = "enemy"
        else:
            party_pct = sum(m.hp for m in self.party) / max(1, sum(m.max_hp for m in self.party))
            enemy_pct = sum(e.hp for e in self.enemies) / max(1, sum(e.max_hp for e in self.enemies))
            winner = "party" if party_pct >= enemy_pct else "enemy"
        return {
            "winner": winner,
            "rounds": self.round_no,
            "log": self.log_lines,
            "party_hp": {m.ref: max(0.0, m.hp) for m in self.party},
            "downed_by": {m.ref: m.last_hit_by for m in self.party if m.hp <= 0},
            "enemies": [{"name": e.name, "ref": e.ref, "hp": max(0.0, e.hp),
                         "dead": not e.alive} for e in self.enemies],
        }


# ---------------- factories ----------------

def party_combatant(name, cls, stats, char_id, atk_buff_pct=0):
    """A party member from final stats (core.rpg.character_stats).
    A Strength Potion's buff folds into ATK here and is consumed by
    the cog when the battle starts."""
    stats = dict(stats)
    if atk_buff_pct:
        stats["atk"] = round(stats["atk"] * (1 + atk_buff_pct / 100))
    combatant = Combatant(name, "party", cls, stats, ref=char_id,
                          dmg_pct=stats.get("dmg_pct", 0))
    return combatant


def enemy_combatant(enemy):
    """A regular monster from core.rpg.enemy_for."""
    return Combatant(enemy["name"], "enemy", "monster", enemy,
                     ref=(enemy["slot"], enemy["batch"]))


def boss_combatant(boss_id):
    """A boss: plain stat block for tier bosses; the dragon and the
    King carry their effect kits (exactly 6 and exactly 10)."""
    if boss_id == "dk":
        spec = rpg.CFG["dk"]
        combatant = Combatant("The Demon King", "enemy", "monster",
                              {"hp": spec["hp"], "atk": spec["atk"], "def": spec["def"],
                               "spd": 10, "crit": 10}, ref=("dk", 0))
        combatant.effects = king_effects()
        return combatant
    spec = rpg.BOSSES[boss_id]
    combatant = Combatant(spec["name"], "enemy", "monster",
                          {"hp": spec["hp"], "atk": spec["atk"], "def": spec["def"],
                           "spd": 8, "crit": 5}, ref=(boss_id, 0))
    if boss_id == "dragon":
        combatant.effects = dragon_effects()
    return combatant


def run_battle(party, enemies, rng=None):
    """Resolve one battle instantly and return the result dict."""
    battle = Battle(party, enemies, rng or random.Random())
    return battle.run()
