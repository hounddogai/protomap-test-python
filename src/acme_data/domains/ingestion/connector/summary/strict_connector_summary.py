"""Strict connector summaries: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictConnectorSummaryStatus(StrEnum):
    """Where a strict connector summary is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictConnectorSummary:
    """A strict connector summary as the connector team keeps it."""

    code: str
    name: str
    ends_at: int
    ceiling: float
    window_days: int
    minimum: float
    attempts: int
    amount: float
    owner_id: str
    notes: str
    status: StrictConnectorSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictConnectorSummaryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictConnectorSummaryStatus) -> bool:
        match self.status:
            case StrictConnectorSummaryStatus.REQUESTED:
                match next_:
                    case StrictConnectorSummaryStatus.GRANTED | StrictConnectorSummaryStatus.EXPIRED:
                        return True
                return False
            case StrictConnectorSummaryStatus.GRANTED:
                match next_:
                    case StrictConnectorSummaryStatus.REVOKED | StrictConnectorSummaryStatus.EXPIRED:
                        return True
                return False
            case StrictConnectorSummaryStatus.REVOKED:
                match next_:
                    case StrictConnectorSummaryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictConnectorSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict connector summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.ends_at) + self.ceiling, 2)

    def copy(self) -> StrictConnectorSummary:
        return StrictConnectorSummary(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            ceiling=self.ceiling,
            window_days=self.window_days,
            minimum=self.minimum,
            attempts=self.attempts,
            amount=self.amount,
            owner_id=self.owner_id,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_connector_summary(code: str, name: str) -> StrictConnectorSummary:
    """Starts a strict connector summary in status requested."""
    return StrictConnectorSummary(
        code=code,
        name=name,
        ends_at=0,
        ceiling=0.0,
        window_days=0,
        minimum=0.0,
        attempts=0,
        amount=0.0,
        owner_id="",
        notes="",
        status=StrictConnectorSummaryStatus.REQUESTED,
    )


class StrictConnectorSummaryRule(Protocol):
    """A rule a strict connector summary must pass. Check returns its problems, or none."""

    def check(self, item: StrictConnectorSummary) -> list[str]: ...


@dataclass
class StrictConnectorSummaryMinimumRangeRule:
    min: float
    max: float

    def check(self, item: StrictConnectorSummary) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class StrictConnectorSummaryRequiredNameRule:
    message: str

    def check(self, item: StrictConnectorSummary) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictConnectorSummaryAllowedNotesRule:
    allowed: list[str]

    def check(self, item: StrictConnectorSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is unknown"]
        return []


@dataclass
class StrictConnectorSummaryCodeLengthRule:
    max_length: int

    def check(self, item: StrictConnectorSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictConnectorSummaryEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictConnectorSummary) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictConnectorSummaryCeilingRangeRule:
    min: float
    max: float

    def check(self, item: StrictConnectorSummary) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictConnectorSummaryValidator:
    """Runs every rule of a strict connector summary."""

    rules: list[StrictConnectorSummaryRule]

    def validate(self, item: StrictConnectorSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictConnectorSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictConnectorSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_connector_summary_validator() -> StrictConnectorSummaryValidator:
    return StrictConnectorSummaryValidator(
        rules=[StrictConnectorSummaryMinimumRangeRule(min=5.2, max=98.7), StrictConnectorSummaryRequiredNameRule(message="strict connector summary needs this field"), StrictConnectorSummaryAllowedNotesRule(allowed=["pending"]), StrictConnectorSummaryCodeLengthRule(max_length=64), StrictConnectorSummaryEndsAtRangeRule(min=32, max=80), StrictConnectorSummaryCeilingRangeRule(min=5.9, max=815.9)],
    )


class StrictConnectorSummaryStore(Protocol):
    """Keeps strict connector summaries by code."""

    def find(self, code: str) -> StrictConnectorSummary | None: ...

    def save(self, item: StrictConnectorSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictConnectorSummary]: ...


@dataclass
class MemoryStrictConnectorSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictConnectorSummary]
    order: list[str]

    def find(self, code: str) -> StrictConnectorSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictConnectorSummary) -> None:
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

    def list(self) -> list[StrictConnectorSummary]:
        out: list[StrictConnectorSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_connector_summary_store() -> StrictConnectorSummaryStore:
    return MemoryStrictConnectorSummaryStore(items={}, order=[])


@dataclass
class CachedStrictConnectorSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictConnectorSummaryStore
    entries: dict[str, StrictConnectorSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictConnectorSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictConnectorSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictConnectorSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictConnectorSummary]:
        return self.inner.list()


def new_cached_strict_connector_summary_store(
    inner: MemoryStrictConnectorSummaryStore,
    ttl: int,
    clock: Clock,
) -> StrictConnectorSummaryStore:
    return CachedStrictConnectorSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictConnectorSummaryQuery:
    """Selects strict connector summaries. Empty fields match all."""

    name: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictConnectorSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictConnectorSummary]) -> list[StrictConnectorSummary]:
        matched: list[StrictConnectorSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_connector_summaries(
    store: StrictConnectorSummaryStore,
    query: StrictConnectorSummaryQuery,
) -> list[StrictConnectorSummary]:
    return query.apply(store.list())


class StrictConnectorSummaryAdjuster(Protocol):
    """One step of the strict connector summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictConnectorSummary, value: float) -> float: ...


@dataclass
class FlaggedStrictConnectorSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictConnectorSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameStrictConnectorSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StrictConnectorSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStrictConnectorSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictConnectorSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictConnectorSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictConnectorSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumStrictConnectorSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictConnectorSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictConnectorSummaryEngine:
    """Runs the strict connector summary steps in order and keeps a trace of each."""

    steps: list[StrictConnectorSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictConnectorSummary) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictConnectorSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_connector_summary_engine(flags: Registry) -> StrictConnectorSummaryEngine:
    return StrictConnectorSummaryEngine(
        steps=[FlaggedStrictConnectorSummaryAdjuster(flags=flags, flag="strict-connector-summary-scheduled", percent=7.8), NameStrictConnectorSummaryAdjuster(factors={"south": 1.12}), PercentStrictConnectorSummaryAdjuster(percent=0.8), CapStrictConnectorSummaryAdjuster(cap=37424.0), MinimumStrictConnectorSummaryAdjuster(minimum=9.2)],
        trace=[],
        floor=4.8,
        ceiling=25683.8,
    )


def merge_strict_connector_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_strict_connector_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-connector-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
