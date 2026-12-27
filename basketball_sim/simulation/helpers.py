"""Small things every part of the simulation uses."""


def mean_rating(ratings):
    """Overall rating of a player's ratings dict."""
    return sum(ratings.values()) / len(ratings)


def position_for_height(height_in):
    if height_in >= 82:
        return "C"
    if height_in >= 80:
        return "PF"
    if height_in >= 78:
        return "SF"
    if height_in >= 76:
        return "SG"
    return "PG"
