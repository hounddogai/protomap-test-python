"""Capped variant requests: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedVariantRequestStatus(StrEnum):
    """Where a capped variant request is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedVariantRequest:
    """A capped variant request. Its code is unique within a tenant."""

    code: str
    name: str
    grace_days: int
    category: str
    capacity: int
    threshold: float
    status: CappedVariantRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedVariantRequestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedVariantRequestStatus) -> bool:
        match self.status:
            case CappedVariantRequestStatus.REQUESTED:
                return next_ == CappedVariantRequestStatus.GRANTED
            case CappedVariantRequestStatus.GRANTED:
                return next_ == CappedVariantRequestStatus.EXPIRED
            case CappedVariantRequestStatus.REVOKED:
                return next_ == CappedVariantRequestStatus.EXPIRED
        return False

    def move_to(self, next_: CappedVariantRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped variant request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped variant request'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.capacity) - self.threshold, 2)

    def copy(self) -> CappedVariantRequest:
        return CappedVariantRequest(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            category=self.category,
            capacity=self.capacity,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_capped_variant_request(code: str, name: str) -> CappedVariantRequest:
    """Starts a capped variant request in status requested."""
    return CappedVariantRequest(
        code=code,
        name=name,
        grace_days=0,
        category="",
        capacity=0,
        threshold=0.0,
        status=CappedVariantRequestStatus.REQUESTED,
    )


class CappedVariantRequestRule(Protocol):
    """A rule a capped variant request must pass. Check returns its problems, or none."""

    def check(self, item: CappedVariantRequest) -> list[str]: ...


@dataclass
class CappedVariantRequestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedVariantRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class CappedVariantRequestCapacityRangeRule:
    min: int
    max: int

    def check(self, item: CappedVariantRequest) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class CappedVariantRequestRequiredCodeRule:
    message: str

    def check(self, item: CappedVariantRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedVariantRequestGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: CappedVariantRequest) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class CappedVariantRequestCodePrefixRule:
    prefix: str

    def check(self, item: CappedVariantRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedVariantRequestValidator:
    """Runs every rule of a capped variant request."""

    rules: list[CappedVariantRequestRule]

    def validate(self, item: CappedVariantRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedVariantRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedVariantRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_variant_request_validator() -> CappedVariantRequestValidator:
    return CappedVariantRequestValidator(
        rules=[CappedVariantRequestAllowedCodeRule(allowed=[]), CappedVariantRequestCapacityRangeRule(min=32, max=3600), CappedVariantRequestRequiredCodeRule(message="capped variant request needs this field"), CappedVariantRequestGraceDaysRangeRule(min=64, max=80), CappedVariantRequestCodePrefixRule(prefix="OPS")],
    )


class CappedVariantRequestAdjuster(Protocol):
    """One step of the capped variant request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedVariantRequest, value: float) -> float: ...


@dataclass
class PercentCappedVariantRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedVariantRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedVariantRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedVariantRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedVariantRequestThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: CappedVariantRequest, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class FlaggedCappedVariantRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedVariantRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedVariantRequestEngine:
    """Runs the capped variant request steps in order and keeps a trace of each."""

    steps: list[CappedVariantRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedVariantRequest) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedVariantRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_variant_request_engine(flags: Registry) -> CappedVariantRequestEngine:
    return CappedVariantRequestEngine(
        steps=[PercentCappedVariantRequestAdjuster(percent=19.1), RoundingCappedVariantRequestAdjuster(step=1.0), CappedVariantRequestThresholdOffsetAdjuster(weight=0.5), FlaggedCappedVariantRequestAdjuster(flags=flags, flag="capped-variant-request-tiered", percent=-3.8)],
        trace=[],
        floor=2.8,
        ceiling=88548.3,
    )


@dataclass
class CappedVariantRequestReport:
    """Totals of capped variant requests by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_capped_variant_request_report(
    title: str,
    items: list[CappedVariantRequest],
    clock: Clock,
) -> CappedVariantRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return CappedVariantRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_variant_request_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def capped_variant_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87480.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87480.0:
            break
        spent += amount
        accepted += 1
    return accepted
