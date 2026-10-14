"""Domain slots: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DomainSlotStatus(StrEnum):
    """Where a domain slot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DomainSlot:
    """A domain slot. Its code is unique within a tenant."""

    code: str
    label: str
    approved: bool
    weight: float
    watermark: int
    freshness_hours: int
    score: float
    status: DomainSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainSlotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DomainSlotStatus) -> bool:
        match self.status:
            case DomainSlotStatus.PLANNED:
                match next_:
                    case DomainSlotStatus.IN_PROGRESS | DomainSlotStatus.COMPLETED:
                        return True
                return False
            case DomainSlotStatus.SCHEDULED:
                return next_ == DomainSlotStatus.IN_PROGRESS or next_ == DomainSlotStatus.CANCELLED
            case DomainSlotStatus.IN_PROGRESS:
                match next_:
                    case DomainSlotStatus.COMPLETED | DomainSlotStatus.CANCELLED:
                        return True
                return False
            case DomainSlotStatus.COMPLETED:
                match next_:
                    case DomainSlotStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_value(self) -> float:
        return round(float(self.watermark) - self.weight, 2)

    def copy(self) -> DomainSlot:
        return DomainSlot(
            code=self.code,
            label=self.label,
            approved=self.approved,
            weight=self.weight,
            watermark=self.watermark,
            freshness_hours=self.freshness_hours,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_domain_slot(code: str, label: str) -> DomainSlot:
    """Starts a domain slot in status planned."""
    return DomainSlot(
        code=code,
        label=label,
        approved=False,
        weight=0.0,
        watermark=0,
        freshness_hours=0,
        score=0.0,
        status=DomainSlotStatus.PLANNED,
    )


class DomainSlotRule(Protocol):
    """A rule a domain slot must pass. Check returns its problems, or none."""

    def check(self, item: DomainSlot) -> list[str]: ...


@dataclass
class DomainSlotLabelLengthRule:
    max_length: int

    def check(self, item: DomainSlot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainSlotRequiredCodeRule:
    message: str

    def check(self, item: DomainSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainSlotApprovedGuardRule:
    limit: float

    def check(self, item: DomainSlot) -> list[str]:
        if item.approved and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while approved"]
        return []


@dataclass
class DomainSlotWeightRangeRule:
    min: float
    max: float

    def check(self, item: DomainSlot) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class DomainSlotValidator:
    """Runs every rule of a domain slot."""

    rules: list[DomainSlotRule]

    def validate(self, item: DomainSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_slot_validator() -> DomainSlotValidator:
    return DomainSlotValidator(
        rules=[DomainSlotLabelLengthRule(max_length=16), DomainSlotRequiredCodeRule(message="domain slot needs this field"), DomainSlotApprovedGuardRule(limit=8.0), DomainSlotWeightRangeRule(min=3.7, max=818.2)],
    )


class DomainSlotStore(Protocol):
    """Keeps domain slots by code."""

    def find(self, code: str) -> DomainSlot | None: ...

    def save(self, item: DomainSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainSlot]: ...


@dataclass
class MemoryDomainSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainSlot]
    order: list[str]

    def find(self, code: str) -> DomainSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainSlot) -> None:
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

    def list(self) -> list[DomainSlot]:
        out: list[DomainSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_slot_store() -> DomainSlotStore:
    return MemoryDomainSlotStore(items={}, order=[])


@dataclass
class CachedDomainSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainSlotStore
    entries: dict[str, DomainSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainSlot]:
        return self.inner.list()


def new_cached_domain_slot_store(inner: MemoryDomainSlotStore, ttl: int, clock: Clock) -> DomainSlotStore:
    return CachedDomainSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainSlotQuery:
    """Selects domain slots. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: DomainSlot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainSlot]) -> list[DomainSlot]:
        matched: list[DomainSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_slots(store: DomainSlotStore, query: DomainSlotQuery) -> list[DomainSlot]:
    return query.apply(store.list())


class DomainSlotModifier(Protocol):
    """One step of the domain slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainSlot, value: float) -> float: ...


@dataclass
class MinimumDomainSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelDomainSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DomainSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDomainSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DomainSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredDomainSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DomainSlotEngine:
    """Runs the domain slot steps in order and keeps a trace of each."""

    steps: list[DomainSlotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DomainSlot) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[DomainSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_domain_slot_engine() -> DomainSlotEngine:
    return DomainSlotEngine(
        steps=[MinimumDomainSlotAdjuster(minimum=10.2), LabelDomainSlotAdjuster(factors={"west": 1.07, "online": 1.38, "north": 1.09}), RoundingDomainSlotAdjuster(step=0.25), TieredDomainSlotAdjuster(bounds=[2882.0, 6070.0, 8576.0], rates=[0.84, 1.18, 0.88])],
        trace=[],
        floor=1.4,
        ceiling=33621.5,
    )


@dataclass
class DomainSlotReport:
    """Totals of domain slots by label."""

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


def build_domain_slot_report(title: str, items: list[DomainSlot], clock: Clock) -> DomainSlotReport:
    groups: dict[str, list[DomainSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DomainSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return DomainSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def domain_slot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_domain_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
