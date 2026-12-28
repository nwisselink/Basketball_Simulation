"""Running the team: rotation, strategy, playbook and gameplans."""
from basketball_sim.engine.boxscore import display_name
from basketball_sim.engine.schemes import check_scheme, team_scheme
from basketball_sim.simulation.coaching import scouting
from basketball_sim.simulation.league import cbb_rosters


class TeamMixin:
    """Part of Career."""

    # -----------------------
    # Team control
    # -----------------------
    def _save_roster(self):
        roster = self.season.rosters[self.team_id]
        cbb_rosters.save_rosters({self.team_id: roster}, self.season.season_dir / "rosters", self.season.membership)

    def set_rotation(self, minutes=None, starters=None):
        """minutes: {player id: minutes} (scaled to 200); starters: up to 5 player ids.
        None/empty resets to the automatic rotation."""
        self._no_live_game()
        ids = {p["id"] for p in self.season.rosters[self.team_id]["players"]}
        minutes = {k: float(v) for k, v in (minutes or {}).items() if v and float(v) > 0}
        unknown = (set(minutes) | set(starters or [])) - ids
        if unknown:
            raise ValueError(f"Not on the roster: {sorted(unknown)}")
        if minutes and len(minutes) < 5:
            raise ValueError("Give minutes to at least 5 players.")
        if starters and len(starters) > 5:
            raise ValueError("Pick at most 5 starters.")
        roster = self.season.rosters[self.team_id]
        if minutes or starters:
            roster["rotation"] = {"minutes": minutes, "starters": list(starters or [])}
        else:
            roster.pop("rotation", None)
        self.team.set_rotation(minutes, starters)
        self._save_roster()
        self.save()

    def set_strategy(self, pace=None, three_point_emphasis=None):
        tendencies = self.season.rosters[self.team_id].setdefault("coach", {}).setdefault("tendencies", {})
        for key, value in (("pace", pace), ("three_point_emphasis", three_point_emphasis)):
            if value is not None:
                if not 0 <= value <= 1:
                    raise ValueError(f"{key} must be between 0 and 1")
                tendencies[key] = round(float(value), 2)
        self.team.coach = tendencies
        self._save_roster()
        self.save()

    def scheme(self, team=None):
        """What a team runs under the engines with plays (engine/schemes.py)."""
        return team_scheme(self.season.teams[team or self.team_id])

    def set_scheme(self, **parts):
        """play, defense, switching, coverage. No arguments: back to what suits the roster."""
        self._no_live_game()
        check_scheme(parts)
        tendencies = self.season.rosters[self.team_id].setdefault("coach", {}).setdefault("tendencies", {})
        if parts:
            tendencies["scheme"] = {**(tendencies.get("scheme") or {}), **parts}
        else:
            tendencies.pop("scheme", None)
        self.team.coach = tendencies
        self._save_roster()
        self.save()

    # -----------------------
    # Gameplans for one opponent (engines with plays), see scouting.py
    # -----------------------
    def gameplan(self, opponent):
        return self.season.gameplan(self.team_id, opponent)

    def set_gameplan(self, opponent, plan=None):
        """Used in every game against this opponent this season. None or empty: no plan."""
        self._no_live_game()
        if opponent == self.team_id or opponent not in self.season.teams:
            raise ValueError("Pick another Division I team.")
        plans = dict((self.season.gameplans or {}).get(self.team_id, {}))
        if plan and any(plan.values()):
            scouting.check_plan(plan, {p.id for p in self.season.teams[opponent].roster}, {p.id for p in self.team.roster})
            plans[opponent] = plan
        else:
            plans.pop(opponent, None)
        self.season.gameplans = {**(self.season.gameplans or {}), self.team_id: plans}
        self.save()

    def suggest_gameplan(self, opponent):
        """(plan, reasons) from the assistants. Doesn't save it."""
        return scouting.suggest(self.team, self.season.teams[opponent], "deep")

    def test_gameplans(self, opponent, plans, games=120, progress=None):
        """Play the matchup many times with each plan, without touching the season. plans: {name: plan
        or None}. The other coach prepares the way he would for the real game. See scouting.test_plans."""
        theirs = self.season.teams[opponent]
        ids = {p.id for p in theirs.roster}, {p.id for p in self.team.roster}
        for plan in plans.values():
            scouting.check_plan(plan or {}, *ids)
        answers = {name: self.opponents.plan(theirs, self.team, plan) for name, plan in plans.items()}
        engine = self.season.game_class(self.team_id, opponent)
        kw = {"game_class": engine} if engine.model != "simple" else {}
        return scouting.test_plans(self.team, theirs, plans, answers, self.rules, self.settings["engine"], games,
                                   -self.opponents.power(opponent), progress, **kw)

    def upcoming_opponents(self):
        """[(team id, date)], next game first, one entry each."""
        out = {}
        for r in self.schedule_rows():
            if not r["result"] and r["opponent_id"]:
                out[r["opponent_id"]] = min(r["date"], out.get(r["opponent_id"], r["date"]))
        return sorted(out.items(), key=lambda x: x[1])

    def scouting_report(self, opponent):
        """Their players, most minutes first, with what they've done and a scout's words."""
        squad = self.season.teams[opponent]
        group, totals, rows = scouting.rotation(squad), self.season.player_totals, []
        for p in sorted(squad.roster, key=lambda p: (-p.minutes, -p.ovr)):
            t = totals.get(p.id, {})
            gp = t.get("GP", 0)
            rows.append({
                "id": p.id, "name": display_name(p), "position": p.position, "height": p.measurables["height"],
                "weight_lb": p.measurables["weight"],
                "minutes": p.minutes, "ovr": p.ovr, "scouting": ", ".join(scouting.tags(p, group)),
                "PPG": t.get("PTS", 0) / gp if gp else 0.0, "APG": t.get("AST", 0) / gp if gp else 0.0,
                "3PA": t.get("3PA", 0) / gp if gp else 0.0,
                "3P%": 100 * t.get("3PM", 0) / t["3PA"] if t.get("3PA") else None,
                **{k: p.ratings[k] for k in ("shooting", "finishing", "ball_handling", "perimeter_defense", "interior_defense")}})
        return rows
