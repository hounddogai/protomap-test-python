"""Primary purpose notices: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class PrimaryPurposeNoticeStatus(StrEnum):
    """Where a primary purpose notice is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryPurposeNotice:
    """A primary purpose notice as the purpose team keeps it."""

    code: str
    title: str
    sequence: int
    retries: int
    schema_version: int
    timezone: str
    minimum: float
    starts_at: int
    name: str
    quantity: int
    status: PrimaryPurposeNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryPurposeNoticeStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryPurposeNoticeStatus) -> bool:
        match self.status:
            case PrimaryPurposeNoticeStatus.OPEN:
                return next_ == PrimaryPurposeNoticeStatus.IN_REVIEW
            case PrimaryPurposeNoticeStatus.IN_REVIEW:
                match next_:
                    case PrimaryPurposeNoticeStatus.RESOLVED | PrimaryPurposeNoticeStatus.REOPENED:
                        return True
                return False
            case PrimaryPurposeNoticeStatus.RESOLVED:
                return next_ == PrimaryPurposeNoticeStatus.REOPENED
            case PrimaryPurposeNoticeStatus.REOPENED:
                return next_ == PrimaryPurposeNoticeStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryPurposeNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary purpose notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'primary purpose notice'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.sequence) - float(self.starts_at), 2)

    def copy(self) -> PrimaryPurposeNotice:
        return PrimaryPurposeNotice(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            retries=self.retries,
            schema_version=self.schema_version,
            timezone=self.timezone,
            minimum=self.minimum,
            starts_at=self.starts_at,
            name=self.name,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_purpose_notice(code: str, title: str) -> PrimaryPurposeNotice:
    """Starts a primary purpose notice in status open."""
    return PrimaryPurposeNotice(
        code=code,
        title=title,
        sequence=0,
        retries=0,
        schema_version=0,
        timezone="",
        minimum=0.0,
        starts_at=0,
        name="",
        quantity=0,
        status=PrimaryPurposeNoticeStatus.OPEN,
    )


class PrimaryPurposeNoticeRule(Protocol):
    """A rule a primary purpose notice must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryPurposeNotice) -> list[str]: ...


@dataclass
class PrimaryPurposeNoticeMinimumRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryPurposeNotice) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class PrimaryPurposeNoticeRequiredCodeRule:
    message: str

    def check(self, item: PrimaryPurposeNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryPurposeNoticeRequiredNameRule:
    message: str

    def check(self, item: PrimaryPurposeNotice) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryPurposeNoticeSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryPurposeNotice) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryPurposeNoticeTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryPurposeNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryPurposeNoticeValidator:
    """Runs every rule of a primary purpose notice."""

    rules: list[PrimaryPurposeNoticeRule]

    def validate(self, item: PrimaryPurposeNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryPurposeNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryPurposeNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_purpose_notice_validator() -> PrimaryPurposeNoticeValidator:
    return PrimaryPurposeNoticeValidator(
        rules=[PrimaryPurposeNoticeMinimumRangeRule(min=0.7, max=1261.8), PrimaryPurposeNoticeRequiredCodeRule(message="primary purpose notice needs an entry"), PrimaryPurposeNoticeRequiredNameRule(message="primary purpose notice needs an entry"), PrimaryPurposeNoticeSchemaVersionRangeRule(min=255, max=255), PrimaryPurposeNoticeTitleLengthRule(max_length=80)],
    )


class PrimaryPurposeNoticeStore(Protocol):
    """Keeps primary purpose notices by code."""

    def find(self, code: str) -> PrimaryPurposeNotice | None: ...

    def save(self, item: PrimaryPurposeNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryPurposeNotice]: ...


@dataclass
class MemoryPrimaryPurposeNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryPurposeNotice]
    order: list[str]

    def find(self, code: str) -> PrimaryPurposeNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryPurposeNotice) -> None:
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

    def list(self) -> list[PrimaryPurposeNotice]:
        out: list[PrimaryPurposeNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_purpose_notice_store() -> PrimaryPurposeNoticeStore:
    return MemoryPrimaryPurposeNoticeStore(items={}, order=[])


@dataclass
class CachedPrimaryPurposeNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryPurposeNoticeStore
    entries: dict[str, PrimaryPurposeNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryPurposeNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryPurposeNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryPurposeNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryPurposeNotice]:
        return self.inner.list()


def new_cached_primary_purpose_notice_store(
    inner: MemoryPrimaryPurposeNoticeStore,
    ttl: int,
    clock: Clock,
) -> PrimaryPurposeNoticeStore:
    return CachedPrimaryPurposeNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryPurposeNoticeQuery:
    """Selects primary purpose notices. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryPurposeNotice) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryPurposeNotice]) -> list[PrimaryPurposeNotice]:
        matched: list[PrimaryPurposeNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_purpose_notices(
    store: PrimaryPurposeNoticeStore,
    query: PrimaryPurposeNoticeQuery,
) -> list[PrimaryPurposeNotice]:
    return query.apply(store.list())


class PrimaryPurposeNoticeModifier(Protocol):
    """One step of the primary purpose notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryPurposeNotice, value: float) -> float: ...


@dataclass
class PercentPrimaryPurposeNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryPurposeNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryPurposeNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryPurposeNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimaryPurposeNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryPurposeNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryPurposeNoticeEngine:
    """Runs the primary purpose notice steps in order and keeps a trace of each."""

    steps: list[PrimaryPurposeNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryPurposeNotice) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryPurposeNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_purpose_notice_engine() -> PrimaryPurposeNoticeEngine:
    return PrimaryPurposeNoticeEngine(
        steps=[PercentPrimaryPurposeNoticeAdjuster(percent=25.0), CapPrimaryPurposeNoticeAdjuster(cap=40091.0), MinimumPrimaryPurposeNoticeAdjuster(minimum=4.6)],
        trace=[],
        floor=3.1,
        ceiling=4679.2,
    )


@dataclass
class PrimaryPurposeNoticeManager:
    """Moves primary purpose notices through their life cycle and keeps a journal of what it did."""

    store: PrimaryPurposeNoticeStore
    validator: PrimaryPurposeNoticeValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryPurposeNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary purpose notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryPurposeNoticeStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary purpose notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryPurposeNoticeStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary purpose notice {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_purpose_notice_manager(
    store: PrimaryPurposeNoticeStore,
    clock: Clock,
) -> PrimaryPurposeNoticeManager:
    return PrimaryPurposeNoticeManager(
        store=store,
        validator=default_primary_purpose_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_purpose_notice_engine(),
    )


def primary_purpose_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81890.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81890.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_purpose_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_primary_purpose_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
