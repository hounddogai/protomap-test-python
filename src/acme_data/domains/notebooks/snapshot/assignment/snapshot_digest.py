"""Snapshot digests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SnapshotDigestStatus(StrEnum):
    """Where a snapshot digest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SnapshotDigest:
    """The record of a snapshot digest and its current status."""

    code: str
    name: str
    ceiling: float
    dataset_id: str
    duration_minutes: int
    phone: str
    margin: float
    partition: str
    capacity: int
    minimum: float
    status: SnapshotDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotDigestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SnapshotDigestStatus) -> bool:
        match self.status:
            case SnapshotDigestStatus.DRAFT:
                match next_:
                    case SnapshotDigestStatus.ACTIVE | SnapshotDigestStatus.SUSPENDED:
                        return True
                return False
            case SnapshotDigestStatus.PENDING:
                return next_ == SnapshotDigestStatus.SUSPENDED or next_ == SnapshotDigestStatus.CLOSED
            case SnapshotDigestStatus.ACTIVE:
                return next_ == SnapshotDigestStatus.SUSPENDED or next_ == SnapshotDigestStatus.CLOSED
            case SnapshotDigestStatus.SUSPENDED:
                match next_:
                    case SnapshotDigestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_total(self) -> float:
        return round(self.margin * float(self.capacity), 2)

    def copy(self) -> SnapshotDigest:
        return SnapshotDigest(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            dataset_id=self.dataset_id,
            duration_minutes=self.duration_minutes,
            phone=self.phone,
            margin=self.margin,
            partition=self.partition,
            capacity=self.capacity,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_snapshot_digest(code: str, name: str) -> SnapshotDigest:
    """Starts a snapshot digest in status draft."""
    return SnapshotDigest(
        code=code,
        name=name,
        ceiling=0.0,
        dataset_id="",
        duration_minutes=0,
        phone="",
        margin=0.0,
        partition="",
        capacity=0,
        minimum=0.0,
        status=SnapshotDigestStatus.DRAFT,
    )


class SnapshotDigestRule(Protocol):
    """A rule a snapshot digest must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotDigest) -> list[str]: ...


@dataclass
class SnapshotDigestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SnapshotDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class SnapshotDigestPhoneLengthRule:
    max_length: int

    def check(self, item: SnapshotDigest) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotDigestRequiredDatasetIdRule:
    message: str

    def check(self, item: SnapshotDigest) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotDigestNameLengthRule:
    max_length: int

    def check(self, item: SnapshotDigest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotDigestCapacityRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotDigest) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class SnapshotDigestCeilingRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotDigest) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class SnapshotDigestValidator:
    """Runs every rule of a snapshot digest."""

    rules: list[SnapshotDigestRule]

    def validate(self, item: SnapshotDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_digest_validator() -> SnapshotDigestValidator:
    return SnapshotDigestValidator(
        rules=[SnapshotDigestAllowedCodeRule(allowed=["primary", "weighted"]), SnapshotDigestPhoneLengthRule(max_length=86400), SnapshotDigestRequiredDatasetIdRule(message="snapshot digest needs an entry"), SnapshotDigestNameLengthRule(max_length=86400), SnapshotDigestCapacityRangeRule(min=16, max=64), SnapshotDigestCeilingRangeRule(min=3.5, max=2461.9)],
    )


class SnapshotDigestFactor(Protocol):
    """One step of the snapshot digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotDigest, value: float) -> float: ...


@dataclass
class TieredSnapshotDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SnapshotDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSnapshotDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SnapshotDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameSnapshotDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SnapshotDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSnapshotDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SnapshotDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSnapshotDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SnapshotDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSnapshotDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SnapshotDigestEngine:
    """Runs the snapshot digest steps in order and keeps a trace of each."""

    steps: list[SnapshotDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SnapshotDigest) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[SnapshotDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_snapshot_digest_engine() -> SnapshotDigestEngine:
    return SnapshotDigestEngine(
        steps=[TieredSnapshotDigestAdjuster(bounds=[1913.0, 2531.0, 7595.0, 8339.0], rates=[0.98, 1.06, 0.8, 1.15]), RoundingSnapshotDigestAdjuster(step=1.0), NameSnapshotDigestAdjuster(factors={"online": 1.24, "east": 1.04}), CapSnapshotDigestAdjuster(cap=41940.0), PercentSnapshotDigestAdjuster(percent=-12.3), MinimumSnapshotDigestAdjuster(minimum=23.6)],
        trace=[],
        floor=2.7,
        ceiling=5131.8,
    )


@dataclass
class SnapshotDigestView:
    """How screens and exports show a snapshot digest."""

    code: str
    name_text: str
    ceiling: str
    dataset_id: str
    duration_minutes: str
    phone: str
    margin: str
    partition_text: str
    capacity: str
    minimum: str
    status_label: str


def to_snapshot_digest_view(item: SnapshotDigest) -> SnapshotDigestView:
    return SnapshotDigestView(
        code=truncate(item.code, 40),
        name_text=item.name,
        ceiling=format(item.ceiling, ".2f"),
        dataset_id=item.dataset_id,
        duration_minutes=str(item.duration_minutes),
        phone=item.phone,
        margin=format(item.margin, ".2f"),
        partition_text=truncate(item.partition, 64),
        capacity=str(item.capacity),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_digest_views(items: list[SnapshotDigest]) -> list[SnapshotDigestView]:
    views: list[SnapshotDigestView] = []
    for item in items:
        views.append(to_snapshot_digest_view(item))
    return views


def sum_snapshot_digest_view(view: SnapshotDigestView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_margin = float(view.margin)
    return parsed_ceiling + float(parsed_duration_minutes) + parsed_margin


@dataclass
class SnapshotDigestReport:
    """Totals of snapshot digests by name."""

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


def build_snapshot_digest_report(title: str, items: list[SnapshotDigest], clock: Clock) -> SnapshotDigestReport:
    groups: dict[str, list[SnapshotDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SnapshotDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return SnapshotDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_snapshot_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("snapshot-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_snapshot_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
