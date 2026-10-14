"""Domain thresholds: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class DomainThresholdStatus(StrEnum):
    """Where a domain threshold is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DomainThreshold:
    """One domain threshold, with what the planners need to act on it."""

    code: str
    name: str
    accuracy: float
    priority: int
    window_days: int
    segment: str
    visible: bool
    updated_at: int
    status: DomainThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainThresholdStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DomainThresholdStatus) -> bool:
        match self.status:
            case DomainThresholdStatus.CREATED:
                return next_ == DomainThresholdStatus.RETIRED
            case DomainThresholdStatus.VALIDATED:
                match next_:
                    case DomainThresholdStatus.PUBLISHED:
                        return True
                return False
            case DomainThresholdStatus.PUBLISHED:
                return next_ == DomainThresholdStatus.RETIRED
        return False

    def move_to(self, next_: DomainThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_load(self) -> float:
        return round(float(self.updated_at) + float(self.window_days), 2)

    def copy(self) -> DomainThreshold:
        return DomainThreshold(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            priority=self.priority,
            window_days=self.window_days,
            segment=self.segment,
            visible=self.visible,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_domain_threshold(code: str, name: str) -> DomainThreshold:
    """Starts a domain threshold in status created."""
    return DomainThreshold(
        code=code,
        name=name,
        accuracy=0.0,
        priority=0,
        window_days=0,
        segment="",
        visible=False,
        updated_at=0,
        status=DomainThresholdStatus.CREATED,
    )


class DomainThresholdRule(Protocol):
    """A rule a domain threshold must pass. Check returns its problems, or none."""

    def check(self, item: DomainThreshold) -> list[str]: ...


@dataclass
class DomainThresholdCodeLengthRule:
    max_length: int

    def check(self, item: DomainThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainThresholdAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: DomainThreshold) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainThresholdRequiredCodeRule:
    message: str

    def check(self, item: DomainThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainThresholdWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: DomainThreshold) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class DomainThresholdValidator:
    """Runs every rule of a domain threshold."""

    rules: list[DomainThresholdRule]

    def validate(self, item: DomainThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_threshold_validator() -> DomainThresholdValidator:
    return DomainThresholdValidator(
        rules=[DomainThresholdCodeLengthRule(max_length=86400), DomainThresholdAccuracyRangeRule(min=8.3, max=916.8), DomainThresholdRequiredCodeRule(message="domain threshold needs this field"), DomainThresholdWindowDaysRangeRule(min=16, max=32)],
    )


class DomainThresholdStore(Protocol):
    """Keeps domain thresholds by code."""

    def find(self, code: str) -> DomainThreshold | None: ...

    def save(self, item: DomainThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainThreshold]: ...


@dataclass
class MemoryDomainThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainThreshold]
    order: list[str]

    def find(self, code: str) -> DomainThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainThreshold) -> None:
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

    def list(self) -> list[DomainThreshold]:
        out: list[DomainThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_threshold_store() -> DomainThresholdStore:
    return MemoryDomainThresholdStore(items={}, order=[])


@dataclass
class CachedDomainThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainThresholdStore
    entries: dict[str, DomainThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainThreshold]:
        return self.inner.list()


def new_cached_domain_threshold_store(
    inner: MemoryDomainThresholdStore,
    ttl: int,
    clock: Clock,
) -> DomainThresholdStore:
    return CachedDomainThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainThresholdQuery:
    """Selects domain thresholds. Empty fields match all."""

    segment: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: DomainThreshold) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainThreshold]) -> list[DomainThreshold]:
        matched: list[DomainThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_thresholds(store: DomainThresholdStore, query: DomainThresholdQuery) -> list[DomainThreshold]:
    return query.apply(store.list())


class DomainThresholdAdjuster(Protocol):
    """One step of the domain threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainThreshold, value: float) -> float: ...


@dataclass
class SegmentDomainThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: DomainThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumDomainThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDomainThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DomainThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDomainThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DomainThresholdEngine:
    """Runs the domain threshold steps in order and keeps a trace of each."""

    steps: list[DomainThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DomainThreshold) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[DomainThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_domain_threshold_engine(flags: Registry) -> DomainThresholdEngine:
    return DomainThresholdEngine(
        steps=[SegmentDomainThresholdAdjuster(factors={"south": 0.75, "central": 0.73}), MinimumDomainThresholdAdjuster(minimum=17.7), FlaggedDomainThresholdAdjuster(flags=flags, flag="domain-threshold-scheduled", percent=8.8), TieredDomainThresholdAdjuster(bounds=[509.0, 1911.0, 4850.0, 6631.0], rates=[0.86, 0.89, 1.02, 0.92])],
        trace=[],
        floor=0.9,
        ceiling=62796.6,
    )


@dataclass
class DomainThresholdView:
    """How screens and exports show a domain threshold."""

    code_text: str
    name: str
    accuracy: str
    priority: str
    window_days: str
    segment_text: str
    visible: str
    updated_at: str
    status_label: str


def to_domain_threshold_view(item: DomainThreshold) -> DomainThresholdView:
    return DomainThresholdView(
        code_text=item.code,
        name=item.name,
        accuracy=format(item.accuracy, ".2f"),
        priority=str(item.priority),
        window_days=str(item.window_days),
        segment_text=truncate(item.segment, 80),
        visible=f"{item.visible}",
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_domain_threshold_views(items: list[DomainThreshold]) -> list[DomainThresholdView]:
    views: list[DomainThresholdView] = []
    for item in items:
        views.append(to_domain_threshold_view(item))
    return views


def sum_domain_threshold_view(view: DomainThresholdView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_priority = int(view.priority)
    parsed_window_days = int(view.window_days)
    return parsed_accuracy + float(parsed_priority) + float(parsed_window_days)


@dataclass
class DomainThresholdManager:
    """Moves domain thresholds through their life cycle and keeps a journal of what it did."""

    store: DomainThresholdStore
    validator: DomainThresholdValidator
    clock: Clock
    journal: list[str]
    engine: DomainThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainThresholdStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainThresholdStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain threshold {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_domain_threshold_manager(
    store: DomainThresholdStore,
    clock: Clock,
    flags: Registry,
) -> DomainThresholdManager:
    return DomainThresholdManager(
        store=store,
        validator=default_domain_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_domain_threshold_engine(flags),
    )


def domain_threshold_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_domain_threshold_code(code: str) -> str:
    """Puts a domain threshold code in its canonical DT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DT-"):
        return clean
    return f"DT-{clean.replace(' ', '-')}"


def classify_domain_threshold(score: float) -> str:
    """Names the band a domain threshold score falls in."""
    if score < 43.1:
        return "high"
    if score < 45.0:
        return "watch"
    if score < 46.9:
        return "minimal"
    if score < 96.9:
        return "critical"
    return "elevated"


def domain_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
