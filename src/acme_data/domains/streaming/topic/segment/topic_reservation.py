"""Topic reservations: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TopicReservationStatus(StrEnum):
    """Where a topic reservation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TopicReservation:
    """The record of a topic reservation and its current status."""

    code: str
    title: str
    drift: float
    score: float
    summary: str
    status: TopicReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicReservationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TopicReservationStatus) -> bool:
        match self.status:
            case TopicReservationStatus.PROPOSED:
                match next_:
                    case TopicReservationStatus.REJECTED:
                        return True
                return False
            case TopicReservationStatus.APPROVED:
                return next_ == TopicReservationStatus.REJECTED or next_ == TopicReservationStatus.WITHDRAWN
            case TopicReservationStatus.REJECTED:
                match next_:
                    case TopicReservationStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TopicReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_total(self) -> float:
        return round(self.score - self.drift, 2)

    def copy(self) -> TopicReservation:
        return TopicReservation(
            code=self.code,
            title=self.title,
            drift=self.drift,
            score=self.score,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_topic_reservation(code: str, title: str) -> TopicReservation:
    """Starts a topic reservation in status proposed."""
    return TopicReservation(
        code=code,
        title=title,
        drift=0.0,
        score=0.0,
        summary="",
        status=TopicReservationStatus.PROPOSED,
    )


class TopicReservationRule(Protocol):
    """A rule a topic reservation must pass. Check returns its problems, or none."""

    def check(self, item: TopicReservation) -> list[str]: ...


@dataclass
class TopicReservationRequiredTitleRule:
    message: str

    def check(self, item: TopicReservation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicReservationAllowedTitleRule:
    allowed: list[str]

    def check(self, item: TopicReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class TopicReservationScoreRangeRule:
    min: float
    max: float

    def check(self, item: TopicReservation) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class TopicReservationDriftRangeRule:
    min: float
    max: float

    def check(self, item: TopicReservation) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class TopicReservationValidator:
    """Runs every rule of a topic reservation."""

    rules: list[TopicReservationRule]

    def validate(self, item: TopicReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_reservation_validator() -> TopicReservationValidator:
    return TopicReservationValidator(
        rules=[TopicReservationRequiredTitleRule(message="topic reservation needs this field"), TopicReservationAllowedTitleRule(allowed=["fallback", "fallback"]), TopicReservationScoreRangeRule(min=8.6, max=3504.7), TopicReservationDriftRangeRule(min=5.5, max=3995.9)],
    )


class TopicReservationStore(Protocol):
    """Keeps topic reservations by code."""

    def find(self, code: str) -> TopicReservation | None: ...

    def save(self, item: TopicReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicReservation]: ...


@dataclass
class MemoryTopicReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicReservation]
    order: list[str]

    def find(self, code: str) -> TopicReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicReservation) -> None:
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

    def list(self) -> list[TopicReservation]:
        out: list[TopicReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_reservation_store() -> TopicReservationStore:
    return MemoryTopicReservationStore(items={}, order=[])


@dataclass
class CachedTopicReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicReservationStore
    entries: dict[str, TopicReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicReservation]:
        return self.inner.list()


def new_cached_topic_reservation_store(
    inner: MemoryTopicReservationStore,
    ttl: int,
    clock: Clock,
) -> TopicReservationStore:
    return CachedTopicReservationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicReservationQuery:
    """Selects topic reservations. Empty fields match all."""

    title: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: TopicReservation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicReservation]) -> list[TopicReservation]:
        matched: list[TopicReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_reservations(store: TopicReservationStore, query: TopicReservationQuery) -> list[TopicReservation]:
    return query.apply(store.list())


class TopicReservationModifier(Protocol):
    """One step of the topic reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicReservation, value: float) -> float: ...


@dataclass
class PercentTopicReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTopicReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleTopicReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TopicReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingTopicReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredTopicReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TopicReservationEngine:
    """Runs the topic reservation steps in order and keeps a trace of each."""

    steps: list[TopicReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TopicReservation) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[TopicReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_topic_reservation_engine() -> TopicReservationEngine:
    return TopicReservationEngine(
        steps=[PercentTopicReservationAdjuster(percent=17.5), CapTopicReservationAdjuster(cap=1997.0), TitleTopicReservationAdjuster(factors={"west": 0.81}), RoundingTopicReservationAdjuster(step=0.1), TieredTopicReservationAdjuster(bounds=[2074.0, 2295.0, 7192.0], rates=[1.13, 0.96, 1.01])],
        trace=[],
        floor=3.2,
        ceiling=59143.8,
    )


@dataclass
class TopicReservationView:
    """How screens and exports show a topic reservation."""

    code: str
    title: str
    drift: str
    score: str
    summary: str
    status_label: str


def to_topic_reservation_view(item: TopicReservation) -> TopicReservationView:
    return TopicReservationView(
        code=item.code,
        title=item.title,
        drift=format(item.drift, ".2f"),
        score=format(item.score, ".2f"),
        summary=truncate(item.summary, 80),
        status_label=f"{item.status}".upper(),
    )


def to_topic_reservation_views(items: list[TopicReservation]) -> list[TopicReservationView]:
    views: list[TopicReservationView] = []
    for item in items:
        views.append(to_topic_reservation_view(item))
    return views


def sum_topic_reservation_view(view: TopicReservationView) -> float:
    parsed_drift = float(view.drift)
    parsed_score = float(view.score)
    return parsed_drift + parsed_score


@dataclass
class TopicReservationService:
    """Moves topic reservations through their life cycle and keeps a journal of what it did."""

    store: TopicReservationStore
    validator: TopicReservationValidator
    clock: Clock
    journal: list[str]
    engine: TopicReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicReservationStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicReservationStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic reservation {code} not found")
        result = self.engine.price(item)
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


def new_topic_reservation_service(store: TopicReservationStore, clock: Clock) -> TopicReservationService:
    return TopicReservationService(
        store=store,
        validator=default_topic_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_topic_reservation_engine(),
    )


def topic_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_topic_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_topic_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
