"""Tiered access request entries: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TieredAccessRequestEntryStatus(StrEnum):
    """Where a tiered access request entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredAccessRequestEntry:
    """A tiered access request entry as the access request team keeps it."""

    code: str
    label: str
    weight: float
    country: str
    amount: float
    margin: float
    job_id: str
    sample_rate: float
    model_id: str
    status: TieredAccessRequestEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredAccessRequestEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredAccessRequestEntryStatus) -> bool:
        match self.status:
            case TieredAccessRequestEntryStatus.PROPOSED:
                return next_ == TieredAccessRequestEntryStatus.WITHDRAWN
            case TieredAccessRequestEntryStatus.APPROVED:
                return next_ == TieredAccessRequestEntryStatus.REJECTED
            case TieredAccessRequestEntryStatus.REJECTED:
                return next_ == TieredAccessRequestEntryStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredAccessRequestEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered access request entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tiered access request entry'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.margin * self.sample_rate, 2)

    def copy(self) -> TieredAccessRequestEntry:
        return TieredAccessRequestEntry(
            code=self.code,
            label=self.label,
            weight=self.weight,
            country=self.country,
            amount=self.amount,
            margin=self.margin,
            job_id=self.job_id,
            sample_rate=self.sample_rate,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tiered_access_request_entry(code: str, label: str) -> TieredAccessRequestEntry:
    """Starts a tiered access request entry in status proposed."""
    return TieredAccessRequestEntry(
        code=code,
        label=label,
        weight=0.0,
        country="",
        amount=0.0,
        margin=0.0,
        job_id="",
        sample_rate=0.0,
        model_id="",
        status=TieredAccessRequestEntryStatus.PROPOSED,
    )


class TieredAccessRequestEntryRule(Protocol):
    """A rule a tiered access request entry must pass. Check returns its problems, or none."""

    def check(self, item: TieredAccessRequestEntry) -> list[str]: ...


@dataclass
class TieredAccessRequestEntryCodeLengthRule:
    max_length: int

    def check(self, item: TieredAccessRequestEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredAccessRequestEntryMarginRangeRule:
    min: float
    max: float

    def check(self, item: TieredAccessRequestEntry) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredAccessRequestEntryAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: TieredAccessRequestEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is not allowed"]
        return []


@dataclass
class TieredAccessRequestEntryValidator:
    """Runs every rule of a tiered access request entry."""

    rules: list[TieredAccessRequestEntryRule]

    def validate(self, item: TieredAccessRequestEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredAccessRequestEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredAccessRequestEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_access_request_entry_validator() -> TieredAccessRequestEntryValidator:
    return TieredAccessRequestEntryValidator(
        rules=[TieredAccessRequestEntryCodeLengthRule(max_length=86400), TieredAccessRequestEntryMarginRangeRule(min=7.8, max=4103.7), TieredAccessRequestEntryAllowedModelIdRule(allowed=["capped", "weighted", "manual"])],
    )


class TieredAccessRequestEntryStore(Protocol):
    """Keeps tiered access request entries by code."""

    def find(self, code: str) -> TieredAccessRequestEntry | None: ...

    def save(self, item: TieredAccessRequestEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredAccessRequestEntry]: ...


@dataclass
class MemoryTieredAccessRequestEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredAccessRequestEntry]
    order: list[str]

    def find(self, code: str) -> TieredAccessRequestEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredAccessRequestEntry) -> None:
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

    def list(self) -> list[TieredAccessRequestEntry]:
        out: list[TieredAccessRequestEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_access_request_entry_store() -> TieredAccessRequestEntryStore:
    return MemoryTieredAccessRequestEntryStore(items={}, order=[])


@dataclass
class CachedTieredAccessRequestEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredAccessRequestEntryStore
    entries: dict[str, TieredAccessRequestEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredAccessRequestEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredAccessRequestEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredAccessRequestEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredAccessRequestEntry]:
        return self.inner.list()


def new_cached_tiered_access_request_entry_store(
    inner: MemoryTieredAccessRequestEntryStore,
    ttl: int,
    clock: Clock,
) -> TieredAccessRequestEntryStore:
    return CachedTieredAccessRequestEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredAccessRequestEntryQuery:
    """Selects tiered access request entries. Empty fields match all."""

    country: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredAccessRequestEntry) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredAccessRequestEntry]) -> list[TieredAccessRequestEntry]:
        matched: list[TieredAccessRequestEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_access_request_entries(
    store: TieredAccessRequestEntryStore,
    query: TieredAccessRequestEntryQuery,
) -> list[TieredAccessRequestEntry]:
    return query.apply(store.list())


@dataclass
class TieredAccessRequestEntryCoordinator:
    """Moves tiered access request entries through their life cycle and keeps a journal of what it did."""

    store: TieredAccessRequestEntryStore
    validator: TieredAccessRequestEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered access request entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredAccessRequestEntryStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered access request entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredAccessRequestEntryStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_tiered_access_request_entry_coordinator(
    store: TieredAccessRequestEntryStore,
    clock: Clock,
) -> TieredAccessRequestEntryCoordinator:
    return TieredAccessRequestEntryCoordinator(
        store=store,
        validator=default_tiered_access_request_entry_validator(),
        clock=clock,
        journal=[],
    )


def classify_tiered_access_request_entry(score: float) -> str:
    """Names the band a tiered access request entry score falls in."""
    if score < 5.7:
        return "medium"
    if score < 34.2:
        return "watch"
    if score < 82.3:
        return "ok"
    if score < 98.3:
        return "low"
    return "critical"


def tiered_access_request_entry_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
