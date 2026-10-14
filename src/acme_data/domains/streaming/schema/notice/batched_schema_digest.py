"""Batched schema digests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedSchemaDigestStatus(StrEnum):
    """Where a batched schema digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedSchemaDigest:
    """A batched schema digest as the schema team keeps it."""

    code: str
    title: str
    revision: int
    capacity: int
    grace_days: int
    checksum: str
    status: BatchedSchemaDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedSchemaDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedSchemaDigestStatus) -> bool:
        match self.status:
            case BatchedSchemaDigestStatus.NEW:
                return next_ == BatchedSchemaDigestStatus.DONE
            case BatchedSchemaDigestStatus.QUEUED:
                match next_:
                    case BatchedSchemaDigestStatus.FAILED:
                        return True
                return False
            case BatchedSchemaDigestStatus.RUNNING:
                return next_ == BatchedSchemaDigestStatus.DONE
            case BatchedSchemaDigestStatus.DONE:
                match next_:
                    case BatchedSchemaDigestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedSchemaDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched schema digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_load(self) -> float:
        return round(float(self.capacity) + float(self.grace_days), 2)

    def copy(self) -> BatchedSchemaDigest:
        return BatchedSchemaDigest(
            code=self.code,
            title=self.title,
            revision=self.revision,
            capacity=self.capacity,
            grace_days=self.grace_days,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_schema_digest(code: str, title: str) -> BatchedSchemaDigest:
    """Starts a batched schema digest in status new."""
    return BatchedSchemaDigest(
        code=code,
        title=title,
        revision=0,
        capacity=0,
        grace_days=0,
        checksum="",
        status=BatchedSchemaDigestStatus.NEW,
    )


class BatchedSchemaDigestRule(Protocol):
    """A rule a batched schema digest must pass. Check returns its problems, or none."""

    def check(self, item: BatchedSchemaDigest) -> list[str]: ...


@dataclass
class BatchedSchemaDigestCapacityRangeRule:
    min: int
    max: int

    def check(self, item: BatchedSchemaDigest) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedSchemaDigestAllowedTitleRule:
    allowed: list[str]

    def check(self, item: BatchedSchemaDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class BatchedSchemaDigestGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: BatchedSchemaDigest) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class BatchedSchemaDigestCodePrefixRule:
    prefix: str

    def check(self, item: BatchedSchemaDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedSchemaDigestRevisionRangeRule:
    min: int
    max: int

    def check(self, item: BatchedSchemaDigest) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class BatchedSchemaDigestValidator:
    """Runs every rule of a batched schema digest."""

    rules: list[BatchedSchemaDigestRule]

    def validate(self, item: BatchedSchemaDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedSchemaDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedSchemaDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_schema_digest_validator() -> BatchedSchemaDigestValidator:
    return BatchedSchemaDigestValidator(
        rules=[BatchedSchemaDigestCapacityRangeRule(min=3600, max=86400), BatchedSchemaDigestAllowedTitleRule(allowed=["scheduled", "global", "strict"]), BatchedSchemaDigestGraceDaysRangeRule(min=64, max=1000), BatchedSchemaDigestCodePrefixRule(prefix="REF"), BatchedSchemaDigestRevisionRangeRule(min=32, max=120)],
    )


class BatchedSchemaDigestModifier(Protocol):
    """One step of the batched schema digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedSchemaDigest, value: float) -> float: ...


@dataclass
class CapBatchedSchemaDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedSchemaDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredBatchedSchemaDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedSchemaDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBatchedSchemaDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedSchemaDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentBatchedSchemaDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedSchemaDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedSchemaDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedSchemaDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedSchemaDigestRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: BatchedSchemaDigest, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class BatchedSchemaDigestEngine:
    """Runs the batched schema digest steps in order and keeps a trace of each."""

    steps: list[BatchedSchemaDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedSchemaDigest) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedSchemaDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_schema_digest_engine() -> BatchedSchemaDigestEngine:
    return BatchedSchemaDigestEngine(
        steps=[CapBatchedSchemaDigestAdjuster(cap=37410.0), TieredBatchedSchemaDigestAdjuster(bounds=[2451.0, 4642.0, 7003.0], rates=[0.82, 1.09, 1.15]), MinimumBatchedSchemaDigestAdjuster(minimum=1.6), PercentBatchedSchemaDigestAdjuster(percent=24.0), RoundingBatchedSchemaDigestAdjuster(step=0.5), BatchedSchemaDigestRevisionOffsetAdjuster(weight=0.78)],
        trace=[],
        floor=4.3,
        ceiling=47604.2,
    )


@dataclass
class BatchedSchemaDigestView:
    """How screens and exports show a batched schema digest."""

    code: str
    title: str
    revision: str
    capacity: str
    grace_days_text: str
    checksum: str
    status_label: str


def to_batched_schema_digest_view(item: BatchedSchemaDigest) -> BatchedSchemaDigestView:
    return BatchedSchemaDigestView(
        code=truncate(item.code, 120),
        title=truncate(item.title, 120),
        revision=str(item.revision),
        capacity=str(item.capacity),
        grace_days_text=str(item.grace_days),
        checksum=truncate(item.checksum, 64),
        status_label=f"{item.status}".upper(),
    )


def to_batched_schema_digest_views(items: list[BatchedSchemaDigest]) -> list[BatchedSchemaDigestView]:
    views: list[BatchedSchemaDigestView] = []
    for item in items:
        views.append(to_batched_schema_digest_view(item))
    return views


def sum_batched_schema_digest_view(view: BatchedSchemaDigestView) -> float:
    parsed_revision = int(view.revision)
    parsed_capacity = int(view.capacity)
    parsed_grace_days = int(view.grace_days_text)
    return float(parsed_revision) + float(parsed_capacity) + float(parsed_grace_days)


@dataclass
class BatchedSchemaDigestReport:
    """Totals of batched schema digests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_batched_schema_digest_report(
    title: str,
    items: list[BatchedSchemaDigest],
    clock: Clock,
) -> BatchedSchemaDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return BatchedSchemaDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_batched_schema_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_schema_digest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def batched_schema_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_batched_schema_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-schema-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
