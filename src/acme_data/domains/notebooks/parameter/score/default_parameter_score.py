"""Default parameter scores: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.batch.parameter_override import ParameterOverride
from acme_data.domains.notebooks.parameter.batch.parameter_score import parameter_score_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultParameterScoreStatus(StrEnum):
    """Where a default parameter score is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultParameterScore:
    """A default parameter score. Its code is unique within a tenant."""

    code: str
    name: str
    quantity: int
    description: str
    job_id: str
    timezone: str
    status: DefaultParameterScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultParameterScoreStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultParameterScoreStatus) -> bool:
        match self.status:
            case DefaultParameterScoreStatus.REQUESTED:
                return next_ == DefaultParameterScoreStatus.REVOKED or next_ == DefaultParameterScoreStatus.EXPIRED
            case DefaultParameterScoreStatus.GRANTED:
                return next_ == DefaultParameterScoreStatus.REVOKED or next_ == DefaultParameterScoreStatus.EXPIRED
            case DefaultParameterScoreStatus.REVOKED:
                match next_:
                    case DefaultParameterScoreStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultParameterScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default parameter score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default parameter score'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> DefaultParameterScore:
        return DefaultParameterScore(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            description=self.description,
            job_id=self.job_id,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_parameter_score(code: str, name: str) -> DefaultParameterScore:
    """Starts a default parameter score in status requested."""
    return DefaultParameterScore(
        code=code,
        name=name,
        quantity=0,
        description="",
        job_id="",
        timezone="",
        status=DefaultParameterScoreStatus.REQUESTED,
    )


class DefaultParameterScoreRule(Protocol):
    """A rule a default parameter score must pass. Check returns its problems, or none."""

    def check(self, item: DefaultParameterScore) -> list[str]: ...


@dataclass
class DefaultParameterScoreNameLengthRule:
    max_length: int

    def check(self, item: DefaultParameterScore) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultParameterScoreRequiredJobIdRule:
    message: str

    def check(self, item: DefaultParameterScore) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultParameterScoreRequiredDescriptionRule:
    message: str

    def check(self, item: DefaultParameterScore) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultParameterScoreValidator:
    """Runs every rule of a default parameter score."""

    rules: list[DefaultParameterScoreRule]

    def validate(self, item: DefaultParameterScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultParameterScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultParameterScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_parameter_score_validator() -> DefaultParameterScoreValidator:
    return DefaultParameterScoreValidator(
        rules=[DefaultParameterScoreNameLengthRule(max_length=86400), DefaultParameterScoreRequiredJobIdRule(message="default parameter score needs this field"), DefaultParameterScoreRequiredDescriptionRule(message="default parameter score needs this field")],
    )


class DefaultParameterScoreStore(Protocol):
    """Keeps default parameter scores by code."""

    def find(self, code: str) -> DefaultParameterScore | None: ...

    def save(self, item: DefaultParameterScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultParameterScore]: ...


@dataclass
class MemoryDefaultParameterScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultParameterScore]
    order: list[str]

    def find(self, code: str) -> DefaultParameterScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultParameterScore) -> None:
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

    def list(self) -> list[DefaultParameterScore]:
        out: list[DefaultParameterScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_parameter_score_store() -> DefaultParameterScoreStore:
    return MemoryDefaultParameterScoreStore(items={}, order=[])


@dataclass
class CachedDefaultParameterScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultParameterScoreStore
    entries: dict[str, DefaultParameterScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultParameterScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultParameterScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultParameterScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultParameterScore]:
        return self.inner.list()


def new_cached_default_parameter_score_store(
    inner: MemoryDefaultParameterScoreStore,
    ttl: int,
    clock: Clock,
) -> DefaultParameterScoreStore:
    return CachedDefaultParameterScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultParameterScoreQuery:
    """Selects default parameter scores. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultParameterScore) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultParameterScore]) -> list[DefaultParameterScore]:
        matched: list[DefaultParameterScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_parameter_scores(
    store: DefaultParameterScoreStore,
    query: DefaultParameterScoreQuery,
) -> list[DefaultParameterScore]:
    return query.apply(store.list())


class DefaultParameterScoreFactor(Protocol):
    """One step of the default parameter score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultParameterScore, value: float) -> float: ...


@dataclass
class DefaultParameterScoreQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: DefaultParameterScore, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class TieredDefaultParameterScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultParameterScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDefaultParameterScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultParameterScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultParameterScoreEngine:
    """Runs the default parameter score steps in order and keeps a trace of each."""

    steps: list[DefaultParameterScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultParameterScore) -> float:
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

    def evaluate_all(self, items: list[DefaultParameterScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_parameter_score_engine() -> DefaultParameterScoreEngine:
    return DefaultParameterScoreEngine(
        steps=[DefaultParameterScoreQuantityOffsetAdjuster(weight=0.92), TieredDefaultParameterScoreAdjuster(bounds=[522.0, 2521.0, 2675.0], rates=[1.01, 1.14, 1.11]), CapDefaultParameterScoreAdjuster(cap=16251.0)],
        trace=[],
        floor=4.7,
        ceiling=96450.6,
    )


@dataclass
class DefaultParameterScoreManager:
    """Moves default parameter scores through their life cycle and keeps a journal of what it did."""

    store: DefaultParameterScoreStore
    validator: DefaultParameterScoreValidator
    clock: Clock
    journal: list[str]
    engine: DefaultParameterScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default parameter score {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultParameterScoreStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default parameter score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultParameterScoreStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default parameter score {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_default_parameter_score_manager(
    store: DefaultParameterScoreStore,
    clock: Clock,
) -> DefaultParameterScoreManager:
    return DefaultParameterScoreManager(
        store=store,
        validator=default_default_parameter_score_validator(),
        clock=clock,
        journal=[],
        engine=default_default_parameter_score_engine(),
    )


def probe_default_parameter_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-parameter-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_default_parameter_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_parameter_overrides_for_score(items: list[ParameterOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_default_parameter_scores_from_override(items: list[ParameterOverride]) -> list[DefaultParameterScore]:
    out: list[DefaultParameterScore] = []
    for item in items:
        derived = new_default_parameter_score(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_default_parameter_score(item: DefaultParameterScore) -> float:
    return parameter_score_weight(9, True)
