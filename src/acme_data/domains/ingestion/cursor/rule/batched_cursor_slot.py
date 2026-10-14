"""Batched cursor slots: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedCursorSlotStatus(StrEnum):
    """Where a batched cursor slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedCursorSlot:
    """One batched cursor slot, with what the planners need to act on it."""

    code: str
    name: str
    batch_size: int
    checksum: str
    owner_id: str
    quantity: int
    limit: int
    sample_rate: float
    window_days: int
    region: str
    status: BatchedCursorSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCursorSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedCursorSlotStatus) -> bool:
        match self.status:
            case BatchedCursorSlotStatus.DRAFT:
                return next_ == BatchedCursorSlotStatus.ACTIVE
            case BatchedCursorSlotStatus.PENDING:
                match next_:
                    case BatchedCursorSlotStatus.SUSPENDED:
                        return True
                return False
            case BatchedCursorSlotStatus.ACTIVE:
                return next_ == BatchedCursorSlotStatus.SUSPENDED or next_ == BatchedCursorSlotStatus.CLOSED
            case BatchedCursorSlotStatus.SUSPENDED:
                return next_ == BatchedCursorSlotStatus.CLOSED
        return False

    def move_to(self, next_: BatchedCursorSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched cursor slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_volume(self) -> float:
        return round(float(self.quantity) * self.sample_rate, 2)

    def copy(self) -> BatchedCursorSlot:
        return BatchedCursorSlot(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            checksum=self.checksum,
            owner_id=self.owner_id,
            quantity=self.quantity,
            limit=self.limit,
            sample_rate=self.sample_rate,
            window_days=self.window_days,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_batched_cursor_slot(code: str, name: str) -> BatchedCursorSlot:
    """Starts a batched cursor slot in status draft."""
    return BatchedCursorSlot(
        code=code,
        name=name,
        batch_size=0,
        checksum="",
        owner_id="",
        quantity=0,
        limit=0,
        sample_rate=0.0,
        window_days=0,
        region="",
        status=BatchedCursorSlotStatus.DRAFT,
    )


class BatchedCursorSlotRule(Protocol):
    """A rule a batched cursor slot must pass. Check returns its problems, or none."""

    def check(self, item: BatchedCursorSlot) -> list[str]: ...


@dataclass
class BatchedCursorSlotOwnerIdLengthRule:
    max_length: int

    def check(self, item: BatchedCursorSlot) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCursorSlotRequiredChecksumRule:
    message: str

    def check(self, item: BatchedCursorSlot) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCursorSlotRequiredOwnerIdRule:
    message: str

    def check(self, item: BatchedCursorSlot) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCursorSlotCodePrefixRule:
    prefix: str

    def check(self, item: BatchedCursorSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedCursorSlotLimitRangeRule:
    min: int
    max: int

    def check(self, item: BatchedCursorSlot) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedCursorSlotValidator:
    """Runs every rule of a batched cursor slot."""

    rules: list[BatchedCursorSlotRule]

    def validate(self, item: BatchedCursorSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedCursorSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedCursorSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_cursor_slot_validator() -> BatchedCursorSlotValidator:
    return BatchedCursorSlotValidator(
        rules=[BatchedCursorSlotOwnerIdLengthRule(max_length=16), BatchedCursorSlotRequiredChecksumRule(message="batched cursor slot needs a value"), BatchedCursorSlotRequiredOwnerIdRule(message="batched cursor slot needs this field"), BatchedCursorSlotCodePrefixRule(prefix="REF"), BatchedCursorSlotLimitRangeRule(min=16, max=86400)],
    )


class BatchedCursorSlotAdjuster(Protocol):
    """One step of the batched cursor slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedCursorSlot, value: float) -> float: ...


@dataclass
class RoundingBatchedCursorSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedCursorSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentBatchedCursorSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedCursorSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedCursorSlotBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: BatchedCursorSlot, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class MinimumBatchedCursorSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedCursorSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedCursorSlotEngine:
    """Runs the batched cursor slot steps in order and keeps a trace of each."""

    steps: list[BatchedCursorSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedCursorSlot) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedCursorSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_cursor_slot_engine() -> BatchedCursorSlotEngine:
    return BatchedCursorSlotEngine(
        steps=[RoundingBatchedCursorSlotAdjuster(step=0.05), PercentBatchedCursorSlotAdjuster(percent=9.8), BatchedCursorSlotBatchSizeOffsetAdjuster(weight=0.55), MinimumBatchedCursorSlotAdjuster(minimum=31.8)],
        trace=[],
        floor=2.6,
        ceiling=20751.0,
    )


@dataclass
class BatchedCursorSlotView:
    """How screens and exports show a batched cursor slot."""

    code: str
    name_text: str
    batch_size_text: str
    checksum: str
    owner_id_text: str
    quantity_text: str
    limit: str
    sample_rate: str
    window_days_text: str
    region_text: str
    status_label: str


def to_batched_cursor_slot_view(item: BatchedCursorSlot) -> BatchedCursorSlotView:
    return BatchedCursorSlotView(
        code=item.code,
        name_text=truncate(item.name, 120),
        batch_size_text=str(item.batch_size),
        checksum=item.checksum,
        owner_id_text=item.owner_id,
        quantity_text=str(item.quantity),
        limit=str(item.limit),
        sample_rate=format(item.sample_rate, ".2f"),
        window_days_text=str(item.window_days),
        region_text=truncate(item.region, 80),
        status_label=f"{item.status}".upper(),
    )


def to_batched_cursor_slot_views(items: list[BatchedCursorSlot]) -> list[BatchedCursorSlotView]:
    views: list[BatchedCursorSlotView] = []
    for item in items:
        views.append(to_batched_cursor_slot_view(item))
    return views


def sum_batched_cursor_slot_view(view: BatchedCursorSlotView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_quantity = int(view.quantity_text)
    parsed_limit = int(view.limit)
    return float(parsed_batch_size) + float(parsed_quantity) + float(parsed_limit)


@dataclass
class BatchedCursorSlotReport:
    """Totals of batched cursor slots by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_batched_cursor_slot_report(
    title: str,
    items: list[BatchedCursorSlot],
    clock: Clock,
) -> BatchedCursorSlotReport:
    groups: dict[str, list[BatchedCursorSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedCursorSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return BatchedCursorSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_cursor_slot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_batched_cursor_slot(score: float) -> str:
    """Names the band a batched cursor slot score falls in."""
    if score < 10.7:
        return "elevated"
    if score < 15.6:
        return "low"
    if score < 36.7:
        return "watch"
    return "ok"


def batched_cursor_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84500.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84500.0:
            break
        spent += amount
        accepted += 1
    return accepted
