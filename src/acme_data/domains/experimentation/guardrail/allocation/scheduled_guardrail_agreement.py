"""Scheduled guardrail agreements: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ScheduledGuardrailAgreementStatus(StrEnum):
    """Where a scheduled guardrail agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledGuardrailAgreement:
    """One scheduled guardrail agreement, with what the planners need to act on it."""

    code: str
    title: str
    tags: list[str]
    pinned: bool
    model_id: str
    created_at: int
    visible: bool
    approved: bool
    unit: str
    currency: str
    status: ScheduledGuardrailAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledGuardrailAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledGuardrailAgreementStatus) -> bool:
        match self.status:
            case ScheduledGuardrailAgreementStatus.NEW:
                return next_ == ScheduledGuardrailAgreementStatus.RUNNING or next_ == ScheduledGuardrailAgreementStatus.DONE
            case ScheduledGuardrailAgreementStatus.QUEUED:
                return next_ == ScheduledGuardrailAgreementStatus.RUNNING or next_ == ScheduledGuardrailAgreementStatus.FAILED
            case ScheduledGuardrailAgreementStatus.RUNNING:
                return next_ == ScheduledGuardrailAgreementStatus.DONE or next_ == ScheduledGuardrailAgreementStatus.FAILED
            case ScheduledGuardrailAgreementStatus.DONE:
                return next_ == ScheduledGuardrailAgreementStatus.FAILED
        return False

    def move_to(self, next_: ScheduledGuardrailAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled guardrail agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled guardrail agreement'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> ScheduledGuardrailAgreement:
        return ScheduledGuardrailAgreement(
            code=self.code,
            title=self.title,
            tags=self.tags,
            pinned=self.pinned,
            model_id=self.model_id,
            created_at=self.created_at,
            visible=self.visible,
            approved=self.approved,
            unit=self.unit,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_scheduled_guardrail_agreement(code: str, title: str) -> ScheduledGuardrailAgreement:
    """Starts a scheduled guardrail agreement in status new."""
    return ScheduledGuardrailAgreement(
        code=code,
        title=title,
        tags=[],
        pinned=False,
        model_id="",
        created_at=0,
        visible=False,
        approved=False,
        unit="",
        currency="",
        status=ScheduledGuardrailAgreementStatus.NEW,
    )


class ScheduledGuardrailAgreementRule(Protocol):
    """A rule a scheduled guardrail agreement must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledGuardrailAgreement) -> list[str]: ...


@dataclass
class ScheduledGuardrailAgreementCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledGuardrailAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledGuardrailAgreementRequiredModelIdRule:
    message: str

    def check(self, item: ScheduledGuardrailAgreement) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledGuardrailAgreementRequiredCodeRule:
    message: str

    def check(self, item: ScheduledGuardrailAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledGuardrailAgreementAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: ScheduledGuardrailAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is missing"]
        return []


@dataclass
class ScheduledGuardrailAgreementValidator:
    """Runs every rule of a scheduled guardrail agreement."""

    rules: list[ScheduledGuardrailAgreementRule]

    def validate(self, item: ScheduledGuardrailAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledGuardrailAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledGuardrailAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_guardrail_agreement_validator() -> ScheduledGuardrailAgreementValidator:
    return ScheduledGuardrailAgreementValidator(
        rules=[ScheduledGuardrailAgreementCodeLengthRule(max_length=64), ScheduledGuardrailAgreementRequiredModelIdRule(message="scheduled guardrail agreement needs this field"), ScheduledGuardrailAgreementRequiredCodeRule(message="scheduled guardrail agreement needs an entry"), ScheduledGuardrailAgreementAllowedCurrencyRule(allowed=["primary", "primary"])],
    )


class ScheduledGuardrailAgreementStore(Protocol):
    """Keeps scheduled guardrail agreements by code."""

    def find(self, code: str) -> ScheduledGuardrailAgreement | None: ...

    def save(self, item: ScheduledGuardrailAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledGuardrailAgreement]: ...


@dataclass
class MemoryScheduledGuardrailAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledGuardrailAgreement]
    order: list[str]

    def find(self, code: str) -> ScheduledGuardrailAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledGuardrailAgreement) -> None:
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

    def list(self) -> list[ScheduledGuardrailAgreement]:
        out: list[ScheduledGuardrailAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_guardrail_agreement_store() -> ScheduledGuardrailAgreementStore:
    return MemoryScheduledGuardrailAgreementStore(items={}, order=[])


@dataclass
class CachedScheduledGuardrailAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledGuardrailAgreementStore
    entries: dict[str, ScheduledGuardrailAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledGuardrailAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledGuardrailAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledGuardrailAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledGuardrailAgreement]:
        return self.inner.list()


def new_cached_scheduled_guardrail_agreement_store(
    inner: MemoryScheduledGuardrailAgreementStore,
    ttl: int,
    clock: Clock,
) -> ScheduledGuardrailAgreementStore:
    return CachedScheduledGuardrailAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledGuardrailAgreementQuery:
    """Selects scheduled guardrail agreements. Empty fields match all."""

    unit: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledGuardrailAgreement) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledGuardrailAgreement]) -> list[ScheduledGuardrailAgreement]:
        matched: list[ScheduledGuardrailAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_guardrail_agreements(
    store: ScheduledGuardrailAgreementStore,
    query: ScheduledGuardrailAgreementQuery,
) -> list[ScheduledGuardrailAgreement]:
    return query.apply(store.list())


class ScheduledGuardrailAgreementFactor(Protocol):
    """One step of the scheduled guardrail agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledGuardrailAgreement, value: float) -> float: ...


@dataclass
class MinimumScheduledGuardrailAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledGuardrailAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledGuardrailAgreementCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: ScheduledGuardrailAgreement, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class PercentScheduledGuardrailAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledGuardrailAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitScheduledGuardrailAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ScheduledGuardrailAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingScheduledGuardrailAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledGuardrailAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledGuardrailAgreementEngine:
    """Runs the scheduled guardrail agreement steps in order and keeps a trace of each."""

    steps: list[ScheduledGuardrailAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledGuardrailAgreement) -> float:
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

    def evaluate_all(self, items: list[ScheduledGuardrailAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_guardrail_agreement_engine() -> ScheduledGuardrailAgreementEngine:
    return ScheduledGuardrailAgreementEngine(
        steps=[MinimumScheduledGuardrailAgreementAdjuster(minimum=6.6), ScheduledGuardrailAgreementCreatedAtOffsetAdjuster(weight=0.35), PercentScheduledGuardrailAgreementAdjuster(percent=-5.2), UnitScheduledGuardrailAgreementAdjuster(factors={"north": 1.19, "east": 1.13, "retail": 1.1}), RoundingScheduledGuardrailAgreementAdjuster(step=0.5)],
        trace=[],
        floor=2.6,
        ceiling=43625.6,
    )


@dataclass
class ScheduledGuardrailAgreementManager:
    """Moves scheduled guardrail agreements through their life cycle and keeps a journal of what it did."""

    store: ScheduledGuardrailAgreementStore
    validator: ScheduledGuardrailAgreementValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledGuardrailAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled guardrail agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledGuardrailAgreementStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled guardrail agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledGuardrailAgreementStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled guardrail agreement {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_guardrail_agreement_manager(
    store: ScheduledGuardrailAgreementStore,
    clock: Clock,
) -> ScheduledGuardrailAgreementManager:
    return ScheduledGuardrailAgreementManager(
        store=store,
        validator=default_scheduled_guardrail_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_guardrail_agreement_engine(),
    )


def scheduled_guardrail_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_scheduled_guardrail_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_guardrail_agreement_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
