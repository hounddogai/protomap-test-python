"""Regional replay preferences: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalReplayPreferenceStatus(StrEnum):
    """Where a regional replay preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalReplayPreference:
    """The record of a regional replay preference and its current status."""

    code: str
    name: str
    expires_at: int
    job_id: str
    active: bool
    attempts: int
    visible: bool
    archived: bool
    status: RegionalReplayPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalReplayPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalReplayPreferenceStatus) -> bool:
        match self.status:
            case RegionalReplayPreferenceStatus.CREATED:
                return next_ == RegionalReplayPreferenceStatus.VALIDATED or next_ == RegionalReplayPreferenceStatus.RETIRED
            case RegionalReplayPreferenceStatus.VALIDATED:
                match next_:
                    case RegionalReplayPreferenceStatus.RETIRED:
                        return True
                return False
            case RegionalReplayPreferenceStatus.PUBLISHED:
                match next_:
                    case RegionalReplayPreferenceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalReplayPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional replay preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_load(self) -> float:
        return round(float(self.expires_at) + float(self.attempts), 2)

    def copy(self) -> RegionalReplayPreference:
        return RegionalReplayPreference(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            job_id=self.job_id,
            active=self.active,
            attempts=self.attempts,
            visible=self.visible,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_replay_preference(code: str, name: str) -> RegionalReplayPreference:
    """Starts a regional replay preference in status created."""
    return RegionalReplayPreference(
        code=code,
        name=name,
        expires_at=0,
        job_id="",
        active=False,
        attempts=0,
        visible=False,
        archived=False,
        status=RegionalReplayPreferenceStatus.CREATED,
    )


class RegionalReplayPreferenceRule(Protocol):
    """A rule a regional replay preference must pass. Check returns its problems, or none."""

    def check(self, item: RegionalReplayPreference) -> list[str]: ...


@dataclass
class RegionalReplayPreferenceAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RegionalReplayPreference) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalReplayPreferenceRequiredCodeRule:
    message: str

    def check(self, item: RegionalReplayPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalReplayPreferenceActiveGuardRule:
    limit: int

    def check(self, item: RegionalReplayPreference) -> list[str]:
        if item.active and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while active"]
        return []


@dataclass
class RegionalReplayPreferenceRequiredNameRule:
    message: str

    def check(self, item: RegionalReplayPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalReplayPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: RegionalReplayPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalReplayPreferenceNameLengthRule:
    max_length: int

    def check(self, item: RegionalReplayPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalReplayPreferenceValidator:
    """Runs every rule of a regional replay preference."""

    rules: list[RegionalReplayPreferenceRule]

    def validate(self, item: RegionalReplayPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalReplayPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalReplayPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_replay_preference_validator() -> RegionalReplayPreferenceValidator:
    return RegionalReplayPreferenceValidator(
        rules=[RegionalReplayPreferenceAttemptsRangeRule(min=32, max=3600), RegionalReplayPreferenceRequiredCodeRule(message="regional replay preference needs this field"), RegionalReplayPreferenceActiveGuardRule(limit=255), RegionalReplayPreferenceRequiredNameRule(message="regional replay preference needs this field"), RegionalReplayPreferenceCodeLengthRule(max_length=32), RegionalReplayPreferenceNameLengthRule(max_length=1000)],
    )


class RegionalReplayPreferenceStep(Protocol):
    """One step of the regional replay preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalReplayPreference, value: float) -> float: ...


@dataclass
class MinimumRegionalReplayPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalReplayPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRegionalReplayPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalReplayPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalReplayPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalReplayPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalReplayPreferenceExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: RegionalReplayPreference, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class FlaggedRegionalReplayPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalReplayPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalReplayPreferenceEngine:
    """Runs the regional replay preference steps in order and keeps a trace of each."""

    steps: list[RegionalReplayPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalReplayPreference) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalReplayPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_replay_preference_engine(flags: Registry) -> RegionalReplayPreferenceEngine:
    return RegionalReplayPreferenceEngine(
        steps=[MinimumRegionalReplayPreferenceAdjuster(minimum=22.2), PercentRegionalReplayPreferenceAdjuster(percent=18.8), CapRegionalReplayPreferenceAdjuster(cap=17884.0), RegionalReplayPreferenceExpiresAtOffsetAdjuster(weight=1.64), FlaggedRegionalReplayPreferenceAdjuster(flags=flags, flag="regional-replay-preference-weighted", percent=-0.7)],
        trace=[],
        floor=3.1,
        ceiling=58527.0,
    )


@dataclass
class RegionalReplayPreferenceView:
    """How screens and exports show a regional replay preference."""

    code: str
    name: str
    expires_at_text: str
    job_id: str
    active: str
    attempts: str
    visible: str
    archived_text: str
    status_label: str


def to_regional_replay_preference_view(item: RegionalReplayPreference) -> RegionalReplayPreferenceView:
    return RegionalReplayPreferenceView(
        code=item.code,
        name=item.name,
        expires_at_text=str(item.expires_at),
        job_id=item.job_id,
        active=f"{item.active}",
        attempts=str(item.attempts),
        visible=f"{item.visible}",
        archived_text=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_regional_replay_preference_views(
    items: list[RegionalReplayPreference],
) -> list[RegionalReplayPreferenceView]:
    views: list[RegionalReplayPreferenceView] = []
    for item in items:
        views.append(to_regional_replay_preference_view(item))
    return views


def sum_regional_replay_preference_view(view: RegionalReplayPreferenceView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_attempts = int(view.attempts)
    return float(parsed_expires_at) + float(parsed_attempts)


@dataclass
class RegionalReplayPreferenceReport:
    """Totals of regional replay preferences by name."""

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


def build_regional_replay_preference_report(
    title: str,
    items: list[RegionalReplayPreference],
    clock: Clock,
) -> RegionalReplayPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return RegionalReplayPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_regional_replay_preference_code(code: str) -> str:
    """Puts a regional replay preference code in its canonical RRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RRP-"):
        return clean
    return f"RRP-{clean.replace(' ', '-')}"


def classify_regional_replay_preference(score: float) -> str:
    """Names the band a regional replay preference score falls in."""
    if score < 9.2:
        return "medium"
    if score < 13.1:
        return "watch"
    if score < 44.4:
        return "minimal"
    if score < 55.1:
        return "elevated"
    return "ok"


def regional_replay_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
