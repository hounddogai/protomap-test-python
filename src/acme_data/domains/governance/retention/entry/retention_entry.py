"""Retention entries: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class RetentionEntryStatus(StrEnum):
    """Where a retention entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RetentionEntry:
    """A retention entry as the retention team keeps it."""

    code: str
    label: str
    batch_size: int
    sample_rate: float
    job_id: str
    category: str
    expires_at: int
    status: RetentionEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RetentionEntryStatus) -> bool:
        match self.status:
            case RetentionEntryStatus.IDLE:
                return next_ == RetentionEntryStatus.READY or next_ == RetentionEntryStatus.STOPPED
            case RetentionEntryStatus.WARMING:
                return next_ == RetentionEntryStatus.READY or next_ == RetentionEntryStatus.STOPPED
            case RetentionEntryStatus.READY:
                return next_ == RetentionEntryStatus.DRAINING
            case RetentionEntryStatus.DRAINING:
                match next_:
                    case RetentionEntryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'retention entry'} {self.code}"

    def effective_value(self) -> float:
        return round(self.sample_rate - float(self.expires_at), 2)

    def copy(self) -> RetentionEntry:
        return RetentionEntry(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            sample_rate=self.sample_rate,
            job_id=self.job_id,
            category=self.category,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_retention_entry(code: str, label: str) -> RetentionEntry:
    """Starts a retention entry in status idle."""
    return RetentionEntry(
        code=code,
        label=label,
        batch_size=0,
        sample_rate=0.0,
        job_id="",
        category="",
        expires_at=0,
        status=RetentionEntryStatus.IDLE,
    )


class RetentionEntryRule(Protocol):
    """A rule a retention entry must pass. Check returns its problems, or none."""

    def check(self, item: RetentionEntry) -> list[str]: ...


@dataclass
class RetentionEntryAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: RetentionEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is not allowed"]
        return []


@dataclass
class RetentionEntryBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: RetentionEntry) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class RetentionEntrySampleRateRangeRule:
    min: float
    max: float

    def check(self, item: RetentionEntry) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class RetentionEntryLabelLengthRule:
    max_length: int

    def check(self, item: RetentionEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionEntryValidator:
    """Runs every rule of a retention entry."""

    rules: list[RetentionEntryRule]

    def validate(self, item: RetentionEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_entry_validator() -> RetentionEntryValidator:
    return RetentionEntryValidator(
        rules=[RetentionEntryAllowedJobIdRule(allowed=["tiered"]), RetentionEntryBatchSizeRangeRule(min=16, max=32), RetentionEntrySampleRateRangeRule(min=5.8, max=2024.5), RetentionEntryLabelLengthRule(max_length=255)],
    )


class RetentionEntryStep(Protocol):
    """One step of the retention entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionEntry, value: float) -> float: ...


@dataclass
class MinimumRetentionEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RetentionEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRetentionEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RetentionEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRetentionEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRetentionEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RetentionEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRetentionEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RetentionEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RetentionEntryEngine:
    """Runs the retention entry steps in order and keeps a trace of each."""

    steps: list[RetentionEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RetentionEntry) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RetentionEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_retention_entry_engine(flags: Registry) -> RetentionEntryEngine:
    return RetentionEntryEngine(
        steps=[MinimumRetentionEntryAdjuster(minimum=30.7), CapRetentionEntryAdjuster(cap=35217.0), PercentRetentionEntryAdjuster(percent=-24.0), TieredRetentionEntryAdjuster(bounds=[2565.0, 3139.0, 7618.0], rates=[0.85, 1.01, 1.09]), FlaggedRetentionEntryAdjuster(flags=flags, flag="retention-entry-fallback", percent=-3.2)],
        trace=[],
        floor=3.1,
        ceiling=23561.8,
    )


@dataclass
class RetentionEntryView:
    """How screens and exports show a retention entry."""

    code: str
    label: str
    batch_size: str
    sample_rate: str
    job_id_text: str
    category_text: str
    expires_at_text: str
    status_label: str


def to_retention_entry_view(item: RetentionEntry) -> RetentionEntryView:
    return RetentionEntryView(
        code=truncate(item.code, 40),
        label=item.label,
        batch_size=str(item.batch_size),
        sample_rate=format(item.sample_rate, ".2f"),
        job_id_text=item.job_id,
        category_text=item.category,
        expires_at_text=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_retention_entry_views(items: list[RetentionEntry]) -> list[RetentionEntryView]:
    views: list[RetentionEntryView] = []
    for item in items:
        views.append(to_retention_entry_view(item))
    return views


def sum_retention_entry_view(view: RetentionEntryView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_sample_rate = float(view.sample_rate)
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_batch_size) + parsed_sample_rate + float(parsed_expires_at)


def retention_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def retention_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_retention_entry(score: float) -> str:
    """Names the band a retention entry score falls in."""
    if score < 74.5:
        return "minimal"
    if score < 75.8:
        return "ok"
    return "medium"
