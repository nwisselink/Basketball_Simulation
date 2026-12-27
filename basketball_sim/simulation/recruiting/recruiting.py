"""High school recruiting: generate a recruit pool, then let each recruit choose a school.

Recruits decide in rank order (best first), so the top programs fill their
scholarships with the top players. Each recruit scores every school that still
has an open scholarship, keeps a shortlist of his top schools (his "offers"),
then picks among the shortlist with random noise (a softmax choice):

    prestige       program prestige (0-100), the main driver
    home_state     school is in the recruit's home state
    home_region    school is in the same part of the country
    playing_time   recruit is better than the school's 9th man
    position_need  school is short at the recruit's position group
    coach          head coach's recruiting skill
"""
import math
from basketball_sim.simulation.helpers import mean_rating, position_for_height


REGIONS = {
    "Northeast": "CT ME MA NH RI VT NJ NY PA",
    "Midwest": "IL IN MI OH WI IA KS MN MO NE ND SD",
    "South": "DE DC FL GA MD NC SC VA WV AL KY MS TN AR LA OK TX",
    "West": "AZ CO ID MT NV NM UT WY AK CA HI OR WA",
}
STATE_REGION = {s: r for r, states in REGIONS.items() for s in states.split()}


def position_group(pos):
    return {"PG": "G", "SG": "G", "SF": "F", "PF": "F", "C": "C"}.get(pos, "F")


def stars_for_rank(rank, cutoffs):
    for stars in ("5", "4", "3"):
        if rank <= cutoffs[stars]:
            return int(stars)
    return 2


def prospect_value(p):
    """Scouting value used to order the recruiting board (recruits and transfers)."""
    ovr = mean_rating(p["ratings"])
    return 0.6 * ovr + 0.4 * (p.get("potential") or ovr)


def generate_pool(size, year, gen, cfg, home_states):
    """Recruits ranked best first. home_states: list to draw hometowns from (weighted by repeats)."""
    rng = gen.rng
    raw = []
    for _ in range(size):
        talent = rng.gauss(cfg["talent_mean"], cfg["talent_std"])
        p = gen.create_college_player(talent, "FR", spread=2.0)
        raw.append(p)
    # Scouts rank on a blend of current ability and potential. ranking_noise (optional)
    # makes them miss sometimes, so a player's ranking doesn't give away how good he is.
    noise = cfg.get("ranking_noise", 0.0)
    raw.sort(key=lambda p: -(prospect_value({"ratings": p.ratings, "potential": p.potential})
                             + (rng.gauss(0, noise) if noise else 0.0)))

    pool = []
    for rank, p in enumerate(raw, start=1):
        last, first = [x.strip() for x in p.name.split(",")]
        height = round(p.measurables["height"])
        state = rng.choice(home_states)
        pool.append({
            "id": f"r{year}_{rank:04d}",
            "first_name": first,
            "last_name": last,
            "position": position_for_height(height),
            "class": "FR",
            "redshirt": False,
            "eligibility_remaining": 4,
            "measurables": {"height_in": height, "weight_lb": round(p.measurables["weight"])},
            "archetype": p.archetype,
            "ratings": p.ratings,
            "potential": p.potential,
            "recruiting": {
                "stars": stars_for_rank(rank, cfg["star_cutoffs"]),
                "rank": rank,
                "hometown": state,
                "transfer_from": None,
            },
            "status": "active",
        })
    return pool


def team_needs(roster_players, roster_size, targets):
    groups = {"G": 0, "F": 0, "C": 0}
    for p in roster_players:
        groups[position_group(p["position"])] += 1
    ovrs = sorted((mean_rating(p["ratings"]) for p in roster_players), reverse=True)
    ninth = ovrs[8] if len(ovrs) > 8 else (ovrs[-1] - 5 if ovrs else 40.0)
    return {
        "open": max(0, roster_size - len(roster_players)),
        "groups": groups,
        "short": {g: groups[g] < targets[g] for g in groups},
        "ninth_man": ninth,
    }


def school_score(prospect, school, cfg, transfer_pt_multiplier=1.0):
    """Deterministic interest of a prospect in one school (no noise, no offer bonus)."""
    w = cfg["interest_weights"]
    origin = prospect["portal"]["from"] if prospect.get("portal") else None
    pt_weight = w["playing_time"] * (transfer_pt_multiplier if origin else 1.0)
    home = prospect["recruiting"]["hometown"]
    need = school["needs"]
    score = w["prestige"] * school["prestige"] / 100
    if school["state"] == home:
        score += w["home_state"]
    elif STATE_REGION.get(school["state"]) == STATE_REGION.get(home):
        score += w["home_region"]
    score += pt_weight * max(-1.0, min(1.0, (mean_rating(prospect["ratings"]) - need["ninth_man"]) / 10))
    if need["short"][position_group(prospect["position"])]:
        score += w["position_need"]
    score += w["coach_recruiting"] * (school["coach_recruiting"] - 0.5)
    score += school.get("tier_bonus", 0.0)  # facilities, NIL, TV exposure of bigger programs
    return score


def interest_label(rank, cfg):
    if rank == 1:
        return "Favorite"
    if rank <= 3:
        return "Strong"
    return "In the mix" if rank <= cfg.get("shortlist_size", 6) else "Long shot"


def interest_rank(prospect, schools, team, cfg, transfer_pt_multiplier=1.0, offered=True):
    """Where `team` ranks in a prospect's list of open schools (1 = his favorite).
    offered: include the offer bonus for `team`."""
    origin = prospect["portal"]["from"] if prospect.get("portal") else None
    bonus = cfg.get("offer_bonus", 0.0) if offered else 0.0
    mine = school_score(prospect, schools[team], cfg, transfer_pt_multiplier) + bonus
    better = sum(1 for t, s in schools.items()
                 if t not in (team, origin) and s["needs"]["open"] > 0
                 and school_score(prospect, s, cfg, transfer_pt_multiplier) > mine)
    return better + 1


def run_recruiting(pool, schools, cfg, rng, transfer_pt_multiplier=1.0, offers=None, controlled=None,
                   bonuses=None, extra_points=None):
    """
    pool: prospects in board order. A prospect with a "portal" key is a transfer:
    he skips the school he left and weighs playing time by transfer_pt_multiplier.
    schools: team id -> {"prestige", "state", "coach_recruiting", "needs" (from team_needs)}
    offers: {team id: set of prospect ids}. An offer adds cfg["offer_bonus"] to that
    school's score and always puts it on the prospect's shortlist.
    controlled: teams (e.g. the user's) that can only sign prospects they offered.
    bonuses: {prospect id: {team id: points}} added to a school's score, for the
    recruiting work done during the season (see season_recruiting).
    extra_points: function (team id, prospect) -> points, e.g. NIL offers.
    Mutates needs as players sign. Returns {prospect id: team id or None}.
    """
    temp = cfg["decision_randomness"]
    shortlist = cfg.get("shortlist_size", 6)
    targets = cfg["position_targets"]
    offers = {t: set(ids) for t, ids in (offers or {}).items()}
    controlled = set(controlled or ())
    bonus = cfg.get("offer_bonus", 0.0)
    commits = {}

    for r in pool:
        origin = r["portal"]["from"] if r.get("portal") else None
        offered_by = {t for t, ids in offers.items() if r["id"] in ids}
        open_schools = [t for t, s in schools.items()
                        if s["needs"]["open"] > 0 and t != origin
                        and (t not in controlled or t in offered_by)]
        if not open_schools:
            commits[r["id"]] = None
            continue
        group = position_group(r["position"])
        extra = (bonuses or {}).get(r["id"], {})

        scored = sorted(((school_score(r, schools[t], cfg, transfer_pt_multiplier) + extra.get(t, 0.0)
                          + (extra_points(t, r) if extra_points else 0.0)
                          + (bonus if t in offered_by else 0.0), t) for t in open_schools), reverse=True)
        candidates = scored[:shortlist] + [x for x in scored[shortlist:] if x[1] in offered_by]

        best, best_score = None, -math.inf
        for score, t in candidates:
            # Gumbel noise turns argmax into a softmax draw
            score += temp * -math.log(-math.log(rng.random() or 1e-12))
            if score > best_score:
                best, best_score = t, score

        commits[r["id"]] = best
        need = schools[best]["needs"]
        need["open"] -= 1
        need["groups"][group] += 1
        need["short"][group] = need["groups"][group] < targets[group]
    return commits


def class_rankings(pool, commits, walk_ons, cfg):
    pts = cfg["class_points"]
    classes = {}
    for r in pool:
        t = commits.get(r["id"])
        if t is None:
            continue
        c = classes.setdefault(t, {"team": t, "points": 0, "commits": []})
        stars = r["recruiting"]["stars"]
        c["points"] += pts[str(stars)]
        c["commits"].append({"id": r["id"], "name": f"{r['first_name']} {r['last_name']}",
                             "stars": stars, "rank": r["recruiting"]["rank"], "position": r["position"]})
    for t, players in walk_ons.items():
        c = classes.setdefault(t, {"team": t, "points": 0, "commits": []})
        for p in players:
            c["commits"].append({"id": p["id"], "name": f"{p['first_name']} {p['last_name']}",
                                 "stars": None, "rank": None, "position": p["position"], "walk_on": True})
    ranked = sorted(classes.values(), key=lambda c: -c["points"])
    for i, c in enumerate(ranked, start=1):
        c["rank"] = i
    return ranked
