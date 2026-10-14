"""Legacy export allocations: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyExportAllocationStatus(StrEnum):
    """Where a legacy export allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyExportAllocation:
    """A legacy export allocation as the export team keeps it."""

    code: str
    name: str
    timezone: str
    country: str
    batch_size: int
    null_ratio: float
    owner_team: str
    label: str
    status: LegacyExportAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExportAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyExportAllocationStatus) -> bool:
        match self.status:
            case LegacyExportAllocationStatus.PROPOSED:
                return next_ == LegacyExportAllocationStatus.APPROVED
            case LegacyExportAllocationStatus.APPROVED:
                return next_ == LegacyExportAllocationStatus.WITHDRAWN
            case LegacyExportAllocationStatus.REJECTED:
                match next_:
                    case LegacyExportAllocationStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyExportAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy export allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy export allocation'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.batch_size) - self.null_ratio, 2)

    def copy(self) -> LegacyExportAllocation:
        return LegacyExportAllocation(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            country=self.country,
            batch_size=self.batch_size,
            null_ratio=self.null_ratio,
            owner_team=self.owner_team,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_legacy_export_allocation(code: str, name: str) -> LegacyExportAllocation:
    """Starts a legacy export allocation in status proposed."""
    return LegacyExportAllocation(
        code=code,
        name=name,
        timezone="",
        country="",
        batch_size=0,
        null_ratio=0.0,
        owner_team="",
        label="",
        status=LegacyExportAllocationStatus.PROPOSED,
    )


class LegacyExportAllocationRule(Protocol):
    """A rule a legacy export allocation must pass. Check returns its problems, or none."""

    def check(self, item: LegacyExportAllocation) -> list[str]: ...


@dataclass
class LegacyExportAllocationCodeLengthRule:
    max_length: int

    def check(self, item: LegacyExportAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExportAllocationTimezoneLengthRule:
    max_length: int

    def check(self, item: LegacyExportAllocation) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExportAllocationRequiredCodeRule:
    message: str

    def check(self, item: LegacyExportAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExportAllocationCountryLengthRule:
    max_length: int

    def check(self, item: LegacyExportAllocation) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExportAllocationNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: LegacyExportAllocation) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class LegacyExportAllocationBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: LegacyExportAllocation) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyExportAllocationValidator:
    """Runs every rule of a legacy export allocation."""

    rules: list[LegacyExportAllocationRule]

    def validate(self, item: LegacyExportAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyExportAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyExportAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_export_allocation_validator() -> LegacyExportAllocationValidator:
    return LegacyExportAllocationValidator(
        rules=[LegacyExportAllocationCodeLengthRule(max_length=86400), LegacyExportAllocationTimezoneLengthRule(max_length=64), LegacyExportAllocationRequiredCodeRule(message="legacy export allocation needs an entry"), LegacyExportAllocationCountryLengthRule(max_length=32), LegacyExportAllocationNullRatioRangeRule(min=8.1, max=1203.9), LegacyExportAllocationBatchSizeRangeRule(min=16, max=16)],
    )


class LegacyExportAllocationStore(Protocol):
    """Keeps legacy export allocations by code."""

    def find(self, code: str) -> LegacyExportAllocation | None: ...

    def save(self, item: LegacyExportAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyExportAllocation]: ...


@dataclass
class MemoryLegacyExportAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyExportAllocation]
    order: list[str]

    def find(self, code: str) -> LegacyExportAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyExportAllocation) -> None:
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

    def list(self) -> list[LegacyExportAllocation]:
        out: list[LegacyExportAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_export_allocation_store() -> LegacyExportAllocationStore:
    return MemoryLegacyExportAllocationStore(items={}, order=[])


@dataclass
class CachedLegacyExportAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyExportAllocationStore
    entries: dict[str, LegacyExportAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyExportAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyExportAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyExportAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyExportAllocation]:
        return self.inner.list()


def new_cached_legacy_export_allocation_store(
    inner: MemoryLegacyExportAllocationStore,
    ttl: int,
    clock: Clock,
) -> LegacyExportAllocationStore:
    return CachedLegacyExportAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyExportAllocationQuery:
    """Selects legacy export allocations. Empty fields match all."""

    country: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyExportAllocation) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyExportAllocation]) -> list[LegacyExportAllocation]:
        matched: list[LegacyExportAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_export_allocations(
    store: LegacyExportAllocationStore,
    query: LegacyExportAllocationQuery,
) -> list[LegacyExportAllocation]:
    return query.apply(store.list())


class LegacyExportAllocationStep(Protocol):
    """One step of the legacy export allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyExportAllocation, value: float) -> float: ...


@dataclass
class FlaggedLegacyExportAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyExportAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyExportAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyExportAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLegacyExportAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyExportAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyExportAllocationBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: LegacyExportAllocation, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class CountryLegacyExportAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: LegacyExportAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyExportAllocationEngine:
    """Runs the legacy export allocation steps in order and keeps a trace of each."""

    steps: list[LegacyExportAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyExportAllocation) -> float:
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

    def evaluate_all(self, items: list[LegacyExportAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_export_allocation_engine(flags: Registry) -> LegacyExportAllocationEngine:
    return LegacyExportAllocationEngine(
        steps=[FlaggedLegacyExportAllocationAdjuster(flags=flags, flag="legacy-export-allocation-weighted", percent=-0.8), CapLegacyExportAllocationAdjuster(cap=28406.0), RoundingLegacyExportAllocationAdjuster(step=0.5), LegacyExportAllocationBatchSizeOffsetAdjuster(weight=0.83), CountryLegacyExportAllocationAdjuster(factors={"retail": 1.04})],
        trace=[],
        floor=2.9,
        ceiling=85484.4,
    )


def legacy_export_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def normalize_legacy_export_allocation_code(code: str) -> str:
    """Puts a legacy export allocation code in its canonical LEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LEA-"):
        return clean
    return f"LEA-{clean.replace(' ', '-')}"


def probe_legacy_export_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-export-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_export_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
