"""The half court every map in the lab is drawn on, in feet from the rim."""
import math

import altair as alt
import pandas as pd
import streamlit as st

X = alt.X("x:Q", scale=alt.Scale(domain=[-26, 26]), axis=None)
Y = alt.Y("y:Q", scale=alt.Scale(domain=[-6, 42]), axis=None)


def court():
    """The lines."""
    def arc(radius, start, stop, name):
        steps = [start + (stop - start) * i / 40 for i in range(41)]
        return [(name, radius * math.cos(math.radians(a)), radius * math.sin(math.radians(a))) for a in steps]

    side = math.degrees(math.acos(21.65 / 22.15))
    lines = [("box", -25, -5.25), ("box", -25, 41.75), ("box", 25, 41.75), ("box", 25, -5.25), ("box", -25, -5.25),
             ("lane", -6, -5.25), ("lane", -6, 13.75), ("lane", 6, 13.75), ("lane", 6, -5.25),
             ("board", -3, -1.25), ("board", 3, -1.25), ("three", 21.65, -5.25), *arc(22.15, side, 180 - side, "three"),
             ("three", -21.65, -5.25), *arc(.75, 0, 360, "rim")]
    return pd.DataFrame([{"line": n, "x": x, "y": y, "order": i} for i, (n, x, y) in enumerate(lines)])


def on_court(*marks, width=676, over=False):
    """The marks with the court's lines under them, or over them."""
    dark = st.context.theme.type == "dark"
    lines = alt.Chart(court()).mark_line(strokeWidth=1.5, color="#6b6b6b" if dark else "#b5b5b5").encode(
        x=X, y=Y, detail="line:N", order="order:Q")
    layers = [*marks, lines] if over else [lines, *marks]
    return alt.layer(*layers).properties(width=width, height=round(width * 48 / 52)).configure_view(stroke=None)
