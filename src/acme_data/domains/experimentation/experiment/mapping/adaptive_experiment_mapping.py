"""Adaptive experiment mappings: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveExperimentMappingStatus(StrEnum):
    """Where a adaptive experiment mapping is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveExperimentMapping:
    """A adaptive experiment mapping as the experiment team keeps it."""

    code: str
    name: str
    limit: int
    window_days: int
    rate: float
    ends_at: int
    floor_value: float
    archived: bool
    job_id: str
    status: AdaptiveExperimentMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExperimentMappingStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExperimentMappingStatus) -> bool:
        match self.status:
            case AdaptiveExperimentMappingStatus.OPEN:
                match next_:
                    case AdaptiveExperimentMappingStatus.RESOLVED | AdaptiveExperimentMappingStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveExperimentMappingStatus.IN_REVIEW:
                return next_ == AdaptiveExperimentMappingStatus.REOPENED or next_ == AdaptiveExperimentMappingStatus.ARCHIVED
            case AdaptiveExperimentMappingStatus.RESOLVED:
                match next_:
                    case AdaptiveExperimentMappingStatus.REOPENED | AdaptiveExperimentMappingStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveExperimentMappingStatus.REOPENED:
                return next_ == AdaptiveExperimentMappingStatus.ARCHIVED
        return False

    def move_to(self, next_: AdaptiveExperimentMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive experiment mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'adaptive experiment mapping'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.rate * float(self.limit), 2)

    def copy(self) -> AdaptiveExperimentMapping:
        return AdaptiveExperimentMapping(
            code=self.code,
            name=self.name,
            limit=self.limit,
            window_days=self.window_days,
            rate=self.rate,
            ends_at=self.ends_at,
            floor_value=self.floor_value,
            archived=self.archived,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_experiment_mapping(code: str, name: str) -> AdaptiveExperimentMapping:
    """Starts a adaptive experiment mapping in status open."""
    return AdaptiveExperimentMapping(
        code=code,
        name=name,
        limit=0,
        window_days=0,
        rate=0.0,
        ends_at=0,
        floor_value=0.0,
        archived=False,
        job_id="",
        status=AdaptiveExperimentMappingStatus.OPEN,
    )


class AdaptiveExperimentMappingRule(Protocol):
    """A rule a adaptive experiment mapping must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExperimentMapping) -> list[str]: ...


@dataclass
class AdaptiveExperimentMappingRequiredJobIdRule:
    message: str

    def check(self, item: AdaptiveExperimentMapping) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExperimentMappingArchivedGuardRule:
    limit: int

    def check(self, item: AdaptiveExperimentMapping) -> list[str]:
        if item.archived and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while archived"]
        return []


@dataclass
class AdaptiveExperimentMappingLimitRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveExperimentMapping) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveExperimentMappingValidator:
    """Runs every rule of a adaptive experiment mapping."""

    rules: list[AdaptiveExperimentMappingRule]

    def validate(self, item: AdaptiveExperimentMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveExperimentMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExperimentMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_experiment_mapping_validator() -> AdaptiveExperimentMappingValidator:
    return AdaptiveExperimentMappingValidator(
        rules=[AdaptiveExperimentMappingRequiredJobIdRule(message="adaptive experiment mapping needs this field"), AdaptiveExperimentMappingArchivedGuardRule(limit=16), AdaptiveExperimentMappingLimitRangeRule(min=16, max=32)],
    )


class AdaptiveExperimentMappingStore(Protocol):
    """Keeps adaptive experiment mappings by code."""

    def find(self, code: str) -> AdaptiveExperimentMapping | None: ...

    def save(self, item: AdaptiveExperimentMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveExperimentMapping]: ...


@dataclass
class MemoryAdaptiveExperimentMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveExperimentMapping]
    order: list[str]

    def find(self, code: str) -> AdaptiveExperimentMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveExperimentMapping) -> None:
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

    def list(self) -> list[AdaptiveExperimentMapping]:
        out: list[AdaptiveExperimentMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_experiment_mapping_store() -> AdaptiveExperimentMappingStore:
    return MemoryAdaptiveExperimentMappingStore(items={}, order=[])


@dataclass
class CachedAdaptiveExperimentMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveExperimentMappingStore
    entries: dict[str, AdaptiveExperimentMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveExperimentMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveExperimentMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveExperimentMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveExperimentMapping]:
        return self.inner.list()


def new_cached_adaptive_experiment_mapping_store(
    inner: MemoryAdaptiveExperimentMappingStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveExperimentMappingStore:
    return CachedAdaptiveExperimentMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveExperimentMappingQuery:
    """Selects adaptive experiment mappings. Empty fields match all."""

    name: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveExperimentMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveExperimentMapping]) -> list[AdaptiveExperimentMapping]:
        matched: list[AdaptiveExperimentMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_experiment_mappings(
    store: AdaptiveExperimentMappingStore,
    query: AdaptiveExperimentMappingQuery,
) -> list[AdaptiveExperimentMapping]:
    return query.apply(store.list())


class AdaptiveExperimentMappingAdjuster(Protocol):
    """One step of the adaptive experiment mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveExperimentMapping, value: float) -> float: ...


@dataclass
class MinimumAdaptiveExperimentMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveExperimentMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapAdaptiveExperimentMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveExperimentMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAdaptiveExperimentMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveExperimentMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptiveExperimentMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveExperimentMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameAdaptiveExperimentMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AdaptiveExperimentMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveExperimentMappingRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: AdaptiveExperimentMapping, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class AdaptiveExperimentMappingEngine:
    """Runs the adaptive experiment mapping steps in order and keeps a trace of each."""

    steps: list[AdaptiveExperimentMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveExperimentMapping) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[AdaptiveExperimentMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_experiment_mapping_engine(flags: Registry) -> AdaptiveExperimentMappingEngine:
    return AdaptiveExperimentMappingEngine(
        steps=[MinimumAdaptiveExperimentMappingAdjuster(minimum=19.4), CapAdaptiveExperimentMappingAdjuster(cap=10100.0), FlaggedAdaptiveExperimentMappingAdjuster(flags=flags, flag="adaptive-experiment-mapping-default", percent=-7.3), TieredAdaptiveExperimentMappingAdjuster(bounds=[1699.0, 1994.0, 3147.0, 3526.0], rates=[1.08, 1.02, 0.93, 0.94]), NameAdaptiveExperimentMappingAdjuster(factors={"west": 1.19, "north": 0.79}), AdaptiveExperimentMappingRateOffsetAdjuster(weight=0.77)],
        trace=[],
        floor=2.6,
        ceiling=56832.4,
    )


@dataclass
class AdaptiveExperimentMappingView:
    """How screens and exports show a adaptive experiment mapping."""

    code_text: str
    name: str
    limit: str
    window_days: str
    rate: str
    ends_at: str
    floor_value: str
    archived: str
    job_id_text: str
    status_label: str


def to_adaptive_experiment_mapping_view(item: AdaptiveExperimentMapping) -> AdaptiveExperimentMappingView:
    return AdaptiveExperimentMappingView(
        code_text=item.code,
        name=truncate(item.name, 64),
        limit=str(item.limit),
        window_days=str(item.window_days),
        rate=format(item.rate, ".2f"),
        ends_at=str(item.ends_at),
        floor_value=format(item.floor_value, ".2f"),
        archived=f"{item.archived}",
        job_id_text=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_experiment_mapping_views(
    items: list[AdaptiveExperimentMapping],
) -> list[AdaptiveExperimentMappingView]:
    views: list[AdaptiveExperimentMappingView] = []
    for item in items:
        views.append(to_adaptive_experiment_mapping_view(item))
    return views


def sum_adaptive_experiment_mapping_view(view: AdaptiveExperimentMappingView) -> float:
    parsed_limit = int(view.limit)
    parsed_window_days = int(view.window_days)
    parsed_rate = float(view.rate)
    return float(parsed_limit) + float(parsed_window_days) + parsed_rate


@dataclass
class AdaptiveExperimentMappingReport:
    """Totals of adaptive experiment mappings by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_adaptive_experiment_mapping_report(
    title: str,
    items: list[AdaptiveExperimentMapping],
    clock: Clock,
) -> AdaptiveExperimentMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveExperimentMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveExperimentMappingWorkflow:
    """Moves adaptive experiment mappings through their life cycle and keeps a journal of what it did."""

    store: AdaptiveExperimentMappingStore
    validator: AdaptiveExperimentMappingValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveExperimentMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive experiment mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveExperimentMappingStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive experiment mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveExperimentMappingStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive experiment mapping {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_experiment_mapping_workflow(
    store: AdaptiveExperimentMappingStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveExperimentMappingWorkflow:
    return AdaptiveExperimentMappingWorkflow(
        store=store,
        validator=default_adaptive_experiment_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_experiment_mapping_engine(flags),
    )


def probe_adaptive_experiment_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-experiment-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_experiment_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_experiment_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62827.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62827.0:
            break
        spent += amount
        accepted += 1
    return accepted
