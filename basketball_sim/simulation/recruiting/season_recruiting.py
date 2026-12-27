"""Coach mode: high school recruiting during the season.

Next year's class is generated before the first game. Each week every program works its
recruits, and each recruit commits in their own week (some wait for the offseason).

User      splits weekly_hours between up to max_targets recruits. Being on the target
          list is a scholarship offer. The plan repeats every week until it is changed.
Rivals    each recruit has about rivals_per_recruit AI programs in pursuit, picked from
          the ones that rate the recruit good enough to take (see _reach). They recruit
          every week too, some harder than others.
Choosing  recruiting.school_score (prestige, distance, playing time, ...) + the work put
          in (diminishing returns) + how the team's season is going + luck.
Scouting  a recruit's true ratings are hidden. Estimates get tighter with hours spent.

A program can only take as many commitments as it has players running out of
eligibility. Scholarships opened by early entry and the transfer portal are filled in
the offseason, together with the recruits who are still available.

Later classes (optional): years_out=1 or 2 is the class that arrives one or two years after
next year's. They work the same way with these differences:
    spots      scholarships of the players whose eligibility ends just before that class arrives
    effort     your weekly hours are shared by all classes; rivals mostly work the next class
    decisions  few commit this early (verbals), and those may still back out
    scouting   estimates are rougher, and players keep growing or stall: every offseason the
               class gets new ratings and a new ranking. Part of the hours spent carry over.

Tuning: sim_settings.json -> recruiting.in_season (and in_season.future).
"""
import math

from basketball_sim.entities.player import PlayerGenerator
from basketball_sim.simulation.coaching.difficulty import recruiting_effort, recruiting_points
from basketball_sim.simulation.helpers import mean_rating
from basketball_sim.simulation.league.tiers import team_tiers, tier_value
from basketball_sim.simulation.recruiting import recruiting


def gumbel(rng):
    """Noise that turns an argmax into a softmax draw."""
    return -math.log(-math.log(rng.random() or 1e-12))


def full_name(p):
    return f"{p['first_name']} {p['last_name']}"


class SeasonRecruiting:
    boost = None  # {team id: how hard the difficulty settings make it recruit}, see difficulty.py

    def __init__(self, season, prestige, settings, user_team, next_year, total_weeks, rng,
                 years_out=0, week=0, carry=None, news=None, boost=None):
        """next_year: the year the class arrives. years_out: 0 for next year's class.
        carry: the same class's SeasonRecruiting from last season. news: list shared by all classes."""
        self.cfg = settings["recruiting"]
        self.ic = self.cfg["in_season"]
        self.fc = self.ic.get("future") or {}
        self.years_out = years_out
        self.class_year = int(next_year)
        self.user_team = user_team
        self.rng = rng
        self.boost = boost or {}
        self.week = week
        self.total_weeks = max(total_weeks, self.ic["first_decision_week"])
        self.siblings = []      # the other classes being recruited this season, nearest first
        self.nil = None         # NilMarket when NIL is on (next year's class only)
        self.nil_auto = True    # the staff decides the offers
        self.nil_budget = 0.0   # what the staff may spend on this class
        self.nil_offers = {}    # recruit id -> offer still on the table
        self.nil_deals = {}     # recruit id -> what he signed for
        self.auto = False
        self.plan = {}          # recruit id -> user hours per week
        self.invested = {}      # recruit id -> user hours so far
        self.commits = {}       # recruit id -> team id
        self.commit_week = {}
        self.news = [] if news is None else news  # oldest first

        self.schools = self._schools(season, prestige, settings)
        self.pool = self._carry_pool(carry, season, next_year) if carry else self._pool(season, next_year)
        self.by_id = {r["id"]: r for r in self.pool}
        self.typical_value = self._typical_values()
        self.reach = self._reach()
        self.user_base = {r["id"]: recruiting.school_score(r, self.schools[user_team], self.cfg)
                          for r in self.pool}
        self.rivals = {r["id"]: self._find_rivals(r) for r in self.pool}
        self.decision_week = {r["id"]: self._pick_decision_week(r) for r in self.pool}
        s = self.scouting_error = self.ic["scouting_error"] * (1 + years_out * self.fc.get("extra_scouting_error", 0))
        self.scouting_bias = {r["id"]: tuple(max(-2 * s, min(2 * s, rng.gauss(0, s))) for _ in range(2))
                              for r in self.pool}
        if carry:
            self._carry_over(carry)

    def __setstate__(self, state):
        """Saves from before later classes and NIL."""
        self.__dict__.update({"fc": {}, "years_out": 0, "class_year": None, "siblings": [], "nil": None,
                              "nil_auto": True, "nil_budget": 0.0, "nil_offers": {}, "nil_deals": {}})
        self.__dict__.update(state)
        self.__dict__.setdefault("scouting_error", self.ic["scouting_error"])

    # -----------------------
    # Setup
    # -----------------------
    def _schools(self, season, prestige, settings):
        size = settings["roster_generation"]["roster_size"]
        tiers = team_tiers(season.membership, settings)
        out = {}
        for t, roster in season.rosters.items():
            coach = roster.setdefault("coach", {}).setdefault("tendencies", {})
            coach.setdefault("recruiting", round(min(1.0, max(0.0, self.rng.gauss(0.5, 0.15))), 2))
            staying = [p for p in roster["players"] if p.get("eligibility_remaining", 1) > 1 + self.years_out]
            needs = recruiting.team_needs(staying, size, self.cfg["position_targets"])
            if self.years_out:  # classes in between take the other scholarships
                needs["open"] = sum(1 for p in roster["players"]
                                    if p.get("eligibility_remaining", 1) == 1 + self.years_out)
                needs["ninth_man"] = recruiting.team_needs(
                    roster["players"], size, self.cfg["position_targets"])["ninth_man"]
            out[t] = {
                "prestige": prestige.get(t, 50),
                "state": season.teams_meta[t]["location"]["state"],
                "coach_recruiting": coach["recruiting"],
                "tier_bonus": tier_value(settings, "recruiting_bonus", tiers.get(t)),
                "needs": needs,
                "spots": needs["open"],
            }
        return out

    def _pool_size(self):
        openings = sum(s["spots"] for s in self.schools.values())
        openings += self.ic["attrition_per_team"] * len(self.schools)
        return int(openings * (1 + self.cfg["pool_surplus"]))

    def _pool(self, season, next_year, size=None):
        home_states = [m["location"]["state"] for m in season.teams_meta.values()]
        return recruiting.generate_pool(size or self._pool_size(), next_year, PlayerGenerator(seed=self.rng.random()),
                                        {**self.cfg, "ranking_noise": self.ic["ranking_noise"]}, home_states)

    def _carry_pool(self, carry, season, next_year):
        """Last season's class a year later: some players grew more than others, and the
        rankings are redone. The overall level and spread of the class stay the same."""
        pool, std = carry.pool, self.fc["growth_std"]
        ovrs = [mean_rating(r["ratings"]) for r in pool]
        mean = sum(ovrs) / len(ovrs)
        var = sum((o - mean) ** 2 for o in ovrs) / len(ovrs)
        shrink = math.sqrt(max(0.0, 1 - std ** 2 / var)) if var else 1.0
        for r, ovr in zip(pool, ovrs):
            shift = (shrink - 1) * (ovr - mean) + self.rng.gauss(0, std)
            r["ratings"] = {k: round(max(1.0, min(99.0, v + shift)), 1) for k, v in r["ratings"].items()}
            r["potential"] = round(min(99.0, max(mean_rating(r["ratings"]), r["potential"] + shift)), 1)
        size = self._pool_size()
        if size > len(pool):  # late bloomers nobody had heard of
            extra = self._pool(season, next_year, size - len(pool))
            taken = len(pool)
            for i, r in enumerate(extra, start=1):
                r["id"] = f"r{next_year}_{taken + i:04d}"
            pool = pool + extra
        noise = self.ic["ranking_noise"]
        pool = sorted(pool, key=lambda r: -(recruiting.prospect_value(r) + self.rng.gauss(0, noise)))
        pool = pool[:size] + [r for r in pool[size:] if r["id"] in carry.commits or r["id"] in carry.invested]
        for rank, r in enumerate(pool, start=1):
            r["recruiting"].update(rank=rank, stars=recruiting.stars_for_rank(rank, self.cfg["star_cutoffs"]))
        return pool

    def _carry_over(self, carry):
        """Relationships, scouting and verbal commitments from last season."""
        keep = self.fc["hours_carried"]
        for r in self.pool:
            pid = r["id"]
            if pid not in carry.by_id:
                continue
            self.scouting_bias[pid] = carry.scouting_bias[pid]
            if carry.invested.get(pid):
                self.invested[pid] = round(keep * carry.invested[pid], 1)
            for t, v in self.rivals[pid].items():
                if t in carry.rivals[pid]:
                    v["invested"] += keep * carry.rivals[pid][t]["invested"]
        for r in self.pool:  # best first
            pid = r["id"]
            team = carry.commits.get(pid)
            if team is None:
                continue
            backs_out = self.rng.random() < self.fc["decommit_rate"]
            if team not in self.schools or self.schools[team]["needs"]["open"] <= 0 or backs_out:
                if team == self.user_team or r["recruiting"]["rank"] <= 25:
                    self._report(r, team, "decommit")
                continue
            self._commit(r, team)

    def _boost_points(self, team):
        return recruiting_points((self.boost or {}).get(team, 0))

    def _reach(self):
        """Lowest-ranked recruit each AI program wants. Programs are lined up by pull, and
        each looks a bit past the point where the programs ahead of it have filled up."""
        w = self.cfg["interest_weights"]["prestige"]
        pull = {t: w * s["prestige"] / 100 + s["tier_bonus"] + self._boost_points(t) for t, s in self.schools.items()}
        reach, taken = {}, 0
        for t in sorted(pull, key=lambda t: -pull[t]):
            taken += self.schools[t]["spots"]
            reach[t] = self.ic["reach_base"] + taken * self.ic["reach_factor"]
            if t == self.user_team:  # talent level a program like the user's usually signs
                self.level = self.typical_value[self.pool[min(taken, len(self.pool)) - 1]["id"]]
        return reach

    def _typical_values(self):
        """Average prospect value of the 50 or so recruits ranked around each one."""
        values = [recruiting.prospect_value(r) for r in self.pool]
        out = {}
        for i, r in enumerate(self.pool):
            window = values[max(0, i - 25):i + 26]
            out[r["id"]] = sum(window) / len(window)
        return out

    def _pick_decision_week(self, r):
        """Top recruits tend to commit first, while the biggest programs still have room.
        None: waits for the offseason (or, for later classes, at least until next season)."""
        if self.years_out:
            if self.rng.random() >= self.fc["early_commit_rate"].get(str(self.years_out), 0.0):
                return None
            week = self.rng.randint(self.ic["first_decision_week"], self.total_weeks)
            return week if week > self.week else None
        if self.rng.random() < self.ic["undecided_rate"]:
            return None
        first, last = self.ic["first_decision_week"], self.total_weeks
        middle = first + (last - first) * (r["recruiting"]["rank"] / len(self.pool)) ** 0.6
        return max(first, min(last, round(self.rng.gauss(middle, self.ic["decision_week_spread"]))))

    def _find_rivals(self, r):
        """{team id: {"base", "hours" (per week), "invested"}} for the AI programs after him."""
        rank = r["recruiting"]["rank"]
        scored = [(recruiting.school_score(r, s, self.cfg) + self.rng.gauss(0, 0.3) + self._boost_points(t), t)
                  for t, s in self.schools.items()
                  if t != self.user_team and s["needs"]["open"] > 0 and rank <= self.reach[t]]
        scored.sort(reverse=True)
        out = {}
        for base, t in scored[:self.ic["rivals_per_recruit"]]:
            hours = self.ic["ai_weekly_hours"] * self.rng.uniform(0.3, 1.7)
            hours *= 0.5 + self.schools[t]["coach_recruiting"]
            if self.years_out:
                hours *= self.fc["ai_hours_factor"]
            out[t] = {"base": base - self._boost_points(t), "hours": hours,
                      "invested": hours * self.week * recruiting_effort((self.boost or {}).get(t, 0))}
        return out

    # -----------------------
    # Scores
    # -----------------------
    def effort_bonus(self, hours):
        return self.ic["effort_max_bonus"] * (1 - math.exp(-hours / self.ic["effort_scale_hours"]))

    def user_score(self, pid, extra_hours=0.0):
        score = self.user_base[pid] + self.effort_bonus(self.invested.get(pid, 0.0) + extra_hours)
        if self.nil and self.nil_offers.get(pid):
            score += self.nil.points(self.nil_offers[pid], self.nil.market(self.by_id[pid]))
        return score

    def rival_scores(self, pid):
        """{team id: score} for rivals that still have a scholarship."""
        r = self.by_id[pid]
        return {t: v["base"] + self._boost_points(t) + self.effort_bonus(v["invested"]) + (self.nil.rival_points(t, r) if self.nil else 0.0)
                for t, v in self.rivals[pid].items() if self.schools[t]["needs"]["open"] > 0}

    def interest(self, pid):
        """(label, rank) of the user's program among the schools after this recruit."""
        mine = self.user_score(pid)
        rank = 1 + sum(1 for s in self.rival_scores(pid).values() if s > mine)
        return recruiting.interest_label(rank, self.cfg), rank

    def win_probability(self, pid, extra_hours=0.0):
        """Chance he picks the user's program, given everyone's work so far."""
        temp = self.cfg["decision_randomness"]
        mine = self.user_score(pid, extra_hours)
        return 1 / (1 + sum(math.exp((s - mine) / temp) for s in self.rival_scores(pid).values()))

    def bonuses(self):
        """{recruit id: {team id: points}} carried into the offseason for uncommitted recruits."""
        out = {}
        for r in self.pool:
            pid = r["id"]
            if pid in self.commits:
                continue
            out[pid] = {t: self.effort_bonus(v["invested"]) for t, v in self.rivals[pid].items()}
            if self.invested.get(pid):
                out[pid][self.user_team] = self.effort_bonus(self.invested[pid])
        return out

    # -----------------------
    # Scouting
    # -----------------------
    def scouting_report(self, pid):
        """(overall estimate, potential estimate, margin of error). Exact once fully scouted."""
        r = self.by_id[pid]
        fog = max(0.0, 1 - self.invested.get(pid, 0.0) / self.ic["scouting_hours"])
        ovr = mean_rating(r["ratings"])
        bias_ovr, bias_pot = self.scouting_bias[pid]
        ovr_est = ovr + bias_ovr * fog
        pot_est = max(ovr_est, (r.get("potential") or ovr) + bias_pot * fog)
        return round(ovr_est, 1), round(min(99.0, pot_est), 1), round(2 * self.scouting_error * fog, 1)

    def estimated_value(self, pid):
        """recruiting.prospect_value as the user's staff sees it: before much scouting they
        mostly go by the ranking, so one lucky first look doesn't fool them."""
        ovr, pot, error = self.scouting_report(pid)
        doubt = 0.8 * error / (2 * self.scouting_error) if error else 0.0
        return (1 - doubt) * (0.6 * ovr + 0.4 * pot) + doubt * self.typical_value[pid]

    # -----------------------
    # The user's plan
    # -----------------------
    @property
    def spots(self):
        """Commitments the user can still take this season."""
        return self.schools[self.user_team]["needs"]["open"]

    @property
    def total_spots(self):
        return self.schools[self.user_team]["spots"]

    @property
    def hours_elsewhere(self):
        """Weekly hours planned for the other classes."""
        return sum(sum(s.plan.values()) for s in self.siblings)

    @property
    def max_targets(self):
        return self.fc["max_targets"] if self.years_out else self.ic["max_targets"]

    @property
    def tracked(self):
        """The recruits on the board: everyone, or the best known of a later class."""
        return self.pool[:self.fc["tracked"]] if self.years_out else self.pool

    def user_commits(self):
        return [self.by_id[pid] for pid, t in self.commits.items() if t == self.user_team]

    def set_plan(self, plan):
        plan = {pid: float(h) for pid, h in plan.items() if h and float(h) > 0}
        unknown = set(plan) - set(self.by_id)
        if unknown:
            raise ValueError(f"Not in this recruiting class: {sorted(unknown)[:5]}")
        gone = [full_name(self.by_id[pid]) for pid in plan if pid in self.commits]
        if gone:
            raise ValueError(f"Already committed: {', '.join(gone[:5])}")
        if len(plan) > self.max_targets:
            raise ValueError(f"At most {self.max_targets} targets at a time (you have {len(plan)}).")
        if any(h > self.ic["max_hours_per_recruit"] for h in plan.values()):
            raise ValueError(f"At most {self.ic['max_hours_per_recruit']} hours a week on one recruit.")
        left = self.ic["weekly_hours"] - self.hours_elsewhere
        if sum(plan.values()) > left + 1e-6:
            raise ValueError(f"That plan needs {sum(plan.values()):.0f} hours a week. You have {left:.0f}"
                             + (f" ({self.hours_elsewhere:.0f} go to other classes)." if self.hours_elsewhere else "."))
        self.plan = plan
        self.nil_offers = {pid: a for pid, a in self.nil_offers.items() if pid in plan}
        self.staff_nil()

    def release(self, pid):
        """Drop a verbal commitment to the user's program (later classes only)."""
        if not self.years_out or self.commits.get(pid) != self.user_team:
            raise ValueError("Only verbal commitments from later classes can be dropped.")
        del self.commits[pid], self.commit_week[pid]
        group = recruiting.position_group(self.by_id[pid]["position"])
        need = self.schools[self.user_team]["needs"]
        need["open"] += 1
        need["groups"][group] -= 1
        need["short"][group] = need["groups"][group] < self.cfg["position_targets"][group]

    def staff_nil(self):
        """The staff's NIL offers for the recruits on the plan."""
        if self.nil and self.nil_auto:
            targets = [self.by_id[pid] for pid in self.plan]
            self.nil_offers = self.nil.spread(targets, self.nil_budget - sum(self.nil_deals.values()), self.spots)

    def auto_plan(self):
        """What the assistants would do: go hard after the best few recruits who are close to
        a decision and might really come. They start out picky and settle as the season
        goes on. They know no more than the user sees."""
        # When the staff runs everything, the nearest class comes first and later ones get the rest
        elsewhere = (sum(sum(s.plan.values()) for s in self.siblings if s.years_out < self.years_out)
                     if self.auto else self.hours_elsewhere)
        left = self.ic["weekly_hours"] - elsewhere
        if not self.spots or left < 1:
            return {}
        n = min(self.ic["max_targets"], self.ic["auto_targets"])
        hours = min(self.ic["max_hours_per_recruit"], self.ic["weekly_hours"] // n)
        walk_on, short = self.cfg["walk_on_talent"], self.schools[self.user_team]["needs"]["short"]
        patience = 0.8 * (1 - self.week / self.total_weeks)
        floor = walk_on + patience * max(0.0, self.level - walk_on)
        scored = []
        for r in self.tracked:
            pid = r["id"]
            if pid in self.commits or (not self.years_out and self.stage(pid) == "Wide open"):
                continue
            gain = max(0.0, self.estimated_value(pid) - floor)
            if short[recruiting.position_group(r["position"])]:
                gain *= 1.1
            if pid in self.plan:  # finish what they started
                gain *= 1.3
            scored.append((self.win_probability(pid, 4 * hours) * gain, pid))
        scored.sort(reverse=True)
        n = min(n, max(1, int(left // hours)))
        return {pid: min(hours, left) for score, pid in scored[:n] if score > 0}

    # -----------------------
    # Time
    # -----------------------
    def advance_to(self, week, win_pct=None):
        """Run every week up to `week`. win_pct: {team id: this season's winning percentage}."""
        while self.week < min(week, self.total_weeks):
            self._run_week(win_pct or {})

    def _run_week(self, win_pct):
        if self.auto:
            self.plan = self.auto_plan()
        self.staff_nil()
        self.week += 1
        for pid, rivals in self.rivals.items():
            if pid not in self.commits:
                for t, v in rivals.items():
                    v["invested"] += v["hours"] * recruiting_effort((self.boost or {}).get(t, 0))
        for pid, hours in self.plan.items():
            self.invested[pid] = self.invested.get(pid, 0.0) + hours
        for r in self.pool:  # best first
            if self.decision_week[r["id"]] == self.week or self._ready_early(r["id"]):
                self._decide(r, win_pct)

    def _ready_early(self, pid):
        """Later classes: a recruit you have worked hard may give a verbal before he planned to."""
        return (self.years_out and pid in self.plan and pid not in self.commits and self.spots > 0
                and self.invested.get(pid, 0.0) >= self.fc["push_hours"]
                and self.rng.random() < self.fc["push_weekly_chance"])

    def _decide(self, r, win_pct):
        pid = r["id"]
        if len(self.rival_scores(pid)) < 3:  # most of his suitors are full: others step in
            old = self.rivals[pid]
            self.rivals[pid] = {**self._find_rivals(r), **{t: v for t, v in old.items()
                                                          if self.schools[t]["needs"]["open"] > 0}}
        scores = self.rival_scores(pid)
        targeted = pid in self.plan
        if targeted and self.spots:
            scores[self.user_team] = self.user_score(pid)
        if not scores:
            self.decision_week[pid] = None
            return
        temp, momentum = self.cfg["decision_randomness"], self.ic["momentum_weight"]
        team = max(scores, key=lambda t: scores[t] + momentum * (2 * win_pct.get(t, 0.5) - 1)
                   + temp * gumbel(self.rng))

        self._commit(r, team)
        kind = "signed" if team == self.user_team else "lost" if targeted else "other"
        if kind != "other" or r["recruiting"]["rank"] <= (10 if self.years_out else 25):
            self._report(r, team, kind)

    def _commit(self, r, team):
        pid = r["id"]
        self.commits[pid] = team
        self.commit_week[pid] = self.week
        self.plan.pop(pid, None)
        offer = self.nil_offers.pop(pid, None)
        if offer and team == self.user_team:
            self.nil_deals[pid] = offer
        need, group = self.schools[team]["needs"], recruiting.position_group(r["position"])
        need["open"] -= 1
        need["groups"][group] += 1
        need["short"][group] = need["groups"][group] < self.cfg["position_targets"][group]

    def _report(self, r, team, kind):
        """kind: signed (with the user), lost (a target went elsewhere), other or decommit."""
        self.news.append({"week": self.week, "kind": kind, "id": r["id"], "name": full_name(r), "team": team,
                          "position": r["position"], "stars": r["recruiting"]["stars"],
                          "rank": r["recruiting"]["rank"], "class": self.class_year})

    # -----------------------
    # Views
    # -----------------------
    def stage(self, pid):
        if pid in self.commits:
            return "Committed"
        week = self.decision_week[pid]
        if week is None or not 0 <= week - self.week <= 8:
            return "Wide open"
        return "Deciding soon" if week - self.week <= 2 else "Narrowing"

    def class_rankings(self):
        return recruiting.class_rankings(self.pool, self.commits, {}, self.cfg)
