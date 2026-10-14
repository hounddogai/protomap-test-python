"""Adaptive view manifests: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveViewManifestStatus(StrEnum):
    """Where a adaptive view manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveViewManifest:
    """A adaptive view manifest as the view team keeps it."""

    code: str
    name: str
    batch_size: int
    priority: int
    unit: str
    status: AdaptiveViewManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveViewManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveViewManifestStatus) -> bool:
        match self.status:
            case AdaptiveViewManifestStatus.DRAFT:
                match next_:
                    case AdaptiveViewManifestStatus.SUSPENDED | AdaptiveViewManifestStatus.CLOSED:
                        return True
                return False
            case AdaptiveViewManifestStatus.PENDING:
                match next_:
                    case AdaptiveViewManifestStatus.ACTIVE | AdaptiveViewManifestStatus.CLOSED:
                        return True
                return False
            case AdaptiveViewManifestStatus.ACTIVE:
                match next_:
                    case AdaptiveViewManifestStatus.CLOSED:
                        return True
                return False
            case AdaptiveViewManifestStatus.SUSPENDED:
                return next_ == AdaptiveViewManifestStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveViewManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive view manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive view manifest'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.priority) + float(self.batch_size), 2)

    def copy(self) -> AdaptiveViewManifest:
        return AdaptiveViewManifest(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            priority=self.priority,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_adaptive_view_manifest(code: str, name: str) -> AdaptiveViewManifest:
    """Starts a adaptive view manifest in status draft."""
    return AdaptiveViewManifest(
        code=code,
        name=name,
        batch_size=0,
        priority=0,
        unit="",
        status=AdaptiveViewManifestStatus.DRAFT,
    )


class AdaptiveViewManifestRule(Protocol):
    """A rule a adaptive view manifest must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveViewManifest) -> list[str]: ...


@dataclass
class AdaptiveViewManifestUnitLengthRule:
    max_length: int

    def check(self, item: AdaptiveViewManifest) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveViewManifestRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveViewManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveViewManifestCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveViewManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveViewManifestPriorityRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveViewManifest) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveViewManifestAllowedNameRule:
    allowed: list[str]

    def check(self, item: AdaptiveViewManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is expired"]
        return []


@dataclass
class AdaptiveViewManifestValidator:
    """Runs every rule of a adaptive view manifest."""

    rules: list[AdaptiveViewManifestRule]

    def validate(self, item: AdaptiveViewManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveViewManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveViewManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_view_manifest_validator() -> AdaptiveViewManifestValidator:
    return AdaptiveViewManifestValidator(
        rules=[AdaptiveViewManifestUnitLengthRule(max_length=3600), AdaptiveViewManifestRequiredCodeRule(message="adaptive view manifest needs an entry"), AdaptiveViewManifestCodeLengthRule(max_length=86400), AdaptiveViewManifestPriorityRangeRule(min=16, max=16), AdaptiveViewManifestAllowedNameRule(allowed=["seasonal"])],
    )


class AdaptiveViewManifestStore(Protocol):
    """Keeps adaptive view manifests by code."""

    def find(self, code: str) -> AdaptiveViewManifest | None: ...

    def save(self, item: AdaptiveViewManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveViewManifest]: ...


@dataclass
class MemoryAdaptiveViewManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveViewManifest]
    order: list[str]

    def find(self, code: str) -> AdaptiveViewManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveViewManifest) -> None:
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

    def list(self) -> list[AdaptiveViewManifest]:
        out: list[AdaptiveViewManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_view_manifest_store() -> AdaptiveViewManifestStore:
    return MemoryAdaptiveViewManifestStore(items={}, order=[])


@dataclass
class CachedAdaptiveViewManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveViewManifestStore
    entries: dict[str, AdaptiveViewManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveViewManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveViewManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveViewManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveViewManifest]:
        return self.inner.list()


def new_cached_adaptive_view_manifest_store(
    inner: MemoryAdaptiveViewManifestStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveViewManifestStore:
    return CachedAdaptiveViewManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveViewManifestQuery:
    """Selects adaptive view manifests. Empty fields match all."""

    unit: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveViewManifest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveViewManifest]) -> list[AdaptiveViewManifest]:
        matched: list[AdaptiveViewManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_view_manifests(
    store: AdaptiveViewManifestStore,
    query: AdaptiveViewManifestQuery,
) -> list[AdaptiveViewManifest]:
    return query.apply(store.list())


class AdaptiveViewManifestFactor(Protocol):
    """One step of the adaptive view manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveViewManifest, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveViewManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveViewManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveViewManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveViewManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentAdaptiveViewManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveViewManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitAdaptiveViewManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: AdaptiveViewManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveViewManifestEngine:
    """Runs the adaptive view manifest steps in order and keeps a trace of each."""

    steps: list[AdaptiveViewManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveViewManifest) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveViewManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_view_manifest_engine(flags: Registry) -> AdaptiveViewManifestEngine:
    return AdaptiveViewManifestEngine(
        steps=[FlaggedAdaptiveViewManifestAdjuster(flags=flags, flag="adaptive-view-manifest-batched", percent=10.0), RoundingAdaptiveViewManifestAdjuster(step=1.0), PercentAdaptiveViewManifestAdjuster(percent=4.6), UnitAdaptiveViewManifestAdjuster(factors={"east": 1.26, "north": 0.85, "south": 1.33})],
        trace=[],
        floor=3.6,
        ceiling=26170.5,
    )


@dataclass
class AdaptiveViewManifestReport:
    """Totals of adaptive view manifests by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_adaptive_view_manifest_report(
    title: str,
    items: list[AdaptiveViewManifest],
    clock: Clock,
) -> AdaptiveViewManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveViewManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveViewManifestDesk:
    """Moves adaptive view manifests through their life cycle and keeps a journal of what it did."""

    store: AdaptiveViewManifestStore
    validator: AdaptiveViewManifestValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveViewManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive view manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveViewManifestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive view manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveViewManifestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive view manifest {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_view_manifest_desk(
    store: AdaptiveViewManifestStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveViewManifestDesk:
    return AdaptiveViewManifestDesk(
        store=store,
        validator=default_adaptive_view_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_view_manifest_engine(flags),
    )


def merge_adaptive_view_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_adaptive_view_manifest(score: float) -> str:
    """Names the band a adaptive view manifest score falls in."""
    if score < 59.6:
        return "watch"
    if score < 63.2:
        return "ok"
    return "critical"


def adaptive_view_manifest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
