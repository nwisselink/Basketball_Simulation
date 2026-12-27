"""Past seasons."""
import pandas as pd
import streamlit as st

from app.common import ROUND_LABELS


def page_history(c):
    st.title("History")
    if not c.history:
        st.info("Finish a season to start your history.")
    else:
        st.dataframe(pd.DataFrame([
            {"season": e["season"], "your record": e.get("user_record"),
             "your NCAA result": ROUND_LABELS.get(e.get("user_ncaa"), "–"),
             "champion": c.team_name(e["champion"]), "runner-up": c.team_name(e["runner_up"]),
             "final": e["final_score"],
             "player of the year": (e.get("awards", {}).get("poy") or {}).get("name")} for e in c.history]),
            hide_index=True, width="stretch")
    rows = c.stats_table("team_all_time")
    mine = [r for r in rows if r["team"] == c.team_id]
    if mine:
        st.subheader("Program all-time")
        st.dataframe(pd.DataFrame(mine).drop(columns=["team"]), hide_index=True, width="stretch")
    seasons = [r for r in c.stats_table("team_seasons") if r["team"] == c.team_id]
    if seasons:
        st.subheader("Season by season")
        st.dataframe(pd.DataFrame(seasons)[["season", "W", "L", "CONF_W", "CONF_L", "SRS", "SRS_RANK", "OFF_RTG",
                                            "DEF_RTG", "NCAA_SEED", "NCAA_RESULT", "prestige"]],
                     hide_index=True, width="stretch")
