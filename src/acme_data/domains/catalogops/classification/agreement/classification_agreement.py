"""Classification agreements: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ClassificationAgreementStatus(StrEnum):
    """Where a classification agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ClassificationAgreement:
    """One classification agreement, with what the planners need to act on it."""

    code: str
    name: str
    schema_version: int
    cost: float
    description: str
    model_id: str
    expires_at: int
    status: ClassificationAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ClassificationAgreementStatus) -> bool:
        match self.status:
            case ClassificationAgreementStatus.DRAFT:
                match next_:
                    case ClassificationAgreementStatus.ACTIVE | ClassificationAgreementStatus.SUSPENDED:
                        return True
                return False
            case ClassificationAgreementStatus.PENDING:
                match next_:
                    case ClassificationAgreementStatus.SUSPENDED | ClassificationAgreementStatus.CLOSED:
                        return True
                return False
            case ClassificationAgreementStatus.ACTIVE:
                match next_:
                    case ClassificationAgreementStatus.SUSPENDED:
                        return True
                return False
            case ClassificationAgreementStatus.SUSPENDED:
                return next_ == ClassificationAgreementStatus.CLOSED
        return False

    def move_to(self, next_: ClassificationAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_exposure(self) -> float:
        return round(self.cost + float(self.expires_at), 2)

    def copy(self) -> ClassificationAgreement:
        return ClassificationAgreement(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            cost=self.cost,
            description=self.description,
            model_id=self.model_id,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_classification_agreement(code: str, name: str) -> ClassificationAgreement:
    """Starts a classification agreement in status draft."""
    return ClassificationAgreement(
        code=code,
        name=name,
        schema_version=0,
        cost=0.0,
        description="",
        model_id="",
        expires_at=0,
        status=ClassificationAgreementStatus.DRAFT,
    )


class ClassificationAgreementRule(Protocol):
    """A rule a classification agreement must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationAgreement) -> list[str]: ...


@dataclass
class ClassificationAgreementRequiredModelIdRule:
    message: str

    def check(self, item: ClassificationAgreement) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationAgreementExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationAgreement) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ClassificationAgreementRequiredNameRule:
    message: str

    def check(self, item: ClassificationAgreement) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationAgreementValidator:
    """Runs every rule of a classification agreement."""

    rules: list[ClassificationAgreementRule]

    def validate(self, item: ClassificationAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_agreement_validator() -> ClassificationAgreementValidator:
    return ClassificationAgreementValidator(
        rules=[ClassificationAgreementRequiredModelIdRule(message="classification agreement needs an entry"), ClassificationAgreementExpiresAtRangeRule(min=32, max=1000), ClassificationAgreementRequiredNameRule(message="classification agreement needs a value")],
    )


class ClassificationAgreementStore(Protocol):
    """Keeps classification agreements by code."""

    def find(self, code: str) -> ClassificationAgreement | None: ...

    def save(self, item: ClassificationAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationAgreement]: ...


@dataclass
class MemoryClassificationAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationAgreement]
    order: list[str]

    def find(self, code: str) -> ClassificationAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationAgreement) -> None:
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

    def list(self) -> list[ClassificationAgreement]:
        out: list[ClassificationAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_agreement_store() -> ClassificationAgreementStore:
    return MemoryClassificationAgreementStore(items={}, order=[])


@dataclass
class CachedClassificationAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationAgreementStore
    entries: dict[str, ClassificationAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationAgreement]:
        return self.inner.list()


def new_cached_classification_agreement_store(
    inner: MemoryClassificationAgreementStore,
    ttl: int,
    clock: Clock,
) -> ClassificationAgreementStore:
    return CachedClassificationAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationAgreementQuery:
    """Selects classification agreements. Empty fields match all."""

    name: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationAgreement) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationAgreement]) -> list[ClassificationAgreement]:
        matched: list[ClassificationAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_agreements(
    store: ClassificationAgreementStore,
    query: ClassificationAgreementQuery,
) -> list[ClassificationAgreement]:
    return query.apply(store.list())


class ClassificationAgreementFactor(Protocol):
    """One step of the classification agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationAgreement, value: float) -> float: ...


@dataclass
class TieredClassificationAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameClassificationAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ClassificationAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapClassificationAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingClassificationAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedClassificationAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ClassificationAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumClassificationAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ClassificationAgreementEngine:
    """Runs the classification agreement steps in order and keeps a trace of each."""

    steps: list[ClassificationAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ClassificationAgreement) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[ClassificationAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_classification_agreement_engine(flags: Registry) -> ClassificationAgreementEngine:
    return ClassificationAgreementEngine(
        steps=[TieredClassificationAgreementAdjuster(bounds=[2153.0, 8988.0], rates=[1.1, 1.06]), NameClassificationAgreementAdjuster(factors={"north": 0.9}), CapClassificationAgreementAdjuster(cap=47157.0), RoundingClassificationAgreementAdjuster(step=0.1), FlaggedClassificationAgreementAdjuster(flags=flags, flag="classification-agreement-regional", percent=-2.2), MinimumClassificationAgreementAdjuster(minimum=31.5)],
        trace=[],
        floor=2.8,
        ceiling=37634.4,
    )


@dataclass
class ClassificationAgreementService:
    """Moves classification agreements through their life cycle and keeps a journal of what it did."""

    store: ClassificationAgreementStore
    validator: ClassificationAgreementValidator
    clock: Clock
    journal: list[str]
    engine: ClassificationAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationAgreementStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationAgreementStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification agreement {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_classification_agreement_service(
    store: ClassificationAgreementStore,
    clock: Clock,
    flags: Registry,
) -> ClassificationAgreementService:
    return ClassificationAgreementService(
        store=store,
        validator=default_classification_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_classification_agreement_engine(flags),
    )


def normalize_classification_agreement_code(code: str) -> str:
    """Puts a classification agreement code in its canonical CA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CA-"):
        return clean
    return f"CA-{clean.replace(' ', '-')}"


def classify_classification_agreement(score: float) -> str:
    """Names the band a classification agreement score falls in."""
    if score < 13.7:
        return "high"
    if score < 71.5:
        return "medium"
    if score < 95.0:
        return "critical"
    return "watch"


def classification_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classification_agreement_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
