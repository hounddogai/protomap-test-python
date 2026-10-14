"""Rolling steward adjustments: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingStewardAdjustmentStatus(StrEnum):
    """Where a rolling steward adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingStewardAdjustment:
    """A rolling steward adjustment. Its code is unique within a tenant."""

    code: str
    label: str
    approved: bool
    revision: int
    dataset_id: str
    ends_at: int
    bytes_scanned: int
    budget: float
    maximum: float
    category: str
    owner_id: str
    status: RollingStewardAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingStewardAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingStewardAdjustmentStatus) -> bool:
        match self.status:
            case RollingStewardAdjustmentStatus.DRAFT:
                match next_:
                    case RollingStewardAdjustmentStatus.ACTIVE:
                        return True
                return False
            case RollingStewardAdjustmentStatus.PENDING:
                return next_ == RollingStewardAdjustmentStatus.ACTIVE
            case RollingStewardAdjustmentStatus.ACTIVE:
                return next_ == RollingStewardAdjustmentStatus.SUSPENDED or next_ == RollingStewardAdjustmentStatus.CLOSED
            case RollingStewardAdjustmentStatus.SUSPENDED:
                match next_:
                    case RollingStewardAdjustmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingStewardAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling steward adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_volume(self) -> float:
        return round(float(self.revision) - float(self.ends_at), 2)

    def copy(self) -> RollingStewardAdjustment:
        return RollingStewardAdjustment(
            code=self.code,
            label=self.label,
            approved=self.approved,
            revision=self.revision,
            dataset_id=self.dataset_id,
            ends_at=self.ends_at,
            bytes_scanned=self.bytes_scanned,
            budget=self.budget,
            maximum=self.maximum,
            category=self.category,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rolling_steward_adjustment(code: str, label: str) -> RollingStewardAdjustment:
    """Starts a rolling steward adjustment in status draft."""
    return RollingStewardAdjustment(
        code=code,
        label=label,
        approved=False,
        revision=0,
        dataset_id="",
        ends_at=0,
        bytes_scanned=0,
        budget=0.0,
        maximum=0.0,
        category="",
        owner_id="",
        status=RollingStewardAdjustmentStatus.DRAFT,
    )


class RollingStewardAdjustmentRule(Protocol):
    """A rule a rolling steward adjustment must pass. Check returns its problems, or none."""

    def check(self, item: RollingStewardAdjustment) -> list[str]: ...


@dataclass
class RollingStewardAdjustmentRequiredDatasetIdRule:
    message: str

    def check(self, item: RollingStewardAdjustment) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingStewardAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: RollingStewardAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingStewardAdjustmentBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: RollingStewardAdjustment) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingStewardAdjustmentValidator:
    """Runs every rule of a rolling steward adjustment."""

    rules: list[RollingStewardAdjustmentRule]

    def validate(self, item: RollingStewardAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingStewardAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingStewardAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_steward_adjustment_validator() -> RollingStewardAdjustmentValidator:
    return RollingStewardAdjustmentValidator(
        rules=[RollingStewardAdjustmentRequiredDatasetIdRule(message="rolling steward adjustment needs an entry"), RollingStewardAdjustmentCodePrefixRule(prefix="X"), RollingStewardAdjustmentBytesScannedRangeRule(min=16, max=80)],
    )


class RollingStewardAdjustmentFactor(Protocol):
    """One step of the rolling steward adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingStewardAdjustment, value: float) -> float: ...


@dataclass
class TieredRollingStewardAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingStewardAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRollingStewardAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingStewardAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingStewardAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingStewardAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingStewardAdjustmentMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: RollingStewardAdjustment, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class MinimumRollingStewardAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingStewardAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingStewardAdjustmentEngine:
    """Runs the rolling steward adjustment steps in order and keeps a trace of each."""

    steps: list[RollingStewardAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingStewardAdjustment) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingStewardAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_steward_adjustment_engine(flags: Registry) -> RollingStewardAdjustmentEngine:
    return RollingStewardAdjustmentEngine(
        steps=[TieredRollingStewardAdjustmentAdjuster(bounds=[2279.0, 4369.0, 7236.0, 7536.0], rates=[1.03, 1.12, 0.86, 0.9]), FlaggedRollingStewardAdjustmentAdjuster(flags=flags, flag="rolling-steward-adjustment-weighted", percent=7.3), CapRollingStewardAdjustmentAdjuster(cap=7165.0), RollingStewardAdjustmentMaximumOffsetAdjuster(weight=1.85), MinimumRollingStewardAdjustmentAdjuster(minimum=3.2)],
        trace=[],
        floor=5.0,
        ceiling=85294.5,
    )


@dataclass
class RollingStewardAdjustmentView:
    """How screens and exports show a rolling steward adjustment."""

    code: str
    label: str
    approved_text: str
    revision: str
    dataset_id: str
    ends_at_text: str
    bytes_scanned: str
    budget: str
    maximum_text: str
    category: str
    owner_id: str
    status_label: str


def to_rolling_steward_adjustment_view(item: RollingStewardAdjustment) -> RollingStewardAdjustmentView:
    return RollingStewardAdjustmentView(
        code=truncate(item.code, 64),
        label=item.label,
        approved_text=f"{item.approved}",
        revision=str(item.revision),
        dataset_id=item.dataset_id,
        ends_at_text=str(item.ends_at),
        bytes_scanned=str(item.bytes_scanned),
        budget=format(item.budget, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        category=item.category,
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_steward_adjustment_views(
    items: list[RollingStewardAdjustment],
) -> list[RollingStewardAdjustmentView]:
    views: list[RollingStewardAdjustmentView] = []
    for item in items:
        views.append(to_rolling_steward_adjustment_view(item))
    return views


def sum_rolling_steward_adjustment_view(view: RollingStewardAdjustmentView) -> float:
    parsed_revision = int(view.revision)
    parsed_ends_at = int(view.ends_at_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_revision) + float(parsed_ends_at) + float(parsed_bytes_scanned)


@dataclass
class RollingStewardAdjustmentReport:
    """Totals of rolling steward adjustments by category."""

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


def build_rolling_steward_adjustment_report(
    title: str,
    items: list[RollingStewardAdjustment],
    clock: Clock,
) -> RollingStewardAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return RollingStewardAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_rolling_steward_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-steward-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_steward_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def rolling_steward_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def merge_rolling_steward_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
