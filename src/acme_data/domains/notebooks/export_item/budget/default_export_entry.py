"""Default export entries: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class DefaultExportEntryStatus(StrEnum):
    """Where a default export entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultExportEntry:
    """A default export entry as the export team keeps it."""

    code: str
    name: str
    limit: int
    created_at: int
    tags: list[str]
    pinned: bool
    starts_at: int
    phone: str
    source: str
    contact_email: str
    grace_days: int
    status: DefaultExportEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultExportEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultExportEntryStatus) -> bool:
        match self.status:
            case DefaultExportEntryStatus.PROPOSED:
                return next_ == DefaultExportEntryStatus.WITHDRAWN
            case DefaultExportEntryStatus.APPROVED:
                return next_ == DefaultExportEntryStatus.WITHDRAWN
            case DefaultExportEntryStatus.REJECTED:
                return next_ == DefaultExportEntryStatus.WITHDRAWN
        return False

    def move_to(self, next_: DefaultExportEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default export entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(float(self.starts_at) - float(self.created_at), 2)

    def copy(self) -> DefaultExportEntry:
        return DefaultExportEntry(
            code=self.code,
            name=self.name,
            limit=self.limit,
            created_at=self.created_at,
            tags=self.tags,
            pinned=self.pinned,
            starts_at=self.starts_at,
            phone=self.phone,
            source=self.source,
            contact_email=self.contact_email,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_default_export_entry(code: str, name: str) -> DefaultExportEntry:
    """Starts a default export entry in status proposed."""
    return DefaultExportEntry(
        code=code,
        name=name,
        limit=0,
        created_at=0,
        tags=[],
        pinned=False,
        starts_at=0,
        phone="",
        source="",
        contact_email="",
        grace_days=0,
        status=DefaultExportEntryStatus.PROPOSED,
    )


class DefaultExportEntryRule(Protocol):
    """A rule a default export entry must pass. Check returns its problems, or none."""

    def check(self, item: DefaultExportEntry) -> list[str]: ...


@dataclass
class DefaultExportEntryRequiredPhoneRule:
    message: str

    def check(self, item: DefaultExportEntry) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExportEntryCodePrefixRule:
    prefix: str

    def check(self, item: DefaultExportEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultExportEntrySourceLengthRule:
    max_length: int

    def check(self, item: DefaultExportEntry) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExportEntryValidator:
    """Runs every rule of a default export entry."""

    rules: list[DefaultExportEntryRule]

    def validate(self, item: DefaultExportEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultExportEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultExportEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_export_entry_validator() -> DefaultExportEntryValidator:
    return DefaultExportEntryValidator(
        rules=[DefaultExportEntryRequiredPhoneRule(message="default export entry needs this field"), DefaultExportEntryCodePrefixRule(prefix="Q"), DefaultExportEntrySourceLengthRule(max_length=120)],
    )


class DefaultExportEntryStore(Protocol):
    """Keeps default export entries by code."""

    def find(self, code: str) -> DefaultExportEntry | None: ...

    def save(self, item: DefaultExportEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultExportEntry]: ...


@dataclass
class MemoryDefaultExportEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultExportEntry]
    order: list[str]

    def find(self, code: str) -> DefaultExportEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultExportEntry) -> None:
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

    def list(self) -> list[DefaultExportEntry]:
        out: list[DefaultExportEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_export_entry_store() -> DefaultExportEntryStore:
    return MemoryDefaultExportEntryStore(items={}, order=[])


@dataclass
class CachedDefaultExportEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultExportEntryStore
    entries: dict[str, DefaultExportEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultExportEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultExportEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultExportEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultExportEntry]:
        return self.inner.list()


def new_cached_default_export_entry_store(
    inner: MemoryDefaultExportEntryStore,
    ttl: int,
    clock: Clock,
) -> DefaultExportEntryStore:
    return CachedDefaultExportEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultExportEntryQuery:
    """Selects default export entries. Empty fields match all."""

    source: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultExportEntry) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultExportEntry]) -> list[DefaultExportEntry]:
        matched: list[DefaultExportEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_export_entries(
    store: DefaultExportEntryStore,
    query: DefaultExportEntryQuery,
) -> list[DefaultExportEntry]:
    return query.apply(store.list())


class DefaultExportEntryFactor(Protocol):
    """One step of the default export entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultExportEntry, value: float) -> float: ...


@dataclass
class MinimumDefaultExportEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultExportEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultExportEntryCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: DefaultExportEntry, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class SourceDefaultExportEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: DefaultExportEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultExportEntryEngine:
    """Runs the default export entry steps in order and keeps a trace of each."""

    steps: list[DefaultExportEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultExportEntry) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultExportEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_export_entry_engine() -> DefaultExportEntryEngine:
    return DefaultExportEntryEngine(
        steps=[MinimumDefaultExportEntryAdjuster(minimum=11.4), DefaultExportEntryCreatedAtOffsetAdjuster(weight=1.04), SourceDefaultExportEntryAdjuster(factors={"south": 1.0, "online": 0.77})],
        trace=[],
        floor=0.6,
        ceiling=48782.8,
    )


@dataclass
class DefaultExportEntryView:
    """How screens and exports show a default export entry."""

    code: str
    name: str
    limit: str
    created_at_text: str
    pinned: str
    starts_at: str
    phone_text: str
    source: str
    contact_email: str
    grace_days_text: str
    status_label: str


def to_default_export_entry_view(item: DefaultExportEntry) -> DefaultExportEntryView:
    return DefaultExportEntryView(
        code=item.code,
        name=item.name,
        limit=str(item.limit),
        created_at_text=str(item.created_at),
        pinned=f"{item.pinned}",
        starts_at=str(item.starts_at),
        phone_text=item.phone,
        source=item.source,
        contact_email=item.contact_email,
        grace_days_text=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_default_export_entry_views(items: list[DefaultExportEntry]) -> list[DefaultExportEntryView]:
    views: list[DefaultExportEntryView] = []
    for item in items:
        views.append(to_default_export_entry_view(item))
    return views


def sum_default_export_entry_view(view: DefaultExportEntryView) -> float:
    parsed_limit = int(view.limit)
    parsed_created_at = int(view.created_at_text)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_limit) + float(parsed_created_at) + float(parsed_starts_at)


@dataclass
class DefaultExportEntryService:
    """Moves default export entries through their life cycle and keeps a journal of what it did."""

    store: DefaultExportEntryStore
    validator: DefaultExportEntryValidator
    clock: Clock
    journal: list[str]
    engine: DefaultExportEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default export entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultExportEntryStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default export entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultExportEntryStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default export entry {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_export_entry_service(store: DefaultExportEntryStore, clock: Clock) -> DefaultExportEntryService:
    return DefaultExportEntryService(
        store=store,
        validator=default_default_export_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_default_export_entry_engine(),
    )


def default_export_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def default_export_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63151.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63151.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_export_entry_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
