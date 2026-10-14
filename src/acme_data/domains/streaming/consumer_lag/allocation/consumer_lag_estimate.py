"""Consumer lag estimates: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ConsumerLagEstimateStatus(StrEnum):
    """Where a consumer lag estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConsumerLagEstimate:
    """A consumer lag estimate. Its code is unique within a tenant."""

    code: str
    label: str
    created_at: int
    column: str
    sequence: int
    schema_version: int
    job_id: str
    cost: float
    contact_email: str
    attributes: dict[str, str]
    status: ConsumerLagEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagEstimateStatus) -> bool:
        match self.status:
            case ConsumerLagEstimateStatus.OPEN:
                match next_:
                    case ConsumerLagEstimateStatus.REOPENED | ConsumerLagEstimateStatus.ARCHIVED:
                        return True
                return False
            case ConsumerLagEstimateStatus.IN_REVIEW:
                match next_:
                    case ConsumerLagEstimateStatus.REOPENED | ConsumerLagEstimateStatus.ARCHIVED:
                        return True
                return False
            case ConsumerLagEstimateStatus.RESOLVED:
                match next_:
                    case ConsumerLagEstimateStatus.ARCHIVED:
                        return True
                return False
            case ConsumerLagEstimateStatus.REOPENED:
                return next_ == ConsumerLagEstimateStatus.ARCHIVED
        return False

    def move_to(self, next_: ConsumerLagEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_load(self) -> float:
        return round(float(self.sequence) + float(self.created_at), 2)

    def copy(self) -> ConsumerLagEstimate:
        return ConsumerLagEstimate(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            column=self.column,
            sequence=self.sequence,
            schema_version=self.schema_version,
            job_id=self.job_id,
            cost=self.cost,
            contact_email=self.contact_email,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_consumer_lag_estimate(code: str, label: str) -> ConsumerLagEstimate:
    """Starts a consumer lag estimate in status open."""
    return ConsumerLagEstimate(
        code=code,
        label=label,
        created_at=0,
        column="",
        sequence=0,
        schema_version=0,
        job_id="",
        cost=0.0,
        contact_email="",
        attributes={},
        status=ConsumerLagEstimateStatus.OPEN,
    )


class ConsumerLagEstimateRule(Protocol):
    """A rule a consumer lag estimate must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagEstimate) -> list[str]: ...


@dataclass
class ConsumerLagEstimateSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagEstimate) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagEstimateCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagEstimate) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsumerLagEstimateSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagEstimate) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsumerLagEstimateLabelLengthRule:
    max_length: int

    def check(self, item: ConsumerLagEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagEstimateValidator:
    """Runs every rule of a consumer lag estimate."""

    rules: list[ConsumerLagEstimateRule]

    def validate(self, item: ConsumerLagEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_estimate_validator() -> ConsumerLagEstimateValidator:
    return ConsumerLagEstimateValidator(
        rules=[ConsumerLagEstimateSchemaVersionRangeRule(min=80, max=86400), ConsumerLagEstimateCreatedAtRangeRule(min=80, max=1000), ConsumerLagEstimateSequenceRangeRule(min=80, max=86400), ConsumerLagEstimateLabelLengthRule(max_length=86400)],
    )


class ConsumerLagEstimateStore(Protocol):
    """Keeps consumer lag estimates by code."""

    def find(self, code: str) -> ConsumerLagEstimate | None: ...

    def save(self, item: ConsumerLagEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagEstimate]: ...


@dataclass
class MemoryConsumerLagEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagEstimate]
    order: list[str]

    def find(self, code: str) -> ConsumerLagEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagEstimate) -> None:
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

    def list(self) -> list[ConsumerLagEstimate]:
        out: list[ConsumerLagEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_estimate_store() -> ConsumerLagEstimateStore:
    return MemoryConsumerLagEstimateStore(items={}, order=[])


@dataclass
class CachedConsumerLagEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagEstimateStore
    entries: dict[str, ConsumerLagEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagEstimate]:
        return self.inner.list()


def new_cached_consumer_lag_estimate_store(
    inner: MemoryConsumerLagEstimateStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagEstimateStore:
    return CachedConsumerLagEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConsumerLagEstimateQuery:
    """Selects consumer lag estimates. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagEstimate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagEstimate]) -> list[ConsumerLagEstimate]:
        matched: list[ConsumerLagEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_estimates(
    store: ConsumerLagEstimateStore,
    query: ConsumerLagEstimateQuery,
) -> list[ConsumerLagEstimate]:
    return query.apply(store.list())


class ConsumerLagEstimateModifier(Protocol):
    """One step of the consumer lag estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagEstimate, value: float) -> float: ...


@dataclass
class PercentConsumerLagEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapConsumerLagEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedConsumerLagEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsumerLagEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelConsumerLagEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ConsumerLagEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConsumerLagEstimateEngine:
    """Runs the consumer lag estimate steps in order and keeps a trace of each."""

    steps: list[ConsumerLagEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConsumerLagEstimate) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[ConsumerLagEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_consumer_lag_estimate_engine(flags: Registry) -> ConsumerLagEstimateEngine:
    return ConsumerLagEstimateEngine(
        steps=[PercentConsumerLagEstimateAdjuster(percent=3.4), CapConsumerLagEstimateAdjuster(cap=40359.0), FlaggedConsumerLagEstimateAdjuster(flags=flags, flag="consumer-lag-estimate-rolling", percent=4.2), LabelConsumerLagEstimateAdjuster(factors={"west": 1.04})],
        trace=[],
        floor=0.4,
        ceiling=87802.9,
    )


@dataclass
class ConsumerLagEstimateDesk:
    """Moves consumer lag estimates through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagEstimateStore
    validator: ConsumerLagEstimateValidator
    clock: Clock
    journal: list[str]
    engine: ConsumerLagEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagEstimateStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagEstimateStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag estimate {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_consumer_lag_estimate_desk(
    store: ConsumerLagEstimateStore,
    clock: Clock,
    flags: Registry,
) -> ConsumerLagEstimateDesk:
    return ConsumerLagEstimateDesk(
        store=store,
        validator=default_consumer_lag_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_consumer_lag_estimate_engine(flags),
    )


def probe_consumer_lag_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consumer-lag-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_consumer_lag_estimate(score: float) -> str:
    """Names the band a consumer lag estimate score falls in."""
    if score < 1.3:
        return "critical"
    if score < 32.9:
        return "medium"
    if score < 44.1:
        return "elevated"
    if score < 66.7:
        return "low"
    return "ok"
