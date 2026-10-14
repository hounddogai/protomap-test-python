"""Chargeback thresholds: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.summary.idle_cluster_metric import (
    IdleClusterMetric,
    idle_cluster_metric_weight,
)
from acme_data.domains.costops.query_cost.threshold.global_query_cost_threshold import (
    GlobalQueryCostThreshold,
    normalize_global_query_cost_threshold_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ChargebackThresholdStatus(StrEnum):
    """Where a chargeback threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ChargebackThreshold:
    """A chargeback threshold. Its code is unique within a tenant."""

    code: str
    name: str
    country: str
    approved: bool
    attempts: int
    freshness_hours: int
    bytes_scanned: int
    status: ChargebackThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ChargebackThresholdStatus) -> bool:
        match self.status:
            case ChargebackThresholdStatus.PLANNED:
                return next_ == ChargebackThresholdStatus.CANCELLED
            case ChargebackThresholdStatus.SCHEDULED:
                match next_:
                    case ChargebackThresholdStatus.COMPLETED:
                        return True
                return False
            case ChargebackThresholdStatus.IN_PROGRESS:
                return next_ == ChargebackThresholdStatus.COMPLETED
            case ChargebackThresholdStatus.COMPLETED:
                return next_ == ChargebackThresholdStatus.CANCELLED
        return False

    def move_to(self, next_: ChargebackThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_value(self) -> float:
        return round(float(self.freshness_hours) + float(self.bytes_scanned), 2)

    def copy(self) -> ChargebackThreshold:
        return ChargebackThreshold(
            code=self.code,
            name=self.name,
            country=self.country,
            approved=self.approved,
            attempts=self.attempts,
            freshness_hours=self.freshness_hours,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_chargeback_threshold(code: str, name: str) -> ChargebackThreshold:
    """Starts a chargeback threshold in status planned."""
    return ChargebackThreshold(
        code=code,
        name=name,
        country="",
        approved=False,
        attempts=0,
        freshness_hours=0,
        bytes_scanned=0,
        status=ChargebackThresholdStatus.PLANNED,
    )


class ChargebackThresholdRule(Protocol):
    """A rule a chargeback threshold must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackThreshold) -> list[str]: ...


@dataclass
class ChargebackThresholdRequiredNameRule:
    message: str

    def check(self, item: ChargebackThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackThresholdRequiredCountryRule:
    message: str

    def check(self, item: ChargebackThreshold) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackThresholdApprovedGuardRule:
    limit: int

    def check(self, item: ChargebackThreshold) -> list[str]:
        if item.approved and item.attempts > self.limit:
            return [f"attempts {item.attempts} exceeds {self.limit} while approved"]
        return []


@dataclass
class ChargebackThresholdCountryLengthRule:
    max_length: int

    def check(self, item: ChargebackThreshold) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackThresholdValidator:
    """Runs every rule of a chargeback threshold."""

    rules: list[ChargebackThresholdRule]

    def validate(self, item: ChargebackThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ChargebackThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_threshold_validator() -> ChargebackThresholdValidator:
    return ChargebackThresholdValidator(
        rules=[ChargebackThresholdRequiredNameRule(message="chargeback threshold needs an entry"), ChargebackThresholdRequiredCountryRule(message="chargeback threshold needs an entry"), ChargebackThresholdApprovedGuardRule(limit=16), ChargebackThresholdCountryLengthRule(max_length=86400)],
    )


class ChargebackThresholdStore(Protocol):
    """Keeps chargeback thresholds by code."""

    def find(self, code: str) -> ChargebackThreshold | None: ...

    def save(self, item: ChargebackThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackThreshold]: ...


@dataclass
class MemoryChargebackThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackThreshold]
    order: list[str]

    def find(self, code: str) -> ChargebackThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackThreshold) -> None:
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

    def list(self) -> list[ChargebackThreshold]:
        out: list[ChargebackThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_threshold_store() -> ChargebackThresholdStore:
    return MemoryChargebackThresholdStore(items={}, order=[])


@dataclass
class CachedChargebackThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackThresholdStore
    entries: dict[str, ChargebackThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackThreshold]:
        return self.inner.list()


def new_cached_chargeback_threshold_store(
    inner: MemoryChargebackThresholdStore,
    ttl: int,
    clock: Clock,
) -> ChargebackThresholdStore:
    return CachedChargebackThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ChargebackThresholdQuery:
    """Selects chargeback thresholds. Empty fields match all."""

    country: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackThreshold) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackThreshold]) -> list[ChargebackThreshold]:
        matched: list[ChargebackThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_thresholds(
    store: ChargebackThresholdStore,
    query: ChargebackThresholdQuery,
) -> list[ChargebackThreshold]:
    return query.apply(store.list())


class ChargebackThresholdFactor(Protocol):
    """One step of the chargeback threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackThreshold, value: float) -> float: ...


@dataclass
class FlaggedChargebackThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumChargebackThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentChargebackThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredChargebackThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapChargebackThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ChargebackThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChargebackThresholdEngine:
    """Runs the chargeback threshold steps in order and keeps a trace of each."""

    steps: list[ChargebackThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ChargebackThreshold) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ChargebackThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_chargeback_threshold_engine(flags: Registry) -> ChargebackThresholdEngine:
    return ChargebackThresholdEngine(
        steps=[FlaggedChargebackThresholdAdjuster(flags=flags, flag="chargeback-threshold-strict", percent=7.1), MinimumChargebackThresholdAdjuster(minimum=17.1), PercentChargebackThresholdAdjuster(percent=1.5), TieredChargebackThresholdAdjuster(bounds=[1419.0, 8249.0, 9900.0], rates=[1.02, 1.09, 1.03]), CapChargebackThresholdAdjuster(cap=35863.0)],
        trace=[],
        floor=1.0,
        ceiling=97058.2,
    )


@dataclass
class ChargebackThresholdView:
    """How screens and exports show a chargeback threshold."""

    code: str
    name: str
    country: str
    approved: str
    attempts_text: str
    freshness_hours: str
    bytes_scanned_text: str
    status_label: str


def to_chargeback_threshold_view(item: ChargebackThreshold) -> ChargebackThresholdView:
    return ChargebackThresholdView(
        code=item.code,
        name=truncate(item.name, 120),
        country=item.country,
        approved=f"{item.approved}",
        attempts_text=str(item.attempts),
        freshness_hours=str(item.freshness_hours),
        bytes_scanned_text=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_threshold_views(items: list[ChargebackThreshold]) -> list[ChargebackThresholdView]:
    views: list[ChargebackThresholdView] = []
    for item in items:
        views.append(to_chargeback_threshold_view(item))
    return views


def sum_chargeback_threshold_view(view: ChargebackThresholdView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return float(parsed_attempts) + float(parsed_freshness_hours) + float(parsed_bytes_scanned)


@dataclass
class ChargebackThresholdReport:
    """Totals of chargeback thresholds by country."""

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


def build_chargeback_threshold_report(
    title: str,
    items: list[ChargebackThreshold],
    clock: Clock,
) -> ChargebackThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return ChargebackThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ChargebackThresholdManager:
    """Moves chargeback thresholds through their life cycle and keeps a journal of what it did."""

    store: ChargebackThresholdStore
    validator: ChargebackThresholdValidator
    clock: Clock
    journal: list[str]
    engine: ChargebackThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(ChargebackThresholdStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ChargebackThresholdStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback threshold {code} not found")
        result = self.engine.price(item)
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


def new_chargeback_threshold_manager(
    store: ChargebackThresholdStore,
    clock: Clock,
    flags: Registry,
) -> ChargebackThresholdManager:
    return ChargebackThresholdManager(
        store=store,
        validator=default_chargeback_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_chargeback_threshold_engine(flags),
    )


def normalize_chargeback_threshold_code(code: str) -> str:
    """Puts a chargeback threshold code in its canonical CT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CT-"):
        return clean
    return f"CT-{clean.replace(' ', '-')}"


def merge_chargeback_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_chargeback_threshold(score: float) -> str:
    """Names the band a chargeback threshold score falls in."""
    if score < 3.0:
        return "critical"
    if score < 46.7:
        return "ok"
    if score < 48.4:
        return "watch"
    if score < 89.2:
        return "elevated"
    return "high"


def chargeback_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_global_query_cost_thresholds_for_threshold(items: list[GlobalQueryCostThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_chargeback_thresholds_from_threshold(items: list[GlobalQueryCostThreshold]) -> list[ChargebackThreshold]:
    out: list[ChargebackThreshold] = []
    for item in items:
        derived = new_chargeback_threshold(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_chargeback_threshold(item: ChargebackThreshold) -> str:
    return normalize_global_query_cost_threshold_code(item.code)


def summarize_idle_cluster_metrics_for_threshold(items: list[IdleClusterMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_chargeback_thresholds_from_metric(items: list[IdleClusterMetric]) -> list[ChargebackThreshold]:
    out: list[ChargebackThreshold] = []
    for item in items:
        derived = new_chargeback_threshold(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def score_chargeback_threshold(item: ChargebackThreshold) -> float:
    return idle_cluster_metric_weight(5, True)
