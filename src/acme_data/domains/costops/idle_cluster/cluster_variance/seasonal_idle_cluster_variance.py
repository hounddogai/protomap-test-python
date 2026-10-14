"""Seasonal idle cluster variances: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalIdleClusterVarianceStatus(StrEnum):
    """Where a seasonal idle cluster variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalIdleClusterVariance:
    """One seasonal idle cluster variance, with what the planners need to act on it."""

    code: str
    label: str
    category: str
    contact_email: str
    capacity: int
    country: str
    accuracy: float
    status: SeasonalIdleClusterVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalIdleClusterVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalIdleClusterVarianceStatus) -> bool:
        match self.status:
            case SeasonalIdleClusterVarianceStatus.DRAFT:
                match next_:
                    case SeasonalIdleClusterVarianceStatus.ACTIVE | SeasonalIdleClusterVarianceStatus.SUSPENDED:
                        return True
                return False
            case SeasonalIdleClusterVarianceStatus.PENDING:
                return next_ == SeasonalIdleClusterVarianceStatus.SUSPENDED or next_ == SeasonalIdleClusterVarianceStatus.CLOSED
            case SeasonalIdleClusterVarianceStatus.ACTIVE:
                match next_:
                    case SeasonalIdleClusterVarianceStatus.SUSPENDED:
                        return True
                return False
            case SeasonalIdleClusterVarianceStatus.SUSPENDED:
                return next_ == SeasonalIdleClusterVarianceStatus.CLOSED
        return False

    def move_to(self, next_: SeasonalIdleClusterVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal idle cluster variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'seasonal idle cluster variance'} {self.code}"

    def effective_value(self) -> float:
        return round(self.accuracy * float(self.capacity), 2)

    def copy(self) -> SeasonalIdleClusterVariance:
        return SeasonalIdleClusterVariance(
            code=self.code,
            label=self.label,
            category=self.category,
            contact_email=self.contact_email,
            capacity=self.capacity,
            country=self.country,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_seasonal_idle_cluster_variance(code: str, label: str) -> SeasonalIdleClusterVariance:
    """Starts a seasonal idle cluster variance in status draft."""
    return SeasonalIdleClusterVariance(
        code=code,
        label=label,
        category="",
        contact_email="",
        capacity=0,
        country="",
        accuracy=0.0,
        status=SeasonalIdleClusterVarianceStatus.DRAFT,
    )


class SeasonalIdleClusterVarianceRule(Protocol):
    """A rule a seasonal idle cluster variance must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalIdleClusterVariance) -> list[str]: ...


@dataclass
class SeasonalIdleClusterVarianceCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalIdleClusterVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalIdleClusterVarianceAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalIdleClusterVariance) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class SeasonalIdleClusterVarianceCategoryLengthRule:
    max_length: int

    def check(self, item: SeasonalIdleClusterVariance) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalIdleClusterVarianceRequiredLabelRule:
    message: str

    def check(self, item: SeasonalIdleClusterVariance) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalIdleClusterVarianceRequiredCategoryRule:
    message: str

    def check(self, item: SeasonalIdleClusterVariance) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalIdleClusterVarianceValidator:
    """Runs every rule of a seasonal idle cluster variance."""

    rules: list[SeasonalIdleClusterVarianceRule]

    def validate(self, item: SeasonalIdleClusterVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalIdleClusterVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalIdleClusterVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_idle_cluster_variance_validator() -> SeasonalIdleClusterVarianceValidator:
    return SeasonalIdleClusterVarianceValidator(
        rules=[SeasonalIdleClusterVarianceCodePrefixRule(prefix="ACM"), SeasonalIdleClusterVarianceAccuracyRangeRule(min=9.7, max=3818.9), SeasonalIdleClusterVarianceCategoryLengthRule(max_length=16), SeasonalIdleClusterVarianceRequiredLabelRule(message="seasonal idle cluster variance needs a value"), SeasonalIdleClusterVarianceRequiredCategoryRule(message="seasonal idle cluster variance needs this field")],
    )


class SeasonalIdleClusterVarianceStore(Protocol):
    """Keeps seasonal idle cluster variances by code."""

    def find(self, code: str) -> SeasonalIdleClusterVariance | None: ...

    def save(self, item: SeasonalIdleClusterVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalIdleClusterVariance]: ...


@dataclass
class MemorySeasonalIdleClusterVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalIdleClusterVariance]
    order: list[str]

    def find(self, code: str) -> SeasonalIdleClusterVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalIdleClusterVariance) -> None:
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

    def list(self) -> list[SeasonalIdleClusterVariance]:
        out: list[SeasonalIdleClusterVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_idle_cluster_variance_store() -> SeasonalIdleClusterVarianceStore:
    return MemorySeasonalIdleClusterVarianceStore(items={}, order=[])


@dataclass
class CachedSeasonalIdleClusterVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalIdleClusterVarianceStore
    entries: dict[str, SeasonalIdleClusterVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalIdleClusterVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalIdleClusterVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalIdleClusterVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalIdleClusterVariance]:
        return self.inner.list()


def new_cached_seasonal_idle_cluster_variance_store(
    inner: MemorySeasonalIdleClusterVarianceStore,
    ttl: int,
    clock: Clock,
) -> SeasonalIdleClusterVarianceStore:
    return CachedSeasonalIdleClusterVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalIdleClusterVarianceQuery:
    """Selects seasonal idle cluster variances. Empty fields match all."""

    category: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalIdleClusterVariance) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalIdleClusterVariance]) -> list[SeasonalIdleClusterVariance]:
        matched: list[SeasonalIdleClusterVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_idle_cluster_variances(
    store: SeasonalIdleClusterVarianceStore,
    query: SeasonalIdleClusterVarianceQuery,
) -> list[SeasonalIdleClusterVariance]:
    return query.apply(store.list())


class SeasonalIdleClusterVarianceStep(Protocol):
    """One step of the seasonal idle cluster variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalIdleClusterVariance, value: float) -> float: ...


@dataclass
class FlaggedSeasonalIdleClusterVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalIdleClusterVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategorySeasonalIdleClusterVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: SeasonalIdleClusterVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentSeasonalIdleClusterVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalIdleClusterVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalIdleClusterVarianceAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: SeasonalIdleClusterVariance, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class SeasonalIdleClusterVarianceEngine:
    """Runs the seasonal idle cluster variance steps in order and keeps a trace of each."""

    steps: list[SeasonalIdleClusterVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalIdleClusterVariance) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalIdleClusterVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_idle_cluster_variance_engine(flags: Registry) -> SeasonalIdleClusterVarianceEngine:
    return SeasonalIdleClusterVarianceEngine(
        steps=[FlaggedSeasonalIdleClusterVarianceAdjuster(flags=flags, flag="seasonal-idle-cluster-variance-legacy", percent=10.0), CategorySeasonalIdleClusterVarianceAdjuster(factors={"south": 1.2}), PercentSeasonalIdleClusterVarianceAdjuster(percent=-7.8), SeasonalIdleClusterVarianceAccuracyOffsetAdjuster(weight=1.68)],
        trace=[],
        floor=4.0,
        ceiling=58235.9,
    )


@dataclass
class SeasonalIdleClusterVarianceReport:
    """Totals of seasonal idle cluster variances by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_seasonal_idle_cluster_variance_report(
    title: str,
    items: list[SeasonalIdleClusterVariance],
    clock: Clock,
) -> SeasonalIdleClusterVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalIdleClusterVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalIdleClusterVarianceDesk:
    """Moves seasonal idle cluster variances through their life cycle and keeps a journal of what it did."""

    store: SeasonalIdleClusterVarianceStore
    validator: SeasonalIdleClusterVarianceValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalIdleClusterVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal idle cluster variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalIdleClusterVarianceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal idle cluster variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalIdleClusterVarianceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal idle cluster variance {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_seasonal_idle_cluster_variance_desk(
    store: SeasonalIdleClusterVarianceStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalIdleClusterVarianceDesk:
    return SeasonalIdleClusterVarianceDesk(
        store=store,
        validator=default_seasonal_idle_cluster_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_idle_cluster_variance_engine(flags),
    )


def seasonal_idle_cluster_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65819.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65819.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_seasonal_idle_cluster_variance(score: float) -> str:
    """Names the band a seasonal idle cluster variance score falls in."""
    if score < 28.1:
        return "critical"
    if score < 59.4:
        return "elevated"
    if score < 72.3:
        return "ok"
    if score < 98.8:
        return "minimal"
    return "medium"


def merge_seasonal_idle_cluster_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_idle_cluster_variance_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
