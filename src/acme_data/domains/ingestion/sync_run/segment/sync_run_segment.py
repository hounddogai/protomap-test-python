"""Sync run segments: the record, its validation rules, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.threshold.cursor_preference import CursorPreference
from acme_data.domains.ingestion.cursor.threshold.cursor_quota import classify_cursor_quota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SyncRunSegmentStatus(StrEnum):
    """Where a sync run segment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SyncRunSegment:
    """One sync run segment, with what the planners need to act on it."""

    code: str
    name: str
    phone: str
    owner_id: str
    label: str
    quantity: int
    pinned: bool
    status: SyncRunSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunSegmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SyncRunSegmentStatus) -> bool:
        match self.status:
            case SyncRunSegmentStatus.DRAFT:
                match next_:
                    case SyncRunSegmentStatus.PENDING | SyncRunSegmentStatus.SUSPENDED:
                        return True
                return False
            case SyncRunSegmentStatus.PENDING:
                match next_:
                    case SyncRunSegmentStatus.ACTIVE | SyncRunSegmentStatus.CLOSED:
                        return True
                return False
            case SyncRunSegmentStatus.ACTIVE:
                return next_ == SyncRunSegmentStatus.SUSPENDED or next_ == SyncRunSegmentStatus.CLOSED
            case SyncRunSegmentStatus.SUSPENDED:
                return next_ == SyncRunSegmentStatus.CLOSED
        return False

    def move_to(self, next_: SyncRunSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> SyncRunSegment:
        return SyncRunSegment(
            code=self.code,
            name=self.name,
            phone=self.phone,
            owner_id=self.owner_id,
            label=self.label,
            quantity=self.quantity,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_sync_run_segment(code: str, name: str) -> SyncRunSegment:
    """Starts a sync run segment in status draft."""
    return SyncRunSegment(
        code=code,
        name=name,
        phone="",
        owner_id="",
        label="",
        quantity=0,
        pinned=False,
        status=SyncRunSegmentStatus.DRAFT,
    )


class SyncRunSegmentRule(Protocol):
    """A rule a sync run segment must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunSegment) -> list[str]: ...


@dataclass
class SyncRunSegmentCodePrefixRule:
    prefix: str

    def check(self, item: SyncRunSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SyncRunSegmentCodeLengthRule:
    max_length: int

    def check(self, item: SyncRunSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunSegmentOwnerIdLengthRule:
    max_length: int

    def check(self, item: SyncRunSegment) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunSegmentPhoneLengthRule:
    max_length: int

    def check(self, item: SyncRunSegment) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunSegmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: SyncRunSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class SyncRunSegmentValidator:
    """Runs every rule of a sync run segment."""

    rules: list[SyncRunSegmentRule]

    def validate(self, item: SyncRunSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SyncRunSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_segment_validator() -> SyncRunSegmentValidator:
    return SyncRunSegmentValidator(
        rules=[SyncRunSegmentCodePrefixRule(prefix="ACM"), SyncRunSegmentCodeLengthRule(max_length=32), SyncRunSegmentOwnerIdLengthRule(max_length=255), SyncRunSegmentPhoneLengthRule(max_length=32), SyncRunSegmentAllowedNameRule(allowed=[])],
    )


class SyncRunSegmentAdjuster(Protocol):
    """One step of the sync run segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunSegment, value: float) -> float: ...


@dataclass
class CapSyncRunSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameSyncRunSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SyncRunSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSyncRunSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SyncRunSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SyncRunSegmentQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: SyncRunSegment, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class RoundingSyncRunSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredSyncRunSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SyncRunSegmentEngine:
    """Runs the sync run segment steps in order and keeps a trace of each."""

    steps: list[SyncRunSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SyncRunSegment) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[SyncRunSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_sync_run_segment_engine(flags: Registry) -> SyncRunSegmentEngine:
    return SyncRunSegmentEngine(
        steps=[CapSyncRunSegmentAdjuster(cap=4671.0), NameSyncRunSegmentAdjuster(factors={"retail": 1.33, "west": 1.36, "east": 1.28}), FlaggedSyncRunSegmentAdjuster(flags=flags, flag="sync-run-segment-batched", percent=-4.1), SyncRunSegmentQuantityOffsetAdjuster(weight=0.35), RoundingSyncRunSegmentAdjuster(step=0.05), TieredSyncRunSegmentAdjuster(bounds=[6439.0, 7507.0, 7889.0, 8956.0], rates=[1.11, 1.0, 0.92, 0.88])],
        trace=[],
        floor=4.2,
        ceiling=35177.5,
    )


@dataclass
class SyncRunSegmentReport:
    """Totals of sync run segments by name."""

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


def build_sync_run_segment_report(title: str, items: list[SyncRunSegment], clock: Clock) -> SyncRunSegmentReport:
    groups: dict[str, list[SyncRunSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SyncRunSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SyncRunSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_sync_run_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("sync-run-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def sync_run_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_cursor_preferences_for_segment(items: list[CursorPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_sync_run_segments_from_preference(items: list[CursorPreference]) -> list[SyncRunSegment]:
    out: list[SyncRunSegment] = []
    for item in items:
        derived = new_sync_run_segment(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_sync_run_segment(item: SyncRunSegment) -> str:
    return classify_cursor_quota(item.measured_value())
