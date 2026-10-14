"""Rollback claims: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class RollbackClaimStatus(StrEnum):
    """Where a rollback claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollbackClaim:
    """The record of a rollback claim and its current status."""

    code: str
    label: str
    rate: float
    segment: str
    discount: float
    reviewer: str
    accuracy: float
    status: RollbackClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollbackClaimStatus) -> bool:
        match self.status:
            case RollbackClaimStatus.OPEN:
                return next_ == RollbackClaimStatus.ARCHIVED
            case RollbackClaimStatus.IN_REVIEW:
                return next_ == RollbackClaimStatus.RESOLVED or next_ == RollbackClaimStatus.REOPENED
            case RollbackClaimStatus.RESOLVED:
                return next_ == RollbackClaimStatus.REOPENED or next_ == RollbackClaimStatus.ARCHIVED
            case RollbackClaimStatus.REOPENED:
                match next_:
                    case RollbackClaimStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rollback claim'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.discount - self.accuracy, 2)

    def copy(self) -> RollbackClaim:
        return RollbackClaim(
            code=self.code,
            label=self.label,
            rate=self.rate,
            segment=self.segment,
            discount=self.discount,
            reviewer=self.reviewer,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rollback_claim(code: str, label: str) -> RollbackClaim:
    """Starts a rollback claim in status open."""
    return RollbackClaim(
        code=code,
        label=label,
        rate=0.0,
        segment="",
        discount=0.0,
        reviewer="",
        accuracy=0.0,
        status=RollbackClaimStatus.OPEN,
    )


class RollbackClaimRule(Protocol):
    """A rule a rollback claim must pass. Check returns its problems, or none."""

    def check(self, item: RollbackClaim) -> list[str]: ...


@dataclass
class RollbackClaimLabelLengthRule:
    max_length: int

    def check(self, item: RollbackClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackClaimCodeLengthRule:
    max_length: int

    def check(self, item: RollbackClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackClaimCodePrefixRule:
    prefix: str

    def check(self, item: RollbackClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollbackClaimAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: RollbackClaim) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollbackClaimValidator:
    """Runs every rule of a rollback claim."""

    rules: list[RollbackClaimRule]

    def validate(self, item: RollbackClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollbackClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_claim_validator() -> RollbackClaimValidator:
    return RollbackClaimValidator(
        rules=[RollbackClaimLabelLengthRule(max_length=16), RollbackClaimCodeLengthRule(max_length=64), RollbackClaimCodePrefixRule(prefix="X"), RollbackClaimAccuracyRangeRule(min=2.6, max=581.8)],
    )


class RollbackClaimStore(Protocol):
    """Keeps rollback claims by code."""

    def find(self, code: str) -> RollbackClaim | None: ...

    def save(self, item: RollbackClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackClaim]: ...


@dataclass
class MemoryRollbackClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackClaim]
    order: list[str]

    def find(self, code: str) -> RollbackClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackClaim) -> None:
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

    def list(self) -> list[RollbackClaim]:
        out: list[RollbackClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_claim_store() -> RollbackClaimStore:
    return MemoryRollbackClaimStore(items={}, order=[])


@dataclass
class CachedRollbackClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackClaimStore
    entries: dict[str, RollbackClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackClaim]:
        return self.inner.list()


def new_cached_rollback_claim_store(inner: MemoryRollbackClaimStore, ttl: int, clock: Clock) -> RollbackClaimStore:
    return CachedRollbackClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackClaimQuery:
    """Selects rollback claims. Empty fields match all."""

    segment: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackClaim) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackClaim]) -> list[RollbackClaim]:
        matched: list[RollbackClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_claims(store: RollbackClaimStore, query: RollbackClaimQuery) -> list[RollbackClaim]:
    return query.apply(store.list())


class RollbackClaimAdjuster(Protocol):
    """One step of the rollback claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackClaim, value: float) -> float: ...


@dataclass
class FlaggedRollbackClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollbackClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRollbackClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollbackClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollbackClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollbackClaimEngine:
    """Runs the rollback claim steps in order and keeps a trace of each."""

    steps: list[RollbackClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollbackClaim) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollbackClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rollback_claim_engine(flags: Registry) -> RollbackClaimEngine:
    return RollbackClaimEngine(
        steps=[FlaggedRollbackClaimAdjuster(flags=flags, flag="rollback-claim-scheduled", percent=3.0), CapRollbackClaimAdjuster(cap=25560.0), PercentRollbackClaimAdjuster(percent=-15.8), TieredRollbackClaimAdjuster(bounds=[130.0, 3983.0, 8114.0, 9653.0], rates=[0.9, 1.1, 0.99, 0.85])],
        trace=[],
        floor=1.2,
        ceiling=30789.9,
    )


@dataclass
class RollbackClaimView:
    """How screens and exports show a rollback claim."""

    code_text: str
    label: str
    rate: str
    segment_text: str
    discount: str
    reviewer: str
    accuracy: str
    status_label: str


def to_rollback_claim_view(item: RollbackClaim) -> RollbackClaimView:
    return RollbackClaimView(
        code_text=truncate(item.code, 120),
        label=truncate(item.label, 64),
        rate=format(item.rate, ".2f"),
        segment_text=truncate(item.segment, 40),
        discount=format(item.discount, ".2f"),
        reviewer=item.reviewer,
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_claim_views(items: list[RollbackClaim]) -> list[RollbackClaimView]:
    views: list[RollbackClaimView] = []
    for item in items:
        views.append(to_rollback_claim_view(item))
    return views


def sum_rollback_claim_view(view: RollbackClaimView) -> float:
    parsed_rate = float(view.rate)
    parsed_discount = float(view.discount)
    parsed_accuracy = float(view.accuracy)
    return parsed_rate + parsed_discount + parsed_accuracy


@dataclass
class RollbackClaimWorkflow:
    """Moves rollback claims through their life cycle and keeps a journal of what it did."""

    store: RollbackClaimStore
    validator: RollbackClaimValidator
    clock: Clock
    journal: list[str]
    engine: RollbackClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackClaimStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackClaimStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback claim {code} not found")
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


def new_rollback_claim_workflow(store: RollbackClaimStore, clock: Clock, flags: Registry) -> RollbackClaimWorkflow:
    return RollbackClaimWorkflow(
        store=store,
        validator=default_rollback_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_rollback_claim_engine(flags),
    )


def rollback_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rollback_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18509.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18509.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_rollback_claim_code(code: str) -> str:
    """Puts a rollback claim code in its canonical RC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RC-"):
        return clean
    return f"RC-{clean.replace(' ', '-')}"


def classify_rollback_claim(score: float) -> str:
    """Names the band a rollback claim score falls in."""
    if score < 9.3:
        return "high"
    if score < 12.3:
        return "critical"
    return "medium"
