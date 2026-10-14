"""Retention exceptions: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.entry.masking_rule_entry import MaskingRuleEntry
from acme_data.domains.governance.masking_rule.entry.masking_rule_plan import classify_masking_rule_plan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RetentionExceptionStatus(StrEnum):
    """Where a retention exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RetentionException:
    """A retention exception as the retention team keeps it."""

    code: str
    label: str
    sequence: int
    minimum: float
    rate: float
    unit: str
    budget: float
    phone: str
    version: int
    status: RetentionExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RetentionExceptionStatus) -> bool:
        match self.status:
            case RetentionExceptionStatus.NEW:
                return next_ == RetentionExceptionStatus.RUNNING or next_ == RetentionExceptionStatus.FAILED
            case RetentionExceptionStatus.QUEUED:
                return next_ == RetentionExceptionStatus.DONE
            case RetentionExceptionStatus.RUNNING:
                match next_:
                    case RetentionExceptionStatus.DONE:
                        return True
                return False
            case RetentionExceptionStatus.DONE:
                match next_:
                    case RetentionExceptionStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_value(self) -> float:
        return round(float(self.version) - float(self.sequence), 2)

    def copy(self) -> RetentionException:
        return RetentionException(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            minimum=self.minimum,
            rate=self.rate,
            unit=self.unit,
            budget=self.budget,
            phone=self.phone,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_retention_exception(code: str, label: str) -> RetentionException:
    """Starts a retention exception in status new."""
    return RetentionException(
        code=code,
        label=label,
        sequence=0,
        minimum=0.0,
        rate=0.0,
        unit="",
        budget=0.0,
        phone="",
        version=0,
        status=RetentionExceptionStatus.NEW,
    )


class RetentionExceptionRule(Protocol):
    """A rule a retention exception must pass. Check returns its problems, or none."""

    def check(self, item: RetentionException) -> list[str]: ...


@dataclass
class RetentionExceptionAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: RetentionException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is inconsistent"]
        return []


@dataclass
class RetentionExceptionRateRangeRule:
    min: float
    max: float

    def check(self, item: RetentionException) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class RetentionExceptionRequiredPhoneRule:
    message: str

    def check(self, item: RetentionException) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionExceptionMinimumRangeRule:
    min: float
    max: float

    def check(self, item: RetentionException) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class RetentionExceptionPhoneLengthRule:
    max_length: int

    def check(self, item: RetentionException) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionExceptionValidator:
    """Runs every rule of a retention exception."""

    rules: list[RetentionExceptionRule]

    def validate(self, item: RetentionException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RetentionException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_exception_validator() -> RetentionExceptionValidator:
    return RetentionExceptionValidator(
        rules=[RetentionExceptionAllowedPhoneRule(allowed=[]), RetentionExceptionRateRangeRule(min=3.2, max=2592.5), RetentionExceptionRequiredPhoneRule(message="retention exception needs an entry"), RetentionExceptionMinimumRangeRule(min=0.6, max=4967.9), RetentionExceptionPhoneLengthRule(max_length=120)],
    )


class RetentionExceptionStore(Protocol):
    """Keeps retention exceptions by code."""

    def find(self, code: str) -> RetentionException | None: ...

    def save(self, item: RetentionException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionException]: ...


@dataclass
class MemoryRetentionExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionException]
    order: list[str]

    def find(self, code: str) -> RetentionException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionException) -> None:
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

    def list(self) -> list[RetentionException]:
        out: list[RetentionException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_exception_store() -> RetentionExceptionStore:
    return MemoryRetentionExceptionStore(items={}, order=[])


@dataclass
class CachedRetentionExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionExceptionStore
    entries: dict[str, RetentionException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionException]:
        return self.inner.list()


def new_cached_retention_exception_store(
    inner: MemoryRetentionExceptionStore,
    ttl: int,
    clock: Clock,
) -> RetentionExceptionStore:
    return CachedRetentionExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RetentionExceptionQuery:
    """Selects retention exceptions. Empty fields match all."""

    unit: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionException) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionException]) -> list[RetentionException]:
        matched: list[RetentionException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_exceptions(
    store: RetentionExceptionStore,
    query: RetentionExceptionQuery,
) -> list[RetentionException]:
    return query.apply(store.list())


class RetentionExceptionAdjuster(Protocol):
    """One step of the retention exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionException, value: float) -> float: ...


@dataclass
class TieredRetentionExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RetentionException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RetentionExceptionMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: RetentionException, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class UnitRetentionExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: RetentionException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRetentionExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RetentionException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RetentionExceptionEngine:
    """Runs the retention exception steps in order and keeps a trace of each."""

    steps: list[RetentionExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RetentionException) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RetentionException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_retention_exception_engine() -> RetentionExceptionEngine:
    return RetentionExceptionEngine(
        steps=[TieredRetentionExceptionAdjuster(bounds=[3955.0, 5943.0, 9881.0], rates=[1.01, 0.97, 1.01]), RetentionExceptionMinimumOffsetAdjuster(weight=1.81), UnitRetentionExceptionAdjuster(factors={"south": 1.15}), MinimumRetentionExceptionAdjuster(minimum=25.0)],
        trace=[],
        floor=2.1,
        ceiling=68207.3,
    )


@dataclass
class RetentionExceptionReport:
    """Totals of retention exceptions by unit."""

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


def build_retention_exception_report(
    title: str,
    items: list[RetentionException],
    clock: Clock,
) -> RetentionExceptionReport:
    groups: dict[str, list[RetentionException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RetentionException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return RetentionExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RetentionExceptionDesk:
    """Moves retention exceptions through their life cycle and keeps a journal of what it did."""

    store: RetentionExceptionStore
    validator: RetentionExceptionValidator
    clock: Clock
    journal: list[str]
    engine: RetentionExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionExceptionStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionExceptionStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention exception {code} not found")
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


def new_retention_exception_desk(store: RetentionExceptionStore, clock: Clock) -> RetentionExceptionDesk:
    return RetentionExceptionDesk(
        store=store,
        validator=default_retention_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_retention_exception_engine(),
    )


def retention_exception_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def retention_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_masking_rule_entries_for_exception(items: list[MaskingRuleEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_retention_exceptions_from_entry(items: list[MaskingRuleEntry]) -> list[RetentionException]:
    out: list[RetentionException] = []
    for item in items:
        derived = new_retention_exception(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def compute_retention_exception(item: RetentionException) -> str:
    return classify_masking_rule_plan(item.adjusted_value())
