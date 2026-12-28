# Basketball_Simulation
Basketball Simulation with ultimate goal of creating AI agents that own franchises and learn over time how to run a team.

## Quick start

```
pip install -r requirements.txt
python scripts/run_season.py --seasons 3      # batch-sim seasons, stats to data/cbb/stats/
python -m streamlit run app/dashboard.py         # coach one program yourself
```

Schools and conferences have made-up names by default. Pick another set, or upload your own, when you start a career or in Settings.

See [data/cbb/README.md](data/cbb/README.md) for the data layout, the stats CSVs and tests.

## Where things are

```
app/                     the dashboard (dashboard.py) and the standalone lab (analytics_lab.py)
├── coach/               start, settings, home, live game, roster, player development, gameplan
├── league/              news, teams, polls, postseason, stats, awards, NBA Draft, history
├── recruiting/          in season, offseason, NIL
└── lab/                 Analytics Lab pages
basketball_sim/
├── entities/            players, teams, lineups, data loading
├── engine/              simple, intermediate and advanced game engines, plays, floor positions, box scores
├── simulation/
│   ├── helpers.py       small functions shared by the folders below
│   ├── league/          schedule, season, tournaments, rosters, stats files
│   ├── recruiting/      recruiting, transfers, NIL, player development, the NBA Draft
│   ├── media/           polls, ratings, awards, daily column
│   ├── coaching/        live games, scouting, CPU difficulty
│   └── career/          coach mode, one file per topic
└── analytics/           Analytics Lab math
scripts/                 batch sims, building the data files
tests/                   one folder per part
data/                    league data, seasons and careers
```
