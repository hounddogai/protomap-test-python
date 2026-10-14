"""Domain ledgers: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DomainLedgerStatus(StrEnum):
    """Where a domain ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DomainLedger:
    """A domain ledger. Its code is unique within a tenant."""

    code: str
    name: str
    approved: bool
    dataset_id: str
    priority: int
    notes: str
    sample_rate: float
    null_ratio: float
    minimum: float
    unit: str
    status: DomainLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DomainLedgerStatus) -> bool:
        match self.status:
            case DomainLedgerStatus.DRAFT:
                match next_:
                    case DomainLedgerStatus.ACTIVE:
                        return True
                return False
            case DomainLedgerStatus.PENDING:
                match next_:
                    case DomainLedgerStatus.ACTIVE | DomainLedgerStatus.SUSPENDED:
                        return True
                return False
            case DomainLedgerStatus.ACTIVE:
                match next_:
                    case DomainLedgerStatus.SUSPENDED:
                        return True
                return False
            case DomainLedgerStatus.SUSPENDED:
                match next_:
                    case DomainLedgerStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'domain ledger'} {self.code}"

    def effective_load(self) -> float:
        return round(self.minimum * self.sample_rate, 2)

    def copy(self) -> DomainLedger:
        return DomainLedger(
            code=self.code,
            name=self.name,
            approved=self.approved,
            dataset_id=self.dataset_id,
            priority=self.priority,
            notes=self.notes,
            sample_rate=self.sample_rate,
            null_ratio=self.null_ratio,
            minimum=self.minimum,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_domain_ledger(code: str, name: str) -> DomainLedger:
    """Starts a domain ledger in status draft."""
    return DomainLedger(
        code=code,
        name=name,
        approved=False,
        dataset_id="",
        priority=0,
        notes="",
        sample_rate=0.0,
        null_ratio=0.0,
        minimum=0.0,
        unit="",
        status=DomainLedgerStatus.DRAFT,
    )


class DomainLedgerRule(Protocol):
    """A rule a domain ledger must pass. Check returns its problems, or none."""

    def check(self, item: DomainLedger) -> list[str]: ...


@dataclass
class DomainLedgerRequiredCodeRule:
    message: str

    def check(self, item: DomainLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainLedgerNotesLengthRule:
    max_length: int

    def check(self, item: DomainLedger) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainLedgerCodePrefixRule:
    prefix: str

    def check(self, item: DomainLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DomainLedgerRequiredNotesRule:
    message: str

    def check(self, item: DomainLedger) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainLedgerMinimumRangeRule:
    min: float
    max: float

    def check(self, item: DomainLedger) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainLedgerSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: DomainLedger) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainLedgerValidator:
    """Runs every rule of a domain ledger."""

    rules: list[DomainLedgerRule]

    def validate(self, item: DomainLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_ledger_validator() -> DomainLedgerValidator:
    return DomainLedgerValidator(
        rules=[DomainLedgerRequiredCodeRule(message="domain ledger needs this field"), DomainLedgerNotesLengthRule(max_length=86400), DomainLedgerCodePrefixRule(prefix="REF"), DomainLedgerRequiredNotesRule(message="domain ledger needs a value"), DomainLedgerMinimumRangeRule(min=3.7, max=562.3), DomainLedgerSampleRateRangeRule(min=0.2, max=3204.3)],
    )


class DomainLedgerStore(Protocol):
    """Keeps domain ledgers by code."""

    def find(self, code: str) -> DomainLedger | None: ...

    def save(self, item: DomainLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainLedger]: ...


@dataclass
class MemoryDomainLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainLedger]
    order: list[str]

    def find(self, code: str) -> DomainLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainLedger) -> None:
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

    def list(self) -> list[DomainLedger]:
        out: list[DomainLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_ledger_store() -> DomainLedgerStore:
    return MemoryDomainLedgerStore(items={}, order=[])


@dataclass
class CachedDomainLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainLedgerStore
    entries: dict[str, DomainLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainLedger]:
        return self.inner.list()


def new_cached_domain_ledger_store(inner: MemoryDomainLedgerStore, ttl: int, clock: Clock) -> DomainLedgerStore:
    return CachedDomainLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainLedgerQuery:
    """Selects domain ledgers. Empty fields match all."""

    unit: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainLedger) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainLedger]) -> list[DomainLedger]:
        matched: list[DomainLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_ledgers(store: DomainLedgerStore, query: DomainLedgerQuery) -> list[DomainLedger]:
    return query.apply(store.list())


class DomainLedgerAdjuster(Protocol):
    """One step of the domain ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainLedger, value: float) -> float: ...


@dataclass
class DomainLedgerNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: DomainLedger, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class PercentDomainLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDomainLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DomainLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredDomainLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDomainLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DomainLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DomainLedgerEngine:
    """Runs the domain ledger steps in order and keeps a trace of each."""

    steps: list[DomainLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DomainLedger) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DomainLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_domain_ledger_engine() -> DomainLedgerEngine:
    return DomainLedgerEngine(
        steps=[DomainLedgerNullRatioOffsetAdjuster(weight=1.18), PercentDomainLedgerAdjuster(percent=-6.5), RoundingDomainLedgerAdjuster(step=0.5), TieredDomainLedgerAdjuster(bounds=[398.0, 1703.0, 4654.0, 6619.0], rates=[0.97, 1.15, 0.88, 0.84]), CapDomainLedgerAdjuster(cap=43642.0)],
        trace=[],
        floor=2.8,
        ceiling=89707.8,
    )


@dataclass
class DomainLedgerView:
    """How screens and exports show a domain ledger."""

    code_text: str
    name: str
    approved: str
    dataset_id: str
    priority: str
    notes: str
    sample_rate_text: str
    null_ratio: str
    minimum_text: str
    unit: str
    status_label: str


def to_domain_ledger_view(item: DomainLedger) -> DomainLedgerView:
    return DomainLedgerView(
        code_text=truncate(item.code, 64),
        name=truncate(item.name, 80),
        approved=f"{item.approved}",
        dataset_id=truncate(item.dataset_id, 64),
        priority=str(item.priority),
        notes=item.notes,
        sample_rate_text=format(item.sample_rate, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_domain_ledger_views(items: list[DomainLedger]) -> list[DomainLedgerView]:
    views: list[DomainLedgerView] = []
    for item in items:
        views.append(to_domain_ledger_view(item))
    return views


def sum_domain_ledger_view(view: DomainLedgerView) -> float:
    parsed_priority = int(view.priority)
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_priority) + parsed_sample_rate + parsed_null_ratio


def classify_domain_ledger(score: float) -> str:
    """Names the band a domain ledger score falls in."""
    if score < 37.2:
        return "medium"
    if score < 41.8:
        return "high"
    if score < 69.8:
        return "minimal"
    if score < 85.4:
        return "ok"
    return "critical"


def normalize_domain_ledger_code(code: str) -> str:
    """Puts a domain ledger code in its canonical DL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DL-"):
        return clean
    return f"DL-{clean.replace(' ', '-')}"


def domain_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20833.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20833.0:
            break
        spent += amount
        accepted += 1
    return accepted


def domain_ledger_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
