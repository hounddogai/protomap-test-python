"""Query plan digests: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class QueryPlanDigestStatus(StrEnum):
    """Where a query plan digest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class QueryPlanDigest:
    """One query plan digest, with what the planners need to act on it."""

    code: str
    name: str
    starts_at: int
    ratio: float
    watermark: int
    status: QueryPlanDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanDigestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanDigestStatus) -> bool:
        match self.status:
            case QueryPlanDigestStatus.IDLE:
                match next_:
                    case QueryPlanDigestStatus.WARMING:
                        return True
                return False
            case QueryPlanDigestStatus.WARMING:
                return next_ == QueryPlanDigestStatus.DRAINING
            case QueryPlanDigestStatus.READY:
                return next_ == QueryPlanDigestStatus.DRAINING or next_ == QueryPlanDigestStatus.STOPPED
            case QueryPlanDigestStatus.DRAINING:
                return next_ == QueryPlanDigestStatus.STOPPED
        return False

    def move_to(self, next_: QueryPlanDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_total(self) -> float:
        return round(self.ratio * float(self.starts_at), 2)

    def copy(self) -> QueryPlanDigest:
        return QueryPlanDigest(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            ratio=self.ratio,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_query_plan_digest(code: str, name: str) -> QueryPlanDigest:
    """Starts a query plan digest in status idle."""
    return QueryPlanDigest(
        code=code,
        name=name,
        starts_at=0,
        ratio=0.0,
        watermark=0,
        status=QueryPlanDigestStatus.IDLE,
    )


class QueryPlanDigestRule(Protocol):
    """A rule a query plan digest must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanDigest) -> list[str]: ...


@dataclass
class QueryPlanDigestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QueryPlanDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class QueryPlanDigestRequiredNameRule:
    message: str

    def check(self, item: QueryPlanDigest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanDigestCodePrefixRule:
    prefix: str

    def check(self, item: QueryPlanDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryPlanDigestValidator:
    """Runs every rule of a query plan digest."""

    rules: list[QueryPlanDigestRule]

    def validate(self, item: QueryPlanDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_digest_validator() -> QueryPlanDigestValidator:
    return QueryPlanDigestValidator(
        rules=[QueryPlanDigestAllowedCodeRule(allowed=["tiered", "fallback"]), QueryPlanDigestRequiredNameRule(message="query plan digest needs this field"), QueryPlanDigestCodePrefixRule(prefix="REF")],
    )


class QueryPlanDigestStore(Protocol):
    """Keeps query plan digests by code."""

    def find(self, code: str) -> QueryPlanDigest | None: ...

    def save(self, item: QueryPlanDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanDigest]: ...


@dataclass
class MemoryQueryPlanDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanDigest]
    order: list[str]

    def find(self, code: str) -> QueryPlanDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanDigest) -> None:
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

    def list(self) -> list[QueryPlanDigest]:
        out: list[QueryPlanDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_digest_store() -> QueryPlanDigestStore:
    return MemoryQueryPlanDigestStore(items={}, order=[])


@dataclass
class CachedQueryPlanDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanDigestStore
    entries: dict[str, QueryPlanDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanDigest]:
        return self.inner.list()


def new_cached_query_plan_digest_store(
    inner: MemoryQueryPlanDigestStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanDigestStore:
    return CachedQueryPlanDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanDigestQuery:
    """Selects query plan digests. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanDigest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanDigest]) -> list[QueryPlanDigest]:
        matched: list[QueryPlanDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_digests(store: QueryPlanDigestStore, query: QueryPlanDigestQuery) -> list[QueryPlanDigest]:
    return query.apply(store.list())


class QueryPlanDigestFactor(Protocol):
    """One step of the query plan digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanDigest, value: float) -> float: ...


@dataclass
class PercentQueryPlanDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapQueryPlanDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameQueryPlanDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: QueryPlanDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingQueryPlanDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class QueryPlanDigestEngine:
    """Runs the query plan digest steps in order and keeps a trace of each."""

    steps: list[QueryPlanDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QueryPlanDigest) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[QueryPlanDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_query_plan_digest_engine() -> QueryPlanDigestEngine:
    return QueryPlanDigestEngine(
        steps=[PercentQueryPlanDigestAdjuster(percent=19.8), CapQueryPlanDigestAdjuster(cap=12144.0), NameQueryPlanDigestAdjuster(factors={"west": 0.7, "south": 1.21, "online": 0.74}), RoundingQueryPlanDigestAdjuster(step=1.0)],
        trace=[],
        floor=1.0,
        ceiling=78912.0,
    )


@dataclass
class QueryPlanDigestView:
    """How screens and exports show a query plan digest."""

    code: str
    name: str
    starts_at: str
    ratio: str
    watermark_text: str
    status_label: str


def to_query_plan_digest_view(item: QueryPlanDigest) -> QueryPlanDigestView:
    return QueryPlanDigestView(
        code=item.code,
        name=item.name,
        starts_at=str(item.starts_at),
        ratio=format(item.ratio, ".2f"),
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_digest_views(items: list[QueryPlanDigest]) -> list[QueryPlanDigestView]:
    views: list[QueryPlanDigestView] = []
    for item in items:
        views.append(to_query_plan_digest_view(item))
    return views


def sum_query_plan_digest_view(view: QueryPlanDigestView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_ratio = float(view.ratio)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_starts_at) + parsed_ratio + float(parsed_watermark)


@dataclass
class QueryPlanDigestService:
    """Moves query plan digests through their life cycle and keeps a journal of what it did."""

    store: QueryPlanDigestStore
    validator: QueryPlanDigestValidator
    clock: Clock
    journal: list[str]
    engine: QueryPlanDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanDigestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanDigestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan digest {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_query_plan_digest_service(store: QueryPlanDigestStore, clock: Clock) -> QueryPlanDigestService:
    return QueryPlanDigestService(
        store=store,
        validator=default_query_plan_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_query_plan_digest_engine(),
    )


def query_plan_digest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_query_plan_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-plan-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_query_plan_digest(score: float) -> str:
    """Names the band a query plan digest score falls in."""
    if score < 8.6:
        return "ok"
    if score < 24.9:
        return "low"
    if score < 72.5:
        return "elevated"
    if score < 99.5:
        return "minimal"
    return "watch"


def query_plan_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17736.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17736.0:
            break
        spent += amount
        accepted += 1
    return accepted
