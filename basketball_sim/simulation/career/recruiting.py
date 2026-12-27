"""Recruiting during the season."""
from basketball_sim.simulation.recruiting.season_recruiting import full_name


class RecruitingMixin:
    """Part of Career."""

    # -----------------------
    # Recruiting during the season
    # -----------------------
    def set_auto_recruiting(self, on):
        """Let the assistants handle recruiting, in season and in the offseason."""
        self.auto_recruiting = bool(on)
        self._link_classes()
        self._staff_nil()
        if self.auto_recruiting:
            if self.phase == "recruiting":
                self._staff_offers()
            elif self.recruits:
                for rec in self.classes:
                    rec.plan = {}
                for rec in self.classes:
                    rec.plan = rec.auto_plan()
                    rec.staff_nil()
        elif self.phase == "recruiting" and self.nil and self.nil_mode == "auto":
            self._staff_spring_nil()
        self.save()

    def _require_season_recruiting(self):
        self._require("regular_season", "postseason")
        if not self.recruits:
            raise RuntimeError("In-season recruiting starts next season for this career.")

    def recruiting_class(self, years_out=0):
        """0: next year's class. 1 and 2: the classes after that, if they are turned on."""
        if years_out and years_out not in (self.future or {}):
            raise ValueError(f"You aren't recruiting the class {years_out + 1} years out.")
        return self.future[years_out] if years_out else self.recruits

    def set_recruiting_plan(self, plan, years_out=0, nil=None):
        """plan: {recruit id: hours per week}. Everyone on it has a scholarship offer.
        nil: {recruit id: NIL offer} with manual NIL (next year's class only); None keeps the
        current offers."""
        self._require_season_recruiting()
        if self.auto_recruiting:
            raise ValueError("Turn off automatic recruiting to set your own plan.")
        rec = self.recruiting_class(years_out)
        offers = None
        if nil is not None and not years_out and self.manual_nil_offers:
            offers = self._clean_amounts(nil)
            offers = {pid: a for pid, a in offers.items() if plan.get(pid)}
            self._check_nil_budget(self.retention, rec.nil_deals, offers, rec.spots)
        rec.set_plan(plan)
        if offers is not None:
            rec.nil_offers = offers
        self.save()

    def suggest_recruiting_plan(self, years_out=0):
        """Fill in the plan once with what the assistants would do."""
        self._require_season_recruiting()
        rec = self.recruiting_class(years_out)
        rec.plan = rec.auto_plan()
        rec.nil_offers = {pid: a for pid, a in rec.nil_offers.items() if pid in rec.plan}
        rec.staff_nil()
        self.save()

    def drop_verbal(self, pid, years_out):
        """Take back the scholarship from a later class's verbal commitment."""
        self._require_season_recruiting()
        self.recruiting_class(years_out).release(pid)
        self.save()

    def season_recruit_rows(self, limit=None, stars=None, positions=None, interest=None, targets_only=False,
                            years_out=0):
        """Uncommitted recruits for the in-season board, best ranked first."""
        self._require_season_recruiting()
        rec = self.recruiting_class(years_out)
        rows = []
        for r in rec.tracked:
            pid, info = r["id"], r["recruiting"]
            if pid in rec.commits or (targets_only and pid not in rec.plan):
                continue
            if (stars and info["stars"] not in stars) or (positions and r["position"] not in positions):
                continue
            label, _ = rec.interest(pid)
            if interest and label not in interest:
                continue
            ovr, pot, error = rec.scouting_report(pid)
            rivals = rec.rival_scores(pid)
            rows.append({
                "id": pid, "hours": rec.plan.get(pid, 0.0), "name": full_name(r), "position": r["position"],
                "stars": info["stars"], "rank": info["rank"], "hometown": info["hometown"],
                "height_in": r["measurables"]["height_in"], "ovr": ovr, "potential": pot, "error": error,
                "interest": label, "stage": rec.stage(pid), "invested": rec.invested.get(pid, 0.0),
                "rivals": ", ".join(self.team_name(t) for t in sorted(rivals, key=lambda t: -rivals[t])[:3]),
                **({"nil_offer": rec.nil_offers.get(pid, 0.0), "nil_market": rec.nil.market(r)} if rec.nil else {}),
            })
            if limit and len(rows) >= limit:
                break
        return rows

    def recruiting_news(self, n=None, mine_only=False):
        """Commitments, newest first."""
        if not self.recruits:
            return []
        rows = [x for x in self.recruits.news[::-1] if not mine_only or x["kind"] != "other"]
        return [{**x, "team": self.team_name(x["team"])} for x in rows[:n]]
