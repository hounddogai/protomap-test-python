"""Parameter claims: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ParameterClaimStatus(StrEnum):
    """Where a parameter claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ParameterClaim:
    """A parameter claim as the parameter team keeps it."""

    code: str
    label: str
    priority: int
    rate: float
    dataset_id: str
    limit: int
    owner_id: str
    feature_name: str
    discount: float
    region: str
    source: str
    status: ParameterClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ParameterClaimStatus) -> bool:
        match self.status:
            case ParameterClaimStatus.OPEN:
                match next_:
                    case ParameterClaimStatus.REOPENED:
                        return True
                return False
            case ParameterClaimStatus.IN_REVIEW:
                match next_:
                    case ParameterClaimStatus.RESOLVED:
                        return True
                return False
            case ParameterClaimStatus.RESOLVED:
                match next_:
                    case ParameterClaimStatus.REOPENED:
                        return True
                return False
            case ParameterClaimStatus.REOPENED:
                match next_:
                    case ParameterClaimStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'parameter claim'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.discount + self.rate, 2)

    def copy(self) -> ParameterClaim:
        return ParameterClaim(
            code=self.code,
            label=self.label,
            priority=self.priority,
            rate=self.rate,
            dataset_id=self.dataset_id,
            limit=self.limit,
            owner_id=self.owner_id,
            feature_name=self.feature_name,
            discount=self.discount,
            region=self.region,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_parameter_claim(code: str, label: str) -> ParameterClaim:
    """Starts a parameter claim in status open."""
    return ParameterClaim(
        code=code,
        label=label,
        priority=0,
        rate=0.0,
        dataset_id="",
        limit=0,
        owner_id="",
        feature_name="",
        discount=0.0,
        region="",
        source="",
        status=ParameterClaimStatus.OPEN,
    )


class ParameterClaimRule(Protocol):
    """A rule a parameter claim must pass. Check returns its problems, or none."""

    def check(self, item: ParameterClaim) -> list[str]: ...


@dataclass
class ParameterClaimLimitRangeRule:
    min: int
    max: int

    def check(self, item: ParameterClaim) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class ParameterClaimPriorityRangeRule:
    min: int
    max: int

    def check(self, item: ParameterClaim) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterClaimRateRangeRule:
    min: float
    max: float

    def check(self, item: ParameterClaim) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ParameterClaimDatasetIdLengthRule:
    max_length: int

    def check(self, item: ParameterClaim) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterClaimLabelLengthRule:
    max_length: int

    def check(self, item: ParameterClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterClaimValidator:
    """Runs every rule of a parameter claim."""

    rules: list[ParameterClaimRule]

    def validate(self, item: ParameterClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ParameterClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_claim_validator() -> ParameterClaimValidator:
    return ParameterClaimValidator(
        rules=[ParameterClaimLimitRangeRule(min=32, max=80), ParameterClaimPriorityRangeRule(min=80, max=255), ParameterClaimRateRangeRule(min=2.6, max=2346.1), ParameterClaimDatasetIdLengthRule(max_length=64), ParameterClaimLabelLengthRule(max_length=80)],
    )


class ParameterClaimModifier(Protocol):
    """One step of the parameter claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterClaim, value: float) -> float: ...


@dataclass
class TieredParameterClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ParameterClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingParameterClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ParameterClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapParameterClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ParameterClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ParameterClaimEngine:
    """Runs the parameter claim steps in order and keeps a trace of each."""

    steps: list[ParameterClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ParameterClaim) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[ParameterClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_parameter_claim_engine() -> ParameterClaimEngine:
    return ParameterClaimEngine(
        steps=[TieredParameterClaimAdjuster(bounds=[2331.0, 5264.0, 7426.0, 8744.0], rates=[0.9, 0.91, 0.81, 0.89]), RoundingParameterClaimAdjuster(step=0.05), CapParameterClaimAdjuster(cap=40872.0)],
        trace=[],
        floor=2.4,
        ceiling=6106.0,
    )


@dataclass
class ParameterClaimReport:
    """Totals of parameter claims by region."""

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


def build_parameter_claim_report(title: str, items: list[ParameterClaim], clock: Clock) -> ParameterClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return ParameterClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def parameter_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_parameter_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("parameter-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_parameter_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
