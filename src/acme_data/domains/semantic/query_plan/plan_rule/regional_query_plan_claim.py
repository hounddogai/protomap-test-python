"""Regional query plan claims: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalQueryPlanClaimStatus(StrEnum):
    """Where a regional query plan claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalQueryPlanClaim:
    """A regional query plan claim as the query plan team keeps it."""

    code: str
    label: str
    ends_at: int
    row_count: int
    watermark: int
    tags: list[str]
    freshness_hours: int
    window_days: int
    summary: str
    column: str
    status: RegionalQueryPlanClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalQueryPlanClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalQueryPlanClaimStatus) -> bool:
        match self.status:
            case RegionalQueryPlanClaimStatus.IDLE:
                return next_ == RegionalQueryPlanClaimStatus.DRAINING
            case RegionalQueryPlanClaimStatus.WARMING:
                return next_ == RegionalQueryPlanClaimStatus.DRAINING or next_ == RegionalQueryPlanClaimStatus.STOPPED
            case RegionalQueryPlanClaimStatus.READY:
                return next_ == RegionalQueryPlanClaimStatus.DRAINING
            case RegionalQueryPlanClaimStatus.DRAINING:
                match next_:
                    case RegionalQueryPlanClaimStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalQueryPlanClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional query plan claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(float(self.row_count) + float(self.window_days), 2)

    def copy(self) -> RegionalQueryPlanClaim:
        return RegionalQueryPlanClaim(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            row_count=self.row_count,
            watermark=self.watermark,
            tags=self.tags,
            freshness_hours=self.freshness_hours,
            window_days=self.window_days,
            summary=self.summary,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_query_plan_claim(code: str, label: str) -> RegionalQueryPlanClaim:
    """Starts a regional query plan claim in status idle."""
    return RegionalQueryPlanClaim(
        code=code,
        label=label,
        ends_at=0,
        row_count=0,
        watermark=0,
        tags=[],
        freshness_hours=0,
        window_days=0,
        summary="",
        column="",
        status=RegionalQueryPlanClaimStatus.IDLE,
    )


class RegionalQueryPlanClaimRule(Protocol):
    """A rule a regional query plan claim must pass. Check returns its problems, or none."""

    def check(self, item: RegionalQueryPlanClaim) -> list[str]: ...


@dataclass
class RegionalQueryPlanClaimRowCountRangeRule:
    min: int
    max: int

    def check(self, item: RegionalQueryPlanClaim) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class RegionalQueryPlanClaimAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: RegionalQueryPlanClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is below minimum"]
        return []


@dataclass
class RegionalQueryPlanClaimFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: RegionalQueryPlanClaim) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class RegionalQueryPlanClaimCodePrefixRule:
    prefix: str

    def check(self, item: RegionalQueryPlanClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalQueryPlanClaimValidator:
    """Runs every rule of a regional query plan claim."""

    rules: list[RegionalQueryPlanClaimRule]

    def validate(self, item: RegionalQueryPlanClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalQueryPlanClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalQueryPlanClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_query_plan_claim_validator() -> RegionalQueryPlanClaimValidator:
    return RegionalQueryPlanClaimValidator(
        rules=[RegionalQueryPlanClaimRowCountRangeRule(min=64, max=1000), RegionalQueryPlanClaimAllowedSummaryRule(allowed=["default", "pending", "adaptive"]), RegionalQueryPlanClaimFreshnessHoursRangeRule(min=32, max=64), RegionalQueryPlanClaimCodePrefixRule(prefix="REF")],
    )


class RegionalQueryPlanClaimFactor(Protocol):
    """One step of the regional query plan claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalQueryPlanClaim, value: float) -> float: ...


@dataclass
class MinimumRegionalQueryPlanClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalQueryPlanClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalQueryPlanClaimFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: RegionalQueryPlanClaim, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class LabelRegionalQueryPlanClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RegionalQueryPlanClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRegionalQueryPlanClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalQueryPlanClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalQueryPlanClaimEngine:
    """Runs the regional query plan claim steps in order and keeps a trace of each."""

    steps: list[RegionalQueryPlanClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalQueryPlanClaim) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalQueryPlanClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_query_plan_claim_engine(flags: Registry) -> RegionalQueryPlanClaimEngine:
    return RegionalQueryPlanClaimEngine(
        steps=[MinimumRegionalQueryPlanClaimAdjuster(minimum=11.7), RegionalQueryPlanClaimFreshnessHoursOffsetAdjuster(weight=0.88), LabelRegionalQueryPlanClaimAdjuster(factors={"retail": 1.21, "south": 0.93}), FlaggedRegionalQueryPlanClaimAdjuster(flags=flags, flag="regional-query-plan-claim-batched", percent=-4.0)],
        trace=[],
        floor=4.4,
        ceiling=21892.7,
    )


def regional_query_plan_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_regional_query_plan_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-query-plan-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_query_plan_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
