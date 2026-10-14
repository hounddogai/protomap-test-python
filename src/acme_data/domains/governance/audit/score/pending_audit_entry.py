"""Pending audit entries: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class PendingAuditEntryStatus(StrEnum):
    """Where a pending audit entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingAuditEntry:
    """The record of a pending audit entry and its current status."""

    code: str
    name: str
    ratio: float
    null_ratio: float
    label: str
    grace_days: int
    discount: float
    maximum: float
    freshness_hours: int
    weight: float
    status: PendingAuditEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingAuditEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingAuditEntryStatus) -> bool:
        match self.status:
            case PendingAuditEntryStatus.PLANNED:
                match next_:
                    case PendingAuditEntryStatus.IN_PROGRESS | PendingAuditEntryStatus.CANCELLED:
                        return True
                return False
            case PendingAuditEntryStatus.SCHEDULED:
                match next_:
                    case PendingAuditEntryStatus.COMPLETED:
                        return True
                return False
            case PendingAuditEntryStatus.IN_PROGRESS:
                match next_:
                    case PendingAuditEntryStatus.COMPLETED | PendingAuditEntryStatus.CANCELLED:
                        return True
                return False
            case PendingAuditEntryStatus.COMPLETED:
                return next_ == PendingAuditEntryStatus.CANCELLED
        return False

    def move_to(self, next_: PendingAuditEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending audit entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending audit entry'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.discount - self.maximum, 2)

    def copy(self) -> PendingAuditEntry:
        return PendingAuditEntry(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            null_ratio=self.null_ratio,
            label=self.label,
            grace_days=self.grace_days,
            discount=self.discount,
            maximum=self.maximum,
            freshness_hours=self.freshness_hours,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_audit_entry(code: str, name: str) -> PendingAuditEntry:
    """Starts a pending audit entry in status planned."""
    return PendingAuditEntry(
        code=code,
        name=name,
        ratio=0.0,
        null_ratio=0.0,
        label="",
        grace_days=0,
        discount=0.0,
        maximum=0.0,
        freshness_hours=0,
        weight=0.0,
        status=PendingAuditEntryStatus.PLANNED,
    )


class PendingAuditEntryRule(Protocol):
    """A rule a pending audit entry must pass. Check returns its problems, or none."""

    def check(self, item: PendingAuditEntry) -> list[str]: ...


@dataclass
class PendingAuditEntryRequiredCodeRule:
    message: str

    def check(self, item: PendingAuditEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAuditEntryRatioRangeRule:
    min: float
    max: float

    def check(self, item: PendingAuditEntry) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingAuditEntryCodePrefixRule:
    prefix: str

    def check(self, item: PendingAuditEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingAuditEntryValidator:
    """Runs every rule of a pending audit entry."""

    rules: list[PendingAuditEntryRule]

    def validate(self, item: PendingAuditEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingAuditEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingAuditEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_audit_entry_validator() -> PendingAuditEntryValidator:
    return PendingAuditEntryValidator(
        rules=[PendingAuditEntryRequiredCodeRule(message="pending audit entry needs an entry"), PendingAuditEntryRatioRangeRule(min=9.9, max=1817.0), PendingAuditEntryCodePrefixRule(prefix="Q")],
    )


class PendingAuditEntryStore(Protocol):
    """Keeps pending audit entries by code."""

    def find(self, code: str) -> PendingAuditEntry | None: ...

    def save(self, item: PendingAuditEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingAuditEntry]: ...


@dataclass
class MemoryPendingAuditEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingAuditEntry]
    order: list[str]

    def find(self, code: str) -> PendingAuditEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingAuditEntry) -> None:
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

    def list(self) -> list[PendingAuditEntry]:
        out: list[PendingAuditEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_audit_entry_store() -> PendingAuditEntryStore:
    return MemoryPendingAuditEntryStore(items={}, order=[])


@dataclass
class CachedPendingAuditEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingAuditEntryStore
    entries: dict[str, PendingAuditEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingAuditEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingAuditEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingAuditEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingAuditEntry]:
        return self.inner.list()


def new_cached_pending_audit_entry_store(
    inner: MemoryPendingAuditEntryStore,
    ttl: int,
    clock: Clock,
) -> PendingAuditEntryStore:
    return CachedPendingAuditEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PendingAuditEntryQuery:
    """Selects pending audit entries. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingAuditEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingAuditEntry]) -> list[PendingAuditEntry]:
        matched: list[PendingAuditEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_audit_entries(
    store: PendingAuditEntryStore,
    query: PendingAuditEntryQuery,
) -> list[PendingAuditEntry]:
    return query.apply(store.list())


class PendingAuditEntryModifier(Protocol):
    """One step of the pending audit entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingAuditEntry, value: float) -> float: ...


@dataclass
class RoundingPendingAuditEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingAuditEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingAuditEntryWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: PendingAuditEntry, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class MinimumPendingAuditEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingAuditEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedPendingAuditEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingAuditEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentPendingAuditEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingAuditEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NamePendingAuditEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PendingAuditEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingAuditEntryEngine:
    """Runs the pending audit entry steps in order and keeps a trace of each."""

    steps: list[PendingAuditEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingAuditEntry) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[PendingAuditEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_audit_entry_engine(flags: Registry) -> PendingAuditEntryEngine:
    return PendingAuditEntryEngine(
        steps=[RoundingPendingAuditEntryAdjuster(step=0.25), PendingAuditEntryWeightOffsetAdjuster(weight=0.24), MinimumPendingAuditEntryAdjuster(minimum=8.7), FlaggedPendingAuditEntryAdjuster(flags=flags, flag="pending-audit-entry-weighted", percent=-3.3), PercentPendingAuditEntryAdjuster(percent=-4.0), NamePendingAuditEntryAdjuster(factors={"east": 1.2, "online": 1.09})],
        trace=[],
        floor=1.6,
        ceiling=56426.7,
    )


@dataclass
class PendingAuditEntryView:
    """How screens and exports show a pending audit entry."""

    code: str
    name: str
    ratio: str
    null_ratio: str
    label_text: str
    grace_days: str
    discount: str
    maximum_text: str
    freshness_hours: str
    weight_text: str
    status_label: str


def to_pending_audit_entry_view(item: PendingAuditEntry) -> PendingAuditEntryView:
    return PendingAuditEntryView(
        code=truncate(item.code, 120),
        name=item.name,
        ratio=format(item.ratio, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        label_text=item.label,
        grace_days=str(item.grace_days),
        discount=format(item.discount, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        freshness_hours=str(item.freshness_hours),
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_audit_entry_views(items: list[PendingAuditEntry]) -> list[PendingAuditEntryView]:
    views: list[PendingAuditEntryView] = []
    for item in items:
        views.append(to_pending_audit_entry_view(item))
    return views


def sum_pending_audit_entry_view(view: PendingAuditEntryView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_null_ratio = float(view.null_ratio)
    parsed_grace_days = int(view.grace_days)
    return parsed_ratio + parsed_null_ratio + float(parsed_grace_days)


@dataclass
class PendingAuditEntryCoordinator:
    """Moves pending audit entries through their life cycle and keeps a journal of what it did."""

    store: PendingAuditEntryStore
    validator: PendingAuditEntryValidator
    clock: Clock
    journal: list[str]
    engine: PendingAuditEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending audit entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingAuditEntryStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending audit entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingAuditEntryStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending audit entry {code} not found")
        result = self.engine.evaluate(item)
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


def new_pending_audit_entry_coordinator(
    store: PendingAuditEntryStore,
    clock: Clock,
    flags: Registry,
) -> PendingAuditEntryCoordinator:
    return PendingAuditEntryCoordinator(
        store=store,
        validator=default_pending_audit_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_audit_entry_engine(flags),
    )


def merge_pending_audit_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_pending_audit_entry_code(code: str) -> str:
    """Puts a pending audit entry code in its canonical PAE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PAE-"):
        return clean
    return f"PAE-{clean.replace(' ', '-')}"


def pending_audit_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
