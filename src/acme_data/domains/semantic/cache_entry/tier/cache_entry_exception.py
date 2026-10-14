"""Cache entry exceptions: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CacheEntryExceptionStatus(StrEnum):
    """Where a cache entry exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CacheEntryException:
    """One cache entry exception, with what the planners need to act on it."""

    code: str
    name: str
    unit: str
    feature_name: str
    accuracy: float
    status: CacheEntryExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryExceptionStatus) -> bool:
        match self.status:
            case CacheEntryExceptionStatus.IDLE:
                return next_ == CacheEntryExceptionStatus.WARMING or next_ == CacheEntryExceptionStatus.DRAINING
            case CacheEntryExceptionStatus.WARMING:
                match next_:
                    case CacheEntryExceptionStatus.READY | CacheEntryExceptionStatus.DRAINING:
                        return True
                return False
            case CacheEntryExceptionStatus.READY:
                match next_:
                    case CacheEntryExceptionStatus.DRAINING:
                        return True
                return False
            case CacheEntryExceptionStatus.DRAINING:
                return next_ == CacheEntryExceptionStatus.STOPPED
        return False

    def move_to(self, next_: CacheEntryExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cache entry exception'} {self.code}"

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> CacheEntryException:
        return CacheEntryException(
            code=self.code,
            name=self.name,
            unit=self.unit,
            feature_name=self.feature_name,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_cache_entry_exception(code: str, name: str) -> CacheEntryException:
    """Starts a cache entry exception in status idle."""
    return CacheEntryException(
        code=code,
        name=name,
        unit="",
        feature_name="",
        accuracy=0.0,
        status=CacheEntryExceptionStatus.IDLE,
    )


class CacheEntryExceptionRule(Protocol):
    """A rule a cache entry exception must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryException) -> list[str]: ...


@dataclass
class CacheEntryExceptionRequiredCodeRule:
    message: str

    def check(self, item: CacheEntryException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryExceptionNameLengthRule:
    max_length: int

    def check(self, item: CacheEntryException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryExceptionUnitLengthRule:
    max_length: int

    def check(self, item: CacheEntryException) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryExceptionRequiredFeatureNameRule:
    message: str

    def check(self, item: CacheEntryException) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryExceptionValidator:
    """Runs every rule of a cache entry exception."""

    rules: list[CacheEntryExceptionRule]

    def validate(self, item: CacheEntryException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_exception_validator() -> CacheEntryExceptionValidator:
    return CacheEntryExceptionValidator(
        rules=[CacheEntryExceptionRequiredCodeRule(message="cache entry exception needs an entry"), CacheEntryExceptionNameLengthRule(max_length=120), CacheEntryExceptionUnitLengthRule(max_length=64), CacheEntryExceptionRequiredFeatureNameRule(message="cache entry exception needs an entry")],
    )


class CacheEntryExceptionStore(Protocol):
    """Keeps cache entry exceptions by code."""

    def find(self, code: str) -> CacheEntryException | None: ...

    def save(self, item: CacheEntryException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryException]: ...


@dataclass
class MemoryCacheEntryExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryException]
    order: list[str]

    def find(self, code: str) -> CacheEntryException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryException) -> None:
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

    def list(self) -> list[CacheEntryException]:
        out: list[CacheEntryException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_exception_store() -> CacheEntryExceptionStore:
    return MemoryCacheEntryExceptionStore(items={}, order=[])


@dataclass
class CachedCacheEntryExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryExceptionStore
    entries: dict[str, CacheEntryException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryException]:
        return self.inner.list()


def new_cached_cache_entry_exception_store(
    inner: MemoryCacheEntryExceptionStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryExceptionStore:
    return CachedCacheEntryExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CacheEntryExceptionQuery:
    """Selects cache entry exceptions. Empty fields match all."""

    unit: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryException) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryException]) -> list[CacheEntryException]:
        matched: list[CacheEntryException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_exceptions(
    store: CacheEntryExceptionStore,
    query: CacheEntryExceptionQuery,
) -> list[CacheEntryException]:
    return query.apply(store.list())


class CacheEntryExceptionModifier(Protocol):
    """One step of the cache entry exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryException, value: float) -> float: ...


@dataclass
class TieredCacheEntryExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntryException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCacheEntryExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCacheEntryExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCacheEntryExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryExceptionEngine:
    """Runs the cache entry exception steps in order and keeps a trace of each."""

    steps: list[CacheEntryExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CacheEntryException) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cache_entry_exception_engine(flags: Registry) -> CacheEntryExceptionEngine:
    return CacheEntryExceptionEngine(
        steps=[TieredCacheEntryExceptionAdjuster(bounds=[2922.0, 5990.0], rates=[1.03, 1.14]), MinimumCacheEntryExceptionAdjuster(minimum=32.9), FlaggedCacheEntryExceptionAdjuster(flags=flags, flag="cache-entry-exception-rolling", percent=1.9), PercentCacheEntryExceptionAdjuster(percent=10.2)],
        trace=[],
        floor=1.9,
        ceiling=22847.0,
    )


@dataclass
class CacheEntryExceptionReport:
    """Totals of cache entry exceptions by unit."""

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


def build_cache_entry_exception_report(
    title: str,
    items: list[CacheEntryException],
    clock: Clock,
) -> CacheEntryExceptionReport:
    groups: dict[str, list[CacheEntryException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntryException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CacheEntryExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CacheEntryExceptionManager:
    """Moves cache entry exceptions through their life cycle and keeps a journal of what it did."""

    store: CacheEntryExceptionStore
    validator: CacheEntryExceptionValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntryExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryExceptionStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryExceptionStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry exception {code} not found")
        result = self.engine.price(item)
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


def new_cache_entry_exception_manager(
    store: CacheEntryExceptionStore,
    clock: Clock,
    flags: Registry,
) -> CacheEntryExceptionManager:
    return CacheEntryExceptionManager(
        store=store,
        validator=default_cache_entry_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_exception_engine(flags),
    )


def normalize_cache_entry_exception_code(code: str) -> str:
    """Puts a cache entry exception code in its canonical CEE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CEE-"):
        return clean
    return f"CEE-{clean.replace(' ', '-')}"


def cache_entry_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def cache_entry_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94101.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94101.0:
            break
        spent += amount
        accepted += 1
    return accepted


def cache_entry_exception_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
