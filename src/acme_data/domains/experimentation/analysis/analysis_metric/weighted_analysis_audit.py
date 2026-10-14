"""Weighted analysis audits: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedAnalysisAuditStatus(StrEnum):
    """Where a weighted analysis audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedAnalysisAudit:
    """A weighted analysis audit. Its code is unique within a tenant."""

    code: str
    name: str
    quantity: int
    description: str
    score: float
    status: WeightedAnalysisAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedAnalysisAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedAnalysisAuditStatus) -> bool:
        match self.status:
            case WeightedAnalysisAuditStatus.PROPOSED:
                return next_ == WeightedAnalysisAuditStatus.WITHDRAWN
            case WeightedAnalysisAuditStatus.APPROVED:
                match next_:
                    case WeightedAnalysisAuditStatus.WITHDRAWN:
                        return True
                return False
            case WeightedAnalysisAuditStatus.REJECTED:
                return next_ == WeightedAnalysisAuditStatus.WITHDRAWN
        return False

    def move_to(self, next_: WeightedAnalysisAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted analysis audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted analysis audit'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.score * float(self.quantity), 2)

    def copy(self) -> WeightedAnalysisAudit:
        return WeightedAnalysisAudit(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            description=self.description,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_analysis_audit(code: str, name: str) -> WeightedAnalysisAudit:
    """Starts a weighted analysis audit in status proposed."""
    return WeightedAnalysisAudit(
        code=code,
        name=name,
        quantity=0,
        description="",
        score=0.0,
        status=WeightedAnalysisAuditStatus.PROPOSED,
    )


class WeightedAnalysisAuditRule(Protocol):
    """A rule a weighted analysis audit must pass. Check returns its problems, or none."""

    def check(self, item: WeightedAnalysisAudit) -> list[str]: ...


@dataclass
class WeightedAnalysisAuditScoreRangeRule:
    min: float
    max: float

    def check(self, item: WeightedAnalysisAudit) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedAnalysisAuditRequiredNameRule:
    message: str

    def check(self, item: WeightedAnalysisAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAnalysisAuditDescriptionLengthRule:
    max_length: int

    def check(self, item: WeightedAnalysisAudit) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedAnalysisAuditRequiredDescriptionRule:
    message: str

    def check(self, item: WeightedAnalysisAudit) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAnalysisAuditCodeLengthRule:
    max_length: int

    def check(self, item: WeightedAnalysisAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedAnalysisAuditQuantityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedAnalysisAudit) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedAnalysisAuditValidator:
    """Runs every rule of a weighted analysis audit."""

    rules: list[WeightedAnalysisAuditRule]

    def validate(self, item: WeightedAnalysisAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedAnalysisAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedAnalysisAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_analysis_audit_validator() -> WeightedAnalysisAuditValidator:
    return WeightedAnalysisAuditValidator(
        rules=[WeightedAnalysisAuditScoreRangeRule(min=2.1, max=2042.8), WeightedAnalysisAuditRequiredNameRule(message="weighted analysis audit needs a value"), WeightedAnalysisAuditDescriptionLengthRule(max_length=3600), WeightedAnalysisAuditRequiredDescriptionRule(message="weighted analysis audit needs a value"), WeightedAnalysisAuditCodeLengthRule(max_length=80), WeightedAnalysisAuditQuantityRangeRule(min=32, max=3600)],
    )


class WeightedAnalysisAuditStore(Protocol):
    """Keeps weighted analysis audits by code."""

    def find(self, code: str) -> WeightedAnalysisAudit | None: ...

    def save(self, item: WeightedAnalysisAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedAnalysisAudit]: ...


@dataclass
class MemoryWeightedAnalysisAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedAnalysisAudit]
    order: list[str]

    def find(self, code: str) -> WeightedAnalysisAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedAnalysisAudit) -> None:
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

    def list(self) -> list[WeightedAnalysisAudit]:
        out: list[WeightedAnalysisAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_analysis_audit_store() -> WeightedAnalysisAuditStore:
    return MemoryWeightedAnalysisAuditStore(items={}, order=[])


@dataclass
class CachedWeightedAnalysisAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedAnalysisAuditStore
    entries: dict[str, WeightedAnalysisAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedAnalysisAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedAnalysisAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedAnalysisAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedAnalysisAudit]:
        return self.inner.list()


def new_cached_weighted_analysis_audit_store(
    inner: MemoryWeightedAnalysisAuditStore,
    ttl: int,
    clock: Clock,
) -> WeightedAnalysisAuditStore:
    return CachedWeightedAnalysisAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedAnalysisAuditQuery:
    """Selects weighted analysis audits. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedAnalysisAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedAnalysisAudit]) -> list[WeightedAnalysisAudit]:
        matched: list[WeightedAnalysisAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_analysis_audits(
    store: WeightedAnalysisAuditStore,
    query: WeightedAnalysisAuditQuery,
) -> list[WeightedAnalysisAudit]:
    return query.apply(store.list())


class WeightedAnalysisAuditStep(Protocol):
    """One step of the weighted analysis audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedAnalysisAudit, value: float) -> float: ...


@dataclass
class MinimumWeightedAnalysisAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedAnalysisAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapWeightedAnalysisAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedAnalysisAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedAnalysisAuditQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: WeightedAnalysisAudit, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class PercentWeightedAnalysisAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedAnalysisAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedAnalysisAuditEngine:
    """Runs the weighted analysis audit steps in order and keeps a trace of each."""

    steps: list[WeightedAnalysisAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedAnalysisAudit) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[WeightedAnalysisAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_analysis_audit_engine() -> WeightedAnalysisAuditEngine:
    return WeightedAnalysisAuditEngine(
        steps=[MinimumWeightedAnalysisAuditAdjuster(minimum=17.5), CapWeightedAnalysisAuditAdjuster(cap=19833.0), WeightedAnalysisAuditQuantityOffsetAdjuster(weight=0.82), PercentWeightedAnalysisAuditAdjuster(percent=-4.8)],
        trace=[],
        floor=0.8,
        ceiling=60717.3,
    )


def probe_weighted_analysis_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-analysis-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_analysis_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def weighted_analysis_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57106.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57106.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_analysis_audit_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
