"""Query plan preferences: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryPlanPreferenceStatus(StrEnum):
    """Where a query plan preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QueryPlanPreference:
    """One query plan preference, with what the planners need to act on it."""

    code: str
    title: str
    notes: str
    channel: str
    score: float
    archived: bool
    checksum: str
    dataset_id: str
    owner_team: str
    margin: float
    batch_size: int
    status: QueryPlanPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanPreferenceStatus) -> bool:
        match self.status:
            case QueryPlanPreferenceStatus.DRAFT:
                return next_ == QueryPlanPreferenceStatus.PENDING or next_ == QueryPlanPreferenceStatus.ACTIVE
            case QueryPlanPreferenceStatus.PENDING:
                match next_:
                    case QueryPlanPreferenceStatus.CLOSED:
                        return True
                return False
            case QueryPlanPreferenceStatus.ACTIVE:
                match next_:
                    case QueryPlanPreferenceStatus.SUSPENDED | QueryPlanPreferenceStatus.CLOSED:
                        return True
                return False
            case QueryPlanPreferenceStatus.SUSPENDED:
                match next_:
                    case QueryPlanPreferenceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(float(self.batch_size) * self.margin, 2)

    def copy(self) -> QueryPlanPreference:
        return QueryPlanPreference(
            code=self.code,
            title=self.title,
            notes=self.notes,
            channel=self.channel,
            score=self.score,
            archived=self.archived,
            checksum=self.checksum,
            dataset_id=self.dataset_id,
            owner_team=self.owner_team,
            margin=self.margin,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_query_plan_preference(code: str, title: str) -> QueryPlanPreference:
    """Starts a query plan preference in status draft."""
    return QueryPlanPreference(
        code=code,
        title=title,
        notes="",
        channel="",
        score=0.0,
        archived=False,
        checksum="",
        dataset_id="",
        owner_team="",
        margin=0.0,
        batch_size=0,
        status=QueryPlanPreferenceStatus.DRAFT,
    )


class QueryPlanPreferenceRule(Protocol):
    """A rule a query plan preference must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanPreference) -> list[str]: ...


@dataclass
class QueryPlanPreferenceRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: QueryPlanPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryPlanPreferenceAllowedTitleRule:
    allowed: list[str]

    def check(self, item: QueryPlanPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class QueryPlanPreferenceMarginRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanPreference) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanPreferenceRequiredNotesRule:
    message: str

    def check(self, item: QueryPlanPreference) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanPreferenceBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanPreference) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanPreferenceValidator:
    """Runs every rule of a query plan preference."""

    rules: list[QueryPlanPreferenceRule]

    def validate(self, item: QueryPlanPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_preference_validator() -> QueryPlanPreferenceValidator:
    return QueryPlanPreferenceValidator(
        rules=[QueryPlanPreferenceRequiredCodeRule(message="query plan preference needs a value"), QueryPlanPreferenceCodePrefixRule(prefix="REF"), QueryPlanPreferenceAllowedTitleRule(allowed=["batched"]), QueryPlanPreferenceMarginRangeRule(min=8.0, max=4582.7), QueryPlanPreferenceRequiredNotesRule(message="query plan preference needs an entry"), QueryPlanPreferenceBatchSizeRangeRule(min=64, max=255)],
    )


class QueryPlanPreferenceModifier(Protocol):
    """One step of the query plan preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanPreference, value: float) -> float: ...


@dataclass
class ChannelQueryPlanPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: QueryPlanPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class QueryPlanPreferenceBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: QueryPlanPreference, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class PercentQueryPlanPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumQueryPlanPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryPlanPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredQueryPlanPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryPlanPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class QueryPlanPreferenceEngine:
    """Runs the query plan preference steps in order and keeps a trace of each."""

    steps: list[QueryPlanPreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QueryPlanPreference) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryPlanPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_query_plan_preference_engine() -> QueryPlanPreferenceEngine:
    return QueryPlanPreferenceEngine(
        steps=[ChannelQueryPlanPreferenceAdjuster(factors={"north": 0.93, "south": 0.84}), QueryPlanPreferenceBatchSizeOffsetAdjuster(weight=1.76), PercentQueryPlanPreferenceAdjuster(percent=-5.5), MinimumQueryPlanPreferenceAdjuster(minimum=16.5), TieredQueryPlanPreferenceAdjuster(bounds=[1501.0, 7646.0, 9345.0, 9562.0], rates=[1.08, 1.02, 1.08, 1.19])],
        trace=[],
        floor=3.1,
        ceiling=65504.5,
    )


@dataclass
class QueryPlanPreferenceView:
    """How screens and exports show a query plan preference."""

    code_text: str
    title_text: str
    notes_text: str
    channel: str
    score: str
    archived: str
    checksum: str
    dataset_id_text: str
    owner_team: str
    margin: str
    batch_size_text: str
    status_label: str


def to_query_plan_preference_view(item: QueryPlanPreference) -> QueryPlanPreferenceView:
    return QueryPlanPreferenceView(
        code_text=item.code,
        title_text=item.title,
        notes_text=item.notes,
        channel=item.channel,
        score=format(item.score, ".2f"),
        archived=f"{item.archived}",
        checksum=item.checksum,
        dataset_id_text=truncate(item.dataset_id, 120),
        owner_team=item.owner_team,
        margin=format(item.margin, ".2f"),
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_preference_views(items: list[QueryPlanPreference]) -> list[QueryPlanPreferenceView]:
    views: list[QueryPlanPreferenceView] = []
    for item in items:
        views.append(to_query_plan_preference_view(item))
    return views


def sum_query_plan_preference_view(view: QueryPlanPreferenceView) -> float:
    parsed_score = float(view.score)
    parsed_margin = float(view.margin)
    parsed_batch_size = int(view.batch_size_text)
    return parsed_score + parsed_margin + float(parsed_batch_size)


@dataclass
class QueryPlanPreferenceReport:
    """Totals of query plan preferences by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_query_plan_preference_report(
    title: str,
    items: list[QueryPlanPreference],
    clock: Clock,
) -> QueryPlanPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return QueryPlanPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def query_plan_preference_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def query_plan_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
