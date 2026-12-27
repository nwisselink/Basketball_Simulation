"""Coach mode: one user-controlled program across seasons.

A career lives in its own folder, data/cbb/careers/<slug>/, with its own seasons/,
stats/ and history.json, so playing a career never touches the batch-sim data in
data/cbb/seasons/. The whole career (season in progress included) is pickled to
career.pkl after every action, so it can be closed and resumed.

Phases
    regular_season   play rounds one date at a time (or sim to the end)
    postseason       conference tournaments, then the NCAA Tournament, one date at a time
    season_complete  results saved; the offseason can start
    recruiting       departures/portal done; the user makes offers, then signs

High school recruiting for next year runs week by week during the first two phases
(season_recruiting.py). The media poll and bracket projections (media.py) follow the
same weeks.

How much of the job the user does is up to them (set_options, PRESETS):
    auto_recruiting  the assistants handle all recruiting
    nil              off, auto (the staff spends the budget) or manual (nil.py)
    future_classes   also recruit the classes 2 (1) and 3 (2) years out (self.future)
    engine           simple, intermediate or advanced, for the user's games or all of them (season.ENGINES)

How good the other programs are is set apart from that (set_opponents, difficulty.py): a level for
how well they prepare, plus team power and recruiting for all of them, a conference or one team.
After every day of games the media writes a column (commentary.py).

Career is put together from one class per topic (the Mixin files next to this one).
"""
import pickle
import random
import shutil

from basketball_sim.analytics import league_log
from basketball_sim.entities import data_loader as dl
from basketball_sim.simulation.career.money import NilMixin
from basketball_sim.simulation.career.offseason import OffseasonMixin
from basketball_sim.simulation.career.options import OptionsMixin
from basketball_sim.simulation.career.play import PlayMixin
from basketball_sim.simulation.career.recruiting import RecruitingMixin
from basketball_sim.simulation.career.saves import (
    _add_missing, _retry, careers_dir, clear_folder, read_pickle, slugify,
)
from basketball_sim.simulation.career.team import TeamMixin
from basketball_sim.simulation.career.views import ViewsMixin
from basketball_sim.simulation.coaching.difficulty import Opponents
from basketball_sim.simulation.league.league import load_or_init_prestige
from basketball_sim.simulation.league.season import CBBSeason
from basketball_sim.simulation.media import commentary
from basketball_sim.simulation.media.media import Media
from basketball_sim.simulation.recruiting.season_recruiting import SeasonRecruiting


class Career(OptionsMixin, PlayMixin, TeamMixin, RecruitingMixin, NilMixin, OffseasonMixin, ViewsMixin):
    # Defaults for saves from before these existed
    live = None  # LiveGame in progress
    opponents = None  # difficulty.Opponents
    engine_mode = "simple"  # one of season.ENGINES
    nil_mode = "off"
    nil = None  # NilMarket while NIL is on
    future_classes = 0
    future = None  # {years out: SeasonRecruiting} for the later classes
    retention = None  # NIL deals to keep current players: {player id: amount}
    nil_offers = None  # offseason NIL offers: {prospect id: amount}
    payroll = None  # what this season's players were paid: {player id: amount}

    def __init__(self, name, team_id, start_season="2025-26", seed=None,
                 regenerate_rosters=False, overwrite=False, auto_recruiting=False, nil="off", future_classes=0,
                 engine="simple", level="Easy", power=None, cpu_recruiting=None):
        """level, power, cpu_recruiting: the other programs, see set_opponents."""
        self.opponents = Opponents(team_id, level, power, cpu_recruiting)
        self._check_options(nil, future_classes, engine)
        self.name = name
        self.slug = slugify(name)
        self.team_id = team_id
        self.seed = seed
        self.rng = random.Random(seed)
        self.settings = dl.load_cbb_settings()
        self.root = careers_dir() / self.slug
        if (self.root / "career.pkl").exists() and not overwrite:
            raise FileExistsError(f"A career named {self.slug!r} already exists.")
        clear_folder(self.root)
        self._copy_base_season(start_season, regenerate_rosters)
        self.history = []
        self.last_reports = None
        self.auto_recruiting = auto_recruiting
        self.nil_mode = nil
        self.engine_mode = engine
        self.future_classes = future_classes
        self._start_season(start_season, reset_prestige=regenerate_rosters)

    # -----------------------
    # Setup
    # -----------------------
    def _copy_base_season(self, season_id, regenerate):
        base = dl.cbb_season_dir(season_id)
        dest = dl.cbb_season_dir(season_id, self.root)
        dest.mkdir(parents=True, exist_ok=True)
        for name in ("season.json", "conferences.json"):
            shutil.copy(base / name, dest / name)
        if not regenerate:
            if (base / "rosters").exists():
                shutil.copytree(base / "rosters", dest / "rosters", dirs_exist_ok=True)
            if (base / "programs.json").exists():
                shutil.copy(base / "programs.json", dest / "programs.json")

    def _start_season(self, season_id, reset_prestige=False):
        self.season = CBBSeason(season_id, seed=self.rng.randrange(2**31), log=None, root=self.root)
        if self.team_id not in self.season.teams:
            raise ValueError(f"{self.team_id} is not a Division I team in {season_id}.")
        self.season.tracked_teams = {self.team_id}
        self.season.engine_mode = self.engine_mode
        self.season.keep_logs = True
        self._link_opponents()
        self.season.build_schedule()
        self.prestige = load_or_init_prestige(self.season, self.settings, reset=reset_prestige)
        self.phase = "regular_season"
        self.live = None
        self.offseason_state = None
        self.offers = set()
        self._interest_cache = {}
        self._start_weekly()
        self.save()

    def _start_weekly(self):
        """Set up what runs week by week: recruiting, the poll and bracket projections."""
        season = self.season
        self.week = 0
        last_season = self.future or {}
        self.recruits = self._new_class(0, last_season.get(1), news=[])
        self.future = {k: self._new_class(k, last_season.get(k + 1)) for k in range(1, self.future_classes + 1)}
        self._link_classes()
        self.nil, self.retention, self.nil_offers = None, {}, {}
        if self.nil_mode != "off":
            self._open_nil_market()
        self.media = Media()
        self.media.update(season, self.prestige, season.season_cfg["start_date"], label="Preseason")
        if not season.games:  # not for an older save in the middle of a season
            commentary.write_preseason(self)

    def _link_opponents(self):
        self.opponents.team_conf = dict(self.season.team_conf)
        self.season.opponents = self.opponents
        self.season.day_lines = []

    def _new_class(self, years_out, carry=None, news=None):
        season = self.season
        return SeasonRecruiting(season, self.prestige, self.settings, self.team_id,
                                int(season.season.split("-")[0]) + 1 + years_out,
                                self._week_of(season.season_cfg["championship_game"]), self.rng,
                                years_out=years_out, week=self.week, carry=carry,
                                news=self.recruits.news if news is None else news,
                                boost=self.opponents.recruiting_values(season.teams))

    @property
    def classes(self):
        """Every class being recruited, nearest first."""
        return ([self.recruits] if self.recruits else []) + [self.future[k] for k in sorted(self.future or {})]

    def _link_classes(self):
        for rec in self.classes:
            rec.auto = self.auto_recruiting
            rec.siblings = [other for other in self.classes if other is not rec]

    def _advance_recruiting(self, week, win_pct):
        for w in range(self.recruits.week + 1, week + 1):
            for rec in self.classes:
                rec.advance_to(w, win_pct)

    # -----------------------
    # Save / load
    # -----------------------
    @property
    def save_path(self):
        return self.root / "career.pkl"

    def save(self):
        """Atomic write. Retries the final rename because OneDrive / antivirus can hold
        career.pkl open for a moment on Windows."""
        self.root.mkdir(parents=True, exist_ok=True)
        if self.season.day_logs and league_log.write(self.root, self.season.season, self.season.day_logs):
            self.season.day_logs = []
        tmp = self.save_path.with_suffix(".tmp")
        with open(tmp, "wb") as f:
            pickle.dump(self, f)
        _retry(tmp.replace, self.save_path)
        return self.save_path

    @staticmethod
    def load(path):
        career = read_pickle(path)
        if career.opponents is None:
            career.opponents = Opponents(career.team_id)
            career._link_opponents()
        if not hasattr(career, "recruits"):
            career._upgrade()
        career.season.keep_logs = True
        _add_missing(career.settings, dl.load_cbb_settings())
        for rec in career.classes:
            rec.fc = rec.ic["future"]
        return career

    def _upgrade(self):
        """Saves from before in-season recruiting and the media."""
        self.settings = dl.load_cbb_settings()
        self.season.settings, self.season.ncaa_cfg = self.settings, dl.load_ncaa_tournament()
        self.auto_recruiting = False
        self._interest_cache = {}
        self._start_weekly()
        if self.phase == "regular_season":
            if self.season.next_round:
                self._end_of_day(self._last_date())
        elif self.phase == "postseason":
            self.season.start_postseason()
            self._end_of_day(self.season.season_cfg["regular_season_end"])
        else:  # that year's recruiting already works the old way
            self.recruits = None

    # -----------------------
    # Info
    # -----------------------
    @property
    def team(self):
        return self.season.teams[self.team_id]

    @property
    def team_meta(self):
        return self.season.teams_meta[self.team_id]

    @property
    def conference(self):
        return self.season.team_conf[self.team_id]

    def team_name(self, team_id):
        return self.season.teams_meta[team_id]["name"]

    def summary(self):
        rec = self.season.records[self.team_id]
        srs = self.season.srs or {}
        rank = None
        if srs:
            rank = sorted(srs, key=lambda t: -srs[t]).index(self.team_id) + 1
        conf_members = sorted(self.season.membership[self.conference], key=self.season._seed_key)
        return {
            "season": self.season.season, "phase": self.phase,
            "record": f"{rec.w}-{rec.l}", "conf_record": f"{rec.cw}-{rec.cl}",
            "conf_place": conf_members.index(self.team_id) + 1, "conf_size": len(conf_members),
            "srs": round(srs.get(self.team_id, 0.0), 1), "srs_rank": rank,
            "prestige": self.prestige.get(self.team_id), "poll_rank": self.media.rank(self.team_id),
            "rounds_played": self.season.next_round, "rounds_total": len(self.season.round_ids),
        }
