"""How possessions end, and who ends them."""
from collections import defaultdict

from basketball_sim.analytics.lab.basics import ENDS, ZONES, tracked


# ---------------------------
# Possessions
# ---------------------------

def breakdown(seasons):
    """How possessions ended: {"us": {end: {"share", "points"}}, "them": ...}, plus "all" with
    count, points per possession, second-chance share and shooting by zone."""
    out = {}
    counts = {1: defaultdict(lambda: [0, 0]), 0: defaultdict(lambda: [0, 0])}
    shots = {1: defaultdict(lambda: [0, 0, 0]), 0: defaultdict(lambda: [0, 0, 0])}
    second = {1: [0, 0], 0: [0, 0]}
    for _, g in tracked(seasons):
        for off, _, pts, end, _, orebs, _, _, taken, *_ in g["possessions"]:
            c = counts[off][end]
            c[0] += 1
            c[1] += pts
            if orebs:
                second[off][0] += 1
                second[off][1] += pts
            for shot in taken:
                z = shots[off][shot[0]]
                z[0] += 1
                z[1] += shot[1] > 0
                z[2] += shot[1]
    for off, side in ((1, "us"), (0, "them")):
        n = sum(c[0] for c in counts[off].values())
        pts = sum(c[1] for c in counts[off].values())
        attempts = sum(z[0] for z in shots[off].values())
        out[side] = {
            "possessions": n, "points": pts / n if n else 0.0,
            "second_chance": second[off][0] / n if n else 0.0,
            "second_chance_points": second[off][1] / second[off][0] if second[off][0] else 0.0,
            "ends": {k: {"share": counts[off][k][0] / n if n else 0.0,
                         "points": counts[off][k][1] / counts[off][k][0] if counts[off][k][0] else 0.0}
                     for k, _ in ENDS},
            "zones": {k: {"attempts": shots[off][k][0], "share": shots[off][k][0] / attempts if attempts else 0.0,
                          "made": shots[off][k][1] / shots[off][k][0] if shots[off][k][0] else 0.0,
                          "points": shots[off][k][2] / shots[off][k][0] if shots[off][k][0] else 0.0}
                      for k, _ in ZONES},
        }
    return out


def finishers(seasons):
    """Who ends the program's possessions, and what comes of it."""
    names, rows = {}, defaultdict(lambda: {"n": 0, "pts": 0, "tov": 0, **{k: 0 for k, _ in ZONES}})
    total = 0
    for s, g in tracked(seasons):
        names.update({pid: p["name"] for pid, p in s["players"].items()})
        for off, _, pts, end, player, *_ in g["possessions"]:
            if not off:
                continue
            total += 1
            r = rows[player]
            r["n"] += 1
            r["pts"] += pts
            r["tov"] += end == "turnover"
            if end in ("rim", "mid", "three"):
                r[end] += 1
    out = [{"player": names.get(pid, pid), "possessions": r["n"], "share": r["n"] / total,
            "points": r["pts"] / r["n"], "turnovers": r["tov"] / r["n"],
            **{k: r[k] / r["n"] for k, _ in ZONES}} for pid, r in rows.items()]
    return sorted(out, key=lambda r: -r["possessions"])
