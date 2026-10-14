"""Audit targets: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.entry.masking_rule_plan import (
    MaskingRulePlan,
    classify_masking_rule_plan,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AuditTargetStatus(StrEnum):
    """Where a audit target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AuditTarget:
    """A audit target as the audit team keeps it."""

    code: str
    title: str
    capacity: int
    approved: bool
    amount: float
    status: AuditTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AuditTargetStatus) -> bool:
        match self.status:
            case AuditTargetStatus.OPEN:
                return next_ == AuditTargetStatus.REOPENED
            case AuditTargetStatus.IN_REVIEW:
                return next_ == AuditTargetStatus.REOPENED
            case AuditTargetStatus.RESOLVED:
                match next_:
                    case AuditTargetStatus.REOPENED | AuditTargetStatus.ARCHIVED:
                        return True
                return False
            case AuditTargetStatus.REOPENED:
                match next_:
                    case AuditTargetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_value(self) -> float:
        return round(float(self.capacity) - self.amount, 2)

    def copy(self) -> AuditTarget:
        return AuditTarget(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            approved=self.approved,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_audit_target(code: str, title: str) -> AuditTarget:
    """Starts a audit target in status open."""
    return AuditTarget(
        code=code,
        title=title,
        capacity=0,
        approved=False,
        amount=0.0,
        status=AuditTargetStatus.OPEN,
    )


class AuditTargetRule(Protocol):
    """A rule a audit target must pass. Check returns its problems, or none."""

    def check(self, item: AuditTarget) -> list[str]: ...


@dataclass
class AuditTargetCodeLengthRule:
    max_length: int

    def check(self, item: AuditTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditTargetCodePrefixRule:
    prefix: str

    def check(self, item: AuditTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditTargetApprovedGuardRule:
    limit: int

    def check(self, item: AuditTarget) -> list[str]:
        if item.approved and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while approved"]
        return []


@dataclass
class AuditTargetValidator:
    """Runs every rule of a audit target."""

    rules: list[AuditTargetRule]

    def validate(self, item: AuditTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AuditTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_target_validator() -> AuditTargetValidator:
    return AuditTargetValidator(
        rules=[AuditTargetCodeLengthRule(max_length=1000), AuditTargetCodePrefixRule(prefix="X"), AuditTargetApprovedGuardRule(limit=120)],
    )


class AuditTargetStore(Protocol):
    """Keeps audit targets by code."""

    def find(self, code: str) -> AuditTarget | None: ...

    def save(self, item: AuditTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditTarget]: ...


@dataclass
class MemoryAuditTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditTarget]
    order: list[str]

    def find(self, code: str) -> AuditTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditTarget) -> None:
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

    def list(self) -> list[AuditTarget]:
        out: list[AuditTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_target_store() -> AuditTargetStore:
    return MemoryAuditTargetStore(items={}, order=[])


@dataclass
class CachedAuditTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditTargetStore
    entries: dict[str, AuditTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditTarget]:
        return self.inner.list()


def new_cached_audit_target_store(inner: MemoryAuditTargetStore, ttl: int, clock: Clock) -> AuditTargetStore:
    return CachedAuditTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditTargetQuery:
    """Selects audit targets. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: AuditTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditTarget]) -> list[AuditTarget]:
        matched: list[AuditTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_targets(store: AuditTargetStore, query: AuditTargetQuery) -> list[AuditTarget]:
    return query.apply(store.list())


class AuditTargetAdjuster(Protocol):
    """One step of the audit target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditTarget, value: float) -> float: ...


@dataclass
class PercentAuditTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AuditTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAuditTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AuditTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapAuditTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AuditTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AuditTargetEngine:
    """Runs the audit target steps in order and keeps a trace of each."""

    steps: list[AuditTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AuditTarget) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[AuditTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_audit_target_engine() -> AuditTargetEngine:
    return AuditTargetEngine(
        steps=[PercentAuditTargetAdjuster(percent=-3.3), TieredAuditTargetAdjuster(bounds=[2183.0, 3079.0, 7867.0, 8668.0], rates=[1.11, 1.05, 1.08, 1.2]), CapAuditTargetAdjuster(cap=32123.0)],
        trace=[],
        floor=4.7,
        ceiling=80240.4,
    )


@dataclass
class AuditTargetReport:
    """Totals of audit targets by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_audit_target_report(title: str, items: list[AuditTarget], clock: Clock) -> AuditTargetReport:
    groups: dict[str, list[AuditTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AuditTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return AuditTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AuditTargetDesk:
    """Moves audit targets through their life cycle and keeps a journal of what it did."""

    store: AuditTargetStore
    validator: AuditTargetValidator
    clock: Clock
    journal: list[str]
    engine: AuditTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit target {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditTargetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditTargetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit target {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_audit_target_desk(store: AuditTargetStore, clock: Clock) -> AuditTargetDesk:
    return AuditTargetDesk(
        store=store,
        validator=default_audit_target_validator(),
        clock=clock,
        journal=[],
        engine=default_audit_target_engine(),
    )


def audit_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_audit_target(score: float) -> str:
    """Names the band a audit target score falls in."""
    if score < 30.0:
        return "high"
    if score < 46.6:
        return "ok"
    if score < 51.1:
        return "elevated"
    if score < 86.6:
        return "low"
    return "medium"


def summarize_masking_rule_plans_for_target(items: list[MaskingRulePlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_audit_targets_from_plan(items: list[MaskingRulePlan]) -> list[AuditTarget]:
    out: list[AuditTarget] = []
    for item in items:
        derived = new_audit_target(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_audit_target(item: AuditTarget) -> str:
    return classify_masking_rule_plan(item.weighted_value())
