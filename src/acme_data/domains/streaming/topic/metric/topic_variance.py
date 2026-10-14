"""Topic variances: the record, its validation rules, stores, calculation, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.score.replay_policy import normalize_replay_policy_code
from acme_data.domains.streaming.replay.score.replay_score import ReplayScore
from acme_data.domains.streaming.schema.quota.schema_reservation import SchemaReservation, schema_reservation_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TopicVarianceStatus(StrEnum):
    """Where a topic variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TopicVariance:
    """A topic variance as the topic team keeps it."""

    code: str
    label: str
    version: int
    quantity: int
    schema_version: int
    weight: float
    partition: str
    amount: float
    currency: str
    status: TopicVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TopicVarianceStatus) -> bool:
        match self.status:
            case TopicVarianceStatus.OPEN:
                return next_ == TopicVarianceStatus.ARCHIVED
            case TopicVarianceStatus.IN_REVIEW:
                return next_ == TopicVarianceStatus.REOPENED
            case TopicVarianceStatus.RESOLVED:
                return next_ == TopicVarianceStatus.REOPENED or next_ == TopicVarianceStatus.ARCHIVED
            case TopicVarianceStatus.REOPENED:
                return next_ == TopicVarianceStatus.ARCHIVED
        return False

    def move_to(self, next_: TopicVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_load(self) -> float:
        return round(float(self.quantity) * self.amount, 2)

    def copy(self) -> TopicVariance:
        return TopicVariance(
            code=self.code,
            label=self.label,
            version=self.version,
            quantity=self.quantity,
            schema_version=self.schema_version,
            weight=self.weight,
            partition=self.partition,
            amount=self.amount,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_topic_variance(code: str, label: str) -> TopicVariance:
    """Starts a topic variance in status open."""
    return TopicVariance(
        code=code,
        label=label,
        version=0,
        quantity=0,
        schema_version=0,
        weight=0.0,
        partition="",
        amount=0.0,
        currency="",
        status=TopicVarianceStatus.OPEN,
    )


class TopicVarianceRule(Protocol):
    """A rule a topic variance must pass. Check returns its problems, or none."""

    def check(self, item: TopicVariance) -> list[str]: ...


@dataclass
class TopicVarianceCurrencyLengthRule:
    max_length: int

    def check(self, item: TopicVariance) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicVarianceLabelLengthRule:
    max_length: int

    def check(self, item: TopicVariance) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicVarianceCodeLengthRule:
    max_length: int

    def check(self, item: TopicVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicVarianceRequiredCodeRule:
    message: str

    def check(self, item: TopicVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicVariancePartitionLengthRule:
    max_length: int

    def check(self, item: TopicVariance) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicVarianceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TopicVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class TopicVarianceValidator:
    """Runs every rule of a topic variance."""

    rules: list[TopicVarianceRule]

    def validate(self, item: TopicVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_variance_validator() -> TopicVarianceValidator:
    return TopicVarianceValidator(
        rules=[TopicVarianceCurrencyLengthRule(max_length=86400), TopicVarianceLabelLengthRule(max_length=16), TopicVarianceCodeLengthRule(max_length=80), TopicVarianceRequiredCodeRule(message="topic variance needs an entry"), TopicVariancePartitionLengthRule(max_length=64), TopicVarianceAllowedCodeRule(allowed=["batched", "tiered"])],
    )


class TopicVarianceStore(Protocol):
    """Keeps topic variances by code."""

    def find(self, code: str) -> TopicVariance | None: ...

    def save(self, item: TopicVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicVariance]: ...


@dataclass
class MemoryTopicVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicVariance]
    order: list[str]

    def find(self, code: str) -> TopicVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicVariance) -> None:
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

    def list(self) -> list[TopicVariance]:
        out: list[TopicVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_variance_store() -> TopicVarianceStore:
    return MemoryTopicVarianceStore(items={}, order=[])


@dataclass
class CachedTopicVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicVarianceStore
    entries: dict[str, TopicVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicVariance]:
        return self.inner.list()


def new_cached_topic_variance_store(inner: MemoryTopicVarianceStore, ttl: int, clock: Clock) -> TopicVarianceStore:
    return CachedTopicVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicVarianceQuery:
    """Selects topic variances. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicVariance]) -> list[TopicVariance]:
        matched: list[TopicVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_variances(store: TopicVarianceStore, query: TopicVarianceQuery) -> list[TopicVariance]:
    return query.apply(store.list())


class TopicVarianceFactor(Protocol):
    """One step of the topic variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicVariance, value: float) -> float: ...


@dataclass
class PercentTopicVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTopicVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TopicVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredTopicVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedTopicVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TopicVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelTopicVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TopicVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapTopicVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TopicVarianceEngine:
    """Runs the topic variance steps in order and keeps a trace of each."""

    steps: list[TopicVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TopicVariance) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_topic_variance_engine(flags: Registry) -> TopicVarianceEngine:
    return TopicVarianceEngine(
        steps=[PercentTopicVarianceAdjuster(percent=19.4), MinimumTopicVarianceAdjuster(minimum=30.4), TieredTopicVarianceAdjuster(bounds=[4054.0, 6427.0], rates=[0.86, 1.03]), FlaggedTopicVarianceAdjuster(flags=flags, flag="topic-variance-regional", percent=-9.1), LabelTopicVarianceAdjuster(factors={"west": 1.4, "south": 1.26, "north": 1.23}), CapTopicVarianceAdjuster(cap=25596.0)],
        trace=[],
        floor=1.5,
        ceiling=13362.7,
    )


@dataclass
class TopicVarianceService:
    """Moves topic variances through their life cycle and keeps a journal of what it did."""

    store: TopicVarianceStore
    validator: TopicVarianceValidator
    clock: Clock
    journal: list[str]
    engine: TopicVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicVarianceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicVarianceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic variance {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_topic_variance_service(store: TopicVarianceStore, clock: Clock, flags: Registry) -> TopicVarianceService:
    return TopicVarianceService(
        store=store,
        validator=default_topic_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_topic_variance_engine(flags),
    )


def topic_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def probe_topic_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def topic_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62143.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62143.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_replay_scores_for_variance(items: list[ReplayScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_topic_variances_from_score(items: list[ReplayScore]) -> list[TopicVariance]:
    out: list[TopicVariance] = []
    for item in items:
        derived = new_topic_variance(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def match_topic_variance(item: TopicVariance) -> str:
    return normalize_replay_policy_code(item.code)


def summarize_schema_reservations_for_variance(items: list[SchemaReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_topic_variances_from_reservation(items: list[SchemaReservation]) -> list[TopicVariance]:
    out: list[TopicVariance] = []
    for item in items:
        derived = new_topic_variance(item.code + "-next", item.label())
        out.append(derived)
    return out


def match_topic_variance_extra(item: TopicVariance) -> str:
    return schema_reservation_bucket(item.adjusted_load())
