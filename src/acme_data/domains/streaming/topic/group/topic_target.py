"""Topic targets: the record, its validation rules, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.claim.schema_claim import SchemaClaim
from acme_data.domains.streaming.schema.claim.schema_record import normalize_schema_record_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TopicTargetStatus(StrEnum):
    """Where a topic target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TopicTarget:
    """One topic target, with what the planners need to act on it."""

    code: str
    name: str
    budget: float
    segment: str
    version: int
    feature_name: str
    expires_at: int
    floor_value: float
    status: TopicTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TopicTargetStatus) -> bool:
        match self.status:
            case TopicTargetStatus.PROPOSED:
                match next_:
                    case TopicTargetStatus.APPROVED | TopicTargetStatus.WITHDRAWN:
                        return True
                return False
            case TopicTargetStatus.APPROVED:
                match next_:
                    case TopicTargetStatus.REJECTED | TopicTargetStatus.WITHDRAWN:
                        return True
                return False
            case TopicTargetStatus.REJECTED:
                return next_ == TopicTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: TopicTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'topic target'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.version) - self.floor_value, 2)

    def copy(self) -> TopicTarget:
        return TopicTarget(
            code=self.code,
            name=self.name,
            budget=self.budget,
            segment=self.segment,
            version=self.version,
            feature_name=self.feature_name,
            expires_at=self.expires_at,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_topic_target(code: str, name: str) -> TopicTarget:
    """Starts a topic target in status proposed."""
    return TopicTarget(
        code=code,
        name=name,
        budget=0.0,
        segment="",
        version=0,
        feature_name="",
        expires_at=0,
        floor_value=0.0,
        status=TopicTargetStatus.PROPOSED,
    )


class TopicTargetRule(Protocol):
    """A rule a topic target must pass. Check returns its problems, or none."""

    def check(self, item: TopicTarget) -> list[str]: ...


@dataclass
class TopicTargetRequiredSegmentRule:
    message: str

    def check(self, item: TopicTarget) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicTargetRequiredCodeRule:
    message: str

    def check(self, item: TopicTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicTargetBudgetRangeRule:
    min: float
    max: float

    def check(self, item: TopicTarget) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class TopicTargetValidator:
    """Runs every rule of a topic target."""

    rules: list[TopicTargetRule]

    def validate(self, item: TopicTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_target_validator() -> TopicTargetValidator:
    return TopicTargetValidator(
        rules=[TopicTargetRequiredSegmentRule(message="topic target needs an entry"), TopicTargetRequiredCodeRule(message="topic target needs this field"), TopicTargetBudgetRangeRule(min=8.7, max=4471.5)],
    )


class TopicTargetStep(Protocol):
    """One step of the topic target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicTarget, value: float) -> float: ...


@dataclass
class RoundingTopicTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapTopicTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TopicTargetBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: TopicTarget, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class FlaggedTopicTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TopicTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTopicTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentTopicTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: TopicTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TopicTargetEngine:
    """Runs the topic target steps in order and keeps a trace of each."""

    steps: list[TopicTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TopicTarget) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_topic_target_engine(flags: Registry) -> TopicTargetEngine:
    return TopicTargetEngine(
        steps=[RoundingTopicTargetAdjuster(step=5.0), CapTopicTargetAdjuster(cap=39305.0), TopicTargetBudgetOffsetAdjuster(weight=1.09), FlaggedTopicTargetAdjuster(flags=flags, flag="topic-target-manual", percent=-8.6), TieredTopicTargetAdjuster(bounds=[4140.0, 7694.0], rates=[1.03, 1.01]), SegmentTopicTargetAdjuster(factors={"central": 1.33})],
        trace=[],
        floor=4.1,
        ceiling=50675.1,
    )


@dataclass
class TopicTargetView:
    """How screens and exports show a topic target."""

    code: str
    name: str
    budget: str
    segment: str
    version_text: str
    feature_name: str
    expires_at: str
    floor_value: str
    status_label: str


def to_topic_target_view(item: TopicTarget) -> TopicTargetView:
    return TopicTargetView(
        code=item.code,
        name=item.name,
        budget=format(item.budget, ".2f"),
        segment=item.segment,
        version_text=str(item.version),
        feature_name=item.feature_name,
        expires_at=str(item.expires_at),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_topic_target_views(items: list[TopicTarget]) -> list[TopicTargetView]:
    views: list[TopicTargetView] = []
    for item in items:
        views.append(to_topic_target_view(item))
    return views


def sum_topic_target_view(view: TopicTargetView) -> float:
    parsed_budget = float(view.budget)
    parsed_version = int(view.version_text)
    parsed_expires_at = int(view.expires_at)
    return parsed_budget + float(parsed_version) + float(parsed_expires_at)


@dataclass
class TopicTargetReport:
    """Totals of topic targets by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_topic_target_report(title: str, items: list[TopicTarget], clock: Clock) -> TopicTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return TopicTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_topic_target_code(code: str) -> str:
    """Puts a topic target code in its canonical TT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TT-"):
        return clean
    return f"TT-{clean.replace(' ', '-')}"


def topic_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51480.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51480.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_schema_claims_for_target(items: list[SchemaClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_topic_targets_from_claim(items: list[SchemaClaim]) -> list[TopicTarget]:
    out: list[TopicTarget] = []
    for item in items:
        derived = new_topic_target(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_topic_target(item: TopicTarget) -> str:
    return normalize_schema_record_code(item.code)
