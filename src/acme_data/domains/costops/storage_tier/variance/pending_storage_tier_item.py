"""Pending storage tier items: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingStorageTierItemStatus(StrEnum):
    """Where a pending storage tier item is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingStorageTierItem:
    """A pending storage tier item as the storage tier team keeps it."""

    code: str
    label: str
    version: int
    accuracy: float
    drift: float
    quantity: int
    contact_email: str
    source: str
    priority: int
    approved: bool
    description: str
    status: PendingStorageTierItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingStorageTierItemStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingStorageTierItemStatus) -> bool:
        match self.status:
            case PendingStorageTierItemStatus.PLANNED:
                match next_:
                    case PendingStorageTierItemStatus.SCHEDULED:
                        return True
                return False
            case PendingStorageTierItemStatus.SCHEDULED:
                match next_:
                    case PendingStorageTierItemStatus.IN_PROGRESS:
                        return True
                return False
            case PendingStorageTierItemStatus.IN_PROGRESS:
                return next_ == PendingStorageTierItemStatus.COMPLETED
            case PendingStorageTierItemStatus.COMPLETED:
                return next_ == PendingStorageTierItemStatus.CANCELLED
        return False

    def move_to(self, next_: PendingStorageTierItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending storage tier item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_value(self) -> float:
        return round(float(self.version) + float(self.priority), 2)

    def copy(self) -> PendingStorageTierItem:
        return PendingStorageTierItem(
            code=self.code,
            label=self.label,
            version=self.version,
            accuracy=self.accuracy,
            drift=self.drift,
            quantity=self.quantity,
            contact_email=self.contact_email,
            source=self.source,
            priority=self.priority,
            approved=self.approved,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_pending_storage_tier_item(code: str, label: str) -> PendingStorageTierItem:
    """Starts a pending storage tier item in status planned."""
    return PendingStorageTierItem(
        code=code,
        label=label,
        version=0,
        accuracy=0.0,
        drift=0.0,
        quantity=0,
        contact_email="",
        source="",
        priority=0,
        approved=False,
        description="",
        status=PendingStorageTierItemStatus.PLANNED,
    )


class PendingStorageTierItemRule(Protocol):
    """A rule a pending storage tier item must pass. Check returns its problems, or none."""

    def check(self, item: PendingStorageTierItem) -> list[str]: ...


@dataclass
class PendingStorageTierItemAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PendingStorageTierItem) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingStorageTierItemRequiredSourceRule:
    message: str

    def check(self, item: PendingStorageTierItem) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingStorageTierItemRequiredCodeRule:
    message: str

    def check(self, item: PendingStorageTierItem) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingStorageTierItemApprovedGuardRule:
    limit: int

    def check(self, item: PendingStorageTierItem) -> list[str]:
        if item.approved and item.version > self.limit:
            return [f"version {item.version} exceeds {self.limit} while approved"]
        return []


@dataclass
class PendingStorageTierItemCodeLengthRule:
    max_length: int

    def check(self, item: PendingStorageTierItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingStorageTierItemValidator:
    """Runs every rule of a pending storage tier item."""

    rules: list[PendingStorageTierItemRule]

    def validate(self, item: PendingStorageTierItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingStorageTierItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingStorageTierItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_storage_tier_item_validator() -> PendingStorageTierItemValidator:
    return PendingStorageTierItemValidator(
        rules=[PendingStorageTierItemAccuracyRangeRule(min=1.9, max=4374.2), PendingStorageTierItemRequiredSourceRule(message="pending storage tier item needs this field"), PendingStorageTierItemRequiredCodeRule(message="pending storage tier item needs a value"), PendingStorageTierItemApprovedGuardRule(limit=16), PendingStorageTierItemCodeLengthRule(max_length=255)],
    )


class PendingStorageTierItemModifier(Protocol):
    """One step of the pending storage tier item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingStorageTierItem, value: float) -> float: ...


@dataclass
class CapPendingStorageTierItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingStorageTierItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPendingStorageTierItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingStorageTierItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingStorageTierItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingStorageTierItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingStorageTierItemEngine:
    """Runs the pending storage tier item steps in order and keeps a trace of each."""

    steps: list[PendingStorageTierItemModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingStorageTierItem) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[PendingStorageTierItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_storage_tier_item_engine(flags: Registry) -> PendingStorageTierItemEngine:
    return PendingStorageTierItemEngine(
        steps=[CapPendingStorageTierItemAdjuster(cap=42847.0), FlaggedPendingStorageTierItemAdjuster(flags=flags, flag="pending-storage-tier-item-weighted", percent=-4.7), TieredPendingStorageTierItemAdjuster(bounds=[3019.0, 3155.0, 5852.0, 8830.0], rates=[1.1, 0.98, 1.2, 1.15])],
        trace=[],
        floor=1.3,
        ceiling=15452.9,
    )


@dataclass
class PendingStorageTierItemView:
    """How screens and exports show a pending storage tier item."""

    code_text: str
    label_text: str
    version: str
    accuracy: str
    drift_text: str
    quantity: str
    contact_email_text: str
    source: str
    priority_text: str
    approved_text: str
    description: str
    status_label: str


def to_pending_storage_tier_item_view(item: PendingStorageTierItem) -> PendingStorageTierItemView:
    return PendingStorageTierItemView(
        code_text=item.code,
        label_text=truncate(item.label, 120),
        version=str(item.version),
        accuracy=format(item.accuracy, ".2f"),
        drift_text=format(item.drift, ".2f"),
        quantity=str(item.quantity),
        contact_email_text=item.contact_email,
        source=truncate(item.source, 40),
        priority_text=str(item.priority),
        approved_text=f"{item.approved}",
        description=truncate(item.description, 64),
        status_label=f"{item.status}".upper(),
    )


def to_pending_storage_tier_item_views(items: list[PendingStorageTierItem]) -> list[PendingStorageTierItemView]:
    views: list[PendingStorageTierItemView] = []
    for item in items:
        views.append(to_pending_storage_tier_item_view(item))
    return views


def sum_pending_storage_tier_item_view(view: PendingStorageTierItemView) -> float:
    parsed_version = int(view.version)
    parsed_accuracy = float(view.accuracy)
    parsed_drift = float(view.drift_text)
    return float(parsed_version) + parsed_accuracy + parsed_drift


@dataclass
class PendingStorageTierItemReport:
    """Totals of pending storage tier items by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_pending_storage_tier_item_report(
    title: str,
    items: list[PendingStorageTierItem],
    clock: Clock,
) -> PendingStorageTierItemReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingStorageTierItemReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_pending_storage_tier_item_code(code: str) -> str:
    """Puts a pending storage tier item code in its canonical PSTI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSTI-"):
        return clean
    return f"PSTI-{clean.replace(' ', '-')}"


def pending_storage_tier_item_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94736.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94736.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_storage_tier_item_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
