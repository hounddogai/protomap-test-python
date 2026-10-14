"""Strict access request manifests: the record, its validation rules, stores, calculation, reports, workflow, and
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
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictAccessRequestManifestStatus(StrEnum):
    """Where a strict access request manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictAccessRequestManifest:
    """A strict access request manifest as the access request team keeps it."""

    code: str
    title: str
    budget: float
    feature_name: str
    ends_at: int
    model_id: str
    discount: float
    summary: str
    weight: float
    duration_minutes: int
    version: int
    status: StrictAccessRequestManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictAccessRequestManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictAccessRequestManifestStatus) -> bool:
        match self.status:
            case StrictAccessRequestManifestStatus.NEW:
                match next_:
                    case StrictAccessRequestManifestStatus.RUNNING | StrictAccessRequestManifestStatus.DONE:
                        return True
                return False
            case StrictAccessRequestManifestStatus.QUEUED:
                match next_:
                    case StrictAccessRequestManifestStatus.RUNNING | StrictAccessRequestManifestStatus.DONE:
                        return True
                return False
            case StrictAccessRequestManifestStatus.RUNNING:
                return next_ == StrictAccessRequestManifestStatus.DONE or next_ == StrictAccessRequestManifestStatus.FAILED
            case StrictAccessRequestManifestStatus.DONE:
                return next_ == StrictAccessRequestManifestStatus.FAILED
        return False

    def move_to(self, next_: StrictAccessRequestManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict access request manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_total(self) -> float:
        return round(self.discount * self.budget, 2)

    def copy(self) -> StrictAccessRequestManifest:
        return StrictAccessRequestManifest(
            code=self.code,
            title=self.title,
            budget=self.budget,
            feature_name=self.feature_name,
            ends_at=self.ends_at,
            model_id=self.model_id,
            discount=self.discount,
            summary=self.summary,
            weight=self.weight,
            duration_minutes=self.duration_minutes,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_access_request_manifest(code: str, title: str) -> StrictAccessRequestManifest:
    """Starts a strict access request manifest in status new."""
    return StrictAccessRequestManifest(
        code=code,
        title=title,
        budget=0.0,
        feature_name="",
        ends_at=0,
        model_id="",
        discount=0.0,
        summary="",
        weight=0.0,
        duration_minutes=0,
        version=0,
        status=StrictAccessRequestManifestStatus.NEW,
    )


class StrictAccessRequestManifestRule(Protocol):
    """A rule a strict access request manifest must pass. Check returns its problems, or none."""

    def check(self, item: StrictAccessRequestManifest) -> list[str]: ...


@dataclass
class StrictAccessRequestManifestRequiredModelIdRule:
    message: str

    def check(self, item: StrictAccessRequestManifest) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictAccessRequestManifestDiscountRangeRule:
    min: float
    max: float

    def check(self, item: StrictAccessRequestManifest) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictAccessRequestManifestWeightRangeRule:
    min: float
    max: float

    def check(self, item: StrictAccessRequestManifest) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictAccessRequestManifestEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictAccessRequestManifest) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class StrictAccessRequestManifestFeatureNameLengthRule:
    max_length: int

    def check(self, item: StrictAccessRequestManifest) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictAccessRequestManifestValidator:
    """Runs every rule of a strict access request manifest."""

    rules: list[StrictAccessRequestManifestRule]

    def validate(self, item: StrictAccessRequestManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictAccessRequestManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictAccessRequestManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_access_request_manifest_validator() -> StrictAccessRequestManifestValidator:
    return StrictAccessRequestManifestValidator(
        rules=[StrictAccessRequestManifestRequiredModelIdRule(message="strict access request manifest needs this field"), StrictAccessRequestManifestDiscountRangeRule(min=4.2, max=1960.9), StrictAccessRequestManifestWeightRangeRule(min=5.4, max=3906.6), StrictAccessRequestManifestEndsAtRangeRule(min=16, max=80), StrictAccessRequestManifestFeatureNameLengthRule(max_length=32)],
    )


class StrictAccessRequestManifestStore(Protocol):
    """Keeps strict access request manifests by code."""

    def find(self, code: str) -> StrictAccessRequestManifest | None: ...

    def save(self, item: StrictAccessRequestManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictAccessRequestManifest]: ...


@dataclass
class MemoryStrictAccessRequestManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictAccessRequestManifest]
    order: list[str]

    def find(self, code: str) -> StrictAccessRequestManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictAccessRequestManifest) -> None:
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

    def list(self) -> list[StrictAccessRequestManifest]:
        out: list[StrictAccessRequestManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_access_request_manifest_store() -> StrictAccessRequestManifestStore:
    return MemoryStrictAccessRequestManifestStore(items={}, order=[])


@dataclass
class CachedStrictAccessRequestManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictAccessRequestManifestStore
    entries: dict[str, StrictAccessRequestManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictAccessRequestManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictAccessRequestManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictAccessRequestManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictAccessRequestManifest]:
        return self.inner.list()


def new_cached_strict_access_request_manifest_store(
    inner: MemoryStrictAccessRequestManifestStore,
    ttl: int,
    clock: Clock,
) -> StrictAccessRequestManifestStore:
    return CachedStrictAccessRequestManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictAccessRequestManifestQuery:
    """Selects strict access request manifests. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictAccessRequestManifest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictAccessRequestManifest]) -> list[StrictAccessRequestManifest]:
        matched: list[StrictAccessRequestManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_access_request_manifests(
    store: StrictAccessRequestManifestStore,
    query: StrictAccessRequestManifestQuery,
) -> list[StrictAccessRequestManifest]:
    return query.apply(store.list())


class StrictAccessRequestManifestStep(Protocol):
    """One step of the strict access request manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictAccessRequestManifest, value: float) -> float: ...


@dataclass
class CapStrictAccessRequestManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictAccessRequestManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedStrictAccessRequestManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictAccessRequestManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStrictAccessRequestManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictAccessRequestManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredStrictAccessRequestManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictAccessRequestManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictAccessRequestManifestDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: StrictAccessRequestManifest, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class StrictAccessRequestManifestEngine:
    """Runs the strict access request manifest steps in order and keeps a trace of each."""

    steps: list[StrictAccessRequestManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictAccessRequestManifest) -> float:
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

    def evaluate_all(self, items: list[StrictAccessRequestManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_access_request_manifest_engine(flags: Registry) -> StrictAccessRequestManifestEngine:
    return StrictAccessRequestManifestEngine(
        steps=[CapStrictAccessRequestManifestAdjuster(cap=43721.0), FlaggedStrictAccessRequestManifestAdjuster(flags=flags, flag="strict-access-request-manifest-rolling", percent=5.6), MinimumStrictAccessRequestManifestAdjuster(minimum=10.8), TieredStrictAccessRequestManifestAdjuster(bounds=[1040.0, 3421.0], rates=[1.13, 0.8]), StrictAccessRequestManifestDurationMinutesOffsetAdjuster(weight=1.39)],
        trace=[],
        floor=4.6,
        ceiling=79368.4,
    )


@dataclass
class StrictAccessRequestManifestReport:
    """Totals of strict access request manifests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_strict_access_request_manifest_report(
    title: str,
    items: list[StrictAccessRequestManifest],
    clock: Clock,
) -> StrictAccessRequestManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return StrictAccessRequestManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictAccessRequestManifestCoordinator:
    """Moves strict access request manifests through their life cycle and keeps a journal of what it did."""

    store: StrictAccessRequestManifestStore
    validator: StrictAccessRequestManifestValidator
    clock: Clock
    journal: list[str]
    engine: StrictAccessRequestManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict access request manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictAccessRequestManifestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict access request manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictAccessRequestManifestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict access request manifest {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_strict_access_request_manifest_coordinator(
    store: StrictAccessRequestManifestStore,
    clock: Clock,
    flags: Registry,
) -> StrictAccessRequestManifestCoordinator:
    return StrictAccessRequestManifestCoordinator(
        store=store,
        validator=default_strict_access_request_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_access_request_manifest_engine(flags),
    )


def strict_access_request_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69463.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69463.0:
            break
        spent += amount
        accepted += 1
    return accepted


def strict_access_request_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def strict_access_request_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
