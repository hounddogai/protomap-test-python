"""Adaptive rollback thresholds: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveRollbackThresholdStatus(StrEnum):
    """Where a adaptive rollback threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveRollbackThreshold:
    """A adaptive rollback threshold. Its code is unique within a tenant."""

    code: str
    name: str
    attempts: int
    rate: float
    revision: int
    retries: int
    duration_minutes: int
    status: AdaptiveRollbackThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveRollbackThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveRollbackThresholdStatus) -> bool:
        match self.status:
            case AdaptiveRollbackThresholdStatus.IDLE:
                return next_ == AdaptiveRollbackThresholdStatus.STOPPED
            case AdaptiveRollbackThresholdStatus.WARMING:
                return next_ == AdaptiveRollbackThresholdStatus.STOPPED
            case AdaptiveRollbackThresholdStatus.READY:
                match next_:
                    case AdaptiveRollbackThresholdStatus.DRAINING:
                        return True
                return False
            case AdaptiveRollbackThresholdStatus.DRAINING:
                match next_:
                    case AdaptiveRollbackThresholdStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveRollbackThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive rollback threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'adaptive rollback threshold'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.revision) - self.rate, 2)

    def copy(self) -> AdaptiveRollbackThreshold:
        return AdaptiveRollbackThreshold(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            rate=self.rate,
            revision=self.revision,
            retries=self.retries,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_rollback_threshold(code: str, name: str) -> AdaptiveRollbackThreshold:
    """Starts a adaptive rollback threshold in status idle."""
    return AdaptiveRollbackThreshold(
        code=code,
        name=name,
        attempts=0,
        rate=0.0,
        revision=0,
        retries=0,
        duration_minutes=0,
        status=AdaptiveRollbackThresholdStatus.IDLE,
    )


class AdaptiveRollbackThresholdRule(Protocol):
    """A rule a adaptive rollback threshold must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveRollbackThreshold) -> list[str]: ...


@dataclass
class AdaptiveRollbackThresholdRevisionRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveRollbackThreshold) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveRollbackThresholdRequiredNameRule:
    message: str

    def check(self, item: AdaptiveRollbackThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveRollbackThresholdCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveRollbackThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveRollbackThresholdValidator:
    """Runs every rule of a adaptive rollback threshold."""

    rules: list[AdaptiveRollbackThresholdRule]

    def validate(self, item: AdaptiveRollbackThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveRollbackThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveRollbackThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_rollback_threshold_validator() -> AdaptiveRollbackThresholdValidator:
    return AdaptiveRollbackThresholdValidator(
        rules=[AdaptiveRollbackThresholdRevisionRangeRule(min=255, max=1000), AdaptiveRollbackThresholdRequiredNameRule(message="adaptive rollback threshold needs this field"), AdaptiveRollbackThresholdCodePrefixRule(prefix="X")],
    )


class AdaptiveRollbackThresholdStore(Protocol):
    """Keeps adaptive rollback thresholds by code."""

    def find(self, code: str) -> AdaptiveRollbackThreshold | None: ...

    def save(self, item: AdaptiveRollbackThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveRollbackThreshold]: ...


@dataclass
class MemoryAdaptiveRollbackThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveRollbackThreshold]
    order: list[str]

    def find(self, code: str) -> AdaptiveRollbackThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveRollbackThreshold) -> None:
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

    def list(self) -> list[AdaptiveRollbackThreshold]:
        out: list[AdaptiveRollbackThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_rollback_threshold_store() -> AdaptiveRollbackThresholdStore:
    return MemoryAdaptiveRollbackThresholdStore(items={}, order=[])


@dataclass
class CachedAdaptiveRollbackThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveRollbackThresholdStore
    entries: dict[str, AdaptiveRollbackThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveRollbackThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveRollbackThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveRollbackThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveRollbackThreshold]:
        return self.inner.list()


def new_cached_adaptive_rollback_threshold_store(
    inner: MemoryAdaptiveRollbackThresholdStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveRollbackThresholdStore:
    return CachedAdaptiveRollbackThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveRollbackThresholdQuery:
    """Selects adaptive rollback thresholds. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveRollbackThreshold) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveRollbackThreshold]) -> list[AdaptiveRollbackThreshold]:
        matched: list[AdaptiveRollbackThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_rollback_thresholds(
    store: AdaptiveRollbackThresholdStore,
    query: AdaptiveRollbackThresholdQuery,
) -> list[AdaptiveRollbackThreshold]:
    return query.apply(store.list())


class AdaptiveRollbackThresholdFactor(Protocol):
    """One step of the adaptive rollback threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveRollbackThreshold, value: float) -> float: ...


@dataclass
class AdaptiveRollbackThresholdDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: AdaptiveRollbackThreshold, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class MinimumAdaptiveRollbackThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveRollbackThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAdaptiveRollbackThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveRollbackThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameAdaptiveRollbackThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AdaptiveRollbackThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAdaptiveRollbackThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveRollbackThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveRollbackThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveRollbackThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveRollbackThresholdEngine:
    """Runs the adaptive rollback threshold steps in order and keeps a trace of each."""

    steps: list[AdaptiveRollbackThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveRollbackThreshold) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[AdaptiveRollbackThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_rollback_threshold_engine(flags: Registry) -> AdaptiveRollbackThresholdEngine:
    return AdaptiveRollbackThresholdEngine(
        steps=[AdaptiveRollbackThresholdDurationMinutesOffsetAdjuster(weight=0.14), MinimumAdaptiveRollbackThresholdAdjuster(minimum=14.6), TieredAdaptiveRollbackThresholdAdjuster(bounds=[561.0, 6505.0, 7386.0, 8086.0], rates=[1.19, 0.92, 0.8, 0.85]), NameAdaptiveRollbackThresholdAdjuster(factors={"east": 1.07, "north": 0.71}), FlaggedAdaptiveRollbackThresholdAdjuster(flags=flags, flag="adaptive-rollback-threshold-fallback", percent=8.7), CapAdaptiveRollbackThresholdAdjuster(cap=35713.0)],
        trace=[],
        floor=3.1,
        ceiling=55250.1,
    )


@dataclass
class AdaptiveRollbackThresholdView:
    """How screens and exports show a adaptive rollback threshold."""

    code: str
    name: str
    attempts_text: str
    rate: str
    revision: str
    retries_text: str
    duration_minutes: str
    status_label: str


def to_adaptive_rollback_threshold_view(item: AdaptiveRollbackThreshold) -> AdaptiveRollbackThresholdView:
    return AdaptiveRollbackThresholdView(
        code=item.code,
        name=item.name,
        attempts_text=str(item.attempts),
        rate=format(item.rate, ".2f"),
        revision=str(item.revision),
        retries_text=str(item.retries),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_rollback_threshold_views(
    items: list[AdaptiveRollbackThreshold],
) -> list[AdaptiveRollbackThresholdView]:
    views: list[AdaptiveRollbackThresholdView] = []
    for item in items:
        views.append(to_adaptive_rollback_threshold_view(item))
    return views


def sum_adaptive_rollback_threshold_view(view: AdaptiveRollbackThresholdView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_rate = float(view.rate)
    parsed_revision = int(view.revision)
    return float(parsed_attempts) + parsed_rate + float(parsed_revision)


@dataclass
class AdaptiveRollbackThresholdReport:
    """Totals of adaptive rollback thresholds by name."""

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


def build_adaptive_rollback_threshold_report(
    title: str,
    items: list[AdaptiveRollbackThreshold],
    clock: Clock,
) -> AdaptiveRollbackThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveRollbackThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_adaptive_rollback_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_rollback_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43654.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43654.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_rollback_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_adaptive_rollback_threshold_code(code: str) -> str:
    """Puts a adaptive rollback threshold code in its canonical ART- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ART-"):
        return clean
    return f"ART-{clean.replace(' ', '-')}"
