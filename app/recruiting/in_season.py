"""Recruiting during the season."""
import pandas as pd
import streamlit as st

from app.common import DOLLARS, flash, highlight_you, run_action
from basketball_sim.simulation.recruiting.nil import money


def show_news(news):
    result = {"signed": "You got him", "lost": "You lost him", "other": "", "decommit": "Backed out"}
    st.dataframe(pd.DataFrame([
        {"week": x["week"], "recruit": x["name"], "position": x["position"],
         "stars": x["stars"], "rank": x["rank"], "class": x.get("class"),
         "news": ("backed out of " if x["kind"] == "decommit" else "committed to ") + x["team"], "your class": result[x["kind"]]} for x in news]),
        hide_index=True, width="stretch")


def auto_toggle(c):
    on = st.toggle("Automatic recruiting", value=c.auto_recruiting, key=f"auto_{c.phase}_{c.auto_recruiting}",
                   help="Your assistants pick targets, spend the hours and make the offers, now and in the offseason.")
    if on != c.auto_recruiting:
        run_action("Updating...", c.set_auto_recruiting, on)
        st.rerun()


def class_picker(c):
    """Which class to look at: 0 is next year's, 1 and 2 the ones after."""
    if not c.future:
        return 0
    grades = {0: "seniors", 1: "juniors", 2: "sophomores"}
    return st.radio("Class", [0, *sorted(c.future)], horizontal=True, key="recruit_class",
                    format_func=lambda k: f"{c.recruiting_class(k).class_year} ({grades[k]})")


def page_season_recruiting(c):
    auto_toggle(c)
    ahead = class_picker(c)
    rec = c.recruiting_class(ahead)
    nil_here = bool(rec.nil)
    nil_edit = nil_here and c.manual_nil_offers
    used = sum(rec.plan.values()) + rec.hours_elsewhere
    m = st.columns(4)
    m[0].metric("Scholarships to fill", rec.spots, f"{len(rec.user_commits())} committed", delta_color="off", delta_arrow="off")
    m[1].metric("Weekly hours used", f"{used:.0f} / {rec.ic['weekly_hours']}")
    m[2].metric("Targets", f"{len(rec.plan)} / {rec.max_targets}")
    m[3].metric("Week", f"{rec.week} / {rec.total_weeks}")
    st.caption(
        "Give recruits weekly hours: that offers a scholarship, wins them over a bit more each week and sharpens your "
        "scouting. The plan repeats every week until you change it. Rival programs are working them too, and recruits "
        "commit all season long, the best ones mostly early. You must be giving a recruit hours when they decide. "
        "Whoever is left, plus transfers, can be signed in the offseason."
        if not ahead else
        f"This class arrives in {rec.class_year}. Few recruits commit this early, but most of the interest you build "
        "carries over, and one you work hard may give you an early verbal. The risks: ratings and rankings change every "
        "offseason as players grow or stall, scouting is rougher, and verbals can back out. Scholarships here belong to "
        "players whose eligibility ends that spring. All classes share your weekly hours.")
    if nil_here:
        n = c.nil_summary()
        st.markdown(f"**NIL budget** {money(n['budget'])} · keeping players {money(n['retention'])} · signed recruits "
                    f"{money(n['signed'])} · offers out {money(n['offers'])} · **left {money(n['left'])}**")
        st.caption(("Type an offer next to a recruit's market value. An offer needs weekly hours too." if nil_edit else
                    "Your staff makes the NIL offers.") + " Interest from money tops out at 125% of market value.")
    board_tab, class_tab, news_tab, rank_tab = st.tabs(["Board", "My class", "News", "Class rankings"])
    with board_tab:
        f = st.columns(5)
        stars = f[0].multiselect("Stars", [5, 4, 3, 2])
        positions = f[1].multiselect("Position", ["PG", "SG", "SF", "PF", "C"])
        interest = f[2].multiselect("Interest", ["Favorite", "Strong", "In the mix", "Long shot"])
        limit = f[3].slider("Show top", 25, 600, 150, 25)
        only = f[4].checkbox("Only my targets")
        rows = c.season_recruit_rows(limit=limit, stars=stars or None, positions=positions or None,
                                     interest=interest or None, targets_only=only, years_out=ahead)
        if not rows:
            st.info("No recruits match.")
        else:
            df = pd.DataFrame(rows)
            if nil_here:  # money next to the hours
                df = df[["id", "hours", "nil_offer", "nil_market"]
                        + [x for x in df.columns if x not in ("id", "hours", "nil_offer", "nil_market")]]
            # A new key whenever the rows or the plan change, so edits never land on the wrong recruit
            key = f"plan_{hash((c.season.season, ahead, rec.week, tuple(df['id']), tuple(sorted(rec.plan.items())), tuple(sorted(rec.nil_offers.items())), nil_edit))}"
            edited = st.data_editor(
                df, hide_index=True, width="stretch", height=520, key=key,
                disabled=True if c.auto_recruiting else [
                    col for col in df.columns if col != "hours" and not (nil_edit and col == "nil_offer")],
                column_config={
                    "id": None,
                    "hours": st.column_config.NumberColumn("hours / week", min_value=0, step=1,
                                                           max_value=rec.ic["max_hours_per_recruit"]),
                    "error": st.column_config.NumberColumn("± error", help="Overall and potential are scouting "
                                                           "estimates. Hours spent shrink the error."),
                    "invested": st.column_config.NumberColumn("hours so far"),
                    "nil_offer": st.column_config.NumberColumn("NIL offer", format="$%dK", min_value=0, step=5),
                    "nil_market": st.column_config.NumberColumn("market value", format="$%dK"),
                    "rivals": st.column_config.TextColumn("top rivals")})
            if not c.auto_recruiting:
                b = st.columns(3)
                if b[0].button("Save plan", type="primary"):
                    shown = set(df["id"])
                    plan = {pid: h for pid, h in rec.plan.items() if pid not in shown}
                    plan.update({pid: h for pid, h in zip(edited["id"], edited["hours"]) if h and h > 0})
                    offers = None
                    if nil_edit:
                        offers = {pid: a for pid, a in rec.nil_offers.items() if pid not in shown}
                        offers.update(zip(edited["id"], edited["nil_offer"]))
                    run_action("Saving plan...", c.set_recruiting_plan, plan, ahead, offers)
                    if "flash" not in st.session_state:
                        flash(f"{len(plan)} targets, {sum(plan.values()):.0f} hours a week.")
                    st.rerun()
                if b[1].button("Ask the assistants for a plan"):
                    run_action("Planning...", c.suggest_recruiting_plan, ahead)
                    st.rerun()
                if b[2].button("Clear plan"):
                    run_action("Clearing...", c.set_recruiting_plan, {}, ahead)
                    st.rerun()
    with class_tab:
        mine = rec.user_commits()
        if mine:
            st.dataframe(pd.DataFrame([
                {"name": f"{p['first_name']} {p['last_name']}", "position": p["position"],
                 "stars": p["recruiting"]["stars"], "rank": p["recruiting"]["rank"],
                 "ovr": rec.scouting_report(p["id"])[0], "potential": rec.scouting_report(p["id"])[1],
                 "± error": rec.scouting_report(p["id"])[2],
                 "week": rec.commit_week[p["id"]] or "last season",
                 **({"NIL": rec.nil_deals.get(p["id"], 0.0)} if nil_here else {})} for p in mine]).astype({"week": str}),
                hide_index=True, width="stretch", column_config={"NIL": DOLLARS})
            if ahead:
                st.caption("Verbals aren't binding. If one stops improving, you can take the scholarship back.")
                d = st.columns([2, 1], vertical_alignment="bottom")
                pick = d[0].selectbox("Verbal commitment", [p["id"] for p in mine],
                                      format_func=lambda i: f"{rec.by_id[i]['first_name']} {rec.by_id[i]['last_name']}")
                if d[1].button("Take back the offer"):
                    run_action("Updating...", c.drop_verbal, pick, ahead)
                    st.rerun()
        else:
            st.caption("No commitments yet.")
    with news_tab:
        mine_only = st.checkbox("Only recruits I was after")
        news = c.recruiting_news(60, mine_only)
        if news:
            show_news(news)
        else:
            st.caption("No commitments yet.")
    with rank_tab:
        ranks = rec.class_rankings()
        if ranks:
            st.dataframe(highlight_you(pd.DataFrame([
                {"rank": x["rank"], "team": c.team_name(x["team"]), "commits": len(x["commits"]), "points": x["points"],
                 "best": min(y["rank"] for y in x["commits"]), "you": x["team"] == c.team_id}
                for x in ranks if x["rank"] <= 25 or x["team"] == c.team_id])), hide_index=True, width="stretch")
        else:
            st.caption("No commitments yet.")
