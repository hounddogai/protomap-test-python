"""Adaptive check run overrides: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveCheckRunOverrideStatus(StrEnum):
    """Where a adaptive check run override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveCheckRunOverride:
    """The record of a adaptive check run override and its current status."""

    code: str
    name: str
    category: str
    approved: bool
    region: str
    contact_email: str
    model_id: str
    label: str
    expires_at: int
    status: AdaptiveCheckRunOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveCheckRunOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveCheckRunOverrideStatus) -> bool:
        match self.status:
            case AdaptiveCheckRunOverrideStatus.PLANNED:
                match next_:
                    case AdaptiveCheckRunOverrideStatus.CANCELLED:
                        return True
                return False
            case AdaptiveCheckRunOverrideStatus.SCHEDULED:
                return next_ == AdaptiveCheckRunOverrideStatus.CANCELLED
            case AdaptiveCheckRunOverrideStatus.IN_PROGRESS:
                return next_ == AdaptiveCheckRunOverrideStatus.COMPLETED
            case AdaptiveCheckRunOverrideStatus.COMPLETED:
                match next_:
                    case AdaptiveCheckRunOverrideStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveCheckRunOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive check run override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> AdaptiveCheckRunOverride:
        return AdaptiveCheckRunOverride(
            code=self.code,
            name=self.name,
            category=self.category,
            approved=self.approved,
            region=self.region,
            contact_email=self.contact_email,
            model_id=self.model_id,
            label=self.label,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_adaptive_check_run_override(code: str, name: str) -> AdaptiveCheckRunOverride:
    """Starts a adaptive check run override in status planned."""
    return AdaptiveCheckRunOverride(
        code=code,
        name=name,
        category="",
        approved=False,
        region="",
        contact_email="",
        model_id="",
        label="",
        expires_at=0,
        status=AdaptiveCheckRunOverrideStatus.PLANNED,
    )


class AdaptiveCheckRunOverrideRule(Protocol):
    """A rule a adaptive check run override must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveCheckRunOverride) -> list[str]: ...


@dataclass
class AdaptiveCheckRunOverrideExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveCheckRunOverride) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveCheckRunOverrideRequiredCategoryRule:
    message: str

    def check(self, item: AdaptiveCheckRunOverride) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCheckRunOverrideRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveCheckRunOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCheckRunOverrideRequiredRegionRule:
    message: str

    def check(self, item: AdaptiveCheckRunOverride) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCheckRunOverrideRegionLengthRule:
    max_length: int

    def check(self, item: AdaptiveCheckRunOverride) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveCheckRunOverrideAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveCheckRunOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class AdaptiveCheckRunOverrideValidator:
    """Runs every rule of a adaptive check run override."""

    rules: list[AdaptiveCheckRunOverrideRule]

    def validate(self, item: AdaptiveCheckRunOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveCheckRunOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveCheckRunOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_check_run_override_validator() -> AdaptiveCheckRunOverrideValidator:
    return AdaptiveCheckRunOverrideValidator(
        rules=[AdaptiveCheckRunOverrideExpiresAtRangeRule(min=1000, max=1000), AdaptiveCheckRunOverrideRequiredCategoryRule(message="adaptive check run override needs a value"), AdaptiveCheckRunOverrideRequiredCodeRule(message="adaptive check run override needs a value"), AdaptiveCheckRunOverrideRequiredRegionRule(message="adaptive check run override needs an entry"), AdaptiveCheckRunOverrideRegionLengthRule(max_length=16), AdaptiveCheckRunOverrideAllowedCodeRule(allowed=["pending"])],
    )


class AdaptiveCheckRunOverrideStore(Protocol):
    """Keeps adaptive check run overrides by code."""

    def find(self, code: str) -> AdaptiveCheckRunOverride | None: ...

    def save(self, item: AdaptiveCheckRunOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveCheckRunOverride]: ...


@dataclass
class MemoryAdaptiveCheckRunOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveCheckRunOverride]
    order: list[str]

    def find(self, code: str) -> AdaptiveCheckRunOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveCheckRunOverride) -> None:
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

    def list(self) -> list[AdaptiveCheckRunOverride]:
        out: list[AdaptiveCheckRunOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_check_run_override_store() -> AdaptiveCheckRunOverrideStore:
    return MemoryAdaptiveCheckRunOverrideStore(items={}, order=[])


@dataclass
class CachedAdaptiveCheckRunOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveCheckRunOverrideStore
    entries: dict[str, AdaptiveCheckRunOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveCheckRunOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveCheckRunOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveCheckRunOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveCheckRunOverride]:
        return self.inner.list()


def new_cached_adaptive_check_run_override_store(
    inner: MemoryAdaptiveCheckRunOverrideStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveCheckRunOverrideStore:
    return CachedAdaptiveCheckRunOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveCheckRunOverrideQuery:
    """Selects adaptive check run overrides. Empty fields match all."""

    category: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveCheckRunOverride) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveCheckRunOverride]) -> list[AdaptiveCheckRunOverride]:
        matched: list[AdaptiveCheckRunOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_check_run_overrides(
    store: AdaptiveCheckRunOverrideStore,
    query: AdaptiveCheckRunOverrideQuery,
) -> list[AdaptiveCheckRunOverride]:
    return query.apply(store.list())


class AdaptiveCheckRunOverrideAdjuster(Protocol):
    """One step of the adaptive check run override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveCheckRunOverride, value: float) -> float: ...


@dataclass
class PercentAdaptiveCheckRunOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveCheckRunOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveCheckRunOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveCheckRunOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAdaptiveCheckRunOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveCheckRunOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveCheckRunOverrideEngine:
    """Runs the adaptive check run override steps in order and keeps a trace of each."""

    steps: list[AdaptiveCheckRunOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveCheckRunOverride) -> float:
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

    def evaluate_all(self, items: list[AdaptiveCheckRunOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_check_run_override_engine() -> AdaptiveCheckRunOverrideEngine:
    return AdaptiveCheckRunOverrideEngine(
        steps=[PercentAdaptiveCheckRunOverrideAdjuster(percent=-10.6), CapAdaptiveCheckRunOverrideAdjuster(cap=4404.0), TieredAdaptiveCheckRunOverrideAdjuster(bounds=[938.0, 7377.0], rates=[0.81, 0.98])],
        trace=[],
        floor=4.5,
        ceiling=97760.7,
    )


@dataclass
class AdaptiveCheckRunOverrideReport:
    """Totals of adaptive check run overrides by category."""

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


def build_adaptive_check_run_override_report(
    title: str,
    items: list[AdaptiveCheckRunOverride],
    clock: Clock,
) -> AdaptiveCheckRunOverrideReport:
    groups: dict[str, list[AdaptiveCheckRunOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveCheckRunOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return AdaptiveCheckRunOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveCheckRunOverrideCoordinator:
    """Moves adaptive check run overrides through their life cycle and keeps a journal of what it did."""

    store: AdaptiveCheckRunOverrideStore
    validator: AdaptiveCheckRunOverrideValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveCheckRunOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive check run override {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveCheckRunOverrideStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive check run override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveCheckRunOverrideStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive check run override {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_check_run_override_coordinator(
    store: AdaptiveCheckRunOverrideStore,
    clock: Clock,
) -> AdaptiveCheckRunOverrideCoordinator:
    return AdaptiveCheckRunOverrideCoordinator(
        store=store,
        validator=default_adaptive_check_run_override_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_check_run_override_engine(),
    )


def adaptive_check_run_override_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_adaptive_check_run_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-check-run-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
