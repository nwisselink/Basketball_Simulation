"""The offseason: departures, the board, offers and signing day."""
import math

from basketball_sim.entities import data_loader as dl
from basketball_sim.simulation.career.views import RATING_KEYS
from basketball_sim.simulation.helpers import mean_rating
from basketball_sim.simulation.league import cbb_rosters
from basketball_sim.simulation.league.league import ensure_season_config, next_season_id
from basketball_sim.simulation.recruiting import offseason, recruiting


class OffseasonMixin:
    """Part of Career."""

    # -----------------------
    # Offseason / recruiting
    # -----------------------
    def begin_offseason(self):
        self._require("season_complete")
        nxt = next_season_id(self.season.season)
        ensure_season_config(nxt, self.season.season, root=self.root)
        membership = dl.load_cbb_season_conferences(nxt, self.root)
        if self.team_id not in {t for m in membership.values() for t in m}:
            raise ValueError(f"{self.team_id} is not in {nxt}/conferences.json")
        self.offseason_state = offseason.begin_offseason(
            self.season, nxt, membership, self.prestige, self.settings, self.rng,
            pool=self.recruits.pool if self.recruits else None,
            early_commits=self.recruits.commits if self.recruits else None,
            stay=self._leave_multipliers())
        if self.nil:  # deals only cost money if the player stayed
            here = {p["id"] for p in self.offseason_state["rosters_next"][self.team_id]["players"]}
            self.retention = {pid: a for pid, a in self.retention.items() if pid in here}
        self.nil_offers = {}
        self.offers = set()
        self._interest_cache = {}
        self._effort = self.recruits.bonuses() if self.recruits else {}
        self.phase = "recruiting"
        if self.auto_recruiting:
            self._staff_offers()
        self.save()

    @property
    def open_spots(self):
        self._require("recruiting")
        return self.offseason_state["schools"][self.team_id]["needs"]["open"]

    @property
    def max_offers(self):
        return self.open_spots + self.settings["recruiting"].get("extra_offers", 4)

    def departures(self):
        """Players leaving the user's team this offseason."""
        self._require("recruiting")
        st = self.offseason_state
        out = [dict(g, reason="graduated") for g in st["graduated"] if g["team"] == self.team_id]
        out += [dict(d, reason="early entry") for d in st["declared"] if d["team"] == self.team_id]
        out += [{"id": p["id"], "name": f"{p['first_name']} {p['last_name']}", "team": self.team_id,
                 "ovr": round(mean_rating(p["ratings"]), 1), "reason": f"transfer portal ({p['portal']['reason']})"}
                for p in st["entrants"] if p["portal"]["from"] == self.team_id]
        return out

    def _interest(self, prospect):
        """(user school score without offer bonus, sorted scores of other open schools)."""
        pid = prospect["id"]
        if pid not in self._interest_cache:
            st, cfg = self.offseason_state, self.settings["recruiting"]
            mult = self.settings.get("transfer_portal", {}).get("playing_time_weight_multiplier", 1.0)
            origin = prospect["portal"]["from"] if prospect.get("portal") else None
            schools = st["schools"]
            effort = self._effort.get(pid, {})
            extra = lambda t: self._extra_points(t, prospect)  # noqa: E731
            mine = recruiting.school_score(prospect, schools[self.team_id], cfg, mult) + effort.get(self.team_id, 0.0)
            others = sorted((recruiting.school_score(prospect, s, cfg, mult) + effort.get(t, 0.0) + extra(t)
                             for t, s in schools.items()
                             if t not in (self.team_id, origin) and s["needs"]["open"] > 0), reverse=True)
            self._interest_cache[pid] = (mine, others[:12])
        return self._interest_cache[pid]

    def interest_label(self, prospect):
        """How a prospect would rate the user's school if offered: (label, rank among open schools)."""
        if prospect.get("portal") and prospect["portal"]["from"] == self.team_id:
            return "Left your program", None
        mine, others = self._interest(prospect)
        mine += self.settings["recruiting"].get("offer_bonus", 0.0)
        if self.nil and self.nil_offers.get(prospect["id"]):
            mine += self.nil.points(self.nil_offers[prospect["id"]], self.nil.market(prospect))
        rank = 1 + sum(1 for s in others if s > mine)
        return recruiting.interest_label(rank, self.settings["recruiting"]), rank

    def scouted(self, prospect):
        """(overall, potential, margin of error) as the user sees them. Transfers have played
        college games, so everyone knows how good they are."""
        if self.recruits and prospect["id"] in self.recruits.by_id:
            return self.recruits.scouting_report(prospect["id"])
        ovr = mean_rating(prospect["ratings"])
        return round(ovr, 1), prospect.get("potential") or round(ovr, 1), 0.0

    def _scouted_value(self, prospect):
        ovr, pot, _ = self.scouted(prospect)
        return 0.6 * ovr + 0.4 * pot

    def auto_offers(self):
        """The assistants' offseason offers: the best mix of talent and a real chance."""
        self._require("recruiting")
        cfg = self.settings["recruiting"]
        temp, bonus, walk_on = cfg["decision_randomness"], cfg.get("offer_bonus", 0.0), cfg["walk_on_talent"]
        if not self.open_spots:
            return set()
        board = [r for r in self.offseason_state["board"]
                 if not (r.get("portal") and r["portal"]["from"] == self.team_id)]
        scored = []
        for r in sorted(board, key=lambda r: -self._scouted_value(r)):
            mine, others = self._interest(r)
            chance = 1 / (1 + sum(math.exp((s - mine - bonus) / temp) for s in others[:cfg["shortlist_size"]]))
            scored.append((chance * max(0.0, self._scouted_value(r) - walk_on), r["id"]))
        return {pid for _, pid in sorted(scored, reverse=True)[:self.max_offers]}

    def recruiting_board(self, limit=None, stars=None, positions=None, include_transfers=True,
                         include_high_school=True):
        """Rows for the offseason board, best first as far as the staff can tell."""
        self._require("recruiting")
        rows = []
        for r in sorted(self.offseason_state["board"], key=lambda r: -self._scouted_value(r)):
            transfer = bool(r.get("portal"))
            if (transfer and not include_transfers) or (not transfer and not include_high_school):
                continue
            rec = r.get("recruiting") or {}
            if stars and rec.get("stars") not in stars:
                continue
            if positions and r["position"] not in positions:
                continue
            label, rank = self.interest_label(r)
            ovr, potential, error = self.scouted(r)
            rows.append({
                "id": r["id"], "name": f"{r['first_name']} {r['last_name']}",
                "type": "Transfer" if transfer else "HS", "from": r["portal"]["from"] if transfer else None,
                "class": r["class"], "position": r["position"], "stars": rec.get("stars"),
                "rank": rec.get("rank"), "hometown": rec.get("hometown"),
                "ovr": ovr, "potential": potential, "error": error,
                "height_in": r["measurables"]["height_in"],
                "interest": label, "interest_rank": rank, "offered": r["id"] in self.offers,
                **({"nil_offer": self.nil_offers.get(r["id"], 0.0), "nil_market": self.nil.market(r)}
                   if self.nil else {}),
                # Individual ratings only show once he is fully scouted
                **{k: r["ratings"][k] if not error else None for k in RATING_KEYS},
            })
            if limit and len(rows) >= limit:
                break
        return rows

    def set_offers(self, prospect_ids, nil=None):
        """nil: {prospect id: NIL offer} with manual NIL; None keeps the current offers."""
        self._require("recruiting")
        ids = set(prospect_ids)
        board_ids = {r["id"] for r in self.offseason_state["board"]}
        unknown = ids - board_ids
        if unknown:
            raise ValueError(f"Not on the recruiting board: {sorted(unknown)[:5]}")
        own = {p["id"] for p in self.offseason_state["entrants"] if p["portal"]["from"] == self.team_id}
        if ids & own:
            raise ValueError("Players who left your program can't be re-signed.")
        if len(ids) > self.max_offers:
            raise ValueError(f"At most {self.max_offers} offers ({self.open_spots} open scholarships).")
        if self.nil:
            amounts = self.nil_offers if nil is None or not self.manual_nil_offers else self._clean_amounts(nil)
            amounts = {pid: a for pid, a in amounts.items() if pid in ids}
            self._check_nil_budget(self.retention, self._recruit_deals, amounts, self.open_spots)
            self.nil_offers = amounts
        self.offers = ids
        if self.nil and not self.manual_nil_offers:
            self._staff_spring_nil()
        self.save()

    def finish_offseason(self):
        """Run signing day with the user's offers, save next season, and start it."""
        self._require("recruiting")
        st = self.offseason_state
        rosters, reports, prestige = offseason.finish_offseason(
            st, self.rng, offers={self.team_id: self.offers}, controlled={self.team_id},
            bonuses=self._effort, extra_points=self._extra_points)
        nxt = st["next_season"]
        folder = dl.cbb_season_dir(nxt, self.root)
        cbb_rosters.save_rosters(rosters, folder / "rosters", dl.load_cbb_season_conferences(nxt, self.root))
        dl.write_json(folder / "offseason.json", reports["offseason"])
        dl.write_json(folder / "recruiting.json", reports["recruiting"])
        dl.write_json(folder / "transfer_portal.json", reports["transfer_portal"])
        dl.write_json(folder / "programs.json", {"schema": "cbb.programs/v1", "season": nxt, "prestige": prestige})

        early = {pid for pid, t in st.get("early_commits", {}).items() if t == self.team_id}
        signed = [p for p in rosters[self.team_id]["players"] if p["id"] in self.offers | early]
        self.last_reports = {
            "season": nxt,
            "signed": [{"id": p["id"], "name": f"{p['first_name']} {p['last_name']}", "position": p["position"],
                        "when": "in season" if p["id"] in early else "offseason", "class": p["class"], "ovr": round(mean_rating(p["ratings"]), 1),
                        "stars": (p.get("recruiting") or {}).get("stars"),
                        "transfer_from": (p.get("recruiting") or {}).get("transfer_from")} for p in signed],
            "missed": sorted(self.offers - {p["id"] for p in signed}),
            "walk_ons": sum(1 for p in rosters[self.team_id]["players"] if str(p["id"]).startswith("w")),
            "class_rank": next((c["rank"] for c in reports["recruiting"]["class_rankings"]
                                if c["team"] == self.team_id), None),
        }
        deals = {**(self.retention or {}), **self._recruit_deals,
                 **{pid: a for pid, a in (self.nil_offers or {}).items() if pid in {p["id"] for p in signed}}}
        if self.nil:
            for row in self.last_reports["signed"]:
                row["nil"] = deals.get(row["id"], 0.0)
        self.payroll = deals
        self._start_season(nxt)
        return self.last_reports
