"""Topic tiers: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TopicTierStatus(StrEnum):
    """Where a topic tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TopicTier:
    """The record of a topic tier and its current status."""

    code: str
    name: str
    ceiling: float
    watermark: int
    pinned: bool
    dataset_id: str
    description: str
    revision: int
    label: str
    status: TopicTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TopicTierStatus) -> bool:
        match self.status:
            case TopicTierStatus.OPEN:
                match next_:
                    case TopicTierStatus.RESOLVED | TopicTierStatus.REOPENED:
                        return True
                return False
            case TopicTierStatus.IN_REVIEW:
                match next_:
                    case TopicTierStatus.RESOLVED | TopicTierStatus.ARCHIVED:
                        return True
                return False
            case TopicTierStatus.RESOLVED:
                match next_:
                    case TopicTierStatus.REOPENED:
                        return True
                return False
            case TopicTierStatus.REOPENED:
                match next_:
                    case TopicTierStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_total(self) -> float:
        return round(float(self.watermark) - self.ceiling, 2)

    def copy(self) -> TopicTier:
        return TopicTier(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            watermark=self.watermark,
            pinned=self.pinned,
            dataset_id=self.dataset_id,
            description=self.description,
            revision=self.revision,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_topic_tier(code: str, name: str) -> TopicTier:
    """Starts a topic tier in status open."""
    return TopicTier(
        code=code,
        name=name,
        ceiling=0.0,
        watermark=0,
        pinned=False,
        dataset_id="",
        description="",
        revision=0,
        label="",
        status=TopicTierStatus.OPEN,
    )


class TopicTierRule(Protocol):
    """A rule a topic tier must pass. Check returns its problems, or none."""

    def check(self, item: TopicTier) -> list[str]: ...


@dataclass
class TopicTierCodeLengthRule:
    max_length: int

    def check(self, item: TopicTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicTierRequiredCodeRule:
    message: str

    def check(self, item: TopicTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicTierNameLengthRule:
    max_length: int

    def check(self, item: TopicTier) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicTierRequiredDatasetIdRule:
    message: str

    def check(self, item: TopicTier) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicTierDatasetIdLengthRule:
    max_length: int

    def check(self, item: TopicTier) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicTierValidator:
    """Runs every rule of a topic tier."""

    rules: list[TopicTierRule]

    def validate(self, item: TopicTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_tier_validator() -> TopicTierValidator:
    return TopicTierValidator(
        rules=[TopicTierCodeLengthRule(max_length=120), TopicTierRequiredCodeRule(message="topic tier needs a value"), TopicTierNameLengthRule(max_length=32), TopicTierRequiredDatasetIdRule(message="topic tier needs this field"), TopicTierDatasetIdLengthRule(max_length=16)],
    )


class TopicTierAdjuster(Protocol):
    """One step of the topic tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicTier, value: float) -> float: ...


@dataclass
class RoundingTopicTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameTopicTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TopicTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredTopicTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumTopicTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TopicTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TopicTierEngine:
    """Runs the topic tier steps in order and keeps a trace of each."""

    steps: list[TopicTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TopicTier) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_topic_tier_engine() -> TopicTierEngine:
    return TopicTierEngine(
        steps=[RoundingTopicTierAdjuster(step=5.0), NameTopicTierAdjuster(factors={"central": 0.79, "online": 1.3}), TieredTopicTierAdjuster(bounds=[4085.0, 4843.0, 9825.0], rates=[0.83, 1.13, 1.02]), MinimumTopicTierAdjuster(minimum=20.8)],
        trace=[],
        floor=3.8,
        ceiling=21706.7,
    )


@dataclass
class TopicTierView:
    """How screens and exports show a topic tier."""

    code: str
    name: str
    ceiling: str
    watermark_text: str
    pinned: str
    dataset_id: str
    description: str
    revision: str
    label_text: str
    status_label: str


def to_topic_tier_view(item: TopicTier) -> TopicTierView:
    return TopicTierView(
        code=item.code,
        name=item.name,
        ceiling=format(item.ceiling, ".2f"),
        watermark_text=str(item.watermark),
        pinned=f"{item.pinned}",
        dataset_id=truncate(item.dataset_id, 64),
        description=truncate(item.description, 80),
        revision=str(item.revision),
        label_text=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_topic_tier_views(items: list[TopicTier]) -> list[TopicTierView]:
    views: list[TopicTierView] = []
    for item in items:
        views.append(to_topic_tier_view(item))
    return views


def sum_topic_tier_view(view: TopicTierView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_watermark = int(view.watermark_text)
    parsed_revision = int(view.revision)
    return parsed_ceiling + float(parsed_watermark) + float(parsed_revision)


@dataclass
class TopicTierReport:
    """Totals of topic tiers by name."""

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


def build_topic_tier_report(title: str, items: list[TopicTier], clock: Clock) -> TopicTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return TopicTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def topic_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def topic_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51582.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51582.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_topic_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
