"""Experiment agreements: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class ExperimentAgreementStatus(StrEnum):
    """Where a experiment agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExperimentAgreement:
    """A experiment agreement. Its code is unique within a tenant."""

    code: str
    name: str
    budget: float
    notes: str
    quantity: int
    floor_value: float
    status: ExperimentAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExperimentAgreementStatus) -> bool:
        match self.status:
            case ExperimentAgreementStatus.NEW:
                return next_ == ExperimentAgreementStatus.DONE or next_ == ExperimentAgreementStatus.FAILED
            case ExperimentAgreementStatus.QUEUED:
                match next_:
                    case ExperimentAgreementStatus.DONE:
                        return True
                return False
            case ExperimentAgreementStatus.RUNNING:
                return next_ == ExperimentAgreementStatus.DONE
            case ExperimentAgreementStatus.DONE:
                return next_ == ExperimentAgreementStatus.FAILED
        return False

    def move_to(self, next_: ExperimentAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'experiment agreement'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.quantity) + self.floor_value, 2)

    def copy(self) -> ExperimentAgreement:
        return ExperimentAgreement(
            code=self.code,
            name=self.name,
            budget=self.budget,
            notes=self.notes,
            quantity=self.quantity,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_experiment_agreement(code: str, name: str) -> ExperimentAgreement:
    """Starts a experiment agreement in status new."""
    return ExperimentAgreement(
        code=code,
        name=name,
        budget=0.0,
        notes="",
        quantity=0,
        floor_value=0.0,
        status=ExperimentAgreementStatus.NEW,
    )


class ExperimentAgreementRule(Protocol):
    """A rule a experiment agreement must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentAgreement) -> list[str]: ...


@dataclass
class ExperimentAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ExperimentAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class ExperimentAgreementRequiredCodeRule:
    message: str

    def check(self, item: ExperimentAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentAgreementCodeLengthRule:
    max_length: int

    def check(self, item: ExperimentAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentAgreementFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentAgreement) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class ExperimentAgreementValidator:
    """Runs every rule of a experiment agreement."""

    rules: list[ExperimentAgreementRule]

    def validate(self, item: ExperimentAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_agreement_validator() -> ExperimentAgreementValidator:
    return ExperimentAgreementValidator(
        rules=[ExperimentAgreementAllowedCodeRule(allowed=["adaptive"]), ExperimentAgreementRequiredCodeRule(message="experiment agreement needs a value"), ExperimentAgreementCodeLengthRule(max_length=64), ExperimentAgreementFloorValueRangeRule(min=5.6, max=3257.8)],
    )


class ExperimentAgreementStore(Protocol):
    """Keeps experiment agreements by code."""

    def find(self, code: str) -> ExperimentAgreement | None: ...

    def save(self, item: ExperimentAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentAgreement]: ...


@dataclass
class MemoryExperimentAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentAgreement]
    order: list[str]

    def find(self, code: str) -> ExperimentAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentAgreement) -> None:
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

    def list(self) -> list[ExperimentAgreement]:
        out: list[ExperimentAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_agreement_store() -> ExperimentAgreementStore:
    return MemoryExperimentAgreementStore(items={}, order=[])


@dataclass
class CachedExperimentAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentAgreementStore
    entries: dict[str, ExperimentAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentAgreement]:
        return self.inner.list()


def new_cached_experiment_agreement_store(
    inner: MemoryExperimentAgreementStore,
    ttl: int,
    clock: Clock,
) -> ExperimentAgreementStore:
    return CachedExperimentAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExperimentAgreementQuery:
    """Selects experiment agreements. Empty fields match all."""

    name: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentAgreement) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentAgreement]) -> list[ExperimentAgreement]:
        matched: list[ExperimentAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_agreements(
    store: ExperimentAgreementStore,
    query: ExperimentAgreementQuery,
) -> list[ExperimentAgreement]:
    return query.apply(store.list())


class ExperimentAgreementStep(Protocol):
    """One step of the experiment agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentAgreement, value: float) -> float: ...


@dataclass
class FlaggedExperimentAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExperimentAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentExperimentAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExperimentAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapExperimentAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameExperimentAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ExperimentAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExperimentAgreementEngine:
    """Runs the experiment agreement steps in order and keeps a trace of each."""

    steps: list[ExperimentAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExperimentAgreement) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[ExperimentAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_experiment_agreement_engine(flags: Registry) -> ExperimentAgreementEngine:
    return ExperimentAgreementEngine(
        steps=[FlaggedExperimentAgreementAdjuster(flags=flags, flag="experiment-agreement-global", percent=-1.0), PercentExperimentAgreementAdjuster(percent=-2.7), CapExperimentAgreementAdjuster(cap=40604.0), NameExperimentAgreementAdjuster(factors={"west": 1.3, "east": 0.76})],
        trace=[],
        floor=0.0,
        ceiling=16558.2,
    )


@dataclass
class ExperimentAgreementWorkflow:
    """Moves experiment agreements through their life cycle and keeps a journal of what it did."""

    store: ExperimentAgreementStore
    validator: ExperimentAgreementValidator
    clock: Clock
    journal: list[str]
    engine: ExperimentAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentAgreementStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentAgreementStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment agreement {code} not found")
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


def new_experiment_agreement_workflow(
    store: ExperimentAgreementStore,
    clock: Clock,
    flags: Registry,
) -> ExperimentAgreementWorkflow:
    return ExperimentAgreementWorkflow(
        store=store,
        validator=default_experiment_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_experiment_agreement_engine(flags),
    )


def classify_experiment_agreement(score: float) -> str:
    """Names the band a experiment agreement score falls in."""
    if score < 30.2:
        return "watch"
    if score < 79.9:
        return "elevated"
    return "medium"


def merge_experiment_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_experiment_agreement_code(code: str) -> str:
    """Puts a experiment agreement code in its canonical EA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EA-"):
        return clean
    return f"EA-{clean.replace(' ', '-')}"


def experiment_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
