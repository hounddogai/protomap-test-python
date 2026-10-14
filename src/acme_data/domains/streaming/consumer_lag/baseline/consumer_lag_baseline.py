"""Consumer lag baselines: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsumerLagBaselineStatus(StrEnum):
    """Where a consumer lag baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConsumerLagBaseline:
    """One consumer lag baseline, with what the planners need to act on it."""

    code: str
    title: str
    drift: float
    score: float
    approved: bool
    weight: float
    region: str
    owner_team: str
    country: str
    revision: int
    status: ConsumerLagBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagBaselineStatus) -> bool:
        match self.status:
            case ConsumerLagBaselineStatus.OPEN:
                match next_:
                    case ConsumerLagBaselineStatus.RESOLVED:
                        return True
                return False
            case ConsumerLagBaselineStatus.IN_REVIEW:
                match next_:
                    case ConsumerLagBaselineStatus.RESOLVED | ConsumerLagBaselineStatus.ARCHIVED:
                        return True
                return False
            case ConsumerLagBaselineStatus.RESOLVED:
                match next_:
                    case ConsumerLagBaselineStatus.REOPENED | ConsumerLagBaselineStatus.ARCHIVED:
                        return True
                return False
            case ConsumerLagBaselineStatus.REOPENED:
                return next_ == ConsumerLagBaselineStatus.ARCHIVED
        return False

    def move_to(self, next_: ConsumerLagBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'consumer lag baseline'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.drift - self.weight, 2)

    def copy(self) -> ConsumerLagBaseline:
        return ConsumerLagBaseline(
            code=self.code,
            title=self.title,
            drift=self.drift,
            score=self.score,
            approved=self.approved,
            weight=self.weight,
            region=self.region,
            owner_team=self.owner_team,
            country=self.country,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_consumer_lag_baseline(code: str, title: str) -> ConsumerLagBaseline:
    """Starts a consumer lag baseline in status open."""
    return ConsumerLagBaseline(
        code=code,
        title=title,
        drift=0.0,
        score=0.0,
        approved=False,
        weight=0.0,
        region="",
        owner_team="",
        country="",
        revision=0,
        status=ConsumerLagBaselineStatus.OPEN,
    )


class ConsumerLagBaselineRule(Protocol):
    """A rule a consumer lag baseline must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagBaseline) -> list[str]: ...


@dataclass
class ConsumerLagBaselineRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagBaselineCodeLengthRule:
    max_length: int

    def check(self, item: ConsumerLagBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagBaselineCodePrefixRule:
    prefix: str

    def check(self, item: ConsumerLagBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsumerLagBaselineRequiredOwnerTeamRule:
    message: str

    def check(self, item: ConsumerLagBaseline) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagBaselineTitleLengthRule:
    max_length: int

    def check(self, item: ConsumerLagBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagBaselineValidator:
    """Runs every rule of a consumer lag baseline."""

    rules: list[ConsumerLagBaselineRule]

    def validate(self, item: ConsumerLagBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_baseline_validator() -> ConsumerLagBaselineValidator:
    return ConsumerLagBaselineValidator(
        rules=[ConsumerLagBaselineRequiredCodeRule(message="consumer lag baseline needs a value"), ConsumerLagBaselineCodeLengthRule(max_length=80), ConsumerLagBaselineCodePrefixRule(prefix="X"), ConsumerLagBaselineRequiredOwnerTeamRule(message="consumer lag baseline needs an entry"), ConsumerLagBaselineTitleLengthRule(max_length=64)],
    )


class ConsumerLagBaselineStep(Protocol):
    """One step of the consumer lag baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagBaseline, value: float) -> float: ...


@dataclass
class TieredConsumerLagBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapConsumerLagBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ConsumerLagBaselineRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: ConsumerLagBaseline, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class PercentConsumerLagBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsumerLagBaselineEngine:
    """Runs the consumer lag baseline steps in order and keeps a trace of each."""

    steps: list[ConsumerLagBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConsumerLagBaseline) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[ConsumerLagBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_consumer_lag_baseline_engine() -> ConsumerLagBaselineEngine:
    return ConsumerLagBaselineEngine(
        steps=[TieredConsumerLagBaselineAdjuster(bounds=[167.0, 3458.0, 8758.0, 9072.0], rates=[0.83, 1.0, 0.82, 1.16]), CapConsumerLagBaselineAdjuster(cap=39717.0), ConsumerLagBaselineRevisionOffsetAdjuster(weight=0.6), PercentConsumerLagBaselineAdjuster(percent=-17.3)],
        trace=[],
        floor=2.2,
        ceiling=93694.7,
    )


@dataclass
class ConsumerLagBaselineReport:
    """Totals of consumer lag baselines by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_consumer_lag_baseline_report(
    title: str,
    items: list[ConsumerLagBaseline],
    clock: Clock,
) -> ConsumerLagBaselineReport:
    groups: dict[str, list[ConsumerLagBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsumerLagBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return ConsumerLagBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_consumer_lag_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consumer-lag-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_consumer_lag_baseline(score: float) -> str:
    """Names the band a consumer lag baseline score falls in."""
    if score < 28.9:
        return "elevated"
    if score < 34.0:
        return "medium"
    if score < 42.1:
        return "watch"
    if score < 86.4:
        return "critical"
    return "ok"
