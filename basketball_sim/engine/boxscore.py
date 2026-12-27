"""Counting stats during a game, and how players and shots are written out."""
from collections import defaultdict

STAT_KEYS = ["PTS", "FGM", "FGA", "3PM", "3PA", "FTM", "FTA",
             "OREB", "DREB", "REB", "AST", "STL", "TOV", "FOULS", "MIN"]


def shot_text(value, distance):
    if value == 3:
        return f"a three from {distance:.0f} feet"
    feet = f"{distance:.0f}"
    return "a layup" if distance <= 4 else f"{'an' if feet in ('8', '11', '18') else 'a'} {feet}-foot jumper"


def _blank_line():
    return dict.fromkeys(STAT_KEYS, 0)


def display_name(player):
    """'Last, First' -> 'First Last'."""
    last, _, first = player.name.partition(", ")
    return f"{first} {last}".strip()


class DataManager:
    """Box score. Keyed by player object: generated names are not unique."""

    def __init__(self):
        self.player_stats = defaultdict(_blank_line)

    def log(self, player, stat, value=1):
        self.player_stats[player][stat] += value
        if stat in ("OREB", "DREB"):
            self.player_stats[player]["REB"] += value

    def box_score(self):
        return {p: dict(s) for p, s in self.player_stats.items()}


def shot_zone(value, distance):
    return "three" if value == 3 else "rim" if distance <= 4 else "mid"
