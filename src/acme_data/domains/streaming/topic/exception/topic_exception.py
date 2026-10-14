"""Topic exceptions: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TopicExceptionStatus(StrEnum):
    """Where a topic exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TopicException:
    """One topic exception, with what the planners need to act on it."""

    code: str
    name: str
    discount: float
    source: str
    currency: str
    checksum: str
    partition: str
    duration_minutes: int
    status: TopicExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TopicExceptionStatus) -> bool:
        match self.status:
            case TopicExceptionStatus.DRAFT:
                return next_ == TopicExceptionStatus.SUSPENDED
            case TopicExceptionStatus.PENDING:
                return next_ == TopicExceptionStatus.ACTIVE
            case TopicExceptionStatus.ACTIVE:
                return next_ == TopicExceptionStatus.SUSPENDED
            case TopicExceptionStatus.SUSPENDED:
                return next_ == TopicExceptionStatus.CLOSED
        return False

    def move_to(self, next_: TopicExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'topic exception'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.duration_minutes) - self.discount, 2)

    def copy(self) -> TopicException:
        return TopicException(
            code=self.code,
            name=self.name,
            discount=self.discount,
            source=self.source,
            currency=self.currency,
            checksum=self.checksum,
            partition=self.partition,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_topic_exception(code: str, name: str) -> TopicException:
    """Starts a topic exception in status draft."""
    return TopicException(
        code=code,
        name=name,
        discount=0.0,
        source="",
        currency="",
        checksum="",
        partition="",
        duration_minutes=0,
        status=TopicExceptionStatus.DRAFT,
    )


class TopicExceptionRule(Protocol):
    """A rule a topic exception must pass. Check returns its problems, or none."""

    def check(self, item: TopicException) -> list[str]: ...


@dataclass
class TopicExceptionSourceLengthRule:
    max_length: int

    def check(self, item: TopicException) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicExceptionCodeLengthRule:
    max_length: int

    def check(self, item: TopicException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicExceptionDiscountRangeRule:
    min: float
    max: float

    def check(self, item: TopicException) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class TopicExceptionRequiredSourceRule:
    message: str

    def check(self, item: TopicException) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicExceptionCurrencyLengthRule:
    max_length: int

    def check(self, item: TopicException) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicExceptionValidator:
    """Runs every rule of a topic exception."""

    rules: list[TopicExceptionRule]

    def validate(self, item: TopicException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_exception_validator() -> TopicExceptionValidator:
    return TopicExceptionValidator(
        rules=[TopicExceptionSourceLengthRule(max_length=64), TopicExceptionCodeLengthRule(max_length=80), TopicExceptionDiscountRangeRule(min=1.6, max=2009.1), TopicExceptionRequiredSourceRule(message="topic exception needs an entry"), TopicExceptionCurrencyLengthRule(max_length=1000)],
    )


class TopicExceptionStore(Protocol):
    """Keeps topic exceptions by code."""

    def find(self, code: str) -> TopicException | None: ...

    def save(self, item: TopicException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicException]: ...


@dataclass
class MemoryTopicExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicException]
    order: list[str]

    def find(self, code: str) -> TopicException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicException) -> None:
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

    def list(self) -> list[TopicException]:
        out: list[TopicException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_exception_store() -> TopicExceptionStore:
    return MemoryTopicExceptionStore(items={}, order=[])


@dataclass
class CachedTopicExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicExceptionStore
    entries: dict[str, TopicException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicException]:
        return self.inner.list()


def new_cached_topic_exception_store(
    inner: MemoryTopicExceptionStore,
    ttl: int,
    clock: Clock,
) -> TopicExceptionStore:
    return CachedTopicExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicExceptionQuery:
    """Selects topic exceptions. Empty fields match all."""

    source: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TopicException) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicException]) -> list[TopicException]:
        matched: list[TopicException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_exceptions(store: TopicExceptionStore, query: TopicExceptionQuery) -> list[TopicException]:
    return query.apply(store.list())


class TopicExceptionFactor(Protocol):
    """One step of the topic exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicException, value: float) -> float: ...


@dataclass
class SourceTopicExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: TopicException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TopicExceptionDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: TopicException, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class MinimumTopicExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TopicException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingTopicExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedTopicExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TopicException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TopicExceptionEngine:
    """Runs the topic exception steps in order and keeps a trace of each."""

    steps: list[TopicExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TopicException) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_topic_exception_engine(flags: Registry) -> TopicExceptionEngine:
    return TopicExceptionEngine(
        steps=[SourceTopicExceptionAdjuster(factors={"west": 1.15, "retail": 1.05}), TopicExceptionDurationMinutesOffsetAdjuster(weight=0.42), MinimumTopicExceptionAdjuster(minimum=22.2), RoundingTopicExceptionAdjuster(step=0.5), FlaggedTopicExceptionAdjuster(flags=flags, flag="topic-exception-weighted", percent=-2.4)],
        trace=[],
        floor=3.8,
        ceiling=19196.4,
    )


@dataclass
class TopicExceptionView:
    """How screens and exports show a topic exception."""

    code_text: str
    name: str
    discount: str
    source_text: str
    currency: str
    checksum: str
    partition_text: str
    duration_minutes: str
    status_label: str


def to_topic_exception_view(item: TopicException) -> TopicExceptionView:
    return TopicExceptionView(
        code_text=truncate(item.code, 120),
        name=item.name,
        discount=format(item.discount, ".2f"),
        source_text=truncate(item.source, 40),
        currency=item.currency,
        checksum=item.checksum,
        partition_text=truncate(item.partition, 40),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_topic_exception_views(items: list[TopicException]) -> list[TopicExceptionView]:
    views: list[TopicExceptionView] = []
    for item in items:
        views.append(to_topic_exception_view(item))
    return views


def sum_topic_exception_view(view: TopicExceptionView) -> float:
    parsed_discount = float(view.discount)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_discount + float(parsed_duration_minutes)


@dataclass
class TopicExceptionManager:
    """Moves topic exceptions through their life cycle and keeps a journal of what it did."""

    store: TopicExceptionStore
    validator: TopicExceptionValidator
    clock: Clock
    journal: list[str]
    engine: TopicExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicExceptionStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicExceptionStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic exception {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_topic_exception_manager(store: TopicExceptionStore, clock: Clock, flags: Registry) -> TopicExceptionManager:
    return TopicExceptionManager(
        store=store,
        validator=default_topic_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_topic_exception_engine(flags),
    )


def probe_topic_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def topic_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88957.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88957.0:
            break
        spent += amount
        accepted += 1
    return accepted


def topic_exception_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
