"""Pending purpose policies: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PendingPurposePolicyStatus(StrEnum):
    """Where a pending purpose policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingPurposePolicy:
    """One pending purpose policy, with what the planners need to act on it."""

    code: str
    name: str
    title: str
    capacity: int
    maximum: float
    partition: str
    unit: str
    currency: str
    archived: bool
    model_id: str
    status: PendingPurposePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingPurposePolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingPurposePolicyStatus) -> bool:
        match self.status:
            case PendingPurposePolicyStatus.PLANNED:
                return next_ == PendingPurposePolicyStatus.COMPLETED
            case PendingPurposePolicyStatus.SCHEDULED:
                return next_ == PendingPurposePolicyStatus.CANCELLED
            case PendingPurposePolicyStatus.IN_PROGRESS:
                return next_ == PendingPurposePolicyStatus.COMPLETED or next_ == PendingPurposePolicyStatus.CANCELLED
            case PendingPurposePolicyStatus.COMPLETED:
                return next_ == PendingPurposePolicyStatus.CANCELLED
        return False

    def move_to(self, next_: PendingPurposePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending purpose policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_total(self) -> float:
        return round(float(self.capacity) * self.maximum, 2)

    def copy(self) -> PendingPurposePolicy:
        return PendingPurposePolicy(
            code=self.code,
            name=self.name,
            title=self.title,
            capacity=self.capacity,
            maximum=self.maximum,
            partition=self.partition,
            unit=self.unit,
            currency=self.currency,
            archived=self.archived,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_purpose_policy(code: str, name: str) -> PendingPurposePolicy:
    """Starts a pending purpose policy in status planned."""
    return PendingPurposePolicy(
        code=code,
        name=name,
        title="",
        capacity=0,
        maximum=0.0,
        partition="",
        unit="",
        currency="",
        archived=False,
        model_id="",
        status=PendingPurposePolicyStatus.PLANNED,
    )


class PendingPurposePolicyRule(Protocol):
    """A rule a pending purpose policy must pass. Check returns its problems, or none."""

    def check(self, item: PendingPurposePolicy) -> list[str]: ...


@dataclass
class PendingPurposePolicyPartitionLengthRule:
    max_length: int

    def check(self, item: PendingPurposePolicy) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingPurposePolicyCodePrefixRule:
    prefix: str

    def check(self, item: PendingPurposePolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingPurposePolicyCodeLengthRule:
    max_length: int

    def check(self, item: PendingPurposePolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingPurposePolicyRequiredNameRule:
    message: str

    def check(self, item: PendingPurposePolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingPurposePolicyArchivedGuardRule:
    limit: int

    def check(self, item: PendingPurposePolicy) -> list[str]:
        if item.archived and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while archived"]
        return []


@dataclass
class PendingPurposePolicyValidator:
    """Runs every rule of a pending purpose policy."""

    rules: list[PendingPurposePolicyRule]

    def validate(self, item: PendingPurposePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingPurposePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingPurposePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_purpose_policy_validator() -> PendingPurposePolicyValidator:
    return PendingPurposePolicyValidator(
        rules=[PendingPurposePolicyPartitionLengthRule(max_length=80), PendingPurposePolicyCodePrefixRule(prefix="REF"), PendingPurposePolicyCodeLengthRule(max_length=86400), PendingPurposePolicyRequiredNameRule(message="pending purpose policy needs an entry"), PendingPurposePolicyArchivedGuardRule(limit=64)],
    )


class PendingPurposePolicyStore(Protocol):
    """Keeps pending purpose policies by code."""

    def find(self, code: str) -> PendingPurposePolicy | None: ...

    def save(self, item: PendingPurposePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingPurposePolicy]: ...


@dataclass
class MemoryPendingPurposePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingPurposePolicy]
    order: list[str]

    def find(self, code: str) -> PendingPurposePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingPurposePolicy) -> None:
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

    def list(self) -> list[PendingPurposePolicy]:
        out: list[PendingPurposePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_purpose_policy_store() -> PendingPurposePolicyStore:
    return MemoryPendingPurposePolicyStore(items={}, order=[])


@dataclass
class CachedPendingPurposePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingPurposePolicyStore
    entries: dict[str, PendingPurposePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingPurposePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingPurposePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingPurposePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingPurposePolicy]:
        return self.inner.list()


def new_cached_pending_purpose_policy_store(
    inner: MemoryPendingPurposePolicyStore,
    ttl: int,
    clock: Clock,
) -> PendingPurposePolicyStore:
    return CachedPendingPurposePolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingPurposePolicyQuery:
    """Selects pending purpose policies. Empty fields match all."""

    unit: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingPurposePolicy) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingPurposePolicy]) -> list[PendingPurposePolicy]:
        matched: list[PendingPurposePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_purpose_policies(
    store: PendingPurposePolicyStore,
    query: PendingPurposePolicyQuery,
) -> list[PendingPurposePolicy]:
    return query.apply(store.list())


class PendingPurposePolicyAdjuster(Protocol):
    """One step of the pending purpose policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingPurposePolicy, value: float) -> float: ...


@dataclass
class TieredPendingPurposePolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingPurposePolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPendingPurposePolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingPurposePolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPendingPurposePolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingPurposePolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingPurposePolicyCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: PendingPurposePolicy, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class CapPendingPurposePolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingPurposePolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitPendingPurposePolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: PendingPurposePolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingPurposePolicyEngine:
    """Runs the pending purpose policy steps in order and keeps a trace of each."""

    steps: list[PendingPurposePolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingPurposePolicy) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingPurposePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_purpose_policy_engine(flags: Registry) -> PendingPurposePolicyEngine:
    return PendingPurposePolicyEngine(
        steps=[TieredPendingPurposePolicyAdjuster(bounds=[616.0, 2256.0], rates=[0.91, 0.9]), PercentPendingPurposePolicyAdjuster(percent=-16.0), FlaggedPendingPurposePolicyAdjuster(flags=flags, flag="pending-purpose-policy-legacy", percent=-1.8), PendingPurposePolicyCapacityOffsetAdjuster(weight=0.91), CapPendingPurposePolicyAdjuster(cap=34244.0), UnitPendingPurposePolicyAdjuster(factors={"south": 0.97, "east": 1.23})],
        trace=[],
        floor=2.3,
        ceiling=53143.6,
    )


@dataclass
class PendingPurposePolicyView:
    """How screens and exports show a pending purpose policy."""

    code_text: str
    name_text: str
    title_text: str
    capacity: str
    maximum: str
    partition: str
    unit: str
    currency_text: str
    archived: str
    model_id: str
    status_label: str


def to_pending_purpose_policy_view(item: PendingPurposePolicy) -> PendingPurposePolicyView:
    return PendingPurposePolicyView(
        code_text=item.code,
        name_text=truncate(item.name, 64),
        title_text=item.title,
        capacity=str(item.capacity),
        maximum=format(item.maximum, ".2f"),
        partition=item.partition,
        unit=truncate(item.unit, 80),
        currency_text=truncate(item.currency, 64),
        archived=f"{item.archived}",
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_pending_purpose_policy_views(items: list[PendingPurposePolicy]) -> list[PendingPurposePolicyView]:
    views: list[PendingPurposePolicyView] = []
    for item in items:
        views.append(to_pending_purpose_policy_view(item))
    return views


def sum_pending_purpose_policy_view(view: PendingPurposePolicyView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_maximum = float(view.maximum)
    return float(parsed_capacity) + parsed_maximum


@dataclass
class PendingPurposePolicyWorkflow:
    """Moves pending purpose policies through their life cycle and keeps a journal of what it did."""

    store: PendingPurposePolicyStore
    validator: PendingPurposePolicyValidator
    clock: Clock
    journal: list[str]
    engine: PendingPurposePolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending purpose policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingPurposePolicyStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending purpose policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingPurposePolicyStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending purpose policy {code} not found")
        result = self.engine.evaluate(item)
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


def new_pending_purpose_policy_workflow(
    store: PendingPurposePolicyStore,
    clock: Clock,
    flags: Registry,
) -> PendingPurposePolicyWorkflow:
    return PendingPurposePolicyWorkflow(
        store=store,
        validator=default_pending_purpose_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_purpose_policy_engine(flags),
    )


def pending_purpose_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_purpose_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32824.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32824.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_purpose_policy_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_pending_purpose_policy(score: float) -> str:
    """Names the band a pending purpose policy score falls in."""
    if score < 1.6:
        return "ok"
    if score < 21.9:
        return "watch"
    if score < 40.2:
        return "high"
    return "critical"
