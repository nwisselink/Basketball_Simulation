"""How much the user manages, and how good the other programs are."""
from basketball_sim.simulation.league import names as league_names
from basketball_sim.simulation.career.training import DEVELOPMENT
from basketball_sim.simulation.league.season import ENGINES
from basketball_sim.simulation.recruiting.nil import MODES

PRESETS = {
    "Simple": {"auto_recruiting": True, "nil": "off", "future_classes": 0, "engine": "simple",
               "development": "simple"},
    "Standard": {"auto_recruiting": False, "nil": "auto", "future_classes": 0, "engine": "simple",
                 "development": "auto"},
    "Advanced": {"auto_recruiting": False, "nil": "manual", "future_classes": 2, "engine": "mine",
                 "development": "manual"},
}


class OptionsMixin:
    """Part of Career."""

    # -----------------------
    # How much the user manages
    # -----------------------
    @staticmethod
    def _check_options(nil, future_classes, engine, development):
        if nil not in MODES:
            raise ValueError(f"nil must be one of {', '.join(MODES)}")
        if future_classes not in (0, 1, 2):
            raise ValueError("future_classes must be 0, 1 or 2")
        if engine not in ENGINES:
            raise ValueError(f"engine must be one of {', '.join(ENGINES)}")
        if development not in DEVELOPMENT:
            raise ValueError(f"development must be one of {', '.join(DEVELOPMENT)}")

    @property
    def options(self):
        return {"auto_recruiting": self.auto_recruiting, "nil": self.nil_mode, "future_classes": self.future_classes,
                "engine": self.engine_mode, "development": self.development}

    @property
    def preset(self):
        return next((name for name, o in PRESETS.items() if o == self.options), "Custom")

    def set_options(self, auto_recruiting=None, nil=None, future_classes=None, engine=None, development=None):
        """Change any time. During the offseason, new later classes start with the next season.
        A new engine counts from the next game; one being coached live finishes as it started. Detailed
        development starts with the next week of practice."""
        nil = self.nil_mode if nil is None else nil
        future_classes = self.future_classes if future_classes is None else int(future_classes)
        engine = self.engine_mode if engine is None else engine
        development = self.development if development is None else development
        self._check_options(nil, future_classes, engine, development)

        self.engine_mode = self.season.engine_mode = engine
        self.development = development
        self._link_training()
        self.future_classes = future_classes
        self.future = {k: rec for k, rec in (self.future or {}).items() if k <= future_classes}
        if self.recruits and self.phase in ("regular_season", "postseason"):
            for k in range(1, future_classes + 1):
                if k not in self.future:
                    self.future[k] = self._new_class(k)
            self._link_classes()

        if nil != self.nil_mode:
            was_on, self.nil_mode = self.nil_mode != "off", nil
            if nil == "off":
                self.nil, self.retention, self.nil_offers = None, {}, {}
                self._interest_cache = {}
                if self.recruits:
                    self.recruits.nil, self.recruits.nil_offers, self.recruits.nil_deals = None, {}, {}
            elif not was_on:
                self._open_nil_market()
        self.set_auto_recruiting(self.auto_recruiting if auto_recruiting is None else auto_recruiting)

    def set_hide_ratings(self, on):
        """Hide overall, potential and every other rating of the players on every team, the user's too.
        Only what is shown changes, not how anybody plays. Scouting recruits then tells if they are
        above or below the average of their class at the same star level."""
        self.hide_ratings = self.scouts.fog = bool(on)
        self.save()

    def set_names(self, names):
        """Call every school, conference and the league something else (names.load()). Only names and
        colors change. News that was already written keeps the old names."""
        self.names = names
        league_names.apply(self.season, names)
        self.save()

    def set_opponents(self, level=None, power=None, recruiting=None):
        """How good every other program is (difficulty.py). Counts from the next game and the next
        week of recruiting; a game being coached live finishes as it started."""
        self.opponents.set(level, power, recruiting)
        self._opponents_changed()

    def set_opponent_extra(self, who, power=0.0, recruiting=0):
        """The same for one team or conference, on top of the number for everyone. Both 0: none."""
        self.opponents.set_extra(who, power, recruiting)
        self._opponents_changed()

    def _opponents_changed(self):
        self.season.__dict__.pop("_computer", None)
        self._interest_cache = {}
        for rec in self.classes:
            rec.boost = self.opponents.recruiting_values(self.season.teams)
        self.save()
