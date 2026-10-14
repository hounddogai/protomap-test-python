"""Fallback rule set audits: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class FallbackRuleSetAuditStatus(StrEnum):
    """Where a fallback rule set audit is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackRuleSetAudit:
    """One fallback rule set audit, with what the planners need to act on it."""

    code: str
    title: str
    capacity: int
    grace_days: int
    attributes: dict[str, str]
    row_count: int
    status: FallbackRuleSetAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackRuleSetAuditStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackRuleSetAuditStatus) -> bool:
        match self.status:
            case FallbackRuleSetAuditStatus.OPEN:
                match next_:
                    case FallbackRuleSetAuditStatus.RESOLVED:
                        return True
                return False
            case FallbackRuleSetAuditStatus.IN_REVIEW:
                match next_:
                    case FallbackRuleSetAuditStatus.ARCHIVED:
                        return True
                return False
            case FallbackRuleSetAuditStatus.RESOLVED:
                return next_ == FallbackRuleSetAuditStatus.ARCHIVED
            case FallbackRuleSetAuditStatus.REOPENED:
                return next_ == FallbackRuleSetAuditStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackRuleSetAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback rule set audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(float(self.row_count) - float(self.capacity), 2)

    def copy(self) -> FallbackRuleSetAudit:
        return FallbackRuleSetAudit(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            grace_days=self.grace_days,
            attributes=self.attributes,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_rule_set_audit(code: str, title: str) -> FallbackRuleSetAudit:
    """Starts a fallback rule set audit in status open."""
    return FallbackRuleSetAudit(
        code=code,
        title=title,
        capacity=0,
        grace_days=0,
        attributes={},
        row_count=0,
        status=FallbackRuleSetAuditStatus.OPEN,
    )


class FallbackRuleSetAuditRule(Protocol):
    """A rule a fallback rule set audit must pass. Check returns its problems, or none."""

    def check(self, item: FallbackRuleSetAudit) -> list[str]: ...


@dataclass
class FallbackRuleSetAuditRowCountRangeRule:
    min: int
    max: int

    def check(self, item: FallbackRuleSetAudit) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackRuleSetAuditTitleLengthRule:
    max_length: int

    def check(self, item: FallbackRuleSetAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRuleSetAuditCapacityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackRuleSetAudit) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackRuleSetAuditCodeLengthRule:
    max_length: int

    def check(self, item: FallbackRuleSetAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRuleSetAuditAllowedTitleRule:
    allowed: list[str]

    def check(self, item: FallbackRuleSetAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class FallbackRuleSetAuditGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: FallbackRuleSetAudit) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class FallbackRuleSetAuditValidator:
    """Runs every rule of a fallback rule set audit."""

    rules: list[FallbackRuleSetAuditRule]

    def validate(self, item: FallbackRuleSetAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackRuleSetAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackRuleSetAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_rule_set_audit_validator() -> FallbackRuleSetAuditValidator:
    return FallbackRuleSetAuditValidator(
        rules=[FallbackRuleSetAuditRowCountRangeRule(min=64, max=120), FallbackRuleSetAuditTitleLengthRule(max_length=86400), FallbackRuleSetAuditCapacityRangeRule(min=32, max=1000), FallbackRuleSetAuditCodeLengthRule(max_length=86400), FallbackRuleSetAuditAllowedTitleRule(allowed=[]), FallbackRuleSetAuditGraceDaysRangeRule(min=120, max=86400)],
    )


class FallbackRuleSetAuditStore(Protocol):
    """Keeps fallback rule set audits by code."""

    def find(self, code: str) -> FallbackRuleSetAudit | None: ...

    def save(self, item: FallbackRuleSetAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackRuleSetAudit]: ...


@dataclass
class MemoryFallbackRuleSetAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackRuleSetAudit]
    order: list[str]

    def find(self, code: str) -> FallbackRuleSetAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackRuleSetAudit) -> None:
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

    def list(self) -> list[FallbackRuleSetAudit]:
        out: list[FallbackRuleSetAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_rule_set_audit_store() -> FallbackRuleSetAuditStore:
    return MemoryFallbackRuleSetAuditStore(items={}, order=[])


@dataclass
class CachedFallbackRuleSetAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackRuleSetAuditStore
    entries: dict[str, FallbackRuleSetAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackRuleSetAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackRuleSetAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackRuleSetAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackRuleSetAudit]:
        return self.inner.list()


def new_cached_fallback_rule_set_audit_store(
    inner: MemoryFallbackRuleSetAuditStore,
    ttl: int,
    clock: Clock,
) -> FallbackRuleSetAuditStore:
    return CachedFallbackRuleSetAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackRuleSetAuditQuery:
    """Selects fallback rule set audits. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackRuleSetAudit) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackRuleSetAudit]) -> list[FallbackRuleSetAudit]:
        matched: list[FallbackRuleSetAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_rule_set_audits(
    store: FallbackRuleSetAuditStore,
    query: FallbackRuleSetAuditQuery,
) -> list[FallbackRuleSetAudit]:
    return query.apply(store.list())


class FallbackRuleSetAuditModifier(Protocol):
    """One step of the fallback rule set audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackRuleSetAudit, value: float) -> float: ...


@dataclass
class PercentFallbackRuleSetAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackRuleSetAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackRuleSetAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackRuleSetAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingFallbackRuleSetAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackRuleSetAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleFallbackRuleSetAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FallbackRuleSetAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackRuleSetAuditEngine:
    """Runs the fallback rule set audit steps in order and keeps a trace of each."""

    steps: list[FallbackRuleSetAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackRuleSetAudit) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackRuleSetAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_rule_set_audit_engine() -> FallbackRuleSetAuditEngine:
    return FallbackRuleSetAuditEngine(
        steps=[PercentFallbackRuleSetAuditAdjuster(percent=1.4), CapFallbackRuleSetAuditAdjuster(cap=7870.0), RoundingFallbackRuleSetAuditAdjuster(step=1.0), TitleFallbackRuleSetAuditAdjuster(factors={"east": 1.36, "north": 1.07, "retail": 0.99})],
        trace=[],
        floor=4.8,
        ceiling=38266.7,
    )


@dataclass
class FallbackRuleSetAuditWorkflow:
    """Moves fallback rule set audits through their life cycle and keeps a journal of what it did."""

    store: FallbackRuleSetAuditStore
    validator: FallbackRuleSetAuditValidator
    clock: Clock
    journal: list[str]
    engine: FallbackRuleSetAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback rule set audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackRuleSetAuditStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback rule set audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackRuleSetAuditStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback rule set audit {code} not found")
        result = self.engine.run(item)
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


def new_fallback_rule_set_audit_workflow(
    store: FallbackRuleSetAuditStore,
    clock: Clock,
) -> FallbackRuleSetAuditWorkflow:
    return FallbackRuleSetAuditWorkflow(
        store=store,
        validator=default_fallback_rule_set_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_rule_set_audit_engine(),
    )


def merge_fallback_rule_set_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_rule_set_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_rule_set_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def fallback_rule_set_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74343.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74343.0:
            break
        spent += amount
        accepted += 1
    return accepted
