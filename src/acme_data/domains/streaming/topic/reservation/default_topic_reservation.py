"""Default topic reservations: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultTopicReservationStatus(StrEnum):
    """Where a default topic reservation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultTopicReservation:
    """The record of a default topic reservation and its current status."""

    code: str
    name: str
    updated_at: int
    locale: str
    channel: str
    quantity: int
    weight: float
    status: DefaultTopicReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultTopicReservationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultTopicReservationStatus) -> bool:
        match self.status:
            case DefaultTopicReservationStatus.PROPOSED:
                match next_:
                    case DefaultTopicReservationStatus.REJECTED | DefaultTopicReservationStatus.WITHDRAWN:
                        return True
                return False
            case DefaultTopicReservationStatus.APPROVED:
                return next_ == DefaultTopicReservationStatus.REJECTED or next_ == DefaultTopicReservationStatus.WITHDRAWN
            case DefaultTopicReservationStatus.REJECTED:
                return next_ == DefaultTopicReservationStatus.WITHDRAWN
        return False

    def move_to(self, next_: DefaultTopicReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default topic reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'default topic reservation'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.updated_at) - self.weight, 2)

    def copy(self) -> DefaultTopicReservation:
        return DefaultTopicReservation(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            locale=self.locale,
            channel=self.channel,
            quantity=self.quantity,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_default_topic_reservation(code: str, name: str) -> DefaultTopicReservation:
    """Starts a default topic reservation in status proposed."""
    return DefaultTopicReservation(
        code=code,
        name=name,
        updated_at=0,
        locale="",
        channel="",
        quantity=0,
        weight=0.0,
        status=DefaultTopicReservationStatus.PROPOSED,
    )


class DefaultTopicReservationRule(Protocol):
    """A rule a default topic reservation must pass. Check returns its problems, or none."""

    def check(self, item: DefaultTopicReservation) -> list[str]: ...


@dataclass
class DefaultTopicReservationCodePrefixRule:
    prefix: str

    def check(self, item: DefaultTopicReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultTopicReservationRequiredChannelRule:
    message: str

    def check(self, item: DefaultTopicReservation) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTopicReservationQuantityRangeRule:
    min: int
    max: int

    def check(self, item: DefaultTopicReservation) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class DefaultTopicReservationRequiredCodeRule:
    message: str

    def check(self, item: DefaultTopicReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTopicReservationValidator:
    """Runs every rule of a default topic reservation."""

    rules: list[DefaultTopicReservationRule]

    def validate(self, item: DefaultTopicReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultTopicReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultTopicReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_topic_reservation_validator() -> DefaultTopicReservationValidator:
    return DefaultTopicReservationValidator(
        rules=[DefaultTopicReservationCodePrefixRule(prefix="Q"), DefaultTopicReservationRequiredChannelRule(message="default topic reservation needs an entry"), DefaultTopicReservationQuantityRangeRule(min=80, max=1000), DefaultTopicReservationRequiredCodeRule(message="default topic reservation needs an entry")],
    )


class DefaultTopicReservationStore(Protocol):
    """Keeps default topic reservations by code."""

    def find(self, code: str) -> DefaultTopicReservation | None: ...

    def save(self, item: DefaultTopicReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultTopicReservation]: ...


@dataclass
class MemoryDefaultTopicReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultTopicReservation]
    order: list[str]

    def find(self, code: str) -> DefaultTopicReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultTopicReservation) -> None:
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

    def list(self) -> list[DefaultTopicReservation]:
        out: list[DefaultTopicReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_topic_reservation_store() -> DefaultTopicReservationStore:
    return MemoryDefaultTopicReservationStore(items={}, order=[])


@dataclass
class CachedDefaultTopicReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultTopicReservationStore
    entries: dict[str, DefaultTopicReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultTopicReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultTopicReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultTopicReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultTopicReservation]:
        return self.inner.list()


def new_cached_default_topic_reservation_store(
    inner: MemoryDefaultTopicReservationStore,
    ttl: int,
    clock: Clock,
) -> DefaultTopicReservationStore:
    return CachedDefaultTopicReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultTopicReservationQuery:
    """Selects default topic reservations. Empty fields match all."""

    locale: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultTopicReservation) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultTopicReservation]) -> list[DefaultTopicReservation]:
        matched: list[DefaultTopicReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_topic_reservations(
    store: DefaultTopicReservationStore,
    query: DefaultTopicReservationQuery,
) -> list[DefaultTopicReservation]:
    return query.apply(store.list())


class DefaultTopicReservationAdjuster(Protocol):
    """One step of the default topic reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultTopicReservation, value: float) -> float: ...


@dataclass
class RoundingDefaultTopicReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultTopicReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDefaultTopicReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultTopicReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultTopicReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultTopicReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDefaultTopicReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultTopicReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultTopicReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultTopicReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultTopicReservationEngine:
    """Runs the default topic reservation steps in order and keeps a trace of each."""

    steps: list[DefaultTopicReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultTopicReservation) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultTopicReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_topic_reservation_engine(flags: Registry) -> DefaultTopicReservationEngine:
    return DefaultTopicReservationEngine(
        steps=[RoundingDefaultTopicReservationAdjuster(step=1.0), FlaggedDefaultTopicReservationAdjuster(flags=flags, flag="default-topic-reservation-default", percent=2.5), TieredDefaultTopicReservationAdjuster(bounds=[567.0, 827.0, 9009.0, 9987.0], rates=[0.89, 1.2, 1.14, 1.16]), MinimumDefaultTopicReservationAdjuster(minimum=18.6), PercentDefaultTopicReservationAdjuster(percent=-21.4)],
        trace=[],
        floor=1.8,
        ceiling=14408.8,
    )


def classify_default_topic_reservation(score: float) -> str:
    """Names the band a default topic reservation score falls in."""
    if score < 31.9:
        return "elevated"
    if score < 61.0:
        return "medium"
    return "low"


def default_topic_reservation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def default_topic_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_default_topic_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-topic-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
