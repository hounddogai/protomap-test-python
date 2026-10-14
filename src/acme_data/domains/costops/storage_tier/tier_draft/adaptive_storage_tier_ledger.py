"""Adaptive storage tier ledgers: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveStorageTierLedgerStatus(StrEnum):
    """Where a adaptive storage tier ledger is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveStorageTierLedger:
    """A adaptive storage tier ledger. Its code is unique within a tenant."""

    code: str
    name: str
    country: str
    starts_at: int
    rate: float
    title: str
    maximum: float
    label: str
    priority: int
    status: AdaptiveStorageTierLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveStorageTierLedgerStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveStorageTierLedgerStatus) -> bool:
        match self.status:
            case AdaptiveStorageTierLedgerStatus.NEW:
                return next_ == AdaptiveStorageTierLedgerStatus.DONE
            case AdaptiveStorageTierLedgerStatus.QUEUED:
                match next_:
                    case AdaptiveStorageTierLedgerStatus.RUNNING:
                        return True
                return False
            case AdaptiveStorageTierLedgerStatus.RUNNING:
                match next_:
                    case AdaptiveStorageTierLedgerStatus.DONE | AdaptiveStorageTierLedgerStatus.FAILED:
                        return True
                return False
            case AdaptiveStorageTierLedgerStatus.DONE:
                return next_ == AdaptiveStorageTierLedgerStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveStorageTierLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive storage tier ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'adaptive storage tier ledger'} {self.code}"

    def projected_value(self) -> float:
        return round(self.maximum + float(self.starts_at), 2)

    def copy(self) -> AdaptiveStorageTierLedger:
        return AdaptiveStorageTierLedger(
            code=self.code,
            name=self.name,
            country=self.country,
            starts_at=self.starts_at,
            rate=self.rate,
            title=self.title,
            maximum=self.maximum,
            label=self.label,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_storage_tier_ledger(code: str, name: str) -> AdaptiveStorageTierLedger:
    """Starts a adaptive storage tier ledger in status new."""
    return AdaptiveStorageTierLedger(
        code=code,
        name=name,
        country="",
        starts_at=0,
        rate=0.0,
        title="",
        maximum=0.0,
        label="",
        priority=0,
        status=AdaptiveStorageTierLedgerStatus.NEW,
    )


class AdaptiveStorageTierLedgerRule(Protocol):
    """A rule a adaptive storage tier ledger must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveStorageTierLedger) -> list[str]: ...


@dataclass
class AdaptiveStorageTierLedgerMaximumRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveStorageTierLedger) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveStorageTierLedgerNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveStorageTierLedger) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveStorageTierLedgerRequiredCountryRule:
    message: str

    def check(self, item: AdaptiveStorageTierLedger) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveStorageTierLedgerRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveStorageTierLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveStorageTierLedgerRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveStorageTierLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveStorageTierLedgerValidator:
    """Runs every rule of a adaptive storage tier ledger."""

    rules: list[AdaptiveStorageTierLedgerRule]

    def validate(self, item: AdaptiveStorageTierLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveStorageTierLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveStorageTierLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_storage_tier_ledger_validator() -> AdaptiveStorageTierLedgerValidator:
    return AdaptiveStorageTierLedgerValidator(
        rules=[AdaptiveStorageTierLedgerMaximumRangeRule(min=7.2, max=4167.4), AdaptiveStorageTierLedgerNameLengthRule(max_length=16), AdaptiveStorageTierLedgerRequiredCountryRule(message="adaptive storage tier ledger needs this field"), AdaptiveStorageTierLedgerRequiredTitleRule(message="adaptive storage tier ledger needs an entry"), AdaptiveStorageTierLedgerRequiredCodeRule(message="adaptive storage tier ledger needs a value")],
    )


class AdaptiveStorageTierLedgerStore(Protocol):
    """Keeps adaptive storage tier ledgers by code."""

    def find(self, code: str) -> AdaptiveStorageTierLedger | None: ...

    def save(self, item: AdaptiveStorageTierLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveStorageTierLedger]: ...


@dataclass
class MemoryAdaptiveStorageTierLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveStorageTierLedger]
    order: list[str]

    def find(self, code: str) -> AdaptiveStorageTierLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveStorageTierLedger) -> None:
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

    def list(self) -> list[AdaptiveStorageTierLedger]:
        out: list[AdaptiveStorageTierLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_storage_tier_ledger_store() -> AdaptiveStorageTierLedgerStore:
    return MemoryAdaptiveStorageTierLedgerStore(items={}, order=[])


@dataclass
class CachedAdaptiveStorageTierLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveStorageTierLedgerStore
    entries: dict[str, AdaptiveStorageTierLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveStorageTierLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveStorageTierLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveStorageTierLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveStorageTierLedger]:
        return self.inner.list()


def new_cached_adaptive_storage_tier_ledger_store(
    inner: MemoryAdaptiveStorageTierLedgerStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveStorageTierLedgerStore:
    return CachedAdaptiveStorageTierLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveStorageTierLedgerQuery:
    """Selects adaptive storage tier ledgers. Empty fields match all."""

    country: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveStorageTierLedger) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveStorageTierLedger]) -> list[AdaptiveStorageTierLedger]:
        matched: list[AdaptiveStorageTierLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_storage_tier_ledgers(
    store: AdaptiveStorageTierLedgerStore,
    query: AdaptiveStorageTierLedgerQuery,
) -> list[AdaptiveStorageTierLedger]:
    return query.apply(store.list())


class AdaptiveStorageTierLedgerStep(Protocol):
    """One step of the adaptive storage tier ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveStorageTierLedger, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveStorageTierLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveStorageTierLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryAdaptiveStorageTierLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: AdaptiveStorageTierLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingAdaptiveStorageTierLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveStorageTierLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentAdaptiveStorageTierLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveStorageTierLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptiveStorageTierLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveStorageTierLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveStorageTierLedgerEngine:
    """Runs the adaptive storage tier ledger steps in order and keeps a trace of each."""

    steps: list[AdaptiveStorageTierLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveStorageTierLedger) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveStorageTierLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_storage_tier_ledger_engine(flags: Registry) -> AdaptiveStorageTierLedgerEngine:
    return AdaptiveStorageTierLedgerEngine(
        steps=[FlaggedAdaptiveStorageTierLedgerAdjuster(flags=flags, flag="adaptive-storage-tier-ledger-lenient", percent=-3.9), CountryAdaptiveStorageTierLedgerAdjuster(factors={"central": 0.85, "south": 0.92}), RoundingAdaptiveStorageTierLedgerAdjuster(step=0.1), PercentAdaptiveStorageTierLedgerAdjuster(percent=3.5), TieredAdaptiveStorageTierLedgerAdjuster(bounds=[6764.0, 7253.0, 9834.0], rates=[1.15, 0.94, 1.08])],
        trace=[],
        floor=2.6,
        ceiling=70965.4,
    )


@dataclass
class AdaptiveStorageTierLedgerView:
    """How screens and exports show a adaptive storage tier ledger."""

    code: str
    name: str
    country: str
    starts_at_text: str
    rate: str
    title: str
    maximum: str
    label: str
    priority: str
    status_label: str


def to_adaptive_storage_tier_ledger_view(item: AdaptiveStorageTierLedger) -> AdaptiveStorageTierLedgerView:
    return AdaptiveStorageTierLedgerView(
        code=item.code,
        name=item.name,
        country=truncate(item.country, 120),
        starts_at_text=str(item.starts_at),
        rate=format(item.rate, ".2f"),
        title=truncate(item.title, 120),
        maximum=format(item.maximum, ".2f"),
        label=item.label,
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_storage_tier_ledger_views(
    items: list[AdaptiveStorageTierLedger],
) -> list[AdaptiveStorageTierLedgerView]:
    views: list[AdaptiveStorageTierLedgerView] = []
    for item in items:
        views.append(to_adaptive_storage_tier_ledger_view(item))
    return views


def sum_adaptive_storage_tier_ledger_view(view: AdaptiveStorageTierLedgerView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_rate = float(view.rate)
    parsed_maximum = float(view.maximum)
    return float(parsed_starts_at) + parsed_rate + parsed_maximum


@dataclass
class AdaptiveStorageTierLedgerReport:
    """Totals of adaptive storage tier ledgers by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_adaptive_storage_tier_ledger_report(
    title: str,
    items: list[AdaptiveStorageTierLedger],
    clock: Clock,
) -> AdaptiveStorageTierLedgerReport:
    groups: dict[str, list[AdaptiveStorageTierLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveStorageTierLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return AdaptiveStorageTierLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_adaptive_storage_tier_ledger_code(code: str) -> str:
    """Puts a adaptive storage tier ledger code in its canonical ASTL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ASTL-"):
        return clean
    return f"ASTL-{clean.replace(' ', '-')}"


def probe_adaptive_storage_tier_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-storage-tier-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
