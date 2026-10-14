"""Adaptive experiment ledgers: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.analysis_metric.tiered_analysis_metric import (
    TieredAnalysisMetric,
    classify_tiered_analysis_metric,
)
from acme_data.domains.experimentation.exposure.quota.exposure_quota import exposure_quota_bucket
from acme_data.domains.experimentation.exposure.quota.rolling_exposure_allocation import RollingExposureAllocation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class AdaptiveExperimentLedgerStatus(StrEnum):
    """Where a adaptive experiment ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveExperimentLedger:
    """A adaptive experiment ledger as the experiment team keeps it."""

    code: str
    label: str
    grace_days: int
    margin: float
    priority: int
    owner_id: str
    status: AdaptiveExperimentLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExperimentLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExperimentLedgerStatus) -> bool:
        match self.status:
            case AdaptiveExperimentLedgerStatus.DRAFT:
                match next_:
                    case AdaptiveExperimentLedgerStatus.PENDING | AdaptiveExperimentLedgerStatus.ACTIVE:
                        return True
                return False
            case AdaptiveExperimentLedgerStatus.PENDING:
                match next_:
                    case AdaptiveExperimentLedgerStatus.SUSPENDED | AdaptiveExperimentLedgerStatus.CLOSED:
                        return True
                return False
            case AdaptiveExperimentLedgerStatus.ACTIVE:
                return next_ == AdaptiveExperimentLedgerStatus.SUSPENDED or next_ == AdaptiveExperimentLedgerStatus.CLOSED
            case AdaptiveExperimentLedgerStatus.SUSPENDED:
                match next_:
                    case AdaptiveExperimentLedgerStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveExperimentLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive experiment ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_volume(self) -> float:
        return round(float(self.priority) * float(self.grace_days), 2)

    def copy(self) -> AdaptiveExperimentLedger:
        return AdaptiveExperimentLedger(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            margin=self.margin,
            priority=self.priority,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_experiment_ledger(code: str, label: str) -> AdaptiveExperimentLedger:
    """Starts a adaptive experiment ledger in status draft."""
    return AdaptiveExperimentLedger(
        code=code,
        label=label,
        grace_days=0,
        margin=0.0,
        priority=0,
        owner_id="",
        status=AdaptiveExperimentLedgerStatus.DRAFT,
    )


class AdaptiveExperimentLedgerRule(Protocol):
    """A rule a adaptive experiment ledger must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExperimentLedger) -> list[str]: ...


@dataclass
class AdaptiveExperimentLedgerRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveExperimentLedger) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExperimentLedgerMarginRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveExperimentLedger) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveExperimentLedgerGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveExperimentLedger) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveExperimentLedgerOwnerIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveExperimentLedger) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExperimentLedgerAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: AdaptiveExperimentLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is stale"]
        return []


@dataclass
class AdaptiveExperimentLedgerCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveExperimentLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveExperimentLedgerValidator:
    """Runs every rule of a adaptive experiment ledger."""

    rules: list[AdaptiveExperimentLedgerRule]

    def validate(self, item: AdaptiveExperimentLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveExperimentLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExperimentLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_experiment_ledger_validator() -> AdaptiveExperimentLedgerValidator:
    return AdaptiveExperimentLedgerValidator(
        rules=[AdaptiveExperimentLedgerRequiredLabelRule(message="adaptive experiment ledger needs a value"), AdaptiveExperimentLedgerMarginRangeRule(min=8.1, max=2203.8), AdaptiveExperimentLedgerGraceDaysRangeRule(min=32, max=120), AdaptiveExperimentLedgerOwnerIdLengthRule(max_length=32), AdaptiveExperimentLedgerAllowedOwnerIdRule(allowed=[]), AdaptiveExperimentLedgerCodePrefixRule(prefix="OPS")],
    )


class AdaptiveExperimentLedgerStore(Protocol):
    """Keeps adaptive experiment ledgers by code."""

    def find(self, code: str) -> AdaptiveExperimentLedger | None: ...

    def save(self, item: AdaptiveExperimentLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveExperimentLedger]: ...


@dataclass
class MemoryAdaptiveExperimentLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveExperimentLedger]
    order: list[str]

    def find(self, code: str) -> AdaptiveExperimentLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveExperimentLedger) -> None:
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

    def list(self) -> list[AdaptiveExperimentLedger]:
        out: list[AdaptiveExperimentLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_experiment_ledger_store() -> AdaptiveExperimentLedgerStore:
    return MemoryAdaptiveExperimentLedgerStore(items={}, order=[])


@dataclass
class CachedAdaptiveExperimentLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveExperimentLedgerStore
    entries: dict[str, AdaptiveExperimentLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveExperimentLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveExperimentLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveExperimentLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveExperimentLedger]:
        return self.inner.list()


def new_cached_adaptive_experiment_ledger_store(
    inner: MemoryAdaptiveExperimentLedgerStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveExperimentLedgerStore:
    return CachedAdaptiveExperimentLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveExperimentLedgerQuery:
    """Selects adaptive experiment ledgers. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveExperimentLedger) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveExperimentLedger]) -> list[AdaptiveExperimentLedger]:
        matched: list[AdaptiveExperimentLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_experiment_ledgers(
    store: AdaptiveExperimentLedgerStore,
    query: AdaptiveExperimentLedgerQuery,
) -> list[AdaptiveExperimentLedger]:
    return query.apply(store.list())


class AdaptiveExperimentLedgerModifier(Protocol):
    """One step of the adaptive experiment ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveExperimentLedger, value: float) -> float: ...


@dataclass
class TieredAdaptiveExperimentLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveExperimentLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelAdaptiveExperimentLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveExperimentLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAdaptiveExperimentLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveExperimentLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveExperimentLedgerEngine:
    """Runs the adaptive experiment ledger steps in order and keeps a trace of each."""

    steps: list[AdaptiveExperimentLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveExperimentLedger) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[AdaptiveExperimentLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_experiment_ledger_engine(flags: Registry) -> AdaptiveExperimentLedgerEngine:
    return AdaptiveExperimentLedgerEngine(
        steps=[TieredAdaptiveExperimentLedgerAdjuster(bounds=[6097.0, 6315.0, 6566.0], rates=[0.88, 1.13, 0.95]), LabelAdaptiveExperimentLedgerAdjuster(factors={"west": 1.26}), FlaggedAdaptiveExperimentLedgerAdjuster(flags=flags, flag="adaptive-experiment-ledger-rolling", percent=4.3)],
        trace=[],
        floor=1.6,
        ceiling=85200.2,
    )


@dataclass
class AdaptiveExperimentLedgerView:
    """How screens and exports show a adaptive experiment ledger."""

    code_text: str
    label: str
    grace_days: str
    margin: str
    priority_text: str
    owner_id: str
    status_label: str


def to_adaptive_experiment_ledger_view(item: AdaptiveExperimentLedger) -> AdaptiveExperimentLedgerView:
    return AdaptiveExperimentLedgerView(
        code_text=truncate(item.code, 120),
        label=truncate(item.label, 64),
        grace_days=str(item.grace_days),
        margin=format(item.margin, ".2f"),
        priority_text=str(item.priority),
        owner_id=truncate(item.owner_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_experiment_ledger_views(
    items: list[AdaptiveExperimentLedger],
) -> list[AdaptiveExperimentLedgerView]:
    views: list[AdaptiveExperimentLedgerView] = []
    for item in items:
        views.append(to_adaptive_experiment_ledger_view(item))
    return views


def sum_adaptive_experiment_ledger_view(view: AdaptiveExperimentLedgerView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_margin = float(view.margin)
    parsed_priority = int(view.priority_text)
    return float(parsed_grace_days) + parsed_margin + float(parsed_priority)


@dataclass
class AdaptiveExperimentLedgerCoordinator:
    """Moves adaptive experiment ledgers through their life cycle and keeps a journal of what it did."""

    store: AdaptiveExperimentLedgerStore
    validator: AdaptiveExperimentLedgerValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveExperimentLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive experiment ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveExperimentLedgerStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive experiment ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveExperimentLedgerStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive experiment ledger {code} not found")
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


def new_adaptive_experiment_ledger_coordinator(
    store: AdaptiveExperimentLedgerStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveExperimentLedgerCoordinator:
    return AdaptiveExperimentLedgerCoordinator(
        store=store,
        validator=default_adaptive_experiment_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_experiment_ledger_engine(flags),
    )


def adaptive_experiment_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74217.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74217.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_experiment_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def merge_adaptive_experiment_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_adaptive_experiment_ledger_code(code: str) -> str:
    """Puts a adaptive experiment ledger code in its canonical AEL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AEL-"):
        return clean
    return f"AEL-{clean.replace(' ', '-')}"


def summarize_tiered_analysis_metrics_for_ledger(items: list[TieredAnalysisMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_adaptive_experiment_ledgers_from_metric(
    items: list[TieredAnalysisMetric],
) -> list[AdaptiveExperimentLedger]:
    out: list[AdaptiveExperimentLedger] = []
    for item in items:
        derived = new_adaptive_experiment_ledger(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_adaptive_experiment_ledger(item: AdaptiveExperimentLedger) -> str:
    return classify_tiered_analysis_metric(item.adjusted_volume())


def summarize_rolling_exposure_allocations_for_ledger(items: list[RollingExposureAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_adaptive_experiment_ledgers_from_allocation(
    items: list[RollingExposureAllocation],
) -> list[AdaptiveExperimentLedger]:
    out: list[AdaptiveExperimentLedger] = []
    for item in items:
        derived = new_adaptive_experiment_ledger(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def project_adaptive_experiment_ledger(item: AdaptiveExperimentLedger) -> str:
    return exposure_quota_bucket(item.adjusted_volume())
