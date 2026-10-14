"""Audit variances: the record, its validation rules, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.profile.global_retention_cycle import GlobalRetentionCycle
from acme_data.domains.governance.retention.profile.primary_retention_window import primary_retention_window_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AuditVarianceStatus(StrEnum):
    """Where a audit variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AuditVariance:
    """A audit variance. Its code is unique within a tenant."""

    code: str
    label: str
    feature_name: str
    country: str
    retries: int
    rate: float
    capacity: int
    status: AuditVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AuditVarianceStatus) -> bool:
        match self.status:
            case AuditVarianceStatus.DRAFT:
                match next_:
                    case AuditVarianceStatus.SUSPENDED | AuditVarianceStatus.CLOSED:
                        return True
                return False
            case AuditVarianceStatus.PENDING:
                match next_:
                    case AuditVarianceStatus.SUSPENDED:
                        return True
                return False
            case AuditVarianceStatus.ACTIVE:
                return next_ == AuditVarianceStatus.SUSPENDED or next_ == AuditVarianceStatus.CLOSED
            case AuditVarianceStatus.SUSPENDED:
                match next_:
                    case AuditVarianceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_value(self) -> float:
        return round(float(self.retries) - float(self.capacity), 2)

    def copy(self) -> AuditVariance:
        return AuditVariance(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            country=self.country,
            retries=self.retries,
            rate=self.rate,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_audit_variance(code: str, label: str) -> AuditVariance:
    """Starts a audit variance in status draft."""
    return AuditVariance(
        code=code,
        label=label,
        feature_name="",
        country="",
        retries=0,
        rate=0.0,
        capacity=0,
        status=AuditVarianceStatus.DRAFT,
    )


class AuditVarianceRule(Protocol):
    """A rule a audit variance must pass. Check returns its problems, or none."""

    def check(self, item: AuditVariance) -> list[str]: ...


@dataclass
class AuditVarianceCountryLengthRule:
    max_length: int

    def check(self, item: AuditVariance) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditVarianceRequiredFeatureNameRule:
    message: str

    def check(self, item: AuditVariance) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditVarianceCodeLengthRule:
    max_length: int

    def check(self, item: AuditVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditVarianceRequiredCountryRule:
    message: str

    def check(self, item: AuditVariance) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditVarianceFeatureNameLengthRule:
    max_length: int

    def check(self, item: AuditVariance) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditVarianceRequiredCodeRule:
    message: str

    def check(self, item: AuditVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditVarianceValidator:
    """Runs every rule of a audit variance."""

    rules: list[AuditVarianceRule]

    def validate(self, item: AuditVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_variance_validator() -> AuditVarianceValidator:
    return AuditVarianceValidator(
        rules=[AuditVarianceCountryLengthRule(max_length=64), AuditVarianceRequiredFeatureNameRule(message="audit variance needs a value"), AuditVarianceCodeLengthRule(max_length=3600), AuditVarianceRequiredCountryRule(message="audit variance needs an entry"), AuditVarianceFeatureNameLengthRule(max_length=80), AuditVarianceRequiredCodeRule(message="audit variance needs this field")],
    )


class AuditVarianceFactor(Protocol):
    """One step of the audit variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditVariance, value: float) -> float: ...


@dataclass
class RoundingAuditVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AuditVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentAuditVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AuditVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAuditVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AuditVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAuditVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AuditVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AuditVarianceEngine:
    """Runs the audit variance steps in order and keeps a trace of each."""

    steps: list[AuditVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AuditVariance) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[AuditVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_audit_variance_engine() -> AuditVarianceEngine:
    return AuditVarianceEngine(
        steps=[RoundingAuditVarianceAdjuster(step=1.0), PercentAuditVarianceAdjuster(percent=-8.6), MinimumAuditVarianceAdjuster(minimum=25.3), TieredAuditVarianceAdjuster(bounds=[260.0, 294.0], rates=[1.01, 1.14])],
        trace=[],
        floor=2.2,
        ceiling=82588.8,
    )


@dataclass
class AuditVarianceReport:
    """Totals of audit variances by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_audit_variance_report(title: str, items: list[AuditVariance], clock: Clock) -> AuditVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return AuditVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_audit_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def audit_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def audit_variance_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_global_retention_cycles_for_variance(items: list[GlobalRetentionCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_audit_variances_from_cycle(items: list[GlobalRetentionCycle]) -> list[AuditVariance]:
    out: list[AuditVariance] = []
    for item in items:
        derived = new_audit_variance(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_audit_variance(item: AuditVariance) -> float:
    return primary_retention_window_weight(5, True)
