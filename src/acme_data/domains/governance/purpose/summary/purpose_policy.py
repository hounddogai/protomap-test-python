"""Purpose policies: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class PurposePolicyStatus(StrEnum):
    """Where a purpose policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PurposePolicy:
    """A purpose policy. Its code is unique within a tenant."""

    code: str
    label: str
    quantity: int
    attributes: dict[str, str]
    active: bool
    updated_at: int
    status: PurposePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposePolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PurposePolicyStatus) -> bool:
        match self.status:
            case PurposePolicyStatus.OPEN:
                return next_ == PurposePolicyStatus.IN_REVIEW or next_ == PurposePolicyStatus.REOPENED
            case PurposePolicyStatus.IN_REVIEW:
                return next_ == PurposePolicyStatus.REOPENED or next_ == PurposePolicyStatus.ARCHIVED
            case PurposePolicyStatus.RESOLVED:
                return next_ == PurposePolicyStatus.REOPENED
            case PurposePolicyStatus.REOPENED:
                match next_:
                    case PurposePolicyStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_volume(self) -> float:
        return round(float(self.quantity) + float(self.updated_at), 2)

    def copy(self) -> PurposePolicy:
        return PurposePolicy(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            attributes=self.attributes,
            active=self.active,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_purpose_policy(code: str, label: str) -> PurposePolicy:
    """Starts a purpose policy in status open."""
    return PurposePolicy(
        code=code,
        label=label,
        quantity=0,
        attributes={},
        active=False,
        updated_at=0,
        status=PurposePolicyStatus.OPEN,
    )


class PurposePolicyRule(Protocol):
    """A rule a purpose policy must pass. Check returns its problems, or none."""

    def check(self, item: PurposePolicy) -> list[str]: ...


@dataclass
class PurposePolicyCodePrefixRule:
    prefix: str

    def check(self, item: PurposePolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PurposePolicyLabelLengthRule:
    max_length: int

    def check(self, item: PurposePolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposePolicyActiveGuardRule:
    limit: int

    def check(self, item: PurposePolicy) -> list[str]:
        if item.active and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while active"]
        return []


@dataclass
class PurposePolicyAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PurposePolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class PurposePolicyRequiredCodeRule:
    message: str

    def check(self, item: PurposePolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposePolicyValidator:
    """Runs every rule of a purpose policy."""

    rules: list[PurposePolicyRule]

    def validate(self, item: PurposePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_policy_validator() -> PurposePolicyValidator:
    return PurposePolicyValidator(
        rules=[PurposePolicyCodePrefixRule(prefix="ACM"), PurposePolicyLabelLengthRule(max_length=64), PurposePolicyActiveGuardRule(limit=16), PurposePolicyAllowedCodeRule(allowed=[]), PurposePolicyRequiredCodeRule(message="purpose policy needs this field")],
    )


class PurposePolicyStore(Protocol):
    """Keeps purpose policies by code."""

    def find(self, code: str) -> PurposePolicy | None: ...

    def save(self, item: PurposePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposePolicy]: ...


@dataclass
class MemoryPurposePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposePolicy]
    order: list[str]

    def find(self, code: str) -> PurposePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposePolicy) -> None:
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

    def list(self) -> list[PurposePolicy]:
        out: list[PurposePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_policy_store() -> PurposePolicyStore:
    return MemoryPurposePolicyStore(items={}, order=[])


@dataclass
class CachedPurposePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposePolicyStore
    entries: dict[str, PurposePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposePolicy]:
        return self.inner.list()


def new_cached_purpose_policy_store(inner: MemoryPurposePolicyStore, ttl: int, clock: Clock) -> PurposePolicyStore:
    return CachedPurposePolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposePolicyQuery:
    """Selects purpose policies. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PurposePolicy) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposePolicy]) -> list[PurposePolicy]:
        matched: list[PurposePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_policies(store: PurposePolicyStore, query: PurposePolicyQuery) -> list[PurposePolicy]:
    return query.apply(store.list())


class PurposePolicyModifier(Protocol):
    """One step of the purpose policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposePolicy, value: float) -> float: ...


@dataclass
class PurposePolicyQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: PurposePolicy, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class CapPurposePolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposePolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPurposePolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PurposePolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PurposePolicyEngine:
    """Runs the purpose policy steps in order and keeps a trace of each."""

    steps: list[PurposePolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PurposePolicy) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PurposePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_purpose_policy_engine() -> PurposePolicyEngine:
    return PurposePolicyEngine(
        steps=[PurposePolicyQuantityOffsetAdjuster(weight=1.97), CapPurposePolicyAdjuster(cap=14658.0), PercentPurposePolicyAdjuster(percent=22.6)],
        trace=[],
        floor=4.1,
        ceiling=53695.8,
    )


@dataclass
class PurposePolicyDesk:
    """Moves purpose policies through their life cycle and keeps a journal of what it did."""

    store: PurposePolicyStore
    validator: PurposePolicyValidator
    clock: Clock
    journal: list[str]
    engine: PurposePolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(PurposePolicyStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PurposePolicyStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose policy {code} not found")
        result = self.engine.price(item)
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


def new_purpose_policy_desk(store: PurposePolicyStore, clock: Clock) -> PurposePolicyDesk:
    return PurposePolicyDesk(
        store=store,
        validator=default_purpose_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_purpose_policy_engine(),
    )


def purpose_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_purpose_policy(score: float) -> str:
    """Names the band a purpose policy score falls in."""
    if score < 13.2:
        return "watch"
    if score < 64.3:
        return "elevated"
    return "minimal"


def purpose_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
