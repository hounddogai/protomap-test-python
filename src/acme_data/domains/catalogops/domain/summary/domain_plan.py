"""Domain plans: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DomainPlanStatus(StrEnum):
    """Where a domain plan is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DomainPlan:
    """A domain plan. Its code is unique within a tenant."""

    code: str
    name: str
    sequence: int
    timezone: str
    amount: float
    checksum: str
    channel: str
    schema_version: int
    status: DomainPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainPlanStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DomainPlanStatus) -> bool:
        match self.status:
            case DomainPlanStatus.REQUESTED:
                return next_ == DomainPlanStatus.REVOKED
            case DomainPlanStatus.GRANTED:
                return next_ == DomainPlanStatus.REVOKED
            case DomainPlanStatus.REVOKED:
                return next_ == DomainPlanStatus.EXPIRED
        return False

    def move_to(self, next_: DomainPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_exposure(self) -> float:
        return round(float(self.schema_version) + self.amount, 2)

    def copy(self) -> DomainPlan:
        return DomainPlan(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            timezone=self.timezone,
            amount=self.amount,
            checksum=self.checksum,
            channel=self.channel,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_domain_plan(code: str, name: str) -> DomainPlan:
    """Starts a domain plan in status requested."""
    return DomainPlan(
        code=code,
        name=name,
        sequence=0,
        timezone="",
        amount=0.0,
        checksum="",
        channel="",
        schema_version=0,
        status=DomainPlanStatus.REQUESTED,
    )


class DomainPlanRule(Protocol):
    """A rule a domain plan must pass. Check returns its problems, or none."""

    def check(self, item: DomainPlan) -> list[str]: ...


@dataclass
class DomainPlanAmountRangeRule:
    min: float
    max: float

    def check(self, item: DomainPlan) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class DomainPlanSequenceRangeRule:
    min: int
    max: int

    def check(self, item: DomainPlan) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class DomainPlanNameLengthRule:
    max_length: int

    def check(self, item: DomainPlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainPlanTimezoneLengthRule:
    max_length: int

    def check(self, item: DomainPlan) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainPlanCodePrefixRule:
    prefix: str

    def check(self, item: DomainPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DomainPlanValidator:
    """Runs every rule of a domain plan."""

    rules: list[DomainPlanRule]

    def validate(self, item: DomainPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_plan_validator() -> DomainPlanValidator:
    return DomainPlanValidator(
        rules=[DomainPlanAmountRangeRule(min=5.0, max=3199.5), DomainPlanSequenceRangeRule(min=80, max=86400), DomainPlanNameLengthRule(max_length=1000), DomainPlanTimezoneLengthRule(max_length=255), DomainPlanCodePrefixRule(prefix="Q")],
    )


class DomainPlanStep(Protocol):
    """One step of the domain plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainPlan, value: float) -> float: ...


@dataclass
class ChannelDomainPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: DomainPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumDomainPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DomainPlanSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: DomainPlan, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class TieredDomainPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDomainPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DomainPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDomainPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DomainPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DomainPlanEngine:
    """Runs the domain plan steps in order and keeps a trace of each."""

    steps: list[DomainPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DomainPlan) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[DomainPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_domain_plan_engine() -> DomainPlanEngine:
    return DomainPlanEngine(
        steps=[ChannelDomainPlanAdjuster(factors={"east": 1.05}), MinimumDomainPlanAdjuster(minimum=4.6), DomainPlanSchemaVersionOffsetAdjuster(weight=1.24), TieredDomainPlanAdjuster(bounds=[36.0, 3284.0], rates=[0.86, 0.89]), CapDomainPlanAdjuster(cap=15135.0), RoundingDomainPlanAdjuster(step=0.05)],
        trace=[],
        floor=0.5,
        ceiling=11612.4,
    )


@dataclass
class DomainPlanView:
    """How screens and exports show a domain plan."""

    code: str
    name: str
    sequence_text: str
    timezone: str
    amount_text: str
    checksum_text: str
    channel_text: str
    schema_version: str
    status_label: str


def to_domain_plan_view(item: DomainPlan) -> DomainPlanView:
    return DomainPlanView(
        code=truncate(item.code, 64),
        name=truncate(item.name, 64),
        sequence_text=str(item.sequence),
        timezone=item.timezone,
        amount_text=format(item.amount, ".2f"),
        checksum_text=truncate(item.checksum, 120),
        channel_text=item.channel,
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_domain_plan_views(items: list[DomainPlan]) -> list[DomainPlanView]:
    views: list[DomainPlanView] = []
    for item in items:
        views.append(to_domain_plan_view(item))
    return views


def sum_domain_plan_view(view: DomainPlanView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_amount = float(view.amount_text)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_sequence) + parsed_amount + float(parsed_schema_version)


@dataclass
class DomainPlanReport:
    """Totals of domain plans by channel."""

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


def build_domain_plan_report(title: str, items: list[DomainPlan], clock: Clock) -> DomainPlanReport:
    groups: dict[str, list[DomainPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DomainPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return DomainPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def domain_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def domain_plan_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_domain_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
