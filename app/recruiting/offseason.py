"""The recruiting page: offers and signing day in the offseason."""
import pandas as pd
import streamlit as st

from app.common import DOLLARS, flash, run_action, show_flash
from app.recruiting.in_season import auto_toggle, page_season_recruiting
from basketball_sim.simulation.career import RATING_KEYS
from basketball_sim.simulation.recruiting.nil import money


def show_signing(report):
    st.markdown(f"Class rank: **#{report['class_rank']}**" if report["class_rank"] else "No high school signees, so no class ranking.")
    if report["signed"]:
        st.dataframe(pd.DataFrame(report["signed"]).drop(columns=["id"]), hide_index=True, width="stretch",
                     column_config={"nil": DOLLARS})
    else:
        st.caption("No offers signed.")
    if report["missed"]:
        st.caption(f"{len(report['missed'])} offered players signed elsewhere or went unsigned.")
    if report["walk_ons"]:
        st.caption(f"{report['walk_ons']} walk-ons filled the remaining scholarships.")


def page_recruiting(c):
    st.title("Recruiting")
    show_flash()
    if c.phase in ("regular_season", "postseason") and c.recruits:
        page_season_recruiting(c)
        return
    if c.phase != "recruiting":
        if c.last_reports:
            st.subheader(f"Last signing day ({c.last_reports['season']})")
            show_signing(c.last_reports)
        st.info("The season is over. Start the offseason from Home to see who is leaving, sign transfers and fill "
                "your remaining scholarships.")
        return
    auto_toggle(c)

    left, right = st.columns([1, 2])
    with left:
        st.subheader("Leaving the program")
        dep = c.departures()
        if dep:
            st.dataframe(pd.DataFrame(dep)[["name", "ovr", "reason"]], hide_index=True, width="stretch")
        else:
            st.caption("Nobody.")
    with right:
        st.subheader("Scholarships")
        m = st.columns(3)
        m[0].metric("Open scholarships", c.open_spots)
        m[1].metric("Offers out", f"{len(c.offers)} / {c.max_offers}")
        nil_edit = bool(c.nil) and c.manual_nil_offers
        if c.nil:
            n = c.nil_summary()
            st.markdown(f"**NIL budget** {money(n['budget'])} · kept players {money(n['retention'])} · signed "
                        f"{money(n['signed'])} · offers out {money(n['offers'])} · **left {money(n['left'])}**")
        m[2].metric("Prestige", f"{c.offseason_state['prestige'][c.team_id]:.0f}",
                    f"{c.offseason_state['prestige'][c.team_id] - c.offseason_state['prestige_before'][c.team_id]:+.1f}")
        st.caption("Recruits decide best first. Each considers a shortlist plus every school that made an offer. "
                   "Interest shows where you'd rank with an offer: Favorite > Strong > In the mix > Long shot. "
                   "You only sign players you offer; walk-ons fill any open scholarships left. "
                   "Recruits you haven't scouted fully show estimates (± error); transfers are known quantities.")
        early = [pid for pid, t in c.offseason_state.get("early_commits", {}).items() if t == c.team_id]
        if early:
            st.caption(f"{len(early)} recruits already committed during the season and hold their scholarships.")

    st.subheader("Board")
    f = st.columns(4)
    kinds = f[0].multiselect("Type", ["HS", "Transfer"], default=["HS", "Transfer"])
    stars = f[1].multiselect("Stars (HS)", [5, 4, 3, 2])
    positions = f[2].multiselect("Position", ["PG", "SG", "SF", "PF", "C"])
    limit = f[3].slider("Show top", 25, 600, 150, 25)
    rows = c.recruiting_board(limit=limit, stars=stars or None, positions=positions or None,
                              include_high_school="HS" in kinds, include_transfers="Transfer" in kinds)
    if not rows:
        st.info("No prospects match.")
    else:
        df = pd.DataFrame(rows)
        show = ["offered", "id", "name", "type", "from", "class", "position", "stars", "rank", "ovr", "potential", "error",
                "height_in", "hometown", "interest", "interest_rank"] + RATING_KEYS
        if c.nil:
            show[1:1] = ["nil_offer", "nil_market"]
        key = f"board_{hash((c.offseason_state['next_season'], tuple(df['id']), tuple(sorted(c.offers)), tuple(sorted((c.nil_offers or {}).items())), nil_edit))}"
        edited = st.data_editor(
            df[show], hide_index=True, width="stretch", height=520, key=key,
            disabled=[col for col in show if col != "offered" and not (nil_edit and col == "nil_offer")],
            column_config={"id": None,
                           "nil_offer": st.column_config.NumberColumn("NIL offer", format="$%dK", min_value=0, step=5),
                           "nil_market": st.column_config.NumberColumn("market value", format="$%dK"), "offered": st.column_config.CheckboxColumn("offer"),
                           "interest_rank": st.column_config.NumberColumn("your rank", help="1 = favorite"),
                           "error": st.column_config.NumberColumn("± error")})
        b = st.columns(2)
        if b[0].button("Save offers", type="primary"):
            shown = set(df["id"])
            keep = {pid for pid in c.offers if pid not in shown}
            chosen = keep | set(edited.loc[edited["offered"], "id"])
            amounts = None
            if nil_edit:
                amounts = {pid: a for pid, a in c.nil_offers.items() if pid not in shown}
                amounts.update(zip(edited["id"], edited["nil_offer"]))
            if run_action("Saving offers...", c.set_offers, chosen, amounts) is None and "flash" not in st.session_state:
                flash(f"{len(chosen)} offers out.")
            st.rerun()
        if b[1].button("Clear all offers"):
            run_action("Clearing...", c.set_offers, set())
            st.rerun()

    if c.offers:
        st.subheader("Your offers")
        board = {r["id"]: r for r in c.offseason_state["board"]}
        st.dataframe(pd.DataFrame([
            {"name": f"{board[p]['first_name']} {board[p]['last_name']}", "position": board[p]["position"],
             "type": "Transfer" if board[p].get("portal") else "HS",
             "stars": (board[p].get("recruiting") or {}).get("stars"),
             "ovr": c.scouted(board[p])[0],
             "interest": c.interest_label(board[p])[0]}
            for p in sorted(c.offers)]), hide_index=True, width="stretch")

    st.divider()
    if st.button(f"Signing day: finish the offseason and start {c.offseason_state['next_season']}", type="primary"):
        report = run_action("Recruits are deciding...", c.finish_offseason)
        if report:
            late = sum(1 for x in report["signed"] if x["when"] == "offseason")
            flash(f"{len(report['signed']) - late} recruits signed in season, {late} of "
                  f"{late + len(report['missed'])} offseason offers. Welcome to {report['season']}.")
        st.rerun()
