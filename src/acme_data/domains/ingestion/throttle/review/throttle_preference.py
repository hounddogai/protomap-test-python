"""Throttle preferences: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ThrottlePreferenceStatus(StrEnum):
    """Where a throttle preference is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ThrottlePreference:
    """One throttle preference, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    score: float
    threshold: float
    description: str
    ceiling: float
    active: bool
    status: ThrottlePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottlePreferenceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ThrottlePreferenceStatus) -> bool:
        match self.status:
            case ThrottlePreferenceStatus.PROPOSED:
                return next_ == ThrottlePreferenceStatus.REJECTED or next_ == ThrottlePreferenceStatus.WITHDRAWN
            case ThrottlePreferenceStatus.APPROVED:
                return next_ == ThrottlePreferenceStatus.REJECTED
            case ThrottlePreferenceStatus.REJECTED:
                return next_ == ThrottlePreferenceStatus.WITHDRAWN
        return False

    def move_to(self, next_: ThrottlePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_value(self) -> float:
        return round(self.ceiling + self.threshold, 2)

    def copy(self) -> ThrottlePreference:
        return ThrottlePreference(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            score=self.score,
            threshold=self.threshold,
            description=self.description,
            ceiling=self.ceiling,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_throttle_preference(code: str, name: str) -> ThrottlePreference:
    """Starts a throttle preference in status proposed."""
    return ThrottlePreference(
        code=code,
        name=name,
        pinned=False,
        score=0.0,
        threshold=0.0,
        description="",
        ceiling=0.0,
        active=False,
        status=ThrottlePreferenceStatus.PROPOSED,
    )


class ThrottlePreferenceRule(Protocol):
    """A rule a throttle preference must pass. Check returns its problems, or none."""

    def check(self, item: ThrottlePreference) -> list[str]: ...


@dataclass
class ThrottlePreferenceCodeLengthRule:
    max_length: int

    def check(self, item: ThrottlePreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottlePreferenceRequiredDescriptionRule:
    message: str

    def check(self, item: ThrottlePreference) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottlePreferenceNameLengthRule:
    max_length: int

    def check(self, item: ThrottlePreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottlePreferenceRequiredCodeRule:
    message: str

    def check(self, item: ThrottlePreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottlePreferenceRequiredNameRule:
    message: str

    def check(self, item: ThrottlePreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottlePreferenceValidator:
    """Runs every rule of a throttle preference."""

    rules: list[ThrottlePreferenceRule]

    def validate(self, item: ThrottlePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ThrottlePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottlePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_preference_validator() -> ThrottlePreferenceValidator:
    return ThrottlePreferenceValidator(
        rules=[ThrottlePreferenceCodeLengthRule(max_length=32), ThrottlePreferenceRequiredDescriptionRule(message="throttle preference needs a value"), ThrottlePreferenceNameLengthRule(max_length=3600), ThrottlePreferenceRequiredCodeRule(message="throttle preference needs an entry"), ThrottlePreferenceRequiredNameRule(message="throttle preference needs an entry")],
    )


class ThrottlePreferenceFactor(Protocol):
    """One step of the throttle preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottlePreference, value: float) -> float: ...


@dataclass
class MinimumThrottlePreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottlePreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentThrottlePreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ThrottlePreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingThrottlePreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ThrottlePreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapThrottlePreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ThrottlePreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameThrottlePreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ThrottlePreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedThrottlePreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ThrottlePreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ThrottlePreferenceEngine:
    """Runs the throttle preference steps in order and keeps a trace of each."""

    steps: list[ThrottlePreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ThrottlePreference) -> float:
        current = item.effective_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottlePreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_throttle_preference_engine(flags: Registry) -> ThrottlePreferenceEngine:
    return ThrottlePreferenceEngine(
        steps=[MinimumThrottlePreferenceAdjuster(minimum=35.9), PercentThrottlePreferenceAdjuster(percent=13.5), RoundingThrottlePreferenceAdjuster(step=0.5), CapThrottlePreferenceAdjuster(cap=931.0), NameThrottlePreferenceAdjuster(factors={"online": 1.16, "central": 1.39, "west": 1.07}), FlaggedThrottlePreferenceAdjuster(flags=flags, flag="throttle-preference-weighted", percent=7.0)],
        trace=[],
        floor=2.6,
        ceiling=78055.6,
    )


@dataclass
class ThrottlePreferenceView:
    """How screens and exports show a throttle preference."""

    code: str
    name_text: str
    pinned: str
    score: str
    threshold: str
    description: str
    ceiling: str
    active_text: str
    status_label: str


def to_throttle_preference_view(item: ThrottlePreference) -> ThrottlePreferenceView:
    return ThrottlePreferenceView(
        code=item.code,
        name_text=item.name,
        pinned=f"{item.pinned}",
        score=format(item.score, ".2f"),
        threshold=format(item.threshold, ".2f"),
        description=item.description,
        ceiling=format(item.ceiling, ".2f"),
        active_text=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_throttle_preference_views(items: list[ThrottlePreference]) -> list[ThrottlePreferenceView]:
    views: list[ThrottlePreferenceView] = []
    for item in items:
        views.append(to_throttle_preference_view(item))
    return views


def sum_throttle_preference_view(view: ThrottlePreferenceView) -> float:
    parsed_score = float(view.score)
    parsed_threshold = float(view.threshold)
    parsed_ceiling = float(view.ceiling)
    return parsed_score + parsed_threshold + parsed_ceiling


@dataclass
class ThrottlePreferenceReport:
    """Totals of throttle preferences by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_throttle_preference_report(
    title: str,
    items: list[ThrottlePreference],
    clock: Clock,
) -> ThrottlePreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return ThrottlePreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def throttle_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 3.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_throttle_preference(score: float) -> str:
    """Names the band a throttle preference score falls in."""
    if score < 61.0:
        return "critical"
    if score < 74.4:
        return "ok"
    if score < 91.7:
        return "medium"
    if score < 96.6:
        return "low"
    return "minimal"


def normalize_throttle_preference_code(code: str) -> str:
    """Puts a throttle preference code in its canonical TP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TP-"):
        return clean
    return f"TP-{clean.replace(' ', '-')}"


def throttle_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6999.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6999.0:
            break
        spent += amount
        accepted += 1
    return accepted
