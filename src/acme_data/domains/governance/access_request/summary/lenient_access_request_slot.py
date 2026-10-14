"""Lenient access request slots: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.request_group.manual_access_request_group import (
    normalize_manual_access_request_group_code,
)
from acme_data.domains.governance.access_request.request_group.pending_access_request_item import (
    PendingAccessRequestItem,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientAccessRequestSlotStatus(StrEnum):
    """Where a lenient access request slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientAccessRequestSlot:
    """A lenient access request slot. Its code is unique within a tenant."""

    code: str
    label: str
    pinned: bool
    priority: int
    schema_version: int
    batch_size: int
    floor_value: float
    column: str
    job_id: str
    null_ratio: float
    name: str
    status: LenientAccessRequestSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientAccessRequestSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientAccessRequestSlotStatus) -> bool:
        match self.status:
            case LenientAccessRequestSlotStatus.PROPOSED:
                return next_ == LenientAccessRequestSlotStatus.APPROVED
            case LenientAccessRequestSlotStatus.APPROVED:
                match next_:
                    case LenientAccessRequestSlotStatus.REJECTED | LenientAccessRequestSlotStatus.WITHDRAWN:
                        return True
                return False
            case LenientAccessRequestSlotStatus.REJECTED:
                return next_ == LenientAccessRequestSlotStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientAccessRequestSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient access request slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'lenient access request slot'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.schema_version) + self.null_ratio, 2)

    def copy(self) -> LenientAccessRequestSlot:
        return LenientAccessRequestSlot(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            priority=self.priority,
            schema_version=self.schema_version,
            batch_size=self.batch_size,
            floor_value=self.floor_value,
            column=self.column,
            job_id=self.job_id,
            null_ratio=self.null_ratio,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_access_request_slot(code: str, label: str) -> LenientAccessRequestSlot:
    """Starts a lenient access request slot in status proposed."""
    return LenientAccessRequestSlot(
        code=code,
        label=label,
        pinned=False,
        priority=0,
        schema_version=0,
        batch_size=0,
        floor_value=0.0,
        column="",
        job_id="",
        null_ratio=0.0,
        name="",
        status=LenientAccessRequestSlotStatus.PROPOSED,
    )


class LenientAccessRequestSlotRule(Protocol):
    """A rule a lenient access request slot must pass. Check returns its problems, or none."""

    def check(self, item: LenientAccessRequestSlot) -> list[str]: ...


@dataclass
class LenientAccessRequestSlotBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: LenientAccessRequestSlot) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientAccessRequestSlotPriorityRangeRule:
    min: int
    max: int

    def check(self, item: LenientAccessRequestSlot) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class LenientAccessRequestSlotRequiredCodeRule:
    message: str

    def check(self, item: LenientAccessRequestSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientAccessRequestSlotJobIdLengthRule:
    max_length: int

    def check(self, item: LenientAccessRequestSlot) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientAccessRequestSlotValidator:
    """Runs every rule of a lenient access request slot."""

    rules: list[LenientAccessRequestSlotRule]

    def validate(self, item: LenientAccessRequestSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientAccessRequestSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientAccessRequestSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_access_request_slot_validator() -> LenientAccessRequestSlotValidator:
    return LenientAccessRequestSlotValidator(
        rules=[LenientAccessRequestSlotBatchSizeRangeRule(min=16, max=32), LenientAccessRequestSlotPriorityRangeRule(min=32, max=3600), LenientAccessRequestSlotRequiredCodeRule(message="lenient access request slot needs an entry"), LenientAccessRequestSlotJobIdLengthRule(max_length=64)],
    )


class LenientAccessRequestSlotFactor(Protocol):
    """One step of the lenient access request slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientAccessRequestSlot, value: float) -> float: ...


@dataclass
class CapLenientAccessRequestSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientAccessRequestSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLenientAccessRequestSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientAccessRequestSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentLenientAccessRequestSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientAccessRequestSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLenientAccessRequestSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientAccessRequestSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLenientAccessRequestSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientAccessRequestSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLenientAccessRequestSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientAccessRequestSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientAccessRequestSlotEngine:
    """Runs the lenient access request slot steps in order and keeps a trace of each."""

    steps: list[LenientAccessRequestSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientAccessRequestSlot) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientAccessRequestSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_access_request_slot_engine(flags: Registry) -> LenientAccessRequestSlotEngine:
    return LenientAccessRequestSlotEngine(
        steps=[CapLenientAccessRequestSlotAdjuster(cap=32928.0), RoundingLenientAccessRequestSlotAdjuster(step=0.1), PercentLenientAccessRequestSlotAdjuster(percent=-14.6), FlaggedLenientAccessRequestSlotAdjuster(flags=flags, flag="lenient-access-request-slot-tiered", percent=5.1), TieredLenientAccessRequestSlotAdjuster(bounds=[4133.0, 6103.0], rates=[0.96, 0.94]), MinimumLenientAccessRequestSlotAdjuster(minimum=7.4)],
        trace=[],
        floor=4.5,
        ceiling=81817.0,
    )


@dataclass
class LenientAccessRequestSlotReport:
    """Totals of lenient access request slots by label."""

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


def build_lenient_access_request_slot_report(
    title: str,
    items: list[LenientAccessRequestSlot],
    clock: Clock,
) -> LenientAccessRequestSlotReport:
    groups: dict[str, list[LenientAccessRequestSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientAccessRequestSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return LenientAccessRequestSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_access_request_slot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def lenient_access_request_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def lenient_access_request_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_access_request_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49787.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49787.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_pending_access_request_items_for_slot(items: list[PendingAccessRequestItem]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_lenient_access_request_slots_from_item(
    items: list[PendingAccessRequestItem],
) -> list[LenientAccessRequestSlot]:
    out: list[LenientAccessRequestSlot] = []
    for item in items:
        derived = new_lenient_access_request_slot(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def classify_lenient_access_request_slot(item: LenientAccessRequestSlot) -> str:
    return normalize_manual_access_request_group_code(item.code)
