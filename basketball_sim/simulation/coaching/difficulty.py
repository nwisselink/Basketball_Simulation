"""How good the computer's programs are (coach mode): the Opponents object of a career.

level        how much their coaches prepare for a game (LEVELS). It picks:
    plan     none, "stars" (only their best players), "full" (what your assistants would do) or
             "deep" (also a defense for what you run, knowing the gameplan you saved for them)
    adjust   when a coach changes his plan during a game you coach live: never, at the half, or at
             every media timeout too
power        points per game a team plays above its roster. Applied to every shot in both engines.
recruiting   -100 to 100 and up: extra pull with recruits, and more or fewer hours spent on them

Power and recruiting are a number for every computer team plus optional extras for a conference or
a single team, all added up. The user's team is always 0, so what counts is the difference. A new
level suggests both numbers (LEVELS), but they can be set to anything.
"""
from basketball_sim.engine.schemes import team_scheme
from basketball_sim.simulation.coaching import scouting

LEVELS = {
    "Easy": {"plan": None, "adjust": (), "power": 0.0, "recruiting": 0,
             "text": "Other coaches play their usual game, whoever they face."},
    "Medium": {"plan": "stars", "adjust": (), "power": 0.0, "recruiting": 0,
               "text": "They plan a little: something for your best players, nothing for your system."},
    "Hard": {"plan": "full", "adjust": ("half",), "power": 2.0, "recruiting": 25,
             "text": "A full gameplan for every opponent, and changes at halftime. Better teams and recruiters."},
    "Extremely hard": {"plan": "deep", "adjust": ("half", "media"), "power": 5.0, "recruiting": 60,
                       "text": "They know your gameplan, pick the defense that hurts it, and adjust at every media "
                               "timeout. Much better teams and recruiters."},
}
MAX_POWER, MAX_RECRUITING = 15.0, 100   # of each slider
RECRUITING_POINTS = 1.5   # added to a program's score with every recruit at 100 (recruiting.school_score)


class Opponents:
    def __init__(self, user_team, level="Easy", power=None, recruiting=None):
        self.user_team = user_team
        self.team_conf = {}     # {team: conference} this season
        self.level = "Easy"
        self.base = {"power": 0.0, "recruiting": 0}
        self.extra = {}         # {team or conference id: {"power", "recruiting"}}
        self.set(level, power, recruiting)

    @staticmethod
    def _check(power, recruiting):
        if abs(power) > MAX_POWER:
            raise ValueError(f"Team power must be between {-MAX_POWER:.0f} and {MAX_POWER:.0f}.")
        if abs(recruiting) > MAX_RECRUITING:
            raise ValueError(f"Recruiting must be between {-MAX_RECRUITING} and {MAX_RECRUITING}.")

    def set(self, level=None, power=None, recruiting=None):
        """A new level brings its own power and recruiting, unless they are given."""
        if level is not None and level not in LEVELS:
            raise ValueError(f"The level must be one of {', '.join(LEVELS)}.")
        start = self.base if level in (None, self.level) else LEVELS[level]
        base = {"power": float(start["power"] if power is None else power),
                "recruiting": int(start["recruiting"] if recruiting is None else recruiting)}
        self._check(**base)
        self.level, self.base = level or self.level, base

    def set_extra(self, who, power=0.0, recruiting=0):
        """who: a team or conference id. Both 0 removes it."""
        self._check(power, recruiting)
        if who == self.user_team:
            raise ValueError("This is for the other teams, not yours.")
        if who not in self.team_conf and who not in set(self.team_conf.values()):
            raise ValueError("Pick a team or a conference.")
        self.extra.pop(who, None)
        if power or recruiting:
            self.extra[who] = {"power": float(power), "recruiting": int(recruiting)}

    def _value(self, team, key):
        if team == self.user_team:
            return 0.0
        return self.base[key] + sum(self.extra.get(who, {}).get(key, 0) for who in (team, self.team_conf.get(team)))

    def power(self, team):
        return self._value(team, "power")

    def recruiting(self, team):
        return self._value(team, "recruiting")

    def recruiting_values(self, teams):
        """{team: value} for the teams that aren't at 0."""
        return {t: v for t, v in ((t, self.recruiting(t)) for t in teams) if v}

    # -----------------------
    # Gameplans
    # -----------------------
    @property
    def adjust(self):
        return LEVELS[self.level]["adjust"]

    def plan(self, mine, theirs, their_plan=None):
        """A computer team's gameplan (scouting.py), or None. their_plan: what the other team has
        saved for this game, which only the best coaches find out."""
        depth = LEVELS[self.level]["plan"]
        if not depth:
            return None
        known = {**team_scheme(theirs), **((their_plan or {}).get("scheme") or {})} if depth == "deep" else None
        return scouting.suggest(mine, theirs, depth, known)[0]


def recruiting_points(value):
    return RECRUITING_POINTS * value / 100


def recruiting_effort(value):
    """Multiplies the hours a program spends on recruits."""
    return max(0.0, 1 + value / 100)
