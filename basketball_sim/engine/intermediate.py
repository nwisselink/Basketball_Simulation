"""The intermediate engine: every possession is a play against a defense, without following the ball.

IntermediateGame keeps the rules, fouls, free throws, substitutions and box score of the simple
engine (game_engine.py) and replaces what happens in between with draws from distributions:

    length of the possession   gamma; the shortest ones are fast breaks
    play                       the base offense (schemes.PLAYS) or something from the mix
    ball screen                switched or covered by the defense's rules, which decides who is open
    passes                     how many: Poisson, by play and defense
    turnover                   by play, defense, pressure and the players involved
    ending and shooter         drive, pull-up, roll, pop, spot-up, cut, post move, putback
    shot depth and spot        a distribution for each zone and ending, as x, y in feet from the rim
    space                      gamma, in feet to the nearest defender
    make                       logistic in depth, skill, space, tired legs and the shooter's night

The advanced engine (advanced.py) is the same game with the passes, turnovers, shooter and assist
replaced by the ball's way from player to player. The methods it changes are under "The ball".
The calibrated numbers are in schemes.py and TUNING.
"""
import math
from types import SimpleNamespace

from basketball_sim.engine.game_engine import Game
from basketball_sim.engine.schemes import (
    ACTIONS, ASSIGNED, ATTACK, ATTENTION, CALLED, CHOICES, COUNTERS, COVERAGES, DEFENSES, FEATURED, LIKE_SIZE, MISMATCH, PLAYS,
    SWITCHED, check_players, holds, scoring, team_scheme,
)
from basketball_sim.engine.tactics import LIVE

ZONES = ("rim", "short", "mid", "three")
TUNING = {
    "length_shape": 5.0,      # gamma shape of possession lengths
    "fast": 8.5,              # seconds: anything shorter is a fast break
    "base": {"rim": .345, "short": -.575, "mid": -.655, "three": -.815},  # log-odds, average players
    "depth": {"rim": -.04, "short": -.035, "mid": -.03, "three": -.09},  # per foot beyond the middle of the zone
    "middle": {"rim": 2.0, "short": 8.5, "mid": 17.0, "three": 23.5},
    "space": {"rim": .10, "short": .11, "mid": .11, "three": .12},  # log-odds per foot of space
    "skill": .041,            # log-odds per rating point of shooter over defender
    "create": .012,           # feet of space per rating point
    "turnover": .94,
    "three_rate": .79,
    "tired_shooter": .55,     # log-odds lost by a shooter with nothing left
    "tired_defender": 1.6,    # feet of space given up by a defender with nothing left
    "form": .16,              # spread of a player's good and bad nights, log-odds
}
FOULS = {"rim": 2.4, "short": 1.4, "mid": .65, "three": .27}
RATING = 66.0                 # an average rotation player
MAKE_LIMITS = (.03, .92)
HANDLER = (1.7, 1.4, 1.0, .5, .3)   # smallest to biggest player on the floor
SCREENER = (.1, .2, .5, 1.3, 1.9)
POST = (.05, .2, .6, 1.4, 2.0)
BOARDS = (.6, .75, .95, 1.25, 1.45)
SPOT = (1.1, 1.2, 1.1, .8, .5)
CUT = (.7, 1.0, 1.2, 1.1, 1.0)
CORNER_FEET, ARC_FEET = 21.7, 22.2
HOW = {"Transition": " on the break", "Second chance": ""}


class Five:
    """A lineup, smallest to biggest, with the averages the model keeps asking for."""

    def __init__(self, players):
        self.players = sorted(players, key=lambda p: (p.measurables["height"], p.measurables["weight"], str(p.id)))
        n = len(self.players)

        def avg(key):
            return sum(p.ratings[key] for p in self.players) / n

        self.passing, self.speed, self.boards = avg("passing"), avg("speed"), avg("rebounding")
        self.perimeter, self.interior = avg("perimeter_defense"), avg("interior_defense")
        self.rim = .5 * self.interior + .5 * max(p.ratings["interior_defense"] for p in self.players)
        self.scoring = sum(scoring(p) for p in self.players) / n
        # spots 0-4 even when somebody is missing
        self.spots = [round(i * 4 / max(1, n - 1)) for i in range(n)]


class IntermediateGame(Game):
    model = "intermediate"
    defenses = {name: {k: v for k, v in d.items() if k in ("seconds", "def_legs")} for name, d in DEFENSES.items()}
    zone_call, press_call = "2-3 zone", "1-2-1-1 press"
    team_fatigue = 0.0  # tired legs count player by player here
    trim = {}      # log-odds on top of the edges in schemes.py: {play or coverage: x}

    def default_tactics(self, side):
        return {**super().default_tactics(side), **team_scheme(getattr(self, side)), "players": {}, "attack": None}

    def check_tactics(self, side, changes):
        ours = {p.id for p in getattr(self, side).roster}
        theirs = {p.id for p in (self.away if side == "home" else self.home).roster}
        check_players(changes.get("players") or {}, theirs, ours)
        if changes.get("attack") is not None and changes["attack"] not in theirs:
            raise ValueError("The defender to attack must be on the other team.")

    def plan_tactics(self, side, plan):
        """plan: {"scheme": any tactics, "players": ..., "attack": ...}, all optional. Anything
        about players who are gone is ignored."""
        ours = {p.id for p in getattr(self, side).roster}
        theirs = {p.id for p in (self.away if side == "home" else self.home).roster}
        changes = dict(plan.get("scheme") or {})
        if changes.get("go_to") not in ours:
            changes.pop("go_to", None)
        changes["players"] = {
            pid: {k: v for k, v in p.items() if k != "defender" or v in ours}
            for pid, p in (plan.get("players") or {}).items() if pid in theirs and p}
        changes["attack"] = plan.get("attack") if plan.get("attack") in theirs else None
        return changes

    def tactic_choices(self):
        return {**super().tactic_choices(), **CHOICES}

    def start(self):
        super().start()
        self._fives = {}
        self._seconds = 0.0
        self._form = {p.id: self.rng.gauss(0, TUNING["form"]) for p in self.home.roster + self.away.roster}

    # -------------------
    # Clock, tactics and legs
    # -------------------
    def _possession_seconds(self):
        average = super()._possession_seconds()
        if not self.live:
            average = self._live_seconds(average)
        shape = TUNING["length_shape"]
        return min(1.05 * self.shot_clock_full + 5, max(2.0, self.rng.gammavariate(shape, average / shape)))

    def _modifiers(self, offense, defense):
        mods = self._live_modifiers(offense, defense)
        plans = self.tactics[self._side(defense)].get("players")
        if plans:
            for p in offense.get_lineup():
                mods["def_legs"] *= ATTENTION[plans.get(p.id, {}).get("attention", "Normal")].get("legs", 1.0)
        return mods

    def _play_possession(self, offense, defense, seconds):
        self._seconds = seconds
        super()._play_possession(offense, defense, seconds)

    def _after_possession(self, offense, defense, seconds, mods):
        # Legs go by the player: good stamina lasts, and the clock matters more than the count
        base = self.cfg["fatigue_per_possession"]
        for p in offense.get_lineup() + defense.get_lineup():
            p.fatigue = max(-base, p.fatigue + base * (RATING - p.ratings["stamina"]) / 80)
        super()._after_possession(offense, defense, seconds, mods)

    def _end_period(self):
        super()._end_period()
        if not self.live and not self.finished:  # a live game rests everyone itself
            for p in self.home.roster + self.away.roster:
                p.fatigue = max(0.0, p.fatigue - (0.1 if self.overtimes else 0.3))

    # -------------------
    # One trip
    # -------------------
    def _five(self, lineup):
        key = tuple(p.id for p in lineup)
        five = self._fives.get(key)
        if five is None:
            five = self._fives[key] = Five(lineup)
        return five

    def _pick(self, five, spots, rating, power=1.5, skip=(), go_to=None, usage=None):
        """A player by where he plays and how good he is at something. usage: {id: multiplier}."""
        players, weights = [], []
        for p, i in zip(five.players, five.spots):
            if p not in skip:
                w = spots[i] * max(5.0, p.ratings[rating] - 20) ** power
                if usage:
                    w *= usage.get(p.id, 1.0)
                players.append(p)
                weights.append(w * LIVE["go_to_weight"] if p.id == go_to else w)
        return self.rng.choices(players, weights=weights)[0] if players else five.players[0]

    def _choose_play(self, tactics, defense, second):
        rng = self.rng
        if second:
            return "Second chance"
        if self._seconds < TUNING["fast"] or rng.random() < defense.get("break", 0):
            return "Transition"
        if tactics["play"] != "Balanced" and rng.random() < FEATURED:
            return tactics["play"]
        return rng.choices(CALLED, weights=(1.4, .6, 1.5, .8, 1.0, .7, .8))[0]

    def _run_possession(self, offense, off_lineup, def_lineup, shot_clock, bonus, mods):
        rng = self.rng
        off, dfn = self._five(off_lineup), self._five(def_lineup)
        side = self._side(offense)
        tactics, rules = self.tactics[side], self.tactics["away" if side == "home" else "home"]
        defense = DEFENSES[rules["defense"]]
        second = shot_clock < self.shot_clock_full
        name = self._choose_play(tactics, defense, second)
        play = PLAYS[name]
        if name in ("Transition", "Second chance"):
            guarded, defense = None, DEFENSES["Man"]  # nobody is set yet
        else:
            guarded = rules["defense"]
        go_to = mods["go_to"]
        guards = dict(zip(off.players, dfn.players))  # matched up by size
        man = guarded in ("Man", "1-2-1-1 press")

        # The gameplan: extra attention, assigned defenders, and a defender the offense goes at
        plans = rules.get("players") if guarded else None
        eyes, starts, usage, screens, gains = {}, None, None, None, {}
        if plans:
            if man:
                gains = self._assign(guards, plans)
            for p in off.players:
                special = ATTENTION[plans.get(p.id, {}).get("attention", "Normal")]
                if "usage" in special:
                    eyes[p] = special
            if eyes:
                starts = {p.id: e.get("starts", 1.0) for p, e in eyes.items()}
                usage = {p.id: e["usage"] for p, e in eyes.items()}
        if gains:  # a stopper keeps the ball away from him, a weak defender invites it
            starts, usage = dict(starts or {}), dict(usage or {})
            for p, gain in gains.items():
                less = math.exp(-ASSIGNED["usage"] * gain)
                starts[p.id], usage[p.id] = starts.get(p.id, 1.0) * less, usage.get(p.id, 1.0) * less
        target = None
        if man and tactics.get("attack") is not None:
            target = next((p for p, d in guards.items() if d.id == tactics["attack"]), None)
            if target:
                starts, usage, screens = dict(starts or {}), dict(usage or {}), {target.id: ATTACK["screens"]}
                starts[target.id] = starts.get(target.id, 1.0) * ATTACK["usage"]
                usage[target.id] = usage.get(target.id, 1.0) * ATTACK["usage"]

        # Who starts it, and the screen
        if name == "Isolation":
            handler = self._pick(off, (1.3, 1.3, 1.2, .8, .5), "finishing", 3.0, go_to=go_to, usage=starts)
        else:
            handler = self._pick(off, HANDLER, "ball_handling", 2.0, go_to=go_to, usage=starts)
        cover, coverage, screener = None, None, None
        if play["screen"]:
            screener = self._pick(off, SCREENER, "strength", 1.0, skip=(handler,), usage=screens)
            if man:
                a, b = guards.get(handler), guards.get(screener)
                rule, special = rules["switching"], "Team rule"
                if plans:  # this ball handler gets his own coverage
                    special = plans.get(handler.id, {}).get("coverage", "Team rule")
                    rule = {"Team rule": rule, "Switch": "Everything"}.get(special, "Never")
                if a and b and (rule == "Everything" or rule == "Like size" and abs(
                        a.measurables["height"] - b.measurables["height"]) <= LIKE_SIZE):
                    coverage, cover = "Switch", SWITCHED
                    guards[handler], guards[screener] = b, a
                    gains = {p: x for p, x in gains.items() if p not in (handler, screener)}  # they left their men
                else:
                    coverage = rules["coverage"] if special in ("Team rule", "Switch") else special
                    cover = COVERAGES[coverage]
        layers = [x for x in (defense, cover) if x]

        # Turnovers: the chance for the whole possession, before anyone's hands count
        chance = self.cfg["base_turnover"] * TUNING["turnover"] * mods["turnover"] * play["turnover"]
        if guarded:
            chance *= DEFENSES[guarded].get("turnover", 1.0)
        elif rules["defense"] == "1-2-1-1 press" and name == "Transition":
            chance *= 1.1
        if cover:
            chance *= cover.get("turnover", 1.0)

        # What it can end in
        actions, weights = [], []
        spread = self._three_point_mult(offense) * mods["three_rate"] * TUNING["three_rate"]
        for action, w in play["ends"].items():
            for layer in layers:
                w *= layer["ends"].get(action, 1.0) if "ends" in layer else 1.0
            if action in ("spot", "pop"):
                w *= .5 + .5 * spread
            if handler in eyes and action in ("drive", "pullup"):
                w *= eyes[handler]["usage"]
            if handler in gains and action in ("drive", "pullup"):
                w *= math.exp(-ASSIGNED["usage"] * gains[handler])
            if action == "cut" and eyes:
                w *= max(e.get("cut", 1.0) for e in eyes.values())
            actions.append(action)
            weights.append(w)

        t = SimpleNamespace(
            off=off, dfn=dfn, name=name, play=play, second=second, guarded=guarded, coverage=coverage, eyes=eyes, guards=guards,
            handler=handler, screener=screener, go_to=go_to, starts=starts, usage=usage, chance=chance, actions=actions,
            weights=weights, usual=play["passes"] + defense.get("passes", 0), passes=0, passer=None)
        gone = self._develop(t)
        if gone:
            return gone
        action, shooter = t.action, t.shooter
        spec = ACTIONS[action]
        r = shooter.ratings

        # Where from
        rim, short, mid, three = spec["zones"]
        if three:
            three *= spread * math.exp((r["shooting"] - RATING) / 28)
            if shooter in eyes:
                three *= eyes[shooter].get("three", 1.0)
        zone = rng.choices(ZONES, weights=(rim, short, mid, three))[0]
        distance, x, y = self._spot(zone, spec)
        gone, x = self._feed(t, x, y)
        if gone:
            return gone

        # How open
        guard = guards.get(shooter) or rng.choice(dfn.players)
        g = guard.ratings
        outside = zone in ("mid", "three")
        stopping = "perimeter_defense" if outside else "interior_defense"
        creator = shooter if action in ("drive", "pullup", "post", "putback") else t.passer or handler
        move = (.5 * creator.ratings["speed"] + .5 * creator.ratings["ball_handling"] if action in ("drive", "pullup")
                else r["strength"] if action in ("post", "putback") else .5 * creator.ratings["passing"] + .5 * off.passing)
        hold = g["strength"] if action in ("post", "putback") else .5 * g["speed"] + .5 * g["perimeter_defense"]
        space = spec["open"] + TUNING["create"] * (move - hold) + self._movement(t)
        for layer in layers:
            space += layer.get("open", {}).get(action, 0.0)
        space += COUNTERS.get((name, guarded), 0.0) + COUNTERS.get((name, coverage), 0.0)
        if coverage == "Switch":  # hunt the mismatch
            if action in ("drive", "pullup"):
                space += MISMATCH * max(-10.0, min(20.0, r["speed"] - g["speed"]))
            elif shooter is screener:
                space += MISMATCH * 2 * max(-3.0, min(8.0, shooter.measurables["height"] - guard.measurables["height"]))
        for p, e in eyes.items():
            if p is shooter:
                space += e.get("open", 0.0) + e.get("outside" if outside else "inside", 0.0)
            else:  # the help came from somewhere, most of all when he had the ball
                space += e.get("others", 0.0) * (1.4 if p is handler else .8)
        if shooter in gains:
            threat = 1 + (scoring(shooter) - off.scoring) / ASSIGNED["threat"]
            space -= ASSIGNED["open"] * gains[shooter] * max(0.0, min(3.0, threat))
        space += TUNING["tired_defender"] * max(0.0, guard.fatigue)
        feet = rng.gammavariate(4.0, max(.8, space) / 4)
        self._shot(t, x, y, feet)

        # In or out
        skill = (r["shooting"] if outside else .6 * r["finishing"] + .4 * r["shooting"] if zone == "short"
                 else .85 * r["finishing"] + .15 * r["strength"])
        helping = dfn.perimeter if outside else dfn.rim if zone == "rim" else dfn.interior
        against = defense["guard"] * g[stopping] + (1 - defense["guard"]) * helping
        look = (TUNING["base"][zone] + TUNING["depth"][zone] * (distance - TUNING["middle"][zone])
                + TUNING["space"][zone] * (min(feet, 12.0) - 4.0))
        odds = (look + TUNING["skill"] * (skill - against) + self._form[shooter.id] + play["edge"] + self.trim.get(name, 0.0) + self.trim.get(coverage, 0.0)
                - TUNING["tired_shooter"] * max(0.0, shooter.fatigue)
                + 4.9 * bonus + 4.2 * mods["three" if zone == "three" else "two"])
        for layer in layers:
            odds += layer["edge"]
        if go_to is not None and shooter.id == go_to:
            odds += 4.2 * LIVE["go_to_make_prob"]
        if shooter is target:
            odds += ATTACK["edge"]
        chance = max(MAKE_LIMITS[0], min(MAKE_LIMITS[1], 1 / (1 + math.exp(-odds))))

        value = 3 if zone == "three" else 2
        fouls = FOULS[zone] * DEFENSES[guarded].get("fouls", 1.0) if guarded else FOULS[zone]
        result = {"shooter": shooter, "distance": distance, "defender": guard, "fouls": fouls}
        # A miss that draws a foul isn't a shot in the box score, so shots that count go in a bit
        # more often than `chance`. The log keeps the chance for shots that count.
        whistle = min(1.0, self.cfg["shooting_foul_on_miss_rate"] * mods["fouls"] * fouls)

        def counted(p):
            return round(p / (p + (1 - p) * (1 - whistle)), 3)

        shot = [round(x, 1), round(y, 1), round(feet, 1), counted(1 / (1 + math.exp(-look))), action]
        if rng.random() < chance:
            result["assist"] = self._assist(t, spec["assist"] * self.cfg["assist_rate_on_makes"])
            if rng.random() < .05 * fouls:
                result.update(type="free_throws", shots=1, value=value)
            else:
                result.update(type=f"{value}pt_make", points=value)
        else:
            result.update(shot_type=value, **self._rebound(value, off, dfn, defense, mods))
        assist = result.get("assist")
        shot += [guard.id, assist.id if assist else None, counted(chance)]
        return self._describe(t, result, shot)

    # -------------------
    # The ball: what the advanced engine does pass by pass. t: the trip so far
    # -------------------
    def _develop(self, t):
        """How the play unfolds. Sets t.action, t.shooter and t.passes, or returns a turnover."""
        rng, off, handler = self.rng, t.off, t.handler
        limit, count, product = math.exp(-t.usual), 0, rng.random()  # a Poisson draw
        while product > limit:
            count += 1
            product *= rng.random()
        t.passes = count

        culprit = handler if count == 0 or rng.random() < .6 else rng.choice(off.players)
        stopper = t.guards.get(culprit) or rng.choice(t.dfn.players)
        care = .8 * culprit.ratings["ball_handling"] + .2 * off.passing
        pressure = .3 * (.5 * stopper.ratings["perimeter_defense"] + .5 * t.dfn.speed - RATING)
        chance = t.chance * (1 - (care - pressure) / 100) * (1 + .3 * max(0.0, culprit.fatigue)) * (1 + .03 * (count - t.play["passes"]))
        if culprit in t.eyes:
            chance *= t.eyes[culprit].get("turnover", 1.0)
        if rng.random() < chance:
            return self._describe(t, self._turnover(culprit, stopper))

        t.action = rng.choices(t.actions, weights=t.weights)[0]
        t.shooter = self._finisher(t, handler)
        return None

    def _turnover(self, player, thief):
        rng = self.rng
        return {"type": "turnover_live" if rng.random() < .6 else "turnover_dead", "player": player,
                "thief": thief if rng.random() < .6 else None}

    def _finisher(self, t, holder):
        """Who shoots. holder has the ball, so somebody else catches and shoots."""
        action, off, go_to, usage = t.action, t.off, t.go_to, t.usage
        if action in ("drive", "pullup"):
            return holder
        if action == "roll":
            return t.screener
        if action == "pop":
            back = t.name == "Spanish pick and roll"  # there a guard sets the back screen and pops out
            return (t.screener if t.screener and not back
                    else self._pick(off, SPOT if back else SCREENER, "shooting", 2.0, (holder, t.screener), go_to, usage))
        if action == "spot":
            return self._pick(off, SPOT, "shooting", 1.6, (holder,), go_to, usage)
        if action == "cut":
            return self._pick(off, CUT, "finishing", 1.2, (holder,), go_to, usage)
        if action == "post":
            return self._pick(off, POST, "finishing", 1.5, (), go_to, usage)
        return self._pick(off, BOARDS, "rebounding", 1.2)

    def _feed(self, t, x, y):
        """The pass to the shooter. Returns (a turnover or None, x of the shot)."""
        return None, x

    def _movement(self, t):
        """Feet of space from moving the ball."""
        return .06 * (t.passes - t.play["passes"])

    def _shot(self, t, x, y, feet):
        """Called for every shot that gets off."""

    def _assist(self, t, rate):
        if self.rng.random() >= rate / .52:
            return None
        if t.shooter is not t.handler and self.rng.random() < .55:
            return t.handler
        return self._pick(t.off, (1, 1, 1, 1, 1), "passing", 1.5, (t.shooter,))

    @staticmethod
    def _assign(guards, plans):
        """Put the chosen defenders on their men. Whoever had him takes the other man. Returns
        {scorer: how much better his new defender is}, below 0 when he is worse."""
        by_size = dict(guards)
        on_floor = {d.id: p for p, d in guards.items()}
        for p in list(guards):
            wanted = plans.get(p.id, {}).get("defender")
            if wanted in on_floor and guards[p].id != wanted:
                other = on_floor[wanted]
                guards[p], guards[other] = guards[other], guards[p]
                on_floor[guards[p].id], on_floor[guards[other].id] = p, other
        most = ASSIGNED["most"]
        return {p: max(-most, min(most, holds(d, p) - holds(by_size[p], p))) for p, d in guards.items() if d is not by_size[p]}

    def _spot(self, zone, spec):
        """Distance, and x (sideline to sideline) and y (toward half court), in feet from the rim."""
        rng = self.rng
        if zone == "three":
            if rng.random() < spec["corner"]:
                x = min(24.0, CORNER_FEET + rng.expovariate(2.5))
                y = rng.uniform(-3.0, 6.0)
                x *= rng.choice((-1, 1))
                return max(22.0, round(math.hypot(x, y), 1)), x, y
            distance = min(38.0, ARC_FEET + rng.gammavariate(1.7, .95))
            angle = math.radians(max(18.0, min(162.0, rng.gauss(90, 34))))
        else:
            if zone == "rim":
                distance = 4 * rng.betavariate(2.0, 2.2)
            elif zone == "short":
                distance = max(4.2, min(14.0, rng.gauss(8.3, 2.6)))
            else:
                distance = max(14.1, min(21.5, rng.gauss(17.0, 2.0)))
            angle = math.radians(rng.uniform(5, 175))
        distance = round(distance, 1)
        x, y = distance * math.cos(angle), distance * math.sin(angle)
        if abs(x) > 24:
            x = math.copysign(24.0, x)
            y = math.sqrt(max(0.0, distance ** 2 - 576))
        return distance, x, y

    def _rebound(self, value, off, dfn, defense, mods):
        weight = self.cfg["def_reb_weight"] * mods["def_reb"] * defense.get("def_reb", 1.0)
        mine, theirs = off.boards * len(off.players), dfn.boards * len(dfn.players) * weight
        ours = self.rng.random() < mine / (mine + theirs)
        return {"type": f"{value}pt_miss_{'off' if ours else 'def'}_rebound",
                "rebounder": self._pick(off if ours else dfn, BOARDS, "rebounding", 1.2)}

    # -------------------
    # What gets remembered
    # -------------------
    def _describe(self, t, result, shot=None):
        if self.live:
            play = t.name
            result["how"] = HOW.get(play, f" out of {'the ' if play == 'Triangle' else ''}{play[0].lower() + play[1:]}"
                                    if play != "Spanish pick and roll" else " out of the Spanish pick and roll")
            if shot and shot[4] == "putback":
                result["how"] = " on the putback"
        if self.track:
            result["detail"] = self._detail(t, shot)
        return result

    def _detail(self, t, shot):
        def tired(five):
            return round(sum(max(0.0, p.fatigue) for p in five.players) / len(five.players), 2)

        return {"play": t.name, "defense": t.guarded, "coverage": t.coverage, "passes": t.passes, "tired": tired(t.off),
                "def_tired": tired(t.dfn), "focus": self._focus(t.eyes) if t.guarded else None, "shot": shot}

    @staticmethod
    def _focus(eyes):
        used = [e for e in eyes.values()]
        return next((name for name, e in ATTENTION.items() if e in used), "Normal")

    def _log_possession(self, side, seconds):
        super()._log_possession(side, seconds)
        for s in ("home", "away"):  # smallest to biggest, so the same five always look the same
            self._current[s] = [p.id for p in self._five(getattr(self, s).get_lineup()).players]

    def _log_play(self, result):
        super()._log_play(result)
        now, new = self._current, result["detail"]
        shot = new.pop("shot")
        if "detail" not in now:  # the play called; second chances only add shots
            now["detail"] = {**new, "shots": []}
        if shot:
            now["detail"]["shots"].append(shot)

    def _drop_shot(self):
        super()._drop_shot()
        self._current["detail"]["shots"].pop()
