"""Check run adjustments: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CheckRunAdjustmentStatus(StrEnum):
    """Where a check run adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CheckRunAdjustment:
    """A check run adjustment. Its code is unique within a tenant."""

    code: str
    title: str
    unit: str
    retries: int
    rate: float
    schema_version: int
    active: bool
    row_count: int
    model_id: str
    ceiling: float
    status: CheckRunAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CheckRunAdjustmentStatus) -> bool:
        match self.status:
            case CheckRunAdjustmentStatus.REQUESTED:
                return next_ == CheckRunAdjustmentStatus.REVOKED
            case CheckRunAdjustmentStatus.GRANTED:
                return next_ == CheckRunAdjustmentStatus.REVOKED or next_ == CheckRunAdjustmentStatus.EXPIRED
            case CheckRunAdjustmentStatus.REVOKED:
                match next_:
                    case CheckRunAdjustmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'check run adjustment'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.row_count) - float(self.schema_version), 2)

    def copy(self) -> CheckRunAdjustment:
        return CheckRunAdjustment(
            code=self.code,
            title=self.title,
            unit=self.unit,
            retries=self.retries,
            rate=self.rate,
            schema_version=self.schema_version,
            active=self.active,
            row_count=self.row_count,
            model_id=self.model_id,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_check_run_adjustment(code: str, title: str) -> CheckRunAdjustment:
    """Starts a check run adjustment in status requested."""
    return CheckRunAdjustment(
        code=code,
        title=title,
        unit="",
        retries=0,
        rate=0.0,
        schema_version=0,
        active=False,
        row_count=0,
        model_id="",
        ceiling=0.0,
        status=CheckRunAdjustmentStatus.REQUESTED,
    )


class CheckRunAdjustmentRule(Protocol):
    """A rule a check run adjustment must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunAdjustment) -> list[str]: ...


@dataclass
class CheckRunAdjustmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CheckRunAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class CheckRunAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: CheckRunAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunAdjustmentValidator:
    """Runs every rule of a check run adjustment."""

    rules: list[CheckRunAdjustmentRule]

    def validate(self, item: CheckRunAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CheckRunAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_adjustment_validator() -> CheckRunAdjustmentValidator:
    return CheckRunAdjustmentValidator(
        rules=[CheckRunAdjustmentAllowedCodeRule(allowed=["adaptive"]), CheckRunAdjustmentCodeLengthRule(max_length=32), CheckRunAdjustmentTitleLengthRule(max_length=80)],
    )


class CheckRunAdjustmentStep(Protocol):
    """One step of the check run adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunAdjustment, value: float) -> float: ...


@dataclass
class CapCheckRunAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CheckRunAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCheckRunAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CheckRunAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCheckRunAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCheckRunAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CheckRunAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CheckRunAdjustmentEngine:
    """Runs the check run adjustment steps in order and keeps a trace of each."""

    steps: list[CheckRunAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CheckRunAdjustment) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[CheckRunAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_check_run_adjustment_engine(flags: Registry) -> CheckRunAdjustmentEngine:
    return CheckRunAdjustmentEngine(
        steps=[CapCheckRunAdjustmentAdjuster(cap=48827.0), PercentCheckRunAdjustmentAdjuster(percent=-11.7), FlaggedCheckRunAdjustmentAdjuster(flags=flags, flag="check-run-adjustment-fallback", percent=-6.6), TieredCheckRunAdjustmentAdjuster(bounds=[3397.0, 6982.0], rates=[1.1, 0.91])],
        trace=[],
        floor=0.9,
        ceiling=38111.2,
    )


@dataclass
class CheckRunAdjustmentReport:
    """Totals of check run adjustments by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_check_run_adjustment_report(
    title: str,
    items: list[CheckRunAdjustment],
    clock: Clock,
) -> CheckRunAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return CheckRunAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_check_run_adjustment(score: float) -> str:
    """Names the band a check run adjustment score falls in."""
    if score < 31.1:
        return "watch"
    if score < 39.8:
        return "elevated"
    return "medium"


def check_run_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def check_run_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_check_run_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
