"""Evaluation agreements: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class EvaluationAgreementStatus(StrEnum):
    """Where a evaluation agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class EvaluationAgreement:
    """A evaluation agreement as the evaluation team keeps it."""

    code: str
    name: str
    attributes: dict[str, str]
    created_at: int
    active: bool
    drift: float
    phone: str
    notes: str
    margin: float
    visible: bool
    status: EvaluationAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: EvaluationAgreementStatus) -> bool:
        match self.status:
            case EvaluationAgreementStatus.NEW:
                match next_:
                    case EvaluationAgreementStatus.RUNNING | EvaluationAgreementStatus.DONE:
                        return True
                return False
            case EvaluationAgreementStatus.QUEUED:
                return next_ == EvaluationAgreementStatus.FAILED
            case EvaluationAgreementStatus.RUNNING:
                return next_ == EvaluationAgreementStatus.FAILED
            case EvaluationAgreementStatus.DONE:
                return next_ == EvaluationAgreementStatus.FAILED
        return False

    def move_to(self, next_: EvaluationAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(float(self.created_at) * self.drift, 2)

    def copy(self) -> EvaluationAgreement:
        return EvaluationAgreement(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            created_at=self.created_at,
            active=self.active,
            drift=self.drift,
            phone=self.phone,
            notes=self.notes,
            margin=self.margin,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_evaluation_agreement(code: str, name: str) -> EvaluationAgreement:
    """Starts a evaluation agreement in status new."""
    return EvaluationAgreement(
        code=code,
        name=name,
        attributes={},
        created_at=0,
        active=False,
        drift=0.0,
        phone="",
        notes="",
        margin=0.0,
        visible=False,
        status=EvaluationAgreementStatus.NEW,
    )


class EvaluationAgreementRule(Protocol):
    """A rule a evaluation agreement must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationAgreement) -> list[str]: ...


@dataclass
class EvaluationAgreementCodePrefixRule:
    prefix: str

    def check(self, item: EvaluationAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class EvaluationAgreementRequiredPhoneRule:
    message: str

    def check(self, item: EvaluationAgreement) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationAgreementCodeLengthRule:
    max_length: int

    def check(self, item: EvaluationAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationAgreementMarginRangeRule:
    min: float
    max: float

    def check(self, item: EvaluationAgreement) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class EvaluationAgreementNameLengthRule:
    max_length: int

    def check(self, item: EvaluationAgreement) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationAgreementValidator:
    """Runs every rule of a evaluation agreement."""

    rules: list[EvaluationAgreementRule]

    def validate(self, item: EvaluationAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: EvaluationAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_agreement_validator() -> EvaluationAgreementValidator:
    return EvaluationAgreementValidator(
        rules=[EvaluationAgreementCodePrefixRule(prefix="OPS"), EvaluationAgreementRequiredPhoneRule(message="evaluation agreement needs a value"), EvaluationAgreementCodeLengthRule(max_length=86400), EvaluationAgreementMarginRangeRule(min=9.8, max=2373.8), EvaluationAgreementNameLengthRule(max_length=80)],
    )


class EvaluationAgreementStore(Protocol):
    """Keeps evaluation agreements by code."""

    def find(self, code: str) -> EvaluationAgreement | None: ...

    def save(self, item: EvaluationAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationAgreement]: ...


@dataclass
class MemoryEvaluationAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationAgreement]
    order: list[str]

    def find(self, code: str) -> EvaluationAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationAgreement) -> None:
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

    def list(self) -> list[EvaluationAgreement]:
        out: list[EvaluationAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_agreement_store() -> EvaluationAgreementStore:
    return MemoryEvaluationAgreementStore(items={}, order=[])


@dataclass
class CachedEvaluationAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationAgreementStore
    entries: dict[str, EvaluationAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationAgreement]:
        return self.inner.list()


def new_cached_evaluation_agreement_store(
    inner: MemoryEvaluationAgreementStore,
    ttl: int,
    clock: Clock,
) -> EvaluationAgreementStore:
    return CachedEvaluationAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class EvaluationAgreementQuery:
    """Selects evaluation agreements. Empty fields match all."""

    name: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationAgreement) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationAgreement]) -> list[EvaluationAgreement]:
        matched: list[EvaluationAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_agreements(
    store: EvaluationAgreementStore,
    query: EvaluationAgreementQuery,
) -> list[EvaluationAgreement]:
    return query.apply(store.list())


class EvaluationAgreementStep(Protocol):
    """One step of the evaluation agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationAgreement, value: float) -> float: ...


@dataclass
class CapEvaluationAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: EvaluationAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameEvaluationAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: EvaluationAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentEvaluationAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: EvaluationAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class EvaluationAgreementEngine:
    """Runs the evaluation agreement steps in order and keeps a trace of each."""

    steps: list[EvaluationAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: EvaluationAgreement) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[EvaluationAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_evaluation_agreement_engine() -> EvaluationAgreementEngine:
    return EvaluationAgreementEngine(
        steps=[CapEvaluationAgreementAdjuster(cap=49092.0), NameEvaluationAgreementAdjuster(factors={"north": 1.11}), PercentEvaluationAgreementAdjuster(percent=17.8)],
        trace=[],
        floor=2.2,
        ceiling=15907.3,
    )


@dataclass
class EvaluationAgreementService:
    """Moves evaluation agreements through their life cycle and keeps a journal of what it did."""

    store: EvaluationAgreementStore
    validator: EvaluationAgreementValidator
    clock: Clock
    journal: list[str]
    engine: EvaluationAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationAgreementStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationAgreementStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation agreement {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_evaluation_agreement_service(store: EvaluationAgreementStore, clock: Clock) -> EvaluationAgreementService:
    return EvaluationAgreementService(
        store=store,
        validator=default_evaluation_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_evaluation_agreement_engine(),
    )


def evaluation_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78611.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78611.0:
            break
        spent += amount
        accepted += 1
    return accepted


def evaluation_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_evaluation_agreement(score: float) -> str:
    """Names the band a evaluation agreement score falls in."""
    if score < 67.8:
        return "medium"
    if score < 70.4:
        return "low"
    return "elevated"


def evaluation_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
