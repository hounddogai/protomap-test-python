"""Default audit entries: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultAuditEntryStatus(StrEnum):
    """Where a default audit entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultAuditEntry:
    """One default audit entry, with what the planners need to act on it."""

    code: str
    label: str
    model_id: str
    region: str
    expires_at: int
    status: DefaultAuditEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultAuditEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultAuditEntryStatus) -> bool:
        match self.status:
            case DefaultAuditEntryStatus.PROPOSED:
                match next_:
                    case DefaultAuditEntryStatus.REJECTED | DefaultAuditEntryStatus.WITHDRAWN:
                        return True
                return False
            case DefaultAuditEntryStatus.APPROVED:
                return next_ == DefaultAuditEntryStatus.REJECTED or next_ == DefaultAuditEntryStatus.WITHDRAWN
            case DefaultAuditEntryStatus.REJECTED:
                match next_:
                    case DefaultAuditEntryStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultAuditEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default audit entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> DefaultAuditEntry:
        return DefaultAuditEntry(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            region=self.region,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_audit_entry(code: str, label: str) -> DefaultAuditEntry:
    """Starts a default audit entry in status proposed."""
    return DefaultAuditEntry(
        code=code,
        label=label,
        model_id="",
        region="",
        expires_at=0,
        status=DefaultAuditEntryStatus.PROPOSED,
    )


class DefaultAuditEntryRule(Protocol):
    """A rule a default audit entry must pass. Check returns its problems, or none."""

    def check(self, item: DefaultAuditEntry) -> list[str]: ...


@dataclass
class DefaultAuditEntryRequiredRegionRule:
    message: str

    def check(self, item: DefaultAuditEntry) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultAuditEntryModelIdLengthRule:
    max_length: int

    def check(self, item: DefaultAuditEntry) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultAuditEntryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultAuditEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class DefaultAuditEntryRequiredLabelRule:
    message: str

    def check(self, item: DefaultAuditEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultAuditEntryValidator:
    """Runs every rule of a default audit entry."""

    rules: list[DefaultAuditEntryRule]

    def validate(self, item: DefaultAuditEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultAuditEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultAuditEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_audit_entry_validator() -> DefaultAuditEntryValidator:
    return DefaultAuditEntryValidator(
        rules=[DefaultAuditEntryRequiredRegionRule(message="default audit entry needs a value"), DefaultAuditEntryModelIdLengthRule(max_length=1000), DefaultAuditEntryAllowedCodeRule(allowed=["fallback"]), DefaultAuditEntryRequiredLabelRule(message="default audit entry needs a value")],
    )


class DefaultAuditEntryStore(Protocol):
    """Keeps default audit entries by code."""

    def find(self, code: str) -> DefaultAuditEntry | None: ...

    def save(self, item: DefaultAuditEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultAuditEntry]: ...


@dataclass
class MemoryDefaultAuditEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultAuditEntry]
    order: list[str]

    def find(self, code: str) -> DefaultAuditEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultAuditEntry) -> None:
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

    def list(self) -> list[DefaultAuditEntry]:
        out: list[DefaultAuditEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_audit_entry_store() -> DefaultAuditEntryStore:
    return MemoryDefaultAuditEntryStore(items={}, order=[])


@dataclass
class CachedDefaultAuditEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultAuditEntryStore
    entries: dict[str, DefaultAuditEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultAuditEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultAuditEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultAuditEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultAuditEntry]:
        return self.inner.list()


def new_cached_default_audit_entry_store(
    inner: MemoryDefaultAuditEntryStore,
    ttl: int,
    clock: Clock,
) -> DefaultAuditEntryStore:
    return CachedDefaultAuditEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DefaultAuditEntryQuery:
    """Selects default audit entries. Empty fields match all."""

    region: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultAuditEntry) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultAuditEntry]) -> list[DefaultAuditEntry]:
        matched: list[DefaultAuditEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_audit_entries(
    store: DefaultAuditEntryStore,
    query: DefaultAuditEntryQuery,
) -> list[DefaultAuditEntry]:
    return query.apply(store.list())


class DefaultAuditEntryModifier(Protocol):
    """One step of the default audit entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultAuditEntry, value: float) -> float: ...


@dataclass
class FlaggedDefaultAuditEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultAuditEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionDefaultAuditEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: DefaultAuditEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumDefaultAuditEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultAuditEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDefaultAuditEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultAuditEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultAuditEntryExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: DefaultAuditEntry, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class CapDefaultAuditEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultAuditEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultAuditEntryEngine:
    """Runs the default audit entry steps in order and keeps a trace of each."""

    steps: list[DefaultAuditEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultAuditEntry) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultAuditEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_audit_entry_engine(flags: Registry) -> DefaultAuditEntryEngine:
    return DefaultAuditEntryEngine(
        steps=[FlaggedDefaultAuditEntryAdjuster(flags=flags, flag="default-audit-entry-batched", percent=2.0), RegionDefaultAuditEntryAdjuster(factors={"retail": 1.34, "north": 0.79}), MinimumDefaultAuditEntryAdjuster(minimum=46.7), TieredDefaultAuditEntryAdjuster(bounds=[5138.0, 7679.0], rates=[0.99, 1.17]), DefaultAuditEntryExpiresAtOffsetAdjuster(weight=1.62), CapDefaultAuditEntryAdjuster(cap=11767.0)],
        trace=[],
        floor=4.8,
        ceiling=10591.0,
    )


@dataclass
class DefaultAuditEntryView:
    """How screens and exports show a default audit entry."""

    code: str
    label_text: str
    model_id: str
    region_text: str
    expires_at_text: str
    status_label: str


def to_default_audit_entry_view(item: DefaultAuditEntry) -> DefaultAuditEntryView:
    return DefaultAuditEntryView(
        code=truncate(item.code, 64),
        label_text=truncate(item.label, 120),
        model_id=item.model_id,
        region_text=item.region,
        expires_at_text=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_default_audit_entry_views(items: list[DefaultAuditEntry]) -> list[DefaultAuditEntryView]:
    views: list[DefaultAuditEntryView] = []
    for item in items:
        views.append(to_default_audit_entry_view(item))
    return views


def sum_default_audit_entry_view(view: DefaultAuditEntryView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_expires_at)


@dataclass
class DefaultAuditEntryDesk:
    """Moves default audit entries through their life cycle and keeps a journal of what it did."""

    store: DefaultAuditEntryStore
    validator: DefaultAuditEntryValidator
    clock: Clock
    journal: list[str]
    engine: DefaultAuditEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default audit entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultAuditEntryStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default audit entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultAuditEntryStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default audit entry {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_audit_entry_desk(
    store: DefaultAuditEntryStore,
    clock: Clock,
    flags: Registry,
) -> DefaultAuditEntryDesk:
    return DefaultAuditEntryDesk(
        store=store,
        validator=default_default_audit_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_default_audit_entry_engine(flags),
    )


def merge_default_audit_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_audit_entry_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_default_audit_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-audit-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
