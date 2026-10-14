"""Default schedule ledgers: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class DefaultScheduleLedgerStatus(StrEnum):
    """Where a default schedule ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultScheduleLedger:
    """A default schedule ledger. Its code is unique within a tenant."""

    code: str
    name: str
    dataset_id: str
    minimum: float
    rate: float
    owner_id: str
    title: str
    region: str
    status: DefaultScheduleLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultScheduleLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultScheduleLedgerStatus) -> bool:
        match self.status:
            case DefaultScheduleLedgerStatus.DRAFT:
                match next_:
                    case DefaultScheduleLedgerStatus.ACTIVE:
                        return True
                return False
            case DefaultScheduleLedgerStatus.PENDING:
                return next_ == DefaultScheduleLedgerStatus.CLOSED
            case DefaultScheduleLedgerStatus.ACTIVE:
                match next_:
                    case DefaultScheduleLedgerStatus.CLOSED:
                        return True
                return False
            case DefaultScheduleLedgerStatus.SUSPENDED:
                return next_ == DefaultScheduleLedgerStatus.CLOSED
        return False

    def move_to(self, next_: DefaultScheduleLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default schedule ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(self.rate * self.minimum, 2)

    def copy(self) -> DefaultScheduleLedger:
        return DefaultScheduleLedger(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            minimum=self.minimum,
            rate=self.rate,
            owner_id=self.owner_id,
            title=self.title,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_schedule_ledger(code: str, name: str) -> DefaultScheduleLedger:
    """Starts a default schedule ledger in status draft."""
    return DefaultScheduleLedger(
        code=code,
        name=name,
        dataset_id="",
        minimum=0.0,
        rate=0.0,
        owner_id="",
        title="",
        region="",
        status=DefaultScheduleLedgerStatus.DRAFT,
    )


class DefaultScheduleLedgerRule(Protocol):
    """A rule a default schedule ledger must pass. Check returns its problems, or none."""

    def check(self, item: DefaultScheduleLedger) -> list[str]: ...


@dataclass
class DefaultScheduleLedgerCodePrefixRule:
    prefix: str

    def check(self, item: DefaultScheduleLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultScheduleLedgerRequiredCodeRule:
    message: str

    def check(self, item: DefaultScheduleLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultScheduleLedgerMinimumRangeRule:
    min: float
    max: float

    def check(self, item: DefaultScheduleLedger) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultScheduleLedgerRequiredDatasetIdRule:
    message: str

    def check(self, item: DefaultScheduleLedger) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultScheduleLedgerNameLengthRule:
    max_length: int

    def check(self, item: DefaultScheduleLedger) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultScheduleLedgerCodeLengthRule:
    max_length: int

    def check(self, item: DefaultScheduleLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultScheduleLedgerValidator:
    """Runs every rule of a default schedule ledger."""

    rules: list[DefaultScheduleLedgerRule]

    def validate(self, item: DefaultScheduleLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultScheduleLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultScheduleLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_schedule_ledger_validator() -> DefaultScheduleLedgerValidator:
    return DefaultScheduleLedgerValidator(
        rules=[DefaultScheduleLedgerCodePrefixRule(prefix="ACM"), DefaultScheduleLedgerRequiredCodeRule(message="default schedule ledger needs an entry"), DefaultScheduleLedgerMinimumRangeRule(min=4.6, max=1693.5), DefaultScheduleLedgerRequiredDatasetIdRule(message="default schedule ledger needs this field"), DefaultScheduleLedgerNameLengthRule(max_length=255), DefaultScheduleLedgerCodeLengthRule(max_length=3600)],
    )


class DefaultScheduleLedgerStore(Protocol):
    """Keeps default schedule ledgers by code."""

    def find(self, code: str) -> DefaultScheduleLedger | None: ...

    def save(self, item: DefaultScheduleLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultScheduleLedger]: ...


@dataclass
class MemoryDefaultScheduleLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultScheduleLedger]
    order: list[str]

    def find(self, code: str) -> DefaultScheduleLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultScheduleLedger) -> None:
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

    def list(self) -> list[DefaultScheduleLedger]:
        out: list[DefaultScheduleLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_schedule_ledger_store() -> DefaultScheduleLedgerStore:
    return MemoryDefaultScheduleLedgerStore(items={}, order=[])


@dataclass
class CachedDefaultScheduleLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultScheduleLedgerStore
    entries: dict[str, DefaultScheduleLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultScheduleLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultScheduleLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultScheduleLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultScheduleLedger]:
        return self.inner.list()


def new_cached_default_schedule_ledger_store(
    inner: MemoryDefaultScheduleLedgerStore,
    ttl: int,
    clock: Clock,
) -> DefaultScheduleLedgerStore:
    return CachedDefaultScheduleLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultScheduleLedgerQuery:
    """Selects default schedule ledgers. Empty fields match all."""

    region: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultScheduleLedger) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultScheduleLedger]) -> list[DefaultScheduleLedger]:
        matched: list[DefaultScheduleLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_schedule_ledgers(
    store: DefaultScheduleLedgerStore,
    query: DefaultScheduleLedgerQuery,
) -> list[DefaultScheduleLedger]:
    return query.apply(store.list())


class DefaultScheduleLedgerStep(Protocol):
    """One step of the default schedule ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultScheduleLedger, value: float) -> float: ...


@dataclass
class RoundingDefaultScheduleLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultScheduleLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapDefaultScheduleLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultScheduleLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDefaultScheduleLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultScheduleLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDefaultScheduleLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultScheduleLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultScheduleLedgerEngine:
    """Runs the default schedule ledger steps in order and keeps a trace of each."""

    steps: list[DefaultScheduleLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultScheduleLedger) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultScheduleLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_schedule_ledger_engine(flags: Registry) -> DefaultScheduleLedgerEngine:
    return DefaultScheduleLedgerEngine(
        steps=[RoundingDefaultScheduleLedgerAdjuster(step=0.05), CapDefaultScheduleLedgerAdjuster(cap=38100.0), FlaggedDefaultScheduleLedgerAdjuster(flags=flags, flag="default-schedule-ledger-adaptive", percent=5.7), MinimumDefaultScheduleLedgerAdjuster(minimum=3.2)],
        trace=[],
        floor=0.9,
        ceiling=66880.3,
    )


def merge_default_schedule_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_schedule_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_default_schedule_ledger_code(code: str) -> str:
    """Puts a default schedule ledger code in its canonical DSL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DSL-"):
        return clean
    return f"DSL-{clean.replace(' ', '-')}"
