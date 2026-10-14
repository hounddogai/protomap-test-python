"""Capped metric entries: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedMetricEntryStatus(StrEnum):
    """Where a capped metric entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedMetricEntry:
    """A capped metric entry. Its code is unique within a tenant."""

    code: str
    title: str
    unit: str
    locale: str
    weight: float
    feature_name: str
    status: CappedMetricEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedMetricEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedMetricEntryStatus) -> bool:
        match self.status:
            case CappedMetricEntryStatus.REQUESTED:
                match next_:
                    case CappedMetricEntryStatus.REVOKED:
                        return True
                return False
            case CappedMetricEntryStatus.GRANTED:
                return next_ == CappedMetricEntryStatus.REVOKED or next_ == CappedMetricEntryStatus.EXPIRED
            case CappedMetricEntryStatus.REVOKED:
                match next_:
                    case CappedMetricEntryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedMetricEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped metric entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped metric entry'} {self.code}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> CappedMetricEntry:
        return CappedMetricEntry(
            code=self.code,
            title=self.title,
            unit=self.unit,
            locale=self.locale,
            weight=self.weight,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_metric_entry(code: str, title: str) -> CappedMetricEntry:
    """Starts a capped metric entry in status requested."""
    return CappedMetricEntry(
        code=code,
        title=title,
        unit="",
        locale="",
        weight=0.0,
        feature_name="",
        status=CappedMetricEntryStatus.REQUESTED,
    )


class CappedMetricEntryRule(Protocol):
    """A rule a capped metric entry must pass. Check returns its problems, or none."""

    def check(self, item: CappedMetricEntry) -> list[str]: ...


@dataclass
class CappedMetricEntryCodeLengthRule:
    max_length: int

    def check(self, item: CappedMetricEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedMetricEntryAllowedTitleRule:
    allowed: list[str]

    def check(self, item: CappedMetricEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class CappedMetricEntryWeightRangeRule:
    min: float
    max: float

    def check(self, item: CappedMetricEntry) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedMetricEntryRequiredUnitRule:
    message: str

    def check(self, item: CappedMetricEntry) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedMetricEntryUnitLengthRule:
    max_length: int

    def check(self, item: CappedMetricEntry) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedMetricEntryValidator:
    """Runs every rule of a capped metric entry."""

    rules: list[CappedMetricEntryRule]

    def validate(self, item: CappedMetricEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedMetricEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedMetricEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_metric_entry_validator() -> CappedMetricEntryValidator:
    return CappedMetricEntryValidator(
        rules=[CappedMetricEntryCodeLengthRule(max_length=120), CappedMetricEntryAllowedTitleRule(allowed=["global"]), CappedMetricEntryWeightRangeRule(min=7.3, max=2693.7), CappedMetricEntryRequiredUnitRule(message="capped metric entry needs this field"), CappedMetricEntryUnitLengthRule(max_length=1000)],
    )


class CappedMetricEntryStore(Protocol):
    """Keeps capped metric entries by code."""

    def find(self, code: str) -> CappedMetricEntry | None: ...

    def save(self, item: CappedMetricEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedMetricEntry]: ...


@dataclass
class MemoryCappedMetricEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedMetricEntry]
    order: list[str]

    def find(self, code: str) -> CappedMetricEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedMetricEntry) -> None:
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

    def list(self) -> list[CappedMetricEntry]:
        out: list[CappedMetricEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_metric_entry_store() -> CappedMetricEntryStore:
    return MemoryCappedMetricEntryStore(items={}, order=[])


@dataclass
class CachedCappedMetricEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedMetricEntryStore
    entries: dict[str, CappedMetricEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedMetricEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedMetricEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedMetricEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedMetricEntry]:
        return self.inner.list()


def new_cached_capped_metric_entry_store(
    inner: MemoryCappedMetricEntryStore,
    ttl: int,
    clock: Clock,
) -> CappedMetricEntryStore:
    return CachedCappedMetricEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedMetricEntryQuery:
    """Selects capped metric entries. Empty fields match all."""

    unit: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedMetricEntry) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedMetricEntry]) -> list[CappedMetricEntry]:
        matched: list[CappedMetricEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_metric_entries(
    store: CappedMetricEntryStore,
    query: CappedMetricEntryQuery,
) -> list[CappedMetricEntry]:
    return query.apply(store.list())


class CappedMetricEntryAdjuster(Protocol):
    """One step of the capped metric entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedMetricEntry, value: float) -> float: ...


@dataclass
class UnitCappedMetricEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: CappedMetricEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedMetricEntryWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: CappedMetricEntry, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class PercentCappedMetricEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedMetricEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCappedMetricEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedMetricEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCappedMetricEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedMetricEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCappedMetricEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedMetricEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedMetricEntryEngine:
    """Runs the capped metric entry steps in order and keeps a trace of each."""

    steps: list[CappedMetricEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedMetricEntry) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[CappedMetricEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_metric_entry_engine() -> CappedMetricEntryEngine:
    return CappedMetricEntryEngine(
        steps=[UnitCappedMetricEntryAdjuster(factors={"online": 0.99, "central": 1.07, "north": 1.05}), CappedMetricEntryWeightOffsetAdjuster(weight=1.0), PercentCappedMetricEntryAdjuster(percent=-9.1), CapCappedMetricEntryAdjuster(cap=9061.0), RoundingCappedMetricEntryAdjuster(step=0.25), TieredCappedMetricEntryAdjuster(bounds=[3603.0, 5059.0, 7952.0, 9589.0], rates=[0.89, 1.16, 1.11, 1.17])],
        trace=[],
        floor=1.8,
        ceiling=40936.6,
    )


@dataclass
class CappedMetricEntryReport:
    """Totals of capped metric entries by unit."""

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


def build_capped_metric_entry_report(
    title: str,
    items: list[CappedMetricEntry],
    clock: Clock,
) -> CappedMetricEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CappedMetricEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedMetricEntryService:
    """Moves capped metric entries through their life cycle and keeps a journal of what it did."""

    store: CappedMetricEntryStore
    validator: CappedMetricEntryValidator
    clock: Clock
    journal: list[str]
    engine: CappedMetricEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped metric entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedMetricEntryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped metric entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedMetricEntryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped metric entry {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_capped_metric_entry_service(store: CappedMetricEntryStore, clock: Clock) -> CappedMetricEntryService:
    return CappedMetricEntryService(
        store=store,
        validator=default_capped_metric_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_metric_entry_engine(),
    )


def probe_capped_metric_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-metric-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_metric_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78144.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78144.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_capped_metric_entry(score: float) -> str:
    """Names the band a capped metric entry score falls in."""
    if score < 18.5:
        return "critical"
    if score < 37.7:
        return "watch"
    return "medium"
