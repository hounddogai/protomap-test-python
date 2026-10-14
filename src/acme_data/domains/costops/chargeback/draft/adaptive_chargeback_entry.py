"""Adaptive chargeback entries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class AdaptiveChargebackEntryStatus(StrEnum):
    """Where a adaptive chargeback entry is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveChargebackEntry:
    """The record of a adaptive chargeback entry and its current status."""

    code: str
    title: str
    bytes_scanned: int
    weight: float
    attributes: dict[str, str]
    approved: bool
    limit: int
    ends_at: int
    created_at: int
    status: AdaptiveChargebackEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveChargebackEntryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveChargebackEntryStatus) -> bool:
        match self.status:
            case AdaptiveChargebackEntryStatus.NEW:
                match next_:
                    case AdaptiveChargebackEntryStatus.QUEUED | AdaptiveChargebackEntryStatus.FAILED:
                        return True
                return False
            case AdaptiveChargebackEntryStatus.QUEUED:
                return next_ == AdaptiveChargebackEntryStatus.DONE
            case AdaptiveChargebackEntryStatus.RUNNING:
                return next_ == AdaptiveChargebackEntryStatus.DONE
            case AdaptiveChargebackEntryStatus.DONE:
                match next_:
                    case AdaptiveChargebackEntryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveChargebackEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive chargeback entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'adaptive chargeback entry'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(float(self.limit) * float(self.created_at), 2)

    def copy(self) -> AdaptiveChargebackEntry:
        return AdaptiveChargebackEntry(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            weight=self.weight,
            attributes=self.attributes,
            approved=self.approved,
            limit=self.limit,
            ends_at=self.ends_at,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_chargeback_entry(code: str, title: str) -> AdaptiveChargebackEntry:
    """Starts a adaptive chargeback entry in status new."""
    return AdaptiveChargebackEntry(
        code=code,
        title=title,
        bytes_scanned=0,
        weight=0.0,
        attributes={},
        approved=False,
        limit=0,
        ends_at=0,
        created_at=0,
        status=AdaptiveChargebackEntryStatus.NEW,
    )


class AdaptiveChargebackEntryRule(Protocol):
    """A rule a adaptive chargeback entry must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveChargebackEntry) -> list[str]: ...


@dataclass
class AdaptiveChargebackEntryCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveChargebackEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveChargebackEntryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveChargebackEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class AdaptiveChargebackEntryEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveChargebackEntry) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveChargebackEntryRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveChargebackEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveChargebackEntryTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveChargebackEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveChargebackEntryValidator:
    """Runs every rule of a adaptive chargeback entry."""

    rules: list[AdaptiveChargebackEntryRule]

    def validate(self, item: AdaptiveChargebackEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveChargebackEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveChargebackEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_chargeback_entry_validator() -> AdaptiveChargebackEntryValidator:
    return AdaptiveChargebackEntryValidator(
        rules=[AdaptiveChargebackEntryCodePrefixRule(prefix="Q"), AdaptiveChargebackEntryAllowedCodeRule(allowed=["primary", "tiered", "capped"]), AdaptiveChargebackEntryEndsAtRangeRule(min=3600, max=3600), AdaptiveChargebackEntryRequiredTitleRule(message="adaptive chargeback entry needs an entry"), AdaptiveChargebackEntryTitleLengthRule(max_length=86400)],
    )


class AdaptiveChargebackEntryStore(Protocol):
    """Keeps adaptive chargeback entries by code."""

    def find(self, code: str) -> AdaptiveChargebackEntry | None: ...

    def save(self, item: AdaptiveChargebackEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveChargebackEntry]: ...


@dataclass
class MemoryAdaptiveChargebackEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveChargebackEntry]
    order: list[str]

    def find(self, code: str) -> AdaptiveChargebackEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveChargebackEntry) -> None:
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

    def list(self) -> list[AdaptiveChargebackEntry]:
        out: list[AdaptiveChargebackEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_chargeback_entry_store() -> AdaptiveChargebackEntryStore:
    return MemoryAdaptiveChargebackEntryStore(items={}, order=[])


@dataclass
class CachedAdaptiveChargebackEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveChargebackEntryStore
    entries: dict[str, AdaptiveChargebackEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveChargebackEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveChargebackEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveChargebackEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveChargebackEntry]:
        return self.inner.list()


def new_cached_adaptive_chargeback_entry_store(
    inner: MemoryAdaptiveChargebackEntryStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveChargebackEntryStore:
    return CachedAdaptiveChargebackEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveChargebackEntryQuery:
    """Selects adaptive chargeback entries. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveChargebackEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveChargebackEntry]) -> list[AdaptiveChargebackEntry]:
        matched: list[AdaptiveChargebackEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_chargeback_entries(
    store: AdaptiveChargebackEntryStore,
    query: AdaptiveChargebackEntryQuery,
) -> list[AdaptiveChargebackEntry]:
    return query.apply(store.list())


class AdaptiveChargebackEntryAdjuster(Protocol):
    """One step of the adaptive chargeback entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveChargebackEntry, value: float) -> float: ...


@dataclass
class AdaptiveChargebackEntryCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: AdaptiveChargebackEntry, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class RoundingAdaptiveChargebackEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveChargebackEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedAdaptiveChargebackEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveChargebackEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveChargebackEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveChargebackEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentAdaptiveChargebackEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveChargebackEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleAdaptiveChargebackEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveChargebackEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveChargebackEntryEngine:
    """Runs the adaptive chargeback entry steps in order and keeps a trace of each."""

    steps: list[AdaptiveChargebackEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveChargebackEntry) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[AdaptiveChargebackEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_chargeback_entry_engine(flags: Registry) -> AdaptiveChargebackEntryEngine:
    return AdaptiveChargebackEntryEngine(
        steps=[AdaptiveChargebackEntryCreatedAtOffsetAdjuster(weight=0.96), RoundingAdaptiveChargebackEntryAdjuster(step=1.0), FlaggedAdaptiveChargebackEntryAdjuster(flags=flags, flag="adaptive-chargeback-entry-tiered", percent=-4.3), CapAdaptiveChargebackEntryAdjuster(cap=22862.0), PercentAdaptiveChargebackEntryAdjuster(percent=12.5), TitleAdaptiveChargebackEntryAdjuster(factors={"east": 1.2})],
        trace=[],
        floor=2.0,
        ceiling=27516.2,
    )


@dataclass
class AdaptiveChargebackEntryWorkflow:
    """Moves adaptive chargeback entries through their life cycle and keeps a journal of what it did."""

    store: AdaptiveChargebackEntryStore
    validator: AdaptiveChargebackEntryValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveChargebackEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive chargeback entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveChargebackEntryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive chargeback entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveChargebackEntryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive chargeback entry {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_chargeback_entry_workflow(
    store: AdaptiveChargebackEntryStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveChargebackEntryWorkflow:
    return AdaptiveChargebackEntryWorkflow(
        store=store,
        validator=default_adaptive_chargeback_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_chargeback_entry_engine(flags),
    )


def adaptive_chargeback_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_chargeback_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_adaptive_chargeback_entry(score: float) -> str:
    """Names the band a adaptive chargeback entry score falls in."""
    if score < 46.6:
        return "minimal"
    if score < 91.7:
        return "low"
    return "ok"


def normalize_adaptive_chargeback_entry_code(code: str) -> str:
    """Puts a adaptive chargeback entry code in its canonical ACE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ACE-"):
        return clean
    return f"ACE-{clean.replace(' ', '-')}"
