"""Scheduled mapping targets: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.entry.cursor_entry import CursorEntry, normalize_cursor_entry_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ScheduledMappingTargetStatus(StrEnum):
    """Where a scheduled mapping target is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledMappingTarget:
    """A scheduled mapping target. Its code is unique within a tenant."""

    code: str
    label: str
    ratio: float
    region: str
    quantity: int
    status: ScheduledMappingTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMappingTargetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMappingTargetStatus) -> bool:
        match self.status:
            case ScheduledMappingTargetStatus.DRAFT:
                return next_ == ScheduledMappingTargetStatus.PENDING
            case ScheduledMappingTargetStatus.PENDING:
                return next_ == ScheduledMappingTargetStatus.ACTIVE
            case ScheduledMappingTargetStatus.ACTIVE:
                return next_ == ScheduledMappingTargetStatus.SUSPENDED
            case ScheduledMappingTargetStatus.SUSPENDED:
                match next_:
                    case ScheduledMappingTargetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledMappingTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled mapping target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_exposure(self) -> float:
        return round(self.ratio + float(self.quantity), 2)

    def copy(self) -> ScheduledMappingTarget:
        return ScheduledMappingTarget(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            region=self.region,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_scheduled_mapping_target(code: str, label: str) -> ScheduledMappingTarget:
    """Starts a scheduled mapping target in status draft."""
    return ScheduledMappingTarget(
        code=code,
        label=label,
        ratio=0.0,
        region="",
        quantity=0,
        status=ScheduledMappingTargetStatus.DRAFT,
    )


class ScheduledMappingTargetRule(Protocol):
    """A rule a scheduled mapping target must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMappingTarget) -> list[str]: ...


@dataclass
class ScheduledMappingTargetRequiredLabelRule:
    message: str

    def check(self, item: ScheduledMappingTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMappingTargetRequiredCodeRule:
    message: str

    def check(self, item: ScheduledMappingTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMappingTargetAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ScheduledMappingTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class ScheduledMappingTargetRegionLengthRule:
    max_length: int

    def check(self, item: ScheduledMappingTarget) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMappingTargetLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledMappingTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMappingTargetValidator:
    """Runs every rule of a scheduled mapping target."""

    rules: list[ScheduledMappingTargetRule]

    def validate(self, item: ScheduledMappingTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledMappingTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMappingTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_mapping_target_validator() -> ScheduledMappingTargetValidator:
    return ScheduledMappingTargetValidator(
        rules=[ScheduledMappingTargetRequiredLabelRule(message="scheduled mapping target needs this field"), ScheduledMappingTargetRequiredCodeRule(message="scheduled mapping target needs a value"), ScheduledMappingTargetAllowedLabelRule(allowed=["rolling", "weighted"]), ScheduledMappingTargetRegionLengthRule(max_length=1000), ScheduledMappingTargetLabelLengthRule(max_length=86400)],
    )


class ScheduledMappingTargetStore(Protocol):
    """Keeps scheduled mapping targets by code."""

    def find(self, code: str) -> ScheduledMappingTarget | None: ...

    def save(self, item: ScheduledMappingTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledMappingTarget]: ...


@dataclass
class MemoryScheduledMappingTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledMappingTarget]
    order: list[str]

    def find(self, code: str) -> ScheduledMappingTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledMappingTarget) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[ScheduledMappingTarget]:
        out: list[ScheduledMappingTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_mapping_target_store() -> ScheduledMappingTargetStore:
    return MemoryScheduledMappingTargetStore(items={}, order=[])


@dataclass
class CachedScheduledMappingTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledMappingTargetStore
    entries: dict[str, ScheduledMappingTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledMappingTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledMappingTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledMappingTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledMappingTarget]:
        return self.inner.list()


def new_cached_scheduled_mapping_target_store(
    inner: MemoryScheduledMappingTargetStore,
    ttl: int,
    clock: Clock,
) -> ScheduledMappingTargetStore:
    return CachedScheduledMappingTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledMappingTargetQuery:
    """Selects scheduled mapping targets. Empty fields match all."""

    region: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledMappingTarget) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledMappingTarget]) -> list[ScheduledMappingTarget]:
        matched: list[ScheduledMappingTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_mapping_targets(
    store: ScheduledMappingTargetStore,
    query: ScheduledMappingTargetQuery,
) -> list[ScheduledMappingTarget]:
    return query.apply(store.list())


class ScheduledMappingTargetAdjuster(Protocol):
    """One step of the scheduled mapping target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledMappingTarget, value: float) -> float: ...


@dataclass
class CapScheduledMappingTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledMappingTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedScheduledMappingTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledMappingTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledMappingTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledMappingTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledMappingTargetRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: ScheduledMappingTarget, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class RoundingScheduledMappingTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledMappingTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledMappingTargetEngine:
    """Runs the scheduled mapping target steps in order and keeps a trace of each."""

    steps: list[ScheduledMappingTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledMappingTarget) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[ScheduledMappingTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_mapping_target_engine(flags: Registry) -> ScheduledMappingTargetEngine:
    return ScheduledMappingTargetEngine(
        steps=[CapScheduledMappingTargetAdjuster(cap=6893.0), FlaggedScheduledMappingTargetAdjuster(flags=flags, flag="scheduled-mapping-target-legacy", percent=3.7), MinimumScheduledMappingTargetAdjuster(minimum=48.8), ScheduledMappingTargetRatioOffsetAdjuster(weight=0.44), RoundingScheduledMappingTargetAdjuster(step=1.0)],
        trace=[],
        floor=4.9,
        ceiling=64417.4,
    )


@dataclass
class ScheduledMappingTargetView:
    """How screens and exports show a scheduled mapping target."""

    code: str
    label_text: str
    ratio: str
    region_text: str
    quantity: str
    status_label: str


def to_scheduled_mapping_target_view(item: ScheduledMappingTarget) -> ScheduledMappingTargetView:
    return ScheduledMappingTargetView(
        code=item.code,
        label_text=item.label,
        ratio=format(item.ratio, ".2f"),
        region_text=item.region,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_mapping_target_views(items: list[ScheduledMappingTarget]) -> list[ScheduledMappingTargetView]:
    views: list[ScheduledMappingTargetView] = []
    for item in items:
        views.append(to_scheduled_mapping_target_view(item))
    return views


def sum_scheduled_mapping_target_view(view: ScheduledMappingTargetView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_quantity = int(view.quantity)
    return parsed_ratio + float(parsed_quantity)


def scheduled_mapping_target_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_scheduled_mapping_target(score: float) -> str:
    """Names the band a scheduled mapping target score falls in."""
    if score < 54.2:
        return "ok"
    if score < 62.0:
        return "critical"
    if score < 80.8:
        return "elevated"
    if score < 91.8:
        return "minimal"
    return "medium"


def scheduled_mapping_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28766.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28766.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_cursor_entries_for_target(items: list[CursorEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_scheduled_mapping_targets_from_entry(items: list[CursorEntry]) -> list[ScheduledMappingTarget]:
    out: list[ScheduledMappingTarget] = []
    for item in items:
        derived = new_scheduled_mapping_target(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def assign_scheduled_mapping_target(item: ScheduledMappingTarget) -> str:
    return normalize_cursor_entry_code(item.code)
