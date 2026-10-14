"""Regional snapshot allocations: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RegionalSnapshotAllocationStatus(StrEnum):
    """Where a regional snapshot allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalSnapshotAllocation:
    """One regional snapshot allocation, with what the planners need to act on it."""

    code: str
    name: str
    sequence: int
    dataset_id: str
    active: bool
    unit: str
    feature_name: str
    country: str
    status: RegionalSnapshotAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalSnapshotAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalSnapshotAllocationStatus) -> bool:
        match self.status:
            case RegionalSnapshotAllocationStatus.OPEN:
                return next_ == RegionalSnapshotAllocationStatus.RESOLVED
            case RegionalSnapshotAllocationStatus.IN_REVIEW:
                match next_:
                    case RegionalSnapshotAllocationStatus.RESOLVED:
                        return True
                return False
            case RegionalSnapshotAllocationStatus.RESOLVED:
                match next_:
                    case RegionalSnapshotAllocationStatus.REOPENED | RegionalSnapshotAllocationStatus.ARCHIVED:
                        return True
                return False
            case RegionalSnapshotAllocationStatus.REOPENED:
                match next_:
                    case RegionalSnapshotAllocationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalSnapshotAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional snapshot allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.sequence)

    def copy(self) -> RegionalSnapshotAllocation:
        return RegionalSnapshotAllocation(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            dataset_id=self.dataset_id,
            active=self.active,
            unit=self.unit,
            feature_name=self.feature_name,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_regional_snapshot_allocation(code: str, name: str) -> RegionalSnapshotAllocation:
    """Starts a regional snapshot allocation in status open."""
    return RegionalSnapshotAllocation(
        code=code,
        name=name,
        sequence=0,
        dataset_id="",
        active=False,
        unit="",
        feature_name="",
        country="",
        status=RegionalSnapshotAllocationStatus.OPEN,
    )


class RegionalSnapshotAllocationRule(Protocol):
    """A rule a regional snapshot allocation must pass. Check returns its problems, or none."""

    def check(self, item: RegionalSnapshotAllocation) -> list[str]: ...


@dataclass
class RegionalSnapshotAllocationDatasetIdLengthRule:
    max_length: int

    def check(self, item: RegionalSnapshotAllocation) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalSnapshotAllocationCodeLengthRule:
    max_length: int

    def check(self, item: RegionalSnapshotAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalSnapshotAllocationAllowedCountryRule:
    allowed: list[str]

    def check(self, item: RegionalSnapshotAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is below minimum"]
        return []


@dataclass
class RegionalSnapshotAllocationSequenceRangeRule:
    min: int
    max: int

    def check(self, item: RegionalSnapshotAllocation) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class RegionalSnapshotAllocationValidator:
    """Runs every rule of a regional snapshot allocation."""

    rules: list[RegionalSnapshotAllocationRule]

    def validate(self, item: RegionalSnapshotAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalSnapshotAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalSnapshotAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_snapshot_allocation_validator() -> RegionalSnapshotAllocationValidator:
    return RegionalSnapshotAllocationValidator(
        rules=[RegionalSnapshotAllocationDatasetIdLengthRule(max_length=80), RegionalSnapshotAllocationCodeLengthRule(max_length=16), RegionalSnapshotAllocationAllowedCountryRule(allowed=["primary", "regional", "capped"]), RegionalSnapshotAllocationSequenceRangeRule(min=80, max=1000)],
    )


class RegionalSnapshotAllocationStore(Protocol):
    """Keeps regional snapshot allocations by code."""

    def find(self, code: str) -> RegionalSnapshotAllocation | None: ...

    def save(self, item: RegionalSnapshotAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalSnapshotAllocation]: ...


@dataclass
class MemoryRegionalSnapshotAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalSnapshotAllocation]
    order: list[str]

    def find(self, code: str) -> RegionalSnapshotAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalSnapshotAllocation) -> None:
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

    def list(self) -> list[RegionalSnapshotAllocation]:
        out: list[RegionalSnapshotAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_snapshot_allocation_store() -> RegionalSnapshotAllocationStore:
    return MemoryRegionalSnapshotAllocationStore(items={}, order=[])


@dataclass
class CachedRegionalSnapshotAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalSnapshotAllocationStore
    entries: dict[str, RegionalSnapshotAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalSnapshotAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalSnapshotAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalSnapshotAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalSnapshotAllocation]:
        return self.inner.list()


def new_cached_regional_snapshot_allocation_store(
    inner: MemoryRegionalSnapshotAllocationStore,
    ttl: int,
    clock: Clock,
) -> RegionalSnapshotAllocationStore:
    return CachedRegionalSnapshotAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalSnapshotAllocationQuery:
    """Selects regional snapshot allocations. Empty fields match all."""

    unit: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalSnapshotAllocation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalSnapshotAllocation]) -> list[RegionalSnapshotAllocation]:
        matched: list[RegionalSnapshotAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_snapshot_allocations(
    store: RegionalSnapshotAllocationStore,
    query: RegionalSnapshotAllocationQuery,
) -> list[RegionalSnapshotAllocation]:
    return query.apply(store.list())


class RegionalSnapshotAllocationStep(Protocol):
    """One step of the regional snapshot allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalSnapshotAllocation, value: float) -> float: ...


@dataclass
class UnitRegionalSnapshotAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: RegionalSnapshotAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRegionalSnapshotAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalSnapshotAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalSnapshotAllocationSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: RegionalSnapshotAllocation, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class MinimumRegionalSnapshotAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalSnapshotAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRegionalSnapshotAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalSnapshotAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalSnapshotAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalSnapshotAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalSnapshotAllocationEngine:
    """Runs the regional snapshot allocation steps in order and keeps a trace of each."""

    steps: list[RegionalSnapshotAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalSnapshotAllocation) -> float:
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

    def evaluate_all(self, items: list[RegionalSnapshotAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_snapshot_allocation_engine(flags: Registry) -> RegionalSnapshotAllocationEngine:
    return RegionalSnapshotAllocationEngine(
        steps=[UnitRegionalSnapshotAllocationAdjuster(factors={"east": 1.39, "south": 1.39}), FlaggedRegionalSnapshotAllocationAdjuster(flags=flags, flag="regional-snapshot-allocation-seasonal", percent=8.5), RegionalSnapshotAllocationSequenceOffsetAdjuster(weight=0.97), MinimumRegionalSnapshotAllocationAdjuster(minimum=29.7), RoundingRegionalSnapshotAllocationAdjuster(step=0.1), PercentRegionalSnapshotAllocationAdjuster(percent=8.6)],
        trace=[],
        floor=2.1,
        ceiling=78768.1,
    )


@dataclass
class RegionalSnapshotAllocationView:
    """How screens and exports show a regional snapshot allocation."""

    code: str
    name_text: str
    sequence_text: str
    dataset_id: str
    active: str
    unit_text: str
    feature_name_text: str
    country_text: str
    status_label: str


def to_regional_snapshot_allocation_view(item: RegionalSnapshotAllocation) -> RegionalSnapshotAllocationView:
    return RegionalSnapshotAllocationView(
        code=item.code,
        name_text=item.name,
        sequence_text=str(item.sequence),
        dataset_id=item.dataset_id,
        active=f"{item.active}",
        unit_text=item.unit,
        feature_name_text=item.feature_name,
        country_text=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_regional_snapshot_allocation_views(
    items: list[RegionalSnapshotAllocation],
) -> list[RegionalSnapshotAllocationView]:
    views: list[RegionalSnapshotAllocationView] = []
    for item in items:
        views.append(to_regional_snapshot_allocation_view(item))
    return views


def sum_regional_snapshot_allocation_view(view: RegionalSnapshotAllocationView) -> float:
    parsed_sequence = int(view.sequence_text)
    return float(parsed_sequence)


def regional_snapshot_allocation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def regional_snapshot_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_regional_snapshot_allocation_code(code: str) -> str:
    """Puts a regional snapshot allocation code in its canonical RSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSA-"):
        return clean
    return f"RSA-{clean.replace(' ', '-')}"
