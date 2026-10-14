"""Adaptive audit scores: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveAuditScoreStatus(StrEnum):
    """Where a adaptive audit score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveAuditScore:
    """The record of a adaptive audit score and its current status."""

    code: str
    name: str
    visible: bool
    approved: bool
    owner_team: str
    column: str
    weight: float
    status: AdaptiveAuditScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveAuditScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveAuditScoreStatus) -> bool:
        match self.status:
            case AdaptiveAuditScoreStatus.DRAFT:
                match next_:
                    case AdaptiveAuditScoreStatus.SUSPENDED | AdaptiveAuditScoreStatus.CLOSED:
                        return True
                return False
            case AdaptiveAuditScoreStatus.PENDING:
                match next_:
                    case AdaptiveAuditScoreStatus.ACTIVE:
                        return True
                return False
            case AdaptiveAuditScoreStatus.ACTIVE:
                match next_:
                    case AdaptiveAuditScoreStatus.CLOSED:
                        return True
                return False
            case AdaptiveAuditScoreStatus.SUSPENDED:
                return next_ == AdaptiveAuditScoreStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveAuditScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive audit score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> AdaptiveAuditScore:
        return AdaptiveAuditScore(
            code=self.code,
            name=self.name,
            visible=self.visible,
            approved=self.approved,
            owner_team=self.owner_team,
            column=self.column,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_audit_score(code: str, name: str) -> AdaptiveAuditScore:
    """Starts a adaptive audit score in status draft."""
    return AdaptiveAuditScore(
        code=code,
        name=name,
        visible=False,
        approved=False,
        owner_team="",
        column="",
        weight=0.0,
        status=AdaptiveAuditScoreStatus.DRAFT,
    )


class AdaptiveAuditScoreRule(Protocol):
    """A rule a adaptive audit score must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveAuditScore) -> list[str]: ...


@dataclass
class AdaptiveAuditScoreColumnLengthRule:
    max_length: int

    def check(self, item: AdaptiveAuditScore) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveAuditScoreRequiredNameRule:
    message: str

    def check(self, item: AdaptiveAuditScore) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveAuditScoreRequiredColumnRule:
    message: str

    def check(self, item: AdaptiveAuditScore) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveAuditScoreNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveAuditScore) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveAuditScoreValidator:
    """Runs every rule of a adaptive audit score."""

    rules: list[AdaptiveAuditScoreRule]

    def validate(self, item: AdaptiveAuditScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveAuditScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveAuditScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_audit_score_validator() -> AdaptiveAuditScoreValidator:
    return AdaptiveAuditScoreValidator(
        rules=[AdaptiveAuditScoreColumnLengthRule(max_length=64), AdaptiveAuditScoreRequiredNameRule(message="adaptive audit score needs a value"), AdaptiveAuditScoreRequiredColumnRule(message="adaptive audit score needs an entry"), AdaptiveAuditScoreNameLengthRule(max_length=80)],
    )


class AdaptiveAuditScoreStore(Protocol):
    """Keeps adaptive audit scores by code."""

    def find(self, code: str) -> AdaptiveAuditScore | None: ...

    def save(self, item: AdaptiveAuditScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveAuditScore]: ...


@dataclass
class MemoryAdaptiveAuditScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveAuditScore]
    order: list[str]

    def find(self, code: str) -> AdaptiveAuditScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveAuditScore) -> None:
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

    def list(self) -> list[AdaptiveAuditScore]:
        out: list[AdaptiveAuditScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_audit_score_store() -> AdaptiveAuditScoreStore:
    return MemoryAdaptiveAuditScoreStore(items={}, order=[])


@dataclass
class CachedAdaptiveAuditScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveAuditScoreStore
    entries: dict[str, AdaptiveAuditScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveAuditScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveAuditScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveAuditScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveAuditScore]:
        return self.inner.list()


def new_cached_adaptive_audit_score_store(
    inner: MemoryAdaptiveAuditScoreStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveAuditScoreStore:
    return CachedAdaptiveAuditScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveAuditScoreQuery:
    """Selects adaptive audit scores. Empty fields match all."""

    owner_team: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveAuditScore) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveAuditScore]) -> list[AdaptiveAuditScore]:
        matched: list[AdaptiveAuditScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_audit_scores(
    store: AdaptiveAuditScoreStore,
    query: AdaptiveAuditScoreQuery,
) -> list[AdaptiveAuditScore]:
    return query.apply(store.list())


class AdaptiveAuditScoreFactor(Protocol):
    """One step of the adaptive audit score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveAuditScore, value: float) -> float: ...


@dataclass
class CapAdaptiveAuditScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveAuditScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAdaptiveAuditScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveAuditScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumAdaptiveAuditScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveAuditScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAdaptiveAuditScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveAuditScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveAuditScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveAuditScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamAdaptiveAuditScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: AdaptiveAuditScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveAuditScoreEngine:
    """Runs the adaptive audit score steps in order and keeps a trace of each."""

    steps: list[AdaptiveAuditScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveAuditScore) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveAuditScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_audit_score_engine() -> AdaptiveAuditScoreEngine:
    return AdaptiveAuditScoreEngine(
        steps=[CapAdaptiveAuditScoreAdjuster(cap=14099.0), TieredAdaptiveAuditScoreAdjuster(bounds=[6259.0, 6537.0], rates=[0.98, 0.97]), MinimumAdaptiveAuditScoreAdjuster(minimum=28.1), PercentAdaptiveAuditScoreAdjuster(percent=-18.5), RoundingAdaptiveAuditScoreAdjuster(step=0.05), OwnerTeamAdaptiveAuditScoreAdjuster(factors={"east": 0.91, "west": 1.13})],
        trace=[],
        floor=1.2,
        ceiling=61903.9,
    )


def adaptive_audit_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1949.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1949.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_adaptive_audit_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-audit-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_audit_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
