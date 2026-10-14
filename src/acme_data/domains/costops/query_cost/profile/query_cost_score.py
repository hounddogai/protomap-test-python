"""Query cost scores: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class QueryCostScoreStatus(StrEnum):
    """Where a query cost score is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QueryCostScore:
    """The record of a query cost score and its current status."""

    code: str
    name: str
    channel: str
    drift: float
    threshold: float
    cost: float
    margin: float
    phone: str
    attempts: int
    expires_at: int
    duration_minutes: int
    status: QueryCostScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostScoreStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QueryCostScoreStatus) -> bool:
        match self.status:
            case QueryCostScoreStatus.REQUESTED:
                return next_ == QueryCostScoreStatus.REVOKED or next_ == QueryCostScoreStatus.EXPIRED
            case QueryCostScoreStatus.GRANTED:
                return next_ == QueryCostScoreStatus.REVOKED or next_ == QueryCostScoreStatus.EXPIRED
            case QueryCostScoreStatus.REVOKED:
                match next_:
                    case QueryCostScoreStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_load(self) -> float:
        return round(float(self.duration_minutes) * float(self.attempts), 2)

    def copy(self) -> QueryCostScore:
        return QueryCostScore(
            code=self.code,
            name=self.name,
            channel=self.channel,
            drift=self.drift,
            threshold=self.threshold,
            cost=self.cost,
            margin=self.margin,
            phone=self.phone,
            attempts=self.attempts,
            expires_at=self.expires_at,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_query_cost_score(code: str, name: str) -> QueryCostScore:
    """Starts a query cost score in status requested."""
    return QueryCostScore(
        code=code,
        name=name,
        channel="",
        drift=0.0,
        threshold=0.0,
        cost=0.0,
        margin=0.0,
        phone="",
        attempts=0,
        expires_at=0,
        duration_minutes=0,
        status=QueryCostScoreStatus.REQUESTED,
    )


class QueryCostScoreRule(Protocol):
    """A rule a query cost score must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostScore) -> list[str]: ...


@dataclass
class QueryCostScorePhoneLengthRule:
    max_length: int

    def check(self, item: QueryCostScore) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostScoreRequiredNameRule:
    message: str

    def check(self, item: QueryCostScore) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostScoreCostRangeRule:
    min: float
    max: float

    def check(self, item: QueryCostScore) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostScoreCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostScoreChannelLengthRule:
    max_length: int

    def check(self, item: QueryCostScore) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostScoreValidator:
    """Runs every rule of a query cost score."""

    rules: list[QueryCostScoreRule]

    def validate(self, item: QueryCostScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_score_validator() -> QueryCostScoreValidator:
    return QueryCostScoreValidator(
        rules=[QueryCostScorePhoneLengthRule(max_length=86400), QueryCostScoreRequiredNameRule(message="query cost score needs a value"), QueryCostScoreCostRangeRule(min=8.0, max=1500.8), QueryCostScoreCodeLengthRule(max_length=120), QueryCostScoreChannelLengthRule(max_length=1000)],
    )


class QueryCostScoreStore(Protocol):
    """Keeps query cost scores by code."""

    def find(self, code: str) -> QueryCostScore | None: ...

    def save(self, item: QueryCostScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostScore]: ...


@dataclass
class MemoryQueryCostScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostScore]
    order: list[str]

    def find(self, code: str) -> QueryCostScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostScore) -> None:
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

    def list(self) -> list[QueryCostScore]:
        out: list[QueryCostScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_score_store() -> QueryCostScoreStore:
    return MemoryQueryCostScoreStore(items={}, order=[])


@dataclass
class CachedQueryCostScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostScoreStore
    entries: dict[str, QueryCostScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostScore]:
        return self.inner.list()


def new_cached_query_cost_score_store(
    inner: MemoryQueryCostScoreStore,
    ttl: int,
    clock: Clock,
) -> QueryCostScoreStore:
    return CachedQueryCostScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostScoreQuery:
    """Selects query cost scores. Empty fields match all."""

    channel: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostScore) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostScore]) -> list[QueryCostScore]:
        matched: list[QueryCostScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_scores(store: QueryCostScoreStore, query: QueryCostScoreQuery) -> list[QueryCostScore]:
    return query.apply(store.list())


class QueryCostScoreModifier(Protocol):
    """One step of the query cost score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostScore, value: float) -> float: ...


@dataclass
class ChannelQueryCostScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: QueryCostScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingQueryCostScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryCostScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentQueryCostScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryCostScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryCostScoreEngine:
    """Runs the query cost score steps in order and keeps a trace of each."""

    steps: list[QueryCostScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QueryCostScore) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryCostScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_query_cost_score_engine() -> QueryCostScoreEngine:
    return QueryCostScoreEngine(
        steps=[ChannelQueryCostScoreAdjuster(factors={"retail": 1.1, "north": 0.79, "west": 1.26}), RoundingQueryCostScoreAdjuster(step=0.5), PercentQueryCostScoreAdjuster(percent=-12.0)],
        trace=[],
        floor=2.6,
        ceiling=2312.8,
    )


@dataclass
class QueryCostScoreView:
    """How screens and exports show a query cost score."""

    code_text: str
    name_text: str
    channel: str
    drift: str
    threshold_text: str
    cost: str
    margin_text: str
    phone: str
    attempts: str
    expires_at: str
    duration_minutes: str
    status_label: str


def to_query_cost_score_view(item: QueryCostScore) -> QueryCostScoreView:
    return QueryCostScoreView(
        code_text=truncate(item.code, 80),
        name_text=item.name,
        channel=truncate(item.channel, 64),
        drift=format(item.drift, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        cost=format(item.cost, ".2f"),
        margin_text=format(item.margin, ".2f"),
        phone=truncate(item.phone, 80),
        attempts=str(item.attempts),
        expires_at=str(item.expires_at),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_score_views(items: list[QueryCostScore]) -> list[QueryCostScoreView]:
    views: list[QueryCostScoreView] = []
    for item in items:
        views.append(to_query_cost_score_view(item))
    return views


def sum_query_cost_score_view(view: QueryCostScoreView) -> float:
    parsed_drift = float(view.drift)
    parsed_threshold = float(view.threshold_text)
    parsed_cost = float(view.cost)
    return parsed_drift + parsed_threshold + parsed_cost


@dataclass
class QueryCostScoreCoordinator:
    """Moves query cost scores through their life cycle and keeps a journal of what it did."""

    store: QueryCostScoreStore
    validator: QueryCostScoreValidator
    clock: Clock
    journal: list[str]
    engine: QueryCostScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost score {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostScoreStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostScoreStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost score {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_query_cost_score_coordinator(store: QueryCostScoreStore, clock: Clock) -> QueryCostScoreCoordinator:
    return QueryCostScoreCoordinator(
        store=store,
        validator=default_query_cost_score_validator(),
        clock=clock,
        journal=[],
        engine=default_query_cost_score_engine(),
    )


def query_cost_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classify_query_cost_score(score: float) -> str:
    """Names the band a query cost score score falls in."""
    if score < 9.0:
        return "high"
    if score < 21.7:
        return "low"
    if score < 67.1:
        return "watch"
    if score < 68.2:
        return "ok"
    return "minimal"


def probe_query_cost_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
