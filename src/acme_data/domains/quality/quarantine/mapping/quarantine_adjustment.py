"""Quarantine adjustments: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QuarantineAdjustmentStatus(StrEnum):
    """Where a quarantine adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QuarantineAdjustment:
    """One quarantine adjustment, with what the planners need to act on it."""

    code: str
    name: str
    batch_size: int
    label: str
    pinned: bool
    discount: float
    ceiling: float
    margin: float
    status: QuarantineAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QuarantineAdjustmentStatus) -> bool:
        match self.status:
            case QuarantineAdjustmentStatus.REQUESTED:
                match next_:
                    case QuarantineAdjustmentStatus.GRANTED | QuarantineAdjustmentStatus.REVOKED:
                        return True
                return False
            case QuarantineAdjustmentStatus.GRANTED:
                return next_ == QuarantineAdjustmentStatus.REVOKED or next_ == QuarantineAdjustmentStatus.EXPIRED
            case QuarantineAdjustmentStatus.REVOKED:
                match next_:
                    case QuarantineAdjustmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_volume(self) -> float:
        return round(self.discount - self.margin, 2)

    def copy(self) -> QuarantineAdjustment:
        return QuarantineAdjustment(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            label=self.label,
            pinned=self.pinned,
            discount=self.discount,
            ceiling=self.ceiling,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_quarantine_adjustment(code: str, name: str) -> QuarantineAdjustment:
    """Starts a quarantine adjustment in status requested."""
    return QuarantineAdjustment(
        code=code,
        name=name,
        batch_size=0,
        label="",
        pinned=False,
        discount=0.0,
        ceiling=0.0,
        margin=0.0,
        status=QuarantineAdjustmentStatus.REQUESTED,
    )


class QuarantineAdjustmentRule(Protocol):
    """A rule a quarantine adjustment must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineAdjustment) -> list[str]: ...


@dataclass
class QuarantineAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: QuarantineAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QuarantineAdjustmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QuarantineAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class QuarantineAdjustmentCeilingRangeRule:
    min: float
    max: float

    def check(self, item: QuarantineAdjustment) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class QuarantineAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: QuarantineAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineAdjustmentValidator:
    """Runs every rule of a quarantine adjustment."""

    rules: list[QuarantineAdjustmentRule]

    def validate(self, item: QuarantineAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QuarantineAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_adjustment_validator() -> QuarantineAdjustmentValidator:
    return QuarantineAdjustmentValidator(
        rules=[QuarantineAdjustmentCodePrefixRule(prefix="X"), QuarantineAdjustmentAllowedCodeRule(allowed=["tiered", "seasonal", "seasonal"]), QuarantineAdjustmentCeilingRangeRule(min=3.4, max=4026.1), QuarantineAdjustmentNameLengthRule(max_length=255)],
    )


class QuarantineAdjustmentStep(Protocol):
    """One step of the quarantine adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineAdjustment, value: float) -> float: ...


@dataclass
class CapQuarantineAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentQuarantineAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QuarantineAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedQuarantineAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QuarantineAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QuarantineAdjustmentEngine:
    """Runs the quarantine adjustment steps in order and keeps a trace of each."""

    steps: list[QuarantineAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QuarantineAdjustment) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QuarantineAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_quarantine_adjustment_engine(flags: Registry) -> QuarantineAdjustmentEngine:
    return QuarantineAdjustmentEngine(
        steps=[CapQuarantineAdjustmentAdjuster(cap=26504.0), PercentQuarantineAdjustmentAdjuster(percent=20.8), FlaggedQuarantineAdjustmentAdjuster(flags=flags, flag="quarantine-adjustment-batched", percent=7.4)],
        trace=[],
        floor=1.6,
        ceiling=3391.4,
    )


@dataclass
class QuarantineAdjustmentReport:
    """Totals of quarantine adjustments by name."""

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


def build_quarantine_adjustment_report(
    title: str,
    items: list[QuarantineAdjustment],
    clock: Clock,
) -> QuarantineAdjustmentReport:
    groups: dict[str, list[QuarantineAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QuarantineAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return QuarantineAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def quarantine_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_quarantine_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
