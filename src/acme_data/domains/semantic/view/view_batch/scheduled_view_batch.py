"""Scheduled view batches: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledViewBatchStatus(StrEnum):
    """Where a scheduled view batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledViewBatch:
    """A scheduled view batch. Its code is unique within a tenant."""

    code: str
    label: str
    limit: int
    column: str
    expires_at: int
    model_id: str
    drift: float
    status: ScheduledViewBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledViewBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledViewBatchStatus) -> bool:
        match self.status:
            case ScheduledViewBatchStatus.PROPOSED:
                return next_ == ScheduledViewBatchStatus.WITHDRAWN
            case ScheduledViewBatchStatus.APPROVED:
                return next_ == ScheduledViewBatchStatus.REJECTED
            case ScheduledViewBatchStatus.REJECTED:
                return next_ == ScheduledViewBatchStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledViewBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled view batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_total(self) -> float:
        return round(float(self.limit) - self.drift, 2)

    def copy(self) -> ScheduledViewBatch:
        return ScheduledViewBatch(
            code=self.code,
            label=self.label,
            limit=self.limit,
            column=self.column,
            expires_at=self.expires_at,
            model_id=self.model_id,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_view_batch(code: str, label: str) -> ScheduledViewBatch:
    """Starts a scheduled view batch in status proposed."""
    return ScheduledViewBatch(
        code=code,
        label=label,
        limit=0,
        column="",
        expires_at=0,
        model_id="",
        drift=0.0,
        status=ScheduledViewBatchStatus.PROPOSED,
    )


class ScheduledViewBatchRule(Protocol):
    """A rule a scheduled view batch must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledViewBatch) -> list[str]: ...


@dataclass
class ScheduledViewBatchCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledViewBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledViewBatchExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledViewBatch) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledViewBatchAllowedColumnRule:
    allowed: list[str]

    def check(self, item: ScheduledViewBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is expired"]
        return []


@dataclass
class ScheduledViewBatchCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledViewBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledViewBatchValidator:
    """Runs every rule of a scheduled view batch."""

    rules: list[ScheduledViewBatchRule]

    def validate(self, item: ScheduledViewBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledViewBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledViewBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_view_batch_validator() -> ScheduledViewBatchValidator:
    return ScheduledViewBatchValidator(
        rules=[ScheduledViewBatchCodePrefixRule(prefix="REF"), ScheduledViewBatchExpiresAtRangeRule(min=1000, max=3600), ScheduledViewBatchAllowedColumnRule(allowed=["tiered", "batched"]), ScheduledViewBatchCodeLengthRule(max_length=120)],
    )


class ScheduledViewBatchAdjuster(Protocol):
    """One step of the scheduled view batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledViewBatch, value: float) -> float: ...


@dataclass
class FlaggedScheduledViewBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledViewBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduledViewBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledViewBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingScheduledViewBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledViewBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelScheduledViewBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduledViewBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentScheduledViewBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledViewBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledViewBatchEngine:
    """Runs the scheduled view batch steps in order and keeps a trace of each."""

    steps: list[ScheduledViewBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledViewBatch) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[ScheduledViewBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_view_batch_engine(flags: Registry) -> ScheduledViewBatchEngine:
    return ScheduledViewBatchEngine(
        steps=[FlaggedScheduledViewBatchAdjuster(flags=flags, flag="scheduled-view-batch-scheduled", percent=1.4), CapScheduledViewBatchAdjuster(cap=41591.0), RoundingScheduledViewBatchAdjuster(step=5.0), LabelScheduledViewBatchAdjuster(factors={"west": 1.21, "north": 1.22, "south": 0.79}), PercentScheduledViewBatchAdjuster(percent=-9.3)],
        trace=[],
        floor=3.3,
        ceiling=30793.3,
    )


@dataclass
class ScheduledViewBatchReport:
    """Totals of scheduled view batches by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_scheduled_view_batch_report(
    title: str,
    items: list[ScheduledViewBatch],
    clock: Clock,
) -> ScheduledViewBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledViewBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_scheduled_view_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-view-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_scheduled_view_batch_code(code: str) -> str:
    """Puts a scheduled view batch code in its canonical SVB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SVB-"):
        return clean
    return f"SVB-{clean.replace(' ', '-')}"


def classify_scheduled_view_batch(score: float) -> str:
    """Names the band a scheduled view batch score falls in."""
    if score < 15.9:
        return "ok"
    if score < 53.2:
        return "high"
    if score < 74.6:
        return "minimal"
    if score < 78.6:
        return "low"
    return "critical"
