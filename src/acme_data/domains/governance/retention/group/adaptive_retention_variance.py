"""Adaptive retention variances: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveRetentionVarianceStatus(StrEnum):
    """Where a adaptive retention variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveRetentionVariance:
    """A adaptive retention variance as the retention team keeps it."""

    code: str
    name: str
    maximum: float
    capacity: int
    window_days: int
    title: str
    approved: bool
    status: AdaptiveRetentionVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveRetentionVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveRetentionVarianceStatus) -> bool:
        match self.status:
            case AdaptiveRetentionVarianceStatus.REQUESTED:
                match next_:
                    case AdaptiveRetentionVarianceStatus.GRANTED:
                        return True
                return False
            case AdaptiveRetentionVarianceStatus.GRANTED:
                match next_:
                    case AdaptiveRetentionVarianceStatus.REVOKED | AdaptiveRetentionVarianceStatus.EXPIRED:
                        return True
                return False
            case AdaptiveRetentionVarianceStatus.REVOKED:
                match next_:
                    case AdaptiveRetentionVarianceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveRetentionVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive retention variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_total(self) -> float:
        return round(self.maximum - float(self.capacity), 2)

    def copy(self) -> AdaptiveRetentionVariance:
        return AdaptiveRetentionVariance(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            capacity=self.capacity,
            window_days=self.window_days,
            title=self.title,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_retention_variance(code: str, name: str) -> AdaptiveRetentionVariance:
    """Starts a adaptive retention variance in status requested."""
    return AdaptiveRetentionVariance(
        code=code,
        name=name,
        maximum=0.0,
        capacity=0,
        window_days=0,
        title="",
        approved=False,
        status=AdaptiveRetentionVarianceStatus.REQUESTED,
    )


class AdaptiveRetentionVarianceRule(Protocol):
    """A rule a adaptive retention variance must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveRetentionVariance) -> list[str]: ...


@dataclass
class AdaptiveRetentionVarianceCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveRetentionVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveRetentionVarianceAllowedNameRule:
    allowed: list[str]

    def check(self, item: AdaptiveRetentionVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class AdaptiveRetentionVarianceRequiredNameRule:
    message: str

    def check(self, item: AdaptiveRetentionVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveRetentionVarianceApprovedGuardRule:
    limit: float

    def check(self, item: AdaptiveRetentionVariance) -> list[str]:
        if item.approved and item.maximum > self.limit:
            return [f"maximum {item.maximum} exceeds {self.limit} while approved"]
        return []


@dataclass
class AdaptiveRetentionVarianceTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveRetentionVariance) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveRetentionVarianceValidator:
    """Runs every rule of a adaptive retention variance."""

    rules: list[AdaptiveRetentionVarianceRule]

    def validate(self, item: AdaptiveRetentionVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveRetentionVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveRetentionVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_retention_variance_validator() -> AdaptiveRetentionVarianceValidator:
    return AdaptiveRetentionVarianceValidator(
        rules=[AdaptiveRetentionVarianceCodePrefixRule(prefix="ACM"), AdaptiveRetentionVarianceAllowedNameRule(allowed=["strict", "seasonal"]), AdaptiveRetentionVarianceRequiredNameRule(message="adaptive retention variance needs an entry"), AdaptiveRetentionVarianceApprovedGuardRule(limit=0.6), AdaptiveRetentionVarianceTitleLengthRule(max_length=32)],
    )


class AdaptiveRetentionVarianceStore(Protocol):
    """Keeps adaptive retention variances by code."""

    def find(self, code: str) -> AdaptiveRetentionVariance | None: ...

    def save(self, item: AdaptiveRetentionVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveRetentionVariance]: ...


@dataclass
class MemoryAdaptiveRetentionVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveRetentionVariance]
    order: list[str]

    def find(self, code: str) -> AdaptiveRetentionVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveRetentionVariance) -> None:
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

    def list(self) -> list[AdaptiveRetentionVariance]:
        out: list[AdaptiveRetentionVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_retention_variance_store() -> AdaptiveRetentionVarianceStore:
    return MemoryAdaptiveRetentionVarianceStore(items={}, order=[])


@dataclass
class CachedAdaptiveRetentionVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveRetentionVarianceStore
    entries: dict[str, AdaptiveRetentionVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveRetentionVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveRetentionVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveRetentionVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveRetentionVariance]:
        return self.inner.list()


def new_cached_adaptive_retention_variance_store(
    inner: MemoryAdaptiveRetentionVarianceStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveRetentionVarianceStore:
    return CachedAdaptiveRetentionVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveRetentionVarianceQuery:
    """Selects adaptive retention variances. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveRetentionVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveRetentionVariance]) -> list[AdaptiveRetentionVariance]:
        matched: list[AdaptiveRetentionVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_retention_variances(
    store: AdaptiveRetentionVarianceStore,
    query: AdaptiveRetentionVarianceQuery,
) -> list[AdaptiveRetentionVariance]:
    return query.apply(store.list())


class AdaptiveRetentionVarianceAdjuster(Protocol):
    """One step of the adaptive retention variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveRetentionVariance, value: float) -> float: ...


@dataclass
class CapAdaptiveRetentionVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveRetentionVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameAdaptiveRetentionVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AdaptiveRetentionVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumAdaptiveRetentionVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveRetentionVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAdaptiveRetentionVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveRetentionVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAdaptiveRetentionVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveRetentionVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveRetentionVarianceEngine:
    """Runs the adaptive retention variance steps in order and keeps a trace of each."""

    steps: list[AdaptiveRetentionVarianceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveRetentionVariance) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveRetentionVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_retention_variance_engine() -> AdaptiveRetentionVarianceEngine:
    return AdaptiveRetentionVarianceEngine(
        steps=[CapAdaptiveRetentionVarianceAdjuster(cap=10457.0), NameAdaptiveRetentionVarianceAdjuster(factors={"north": 1.24, "retail": 1.1}), MinimumAdaptiveRetentionVarianceAdjuster(minimum=16.6), TieredAdaptiveRetentionVarianceAdjuster(bounds=[102.0, 252.0, 2442.0, 7469.0], rates=[0.9, 0.87, 0.96, 1.04]), RoundingAdaptiveRetentionVarianceAdjuster(step=5.0)],
        trace=[],
        floor=0.5,
        ceiling=50179.0,
    )


@dataclass
class AdaptiveRetentionVarianceView:
    """How screens and exports show a adaptive retention variance."""

    code: str
    name: str
    maximum_text: str
    capacity: str
    window_days: str
    title: str
    approved_text: str
    status_label: str


def to_adaptive_retention_variance_view(item: AdaptiveRetentionVariance) -> AdaptiveRetentionVarianceView:
    return AdaptiveRetentionVarianceView(
        code=item.code,
        name=item.name,
        maximum_text=format(item.maximum, ".2f"),
        capacity=str(item.capacity),
        window_days=str(item.window_days),
        title=item.title,
        approved_text=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_retention_variance_views(
    items: list[AdaptiveRetentionVariance],
) -> list[AdaptiveRetentionVarianceView]:
    views: list[AdaptiveRetentionVarianceView] = []
    for item in items:
        views.append(to_adaptive_retention_variance_view(item))
    return views


def sum_adaptive_retention_variance_view(view: AdaptiveRetentionVarianceView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_capacity = int(view.capacity)
    parsed_window_days = int(view.window_days)
    return parsed_maximum + float(parsed_capacity) + float(parsed_window_days)


@dataclass
class AdaptiveRetentionVarianceWorkflow:
    """Moves adaptive retention variances through their life cycle and keeps a journal of what it did."""

    store: AdaptiveRetentionVarianceStore
    validator: AdaptiveRetentionVarianceValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveRetentionVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive retention variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveRetentionVarianceStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive retention variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveRetentionVarianceStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive retention variance {code} not found")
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


def new_adaptive_retention_variance_workflow(
    store: AdaptiveRetentionVarianceStore,
    clock: Clock,
) -> AdaptiveRetentionVarianceWorkflow:
    return AdaptiveRetentionVarianceWorkflow(
        store=store,
        validator=default_adaptive_retention_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_retention_variance_engine(),
    )


def probe_adaptive_retention_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-retention-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_retention_variance_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_adaptive_retention_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
