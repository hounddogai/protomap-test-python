"""Primary audit plans: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PrimaryAuditPlanStatus(StrEnum):
    """Where a primary audit plan is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryAuditPlan:
    """A primary audit plan as the audit team keeps it."""

    code: str
    name: str
    weight: float
    summary: str
    updated_at: int
    score: float
    channel: str
    status: PrimaryAuditPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryAuditPlanStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryAuditPlanStatus) -> bool:
        match self.status:
            case PrimaryAuditPlanStatus.NEW:
                match next_:
                    case PrimaryAuditPlanStatus.QUEUED:
                        return True
                return False
            case PrimaryAuditPlanStatus.QUEUED:
                match next_:
                    case PrimaryAuditPlanStatus.DONE | PrimaryAuditPlanStatus.FAILED:
                        return True
                return False
            case PrimaryAuditPlanStatus.RUNNING:
                match next_:
                    case PrimaryAuditPlanStatus.DONE | PrimaryAuditPlanStatus.FAILED:
                        return True
                return False
            case PrimaryAuditPlanStatus.DONE:
                match next_:
                    case PrimaryAuditPlanStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryAuditPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary audit plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_value(self) -> float:
        return round(self.score * float(self.updated_at), 2)

    def copy(self) -> PrimaryAuditPlan:
        return PrimaryAuditPlan(
            code=self.code,
            name=self.name,
            weight=self.weight,
            summary=self.summary,
            updated_at=self.updated_at,
            score=self.score,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_primary_audit_plan(code: str, name: str) -> PrimaryAuditPlan:
    """Starts a primary audit plan in status new."""
    return PrimaryAuditPlan(
        code=code,
        name=name,
        weight=0.0,
        summary="",
        updated_at=0,
        score=0.0,
        channel="",
        status=PrimaryAuditPlanStatus.NEW,
    )


class PrimaryAuditPlanRule(Protocol):
    """A rule a primary audit plan must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryAuditPlan) -> list[str]: ...


@dataclass
class PrimaryAuditPlanCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryAuditPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAuditPlanWeightRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryAuditPlan) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryAuditPlanRequiredCodeRule:
    message: str

    def check(self, item: PrimaryAuditPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryAuditPlanRequiredNameRule:
    message: str

    def check(self, item: PrimaryAuditPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryAuditPlanCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryAuditPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryAuditPlanRequiredChannelRule:
    message: str

    def check(self, item: PrimaryAuditPlan) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryAuditPlanValidator:
    """Runs every rule of a primary audit plan."""

    rules: list[PrimaryAuditPlanRule]

    def validate(self, item: PrimaryAuditPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryAuditPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryAuditPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_audit_plan_validator() -> PrimaryAuditPlanValidator:
    return PrimaryAuditPlanValidator(
        rules=[PrimaryAuditPlanCodeLengthRule(max_length=80), PrimaryAuditPlanWeightRangeRule(min=4.3, max=230.7), PrimaryAuditPlanRequiredCodeRule(message="primary audit plan needs an entry"), PrimaryAuditPlanRequiredNameRule(message="primary audit plan needs a value"), PrimaryAuditPlanCodePrefixRule(prefix="OPS"), PrimaryAuditPlanRequiredChannelRule(message="primary audit plan needs an entry")],
    )


class PrimaryAuditPlanStore(Protocol):
    """Keeps primary audit plans by code."""

    def find(self, code: str) -> PrimaryAuditPlan | None: ...

    def save(self, item: PrimaryAuditPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryAuditPlan]: ...


@dataclass
class MemoryPrimaryAuditPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryAuditPlan]
    order: list[str]

    def find(self, code: str) -> PrimaryAuditPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryAuditPlan) -> None:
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

    def list(self) -> list[PrimaryAuditPlan]:
        out: list[PrimaryAuditPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_audit_plan_store() -> PrimaryAuditPlanStore:
    return MemoryPrimaryAuditPlanStore(items={}, order=[])


@dataclass
class CachedPrimaryAuditPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryAuditPlanStore
    entries: dict[str, PrimaryAuditPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryAuditPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryAuditPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryAuditPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryAuditPlan]:
        return self.inner.list()


def new_cached_primary_audit_plan_store(
    inner: MemoryPrimaryAuditPlanStore,
    ttl: int,
    clock: Clock,
) -> PrimaryAuditPlanStore:
    return CachedPrimaryAuditPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PrimaryAuditPlanQuery:
    """Selects primary audit plans. Empty fields match all."""

    channel: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryAuditPlan) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryAuditPlan]) -> list[PrimaryAuditPlan]:
        matched: list[PrimaryAuditPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_audit_plans(store: PrimaryAuditPlanStore, query: PrimaryAuditPlanQuery) -> list[PrimaryAuditPlan]:
    return query.apply(store.list())


class PrimaryAuditPlanModifier(Protocol):
    """One step of the primary audit plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryAuditPlan, value: float) -> float: ...


@dataclass
class ChannelPrimaryAuditPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: PrimaryAuditPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryAuditPlanUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: PrimaryAuditPlan, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class RoundingPrimaryAuditPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryAuditPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryAuditPlanEngine:
    """Runs the primary audit plan steps in order and keeps a trace of each."""

    steps: list[PrimaryAuditPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryAuditPlan) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[PrimaryAuditPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_audit_plan_engine() -> PrimaryAuditPlanEngine:
    return PrimaryAuditPlanEngine(
        steps=[ChannelPrimaryAuditPlanAdjuster(factors={"south": 1.34, "online": 0.72}), PrimaryAuditPlanUpdatedAtOffsetAdjuster(weight=1.69), RoundingPrimaryAuditPlanAdjuster(step=0.1)],
        trace=[],
        floor=0.1,
        ceiling=17317.0,
    )


def normalize_primary_audit_plan_code(code: str) -> str:
    """Puts a primary audit plan code in its canonical PAP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PAP-"):
        return clean
    return f"PAP-{clean.replace(' ', '-')}"


def primary_audit_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19083.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19083.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_primary_audit_plan(score: float) -> str:
    """Names the band a primary audit plan score falls in."""
    if score < 25.5:
        return "high"
    if score < 34.2:
        return "critical"
    return "minimal"
